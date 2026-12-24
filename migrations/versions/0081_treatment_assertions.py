"""Scoped findings on a citation (S4 M9c, EDT-07): how one opinion treats one proposition.

A citation is the link between two passages and stays as it is. A treatment assertion is a separate
reviewed finding on it: which opinion of the citing judgment, which proposition of the cited one (at
which revision), for which forum and matter if any, and what it does; or, as a procedure finding, what a
later court did to the order, which is not a doctrinal treatment. One account proposes and another
approves; a revision is written once; a disagreement is kept as contested and is nobody's conclusion.
The old one-treatment row (migration 0042) is read through these rows where a citation has any.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
TABLE = """
CREATE TABLE {corpus}.treatment_assertion (
    assertion_id text NOT NULL CHECK (assertion_id ~ '^tas_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    citation_id text NOT NULL REFERENCES {corpus}.citation (citation_id),
    family text NOT NULL CHECK (family IN ('treatment', 'procedure')),
    opinion text NOT NULL CHECK (char_length(opinion) BETWEEN 1 AND 40),
    treatment text CHECK (char_length(treatment) BETWEEN 1 AND 40),
    proposition_id text CHECK (proposition_id ~ '^prp_{uuid}$'),
    proposition_revision integer,
    scope_hash text NOT NULL CHECK (scope_hash ~ '^[0-9a-f]{{64}}$'),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    body_hash text NOT NULL CHECK (body_hash ~ '^[0-9a-f]{{64}}$'),
    review_state text NOT NULL CHECK (review_state IN ('approved', 'contested', 'withdrawn')),
    proposed_by text NOT NULL CHECK (char_length(proposed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (assertion_id, revision),
    CHECK (lower(btrim(proposed_by)) <> lower(btrim(approved_by))),
    CHECK ((family = 'treatment') = (treatment IS NOT NULL)),
    CHECK ((family = 'treatment') = (proposition_id IS NOT NULL)),
    CHECK ((proposition_id IS NULL) = (proposition_revision IS NULL)),
    CHECK (treatment <> 'overrules' OR opinion = 'majority')
);
CREATE INDEX treatment_assertion_citation ON {corpus}.treatment_assertion (citation_id);
"""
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
    op.execute(TABLE.format(uuid=UUID4, corpus=corpus))
    for capability, privileges in GRANTS:
        role = ns.role(capability)
        if conn.scalar(text("SELECT to_regrole(:role)"), {"role": role}) is not None:
            op.execute(f"GRANT {privileges} ON {corpus}.treatment_assertion TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus, _ = names()
    table = ns.qualified(conn, "corpus", "treatment_assertion")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
        raise RuntimeError("Scoped findings are recorded; a downgrade would bring back what they replaced")
    op.execute(f"DROP TABLE {corpus}.treatment_assertion")
