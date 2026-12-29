"""The watch worker (SUB C2, C3, changes-contracts.md): match new changes to watches, send digests,
deliver webhooks, apply plan limits. Run every 5 minutes (D19) as a scheduled job; each step holds an advisory lock,
so overlapping runs wait instead of doubling work. At-least-once: matches collapse on their key,
digests on (person, cadence, window start).

  python -m changes.worker run            match, then digests, then plan limits
  python -m changes.worker confirm-epoch  after a feed reset, continue matching from the new epoch
"""

import argparse
import json
import logging
import os
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from accounts import mail
from accounts.ids import new_id
from accounts.store import AccountError, Accounts
from changes import metrics, series, webhooks
from changes.digests import PER_EMAIL as PER_EMAIL
from changes.digests import Digests
from changes.digests import last_send as last_send
from changes.digests import local_instant as local_instant
from changes.feed import Feed, _Visibility
from changes.limits import BATCH, PER_RUN
from changes.watches import plan_limits, stored_filters

log = logging.getLogger("open_alvary.changes.worker")
LAST_ID = "ffffffff-ffff-ffff-ffff-ffffffffffff"  # after every change of its revision


class EpochChanged(RuntimeError):
    pass


def match(accounts: Accounts, now: datetime | None = None) -> int:
    """Append inbox items for changes committed since the checkpoint; returns how many. A pass that
    reaches the end of the change log records when it began (``completed_through_at``): every change
    committed before then is matched, which is what lets a digest window close (changes.digests).
    ``now`` stands for that moment in tests."""
    matched = 0
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        began = now or conn.scalar(text("SELECT transaction_timestamp()"))
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:matcher', 0))"))
        checkpoint_table = accounts._t(conn, "matcher_checkpoint")
        feed = Feed(conn, None)
        epoch = feed.state()["epoch"]
        checkpoint = conn.execute(text(f"SELECT * FROM {checkpoint_table}")).mappings().first()
        if checkpoint is None:
            # The first run starts where the oldest active monitor does, and now where there is none: a
            # monitor made before the matcher first ran misses nothing recorded since (AG-WHOLE-10).
            oldest = conn.scalar(
                text(f"SELECT min(start_revision) FROM {accounts._t(conn, 'watch')} WHERE state = 'active'")
            )
            conn.execute(
                text(
                    f"INSERT INTO {checkpoint_table} (epoch, publication_revision, event_id, event_revision,"
                    " completed_through_at) VALUES (:e, :r, :id, 2147483647, NULL)"
                ),
                {
                    "e": epoch,
                    "r": feed.high() if oldest is None else min(oldest, feed.high()),
                    "id": "ffffffff-ffff-ffff-ffff-ffffffffffff",
                },
            )
            checkpoint = conn.execute(text(f"SELECT * FROM {checkpoint_table}")).mappings().one()
        if checkpoint["epoch"] != epoch:
            raise EpochChanged("The change feed was reset: run `python -m changes.worker confirm-epoch`")
        position = (checkpoint["publication_revision"], checkpoint["event_id"], checkpoint["event_revision"])
        high = feed.high()
        # Monitors of an organisation that is suspended or deleted match nothing, nor does a private
        # monitor whose owner has left the organisation (findings 2026-11-16, item 9).
        watches = [
            dict(w)
            for w in conn.execute(
                text(
                    f"SELECT w.id, w.filters, w.start_revision, w.matcher_revision, w.replay_from,"
                    f" w.replay_through FROM {accounts._t(conn, 'watch')} w"
                    f" JOIN {accounts._t(conn, 'organisation')} o ON o.id = w.organisation_id"
                    f" WHERE w.state = 'active' AND o.state IN {MONITORING}"
                    " AND (w.visibility = 'organisation' OR EXISTS (SELECT 1 FROM"
                    f" {accounts._t(conn, 'membership')} c WHERE c.organisation_id = w.organisation_id"
                    " AND c.person_id = w.owner_person_id))"
                )
            ).mappings()
        ]
        for watch in watches:
            watch["parsed"] = feed.resolve(stored_filters(watch["filters"]))
        # While the filter by series is switched off, monitors that follow a series match nothing, and
        # nothing of that time is sent to them later (CHANGES_COLLECTION_FILTER; the period is kept).
        # When the matcher is first to see the switch off, pause at the last
        # completed position, including unprocessed backlog in the recovery link.
        # An earlier writer may already have recorded a more precise boundary.
        events_table = accounts.namespace.qualified(conn, "changes", "change_event")
        boundary = high
        if not series.serving():
            boundary = position[0]
            if boundary and conn.scalar(
                text(
                    f"SELECT EXISTS (SELECT 1 FROM {events_table} WHERE publication_revision = :r"
                    " AND (event_id, event_revision) > (:e, :v))"
                ),
                {"r": boundary, "e": position[1], "v": position[2]},
            ):
                boundary -= 1  # the matcher stopped part-way through this revision
        series.note_serving(conn, boundary)
        off = [(w["from_revision"], w["to_revision"]) for w in series.windows(conn)["filter_off"]]

        def paused(revision: int) -> bool:
            return any(start < revision and (end is None or revision <= end) for start, end in off)

        endpoints = webhooks.attached(conn, accounts)  # C3: matches also go to these
        consents = webhooks.reference_consents(conn, accounts)  # and references, only under these
        visible, scanned, reached_end = _Visibility(conn), 0, False

        def tell(event: dict, watches: list[dict]) -> int:
            """Match one change against these monitors: an inbox item, and a delivery, for each it matches."""
            count = 0
            shown = feed.project(event, visible) if watches else None
            if shown is None:
                return 0
            event["series_routes"] = visible.series_of(event)["any"]
            held = paused(event["publication_revision"])
            for watch in watches:
                parsed = watch["parsed"]
                if event["publication_revision"] <= watch["start_revision"]:
                    continue
                # A notice that goes to everyone goes to a monitor of a series too, pause or not:
                # its reader may hold a copy of what was withdrawn (W08).
                if held and parsed.collection and not series.notice(event):
                    continue
                # The keyword is asked of the change as it is served, never of what it hides (W06).
                reasons = parsed.matches(event, shown)
                if reasons is None:
                    continue
                # What the match rested on, kept with it and asked again before it is told (W07).
                kept = {"matched": reasons, "matcher_revision": watch["matcher_revision"]}
                if "collection" in reasons:
                    kept["collection"] = sorted(
                        set(parsed.series_real or parsed.collection) & set(event["series_routes"])
                    )
                if "q" in reasons:
                    kept["q"] = parsed.q
                if watch["id"] in endpoints and event["event_type"] not in webhooks.OPT_IN:
                    kept["attachments"] = endpoints[watch["id"]]
                webhooks.enqueue(conn, accounts, watch["id"], event, endpoints, consents)
                count += conn.execute(
                    text(
                        f"INSERT INTO {accounts._t(conn, 'inbox_item')} (id, watch_id, event_id,"
                        " event_revision, match_reasons) VALUES (:id, :w, :e, :v, CAST(:r AS jsonb))"
                        " ON CONFLICT (watch_id, event_id, event_revision) DO NOTHING"
                    ),
                    {
                        "id": new_id("inb"),
                        "w": watch["id"],
                        "e": event["event_id"],
                        "v": event["event_revision"],
                        "r": json.dumps(kept),
                    },
                ).rowcount
            return count

        def scan(low: tuple, high: int):
            """The changes after ``low`` up to revision ``high``, a batch in the log's order."""
            rows = (
                conn.execute(
                    text(
                        f"SELECT * FROM {events_table} WHERE (publication_revision, event_id, event_revision)"
                        " > (:r, :e, :v) AND publication_revision <= :h"
                        " ORDER BY publication_revision, event_id, event_revision LIMIT :n"
                    ),
                    {"r": low[0], "e": low[1], "v": low[2], "h": high, "n": BATCH},
                )
                .mappings()
                .all()
            )
            visible.prepare_series(rows)  # each change's routes, once for the batch
            return rows

        while scanned < PER_RUN:
            rows = scan(position, high)
            for row in rows:
                matched += tell(dict(row), watches)
                position = (row["publication_revision"], row["event_id"], row["event_revision"])
            scanned += len(rows)
            if len(rows) < BATCH:
                reached_end = True
                break
        matched += catch_up(conn, accounts, watches, scan, tell, PER_RUN - scanned)
        # An idle pass completes too. One that stopped at its limit leaves work behind and does not; nor
        # does a pass that began before another already recorded move the mark back.
        conn.execute(
            text(
                f"UPDATE {checkpoint_table} SET publication_revision = :r, event_id = :e, event_revision = :v,"
                " updated_at = statement_timestamp(), completed_through_at = CASE WHEN :done THEN"
                " greatest(completed_through_at, CAST(:began AS timestamptz)) ELSE completed_through_at END"
            ),
            {"r": position[0], "e": position[1], "v": position[2], "done": reached_end, "began": began},
        )
    return matched


def catch_up(conn, accounts: Accounts, watches: list[dict], scan, tell, room: int) -> int:
    """Match resumed monitors against what passed while they were paused (SUB-03), in what is left of the
    run: new changes come first. Whole publications at a time, so a monitor's place is a revision; one
    not finished goes on from there at the next run."""
    matched = 0
    for watch in sorted((w for w in watches if w["replay_from"] is not None), key=lambda w: w["replay_from"]):
        place, done, at = (watch["replay_from"], LAST_ID, 2147483647), watch["replay_from"], None
        finished = False
        # A publication is never left half gone over, however large, or its monitor would not move on.
        while room > 0 or done == watch["replay_from"]:
            rows = scan(place, watch["replay_through"])
            for row in rows:
                if at is not None and row["publication_revision"] != at:
                    done = at
                at = row["publication_revision"]
                matched += tell(dict(row), [watch])
                place = (row["publication_revision"], row["event_id"], row["event_revision"])
            room -= len(rows)
            if len(rows) < BATCH:
                finished = True
                break
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'watch')} SET replay_from = :r, replay_through = :t WHERE id = :w"
            ),
            {
                "w": watch["id"],
                "r": None if finished else done,
                "t": None if finished else watch["replay_through"],
            },
        )
        if room <= 0:
            break
    return matched


def confirm_epoch(accounts: Accounts) -> None:
    """After a feed reset: continue from the new epoch's current end. Changes lost with the
    restore are not notified (SUB recovery)."""
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        feed = Feed(conn, None)
        conn.execute(text(f"DELETE FROM {accounts._t(conn, 'matcher_checkpoint')}"))
        conn.execute(
            text(
                f"INSERT INTO {accounts._t(conn, 'matcher_checkpoint')} (epoch, publication_revision, event_id,"
                " event_revision, completed_through_at) VALUES (:e, :r, :id, 2147483647, transaction_timestamp())"
            ),
            {"e": feed.state()["epoch"], "r": feed.high(), "id": "ffffffff-ffff-ffff-ffff-ffffffffffff"},
        )


# ---------- digests ----------
MONITORING = webhooks.MONITORING


def digests(
    accounts: Accounts, mailer: mail.Mailer, base: str, now: datetime | None = None, sealer=None
) -> int:
    """Close each person's digest window that is due, and those a crash left open (changes.digests);
    returns how many emails were handed to the provider. ``sealer`` keeps an email's links so that the
    same email can be sent again after a crash; without one, a window that may have been sent is not
    sent again."""
    if sealer is None:
        sealer = webhooks.Sealer.from_environment()
    return Digests(accounts, mailer, base, sealer).run(now or datetime.now(UTC))


# ---------- plan limits ----------
def enforce_limits(accounts: Accounts, mailer: mail.Mailer, base: str) -> int:
    """After a plan goes down, pause the newest watches above its limit and tell the owners."""
    paused_total = 0
    with accounts.engine.connect() as conn:
        accounts._require_instance(conn)
        organisations = conn.execute(
            text(
                f"SELECT organisation_id, count(*) FROM {accounts._t(conn, 'watch')} WHERE state = 'active' GROUP BY 1"
            )
        ).all()
    for organisation_id, active in organisations:
        with accounts.engine.begin() as conn:
            accounts._require_instance(conn)
            limit = plan_limits(accounts.access(organisation_id, conn))["watches"]
            if active <= limit:
                continue
            paused = conn.execute(
                text(
                    f"UPDATE {accounts._t(conn, 'watch')} SET state = 'paused', paused_at = statement_timestamp(),"
                    " revision = revision + 1 WHERE id IN (SELECT id FROM"
                    f" {accounts._t(conn, 'watch')} WHERE organisation_id = :o AND state = 'active'"
                    " ORDER BY created_at DESC LIMIT :n)"
                ),
                {"o": organisation_id, "n": active - limit},
            ).rowcount
            accounts._audit(
                conn,
                ("system", "watch-limits"),
                "watch.paused",
                organisation=organisation_id,
                summary={"count": paused},
            )
            paused_total += paused
        notice = accounts.notice_recipients(organisation_id)
        for to in notice["to"]:
            message = mail.watches_paused(to, notice["organisation"], paused, base)
            webhooks.send_notice(
                mailer,
                message,
                lambda addr=to, org_id=organisation_id: webhooks.notice_allowed(accounts, org_id, addr),
            )
    return paused_total


def purge(accounts: Accounts) -> int:
    """Retention (changes-contracts.md, privacy notice): matches 400 days, digest records 30 days,
    unsubscribe links when they expire."""
    removed = 0
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        for table, condition in (
            ("inbox_item", "matched_at < statement_timestamp() - interval '400 days'"),
            ("digest", "expires_at < statement_timestamp()"),
            ("unsubscribe_token", "expires_at < statement_timestamp()"),
            ("webhook_delivery", "created_at < statement_timestamp() - interval '7 days'"),
        ):
            removed += conn.execute(
                text(f"DELETE FROM {accounts._t(conn, table)} WHERE {condition}")
            ).rowcount
    return removed


def expire(accounts: Accounts) -> int:
    """Record withdrawals caused by expired rights reviews (changes.record.expired), before matching,
    so watches and webhooks hear of them in the same run."""
    from api import text_index
    from api.store import check_legacy_authority
    from changes.record import expired

    with accounts.engine.begin() as conn:
        # The scheduled worker may not mutate a restored copy, even before
        # matching. Rights policy and independent withdrawals remain in force.
        accounts._require_instance(conn)
        check_legacy_authority(conn, write=False)
        text_index.ensure(conn)  # a deployment's first run builds the section index if no write has
        return expired(conn)


def delivering() -> bool:
    """Whether anything is sent. ``ALVARY_CHANGES_DELIVERY=off`` stops every digest and webhook at once;
    matching goes on, so each inbox stays complete. A webhook delivery held for longer than a day is given
    up as any other is, and a digest due meanwhile is prepared when sending is on again."""
    return os.getenv("ALVARY_CHANGES_DELIVERY", "on").strip().lower() != "off"


class StepsFailed(RuntimeError):
    """Raised after every step has had its turn, so the job is marked failed (and alerts) while one
    step's failure never stops the others."""


def run(accounts: Accounts, mailer: mail.Mailer, base: str, hooks: "webhooks.Webhooks | None" = None) -> dict:
    hooks = hooks or webhooks.Webhooks(accounts)
    steps = [
        ("expired", lambda: expire(accounts)),
        ("matched", lambda: match(accounts)),
    ]
    if not delivering():
        # Nor are plan limits applied: pausing a monitor mails its owners, and nobody is paused untold.
        log.warning("Digests, webhooks and plan limits are off: ALVARY_CHANGES_DELIVERY is off")
    else:
        steps.append(("digests", lambda: digests(accounts, mailer, base)))
        if webhooks.Sealer.from_environment() is not None or hooks._sealer is not None:
            steps.append(("webhooks", lambda: webhooks.deliver(accounts, hooks, mailer, base)))
        else:
            log.warning("Webhook delivery is off: ALVARY_WEBHOOK_KEYS is not set")
        steps.append(("paused", lambda: enforce_limits(accounts, mailer, base)))
    steps.append(("purged", lambda: purge(accounts)))
    result, failed = {}, []
    for name, step in steps:
        try:
            result[name] = step()
        except Exception as exc:
            # A recovery fence or stale
            # checkpoint must stop all subsequent delivery steps.
            if isinstance(exc, EpochChanged) or (
                isinstance(exc, AccountError) and exc.code == "temporarily_unavailable"
            ):
                raise
            log.exception("The worker's %s step failed", name)
            failed.append(name)
    try:
        metrics.report(accounts)
    except Exception:
        log.exception("The worker's metrics could not be read")
    if failed:
        raise StepsFailed(f"Steps failed: {', '.join(failed)}; the others ran: {result}")
    return result


def accounts_for(engine: Engine) -> Accounts:
    from rights.database import PolicyNamespace

    with engine.connect() as conn:
        return Accounts(engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))


def main(argv=None) -> int:
    from api.store import engine_for

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=["run", "confirm-epoch", "purge"])
    args = parser.parse_args(argv)
    accounts = accounts_for(engine_for())
    if args.command == "confirm-epoch":
        confirm_epoch(accounts)
        print("Matching continues from the new feed epoch")
        return 0
    if args.command == "purge":
        print(f"Purged {purge(accounts)} expired rows")
        return 0
    base = os.getenv("ALVARY_CONSOLE_BASE_URL", "https://open.alvary.ai").rstrip("/")
    print(run(accounts, mail.Mailer.from_environment(), base))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
