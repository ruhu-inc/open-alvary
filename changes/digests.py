"""Daily and weekly digest email, sent so that a crash neither sends a window twice nor drops it without
a word (M11a, migration 0084).

A window is closed in four steps, each a short transaction or none:

1. Claim. One row is inserted for (person, cadence, window start); whoever inserts it holds the claim
   for a few minutes. A window is claimed only when matching has completed through its end.
2. Prepare, with no lock: read the person, their preferences and membership and every matched change
   as it may be shown now. Nothing to send closes the window as ``empty`` or ``suppressed``.
3. Write it down. Before any send, the claim records the changes, a fingerprint of the whole email, and
   the email's links sealed so the same email can be made again. A claim that was lost meanwhile writes
   nothing and sends nothing.
4. Send, fenced. Before every attempt, the retries inside the mailer included, the claim must still be
   held and the email must still be the one written down. Then the window is closed as ``sent`` or
   ``failed``.

A claim left behind by a crash is taken up by one worker at a time. If nothing was written down, no
email can have left: it starts again. If the email was written down, it may have reached the provider:
it is sent again only as exactly the same email under the same idempotency key, while that key is still
kept; otherwise the window closes as ``uncertain`` and is not sent. The inbox holds every match either
way. Email is never promised exactly once.
"""

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from accounts import mail
from accounts.ids import new_id
from accounts.store import Accounts
from changes import series
from changes.feed import Feed, _Visibility, keyword_stands
from changes.watches import Watches, current_match

log = logging.getLogger("open_alvary.changes.digests")
PER_EMAIL = 50  # D19 proposal
LEASE_SECONDS = 300  # longer than one run of the worker's job
MAX_ATTEMPTS = 3
# How long the same email may be sent again under its key: well inside the 24 hours the provider keeps
# an idempotency key. Past it, a window that may have been sent is never sent again.
HORIZON = timedelta(hours=12)
MONITORING = "('active', 'ownerless')"


class _Lost(Exception):
    """The claim was taken by another worker before this one wrote anything down."""


def local_instant(zone: ZoneInfo, day, minute: int) -> datetime:
    """The UTC instant of a local time; a time skipped by a clock change runs at the next valid
    minute, and a repeated time runs once (its first occurrence)."""
    naive = datetime.combine(day, time(minute // 60, minute % 60))
    for extra in range(0, 181):
        candidate = (naive + timedelta(minutes=extra)).replace(tzinfo=zone, fold=0)
        instant = candidate.astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == candidate.replace(tzinfo=None):
            return instant
    return naive.replace(tzinfo=zone).astimezone(UTC)


def last_send(zone: ZoneInfo, minute: int, weekday: int, cadence: str, now: datetime) -> datetime:
    """The most recent scheduled send at or before now."""
    today = now.astimezone(zone).date()
    for back in range(0, 9):
        day = today - timedelta(days=back)
        if cadence == "weekly" and day.isoweekday() != weekday:
            continue
        instant = local_instant(zone, day, minute)
        if instant <= now:
            return instant
    raise ValueError("No scheduled send found")


@dataclass
class Prepared:
    state: str  # send | empty | suppressed
    to: str | None = None
    groups: list = field(default_factory=list)  # (watch ID, watch name, events), in the email's order
    event_ids: list = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.event_ids)


def _still_members(accounts: Accounts, conn) -> str:
    """Joins that keep a monitor's matches (watch w, member m) to people still in its organisation, while
    that organisation is neither suspended nor deleted: a removed member gets no digest."""
    return (
        f" JOIN {accounts._t(conn, 'organisation')} o ON o.id = w.organisation_id AND o.state IN {MONITORING}"
        f" JOIN {accounts._t(conn, 'membership')} c ON c.organisation_id = w.organisation_id"
        " AND c.person_id = m.person_id AND (w.visibility = 'organisation' OR w.owner_person_id = m.person_id)"
    )


def prepare(accounts: Accounts, watches: Watches, conn, base: str, row) -> Prepared:
    """What the window's email would say now, read under today's permissions."""
    person_id, cadence = row["person_id"], row["cadence"]
    rows = conn.execute(
        text(
            f"SELECT w.id AS watch_id, w.name AS watch_name, w.organisation_id AS watch_organisation,"
            " w.filters AS watch_filters, w.start_revision AS watch_start, i.match_reasons, e.*"
            f" FROM {accounts._t(conn, 'inbox_item')} i"
            f" JOIN {accounts._t(conn, 'watch')} w ON w.id = i.watch_id"
            f" JOIN {accounts._t(conn, 'watch_member')} m ON m.watch_id = w.id AND m.person_id = :p"
            f"{_still_members(accounts, conn)}"
            f" JOIN {accounts.namespace.qualified(conn, 'changes', 'change_event')} e"
            " ON e.event_id = i.event_id AND e.event_revision = i.event_revision"
            " WHERE m.email = :c AND w.state = 'active' AND i.matched_at >= :s AND i.matched_at < :end"
            " AND i.matched_at >= m.created_at ORDER BY w.name, w.id, e.publication_revision, e.event_id"
        ),
        {"p": person_id, "c": cadence, "s": row["window_start"], "end": row["window_end"]},
    ).mappings()
    # Each watch's organisation, when keyed, is told of withdrawals what a keyed caller is.
    feeds = {keyed: Feed(conn, None, base, keyed=keyed) for keyed in (False, True)}
    visible, keyed_organisations = _Visibility(conn), {}
    groups: dict[str, tuple] = {}
    event_ids = []
    listed: dict[tuple, dict] = {}
    projected: dict[tuple, dict | None] = {}
    for found in rows:
        if not current_match(found, found["watch_start"]):
            continue
        # What a monitor matched by a series is listed only while that route may still be told.
        if not series.stands(conn, found, found["watch_filters"], found["match_reasons"]):
            continue
        organisation = found["watch_organisation"]
        if organisation not in keyed_organisations:
            keyed_organisations[organisation] = accounts.keyed(organisation, conn)
        once = (keyed_organisations[organisation], found["event_id"], found["event_revision"])
        if once not in projected:
            projected[once] = feeds[keyed_organisations[organisation]].project(dict(found), visible)
        event = projected[once]
        # A match by keyword is listed only while the change still shows the words it matched.
        if event is None or not keyword_stands(event, found["match_reasons"]):
            continue
        # A change that several of the person's monitors matched is listed once, under the first, which
        # names the others: a pack's monitors often match the same change.
        if once in listed:
            listed[once].setdefault("also_matched", []).append(found["watch_name"])
            continue
        if event is not None:
            listed[once] = event
            groups.setdefault(found["watch_id"], (found["watch_id"], found["watch_name"], []))[2].append(
                event
            )
            event_ids.append([str(found["event_id"]), found["event_revision"]])
    if not event_ids:
        return Prepared("empty")
    person = conn.execute(
        text(f"SELECT email FROM {accounts._t(conn, 'person')} WHERE id = :p AND state = 'active'"),
        {"p": person_id},
    ).first()
    prefs = watches.preferences(person_id)
    if person is None or not prefs["email_on"] or prefs["bounced"]:
        return Prepared("suppressed", event_ids=event_ids)
    return Prepared("send", person.email, list(groups.values()), event_ids)


def render(prepared: Prepared, cadence: str, base: str, tokens: dict[str, str]) -> mail.Message:
    """The email, with the unsubscribe links ``tokens`` gives: one per monitor shown, and "" for all."""
    shown, room = [], PER_EMAIL
    for watch_id, name, events in prepared.groups:
        some = events[:room]
        room -= len(some)
        if some:
            shown.append((name, some, f"{base}/console/unsubscribe/{tokens[watch_id]}"))
    stop_all = f"{base}/console/unsubscribe/{tokens['']}"
    return mail.digest(prepared.to, cadence, shown, prepared.total - (PER_EMAIL - room), base, stop_all)


def fingerprint(message: mail.Message, key: str) -> str:
    """One email, whole: its recipient, subject, headers and every word, and the key it is sent under."""
    whole = {
        "to": message.to,
        "subject": message.subject,
        "text": message.text,
        "headers": [list(h) for h in message.headers],
        "key": key,
    }
    return hashlib.sha256(json.dumps(whole, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _shown(prepared: Prepared) -> list[str]:
    room, found = PER_EMAIL, []
    for watch_id, _, events in prepared.groups:
        if room > 0:
            found.append(watch_id)
        room -= len(events)
    return found


# What a claim writes down before it hands a message over. While none of it is there and the claim says
# unattempted, nothing was sent; with any of it there, something may have been (T4, W15). The one proof,
# for a claim taken up again and for one with no attempts left.
WRITTEN_DOWN = ("request_fingerprint", "request_sealed", "event_ids")
NOTHING_HANDED_OVER = "handoff_state = 'unattempted' AND " + " AND ".join(
    f"{c} IS NULL" for c in WRITTEN_DOWN
)


class Digests:
    def __init__(self, accounts: Accounts, mailer, base: str, sealer=None):
        self.accounts, self.mailer, self.base, self.sealer = accounts, mailer, base, sealer
        self.watches = Watches(accounts)

    def _t(self, conn, name):
        return self.accounts._t(conn, name)

    # ---------- step 1: claim ----------
    def matched_through(self, conn, end: datetime) -> bool:
        """Whether matching has completed through ``end`` in the feed's current epoch. Matching passes run
        one at a time and stamp a match when they write it, so once a pass that began at or after
        ``end`` has committed, no match stamped before ``end`` is still unwritten."""
        checkpoint = conn.execute(
            text(f"SELECT epoch, completed_through_at FROM {self._t(conn, 'matcher_checkpoint')}")
        ).first()
        return (
            checkpoint is not None
            and checkpoint.completed_through_at is not None
            and checkpoint.epoch == Feed(conn, None).state()["epoch"]
            and checkpoint.completed_through_at >= end
        )

    def claim(self, person_id: str, cadence: str, start: datetime, end: datetime) -> dict | None:
        with self.accounts.engine.begin() as conn:
            self.accounts._require_instance(conn)
            if not self.matched_through(conn, end):
                return None
            row = (
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'digest')} (id, person_id, cadence, window_start, window_end,"
                        " event_count, outcome, claimed_at, attempt_lease_until, claim_token, attempts) VALUES"
                        " (:id, :p, :c, :s, :e, 0, 'claimed', statement_timestamp(), statement_timestamp()"
                        " + make_interval(secs => :lease), :token, 1)"
                        " ON CONFLICT (person_id, cadence, window_start) DO NOTHING RETURNING *"
                    ),
                    {
                        "id": new_id("dig"),
                        "p": person_id,
                        "c": cadence,
                        "s": start,
                        "e": end,
                        "lease": LEASE_SECONDS,
                        "token": uuid.uuid4(),
                    },
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    # ---------- steps 2 to 4 ----------
    def attempt(self, row: dict) -> str:
        """Take a held claim to its end, from wherever it stands. Returns its outcome, ``claimed`` when it
        is left for a later run, or ``lost`` when another worker holds it now."""
        key = f"digest/{row['id']}"
        try:
            return self._attempt(row, key)
        except _Lost:
            return "lost"

    def _attempt(self, row: dict, key: str) -> str:
        if row["handoff_state"] == "unattempted" and not any(row[k] is not None for k in WRITTEN_DOWN):
            # Nothing was written down, so nothing was sent: start afresh.
            with self.accounts.engine.begin() as conn:
                self.accounts._require_instance(conn)
                prepared = prepare(self.accounts, self.watches, conn, self.base, row)
                if prepared.state != "send":
                    return self._close(conn, row, prepared.state, prepared.total)
                tokens = {
                    w: self.watches.issue_token(conn, row["person_id"], w or None)
                    for w in [*_shown(prepared), ""]
                }
                message = render(prepared, row["cadence"], self.base, tokens)
                mark = fingerprint(message, key)
                held = conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'digest')} SET handoff_state = 'prepared', event_count = :n,"
                        " event_ids = CAST(:ids AS jsonb), request_fingerprint = :f, request_sealed = :sealed"
                        " WHERE id = :id AND claim_token = :token AND outcome = 'claimed'"
                        " AND attempt_lease_until > statement_timestamp()"
                    ),
                    {
                        "n": prepared.total,
                        "ids": json.dumps(prepared.event_ids),
                        "f": mark,
                        "sealed": self.sealer.seal(json.dumps(tokens)) if self.sealer else None,
                        "id": row["id"],
                        "token": row["claim_token"],
                    },
                ).rowcount
                if not held:
                    raise _Lost  # nothing is kept, the links made for it included
        elif (
            row["handoff_state"] == "prepared" and row["request_fingerprint"] and row["event_ids"] is not None
        ):
            # It may have reached the provider. Only the very same email may be sent again.
            tokens = self._unsealed(row)
            with self.accounts.engine.begin() as conn:
                self.accounts._require_instance(conn)
                if tokens is None or not self._within_horizon(conn, row):
                    return self._close(conn, row, "uncertain", row["event_count"])
                prepared = prepare(self.accounts, self.watches, conn, self.base, row)
                if prepared.state != "send":
                    return self._close(conn, row, "suppressed", prepared.total)
                if set(tokens) != {*_shown(prepared), ""}:
                    return self._close(conn, row, "uncertain", row["event_count"])
                message = render(prepared, row["cadence"], self.base, tokens)
                mark = row["request_fingerprint"]
                if fingerprint(message, key) != mark:
                    return self._close(conn, row, "uncertain", row["event_count"])
        else:
            # Half a record: whether it was sent cannot be told.
            with self.accounts.engine.begin() as conn:
                self.accounts._require_instance(conn)
                return self._close(conn, row, "uncertain", row["event_count"])
        return self._send(row, message, mark, key, tokens, prepared.total)

    def _send(self, row, message, mark, key, tokens, total) -> str:
        stopped = {}

        def allowed() -> bool:
            with self.accounts.engine.connect() as conn:
                self.accounts._require_instance(conn)
                if not self._held(conn, row) or not self._within_horizon(conn, row):
                    stopped["why"] = "lost"
                    return False
                again = prepare(self.accounts, self.watches, conn, self.base, row)
                same = (
                    again.state == "send"
                    and set(tokens) == {*_shown(again), ""}
                    and fingerprint(render(again, row["cadence"], self.base, tokens), key) == mark
                )
                if not same:
                    stopped["why"] = "suppressed" if again.state != "send" else "uncertain"
                    stopped["total"] = again.total
                return same

        answer = self.mailer.deliver(message, before_send=allowed, idempotency_key=key)
        if answer == "stopped" and stopped.get("why") == "lost":
            return "lost"
        if answer == "unknown":
            return "claimed"  # it may have arrived: the same email is tried again under the same key
        outcome = {"accepted": "sent", "refused": "failed"}.get(answer) or stopped["why"]
        with self.accounts.engine.begin() as conn:
            return self._close(conn, row, outcome, stopped.get("total", total))

    def _held(self, conn, row) -> bool:
        return bool(
            conn.scalar(
                text(
                    f"SELECT 1 FROM {self._t(conn, 'digest')} WHERE id = :id AND claim_token = :token"
                    " AND outcome = 'claimed' AND attempt_lease_until > statement_timestamp()"
                ),
                {"id": row["id"], "token": row["claim_token"]},
            )
        )

    def _within_horizon(self, conn, row) -> bool:
        return bool(
            conn.scalar(
                text(
                    f"SELECT statement_timestamp() - claimed_at <= :horizon FROM {self._t(conn, 'digest')}"
                    " WHERE id = :id"
                ),
                {"horizon": HORIZON, "id": row["id"]},
            )
        )

    def _unsealed(self, row) -> dict | None:
        """The links the email was written down with, or None when they cannot be had again."""
        if self.sealer is None or not row["request_sealed"]:
            return None
        try:
            tokens = json.loads(self.sealer.open(row["request_sealed"]))
        except Exception:
            return None
        return tokens if isinstance(tokens, dict) and "" in tokens else None

    def _close(self, conn, row, outcome: str, count: int) -> str:
        """End the window, if this claim still holds it. The sealed links go with it."""
        closed = conn.execute(
            text(
                f"UPDATE {self._t(conn, 'digest')} SET outcome = :o, event_count = :n, request_sealed = NULL"
                " WHERE id = :id AND claim_token = :token AND outcome = 'claimed'"
            ),
            {"o": outcome, "n": count, "id": row["id"], "token": row["claim_token"]},
        ).rowcount
        return outcome if closed else "lost"

    # ---------- claims left behind ----------
    def recover(self) -> list[str]:
        """Close claims that can be taken up no more, then take up, one at a time, each claim whose
        holder's time ran out. Returns the outcomes reached."""
        with self.accounts.engine.begin() as conn:
            self.accounts._require_instance(conn)
            # No attempts left: failed only on proof that nothing was handed over.
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'digest')} SET request_sealed = NULL, outcome = CASE WHEN"
                    f" {NOTHING_HANDED_OVER} THEN 'failed' ELSE 'uncertain' END WHERE outcome = 'claimed'"
                    " AND attempt_lease_until < statement_timestamp() AND attempts >= :max"
                ),
                {"max": MAX_ATTEMPTS},
            )
        outcomes = []
        while True:
            with self.accounts.engine.begin() as conn:
                self.accounts._require_instance(conn)
                table = self._t(conn, "digest")
                row = (
                    conn.execute(
                        text(
                            f"UPDATE {table} SET claim_token = :token, attempts = attempts + 1,"
                            " attempt_lease_until = statement_timestamp() + make_interval(secs => :lease)"
                            f" WHERE id = (SELECT id FROM {table} WHERE outcome = 'claimed'"
                            " AND attempt_lease_until < statement_timestamp() AND attempts < :max"
                            " ORDER BY claimed_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *"
                        ),
                        {"token": uuid.uuid4(), "lease": LEASE_SECONDS, "max": MAX_ATTEMPTS},
                    )
                    .mappings()
                    .first()
                )
            if row is None:
                return outcomes
            outcomes.append(self.attempt(dict(row)))

    # ---------- a run ----------
    def run(self, now: datetime) -> int:
        """Take up what was left behind, then close each person's window that is due. Returns how many
        emails were handed to the provider."""
        sent = self.recover().count("sent")
        with self.accounts.engine.connect() as conn:
            self.accounts._require_instance(conn)
            people = conn.execute(
                text(
                    f"SELECT DISTINCT m.person_id, m.email AS cadence FROM {self._t(conn, 'watch_member')} m"
                    f" JOIN {self._t(conn, 'watch')} w ON w.id = m.watch_id{_still_members(self.accounts, conn)}"
                    " WHERE m.email <> 'off' AND w.state = 'active'"
                )
            ).all()
        for person_id, cadence in people:
            window = self.window(person_id, cadence, now)
            claimed = window and self.claim(person_id, cadence, *window)
            if claimed:
                sent += self.attempt(claimed) == "sent"
        return sent

    def window(self, person_id: str, cadence: str, now: datetime) -> tuple[datetime, datetime] | None:
        """The window to close: from the end of the last one to the most recent scheduled send."""
        with self.accounts.engine.connect() as conn:
            prefs = self.watches.preferences(person_id)
            zone = ZoneInfo(prefs["timezone"])
            hours, minutes = (int(x) for x in prefs["daily_time"].split(":"))
            minute = hours * 60 + minutes
            end = last_send(zone, minute, prefs["weekly_day"], cadence, now)
            previous = last_send(zone, minute, prefs["weekly_day"], cadence, end - timedelta(seconds=1))
            last_end = conn.scalar(
                text(
                    f"SELECT max(window_end) FROM {self._t(conn, 'digest')} WHERE person_id = :p AND cadence = :c"
                ),
                {"p": person_id, "c": cadence},
            )
            # A first digest gathers every match since the person joined (or the window before, if later
            # joined): matches made before a missed send never disappear (SUB-05).
            joined = conn.scalar(
                text(
                    f"SELECT min(created_at) FROM {self._t(conn, 'watch_member')}"
                    " WHERE person_id = :p AND email = :c"
                ),
                {"p": person_id, "c": cadence},
            )
        start = last_end or min(filter(None, (joined, previous)))
        return (start, end) if start < end else None
