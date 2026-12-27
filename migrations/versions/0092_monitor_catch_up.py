"""A resumed monitor can catch up on up to seven days, and an email can say that nothing matched (M11).

``watch.replay_from`` and ``replay_through`` are the publication revisions a resumed monitor still has to
be matched against, after the first and up to the second; the worker moves the first on and clears both
when it is done. ``notification_pref.status_email`` is the person's own choice, off unless they make it."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return None
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return ns.qualified(conn, "accounts", "watch"), ns.qualified(conn, "accounts", "notification_pref")


def upgrade():
    if tables := _tables():
        watch, preferences = tables
        op.execute(
            f"ALTER TABLE {watch} ADD COLUMN replay_from bigint, ADD COLUMN replay_through bigint,"
            " ADD CONSTRAINT watch_replay CHECK ((replay_from IS NULL) = (replay_through IS NULL)"
            " AND replay_from < replay_through)"
        )
        op.execute(f"ALTER TABLE {preferences} ADD COLUMN status_email boolean NOT NULL DEFAULT false")


def downgrade():
    if tables := _tables():
        watch, preferences = tables
        op.execute(f"ALTER TABLE {preferences} DROP COLUMN status_email")
        op.execute(
            f"ALTER TABLE {watch} DROP CONSTRAINT watch_replay, DROP COLUMN replay_from, DROP COLUMN replay_through"
        )
