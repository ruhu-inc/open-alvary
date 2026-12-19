"""Atomic account and subscription restrictions, separate allocator and shared journal."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None
RESOURCE_HASH = "3aea5d63bc4e91458789cbd8bf796322bcc118df439fdfc2b23b8296284dd71a"
GUARD_GRANTS = ("GRANT SELECT, UPDATE ON {{policy}}.account_revision TO {{role_guard}}",)


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0068", RESOURCE_HASH, ("account_revision",), GUARD_GRANTS)


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        allocator = ns.qualified(conn, "policy", "account_revision")
        if conn.scalar(text(f"SELECT revision FROM {allocator} WHERE singleton FOR UPDATE")) != 0:
            raise RuntimeError("Account restrictions exist. Preserve the allocation and journal history.")
        remove_new(conn, ns, "v0068", RESOURCE_HASH)
