"""The monthly AI allowance for the assistant (/ask) (owner, 2026-12-29).

What is counted is what each message costs us in model fees, so a short clarification uses little and long
research uses more. People are shown a percentage, the date it starts again and about how many typical messages
are left; never our costs. The plan says how many typical messages it holds (accounts/tiers.json, ai_messages),
the whole organisation shares them, and a month is a calendar month, UTC. At the limit Ask pauses: nobody is
charged. The answer being written when the limit is reached is finished, so a month can end slightly over.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from accounts import roles
from accounts.store import AccountError, Accounts

log = logging.getLogger("open_alvary.ask")
# What a typical message costs, in millionths of a US dollar: $0.011, estimated from the 2026-12-28 trial and to be
# checked against real use before a plan's number is published. A change here changes what every plan holds.
TYPICAL = 11_000
DEFAULT = 20  # Starter's, for a plan that names none
LOW, PACE_DAYS, PACE_USED = 80, 3, 20  # warn at 80%; judge the pace only after 3 days and 20% used
HISTORY_DAYS = 30
# Hold room for a long answer until its actual token usage arrives. Only one
# answer can start against the final fraction of either allowance.
RESERVE = 100_000


def allowance(access: dict) -> int:
    """How many typical messages a month the organisation's access holds; none while it is paused."""
    if access.get("state") != "active":
        return 0
    named = ((access.get("tier") or {}).get("allowance") or {}).get("ai_messages", DEFAULT)
    return max(0, int(named))


def next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def rounded(messages: int) -> int:
    """An estimate is not told to the last message: to the nearest 5 from 20 up, and 50 from 500 up, down."""
    step = 50 if messages >= 500 else 5 if messages >= 20 else 1
    return messages // step * step


def standing(messages: int, used: int, today: date) -> dict:
    """What people are shown. ``used`` is this month's cost in millionths of a dollar."""
    total, resets = messages * TYPICAL, next_month(today)
    out = used >= total
    percent = 100 if out else min(99, max(1, round(used * 100 / total)) if used else 0)
    left = 0 if out else rounded((total - used) // TYPICAL)
    runs_out = None
    if not out and today.day > PACE_DAYS and percent >= PACE_USED:
        ends = today + timedelta(days=(total - used) * today.day // used)
        runs_out = ends if ends < resets else None
    state = "used_up" if out else "low" if percent >= LOW else "pace" if runs_out else "ok"
    return {
        "state": state,
        "used_percent": percent,
        "about_left": left,
        "about_total": messages,
        "resets_on": resets.isoformat(),
        "runs_out_on": runs_out.isoformat() if runs_out else None,
    }


def public_usage(usage: dict) -> dict:
    """Only percentages and dates leave Ask. Counts remain available for data exports."""
    out = {k: usage[k] for k in ("state", "used_percent", "resets_on", "runs_out_on")}
    if "shared" in usage:
        members = usage["members"]
        out["shared"] = usage["shared"]
        out["members"] = (
            [{"name": m["name"], "share_percent": m["share_percent"]} for m in members]
            if members
            else members
        )
    return out


class Allowance:
    def __init__(self, accounts: Accounts, today=lambda: datetime.now(UTC).date()):
        self.accounts, self.today = accounts, today

    def _standing(self, conn, organisation_id: str, access: dict) -> dict:
        today = self.today()
        used = conn.scalar(
            text(
                f"SELECT coalesce(sum(cost_micros), 0) FROM {self.accounts._t(conn, 'ask_usage_day')}"
                " WHERE organisation_id = :o AND day >= :first AND day < :next"
            ),
            {"o": organisation_id, "first": today.replace(day=1), "next": next_month(today)},
        )
        return standing(allowance(access), int(used), today)

    def _spent(self, conn, day):
        usage = self.accounts._t(conn, "ask_usage_day")
        failed = self.accounts._t(conn, "ask_failed_day")
        return int(
            conn.scalar(
                text(
                    f"SELECT coalesce((SELECT sum(cost_micros) FROM {usage} WHERE day = :d), 0)"
                    f" + coalesce((SELECT cost_micros FROM {failed} WHERE day = :d), 0)"
                ),
                {"d": day},
            )
        )

    def spent_today(self) -> float:
        """Completed and failed model work across every server in the current UTC day."""
        with self.accounts.engine.connect() as conn:
            return self._spent(conn, self.today()) / 1_000_000

    @staticmethod
    def _lock(conn):
        # A short transaction shared by admissions and settlements. No connection
        # stays checked out while waiting for the model, the reader or the network.
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:ask-budget', 0))"))

    def reserve(self, person_id: str, organisation_id: str, daily_dollars: float) -> tuple[str, date]:
        with self.accounts.engine.begin() as conn:
            self._lock(conn)
            day, ident = self.today(), str(uuid4())
            self.accounts._membership(conn, person_id, organisation_id)
            access = self.accounts.access(organisation_id, conn)
            self._allowed(self._standing(conn, organisation_id, access), access)
            pending = self.accounts._t(conn, "ask_pending")
            usage = self.accounts._t(conn, "ask_usage_day")
            conn.execute(text(f"DELETE FROM {pending} WHERE expires_at <= now()"))
            params = {"o": organisation_id, "d": day, "start": day.replace(day=1), "end": next_month(day)}
            total = allowance(access) * TYPICAL
            spent = self._spent(conn, day)
            if spent >= daily_dollars * 1e6:
                raise AccountError(
                    "daily_limit", 429, "Ask has reached its limit for today. Try again tomorrow.", 3600
                )
            busy = conn.execute(
                text(
                    f"SELECT (SELECT count(*) FROM {pending} WHERE day = :d) * :amount >= :left"
                    f" OR (SELECT count(*) FROM {pending} WHERE organisation_id = :o AND day >= :start AND day < :end)"
                    f" * :amount + (SELECT coalesce(sum(cost_micros), 0) FROM {usage}"
                    " WHERE organisation_id = :o AND day >= :start AND day < :end) >= :total"
                ),
                params | {"amount": RESERVE, "left": round(daily_dollars * 1e6) - spent, "total": total},
            ).scalar_one()
            if busy is True:
                raise AccountError(
                    "already_answering",
                    429,
                    "Another answer is using the remaining allowance. Try again shortly.",
                    5,
                )
            conn.execute(
                text(f"INSERT INTO {pending} (id,organisation_id,day) VALUES (:id,:o,:d)"),
                params | {"id": ident},
            )
        return ident, day

    def of_person(self, person_id: str) -> list[dict]:
        """The person's organisations and what each has left: any may be asked on behalf of."""
        found = self.accounts.organisations(person_id)
        with self.accounts.engine.connect() as conn:
            return [
                {
                    "id": o["id"],
                    "name": o["name"],
                    "paused": o["access"]["state"] != "active",
                    "usage": self._standing(conn, o["id"], o["access"]),
                }
                for o in found
            ]

    def check(self, person_id: str, organisation_id: object) -> str:
        """The organisation to count a message against, or why it may not be sent."""
        if not isinstance(organisation_id, str):
            raise AccountError("invalid_input", 400, "Choose whose AI usage this counts towards.")
        with self.accounts.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            access = self.accounts.access(organisation_id, conn)
            self._allowed(self._standing(conn, organisation_id, access), access)
        return organisation_id

    @staticmethod
    def _allowed(now: dict, access: dict) -> None:
        if access.get("state") != "active":
            raise AccountError("access_paused", 403, "This organisation's access is paused.")
        if now["state"] == "used_up":
            again = date.fromisoformat(now["resets_on"])
            raise AccountError(
                "allowance_used", 429,
                f"This month's AI usage is used up. It starts again on {again.day} {again:%B}.",
            )  # fmt: skip

    def record(
        self,
        person_id: str,
        organisation_id: str,
        dollars: float,
        *,
        reservation: tuple[str, date] | None = None,
        charge: bool = True,
    ) -> dict | None:
        """Settle a reservation once, in its original day. Never bill a failed answer to a member."""
        accounts = self.accounts
        try:
            with accounts.engine.begin() as conn:
                self._lock(conn)
                day = self.today()
                if reservation:
                    ident, day = reservation
                    pending = accounts._t(conn, "ask_pending")
                    conn.execute(text(f"DELETE FROM {pending} WHERE id = :id"), {"id": ident})
                amount = max(0, round(dollars * 1_000_000))
                if not charge:
                    if amount:
                        failed = accounts._t(conn, "ask_failed_day")
                        conn.execute(
                            text(
                                f"INSERT INTO {failed} AS f (day,cost_micros) VALUES (:d,:c)"
                                " ON CONFLICT (day) DO UPDATE SET cost_micros = f.cost_micros + EXCLUDED.cost_micros"
                            ),
                            {"d": day, "c": amount},
                        )
                    return None
                conn.execute(
                    text(
                        f"INSERT INTO {accounts._t(conn, 'ask_usage_day')} AS u"
                        " (organisation_id, day, actor_id, messages, cost_micros) VALUES (:o, :d, :a, 1, :c)"
                        " ON CONFLICT (organisation_id, day, actor_id) DO UPDATE SET"
                        " messages = u.messages + 1, cost_micros = u.cost_micros + EXCLUDED.cost_micros"
                    ),
                    {"o": organisation_id, "d": day, "a": accounts._actor(conn, person_id)[1], "c": amount},
                )
                return self._standing(conn, organisation_id, accounts.access(organisation_id, conn))
        except SQLAlchemyError as error:
            log.error("ask usage not recorded: %s", type(error).__name__)
            return None

    def report(self, person_id: str, organisation_id: str) -> dict:
        """The console's page: what is left, messages a day, and for those who manage a shared plan, how much of
        the month's use was each member's. Never what anyone asked."""
        accounts, today = self.accounts, self.today()
        with accounts.engine.connect() as conn:
            membership = accounts._membership(conn, person_id, organisation_id)
            accounts._require(membership, "usage.read")
            access, table = accounts.access(organisation_id, conn), accounts._t(conn, "ask_usage_day")
            told = self._standing(conn, organisation_id, access)
            days = conn.execute(
                text(
                    f"SELECT day, sum(messages) AS messages FROM {table} WHERE organisation_id = :o AND day > :since"
                    " GROUP BY day ORDER BY day"
                ),
                {"o": organisation_id, "since": today - timedelta(days=HISTORY_DAYS)},
            )
            told["days"] = [{"day": r.day.isoformat(), "messages": int(r.messages)} for r in days]
            told["shared"] = (((access.get("tier") or {}).get("allowance") or {}).get("members") or 1) > 1
            told["members"] = None
            if told["shared"] and roles.can(membership["role"], "audit.read"):
                rows = conn.execute(
                    text(
                        f"SELECT u.actor_id, a.display_name AS name, sum(u.messages) AS messages, sum(u.cost_micros)"
                        f" AS cost FROM {table} u LEFT JOIN {accounts._t(conn, 'actor')} a ON a.id = u.actor_id"
                        " WHERE u.organisation_id = :o AND u.day >= :first AND u.day < :next"
                        " GROUP BY u.actor_id, a.display_name ORDER BY cost DESC, a.display_name"
                    ),
                    {"o": organisation_id, "first": today.replace(day=1), "next": next_month(today)},
                ).all()
                whole = sum(r.cost for r in rows) or 1
                told["members"] = [
                    {
                        "name": r.name or "Deleted account",
                        "messages": int(r.messages),
                        "share_percent": round(r.cost * 100 / whole),
                    }
                    for r in rows
                ]
            return told
