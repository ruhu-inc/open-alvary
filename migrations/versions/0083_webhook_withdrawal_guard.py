"""A webhook is attached only to a monitor that hears of withdrawals (M11a, the webhook guard).

A monitor that lists kinds of change and leaves out withdrawals would let an endpoint keep a copy of a
text after it was withdrawn. New attachments of that kind are refused from now on (changes.webhooks).
The ones that already exist are paused here, each on its own row: the monitor's filters are not
widened, no other attachment is touched, and the endpoint's owner is asked to add withdrawals to the
monitor or to choose another one, either of which resumes it.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None


def schema():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn.dialect.identifier_preparer.quote_identifier(ns.schema("accounts"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    a = schema()
    op.execute(
        f"ALTER TABLE {a}.webhook_endpoint_watch ADD COLUMN paused_at timestamptz,"
        " ADD COLUMN paused_reason text CHECK (paused_reason IN ('withdrawal_required')),"
        " ADD CONSTRAINT webhook_endpoint_watch_paused CHECK ((paused_at IS NULL) = (paused_reason IS NULL));"
        f" UPDATE {a}.webhook_endpoint_watch x SET paused_at = statement_timestamp(),"
        f" paused_reason = 'withdrawal_required' FROM {a}.watch w WHERE w.id = x.watch_id"
        " AND jsonb_typeof(w.filters -> 'type') = 'array' AND jsonb_array_length(w.filters -> 'type') > 0"
        " AND NOT (w.filters -> 'type') ? 'withdrawal'"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    a = schema()
    conn = op.get_bind()
    # A paused attachment would start sending again, to a monitor that does not hear of withdrawals (W17).
    op.execute(f"LOCK TABLE {a}.webhook_endpoint_watch IN ACCESS EXCLUSIVE MODE")
    paused = conn.scalar(text(f"SELECT count(*) FROM {a}.webhook_endpoint_watch WHERE paused_at IS NOT NULL"))
    if paused:
        raise RuntimeError(
            f"{paused} webhook attachments are paused and would resume without the guard: detach them or"
            " add withdrawals to their monitors before downgrading"
        )
    op.execute(
        f"ALTER TABLE {a}.webhook_endpoint_watch DROP CONSTRAINT webhook_endpoint_watch_paused,"
        " DROP COLUMN paused_reason, DROP COLUMN paused_at"
    )
