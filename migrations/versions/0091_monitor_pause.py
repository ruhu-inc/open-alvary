"""Record a paused monitor for recovery (M11 T9)."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None
RESOURCE_HASH = "2634196a0b8dc42897a03a275ac0f10ac2fb635287e58b9eadc528ff9ee3a10c"


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0091", RESOURCE_HASH, ())


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        remove_new(conn, ns, "v0091", RESOURCE_HASH)
