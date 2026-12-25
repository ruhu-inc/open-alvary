"""The change log can be read by the authority that issued a record (M11a-01).

A change to a record carries, from now on, the catalogue authority of that record when the change was
recorded (``issuer_id``). A correction that moves a record from one authority to another also carries
the one it left (``prev_issuer_id``), so that a reader following the earlier authority is told of the
move; that column routes and is never served. Changes recorded before this revision carry neither: no
earlier row is rewritten, and the log stays append-only. ``feed_state`` says from which publication
revision the authority is recorded; the first publication after this revision sets it.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None

POSITION = "publication_revision, event_id, event_revision"


def names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, ns, conn.dialect.identifier_preparer.quote_identifier(ns.schema("changes"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    _, _, changes = names()
    op.execute(
        f"ALTER TABLE {changes}.change_event"
        " ADD COLUMN issuer_id text CHECK (char_length(issuer_id) BETWEEN 1 AND 160),"
        " ADD COLUMN prev_issuer_id text CHECK (char_length(prev_issuer_id) BETWEEN 1 AND 160);"
        f" CREATE INDEX change_event_issuer ON {changes}.change_event (issuer_id, {POSITION});"
        f" CREATE INDEX change_event_prev_issuer ON {changes}.change_event (prev_issuer_id, {POSITION})"
        " WHERE prev_issuer_id IS NOT NULL;"
        # A withdrawal that names nothing reaches every reader whatever they filter by: with its own
        # index, a filtered read joins three small index scans and never walks the whole log.
        f" CREATE INDEX change_event_notice ON {changes}.change_event ({POSITION})"
        " WHERE event_type = 'withdrawal';"
        f" ALTER TABLE {changes}.feed_state ADD COLUMN issuer_since_revision bigint"
        " CHECK (issuer_since_revision > 0), ADD COLUMN issuer_since_at timestamptz;"
        f" CREATE INDEX published_state_authority ON {changes}.published_state"
        " ((projection ->> 'authority_id')) WHERE visible"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, changes = names()
    state = ns.qualified(conn, "changes", "feed_state")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {state} WHERE issuer_since_revision IS NOT NULL)")):
        raise RuntimeError(
            "Changes are recorded with their authority; turn the filter off instead of downgrading"
        )
    op.execute(
        f"DROP INDEX {changes}.published_state_authority;"
        f" ALTER TABLE {changes}.feed_state DROP COLUMN issuer_since_revision, DROP COLUMN issuer_since_at;"
        f" DROP INDEX {changes}.change_event_notice; DROP INDEX {changes}.change_event_prev_issuer;"
        f" DROP INDEX {changes}.change_event_issuer;"
        f" ALTER TABLE {changes}.change_event DROP COLUMN issuer_id, DROP COLUMN prev_issuer_id"
    )
