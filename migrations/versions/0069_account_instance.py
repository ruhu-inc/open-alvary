"""Fence credentials in a copied database until restore recovery has run."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None
RESOURCE_HASH = "7d33392b92e875d1ef64f6c1b68e3992214476a07743f59bdb70fb82a79aff9d"
GRANTS = (
    "GRANT SELECT, INSERT ON {{policy}}.account_instance TO {{role_guard}}",
    "GRANT EXECUTE ON FUNCTION {{policy}}.accounts_permitted() TO {{role_serving}}",
)


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0069", RESOURCE_HASH, ("account_instance",), GRANTS)


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        if not conn.scalar(text(f"SELECT {ns.qualified(conn, 'policy', 'accounts_permitted')}()")):
            raise RuntimeError("Recover the copied database before changing its credential checks.")
        remove_new(conn, ns, "v0069", RESOURCE_HASH)
