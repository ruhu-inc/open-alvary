"""A scoped statement that a record's inventory of changes was checked (S4 M9b, Q04-T5).

Without one, whether later laws changed a record is unknown: an empty list is not an all-clear. An
attestation names the record, the scope, the day checked up to, the changes found (possibly none), the
public record it rests on and its own deadline; one account records it and another approves it. Each
revision is written once. It is read only while the statement flag is on, which it is not.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
TABLE = """
CREATE TABLE {corpus}.coverage_attestation (
    attestation_id text NOT NULL CHECK (attestation_id ~ '^cov_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    scope text NOT NULL CHECK (scope = 'whole'),
    programme text NOT NULL CHECK (char_length(programme) BETWEEN 1 AND 200),
    cutoff date NOT NULL,
    review_due date NOT NULL CHECK (review_due >= cutoff),
    inventory jsonb NOT NULL CHECK (jsonb_typeof(inventory) = 'array'),
    evidence_work text NOT NULL CHECK (char_length(evidence_work) BETWEEN 1 AND 160),
    review_state text NOT NULL CHECK (review_state IN ('approved', 'withdrawn')),
    reviewed_by text NOT NULL CHECK (char_length(reviewed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    reviewed_at timestamptz NOT NULL,
    approved_at timestamptz NOT NULL,
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{{64}}$'),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (attestation_id, revision),
    CHECK (lower(btrim(reviewed_by)) <> lower(btrim(approved_by))),
    CHECK (approved_at >= reviewed_at)
);
CREATE INDEX coverage_attestation_work ON {corpus}.coverage_attestation (work_id);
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
            op.execute(f"GRANT {privileges} ON {corpus}.coverage_attestation TO {quote(role)}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus, _ = names()
    table = ns.qualified(conn, "corpus", "coverage_attestation")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
        raise RuntimeError("Coverage attestations exist; a downgrade would lose approved statements")
    op.execute(f"DROP TABLE {corpus}.coverage_attestation")
