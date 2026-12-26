"""Bind queued ordinary matches to the original attachment, independent of reference consent.

The private inbox proof includes this UUID and the endpoint address revision. An older
ordinary match lacking a proof is withheld. Downgrading and reattaching must never
give pending or replayed messages a new authority.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def _accounts():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn.dialect.identifier_preparer.quote_identifier(ns.schema("accounts"))


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            f"ALTER TABLE {_accounts()}.webhook_endpoint_watch"
            " ADD COLUMN attachment_id uuid NOT NULL DEFAULT gen_random_uuid()"
        )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    a = _accounts()
    op.execute(f"LOCK TABLE {a}.webhook_endpoint_watch, {a}.inbox_item IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        text(f"SELECT EXISTS(SELECT 1 FROM {a}.inbox_item WHERE match_reasons ? 'attachments')")
    ):
        raise RuntimeError("Keep 0089 while inbox matches depend on webhook attachments.")
    op.execute(f"ALTER TABLE {a}.webhook_endpoint_watch DROP COLUMN attachment_id")
