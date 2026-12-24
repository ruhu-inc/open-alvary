"""Dated reviews are stored decisions (S4 M9b, Q04.4 "Persistent decision").

Until now a dated reading was chosen from reviews held in memory by a test. A review of which printed
edition holds a provision's words over an interval is now a row: one immutable revision per decision,
recorded by one account and approved by another, keyed by work, component, mapping revision, language,
source version, interval and authority profile. A correction is a new revision; the earlier one stays.
What is in use is named apart (dated_review_active), set only by activation, which checks every
dependency again. component_mapping holds the reviewed correspondence of a provision in one edition to
the same provision in the next, by revision.

Nothing reads these rows for the public while the dated control is off (QD05).
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
TABLES = """
CREATE TABLE {corpus}.component_mapping (
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    component text NOT NULL CHECK (char_length(component) BETWEEN 1 AND 200),
    language text NOT NULL CHECK (char_length(language) BETWEEN 2 AND 35),
    revision integer NOT NULL CHECK (revision >= 1),
    from_pin jsonb NOT NULL CHECK (jsonb_typeof(from_pin) = 'object'),
    to_pin jsonb NOT NULL CHECK (jsonb_typeof(to_pin) = 'object'),
    reviewed_by text NOT NULL CHECK (char_length(reviewed_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (work_id, component, language, revision),
    CHECK (lower(btrim(reviewed_by)) <> lower(btrim(approved_by)))
);
CREATE TABLE {corpus}.dated_review (
    review_id text NOT NULL CHECK (review_id ~ '^dtr_{uuid}$'),
    revision integer NOT NULL CHECK (revision >= 1),
    supersedes text CHECK (supersedes ~ '^dtr_{uuid}$' AND supersedes <> review_id),
    work_id text NOT NULL CHECK (char_length(work_id) BETWEEN 1 AND 160),
    component text NOT NULL CHECK (char_length(component) BETWEEN 1 AND 200),
    mapping_revision integer CHECK (mapping_revision >= 1),
    language text NOT NULL CHECK (char_length(language) BETWEEN 2 AND 35),
    version_id text NOT NULL CHECK (char_length(version_id) BETWEEN 1 AND 160),
    starts_on date NOT NULL,
    ends_on date,
    end_state text NOT NULL CHECK (end_state IN ('known', 'open', 'unknown')),
    reviewed_through date NOT NULL,
    authority text NOT NULL CHECK (authority IN ('authoritative', 'translation', 'unstated')),
    programme text NOT NULL CHECK (char_length(programme) BETWEEN 1 AND 200),
    review_due date NOT NULL,
    decision jsonb NOT NULL CHECK (jsonb_typeof(decision) = 'object'),
    decision_hash text NOT NULL CHECK (decision_hash ~ '^[0-9a-f]{{64}}$'),
    review_state text NOT NULL CHECK (review_state IN ('approved', 'withdrawn')),
    reviewed_by text NOT NULL CHECK (char_length(reviewed_by) BETWEEN 1 AND 200),
    reviewer_role text NOT NULL CHECK (char_length(reviewer_role) BETWEEN 1 AND 300),
    approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 200),
    approver_role text NOT NULL CHECK (char_length(approver_role) BETWEEN 1 AND 300),
    reviewed_at timestamptz NOT NULL,
    approved_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (review_id, revision),
    CHECK ((end_state = 'known') = (ends_on IS NOT NULL)),
    CHECK (ends_on IS NULL OR ends_on > starts_on),
    CHECK (reviewed_through >= starts_on),
    CHECK (lower(btrim(reviewed_by)) <> lower(btrim(approved_by))),
    CHECK (approved_at >= reviewed_at)
);
CREATE INDEX dated_review_work ON {corpus}.dated_review (work_id, component, language);
CREATE TABLE {corpus}.dated_review_active (
    review_id text PRIMARY KEY,
    revision integer NOT NULL,
    activated_by text NOT NULL CHECK (char_length(activated_by) BETWEEN 1 AND 200),
    activated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY (review_id, revision) REFERENCES {corpus}.dated_review (review_id, revision)
);
"""
NAMES = ("component_mapping", "dated_review", "dated_review_active")
GRANTS = (
    # A revision is written once: the release role may add rows, never change or remove one.
    ("release", "SELECT, INSERT", "component_mapping"),
    ("release", "SELECT, INSERT", "dated_review"),
    ("release", "SELECT, INSERT, UPDATE, DELETE", "dated_review_active"),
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
    table = ns.qualified(conn, "corpus", "dated_review")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
        raise RuntimeError("Dated reviews exist; a downgrade would lose approved decisions")
    for name in reversed(NAMES):
        op.execute(f"DROP TABLE {corpus}.{name}")
