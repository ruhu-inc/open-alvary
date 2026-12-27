"""What the monitors' worker is doing, as one line of figures at the end of each run (changes-contracts.md,
Operations). Counts and ages only: no filter, name, address, link or secret."""

import json
import sys

from sqlalchemy import text

from accounts.store import Accounts
from changes.feed import namespace
from changes.limits import LAG_WARNING


def measure(accounts: Accounts) -> dict:
    """The change log's last day, how far matching is behind it, and what waits to be sent."""
    with accounts.engine.connect() as conn:
        accounts._require_instance(conn)
        events = namespace(conn).qualified(conn, "changes", "change_event")

        def counts(sql: str) -> dict:
            return {name: number for name, number in conn.execute(text(sql))}

        waiting, oldest = conn.execute(
            text(
                "SELECT count(*), extract(epoch FROM statement_timestamp() - min(created_at))"
                f" FROM {accounts._t(conn, 'webhook_delivery')} WHERE state = 'pending'"
            )
        ).one()
        # The oldest change not matched yet. With none, matching is not behind however quiet the day.
        lag = conn.scalar(
            text(
                f"SELECT extract(epoch FROM statement_timestamp() - min(e.committed_at)) FROM {events} e,"
                f" {accounts._t(conn, 'matcher_checkpoint')} c WHERE (e.publication_revision, e.event_id,"
                " e.event_revision) > (c.publication_revision, c.event_id, c.event_revision)"
            )
        )
        day = "statement_timestamp() - interval '24 hours'"
        return {
            "events_24h": counts(
                f"SELECT event_type, count(*) FROM {events} WHERE committed_at > {day} GROUP BY 1"
            ),
            "matcher_lag_seconds": round(lag or 0),
            "catching_up": conn.scalar(
                text(f"SELECT count(*) FROM {accounts._t(conn, 'watch')} WHERE replay_from IS NOT NULL")
            ),
            "digests_24h": counts(
                f"SELECT outcome, count(*) FROM {accounts._t(conn, 'digest')} WHERE window_end > {day} GROUP BY 1"
            ),
            "webhooks_24h": counts(
                f"SELECT state, count(*) FROM {accounts._t(conn, 'webhook_delivery')}"
                f" WHERE created_at > {day} GROUP BY 1"
            ),
            "webhook_queue": waiting,
            "webhook_queue_age_seconds": round(oldest or 0),
        }


def report(accounts: Accounts, out=None) -> dict:
    """Print the figures as one line of JSON, as a warning where matching is behind."""
    found = measure(accounts)
    late = found["matcher_lag_seconds"] > LAG_WARNING.total_seconds()
    line = {"severity": "WARNING" if late else "INFO", "message": "changes metrics", **found}
    print(json.dumps(line), file=out or sys.stdout)
    return found
