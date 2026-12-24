"""Cohorts: one named slice of the catalogue opens, and is reversed, on its own (S5 M8, AR04).

A cohort names a family, language, edition, rule revision, data generation, interface and capability,
and pins the immutable version IDs it covers; one account proposes it and another approves it, and a
revision is written once. cohort_selection is the pointer: which revision of a cohort is in use, or that
it is reversed, with a generation that every switch must name (the fence). cohort_switch_log keeps every
switch and reversal, with the pointer as it was before. Reversing a cohort changes its pointer only:
no shared data is restored. Nothing reads these rows unless a surface is built with a cohort gate.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
TABLES = """
CREATE TABLE {corpus}.cohort (
    cohort_id text NOT NULL CHECK (cohort_id ~ '^coh_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    definition_hash text NOT NULL CHECK (definition_hash ~ '^[0-9a-f]{{64}}$'),
    proposed_by text NOT NULL CHECK (char_length(proposed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (cohort_id, revision),
    CHECK (lower(btrim(proposed_by)) <> lower(btrim(approved_by)))
);
CREATE TABLE {corpus}.cohort_selection (
    cohort_id text PRIMARY KEY,
    revision integer NOT NULL,
    state text NOT NULL CHECK (state IN ('active', 'reversed')),
    generation bigint NOT NULL CHECK (generation >= 1),
    switched_by text NOT NULL CHECK (char_length(switched_by) BETWEEN 1 AND 200),
    switched_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY (cohort_id, revision) REFERENCES {corpus}.cohort (cohort_id, revision)
);
CREATE TABLE {corpus}.cohort_switch_log (
    cohort_id text NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 1),
    release text NOT NULL CHECK (char_length(release) BETWEEN 1 AND 200),
    action text NOT NULL CHECK (action IN ('switch', 'reverse')),
    revision integer NOT NULL,
    before jsonb,
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    acted_by text NOT NULL CHECK (char_length(acted_by) BETWEEN 1 AND 200),
    acted_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (cohort_id, generation),
    UNIQUE (cohort_id, release, action)
);
"""
NAMES = ("cohort", "cohort_selection", "cohort_switch_log")
GRANTS = (
    ("release", "SELECT, INSERT", "cohort"),
    ("release", "SELECT, INSERT, UPDATE", "cohort_selection"),
    ("release", "SELECT, INSERT", "cohort_switch_log"),
    *((role, "SELECT", name) for role in ("serving", "guard") for name in NAMES),
)


def names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    quote = conn.dialect.identifier_preparer.quote_identifier
    return conn, ns, quote(ns.schema("corpus")), quote


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus, quote = names()
    op.execute(TABLES.format(uuid=UUID4, corpus=corpus))
    for capability, privileges, table in GRANTS:
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is not None:
            op.execute(f"GRANT {privileges} ON {corpus}.{table} TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus, _ = names()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'corpus', 'cohort_switch_log')})")):
        raise RuntimeError("Cohort switches are recorded; a downgrade would lose their history")
    for name in reversed(NAMES):
        op.execute(f"DROP TABLE {corpus}.{name}")
