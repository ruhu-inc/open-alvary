"""Deleting a key (owner, 2026-12-14): accounts.api_key and accounts.admin_key gain deleted_at.

A deleted key is revoked first and leaves the console's lists; its row stays for the audit log, its usage and
a rotated key's predecessor. The credential checks need no change: they already refuse a revoked key. The
service login may read and set the column (rights/logins.py); provision-role applies that before the image
that reads it.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None

RESOURCE_HASH = "e923bd63c73568d2a08cb7a617181b239f40ae8c549350bfd75e65b355e496bd"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0067", RESOURCE_HASH, ())


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    for table in ("api_key", "admin_key"):
        qualified = ns.qualified(conn, "accounts", table)
        if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {qualified} WHERE deleted_at IS NOT NULL)")):
            raise RuntimeError("Keys were deleted; a downgrade would list them again")
    remove_new(conn, ns, "v0067", RESOURCE_HASH)
