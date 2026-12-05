"""Reader reports (owner, 2026-12-05): a reader points at a problem with a public record, for a reviewer to
check against the official copy. Nothing public changes because of a report.

A report is the whole record, a part of its text (a provision's anchor, or "not sure where") or words of
it, with a reason from a fixed list. It carries nothing typed: words are taken only if they are in the
published text the reader had open, and an anchor only if that text has it. It is written through
policy.record_report (migration 0060), which applies the limits; the website can neither read reports nor
change one.

Three things keep a script from filling the list. The record page's answer carries a ticket, signed with a
key held in the database and good for two hours, which a report must send back. The reader's network is
passed through a keyed one-way calculation with the day's salt (the visitor estimate's, policy.traffic_salt)
into a code kept until the next day, which limits one network to 5 reports on a record and 10 in all a day.
And everyone together is capped at 1,000 reports a day.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from datetime import UTC, date, datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from api.admission import client_address, network_group
from rights.database import PolicyNamespace

log = logging.getLogger(__name__)

TICKET_SECONDS = 2 * 60 * 60
TICKET = re.compile(r"^([0-9]{1,12})\.([A-Za-z0-9_-]{43})$")
QUOTE_MAX = 300
RECORD_REASONS = frozenset({"text_missing", "different_law", "status_wrong", "details_wrong"})
TEXT_REASONS = frozenset({"words_wrong", "missing_here", "layout_broken"})
SCOPES = frozenset({"record", "part", "quote"})
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$")
LANGUAGE = re.compile(r"^[a-z]{2,3}([_-][A-Za-z0-9]{2,8})?$")
FIELDS = frozenset({"ticket", "scope", "reason", "text_id", "language", "anchor", "quote", "changed_by"})
# What policy.record_report answers, and what the reader is told.
OUTCOMES = frozenset({"taken", "taken_first", "repeat", "over_limit", "capped"})


class Refused(Exception):
    """A report that is not taken: ``outcome`` is counted, ``detail`` is said."""

    def __init__(self, outcome: str, detail: str):
        super().__init__(detail)
        self.outcome, self.detail = outcome, detail


def words(value: str) -> str:
    """Text as compared: runs of white space as one space, case folded."""
    return " ".join(value.split()).casefold()


def checked(sent: object) -> dict:
    """A report as sent, in its stored shape, or Refused("invalid")."""
    if not isinstance(sent, dict) or set(sent) - FIELDS:
        raise Refused("invalid", "Send a report with only the fields the page sends.")
    if not all(value is None or isinstance(value, str) for value in sent.values()):
        raise Refused("invalid", "Every field is text.")
    scope, reason = sent.get("scope"), sent.get("reason")
    if scope not in SCOPES:
        raise Refused("invalid", "scope must be record, part or quote.")
    if reason not in (RECORD_REASONS if scope == "record" else TEXT_REASONS):
        raise Refused("invalid", "That reason does not go with that kind of report.")
    report = {"scope": scope, "reason": reason}
    for name, pattern in (("text_id", ID), ("anchor", ID), ("changed_by", ID), ("language", LANGUAGE)):
        value = sent.get(name) or None
        if value is not None and not pattern.fullmatch(value):
            raise Refused("invalid", f"{name} is not valid.")
        report[name] = value
    quote = " ".join((sent.get("quote") or "").split()) or None
    if quote is not None and len(quote) > QUOTE_MAX:
        raise Refused("invalid", f"Choose up to {QUOTE_MAX} characters.")
    report["quote"] = quote
    if scope == "record" and (report["anchor"] or quote):
        raise Refused("invalid", "A report on the whole record names no part of its text.")
    if scope == "part" and quote:
        raise Refused("invalid", "A report on a part names no words.")
    if scope == "quote" and not quote:
        raise Refused("invalid", "Choose the words to report.")
    if scope != "record" and not report["text_id"]:
        raise Refused("invalid", "Say which text the words are in.")
    if report["changed_by"] and reason != "status_wrong":
        raise Refused("invalid", "Only a report on dates or legal status names the law that changed it.")
    return report


# The record page's anchors, as web/src/published-text.ts makes them from a node's locator ("art_12" is
# "article-12"); a second node with the same one gets "-2", and so on.
TOKENS = {
    "art": "article",
    "sec": "section",
    "chap": "chapter",
    "dvs": "division",
    "subdvs": "subdivision",
    "sch": "schedule",
    "sched": "schedule",
}


def page_anchor(node: dict) -> str:
    tokens = []
    for token in (node.get("locator") or node.get("kind") or "").lower().split("__"):
        name, *rest = token.split("_")
        tokens.append("-".join([TOKENS.get(name, name), *rest]))
    return re.sub(r"[^a-z0-9-]+", "-", "-".join(tokens)).strip("-") or "part"


def in_text(report: dict, answer: dict) -> bool:
    """Whether the words and the anchor of a report are in the text the reader had: ``answer`` is that
    text's ``reader-1`` answer."""
    if (answer.get("text") or {}).get("id") != report["text_id"]:
        return False
    anchor = report["anchor"]
    if anchor:
        known = {page_anchor(node) for node in answer.get("nodes") or () if node.get("id")}
        if anchor not in known and re.sub(r"-[0-9]+$", "", anchor) not in known:
            return False
    return not report["quote"] or words(report["quote"]) in words(answer.get("canonical_text") or "")


class Reports:
    def __init__(self, engine: Engine, namespace: PolicyNamespace, *, trusted_proxies: int = 0):
        self.engine, self.namespace, self.trusted_proxies = engine, namespace, trusted_proxies
        self._lock = threading.Lock()
        self._key: bytes | None = None
        self._salt: tuple[date, bytes] | None = None

    @classmethod
    def from_environment(cls, engine: Engine, trusted_proxies: int = 0) -> "Reports | None":
        if engine.dialect.name != "postgresql":
            return None
        with engine.connect() as connection:
            namespace = PolicyNamespace(connection.scalar(text("SELECT current_schema()")))
        return cls(engine, namespace, trusted_proxies=trusted_proxies)

    # ---------- the page ticket ----------
    def _function(self, connection, name: str) -> str:
        return self.namespace.qualified(connection, "policy", name)

    def key(self) -> bytes:
        if self._key is None:
            with self.engine.begin() as connection:
                found = connection.scalar(
                    text(f"SELECT {self._function(connection, 'site_ticket_key')}(:k)"),
                    {"k": secrets.token_bytes(32)},
                )
            with self._lock:
                self._key = bytes(found)
        return self._key

    def _sign(self, source_id: str, issued: int) -> str:
        mac = hmac.new(self.key(), f"{source_id}\n{issued}".encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()

    def ticket(self, source_id: str, now: float | None = None) -> str:
        issued = int(now if now is not None else time.time())
        return f"{issued}.{self._sign(source_id, issued)}"

    def ticket_good(self, ticket: object, source_id: str, now: float | None = None) -> bool:
        found = TICKET.fullmatch(ticket) if isinstance(ticket, str) else None
        if not found:
            return False
        issued, now = int(found.group(1)), now if now is not None else time.time()
        if not -60 <= now - issued <= TICKET_SECONDS:
            return False
        return hmac.compare_digest(found.group(2), self._sign(source_id, issued))

    # ---------- the network's code for the day ----------
    def network(self, scope) -> str | None:
        """The day's keyed one-way code of the request's network, as hex; None where it cannot be told."""
        peer = scope.get("client")[0] if scope.get("client") else None
        address = client_address(scope.get("headers", []), peer, self.trusted_proxies)
        try:
            group = network_group(address) if address else None
        except ValueError:
            group = None
        if not group:
            return None
        today = datetime.now(UTC).date()
        salt = self._salt
        if salt is None or salt[0] != today:
            with self.engine.begin() as connection:
                found = connection.scalar(
                    text(f"SELECT {self._function(connection, 'traffic_salt')}(:s)"),
                    {"s": secrets.token_bytes(32)},
                )
            salt = (today, bytes(found))
            with self._lock:
                self._salt = salt
        return hashlib.blake2b(
            group.encode(), key=salt[1], person=b"reader-report", digest_size=16
        ).hexdigest()

    # ---------- writing ----------
    def record(self, source_id: str, report: dict, network: str | None) -> str:
        """Write one report through policy.record_report: what it answers (OUTCOMES)."""
        with self.engine.begin() as connection:
            outcome = connection.scalar(
                text(f"SELECT {self._function(connection, 'record_report')}(CAST(:r AS jsonb))"),
                {"r": _json({**report, "source_id": source_id, "network": network})},
            )
        if outcome not in OUTCOMES:
            raise RuntimeError(f"unexpected report outcome: {outcome!r}")
        return outcome


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
