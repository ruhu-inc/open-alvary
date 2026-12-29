"""The assistant's monthly allowance (owner, 2026-12-29): accounts.ask_usage_day.

A row counts one person's answered messages in one organisation on one UTC day, and what the models charged for
them. accounts/assistant.py adds a month's rows up against the plan's allowance. It holds nothing anyone wrote.
Rows go after two years, like usage_day (accounts.privacy purge). The logins reach the table once
rights/logins.py names it (the migrate job's last step).

Numbered 0080 because 0068 to 0079 are taken by work not yet merged; once that is, down_revision becomes 0079.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0080"
down_revision = "0067"
branch_labels = None
depends_on = None

RESOURCE_HASH = "0ddd758da80cffedb015cccfef6757315aed52f3df35b47e80807e9566725a76"


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0080", RESOURCE_HASH, ())


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'ask_usage_day')})")):
        raise RuntimeError(
            "People have used the assistant; a downgrade would give this month's allowance again"
        )
    remove_new(conn, ns, "v0080", RESOURCE_HASH)
