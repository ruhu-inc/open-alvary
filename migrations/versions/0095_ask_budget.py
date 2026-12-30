"""Short Ask reservations and a shared daily total for failed answers."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None

RESOURCE_HASH = "ef7381e09b473398dd82b47aa5599be9daf42e5ccd09b1d476476c6c2b8556c0"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0095", RESOURCE_HASH, ())


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    pending = ns.qualified(conn, "accounts", "ask_pending")
    failed = ns.qualified(conn, "accounts", "ask_failed_day")
    if conn.scalar(
        text(
            f"SELECT EXISTS(SELECT 1 FROM {pending} WHERE expires_at > now())"
            f" OR EXISTS(SELECT 1 FROM {failed} WHERE day >= (now() AT TIME ZONE 'UTC')::date)"
        )
    ):
        raise RuntimeError("Wait for outstanding answers and the daily spending window to end.")
    remove_new(conn, ns, "v0095", RESOURCE_HASH)
