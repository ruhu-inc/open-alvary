"""Record project, key, invitation and entitlement restrictions for recovery."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None
RESOURCE_HASH = "48400149e4747ba6e79efed969b3d3ebf49a6a7b442e48e17b4440b2a200e46d"


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0072", RESOURCE_HASH, ())


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        remove_new(conn, ns, "v0072", RESOURCE_HASH)
