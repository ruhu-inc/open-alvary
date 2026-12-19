"""Keep restored identities with uncertain closure history out of ordinary reactivation."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None
RESOURCE_HASH = "0dfd450083fc8d2e2af1b26c2bade484353952979e1e5dcb2ef998958481e6ad"
GRANTS = ("GRANT SELECT ON {{policy}}.account_recovery_hold TO {{role_guard}}",)


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0070", RESOURCE_HASH, ("account_recovery_hold",), GRANTS)


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        table = ns.qualified(conn, "policy", "account_recovery_hold")
        conn.execute(text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE"))
        if conn.scalar(text(f"SELECT EXISTS(SELECT FROM {table})")):
            raise RuntimeError("Reconcile account restrictions before dropping recovery protection.")
        remove_new(conn, ns, "v0070", RESOURCE_HASH)
