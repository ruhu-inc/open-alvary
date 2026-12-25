"""A reviewed reference to a record can be announced to those who ask for it (M11b-04).

``reference_recorded`` joins the kinds of change the log holds: one record cites another, as a reviewer
confirmed. changes.reference_state is the last announced form of each reference, keyed by the two
records (``ref:<citing>:<cited>``), so a new one is announced once however many places cite, and one
that no longer stands is corrected as withdrawn. References that were public before this revision are
never announced as news: the first publication after it records them silently and says so in
``feed_state`` (``references_baselined``, and the publication revision it happened at), apart from the
links' own baseline.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

# changes.feed.TYPES before this revision, and the kind it adds.
TYPES = (
    "catalogue_added", "source_publication_observed", "text_version_published", "metadata_corrected",
    "legal_effect_recorded", "proposal_recorded", "treatment_recorded", "withdrawal", "coverage_changed",
    "membership_recorded", "suspension_recorded", "rights_changed",
)  # fmt: skip
GRANTS = (("release", "SELECT, INSERT, UPDATE, DELETE"), ("serving", "SELECT"))


def names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    quote = conn.dialect.identifier_preparer.quote_identifier
    return conn, ns, quote(ns.schema("changes")), quote


def _types(conn, events) -> tuple[str, ...]:
    """The kinds the log's check lists now, so that this revision adds to them and removes none."""
    definition = conn.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = to_regclass(:t)"
            " AND conname = 'change_event_event_type_check'"
        ),
        {"t": events},
    )
    found = tuple(
        part.split("'")[1] for part in (definition or "").split("ARRAY[")[-1].split(",") if "'" in part
    )
    return found or TYPES


def _check(changes, types) -> str:
    listed = ", ".join(f"'{t}'" for t in types)
    return (
        f"ALTER TABLE {changes}.change_event DROP CONSTRAINT change_event_event_type_check;"
        f" ALTER TABLE {changes}.change_event ADD CONSTRAINT change_event_event_type_check"
        f" CHECK (event_type IN ({listed}));"
    )


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, changes, quote = names()
    held = _types(conn, ns.qualified(conn, "changes", "change_event"))
    op.execute(
        _check(changes, (*[t for t in held if t != "reference_recorded"], "reference_recorded"))
        + f"""
CREATE TABLE {changes}.reference_state (
    state_key text PRIMARY KEY CHECK (char_length(state_key) BETWEEN 1 AND 400),
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    projection jsonb NOT NULL CHECK (jsonb_typeof(projection) = 'object'),
    projection_hash text NOT NULL CHECK (projection_hash ~ '^[0-9a-f]{{64}}$'),
    event_id uuid,
    event_revision integer CHECK (event_revision >= 1),
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
);
CREATE INDEX reference_state_work ON {changes}.reference_state (work_id);
CREATE INDEX reference_state_by ON {changes}.reference_state ((projection ->> 'by'));
CREATE INDEX reference_state_event ON {changes}.reference_state (event_id) WHERE event_id IS NOT NULL;
ALTER TABLE {changes}.feed_state ADD COLUMN references_baselined boolean NOT NULL DEFAULT false,
    ADD COLUMN references_baseline_revision bigint CHECK (references_baseline_revision >= 0),
    ADD CONSTRAINT feed_state_references_baseline
        CHECK (references_baselined = (references_baseline_revision IS NOT NULL));
"""
    )
    for capability, privileges in GRANTS:
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is not None:
            op.execute(f"GRANT {privileges} ON {changes}.reference_state TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, changes, _ = names()
    events = ns.qualified(conn, "changes", "change_event")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {events} WHERE event_type = 'reference_recorded')")):
        raise RuntimeError(
            "Reference events exist; turn their recording off (CHANGES_REFERENCE_EVENTS=off) instead of"
            " downgrading, which would break the public change log"
        )
    held = _types(conn, events)
    op.execute(
        f"ALTER TABLE {changes}.feed_state DROP CONSTRAINT feed_state_references_baseline,"
        " DROP COLUMN references_baseline_revision, DROP COLUMN references_baselined;"
        f" DROP TABLE {changes}.reference_state;"
        + _check(changes, [t for t in held if t != "reference_recorded"])
    )
