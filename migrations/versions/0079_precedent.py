"""Propositions of judgments and their assessment for a forum (S4 M9a, EDT-06).

What a decision says (a proposition: one opinion's passage, its role, its issue) and whether that
proposition carries authority in a named forum on a matter and day (an assessment) are two reviewed
facts, each proposed by one account and approved by another, each revision written once. How the
deciding court bears on the forum stays with the court register. Nothing serves these rows yet.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
TABLES = """
CREATE TABLE {corpus}.proposition (
    proposition_id text NOT NULL CHECK (proposition_id ~ '^prp_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    decision text NOT NULL CHECK (char_length(decision) BETWEEN 1 AND 160),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    body_hash text NOT NULL CHECK (body_hash ~ '^[0-9a-f]{{64}}$'),
    review_state text NOT NULL CHECK (review_state IN ('approved', 'withdrawn')),
    proposed_by text NOT NULL CHECK (char_length(proposed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (proposition_id, revision),
    CHECK (lower(btrim(proposed_by)) <> lower(btrim(approved_by)))
);
CREATE INDEX proposition_decision ON {corpus}.proposition (decision);
CREATE TABLE {corpus}.forum_assessment (
    assessment_id text NOT NULL CHECK (assessment_id ~ '^fas_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    proposition_id text NOT NULL CHECK (proposition_id ~ '^prp_{uuid}$'),
    proposition_revision integer NOT NULL,
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    body_hash text NOT NULL CHECK (body_hash ~ '^[0-9a-f]{{64}}$'),
    review_state text NOT NULL CHECK (review_state IN ('approved', 'withdrawn')),
    proposed_by text NOT NULL CHECK (char_length(proposed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (assessment_id, revision),
    FOREIGN KEY (proposition_id, proposition_revision) REFERENCES {corpus}.proposition (proposition_id, revision),
    CHECK (lower(btrim(proposed_by)) <> lower(btrim(approved_by)))
);
CREATE INDEX forum_assessment_proposition ON {corpus}.forum_assessment (proposition_id);
"""
NAMES = ("proposition", "forum_assessment")
GRANTS = (("release", "SELECT, INSERT"), ("serving", "SELECT"), ("guard", "SELECT"))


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
    for capability, privileges in GRANTS:
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is not None:
            for name in NAMES:
                op.execute(f"GRANT {privileges} ON {corpus}.{name} TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus, _ = names()
    for name in reversed(NAMES):
        table = ns.qualified(conn, "corpus", name)
        if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
            raise RuntimeError("Reviewed propositions exist; a downgrade would lose approved decisions")
    for name in reversed(NAMES):
        op.execute(f"DROP TABLE {corpus}.{name}")
