"""What later laws do to the words of a law (legal-status plan, Phase 2B, 2026-12-07).

corpus.legal_change holds one row per reviewed change, published nightly from the review workbench's
"Changes to this law" (operations.legal_changes): which provisions a later law substituted, inserted,
repealed, amended in its words or renumbered, by which law and provision, from when, and whether each
published text of the law already includes it (``in_texts``, by the text's content hash). Textual changes
never decide whether a provision is in force: that stays with corpus.legal_event (retrieval.legal_time).
They qualify what is read, so an assistant reading an amended section is told the words may not be current
(retrieval.qualifications). A correction is a new change that ``supersedes`` the old.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

EFFECTS = ("substituted", "inserted", "repealed", "words_amended", "renumbered")

TABLE = """
CREATE TABLE {corpus}.legal_change (
    event_id text PRIMARY KEY CHECK (event_id ~ '^evt_[0-9a-f]{{8}}-[0-9a-f]{{4}}-4[0-9a-f]{{3}}-[89ab][0-9a-f]{{3}}-[0-9a-f]{{12}}$'),
    affected_work text NOT NULL CHECK (char_length(affected_work) BETWEEN 1 AND 160),
    effect text NOT NULL CHECK (effect IN ({effects})),
    scope text NOT NULL CHECK (scope IN ('whole', 'explicit_nodes')),
    locators text[] NOT NULL DEFAULT '{{}}',
    inserted text[] NOT NULL DEFAULT '{{}}',
    insert_after text CHECK (char_length(insert_after) <= 200),
    amending_work text CHECK (char_length(amending_work) BETWEEN 1 AND 160),
    amending_citation text CHECK (char_length(amending_citation) <= 300),
    amending_provision text CHECK (char_length(amending_provision) <= 80),
    amending_locator text CHECK (char_length(amending_locator) <= 200),
    date_from date,
    date_to date,
    precision text NOT NULL CHECK (precision IN ('day', 'month', 'year', 'unknown')),
    conditions text CHECK (char_length(conditions) <= 2000),
    in_texts jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(in_texts) = 'object'),
    evidence_url text CHECK (char_length(evidence_url) <= 2000),
    evidence_quote text CHECK (char_length(evidence_quote) <= 1000),
    note text CHECK (char_length(note) <= 1000),
    reviewed_by text NOT NULL CHECK (char_length(reviewed_by) BETWEEN 1 AND 200),
    reviewed_at timestamptz NOT NULL,
    supersedes_event_id text,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    CHECK (effect = 'inserted' OR scope = 'whole' OR cardinality(locators) > 0),
    CHECK (effect <> 'inserted' OR (cardinality(inserted) > 0 AND insert_after IS NOT NULL)),
    CHECK (date_to IS NULL OR date_from IS NULL OR date_from <= date_to),
    CHECK (date_from IS NOT NULL OR precision = 'unknown')
);
CREATE INDEX legal_change_work ON {corpus}.legal_change (affected_work);
CREATE INDEX legal_change_amending ON {corpus}.legal_change (amending_work);
"""
GRANTS = (
    ("release", "SELECT, INSERT, UPDATE, DELETE", "corpus", "legal_change"),
    ("serving", "SELECT", "corpus", "legal_change"),
    ("guard", "SELECT", "corpus", "legal_change"),
)


def names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    quote = conn.dialect.identifier_preparer.quote_identifier
    return conn, ns, {"corpus": quote(ns.schema("corpus"))}, quote


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, schemas, quote = names()
    effects = ", ".join(f"'{e}'" for e in EFFECTS)
    op.execute(TABLE.format(effects=effects, **schemas))
    for capability, privileges, schema, table in GRANTS:
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is not None:
            op.execute(f"GRANT {privileges} ON {schemas[schema]}.{table} TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    _, _, schemas, _ = names()
    op.execute(f"DROP TABLE {schemas['corpus']}.legal_change")
