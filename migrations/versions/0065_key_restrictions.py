"""Restrictions on one key (docs/architecture/projects-in-organisations-plan.md 6.5, phase 7; owner,
2026-12-09).

accounts.api_key gains classes (REST or MCP; NULL, every class) and networks (up to 10 client ranges; NULL,
anywhere), set when a key is made and kept on rotation. policy.check_credential(jsonb) is replaced so it
returns them with the key; signature, owner and grants stay. A project's own restrictions live in
project.restrictions (migration 0063) and need no change here.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install, install_new, remove_new

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

RESOURCE_HASH = "1e01342aa54c8cc8a4be98014f2b478dd4888d840d6b9e1aa4c8bc20567530e0"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    install_new(conn, ns, "v0065", RESOURCE_HASH, ())
    install(conn, ns, "v0065", RESOURCE_HASH)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    qualified = ns.qualified(conn, "accounts", "api_key")
    if conn.scalar(
        text(f"SELECT EXISTS(SELECT 1 FROM {qualified} WHERE classes IS NOT NULL OR networks IS NOT NULL)")
    ):
        raise RuntimeError("Keys carry restrictions; a downgrade would widen them")
    install(conn, ns, "v0065", RESOURCE_HASH, downgrade=True)
    remove_new(conn, ns, "v0065", RESOURCE_HASH)
