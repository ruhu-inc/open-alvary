"""Agreements to buy a plan, kept while the plan runs and six years after."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None

RESOURCE_HASH = "56685564b4955c7f2f8a4b0b8dd305f32d8c10ae53fa179e2ce9334028a32ac4"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0096", RESOURCE_HASH, ())


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(
        text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'billing_agreement')})")
    ):
        raise RuntimeError("Agreements to buy a plan are recorded; they would be lost.")
    remove_new(conn, ns, "v0096", RESOURCE_HASH)
