"""The series a record was published in: the tables, with nothing writing to them yet (M11b-02, stage 1).

A series is a gazette, journal or law report as a publication with an identity of its own. Reviewers keep
the register and each record's appearances in the review database; a publishing run copies what is
checked into ``corpus.source_series`` (with its names and relations) and ``corpus.source_publication``.

The change log does not gain a series column (owner, D3, 2026-12-25): a record may appear in several
series, so each change has a row per series in ``changes.change_event_series``, ``current`` for a series
the record is in after the change and ``left`` for one it was moved out of. A route is written in the
transaction that writes its change and never afterwards, since a reader's position in the log depends on
it; it is never edited, and goes only when the retention purge removes its change.
``change_event_series_support`` names the appearances a route rests on, so that a route resting only on
an appearance later withdrawn in confidence can be told from one that still stands.

``publication_state`` is what the recorder last compared for each record. ``series_window`` holds the one
start of recording, which never moves, and any later gap. ``series_hold`` is the records held back now;
``series_denial`` is the lasting record of what may no longer be told, up to which publication revision.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
SERIES_ID = "^[a-z]{2}(-[a-z0-9]{1,40})+$"
KINDS = "'gazette', 'gazette_supplement', 'journal_officiel', 'law_report', 'court_record'"
PARTIAL_DATE = "^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$"
CORPUS = ("source_series", "source_series_name", "source_series_relation", "source_publication")
CHANGES = (
    "change_event_series", "change_event_series_support", "publication_state",
    "publication_state_occurrence", "series_window", "series_hold", "series_denial",
)  # fmt: skip

TABLES = """
CREATE TABLE {corpus}.source_series (
    series_id text PRIMARY KEY CHECK (series_id ~ '{series_id}' AND char_length(series_id) <= 120),
    published_revision integer NOT NULL CHECK (published_revision >= 1),
    jurisdiction_id text NOT NULL CHECK (char_length(jurisdiction_id) BETWEEN 1 AND 160),
    kind text NOT NULL CHECK (kind IN ({kinds})),
    lifecycle text NOT NULL CHECK (lifecycle IN ('active', 'ended')),
    publisher text CHECK (char_length(publisher) BETWEEN 1 AND 300),
    authority_id text CHECK (char_length(authority_id) BETWEEN 1 AND 160),
    languages text[] NOT NULL CHECK (cardinality(languages) >= 1),
    numbering_note text CHECK (char_length(numbering_note) <= 2000),
    duplicate_of text REFERENCES {corpus}.source_series (series_id),
    listed boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    CHECK (duplicate_of IS NULL OR duplicate_of <> series_id),
    CHECK (NOT (listed AND duplicate_of IS NOT NULL))
);
CREATE INDEX source_series_place ON {corpus}.source_series (jurisdiction_id) WHERE listed;
CREATE INDEX source_series_duplicate ON {corpus}.source_series (duplicate_of) WHERE duplicate_of IS NOT NULL;

CREATE TABLE {corpus}.source_series_name (
    series_id text NOT NULL REFERENCES {corpus}.source_series (series_id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position >= 1),
    language text NOT NULL CHECK (char_length(language) BETWEEN 1 AND 64),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 300),
    role text NOT NULL CHECK (role IN ('current', 'former')),
    used_from text CHECK (used_from ~ '{date}'),
    used_to text CHECK (used_to ~ '{date}'),
    PRIMARY KEY (series_id, position)
);
CREATE UNIQUE INDEX source_series_name_current ON {corpus}.source_series_name (series_id, language)
    WHERE role = 'current';
CREATE INDEX source_series_name_lookup ON {corpus}.source_series_name (lower(name));

CREATE TABLE {corpus}.source_series_relation (
    series_id text NOT NULL REFERENCES {corpus}.source_series (series_id) ON DELETE CASCADE,
    other_series_id text NOT NULL REFERENCES {corpus}.source_series (series_id),
    kind text NOT NULL CHECK (kind IN ('succeeded_by', 'split_into', 'merged_into')),
    effective text CHECK (effective ~ '{date}'),
    PRIMARY KEY (series_id, other_series_id, kind),
    CHECK (series_id <> other_series_id)
);

CREATE TABLE {corpus}.source_publication (
    occurrence_id text PRIMARY KEY CHECK (occurrence_id ~ '^occ_{uuid}$'),
    published_revision integer NOT NULL CHECK (published_revision >= 1),
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    origin_work_id text NOT NULL CHECK (char_length(origin_work_id) BETWEEN 1 AND 160),
    series_id text NOT NULL REFERENCES {corpus}.source_series (series_id),
    tied boolean NOT NULL,
    historic boolean NOT NULL DEFAULT false,
    scope jsonb CHECK (scope IS NULL OR jsonb_typeof(scope) = 'object'),
    facts jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'object'),
    facts_hash text NOT NULL CHECK (facts_hash ~ '^[0-9a-f]{{64}}$'),
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
);
CREATE UNIQUE INDEX source_publication_work ON {corpus}.source_publication (work_id, occurrence_id);
CREATE INDEX source_publication_series ON {corpus}.source_publication (series_id, work_id);
CREATE UNIQUE INDEX source_publication_tie ON {corpus}.source_publication (origin_work_id) WHERE tied;

-- Keep the top-level transaction on each new event. Two transactions may use
-- the same position. A row's xmin can instead belong to a released savepoint.
-- Events recorded before the register have no writer here and cannot gain a route.
ALTER TABLE {changes}.change_event ADD COLUMN series_writer xid8;

CREATE TABLE {changes}.change_event_series (
    event_id uuid NOT NULL,
    event_revision integer NOT NULL,
    series_id text NOT NULL CHECK (series_id ~ '{series_id}' AND char_length(series_id) <= 120),
    role text NOT NULL CHECK (role IN ('current', 'left')),
    publication_revision bigint NOT NULL CHECK (publication_revision > 0),
    PRIMARY KEY (event_id, event_revision, series_id),
    FOREIGN KEY (event_id, event_revision) REFERENCES {changes}.change_event (event_id, event_revision)
        ON DELETE CASCADE
);
CREATE INDEX change_event_series_position ON {changes}.change_event_series
    (series_id, publication_revision, event_id, event_revision);

CREATE TABLE {changes}.change_event_series_support (
    event_id uuid NOT NULL,
    event_revision integer NOT NULL,
    series_id text NOT NULL,
    occurrence_id text NOT NULL CHECK (occurrence_id ~ '^occ_{uuid}$'),
    occurrence_revision integer NOT NULL CHECK (occurrence_revision >= 1),
    caused boolean NOT NULL DEFAULT false,
    PRIMARY KEY (event_id, event_revision, series_id, occurrence_id),
    FOREIGN KEY (event_id, event_revision, series_id)
        REFERENCES {changes}.change_event_series (event_id, event_revision, series_id) ON DELETE CASCADE
);
CREATE INDEX change_event_series_support_occurrence ON {changes}.change_event_series_support (occurrence_id);

CREATE TABLE {changes}.publication_state (
    work_id text PRIMARY KEY CHECK (char_length(work_id) BETWEEN 1 AND 160),
    public_before_start boolean NOT NULL,
    set_hash text NOT NULL CHECK (set_hash ~ '^[0-9a-f]{{64}}$'),
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
);
CREATE TABLE {changes}.publication_state_occurrence (
    work_id text NOT NULL REFERENCES {changes}.publication_state (work_id) ON DELETE CASCADE,
    occurrence_id text NOT NULL CHECK (occurrence_id ~ '^occ_{uuid}$'),
    series_id text NOT NULL CHECK (series_id ~ '{series_id}'),
    facts_hash text NOT NULL CHECK (facts_hash ~ '^[0-9a-f]{{64}}$'),
    historic boolean NOT NULL,
    published_revision integer NOT NULL CHECK (published_revision >= 1),
    present boolean NOT NULL,
    first_seen_revision bigint NOT NULL CHECK (first_seen_revision > 0),
    PRIMARY KEY (work_id, occurrence_id)
);

CREATE TABLE {changes}.series_window (
    window_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('start', 'recording_gap', 'filter_off')),
    from_revision bigint NOT NULL CHECK (from_revision >= 0),
    from_at timestamptz NOT NULL,
    to_revision bigint CHECK (to_revision >= from_revision),
    to_at timestamptz,
    reason text CHECK (char_length(reason) <= 500),
    CHECK ((to_revision IS NULL) = (to_at IS NULL)),
    CHECK (kind <> 'start' OR to_revision IS NULL)
);
CREATE UNIQUE INDEX series_window_start ON {changes}.series_window ((true)) WHERE kind = 'start';
CREATE UNIQUE INDEX series_window_open ON {changes}.series_window (kind) WHERE to_revision IS NULL;

CREATE TABLE {changes}.series_hold (
    work_id text PRIMARY KEY CHECK (char_length(work_id) BETWEEN 1 AND 160),
    reason text NOT NULL CHECK (reason IN ('names_withheld', 'privacy_hold')),
    since_revision bigint NOT NULL CHECK (since_revision >= 0),
    since_at timestamptz NOT NULL DEFAULT statement_timestamp()
);

CREATE TABLE {changes}.series_denial (
    denial_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    occurrence_id text CHECK (occurrence_id ~ '^occ_{uuid}$'),
    -- The decision that withdrew it in confidence: each such decision is denied once, however the
    -- appearance has stood before or since.
    occurrence_revision integer CHECK (occurrence_revision >= 1),
    through_revision bigint NOT NULL CHECK (through_revision >= 0),
    reason text NOT NULL CHECK (reason IN ('held', 'confidential_withdrawal')),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    CHECK ((reason = 'confidential_withdrawal') = (occurrence_id IS NOT NULL)),
    CHECK ((occurrence_id IS NULL) = (occurrence_revision IS NULL))
);
CREATE INDEX series_denial_work ON {changes}.series_denial (work_id, through_revision);
CREATE UNIQUE INDEX series_denial_occurrence ON {changes}.series_denial (occurrence_id, occurrence_revision);

CREATE FUNCTION {changes}.series_routes_fixed() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    -- A route goes only with its change, when the retention purge removes that.
    IF TG_OP = 'DELETE' AND current_setting('open_alvary.retention_purge', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'append_only' USING ERRCODE = '42501';
END
$function$;

CREATE FUNCTION {changes}.series_routes_with_their_change() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    -- A route carries its change's own position, and is written with it: never for a change that an
    -- earlier publication recorded, since readers have already passed that position.
    IF EXISTS (
        SELECT 1 FROM added a LEFT JOIN {changes}.change_event e
            ON e.event_id = a.event_id AND e.event_revision = a.event_revision
        WHERE e.publication_revision IS DISTINCT FROM a.publication_revision
    ) THEN
        RAISE EXCEPTION 'route_position' USING ERRCODE = '23514';
    END IF;
    -- Written in the transaction that wrote its change, and at no other time: a route added afterwards,
    -- even at the newest position, would show a reader a change at a position already read (W12).
    IF EXISTS (
        SELECT 1 FROM added a JOIN {changes}.change_event e USING (event_id, event_revision)
        WHERE e.series_writer IS DISTINCT FROM pg_current_xact_id()
           OR a.publication_revision::text
              IS DISTINCT FROM current_setting('open_alvary.series_change_revision', true)
    ) THEN
        RAISE EXCEPTION 'route_late' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$function$;

CREATE FUNCTION {changes}.series_support_with_its_change() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    -- What a route rests on is written with the route, in the transaction that wrote their change.
    IF EXISTS (
        SELECT 1 FROM added a JOIN {changes}.change_event e USING (event_id, event_revision)
        WHERE e.series_writer IS DISTINCT FROM pg_current_xact_id()
           OR e.publication_revision::text
              IS DISTINCT FROM current_setting('open_alvary.series_change_revision', true)
    ) THEN
        RAISE EXCEPTION 'route_late' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$function$;

CREATE FUNCTION {changes}.series_change_written() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    -- Always use the database's value, including when the insert supplies its own.
    NEW.series_writer := pg_current_xact_id();
    -- The newest position this transaction has written a change at, kept for the transaction alone.
    PERFORM set_config(
        'open_alvary.series_change_revision',
        greatest(
            NEW.publication_revision,
            coalesce(nullif(current_setting('open_alvary.series_change_revision', true), '')::bigint, 0)
        )::text,
        true
    );
    RETURN NEW;
END
$function$;

CREATE FUNCTION {changes}.series_record_kept() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    -- The start of recording never moves and a denial is never taken back; a gap or an off period is
    -- closed once and then stays as it is.
    IF TG_TABLE_NAME = 'series_window' AND TG_OP = 'UPDATE' THEN
        IF OLD.kind <> 'start' AND OLD.to_revision IS NULL AND NEW.to_revision IS NOT NULL
            AND (NEW.window_id, NEW.kind, NEW.from_revision, NEW.from_at)
                = (OLD.window_id, OLD.kind, OLD.from_revision, OLD.from_at) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'append_only' USING ERRCODE = '42501';
END
$function$;

CREATE TRIGGER change_event_series_fixed BEFORE UPDATE OR DELETE ON {changes}.change_event_series
    FOR EACH ROW EXECUTE FUNCTION {changes}.series_routes_fixed();
CREATE TRIGGER change_event_series_support_fixed BEFORE UPDATE OR DELETE
    ON {changes}.change_event_series_support
    FOR EACH ROW EXECUTE FUNCTION {changes}.series_routes_fixed();
CREATE TRIGGER change_event_series_with_change AFTER INSERT ON {changes}.change_event_series
    REFERENCING NEW TABLE AS added
    FOR EACH STATEMENT EXECUTE FUNCTION {changes}.series_routes_with_their_change();
CREATE TRIGGER change_event_series_support_with_change AFTER INSERT
    ON {changes}.change_event_series_support
    REFERENCING NEW TABLE AS added
    FOR EACH STATEMENT EXECUTE FUNCTION {changes}.series_support_with_its_change();
CREATE TRIGGER change_event_series_position BEFORE INSERT ON {changes}.change_event
    FOR EACH ROW EXECUTE FUNCTION {changes}.series_change_written();
CREATE TRIGGER series_window_kept BEFORE UPDATE OR DELETE ON {changes}.series_window
    FOR EACH ROW EXECUTE FUNCTION {changes}.series_record_kept();
CREATE TRIGGER series_denial_kept BEFORE UPDATE OR DELETE ON {changes}.series_denial
    FOR EACH ROW EXECUTE FUNCTION {changes}.series_record_kept();

REVOKE ALL ON FUNCTION {changes}.series_routes_fixed() FROM PUBLIC;
REVOKE ALL ON FUNCTION {changes}.series_routes_with_their_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION {changes}.series_record_kept() FROM PUBLIC;
REVOKE ALL ON FUNCTION {changes}.series_support_with_its_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION {changes}.series_change_written() FROM PUBLIC;
"""

# What each capability may do, table by table; rights/sql/provision/v0087.sql gives the same to roles
# made after this revision.
RELEASE = {
    "source_series": "SELECT, INSERT, UPDATE",
    "source_series_name": "SELECT, INSERT, UPDATE, DELETE",
    "source_series_relation": "SELECT, INSERT, UPDATE, DELETE",
    "source_publication": "SELECT, INSERT, UPDATE, DELETE",
    "change_event_series": "SELECT, INSERT",
    "change_event_series_support": "SELECT, INSERT",
    "publication_state": "SELECT, INSERT, UPDATE",
    "publication_state_occurrence": "SELECT, INSERT, UPDATE",
    "series_window": "SELECT, INSERT, UPDATE",
    "series_hold": "SELECT, INSERT, UPDATE, DELETE",
    "series_denial": "SELECT, INSERT",
}
SERVING = (
    "source_series", "source_series_name", "source_series_relation", "source_publication",
    "change_event_series", "change_event_series_support", "series_window", "series_hold", "series_denial",
)  # fmt: skip


def names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    quote = conn.dialect.identifier_preparer.quote_identifier
    return conn, ns, quote


def _schema(table: str) -> str:
    return "corpus" if table in CORPUS else "changes"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, quote = names()
    schemas = {kind: quote(ns.schema(kind)) for kind in ("corpus", "changes")}
    op.execute(TABLES.format(uuid=UUID4, series_id=SERIES_ID, kinds=KINDS, date=PARTIAL_DATE, **schemas))
    for capability, grants in (
        ("release", RELEASE),
        ("serving", dict.fromkeys(SERVING, "SELECT")),
        ("guard", dict.fromkeys(CORPUS, "SELECT")),
    ):
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is None:
            continue
        for table, privileges in grants.items():
            op.execute(f"GRANT {privileges} ON {schemas[_schema(table)]}.{table} TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, quote = names()
    # Once anything is held here it is part of the record: a series, an appearance, a route, the start
    # of recording, a hold or a denial. The start outlives the purge of the routes written after it.
    for table in (*CORPUS, *CHANGES):
        qualified = ns.qualified(conn, _schema(table), table)
        # Locked before it is looked at, so that no first row arrives between the check and the drop (W17).
        op.execute(f"LOCK TABLE {qualified} IN ACCESS EXCLUSIVE MODE")
        if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {qualified})")):
            raise RuntimeError(
                f"The series register is in use ({table} has rows); turn the collection filter off"
                " (CHANGES_COLLECTION_FILTER=off) instead of downgrading"
            )
    corpus, changes = (quote(ns.schema(kind)) for kind in ("corpus", "changes"))
    op.execute(
        "".join(
            f"DROP TABLE {changes}.{table};"
            for table in ("change_event_series_support", "change_event_series")
        )
        + f"DROP TABLE {changes}.publication_state_occurrence; DROP TABLE {changes}.publication_state;"
        f" DROP TABLE {changes}.series_window; DROP TABLE {changes}.series_hold;"
        f" DROP TABLE {changes}.series_denial;"
        f" DROP TABLE {corpus}.source_publication; DROP TABLE {corpus}.source_series_relation;"
        f" DROP TABLE {corpus}.source_series_name; DROP TABLE {corpus}.source_series;"
        f" DROP FUNCTION {changes}.series_routes_fixed();"
        f" DROP FUNCTION {changes}.series_routes_with_their_change();"
        f" DROP FUNCTION {changes}.series_support_with_its_change();"
        f" DROP TRIGGER change_event_series_position ON {changes}.change_event;"
        f" ALTER TABLE {changes}.change_event DROP COLUMN series_writer;"
        f" DROP FUNCTION {changes}.series_change_written();"
        f" DROP FUNCTION {changes}.series_record_kept();"
    )
