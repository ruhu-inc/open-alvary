"""Record mail suppression even when email remains opted in."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None
RESOURCE_HASH = "baccad0af64a4b67e96a72b7b00e21813203dbc8898365c2647387d0edc78e99"


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        install_new(conn, ns, "v0071", RESOURCE_HASH, ())


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        remove_new(conn, ns, "v0071", RESOURCE_HASH)
