"""Reading the public change log (SUB C1, changes-contracts.md): filters, encrypted cursors and resume
tokens, replay pages, single events, Atom and RSS windows and coverage.

Every read rechecks that a work is public now before naming it; a withdrawal of a record that is no
longer public is shown without identifying it, except to a keyed caller when the withdrawal's reason may
be told (owner decision, 2026-10-22; Withdrawals): then it names the record, and the text, by their IDs
only. Positions are (publication revision, event ID, event revision); a window freezes its upper
revision H, so nothing committed later appears inside it.
"""

import base64
import dataclasses
import json
import logging
import os
import re
import secrets
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import get_args
from xml.sax.saxutils import escape

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, text
from sqlalchemy.engine import Connection

from changes import series
from changes.record import (
    DISCLOSED_REASONS,
    WITH_RIGHTS_REVISION,
    corrected_summary,
    current,
    digest,
    issuer_recorded,
    namespace,
    references_recorded,
    rights_summary,
)
from changes.series import PUBLICATIONS
from changes.series import tables as series_tables
from rights.lineage import restrictions
from rights.policy import PRIVACY_REASON
from schema.models import Source

TYPES = (
    "catalogue_added",
    "source_publication_observed",
    "text_version_published",
    "metadata_corrected",
    "legal_effect_recorded",
    "proposal_recorded",
    "treatment_recorded",
    "withdrawal",
    "coverage_changed",
    "membership_recorded",
    "suspension_recorded",
    "rights_changed",
    "reference_recorded",
)
# Kinds of change told only to those who ask for them by name (M11b-04): a read, feed or monitor that
# names no kinds leaves them out, and so does every monitor saved before they existed.
OPT_IN = ("reference_recorded",)
SUPPORTED = (
    "catalogue_added",
    "metadata_corrected",
    "text_version_published",
    "legal_effect_recorded",
    "treatment_recorded",
    "withdrawal",
    "coverage_changed",
    "membership_recorded",
    "suspension_recorded",
    "rights_changed",
)
# Events about a record shown only while it is public.
NAMED_ONLY = ("catalogue_added", "metadata_corrected", "legal_effect_recorded", "treatment_recorded",
              "rights_changed", "reference_recorded")  # fmt: skip
# Events about a jurisdiction rather than a record: never subject to a record's visibility.
PLACE_EVENTS = ("coverage_changed", "membership_recorded", "suspension_recorded")
# Events about a member and a body, each in the payload's object of that name.
BODY_EVENTS = {"membership_recorded": "membership", "suspension_recorded": "suspension"}
DIMENSIONS = {
    "jurisdiction": "jurisdiction_id",
    "work": "work_id",
    "class": "document_class",
    "language": "language",
}
UNSUPPORTED = ("topic",)
DOCUMENT_CLASSES = frozenset(get_args(Source.model_fields["document_type"].annotation))
CAP = 50  # values per filter dimension (D19)
SCAN_BUDGET = 2000  # positions one request may scan (D19)
CURSOR_SECONDS = 15 * 60
FEED_ENTRIES, FEED_DAYS = 50, 90  # Atom/RSS window (D19)
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$")
LOWEST = uuid.UUID(int=0)
HIGHEST = uuid.UUID(int=2**128 - 1)
log = logging.getLogger("open_alvary.changes")


class FeedError(Exception):
    def __init__(self, status: int, code: str, detail: str, retry_after: int | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.retry_after = status, code, detail, retry_after


# ---------- filters ----------
@dataclass(frozen=True)
class Filters:
    jurisdiction: tuple[str, ...] = ()
    work: tuple[str, ...] = ()
    type: tuple[str, ...] = ()
    cls: tuple[str, ...] = ()
    language: tuple[str, ...] = ()
    q: str | None = None
    # The catalogue authority of the record a change is about, as recorded with the change (M11a-01).
    issuer: tuple[str, ...] = ()
    # The series a record was published in when the change was recorded, or was moved out of by it
    # (M11b-02): matched through the change's routes (changes.series), never a column of the change.
    collection: tuple[str, ...] = ()
    # Worked out when the filter is read (Feed.resolve), never kept: the series those IDs are now, and
    # every ID recorded for them. A duplicate's ID is the series it duplicates, both ways.
    series_real: tuple[str, ...] = field(default=(), compare=False)
    series_ids: tuple[str, ...] = field(default=(), compare=False)

    @classmethod
    def parse(cls, values: dict[str, list[str]], *, stored: bool = False) -> "Filters":
        """``stored``: a saved monitor's own filters, read back as they were accepted."""
        for name in UNSUPPORTED + (() if stored or issuer_recorded() else ("issuer",)):
            if values.get(name):
                raise FeedError(400, "unsupported_filter", f"Filtering by {name} is not available yet.")
        if not stored and values.get("collection") and not series.serving():
            raise FeedError(400, "unsupported_filter", "Filtering by collection is not available now.")
        if not stored and not references_recorded() and set(values.get("type") or ()) & set(OPT_IN):
            raise FeedError(400, "unsupported_filter", "Reviewed references are not available yet.")
        found = {}
        for name in ("jurisdiction", "work", "type", "class", "language", "issuer", "collection"):
            given = tuple(dict.fromkeys(v.strip() for v in values.get(name, []) if v.strip()))
            if len(given) > CAP:
                raise FeedError(400, "invalid_filter", f"At most {CAP} values for {name}.")
            if name == "type" and any(t not in TYPES for t in given):
                raise FeedError(400, "invalid_filter", "Unknown change type.")
            if name != "type" and any(not ID.match(v) for v in given):
                raise FeedError(400, "invalid_filter", "The filter is not valid.")
            found["cls" if name == "class" else name] = tuple(
                v.lower() if name in ("jurisdiction", "language") else v for v in given
            )
        q = values.get("q") or []
        if len(q) > 1:
            raise FeedError(400, "invalid_filter", "One keyword query at most.")
        query = unicodedata.normalize("NFC", q[0]).strip() if q else ""
        if len(query) > 200:
            raise FeedError(400, "invalid_filter", "The keyword query is limited to 200 characters.")
        return cls(**found, q=query or None)

    def canonical(self) -> dict:
        return {
            "jurisdiction": sorted(self.jurisdiction),
            "work": sorted(self.work),
            "type": sorted(self.type),
            "class": sorted(self.cls),
            "language": sorted(self.language),
            "q": self.q,
            # A dimension added later is left out while empty: earlier filters keep their hash, and the
            # tokens and monitors that carry it stay valid.
            **({"issuer": sorted(self.issuer)} if self.issuer else {}),
            **({"collection": sorted(self.collection)} if self.collection else {}),
        }

    def hash(self) -> str:
        return digest(self.canonical())[:32]

    def sql(self, t: dict | None = None) -> tuple[str, dict]:
        """WHERE conditions. A withdrawal of a whole record, or of a text for a confidential
        reason (_notice), is a notice for everyone: only the type filter applies to it (SUB: mandatory
        notices are independent of routine filters). ``t``: the series tables, for a filter by series."""
        params: dict = {}
        dims = []
        if self.jurisdiction:
            alternatives = []
            for i, value in enumerate(self.jurisdiction):
                params[f"j{i}"] = value
                alternatives.append(f"e.jurisdiction_id = :j{i}")
                # A membership, or a suspension from participation, concerns its body as much as its member.
                alternatives += [
                    f"(e.event_type = '{kind}' AND e.payload #>> '{{{name},body,id}}' = :j{i})"
                    for kind, name in BODY_EVENTS.items()
                ]
                if "-" not in value:  # a country includes its sub-national units
                    params[f"jp{i}"] = value + "-"
                    alternatives.append(f"left(e.jurisdiction_id, length(:jp{i})) = :jp{i}")
            dims.append("(" + " OR ".join(alternatives) + ")")
        for name, column in (("work", "work_id"), ("cls", "document_class"), ("language", "language")):
            values = getattr(self, name)
            if values:
                params[name] = list(values)
                dims.append(f"e.{column} = ANY(:{name})")
        if self.issuer:
            # A correction that moved a record to another authority also reaches those who follow the
            # one it left. A change about a jurisdiction has no authority and is never selected.
            params["issuer"] = list(self.issuer)
            dims.append("(e.issuer_id = ANY(:issuer) OR e.prev_issuer_id = ANY(:issuer))")
        if self.collection:
            # A route to one of the series, current or left, that may still be told (the one test).
            params["series"] = list(self.series_ids or self.collection)
            dims.append(series.honoured(t or {}))
        clauses = []
        if self.type:
            params["types"] = list(self.type)
            clauses.append("e.event_type = ANY(:types)")
        else:
            params["opt_in"] = list(OPT_IN)
            clauses.append("e.event_type <> ALL(:opt_in)")
        if dims:
            params["disclosed"] = list(DISCLOSED_REASONS)
            clauses.append(
                "((" + " AND ".join(dims) + ") OR (e.event_type = 'withdrawal' AND ((e.version_id IS NULL"
                " AND coalesce(e.payload #>> '{withdrawal,reason_code}', '') <> 'merged')"
                " OR coalesce(e.payload #>> '{withdrawal,reason_code}', '') <> ALL(:disclosed))))"
            )
        return " AND ".join(clauses), params

    def _words(self, *said) -> bool:
        haystack = " ".join(str(s or "") for s in said).casefold()
        return all(re.search(r"\b" + re.escape(word) + r"\b", haystack) for word in self.q.casefold().split())

    def keyword(self, event: dict) -> bool:
        """The keyword test on a change as recorded. A change that is served is asked as served
        (``selects``): what it no longer shows selects nothing."""
        # A notice that names nothing is never selected by what it no longer names.
        if not self.q or _notice(event):
            return True
        return self._words(*(event["payload"].get(k) for k in ("title", "citation", "summary")))

    def selects(self, row: dict, shown: dict) -> bool:
        """The keyword test on an event as served, and on nothing else: its record's title and citation
        and its summary as this reader is given them. A word of a field the change no longer shows (a
        correction told without its publications) selects nothing, so no reader learns of the field by
        searching for it (W06). A withdrawal that shows no title of its record (unnamed, or named by its
        IDs only) is never selected by words it no longer shows."""
        if not self.q:
            return True
        work = shown["work"] or {}
        if shown["event_type"] == "withdrawal" and not work.get("title"):
            return True
        return self._words(work.get("title"), work.get("citation"), shown.get("summary"))

    def matches(self, event: dict, shown: dict | None = None, *, keyword: bool = True) -> list[str] | None:
        """The same test as sql() and keyword(), for one event: the dimensions it matched, or None.
        ``shown``: the event as served, which the keyword is then asked of (``selects``).
        ``keyword=False`` leaves the keyword to a later ``selects``."""
        if event["event_type"] not in self.type if self.type else event["event_type"] in OPT_IN:
            return None
        if _notice(event):
            return ["notice"]
        matched = []
        if self.jurisdiction:
            place = event["jurisdiction_id"]
            told = event["payload"].get(BODY_EVENTS.get(event["event_type"], "membership")) or {}
            body = told.get("body", {}).get("id")
            if body not in self.jurisdiction and not any(
                place == j or ("-" not in j and place.startswith(j + "-")) for j in self.jurisdiction
            ):
                return None
            matched.append("jurisdiction")
        for name, column in (("work", "work_id"), ("cls", "document_class"), ("language", "language")):
            values = getattr(self, name)
            if values:
                if event[column] not in values:
                    return None
                matched.append("class" if name == "cls" else name)
        if self.issuer:
            if event.get("issuer_id") not in self.issuer and event.get("prev_issuer_id") not in self.issuer:
                return None
            matched.append("issuer")
        if self.collection:
            # ``series_routes``: the series the change's routes may still be told for (changes.series.told).
            if not set(self.series_real or self.collection) & set(event.get("series_routes") or ()):
                return None
            matched.append("collection")
        if self.q and keyword:
            if not (self.keyword(event) if shown is None else self.selects(event, shown)):
                return None
            matched.append("q")
        if self.type:
            matched.append("type")
        return matched


def keyword_stands(shown: dict, reasons: dict | None) -> bool:
    """Whether a match by keyword may still be told: only while the words it matched are among those the
    change shows now. Asked again at each inbox read, digest and webhook send, of the words the monitor
    had when it matched (W06, W07)."""
    reasons = reasons or {}
    if "q" not in (reasons.get("matched") or ()) or not reasons.get("q"):
        return True
    return Filters(q=reasons["q"]).selects({}, shown)


def _notice(event: dict) -> bool:
    """A withdrawal of a whole record, or of a text for a reason that must not be told (_confidential):
    every filter but the type selects it. A merge is not one: it names its record and the one to use
    instead, and is selected by the filters like any named event (D2, 2026-12-06)."""
    if event["event_type"] != "withdrawal" or _merge(event):
        return False
    return event.get("version_id") is None or _confidential(event)


def _merge(event: dict) -> bool:
    return (event["payload"].get("withdrawal") or {}).get("reason_code") == "merged"


def _confidential(event: dict) -> bool:
    """A text's withdrawal for a reason that must not be told (privacy; owner decision, 2026-10-22): it
    names nothing, to anyone, even while its record stays public. Text withdrawals recorded before carry
    rights_changed or correction and are named as they were announced."""
    told = event["payload"].get("withdrawal") or {}
    return (
        event["event_type"] == "withdrawal"
        and event.get("version_id") is not None
        and told.get("reason_code") not in DISCLOSED_REASONS
    )


# ---------- tokens ----------
class Tokens:
    """AES-256-GCM sealed positions: clients cannot read or forge them (SUB C1 replay contract)."""

    def __init__(self, keys: dict[str, bytes], current_kid: str):
        if current_kid not in keys or any(len(k) != 32 for k in keys.values()):
            raise ValueError("Feed keys must be 32 bytes and include the current key")
        self.keys, self.kid = keys, current_kid

    @classmethod
    def from_environment(cls) -> "Tokens | None":
        """Shared keys from ALVARY_FEED_KEYS. Without them a development process makes its own; a
        persistent deployment (several instances) has none, and replay answers 503 until set."""
        raw = os.getenv("ALVARY_FEED_KEYS")
        if raw:
            keys = {kid: base64.b64decode(value) for kid, value in json.loads(raw).items()}
            return cls(keys, os.environ["ALVARY_FEED_KEY_ID"])
        if os.getenv("ALVARY_RUNTIME_MODE") == "persistent":
            log.warning("ALVARY_FEED_KEYS is not set: change-feed replay is off")
            return None
        log.warning("ALVARY_FEED_KEYS is not set: change-feed tokens last only as long as this process")
        return cls({"ephemeral": secrets.token_bytes(32)}, "ephemeral")

    def seal(self, kind: str, body: dict) -> str:
        nonce = secrets.token_bytes(12)
        kid = self.kid.encode()
        sealed = AESGCM(self.keys[self.kid]).encrypt(nonce, json.dumps(body).encode(), kind.encode())
        return f"{kind}1." + base64.urlsafe_b64encode(
            bytes([len(kid)]) + kid + nonce + sealed
        ).decode().rstrip("=")

    def open(self, kind: str, token: str) -> dict:
        try:
            if not isinstance(token, str) or not token.startswith(f"{kind}1.") or len(token) > 2000:
                raise ValueError
            raw = base64.urlsafe_b64decode(token[3:] + "=" * (-len(token[3:]) % 4))
            size = raw[0]
            kid, nonce, sealed = raw[1 : 1 + size].decode(), raw[1 + size : 13 + size], raw[13 + size :]
            return json.loads(AESGCM(self.keys[kid]).decrypt(nonce, sealed, kind.encode()))
        except (ValueError, KeyError, IndexError, InvalidTag, UnicodeDecodeError):
            raise FeedError(400, "invalid_cursor", "This cursor or resume token is not valid.") from None


# ---------- reading ----------
@dataclass
class Feed:
    conn: Connection
    tokens: "Tokens | None"
    origin: str = "https://open.alvary.ai"
    # A caller with a key or token (api.credentials admitted it): told, by IDs, of the records and texts
    # withdrawn for a reason that may be told (Withdrawals).
    keyed: bool = False
    t: dict = field(init=False)

    def __post_init__(self):
        ns = namespace(self.conn)
        self.t = {
            n: ns.qualified(self.conn, "changes", n)
            for n in ("change_event", "feed_state", "coverage_state", "published_state")
        }

    def state(self) -> dict:
        return dict(self.conn.execute(text(f"SELECT * FROM {self.t['feed_state']}")).mappings().one())

    def high(self) -> int:
        return self.conn.scalar(
            text(f"SELECT coalesce(max(publication_revision), 0) FROM {self.t['change_event']}")
        )

    def page(self, filters: Filters, limit: int = 25, cursor=None, resume=None, start_now=False) -> dict:
        if self.tokens is None:
            raise FeedError(
                503, "temporarily_unavailable", "Change replay is not configured on this server yet.", 3600
            )
        if sum(bool(x) for x in (cursor, resume, start_now)) > 1:
            raise FeedError(400, "invalid_input", "Send at most one of cursor, resume_token and start=now.")
        state = self.state()
        epoch = str(state["epoch"])
        if not (cursor or resume):
            self.validate(filters)  # a token's filters were checked when it was first issued (SUB)
        filters = self.resolve(filters)
        if start_now:
            high = self.high()
            return self._answer([], False, None, (high, HIGHEST, 2**31 - 1), filters, epoch, high, limit)
        if cursor:
            body = self.tokens.open("c", cursor)
            self._check(body, filters, epoch, state)
            if body["x"] < time.time():
                raise FeedError(
                    409, "stale_cursor", "This cursor expired. Continue from your last resume token."
                )
            if body["l"] != limit:
                raise FeedError(400, "invalid_cursor", "A cursor keeps the page size it was issued with.")
            position, high = _position(body["p"]), body["h"]
        else:
            if resume:
                body = self.tokens.open("r", resume)
                self._check(body, filters, epoch, state)
                position = _position(body["p"])
            else:
                position = (state["purged_through_revision"], HIGHEST, 2**31 - 1)
            high = self.high()
        return self._scan(filters, limit, position, high, epoch)

    def period_cursor(self, filters: Filters, start: int, end: int) -> str | None:
        """Open a feed at a monitored pause, exclusive of its start and inclusive of its end.

        This is a normal, short-lived feed cursor. Its filter and high-water mark
        stay fixed across pages and the usual retention and epoch checks apply.
        """
        if self.tokens is None:
            return None
        state = self.state()
        if start < state["purged_through_revision"] or end < start:
            return None
        position = (start, HIGHEST, 2**31 - 1)
        return self._answer([], True, position, position, filters, str(state["epoch"]), end, 25)[
            "next_cursor"
        ]

    def _check(self, body, filters, epoch, state):
        if body.get("f") != filters.hash():
            raise FeedError(
                400, "invalid_cursor", "The filters differ from the ones this token was issued for."
            )
        if body.get("e") != epoch:
            raise FeedError(
                409,
                "feed_reset",
                "The change feed was reset. Capture a new start=now token, reconcile from a current release,"
                " then replay from that token.",
            )
        if body["p"][0] < state["purged_through_revision"]:
            raise FeedError(
                410,
                "replay_window_expired",
                "Changes after this position are no longer kept. Reconcile from a current release.",
            )

    def resolve(self, filters: Filters) -> Filters:
        """The filter with its series read as they are now: a duplicate's ID is the series it
        duplicates, and that series' routes were recorded under every ID it has had."""
        if not filters.collection:
            return filters
        found = series.families(self.conn, filters.collection)
        return dataclasses.replace(
            filters,
            series_real=tuple(sorted({real for real, _ in found.values()})),
            series_ids=tuple(sorted({i for _, ids in found.values() for i in ids})),
        )

    def _by_series(self, filters, position, high) -> list[dict]:
        """The log read by series (changes.series.page): the changes routed to the series asked for and
        the notices that go to everyone, in feed order, each then put to the whole filter."""
        rows = []
        for row in series.page(self.conn, list(filters.series_ids), position, high, SCAN_BUDGET):
            row.pop("series_notice")
            row["series_routes"] = filters.series_real if row.pop("series_honoured") else ()
            # The keyword is asked of the change as served, once it is projected (_scanned).
            row["selected"] = filters.matches(row, keyword=False) is not None
            rows.append(row)
        return rows

    def _scan(self, filters, limit, position, high, epoch):
        if filters.collection:
            return self._scanned(
                self._by_series(filters, position, high), filters, limit, position, high, epoch
            )
        where, params = filters.sql()
        rows = (
            self.conn.execute(
                text(
                    f"SELECT * FROM {self.t['change_event']} e WHERE (e.publication_revision, e.event_id, e.event_revision)"
                    f" > (:r, :e, :v) AND e.publication_revision <= :h AND {where}"
                    " ORDER BY e.publication_revision, e.event_id, e.event_revision LIMIT :budget"
                ),
                params
                | {"r": position[0], "e": position[1], "v": position[2], "h": high, "budget": SCAN_BUDGET},
            )
            .mappings()
            .all()
        )
        return self._scanned(rows, filters, limit, position, high, epoch)

    def _scanned(self, rows, filters, limit, position, high, epoch):
        visible = _Visibility(self.conn, rows)
        events, last = [], position
        for row in rows:
            last = (row["publication_revision"], row["event_id"], row["event_revision"])
            if not row.get("selected", True):
                continue  # a position passed: routed to a series asked for, and not for this filter
            shown = self.project(dict(row), visible)
            if shown is not None and filters.selects(dict(row), shown):
                events.append(shown)
                if len(events) == limit:
                    break
        complete = len(events) < limit and len(rows) < SCAN_BUDGET
        if complete:
            last = (high, HIGHEST, 2**31 - 1)
        return self._answer(
            events, not complete, None if complete else last, last, filters, epoch, high, limit
        )

    def _answer(self, events, more, cursor_at, resume_at, filters, epoch, high, limit):
        now = int(time.time())
        answer = {
            "events": events,
            "has_more": more,
            "feed_epoch": epoch,
            "resume_token": self.tokens.seal(
                "r", {"e": epoch, "p": _wire(resume_at), "f": filters.hash(), "i": now}
            ),
        }
        if more and cursor_at is not None:
            answer["next_cursor"] = self.tokens.seal(
                "c",
                {
                    "e": epoch,
                    "p": _wire(cursor_at),
                    "h": high,
                    "f": filters.hash(),
                    "l": limit,
                    "i": now,
                    "x": now + CURSOR_SECONDS,
                },
            )
        return answer

    def event(self, event_id: str) -> dict:
        try:
            wanted = uuid.UUID(event_id)
        except ValueError:
            raise FeedError(404, "unavailable", "This change is not available.") from None
        row = (
            self.conn.execute(
                text(
                    f"SELECT * FROM {self.t['change_event']} WHERE event_id = :e ORDER BY event_revision DESC LIMIT 1"
                ),
                {"e": wanted},
            )
            .mappings()
            .first()
        )
        shown = self.project(dict(row), _Visibility(self.conn)) if row else None
        if shown is None:
            raise FeedError(404, "unavailable", "This change is not available.")
        return shown

    def validate(self, filters: Filters, kept: Filters | None = None) -> None:
        """Unknown or no-longer-public IDs answer one generic refusal, saying neither which value nor
        whether it exists (SUB-03). An authority is accepted while it has a public record, whether or
        not it still exists as a body; ``kept`` is a saved monitor's filters as they stand, whose
        authorities stay accepted when the monitor is edited (M11a-01)."""
        from api.store import tables

        def known(table, values):
            if not values:
                return True
            column = tables[table].c.id
            found = self.conn.execute(select(column).where(column.in_(values))).scalars().all()
            return set(found) == set(values)

        if (
            not known("jurisdictions", filters.jurisdiction)
            or not known("languages", filters.language)
            or any(c not in DOCUMENT_CLASSES for c in filters.cls)
            or (filters.work and set(current(self.conn, filters.work)) != set(filters.work))
            or set(filters.issuer) - set(kept.issuer if kept else ()) - set(self.issuers(filters.issuer))
            # A series is accepted while it is public; one that is unknown, not checked, a duplicate or
            # without a public record is refused in the same words. A saved monitor keeps the ones it has.
            or set(filters.collection)
            - set(kept.collection if kept else ())
            - set(series.public(self.conn, filters.collection))
        ):
            raise FeedError(400, "invalid_filter", "The filter is not valid.")

    def issuers(self, ids) -> dict[str, dict]:
        """The authorities among ``ids`` that have a public record now: for each its current name and
        kind, how many public records it has, and when a change was last recorded under it. One that is
        unknown, or whose records are all withheld, is absent, with nothing to tell the two apart."""
        from api.store import tables

        ids = sorted(set(ids))
        if not ids:
            return {}
        counts = dict(
            self.conn.execute(
                text(
                    f"SELECT projection ->> 'authority_id', count(*) FROM {self.t['published_state']}"
                    " WHERE visible AND projection ->> 'authority_id' = ANY(:ids) GROUP BY 1"
                ),
                {"ids": ids},
            ).all()
        )
        table = tables["authorities"]
        known = dict(
            self.conn.execute(select(table.c.id, table.c.payload).where(table.c.id.in_(list(counts)))).all()
        )
        last = dict(
            self.conn.execute(
                text(
                    f"SELECT issuer_id, max(committed_at) FROM {self.t['change_event']}"
                    " WHERE issuer_id = ANY(:ids) GROUP BY 1"
                ),
                {"ids": list(known)},
            ).all()
        )
        return {
            a: {
                "id": a,
                "name": known[a].get("name"),
                "kind": known[a].get("kind"),
                "public_works": counts[a],
                "last_change_at": last.get(a) and _time(last[a]),
            }
            for a in ids
            if a in known
        }

    def authorities(self) -> dict[str, list[dict]]:
        """Every authority with a public record now, by its records' country: what `issuers` tells of
        each, largest first. An authority with none is absent, as there."""
        rows = self.conn.execute(
            text(
                f"SELECT jurisdiction_id, projection ->> 'authority_id' AS authority FROM {self.t['published_state']}"
                " WHERE visible AND projection ->> 'authority_id' IS NOT NULL GROUP BY 1, 2"
            )
        ).all()
        known = self.issuers({r.authority for r in rows})
        found: dict[str, list[dict]] = {}
        for r in sorted(rows, key=lambda r: (r.jurisdiction_id, r.authority)):
            if r.authority in known:
                found.setdefault(r.jurisdiction_id, []).append(known[r.authority])
        for listed in found.values():
            listed.sort(key=lambda a: (-a["public_works"], a["name"] or "", a["id"]))
        return found

    def recent(self, filters: Filters) -> list[dict]:
        """Newest first: the Atom and RSS window. Not a replay API."""
        self.validate(filters)
        filters = self.resolve(filters)
        where, params = filters.sql(series_tables(self.conn) if filters.collection else None)
        rows = (
            self.conn.execute(
                text(
                    f"SELECT * FROM {self.t['change_event']} e WHERE e.committed_at > :since AND {where}"
                    " ORDER BY e.publication_revision DESC, e.event_id DESC, e.event_revision DESC LIMIT :budget"
                ),
                params | {"since": datetime.now(UTC) - timedelta(days=FEED_DAYS), "budget": SCAN_BUDGET},
            )
            .mappings()
            .all()
        )
        visible, found = _Visibility(self.conn, rows), []
        for row in rows:
            shown = self.project(dict(row), visible)
            if shown is not None and filters.selects(dict(row), shown):
                found.append(shown)
                if len(found) == FEED_ENTRIES:
                    break
        return found

    def shown_since(self, days: int) -> tuple[int, datetime | None, bool]:
        """How many events the public log shows from the last ``days`` days, when the newest of them was
        committed, and whether the count is whole: it looks at most at SCAN_BUDGET events, as recent() does.
        For the home page's totals (api.public_stats); what it counts is exactly what the feeds would show."""
        if self.conn.scalar(text("SELECT to_regclass(:t)"), {"t": self.t["change_event"]}) is None:
            return 0, None, True
        rows = (
            self.conn.execute(
                text(
                    f"SELECT * FROM {self.t['change_event']} e WHERE e.committed_at > :since"
                    " ORDER BY e.publication_revision DESC, e.event_id DESC, e.event_revision DESC LIMIT :budget"
                ),
                {"since": datetime.now(UTC) - timedelta(days=days), "budget": SCAN_BUDGET},
            )
            .mappings()
            .all()
        )
        visible, shown, newest = _Visibility(self.conn, rows), 0, None
        for row in rows:
            if self.project(dict(row), visible) is not None:
                shown += 1
                newest = row["committed_at"] if newest is None else max(newest, row["committed_at"])
        return shown, newest, len(rows) < SCAN_BUDGET

    def told_of(self, work_ids) -> dict[str, dict[str, list[str]]]:
        """What the log still serves that concerns each of these records, its words and its links apart:
        every event about it, and every event on another record that names it (legal_effect, treatment,
        reference), as
        project() serves them. A record whose details now withhold a name any of them still gives comes down
        in confidence (operations.publish.still_naming), and nothing announced before that is served again
        (project): that is how a name withheld after it was announced stops being told."""
        found: dict[str, dict[str, list[str]]] = {}
        ids = sorted(set(work_ids))
        if not ids or self.conn.scalar(text("SELECT to_regclass(:t)"), {"t": self.t["change_event"]}) is None:
            return found
        naming = [
            (kind, role) for kind in ("legal_effect", "treatment", "reference") for role in ("by", "of")
        ]
        others = " OR ".join(f"e.payload #>> '{{{kind},{role},id}}' = ANY(:ids)" for kind, role in naming)
        rows = self.conn.execute(
            text(f"SELECT * FROM {self.t['change_event']} e WHERE e.work_id = ANY(:ids) OR {others}"),
            {"ids": ids},
        ).mappings()
        visible = _Visibility(self.conn)
        for row in rows:
            shown = self.project(dict(row), visible)
            if shown is None:
                continue
            payload = row["payload"]
            named = {((payload.get(kind) or {}).get(role) or {}).get("id") for kind, role in naming}
            words, links = _said(shown)
            for work in ({row["work_id"]} | named) & set(ids):
                told = found.setdefault(work, {"words": [], "links": []})
                told["words"] += words
                told["links"] += links
        return found

    def project(self, row: dict, visible: "_Visibility") -> dict | None:
        """The public form of one event, or None while what it names is not public."""
        payload = row["payload"]
        kind = row["event_type"]
        work = visible.work(row["work_id"]) if kind not in PLACE_EVENTS else None
        # A text withdrawn for a confidential reason is never named, though its record is public; nor is
        # anything announced before a record's last confidential withdrawal told again if it returns: what
        # was announced then may say what it no longer says, a name since withheld.
        named = (
            work is not None
            and not _confidential(row)
            and row["publication_revision"] > visible.withheld(row["work_id"])
        )
        membership = suspension = None
        if kind in BODY_EVENTS:
            # A reviewed membership or suspension is a public fact about two jurisdictions; their names are
            # current ones.
            told = dict(payload.get(BODY_EVENTS[kind]) or {})
            for side in ("member", "body"):
                place = (told.get(side) or {}).get("id")
                told[side] = {"id": place, "name": visible.jurisdiction(place)}
            membership, suspension = (told, None) if kind == "membership_recorded" else (None, told)
        if kind in NAMED_ONLY and not named:
            return None
        legal_effect = treatment = None
        if kind in ("legal_effect_recorded", "treatment_recorded"):
            told = payload.get("legal_effect" if kind == "legal_effect_recorded" else "treatment") or {}
            shown = dict(told)
            # The other record: `by` the one that had the effect (a provision event, CPR-02, may have none),
            # or `of` the instrument a law gives effect to (changes.record.BOTH_SIDES); for a treatment, `of`
            # the judgment treated, or `by` the judgment that overruled this one (changes.record.TREATED).
            for role in ("by", "of"):
                if role not in told:
                    continue
                other_id = (told.get(role) or {}).get("id")
                other = visible.work(other_id)
                # The other record is not public, or this was announced before it was withdrawn in
                # confidence: say nothing of it. A change to a provision (CPR-02) is still told, without the
                # law that made it, which its summary names by citation where one is recorded (Phase 2B).
                if other is None or row["publication_revision"] <= visible.withheld(other_id):
                    if kind == "legal_effect_recorded" and role == "by" and "provisions" in told:
                        shown.pop("by", None)
                        continue
                    return None
                shown[role] = {
                    "id": told[role]["id"],
                    "title": other["projection"].get("title"),
                    "citation": other["projection"].get("citation"),
                }
            legal_effect, treatment = (shown, None) if kind == "legal_effect_recorded" else (None, shown)
        if kind == "text_version_published" and (not named or row["version_id"] not in work["versions"]):
            return None
        summary = payload.get("summary")
        reference = None
        if kind == "reference_recorded":
            # Told only while the record cited, the record citing and the reference itself may all be
            # told: both records public and neither withdrawn in confidence since, and this the last word
            # recorded on the reference (one withdrawn since is told by its withdrawal alone). The citing
            # record's name is read now and never kept with the event.
            told = payload.get("reference") or {}
            by_id = (told.get("by") or {}).get("id")
            by = visible.work(by_id)
            if (
                by is None
                or row["publication_revision"] <= visible.withheld(by_id)
                or not visible.latest(row["event_id"], row["event_revision"])
            ):
                return None
            reference = {
                "by": {
                    "id": by_id,
                    "title": by["projection"].get("title"),
                    "citation": by["projection"].get("citation"),
                },
                "assertion": "reviewed_citation",
                **({"review_state": "withdrawn"} if told.get("review_state") == "withdrawn" else {}),
            }
            summary = (
                f"The recorded reference to {work['projection'].get('title')} in"
                f" {by['projection'].get('title')} was withdrawn."
                if "review_state" in reference
                else f"Reviewed reference to {work['projection'].get('title')} in"
                f" {by['projection'].get('title')}. No assessment of judicial treatment."
            )
        changed_fields, rights = payload.get("changed_fields", []), None
        if kind == "rights_changed":
            # Where a record's privacy review stands is told to no one. Events recorded before they stopped
            # saying it are read without it, and one that said nothing else is not told at all.
            told_fields = [f for f in changed_fields if f != "privacy_status"]
            if changed_fields and not told_fields:
                return None
            if told_fields != changed_fields and summary and "changed (" in summary:
                summary = rights_summary(payload.get("title"), told_fields)
            changed_fields, rights = told_fields, payload.get("rights")
            if rights and rights.get("decision"):
                reasons = [r for r in rights["decision"].get("reasons", []) if r != PRIVACY_REASON]
                rights = rights | {"decision": rights["decision"] | {"reasons": reasons}}
        if kind == "metadata_corrected" and PUBLICATIONS in changed_fields and not visible.publications(row):
            # Where the record was published may no longer be told (the record is held back, or the
            # publication that made this news was withdrawn in confidence): the rest of the correction is
            # told without it, and a correction that said nothing else is told to no one (M11b-02).
            changed_fields = [f for f in changed_fields if f != PUBLICATIONS]
            if not changed_fields:
                return None
            summary = corrected_summary(payload.get("title"), changed_fields)
        withdrawal = None
        # A record merged into one still public is named to every caller by IDs, with the kept record
        # (D2, 2026-12-06); while the kept one is not public, the merge is told as its withdrawal is.
        merged_into = visible.merged_into(row) if kind == "withdrawal" and not named else None
        # A withdrawal from a record no longer public, told to a keyed caller by IDs only (Withdrawals).
        by_id = (
            kind == "withdrawal"
            and not named
            and (merged_into is not None or (self.keyed and visible.told(row) is not None))
        )
        if kind == "withdrawal":
            # A text version withdrawn from a record still public is named, with what to do and why; so,
            # to a keyed caller, is a record or text withdrawn for a reason that may be told. Anything else
            # says only to revalidate, never that a hidden record exists.
            told = ((payload.get("withdrawal") or {}) if named or by_id else {}) | (
                visible.told(row) or {} if by_id and merged_into is None else {}
            )
            withdrawal = {
                "scope_disclosure": "named" if named or by_id else "revalidate_releases",
                "action": told.get("action", "revalidate"),
                "reason_code": told.get("reason_code"),
            }
            if merged_into is not None:
                withdrawal["merged_into"] = merged_into
                summary = f"This record was merged into {merged_into}; use that record instead."
            elif by_id:
                summary = (
                    "A text of a record that is no longer public was withdrawn. Stop serving copies of it."
                    if row["version_id"]
                    else "A previously public record was withdrawn. Stop serving it and its texts."
                )
            elif not named:
                summary = "A previously public record was withdrawn. Revalidate any copies you keep."
        jurisdiction = None
        if named or by_id or kind in PLACE_EVENTS:
            jurisdiction = {
                "id": row["jurisdiction_id"],
                "name": visible.jurisdiction(row["jurisdiction_id"]),
            }
        version = None
        if kind == "text_version_published" or (
            kind == "withdrawal" and (named or by_id) and row["version_id"]
        ):
            facts = (payload.get("version") or {}) if named or kind == "text_version_published" else {}
            version = {
                "id": row["version_id"],
                "content_hash": facts.get("content_hash"),
                "language": facts.get("language"),
            }
        parent = (
            (payload.get("version_diff") or {}).get("prior_version_id")
            if kind == "text_version_published"
            else None
        )
        disclosed = bool(parent and named and visible.parent_permitted(row, work))
        reason = row["change_reason"]
        if parent and not disclosed:
            reason = "unknown"
            summary = "A new text version was published."
        return {
            "schema_version": payload.get("schema_version", "change-event-1"),
            "event_id": str(row["event_id"]),
            "event_revision": row["event_revision"],
            "event_type": kind,
            "feed_epoch": str(row["feed_epoch"]),
            "publication_revision": row["publication_revision"],
            # In UTC whatever the database session's time zone.
            "committed_at": _time(row["committed_at"]),
            "observed_at": row["observed_at"] and _time(row["observed_at"]),
            "publisher_published_at": row["publisher_published_at"],
            "legal_effective": row["legal_effective"],
            "jurisdiction": jurisdiction,
            "work": self._work(row, payload, work)
            if named
            else (self._ids(row, merged=merged_into is not None) if by_id else None),
            # The record's catalogue authority when the change was recorded, under its current name; null
            # for a change recorded before authorities were, and whenever the record is not named.
            "issuer": visible.authority(row.get("issuer_id")) if named else None,
            # The public series the record was in when the change was recorded, under their names now;
            # never one it left, and none while the record is held back or the filter is switched off.
            "collections": visible.collections(row) if named and series.serving() else [],
            "version": version,
            # The rights record revision in force after the change, where it was recorded (OA-R1).
            "rights_revision": payload.get("rights_revision")
            if named and kind in WITH_RIGHTS_REVISION
            else None,
            "changed_fields": changed_fields if named or kind in BODY_EVENTS else [],
            "change_reason": reason,
            "supersedes": {
                "event_id": str(row["supersedes_event_id"]),
                "event_revision": row["supersedes_revision"],
            }
            if row["supersedes_event_id"]
            else None,
            "summary": summary,
            "sources": payload.get("sources", []) if named or kind in BODY_EVENTS else [],
            "withdrawal": withdrawal,
            "legal_effect": legal_effect,
            # A reviewer's direct treatment of one judgment by another, never an inferred risk (EDT-02).
            "treatment": treatment,
            # One record cites another, as a reviewer confirmed; told only to those who ask for this kind.
            "reference": reference,
            "membership": membership,
            # Never a change of membership: a suspended member remains one.
            "suspension": suspension,
            # A correction's previous values, only for fields that can never have been withheld.
            "previous": payload.get("previous", {}) if named and kind == "metadata_corrected" else {},
            # Re-check both sides on every delivery. The stored comparison may predate a denial. A text
            # replaced in the ordinary way is no longer readable and may still be named; one withdrawn in
            # confidence may not.
            "version_diff": (
                payload.get("version_diff") if disclosed and visible.lineage.comparison(parent) else None
            ),
            # A new revision of the record's rights record: {revision, decision} (G15).
            "rights": rights,
        }

    @staticmethod
    def _ids(row, merged: bool = False):
        """A record that is no longer public, named by its IDs only: every other field is null, but a
        merged record's document class (D2, 2026-12-06)."""
        return {
            "id": row["work_id"],
            "title": None,
            "citation": None,
            "legal_status": None,
            "jurisdiction_id": row["jurisdiction_id"],
            "document_class": row.get("document_class") if merged else None,
            "language": None,
            "url": None,
            "api_url": None,
        }

    def _work(self, row, payload, current=None):
        return {
            "id": row["work_id"],
            "title": payload.get("title"),
            "citation": payload.get("citation"),
            # Whether it is in force now, as the catalogue has it (not as it was when the change was made).
            "legal_status": ((current or {}).get("projection") or {}).get("legal_status"),
            "jurisdiction_id": row["jurisdiction_id"],
            "document_class": row["document_class"],
            "language": row["language"],
            "url": f"{self.origin}/sources/{row['work_id']}",
            "api_url": api_url(self.origin, row["work_id"]),
        }

    def coverage(self) -> dict:
        state = self.state()
        earliest = self.conn.scalar(text(f"SELECT min(committed_at) FROM {self.t['change_event']}"))
        rows = self.conn.execute(
            text(
                f"SELECT p.jurisdiction_id, count(*) FILTER (WHERE p.visible) AS works,"
                f" count(*) FILTER (WHERE p.visible AND cardinality(p.readable_versions) > 0) AS readable,"
                f" (SELECT max(committed_at) FROM {self.t['change_event']} e WHERE e.jurisdiction_id = p.jurisdiction_id)"
                f" AS last_change FROM {self.t['published_state']} p GROUP BY p.jurisdiction_id ORDER BY 1"
            )
        ).mappings()
        visible = _Visibility(self.conn)
        recorded = series.windows(self.conn)
        return {
            "feed_started_at": state["baseline_at"] and _time(state["baseline_at"]),
            "feed_epoch": str(state["epoch"]),
            "earliest_replayable_at": earliest and _time(earliest),
            # With the kind told only to those who name it, while it is recorded (KW-DOC-09).
            "supported_event_types": [*SUPPORTED, *(OPT_IN if references_recorded() else ())],
            "supported_filters": ["jurisdiction", "work", "type", "class", "language", "q"]
            + (["issuer"] if issuer_recorded() else [])
            + (["collection"] if series.serving() and recorded["start"] else []),
            # The first publication recorded with authorities: `issuer` selects nothing before it.
            "issuer_filter_since_revision": state.get("issuer_since_revision"),
            "issuer_filter_since": state.get("issuer_since_at") and _time(state["issuer_since_at"]),
            # When changes began to be recorded by series: `collection` selects nothing earlier, nor in a
            # gap, when recording was switched off. No figure says how much of a series is held.
            "collection_filter_since_revision": recorded["start"] and recorded["start"]["from_revision"],
            "collection_filter_since": recorded["start"] and _time(recorded["start"]["from_at"]),
            "collection_filter_gaps": [
                {
                    "from": _time(gap["from_at"]),
                    "to": gap["to_at"] and _time(gap["to_at"]),
                    "from_revision": gap["from_revision"],
                    "to_revision": gap["to_revision"],
                }
                for gap in recorded["recording_gap"]
            ],
            "jurisdictions": [
                {
                    "id": r["jurisdiction_id"],
                    "name": visible.jurisdiction(r["jurisdiction_id"]),
                    "works": r["works"],
                    "readable_works": r["readable"],
                    "last_change_at": r["last_change"] and _time(r["last_change"]),
                    "last_checked_at": None,
                    "expected_cadence": None,
                    "known_gaps": None,
                }
                for r in rows
                if r["works"]
            ],
            "notice": "Changes to what Open Alvary holds, not every change in a country's law.",
        }


class Withdrawals:
    """What a keyed caller may be told of records and texts that are no longer public (owner decision,
    2026-10-22). A record or text that was public and was withdrawn for a reason that may be told
    (changes.record.DISCLOSED_REASONS: its rights record changed or lapsed, or its approval was withdrawn)
    is named by its IDs in the feed, and reads answer `withdrawn`. One withdrawn for a confidential reason
    (privacy, a legal or court order, another confidential reason, or none recorded), one never public and
    one that never existed are the same: unnamed, and `unavailable`. Nothing announced before a record's
    last confidential withdrawal is told again (changes.record.withhold appends one when a reason turns
    out to be confidential later). Read from the change log: what the last comparison recorded, so a
    record hidden by a write not yet compared is told nothing."""

    def __init__(self, conn: Connection):
        ns = namespace(conn)
        self.conn = conn
        self.t = {n: ns.qualified(conn, "changes", n) for n in ("change_event", "published_state")}
        self.records: dict[str, dict | None] = {}
        self.withheld: dict[str, int] = {}  # work -> publication revision of its last confidential withdrawal
        self.kept: dict[str, str | None] = {}  # merged work -> the public work it went into

    def record(self, work_id: str | None) -> dict | None:
        """The withdrawal of a record that is no longer public, when it may be told: what its latest
        whole-record withdrawal recorded ({action, reason_code, versions}). None while the record is
        public as last recorded, when its latest withdrawal was confidential, and when none is recorded
        (it was never public, or never existed)."""
        if work_id not in self.records:
            latest = self.conn.execute(
                text(
                    f"SELECT e.payload FROM {self.t['change_event']} e JOIN {self.t['published_state']} p"
                    " ON p.work_id = e.work_id AND NOT p.visible WHERE e.work_id = :w AND e.version_id IS NULL"
                    " AND e.event_type IN ('withdrawal', 'catalogue_added')"
                    " ORDER BY e.publication_revision DESC, e.event_revision DESC LIMIT 1"
                ),
                {"w": work_id},
            ).scalar()
            told = (latest or {}).get("withdrawal") or {}
            if told.get("reason_code") == "merged":
                # Told while the record it went into is public, then as nothing (DAT-01).
                kept = self.merged_into(work_id)
                told = {**told, "merged_into": kept} if kept else {}
            self.records[work_id] = told if told.get("reason_code") in DISCLOSED_REASONS else None
        return self.records[work_id]

    def merged_into(self, work_id: str | None) -> str | None:
        """The public record this one was merged into (DAT-01, D2 2026-12-06): a work public as last
        recorded whose catalogue record lists it in former_ids (kept for good, unlike the change log). None
        while the record is public itself, and when nothing public names it: a former ID withdrawn in
        confidence leaves every former_ids (changes.admin withdraw-confidentially)."""
        if not work_id:
            return None
        if work_id not in self.kept:
            from api.store import tables

            sources = tables["sources"].name
            self.kept[work_id] = self.conn.execute(
                text(
                    f"SELECT s.id FROM {sources} s JOIN {self.t['published_state']} p ON p.work_id = s.id"
                    " AND p.visible WHERE CAST(s.payload AS jsonb) -> 'former_ids'"
                    " @> jsonb_build_array(CAST(:w AS text))"
                    f" AND NOT EXISTS (SELECT 1 FROM {self.t['published_state']} m WHERE m.work_id = :w"
                    " AND m.visible) ORDER BY s.id LIMIT 1"
                ),
                {"w": work_id},
            ).scalar()
        return self.kept[work_id]

    def owner(self, kind: str, value: str | None) -> str | None:
        """The record a source, version or anchor ID belongs to."""
        from api.store import tables

        if kind == "source_id" or not value:
            return value
        if kind == "anchor_id":
            structure = tables["structure"]
            value = self.conn.scalar(select(structure.c.version_id).where(structure.c.id == value))
        versions = tables["versions"]
        return value and self.conn.scalar(select(versions.c.source_id).where(versions.c.id == value))

    def merge(self, kind: str, value: str | None) -> str | None:
        """For a source, version or anchor ID of a merged record: the public record it went into, told to
        every caller (D2, 2026-12-06); None otherwise."""
        return self.merged_into(self.owner(kind, value))

    def told(self, row: dict) -> dict | None:
        """For a withdrawal event of a record that is no longer public: what may be told of it, when its
        own reason may be told, so may the record's latest withdrawal, and no confidential withdrawal of
        the record came after it (one withheld later stays unnamed, whatever follows)."""
        told = row["payload"].get("withdrawal") or {}
        work_id = row["work_id"]
        if told.get("reason_code") == "merged":
            # A merge whose kept record is no longer public is told as that record's withdrawal is: by IDs
            # to a keyed caller when it may be told, never with where it went (DAT-01, D2 2026-12-06).
            kept = told.get("merged_into")
            if self.merged_into(work_id) is not None:
                return None  # named to everyone instead (merged_into)
            after = self.record(kept) if kept else None
            if after is None or row["publication_revision"] <= self._withheld(work_id):
                return None
            return {"action": "stop_serving", "reason_code": after.get("reason_code")}
        if told.get("reason_code") not in DISCLOSED_REASONS or self.record(work_id) is None:
            return None
        return told if row["publication_revision"] > self._withheld(work_id) else None

    def _withheld(self, work_id: str) -> int:
        """The publication revision of the record's last confidential withdrawal; 0 when it has none."""
        if work_id not in self.withheld:
            self.withheld[work_id] = self.conn.scalar(
                text(
                    f"SELECT coalesce(max(publication_revision), 0) FROM {self.t['change_event']}"
                    " WHERE work_id = :w AND version_id IS NULL AND event_type = 'withdrawal'"
                    " AND coalesce(payload #>> '{withdrawal,reason_code}', '') <> ALL(:told)"
                ),
                {"w": work_id, "told": list(DISCLOSED_REASONS)},
            )
        return self.withheld[work_id]

    def version(self, version_id: str | None) -> bool:
        """Whether a keyed caller may be told this text was withdrawn: it was public, it is not readable
        as last recorded, and its withdrawal, or its record's, may be told."""
        from api.store import tables

        versions = tables["versions"]
        owner = self.conn.scalar(select(versions.c.source_id).where(versions.c.id == version_id))
        if owner is None:
            return False
        state = self.conn.execute(
            text(f"SELECT visible, readable_versions FROM {self.t['published_state']} WHERE work_id = :w"),
            {"w": owner},
        ).first()
        if state is None:
            return False
        latest = self.conn.execute(
            text(
                f"SELECT event_type, payload, publication_revision FROM {self.t['change_event']}"
                " WHERE version_id = :v AND event_type IN ('text_version_published', 'withdrawal')"
                " ORDER BY publication_revision DESC, event_revision DESC LIMIT 1"
            ),
            {"v": version_id},
        ).first()
        withdrawn = latest is not None and latest.event_type == "withdrawal"
        if withdrawn and (latest.payload.get("withdrawal") or {}).get("reason_code") not in DISCLOSED_REASONS:
            return False  # the text's own withdrawal was confidential (privacy), whatever followed
        if not state.visible:  # the whole record was withdrawn: was this one of its public texts?
            told = self.record(owner)
            return told is not None and (
                version_id in told.get("versions", [])
                or (latest is not None and latest.publication_revision > self._withheld(owner))
            )
        if version_id in state.readable_versions:
            return False
        return withdrawn and latest.publication_revision > self._withheld(owner)

    def merged_item(self, item) -> str | None:
        """For a cited part to check that is not public: the public record its record was merged into,
        told to every caller (D2, 2026-12-06)."""
        if item.anchor_id is not None:
            return self.merge("anchor_id", item.anchor_id)
        return self.merge("version_id", item.version_id)

    def item(self, item) -> bool:
        """For a cited part to check (schema.public.CheckItem) that is not public: whether its text may be
        told withdrawn."""
        return self.anchor(item.anchor_id) if item.anchor_id is not None else self.version(item.version_id)

    def anchor(self, anchor_id: str | None) -> bool:
        """Whether a keyed caller may be told the text this anchor is in was withdrawn."""
        from api.store import tables

        structure = tables["structure"]
        version_id = self.conn.scalar(select(structure.c.version_id).where(structure.c.id == anchor_id))
        return version_id is not None and self.version(version_id)


class _Visibility:
    """Current public state, looked up once per work per request."""

    def __init__(self, conn, rows=()):
        self.conn, self.works, self.names, self.authorities = conn, {}, {}, {}
        self.revisions: dict = {}
        self._withdrawals: Withdrawals | None = None
        self._series: dict | None = None
        self.routes: dict = {}
        self.public_series: dict = {}
        self.lineage = restrictions()
        self.cutoffs = {}
        self.parents = {}
        self.prepare_comparisons(rows)
        self.prepare_series(rows)

    def prepare_series(self, rows) -> None:
        """Load, once for a page, the series each change's routes may still be told for."""
        missing = [r for r in rows if (r["event_id"], r["event_revision"]) not in self.routes]
        if missing:
            self.routes |= series.told(self.conn, missing)

    def series_of(self, row: dict) -> dict:
        key = (row["event_id"], row["event_revision"])
        if key not in self.routes:
            self.prepare_series([row])
        return self.routes[key]

    def collections(self, row: dict) -> list[dict]:
        """The series a change may name: those its record was in, still honoured and public now."""
        current = self.series_of(row)["current"]
        unknown = current - set(self.public_series)
        if unknown:
            found = series.public(self.conn, unknown)
            self.public_series |= {s: found.get(s) for s in unknown}
        return [
            {k: self.public_series[s][k] for k in ("id", "name", "kind")}
            for s in sorted(current)
            if self.public_series[s]
        ]

    def told(self, row: dict) -> dict | None:
        """Withdrawals.told, for a withdrawal event of a record that is no longer public."""
        if self._withdrawals is None:
            self._withdrawals = Withdrawals(self.conn)
        return self._withdrawals.told(row)

    def latest(self, event_id, revision: int) -> bool:
        """Whether this is the last revision recorded of an event."""
        if event_id not in self.revisions:
            self.revisions[event_id] = self.conn.scalar(
                text(
                    "SELECT max(event_revision) FROM "
                    + namespace(self.conn).qualified(self.conn, "changes", "change_event")
                    + " WHERE event_id = :e"
                ),
                {"e": event_id},
            )
        return self.revisions[event_id] == revision

    def publications(self, row: dict) -> bool:
        """Whether a correction that names ``publications`` may still say so: the record is not held back
        now, nothing told of its publications up to this change has been denied since, and, where the
        news was a publication added or altered, at least one of those has not been withdrawn in
        confidence (changes.series; design 3.1, section 3)."""
        if self._series is None:
            self._series = series_tables(self.conn)
        t = self._series
        caused = (
            f"SELECT 1 FROM {t['change_event_series_support']} s WHERE s.event_id = :e"
            " AND s.event_revision = :v AND s.caused"
        )
        return bool(
            self.conn.scalar(
                text(
                    f"SELECT NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id = :w)"
                    f" AND NOT EXISTS (SELECT 1 FROM {t['series_denial']} d WHERE d.work_id = :w"
                    " AND d.occurrence_id IS NULL AND d.through_revision >= :r)"
                    f" AND (NOT EXISTS ({caused}) OR EXISTS ({caused} AND NOT EXISTS (SELECT 1 FROM"
                    f" {t['series_denial']} d WHERE d.occurrence_id = s.occurrence_id"
                    " AND d.through_revision >= :r)))"
                ),
                {
                    "w": row["work_id"],
                    "e": row["event_id"],
                    "v": row["event_revision"],
                    "r": row["publication_revision"],
                },
            )
        )

    def withheld(self, work_id: str) -> int:
        """The publication revision of a record's last confidential withdrawal; 0 when it has none."""
        if self._withdrawals is None:
            self._withdrawals = Withdrawals(self.conn)
        return self._withdrawals._withheld(work_id)

    def prepare_comparisons(self, rows):
        """Load the privacy boundary and prior-version history once per page.
        A later publication must never unlock comparisons from before a privacy withdrawal.
        """
        pairs = {
            (row["work_id"], prior)
            for row in rows
            if row["event_type"] == "text_version_published"
            if (prior := (row["payload"].get("version_diff") or {}).get("prior_version_id"))
        }
        if not pairs:
            return
        if self._withdrawals is None:
            self._withdrawals = Withdrawals(self.conn)
        log = self._withdrawals
        events = log.t["change_event"]
        works = list({w for w, _ in pairs})
        self.load_works(works)
        for work in works:
            self.cutoffs[work] = log.withheld[work] = 0
        for work, cutoff, record in self.conn.execute(
            text(
                f"SELECT work_id, max(publication_revision),"
                " max(publication_revision) FILTER (WHERE version_id IS NULL)"
                f" FROM {events} WHERE work_id = ANY(:works) AND event_type = 'withdrawal'"
                " AND coalesce(payload #>> '{withdrawal,reason_code}', '') <> ALL(:told)"
                " GROUP BY work_id"
            ),
            {"works": works, "told": list(DISCLOSED_REASONS)},
        ):
            self.cutoffs[work] = cutoff
            log.withheld[work] = record or 0
        self.parents.update(dict.fromkeys(pairs))
        for state in self.conn.execute(
            text(
                f"SELECT e.work_id, e.version_id,"
                " max(publication_revision) FILTER (WHERE event_type = 'text_version_published') AS announced,"
                " max(publication_revision) FILTER (WHERE event_type = 'withdrawal'"
                " AND payload #>> '{withdrawal,reason_code}' = ANY(:told)) AS retired,"
                " e.version_id = ANY(s.readable_versions) AS readable"
                f" FROM {events} e JOIN {log.t['published_state']} s USING (work_id)"
                " WHERE s.visible AND e.version_id = ANY(:ids)"
                " GROUP BY e.work_id, e.version_id, s.readable_versions"
            ),
            {"ids": list({v for _, v in pairs}), "told": list(DISCLOSED_REASONS)},
        ):
            self.parents[state.work_id, state.version_id] = state

    def parent_permitted(self, row, work):
        prior = (row["payload"].get("version_diff") or {}).get("prior_version_id")
        if not self.lineage.reference(prior):
            return False
        key = (row["work_id"], prior)
        if key not in self.parents:
            self.prepare_comparisons([row])
        cutoff = self.cutoffs[row["work_id"]]
        state = self.parents[key]
        if cutoff and (
            row["publication_revision"] <= cutoff
            or not state
            or not cutoff < (state.announced or 0) <= row["publication_revision"]
        ):
            return False
        if prior in work["versions"]:
            return True
        return bool(state and not state.readable and (state.retired or 0) > max(cutoff, state.announced or 0))

    def merged_into(self, row: dict) -> str | None:
        """For a merge's withdrawal event: the public record it went into, unless that record, or this one,
        was withdrawn in confidence after the merge was announced (D2, 2026-12-06)."""
        told = row["payload"].get("withdrawal") or {}
        if told.get("reason_code") != "merged":
            return None
        if self._withdrawals is None:
            self._withdrawals = Withdrawals(self.conn)
        kept = self._withdrawals.merged_into(row["work_id"])
        if kept is None or row["publication_revision"] <= max(
            self.withheld(row["work_id"]), self.withheld(kept)
        ):
            return None
        return kept

    def load_works(self, works):
        """Batch the live policy checks for comparisons. No source text is fetched."""
        from api.repositories import LegacyRepository
        from api.store import tables
        from rights.policy import decide

        repository = LegacyRepository(self.conn)
        now = datetime.now(UTC)
        self.works.update(dict.fromkeys(works))
        allowed = {}
        for source, rights in repository.sources(where=tables["sources"].c.id.in_(works)):
            if decide(rights, now=now).metadata:
                allowed[source.id] = rights
                self.works[source.id] = {"projection": source.model_dump(mode="json"), "versions": set()}
        pairs = ((w, h) for w, rights in allowed.items() for h in rights.approved_content_hashes)
        for gate in repository.version_gates_for(pairs):
            if decide(allowed[gate.source_id], gate, now=now).full_text:
                self.works[gate.source_id]["versions"].add(gate.id)

    def work(self, work_id):
        if work_id not in self.works:
            self.works[work_id] = current(self.conn, [work_id]).get(work_id)
        return self.works[work_id]

    def authority(self, authority_id):
        """An authority's ID with its current name and kind, or None where there is none to name."""
        if authority_id is None:
            return None
        if authority_id not in self.authorities:
            from api.store import tables

            table = tables["authorities"]
            payload = self.conn.scalar(select(table.c.payload).where(table.c.id == authority_id)) or {}
            self.authorities[authority_id] = {
                "id": authority_id,
                "name": payload.get("name"),
                "kind": payload.get("kind"),
            }
        return self.authorities[authority_id]

    def jurisdiction(self, jurisdiction_id):
        if jurisdiction_id not in self.names:
            from api.store import tables

            table = tables["jurisdictions"]
            payload = self.conn.scalar(
                text(f"SELECT payload FROM {table.name} WHERE id = :j"), {"j": jurisdiction_id}
            )
            self.names[jurisdiction_id] = (payload or {}).get("name", jurisdiction_id)
        return self.names[jurisdiction_id]


def _said(shown: dict) -> tuple[list[str], list[str]]:
    """What a served event says that could name someone: its summary, the titles and citations it gives,
    its own record's and any other's; and the links it gives."""
    others = [shown.get(kind) or {} for kind in ("legal_effect", "treatment", "reference")]
    records = [shown["work"] or {}, *(other.get(role) or {} for other in others for role in ("by", "of"))]
    words = [shown["summary"], *(record.get(key) for record in records for key in ("title", "citation"))]
    # A reference names the citing record by its ID too, which is part of that record's address.
    links = [
        *shown["sources"],
        *(other.get("evidence_url") for other in others),
        ((shown.get("reference") or {}).get("by") or {}).get("id"),
    ]
    return [w for w in words if w], [link for link in links if link]


def api_url(origin: str, work_id: str) -> str:
    """The record in the API. With accounts on (activation B) the anonymous API answers 410, so
    the link is the keyed one on the API's own domain."""
    if os.getenv("ALVARY_ACCOUNTS") == "1":
        api = os.getenv("ALVARY_API_ORIGIN", "https://api.open.alvary.ai").rstrip("/")
        return f"{api}/api/v1/sources/{work_id}"
    return f"{origin}/api/sources/{work_id}"


def _position(wire):
    return (int(wire[0]), uuid.UUID(wire[1]), int(wire[2]))


def _wire(position):
    return [position[0], str(position[1]), position[2]]


def _time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# ---------- feeds ----------
def atom(events: list[dict], self_url: str, origin: str) -> str:
    updated = events[0]["committed_at"] if events else _time(datetime.now(UTC))
    entries = "".join(
        "<entry>"
        f"<id>urn:uuid:{e['event_id']}</id>"
        f"<title>{escape(_title(e))}</title>"
        f"<updated>{e['committed_at']}</updated>"
        f'<link rel="alternate" href="{escape(_link(e, origin))}"/>'
        f'<category term="{e["event_type"]}"/>'
        f"<summary>{escape(e['summary'] or '')}</summary>"
        "</entry>"
        for e in events
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<id>{escape(self_url)}</id><title>Open Alvary changes</title><updated>{updated}</updated>"
        f'<link rel="self" href="{escape(self_url)}"/><link rel="alternate" href="{escape(origin)}/changes"/>'
        "<author><name>Open Alvary</name></author>"
        f"{entries}</feed>"
    )


def rss(events: list[dict], self_url: str, origin: str) -> str:
    items = "".join(
        "<item>"
        f"<title>{escape(_title(e))}</title>"
        f"<link>{escape(_link(e, origin))}</link>"
        f'<guid isPermaLink="false">urn:uuid:{e["event_id"]}</guid>'
        f"<pubDate>{_rfc822(e['committed_at'])}</pubDate>"
        f"<category>{e['event_type']}</category>"
        f"<description>{escape(e['summary'] or '')}</description>"
        "</item>"
        for e in events
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        f"<title>Open Alvary changes</title><link>{escape(origin)}/changes</link>"
        "<description>Changes to the Open Alvary catalogue of African law.</description>"
        f'<atom:link href="{escape(self_url)}" rel="self" type="application/rss+xml"/>'
        f"{items}</channel></rss>"
    )


LABELS = {
    "catalogue_added": "Added",
    "metadata_corrected": "Corrected",
    "text_version_published": "Text published",
    "legal_effect_recorded": "Legal effect",
    "withdrawal": "Withdrawn",
    "coverage_changed": "Coverage",
    "membership_recorded": "Membership",
    "suspension_recorded": "Suspension",
    "treatment_recorded": "Treatment",
    "rights_changed": "Rights",
}


def _title(event):
    name = (event["work"] or {}).get("title") or (event["jurisdiction"] or {}).get("name") or "A record"
    return f"{LABELS.get(event['event_type'], event['event_type'])}: {name}"


def _link(event, origin):
    return (event["work"] or {}).get("url") or f"{origin}/changes"


def _rfc822(stamp: str) -> str:
    moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return moment.strftime("%a, %d %b %Y %H:%M:%S +0000")
