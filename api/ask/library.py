"""The published texts, as the assistant reads them.

``StoreLibrary`` reads them from the service's own database, and is what the service uses. ``SiteLibrary``
reads them from a running OpenAlvary over its public addresses, the Law check tools and the website's data
path: slower, but it needs no copy of the corpus. Each holds what it read for a short while only, so a text
that is withdrawn is not quoted long after."""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace

import httpx
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.catalogue import EDGE_ORDER, InvalidSearch, LegacyCatalogue, SourceUnavailable
from api.law_check import DEFAULT_MAX_EVIDENCE_BYTES, DEFAULT_MAX_UNITS
from api.repositories import LegacyRepository, PublicUnavailable
from api.store import check_legacy_authority
from api.text_index import Filters
from retrieval.pack import Request, Retriever

KINDS = ("section", "article", "regulation", "rule", "schedule", "annex", "paragraph")
FURNITURE = {"preamble", "contents", "notice", "signature"}
UNNUMBERED = 400  # the shortest run of words outside the numbered parts that is more than a title or a stamp
JURISDICTIONS = {"ng": "Nigeria"}  # the first version; each is added when its texts are ready for it
KEEP_SECONDS = 600
KEEP_READ_SECONDS = 60  # its own database is near enough to ask again
READS_AT_ONCE = 4
KEEP_WEIGHT, NODE_WEIGHT = 96 * 1024 * 1024, 1600  # bytes, about; a part of a text weighs so much
KEEP_ITEMS = 400
MOST_TITLES, PAGE = 1000, 100  # laws whose titles are listed for the model: about 20,000 tokens at the most
TOO_LONG, PORTION = 8000, 5000  # characters: a longer section is read in portions of about so much
# One address may run about four of the live site's text searches at a time, and is refused past that. A
# question makes ten or more: they wait here for their turn, first come first served.
TOOLS_AT_ONCE, TOOL_PATIENCE = 4, 40.0


class LibraryError(RuntimeError):
    """The texts could not be read."""


@dataclass(frozen=True)
class Passage:
    anchor_id: str
    source_id: str
    locator: str
    title: str
    citation: str
    heading: str
    text: str
    status: str | None = None
    changes: tuple = ()  # changes.Change, once checked
    changes_note: str = ""  # what the check could not settle
    part: int = 0  # which portion of a section too long to read whole, from 1; 0 is the section itself
    matched: str = ""  # the words a search found in it
    recorded: str = ""  # for a later law's words kept with this law's changes: the address they were read at

    @property
    def key(self) -> tuple[str, int]:
        """One of these to a passage: the portions of a long section share its address."""
        return self.anchor_id, self.part

    def but(self, **values) -> Passage:
        return replace(self, **values)


@dataclass(frozen=True)
class Law:
    id: str
    title: str
    year: int | None
    status: str | None
    status_note: str
    official_url: str | None
    has_text: bool
    about: str = ""  # how its text begins, when its title does not say what it is about


@dataclass
class _Kept:
    seconds: float = KEEP_SECONDS
    items: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    asking: dict = field(default_factory=dict)  # one lock for each thing being read now

    def get(self, key):
        with self.lock:
            at, value = self.items.get(key, (0.0, None))
        return value if time.monotonic() - at < self.seconds and at else None

    @contextmanager
    def reading(self, key):
        """Two who want the same thing at once read it once: the second waits and finds it kept."""
        with self.lock:
            mine = self.asking.setdefault(key, [threading.Lock(), 0])
            mine[1] += 1
        try:
            with mine[0]:
                yield
        finally:
            with self.lock:
                mine[1] -= 1
                if not mine[1]:
                    self.asking.pop(key, None)

    def put(self, key, value):
        with self.lock:
            if len(self.items) >= KEEP_ITEMS:
                for old in sorted(self.items, key=lambda k: self.items[k][0])[: KEEP_ITEMS // 4]:
                    del self.items[old]
            self.items[key] = (time.monotonic(), value)
        return value


SIMPLE = re.compile(r"(sec|art|reg|rule|para)_([^_]+)")


def pinpoint(title: str, locator: str, label: str = "") -> str:
    m = SIMPLE.fullmatch(locator)
    if m:
        word = {"sec": "s.", "art": "art.", "reg": "reg.", "rule": "r.", "para": "para."}[m[1]]
        return f"{title}, {word} {m[2]}"
    return f"{title}, {label or locator}" if locator and locator != "document" else title


def portions(p: Passage) -> list[Passage]:
    """A section too long to read whole, cut between its paragraphs."""
    if len(p.text) <= TOO_LONG:
        return [p]
    cuts, room = [[]], 0
    for line in p.text.split("\n"):
        for piece in [line[i : i + PORTION] for i in range(0, len(line), PORTION)] or [""]:
            if room + len(piece) > PORTION and cuts[-1]:
                cuts.append([])
                room = 0
            cuts[-1].append(piece)
            room += len(piece) + 1
    out = []
    for n, lines in enumerate(cuts, 1):
        name = f"{p.heading[:100]} (portion {n} of {len(cuts)})"
        out.append(p.but(text="\n".join(lines).strip(), heading=name, part=n))
    return [x for x in out if x.text]


EFFECT = {
    "substituted": "Replaced",
    "inserted": "Added to",
    "repealed": "Repealed",
    "words_amended": "Amended",
    "renumbered": "Renumbered",
}
RECORDED = "These are the amending law's words as a reviewer recorded them. Whether that law has itself been changed since was not checked."


def part_elsewhere(c: dict) -> str:
    """The part of another law that a change reached, in words the law being read had put there."""
    law = c.get("amended_law") or "another law"
    part = ", ".join(c.get("inserted") or []) or c.get("affected") or ""
    return law if part in ("", "whole") else f"{part} of {law}"


def recorded(source_id: str, c: dict) -> list[Passage]:
    """The amending law's words as a reviewer recorded them with a change, as passages to cite. The amending
    law may have no record here: the words stand under the law they change, by the change's own ID."""
    words = (c.get("amending_words") or "").strip()
    if not words:
        return []
    by, where = c.get("amending_citation") or "A later law", c.get("amending_provision") or ""
    citation = where if by in where else ", ".join(x for x in (by, where) if x)
    part = ", ".join(c.get("inserted") or []) or c.get("affected") or ""
    if c.get("relation") == "on_words_put_in":
        part = part_elsewhere(c)
    did = "added" if c.get("effect") == "inserted" else EFFECT.get(c.get("effect"), "Changed").lower()
    heading = "The whole law: " + did if part == "whole" else f"{part}: {did}" if part else did.capitalize()
    return portions(
        Passage(
            c["event_id"],
            source_id,
            c["event_id"],
            by,
            citation,
            heading,
            words,
            changes_note=RECORDED,
            recorded=c.get("evidence_url") or "-",
        )  # fmt: skip
    )


def _bare(s: str) -> str:
    return re.sub(r"\W+", "", s).lower()


def whole(piece: Passage, parts: list[Passage]) -> Passage:
    """The section, or the portion of a long one, that a piece found by a search is from. A search gives as
    little as one sentence, and an answer written from that takes the rest of the section for missing."""
    if "__def_" in piece.locator:
        return piece  # a definition is complete in itself
    words = _bare(piece.text)[:80]
    if not words:
        return piece
    near = [p for p in parts if p.anchor_id == piece.anchor_id or piece.locator.startswith(f"{p.locator}__")]
    # Its address is no proof: a paragraph can carry the number of the section before it. Its words are.
    for p in [*near, *parts]:
        if words in _bare(p.text):
            return p.but(matched=piece.text)
    return piece


def law_of(item: dict) -> Law:
    year = item.get("year")
    if not year and (m := re.search(r"\b(1[89]\d\d|20\d\d)\b", item.get("title") or "")):
        year = int(m[1])
    return Law(
        id=item["id"],
        title=item.get("title") or item["id"],
        year=year,
        status=item.get("legal_status_detail") or item.get("legal_status"),
        status_note=item.get("status_note") or "",
        official_url=item.get("canonical_url"),
        has_text=bool(item.get("has_full_text")),
    )


# The words of a title that only says who was written to: "Letter to All Deposit Money Banks".
SENT_TO = set(
    "letter circular notice re to all the and of in other a an on for by deposit money commercial merchant bank banks banking "
    "non interest discount house houses microfinance mortgage primary development finance financial company companies "
    "institution institutions operator operators payment payments service services provider providers authorised authorized "
    "dealer dealers insurance insurer insurers broker brokers general public stakeholders licensed nigeria nigerian "
    "dmbs mfbs ofis nbfis psps mmos".split()
)
MOST_ABOUT, ABOUT = 50, 400


def says_nothing(title: str) -> bool:
    return not set(re.findall(r"[a-z]+", title.lower())) - SENT_TO


def opening(words: str) -> str:
    """The first full sentence or so of a letter, past its letterhead and the line that names it."""
    lines = (" ".join(x.split()) for x in words.split("\n"))
    return next((x[:ABOUT] for x in lines if len(x) >= 120 and not x.isupper()), "")


class Library:
    """What the assistant asks of the texts. Where they are read from is the subclass's: ``_evidence`` is a
    text search's answer, ``_found`` a catalogue search's, and ``_record`` a record's page ("") or one of its
    parts, each as the website's data path and Law check give it, or None when it is not published."""

    base = ""  # what a record's address starts with

    def _evidence(self, query: str, jurisdiction: str) -> dict | None:
        raise NotImplementedError

    def _found(self, query: str, jurisdiction: str) -> dict | None:
        raise NotImplementedError

    def _record(self, part: str, source_id: str, cursor: str | None = None) -> dict | None:
        raise NotImplementedError

    def search(self, query: str, jurisdiction: str) -> list[Passage]:
        """At most five provisions with their words, best first."""
        got = self._evidence(query[:1000], jurisdiction)
        return [
            Passage(
                anchor_id=x["anchor_id"],
                source_id=x["source_id"],
                locator=x.get("locator") or "",
                title=x.get("title") or "",
                citation=(
                    # Named as the sections read from the law itself are, so one Act has one name in an answer.
                    pinpoint(x["title"], x["locator"])
                    if x.get("title") and SIMPLE.fullmatch(x.get("locator") or "")
                    else x.get("citation") or x.get("title") or ""
                ),
                heading=x.get("heading") or "",
                text=x["text"],
                status=(x.get("currentness") or {}).get("state"),
            )
            for x in (got or {}).get("evidence") or []
            if x.get("text") and x.get("anchor_id") and x.get("source_id")
        ]

    def catalogue(self, query: str, jurisdiction: str) -> list[Law]:
        """Laws by the words of their titles and details, best first."""
        got = self._found(query[:200], jurisdiction)
        return [law_of(x) for x in (got or {}).get("items") or []]

    def titles(self, jurisdiction: str) -> list[Law]:
        """Every law held with its text, by title. Empty when they cannot be listed, or are too many to list:
        a part of the list would be taken for all of it."""
        return []

    def law(self, source_id: str) -> Law | None:
        got = self._record("", source_id)
        return law_of(got) if got else None

    def sections(self, source_id: str) -> list[Passage]:
        """Every section of the law's published English text, in order, with its words."""
        got = self._record("text", source_id)
        if not got or not got.get("canonical_text"):
            return []
        if (got.get("text") or {}).get("language") not in (None, "en"):
            return []
        law = self.law(source_id)
        title, raw, out = law.title if law else source_id, got["canonical_text"].encode(), []
        # A paragraph outside every section comes without an address of its own: it cannot be cited.
        nodes = [n for n in got["nodes"] if "id" in n and n["kind"] in KINDS]
        # A letter or circular with no numbered part is one provision, the whole of it.
        nodes = nodes or [
            n | {"heading": title} for n in got["nodes"] if "id" in n and n["kind"] == "document"
        ]
        out += self._unnumbered(got["nodes"], nodes, raw, source_id, title, law)
        inside = -1  # a section within a schedule already listed is part of it
        for n in nodes:
            if n["end_byte"] <= inside:
                continue
            inside = n["end_byte"]
            words = raw[n["start_byte"] : n["end_byte"]].decode(errors="ignore").strip()
            label = n.get("label") or ""
            heading = n.get("heading") or " ".join(words.split())[:140]
            out.append(
                Passage(
                    n["id"], source_id, n.get("locator") or "", title,
                    pinpoint(title, n.get("locator") or "", label), heading, words, law.status if law else None,
                )
            )  # fmt: skip
        return out

    @staticmethod
    def _unnumbered(every, nodes, raw, source_id, title, law) -> list[Passage]:
        """What stands outside every numbered part, as one provision. A circular often states its rule in plain
        paragraphs and numbers only the exceptions. An Act's certificate, contents and opening words are left out."""
        whole = next((n for n in every if n["kind"] == "document" and "id" in n), None)
        if not whole or whole["id"] in {n["id"] for n in nodes}:
            return []
        taken = [n for n in every if n["kind"] in FURNITURE] + nodes
        gaps, at = [], 0
        for start, end in [*sorted((n["start_byte"], n["end_byte"]) for n in taken), (len(raw), len(raw))]:
            gaps.append(raw[at : max(at, start)].decode(errors="ignore").strip())
            at = max(at, end)
        words = "\n\n".join(g for g in gaps if len(g) >= UNNUMBERED)
        if not words:
            return []
        status = law.status if law else None
        return [
            Passage(
                whole["id"], source_id, "document", title, title, "Outside the numbered parts", words, status
            )
        ]

    def parts(self, source_id: str) -> list[Passage]:
        """The law's sections, the long ones in portions, and after them the words later laws gave it, where a
        reviewer recorded them: a section inserted since is in no published text."""
        own = [x for p in self.sections(source_id) for x in portions(p)]
        try:
            later = [c for c in self.reviewed_changes(source_id) if not c.get("superseded_by")]
        except LibraryError:
            later = []  # the check for later changes says that it could not be finished
        return own + [x for c in later for x in recorded(source_id, c)]

    def _pages(self, part: str, source_id: str) -> list[dict]:
        page = self._record(part, source_id) or {}
        items = list(page.get("items") or [])
        seen = set()
        while cursor := page.get("next_cursor"):
            if cursor in seen or len(seen) >= 50:
                raise LibraryError("incomplete")
            seen.add(cursor)
            page = self._record(part, source_id, cursor)
            if not page:
                raise LibraryError("incomplete")
            items.extend(page.get("items") or [])
        return items

    def reviewed_changes(self, source_id: str) -> list[dict]:
        return self._pages("legal-changes", source_id)

    def links(self, source_id: str) -> list[dict]:
        return self._pages("relationships", source_id)


class SiteLibrary(Library):
    def __init__(self, base: str = "https://open.alvary.ai", client: httpx.Client | None = None):
        self.base = base.rstrip("/")
        self._client = client or httpx.Client(
            timeout=30, headers={"User-Agent": "open-alvary-ask-bot"}, limits=httpx.Limits(max_connections=16)
        )
        self._kept = _Kept()
        self._turn = threading.BoundedSemaphore(TOOLS_AT_ONCE)

    # ---------- reading ----------
    def _send(self, ask) -> httpx.Response:
        for attempt in range(4):
            try:
                r = ask()
            except httpx.HTTPError as e:
                if attempt == 3:
                    raise LibraryError(type(e).__name__) from None
                time.sleep(0.5)
                continue
            if r.status_code in (429, 502, 503) and attempt < 3:
                time.sleep(min(float(r.headers.get("Retry-After") or 2), 20))
                continue
            return r
        raise LibraryError("no answer")

    def _site(self, path: str, params: dict | None = None) -> dict | None:
        # Keep public records only. Search terms may contain the reader's question.
        key = (path, (params or {}).get("cursor")) if path != "/search" else None
        with self._kept.reading(key) if key else nullcontext():
            kept = self._kept.get(key) if key else None
            if kept is not None:
                return kept
            r = self._send(lambda: self._client.get(self.base + "/site/v1" + path, params=params))
            if r.status_code in (404, 410):
                return None
            if r.status_code != 200:
                raise LibraryError(f"status {r.status_code}")
            return self._kept.put(key, r.json()) if key else r.json()

    def _tool(self, name: str, arguments: dict) -> dict | None:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        head = {"Accept": "application/json, text/event-stream"}
        until = time.monotonic() + TOOL_PATIENCE
        while True:
            with self._turn:
                r = self._send(lambda: self._client.post(self.base + "/agents/mcp", json=body, headers=head))
                if r.status_code != 200:
                    raise LibraryError(f"status {r.status_code}")
                result = r.json().get("result") or {}
                said = "".join(c.get("text", "") for c in result.get("content") or [])
                if not result.get("isError"):
                    try:
                        return json.loads(said[said.index("{") :])
                    except ValueError:
                        return None
                wait = re.search(r"rate_limited.*?(\d+) second", said)
                if not wait and "busy" not in said:
                    return None
                pause = int(wait[1]) + 0.2 if wait else 1.0
                if time.monotonic() + pause > until:
                    raise LibraryError("busy")
                # The turn is kept while it waits, so the searches behind it do not knock in the meantime.
                time.sleep(pause)

    def _evidence(self, query: str, jurisdiction: str) -> dict | None:
        asked = {"query": query, "language": "en", "jurisdictions": [jurisdiction]}
        return self._tool("retrieve_evidence", asked)

    def _found(self, query: str, jurisdiction: str) -> dict | None:
        return self._site("/search", {"q": query, "jurisdiction": jurisdiction})

    def _record(self, part: str, source_id: str, cursor: str | None = None) -> dict | None:
        return self._site(
            f"/sources/{source_id}" + (f"/{part}" if part else ""), {"cursor": cursor} if cursor else None
        )


class _Texts:
    """Published texts and their parts, the ones used last. A published version is never changed (Store.save
    refuses it), so its words may be kept; whether it may still be shown is asked of the database every time,
    before what is kept here is used (LegacyCatalogue.version)."""

    def __init__(self, room: int = KEEP_WEIGHT):
        self.room, self.weight = room, 0
        self.lock, self.items = threading.Lock(), OrderedDict()

    def get(self, key, load, weigh):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key][0]
        value = load()
        with self.lock:
            if key not in self.items:
                self.items[key] = value, weigh(value)
                self.weight += self.items[key][1]
            while self.weight > self.room and self.items:
                self.weight -= self.items.popitem(last=False)[1][1]
        return value


class _Repository(LegacyRepository):
    def __init__(self, connection, texts: _Texts):
        super().__init__(connection)
        self.texts = texts

    def version(self, version_id, source_id):
        load = super().version
        return self.texts.get(
            ("text", version_id, source_id),
            lambda: load(version_id, source_id),
            lambda v: 2 * len(v.canonical_text),
        )


class _Catalogue(LegacyCatalogue):
    def _ordered_nodes(self, version):
        load = super()._ordered_nodes
        key = ("parts", version.id, version.content_hash)
        return list(
            self.repository.texts.get(key, lambda: tuple(load(version)), lambda ns: NODE_WEIGHT * len(ns))
        )


class StoreLibrary(Library):
    """The service's own catalogue, read in this process through the same functions, and so the same rights
    checks, as the website and Law check: a text that may not be shown is not found here either. It takes no
    admission and counts as no reader's visit. It uses at most ``READS_AT_ONCE`` of the service's database
    connections, so questions cannot keep the website waiting."""

    def __init__(self, store):
        self.store = store
        self._kept, self._texts = _Kept(KEEP_READ_SECONDS), _Texts()
        self._turn = threading.BoundedSemaphore(READS_AT_ONCE)

    def _read(self, key: tuple | None, ask) -> dict | None:
        with self._kept.reading(key) if key else nullcontext():
            kept = self._kept.get(key) if key else None
            if kept is not None:
                return kept
            try:
                with self._turn, self.store.engine.begin() as connection:
                    if connection.dialect.name == "postgresql":
                        connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                    check_legacy_authority(connection, write=False)
                    got = ask(_Catalogue(_Repository(connection, self._texts)))
            except (SourceUnavailable, InvalidSearch):
                return None
            except (SQLAlchemyError, ValidationError, PublicUnavailable) as e:
                raise LibraryError(type(e).__name__) from None
            return self._kept.put(key, got) if key else got

    def _evidence(self, query: str, jurisdiction: str) -> dict | None:
        asked = Request(
            query=query,
            filters=Filters(jurisdictions=(jurisdiction,), language="en"),
            max_units=DEFAULT_MAX_UNITS,
            max_evidence_bytes=DEFAULT_MAX_EVIDENCE_BYTES,
        )
        return self._read(
            None,
            lambda c: Retriever(c).retrieve(asked).model_dump(mode="json"),
        )

    def _found(self, query: str, jurisdiction: str) -> dict | None:
        def ask(c):
            page, _ = c.browse(
                query=query, filters={"jurisdiction": jurisdiction}, sort="relevance", limit=20, offset=0
            )
            return {"items": [x.model_dump(mode="json") for x in page.items]}

        return self._read(None, ask)

    def titles(self, jurisdiction: str) -> list[Law]:
        def ask(c):
            items, total = [], 1
            for start in range(0, MOST_TITLES, PAGE):
                if start < total:
                    page, _ = c.browse(
                        filters={"jurisdiction": jurisdiction, "access": "open"},
                        sort="title",
                        limit=PAGE,
                        offset=start,
                    )
                    total = page.total
                    items += [x.model_dump(mode="json") for x in page.items]
            return {"items": items if total <= MOST_TITLES else []}

        got = self._read(("titles", jurisdiction), ask)
        laws = [x for x in map(law_of, (got or {}).get("items") or []) if x.has_text]
        unclear = [x.id for x in laws if says_nothing(x.title)][:MOST_ABOUT]
        return [
            replace(x, about=opening("\n".join(p.text for p in self.sections(x.id))))
            if x.id in unclear
            else x
            for x in laws
        ]

    def _record(self, part: str, source_id: str, cursor: str | None = None) -> dict | None:
        ask = {
            "": lambda c: c.source(source_id).model_dump(mode="json"),
            "text": lambda c: c.reading(source_id),
            "legal-changes": lambda c: c.legal_changes(source_id, limit=100, cursor=cursor).model_dump(
                mode="json"
            ),
            "relationships": lambda c: c.relationships(
                source_id, kinds=set(EDGE_ORDER) - {"enables"}, limit=20, cursor=cursor
            ).model_dump(mode="json"),
        }[part]
        return self._read((part, source_id, cursor), ask)
