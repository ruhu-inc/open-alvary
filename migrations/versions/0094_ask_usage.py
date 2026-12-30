"""The assistant's monthly allowance (owner, 2026-12-29): accounts.ask_usage_day.

A row counts one person's answered messages in one organisation on one UTC day, and what the models charged for
them. accounts/assistant.py adds a month's rows up against the plan's allowance. It holds nothing anyone wrote.
Rows go after two years, like usage_day (accounts.privacy purge). The logins reach the table once
rights/logins.py names it (the migrate job's last step).

Numbered 0080 on its own branch, and 0094 since the two were merged: it had run on no shared database.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None

RESOURCE_HASH = "52fd2f510ba42c74bb8c1ec0968d2044d7696645eb2d4f6856fe93a580db9ab3"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0094", RESOURCE_HASH, ())


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'ask_usage_day')})")):
        raise RuntimeError(
            "People have used the assistant; a downgrade would give this month's allowance again"
        )
    remove_new(conn, ns, "v0094", RESOURCE_HASH)
