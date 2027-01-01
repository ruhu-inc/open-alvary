"""What a later law did to the words being read, where the text served may not show it (legal-status plan,
Phase 2B, 2026-12-07: sections 4.2 and 9.2–9.4).

A law in force may have sections a later law substituted, repealed, amended in their words, renumbered, or
new sections inserted between them. The published text is the law as published, so its words can be out of
date for those parts while the law stays in force. Each read of a part (retrieve_evidence, check_currentness,
get_anchor, search_text) is qualified with the reviewed changes (corpus.legal_change) that reach it and that
the text served may not include, so an assistant never presents superseded words as current law. All
surfaces call ``unapplied``, so they cannot disagree.

- Which changes reach a read (9.2): a change to the whole law, to the part read, to a part holding it, or to
  a part inside it (a change to s. 5(2) qualifies a read of s. 5 and of the Part holding it). An insertion
  reaches the provision it follows and what holds that.
- Whether the text includes it (9.3): the reviewed answer for this text (its version id; S1 Q04.2): "yes"
  leaves the read unqualified, "no" and "partly" qualify it, and no answer for this version means it may not
  include the change. An answer kept only by content hash names no edition and counts as none. A text that includes a change dated after the date asked is told so: historical reads never
  get later words silently.
- When (4.2): in effect on the date asked (today without one), prospective (certainly later) or uncertain
  (no certain date, or a condition).
- Budget (BUD-01): at most ``MAX_ENTRIES`` per read, newest first, with the total; every change is listed by
  get_legal_changes.

Textual changes never decide whether a provision is in force (retrieval.legal_time): the status and the words
included in the edition are separate questions.
"""

import calendar
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection

MAX_ENTRIES = 5
VERBS = {
    "substituted": "was substituted",
    "repealed": "was repealed",
    "words_amended": "had words amended",
    "renumbered": "was renumbered",
}
INCLUDED = {
    "no": "this text does not include the change",
    "partly": "this text includes only part of the change",
    "unknown": "this text may not include the change",
}


@dataclass(frozen=True)
class Change:
    """A row of corpus.legal_change."""

    event_id: str
    effect: str
    scope: str
    locators: tuple[str, ...]
    date_from: date | None
    precision: str = "day"
    conditions: str | None = None
    inserted: tuple[str, ...] = ()
    insert_after: str | None = None
    amending_work: str | None = None
    amending_citation: str | None = None
    amending_provision: str | None = None
    amending_locator: str | None = None
    in_texts: dict = field(default_factory=dict)
    evidence_url: str | None = None
    supersedes: str | None = None
    note: str | None = None
    date_to: date | None = None
    reviewed_at: datetime | None = None
    amending_words: str | None = None
    # The law changed: its record (none where it is not public), its name as cited where it has none, and
    # the section as cited where no text here has it (amendment chains, 2027-01-01).
    affected_work: str | None = None
    affected_citation: str | None = None
    affected_provision: str | None = None
    # The earlier Act, its part and that part as cited, which put the changed words into the law.
    put_in_by_work: str | None = None
    put_in_by_locator: str | None = None
    put_in_by_provision: str | None = None
    near: str | None = None  # for a section put in later: the part the text has that it follows


def holds(outer: str, inner: str) -> bool:
    return inner == outer or inner.startswith(outer + "__")


def reaches(change: Change, locator: str, inner: Iterable[str] = (), outer: Iterable[str] = ()) -> bool:
    """Whether a change qualifies a read of ``locator``: ``inner`` are the locators of the parts inside it,
    ``outer`` those of the parts the structure places around it. Both ways: a change to a part inside the
    part read, or to a part holding it, reaches it (9.2)."""
    if change.scope == "whole" and change.effect != "inserted":
        return True
    inner, outer = set(inner), set(outer)
    targets = [change.insert_after] if change.effect == "inserted" else list(change.locators)
    targets.append(change.near)
    return any(t and (holds(t, locator) or holds(locator, t) or t in outer or t in inner) for t in targets)


def affected(change: Change, label: Callable[[str], str]) -> str:
    """The part changed as cited, or "whole"; for an insertion the part it follows, or is put into."""
    if change.effect == "inserted":
        return label(change.insert_after) if change.insert_after else change.affected_provision or ""
    if change.scope == "whole":
        return "whole"
    return change.affected_provision or ", ".join(label(x) for x in change.locators)


def _period_end(change: Change) -> date:
    day = change.date_from
    if change.precision == "year":
        return date(day.year, 12, 31)
    if change.precision == "month":
        return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
    return day


def timing(change: Change, at: date) -> str:
    """in_effect (certainly on or before ``at``), prospective (certainly after) or uncertain."""
    if change.date_from is None or change.precision == "unknown" or change.conditions:
        return "uncertain"
    if change.date_from > at:
        return "prospective"
    return "in_effect" if _period_end(change) <= at else "uncertain"


def _day(value: date | None) -> str:
    return f"{value.day} {value.strftime('%B')} {value.year}" if value else ""


def statement(change: Change, label: Callable[[str], str], when: str, included: str) -> str:
    """One plain sentence: "s. 5 was substituted by the Finance Act 2024, s. 3, from 1 March 2024; this
    text does not include the change." """
    by = ", ".join(x for x in (change.amending_citation, change.amending_provision) if x) or "a later law"
    if not change.amending_citation:
        by = f"a later law ({change.amending_provision})" if change.amending_provision else "a later law"
    if change.effect == "inserted":
        where = "after" if change.insert_after else "in"
        what = f"{', '.join(change.inserted) or 'A provision'} was inserted {where} {affected(change, label)}"
    else:
        parts = affected(change, label) if change.scope != "whole" else "The law"
        what = f"{parts} {VERBS.get(change.effect, 'was changed')}"
    if when == "prospective":
        dated = f"from {_day(change.date_from)}, after the date asked"
    elif when == "uncertain":
        dated = "on a date that is not certain" + (f" ({change.conditions})" if change.conditions else "")
    else:
        dated = f"from {_day(change.date_from)}"
    sentence = f"{what} by {by}, {dated}; {included}."
    return sentence[0].upper() + sentence[1:]


def unapplied(
    changes: list[Change],
    locator: str,
    inner: Iterable[str],
    outer: Iterable[str],
    as_of: date | None,
    today: date,
    version_id: str,
    label: Callable[[str], str] = lambda locator: locator,
    anchor_of: Callable[[str, str], str | None] = lambda work, locator: None,
) -> tuple[list[dict], int]:
    """The changes a read of ``locator`` in the text ``version_id`` is qualified with, newest first, at
    most MAX_ENTRIES, and how many there are in all. ``label``: a locator as it is cited ("s. 5(2)");
    ``anchor_of``: the anchor of the amending provision, where it is public."""
    inner, outer = list(inner), list(outer)
    superseded = {c.supersedes for c in changes if c.supersedes}
    at = as_of or today
    found = []
    for change in changes:
        if change.event_id in superseded or not reaches(change, locator, inner, outer):
            continue
        when = timing(change, at)
        answer = (change.in_texts or {}).get(version_id, "unknown")
        if answer == "yes":
            if as_of is None or when != "prospective":
                continue  # the words served include it
            included = "this text includes the change, which takes effect after the date asked"
        else:
            included = INCLUDED.get(answer, INCLUDED["unknown"])
        found.append(
            {
                "event_id": change.event_id,
                "effect": change.effect,
                "affected": affected(change, label),
                "affected_locators": list(change.locators),
                **({"inserted": list(change.inserted), "insert_after": change.insert_after}
                   if change.effect == "inserted" else {}),
                "amending_citation": change.amending_citation,
                "amending_provision": change.amending_provision,
                "amending_work_id": change.amending_work,
                "amending_anchor_id": anchor_of(change.amending_work, change.amending_locator)
                if change.amending_work and change.amending_locator
                else None,
                "effective_from": change.date_from,
                "precision": change.precision,
                "timing": when,
                "in_this_text": answer if answer in ("no", "partly", "yes") else "unknown",
                "evidence_url": change.evidence_url,
                "statement": statement(change, label, when, included),
            }
        )  # fmt: skip
    found.sort(key=lambda e: (e["effective_from"] or date.max, e["event_id"]), reverse=True)
    return found[:MAX_ENTRIES], len(found)


def summary(
    changes: list[Change], version_ids: Iterable[str], label: Callable[[str], str], limit=50
) -> dict | None:
    """What a record's reader should know before reading any part (4.2, get_source): how many reviewed
    changes there are, the parts they touch (up to ``limit``, then how many more), and how many no public
    text of the law is recorded as including."""
    superseded = {c.supersedes for c in changes if c.supersedes}
    live = [c for c in changes if c.event_id not in superseded]
    if not live:
        return None
    ids = list(version_ids)
    parts = list(dict.fromkeys(
        label(x) if x and c.effect != "inserted" and c.scope != "whole" else affected(c, label)
        for c in live for x in (c.locators or ("",)))
    )  # fmt: skip
    missing = sum(1 for c in live if not any((c.in_texts or {}).get(v) == "yes" for v in ids))
    return {
        "total": len(live),
        "affected": parts[:limit],
        "affected_more": max(0, len(parts) - limit),
        "not_in_text": missing,
    }


ANSWERS = {"yes": "included", "no": "omitted", "partly": "partial"}
CAUSES = 3  # laws named as making the changes a page has no room for


def bounded(changes: list[Change], version_id: str, today: date, listed: Iterable[str] = ()) -> dict:
    """What one text includes of every current change, each counted once whatever a page has room to list
    (Q04.2, bounded summary; AR06). ``timing`` says when the ones it does not include, or may not, take
    effect, apart: in effect, still to come, or not certain. ``assessed_on`` is the day the last of them
    was reviewed. ``unlisted`` explains the ones a page of ``listed`` events leaves out: how many each
    law made, the laws that made most first and at most CAUSES of them, with the official source where
    the law is public. It never lists those changes one by one: a reader's page has one window only."""
    superseded = {c.supersedes for c in changes if c.supersedes}
    live = [c for c in changes if c.event_id not in superseded]
    counts = {"included": 0, "omitted": 0, "partial": 0, "unchecked": 0}
    timings = {"in_effect": 0, "prospective": 0, "uncertain": 0}
    listed, laws = set(listed), {}
    for change in live:
        answer = ANSWERS.get((change.in_texts or {}).get(version_id), "unchecked")
        counts[answer] += 1
        if answer == "included":
            continue
        timings[timing(change, today)] += 1
        if change.event_id not in listed:
            law = laws.setdefault(change.amending_citation, {"count": 0, "evidence_url": None})
            law["count"] += 1
            law["evidence_url"] = law["evidence_url"] or change.evidence_url
    seen = [c.reviewed_at for c in live if c.reviewed_at]
    causes = sorted(laws.items(), key=lambda item: (item[0] is None, -item[1]["count"], item[0] or ""))
    return counts | {
        "timing": timings,
        "assessed_on": max(seen).astimezone(UTC).date().isoformat() if seen else None,
        "unlisted": {
            "total": sum(law["count"] for _, law in causes),
            "laws": [{"amending_citation": name, **law} for name, law in causes if name][:CAUSES],
        },
    }


def _near(change: Change, among: list[Change]) -> str | None:
    """Where a section that no text here has would stand: after the part its recorded insertion follows."""
    bare = lambda s: re.sub(r"\s+", "", s).lower()  # noqa: E731
    name = bare(change.affected_provision)
    for other in among:
        if other.effect == "inserted" and other.insert_after:
            if any(name == bare(n) or name.startswith(bare(n) + "(") for n in other.inserted):
                return other.insert_after
    return None


# --- reading the rows ----------------------------------------------------------------------------------


class Changes:
    """The reviewed changes of each work, read once per work for one request."""

    def __init__(self, conn: Connection):
        self.conn = conn
        self.table = None
        if conn.dialect.name == "postgresql":
            from changes.record import namespace

            table = namespace(conn).qualified(conn, "corpus", "legal_change")
            if conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is not None:
                self.table = table
        self._of: dict[str, list[Change]] = {}
        self._put_in: dict[str, list[Change]] = {}

    def _not_public(self, works: set[str]) -> set[str]:
        """Which of these records the public may not see now. A change row names its amending law by
        record only where that record was public when the row was published; the record may have left
        public view since, and the next publishing run has not yet rewritten the row (AT11.2)."""
        if not works:
            return set()
        from api.repositories import LegacyRepository
        from rights.policy import decide

        repository, now = LegacyRepository(self.conn), datetime.now(UTC)
        hidden = set()
        for work in works:
            pair = repository.source(work)
            if pair is None or not decide(pair[1], now=now).metadata:
                hidden.add(work)
        return hidden

    def of(self, work_id: str) -> list[Change]:
        """The changes to this law's own words."""
        if work_id not in self._of:
            found = self._read("affected_work", work_id)
            self._of[work_id] = [
                replace(c, near=_near(c, found)) if c.affected_provision else c for c in found
            ]
        return self._of[work_id]

    def put_in(self, work_id: str) -> list[Change]:
        """The later changes to words this Act put into another law. That law changed, and never this Act's
        own text. One whose law had a public record that the public may not see now is not told."""
        if work_id not in self._put_in:
            found = self._read("put_in_by_work", work_id)
            hidden = self._not_public({c.affected_work for c in found if c.affected_work})
            self._put_in[work_id] = [c for c in found if c.affected_work not in hidden]
        return self._put_in[work_id]

    def _read(self, column: str, work_id: str) -> list[Change]:
        rows = []
        if self.table is not None:
            rows = self.conn.execute(
                text(
                    "SELECT event_id, effect, scope, locators, date_from, precision, conditions, inserted,"
                    " insert_after, amending_work, amending_citation, amending_provision, amending_locator,"
                    f" in_texts, evidence_url, supersedes_event_id, note, date_to, reviewed_at, amending_words,"
                    f" affected_work, affected_citation, affected_provision, put_in_by_work,"
                    f" put_in_by_locator, put_in_by_provision FROM {self.table}"
                    f" WHERE {column} = :w ORDER BY event_id"
                ),
                {"w": work_id},
            ).all()
        # Older decisions only identify bytes. Never copy a decision to a
        # sibling edition, even if one of the versions has since been retired.
        ambiguous = set()
        if any(r[13] for r in rows):
            from api.store import tables

            versions = tables["versions"]
            digest = versions.c.payload["content_hash"].as_string()
            ambiguous.update(
                self.conn.scalars(
                    select(digest)
                    .where(versions.c.source_id == work_id)
                    .group_by(digest)
                    .having(func.count() > 1)
                )
            )
        unnamed = self._not_public({w for r in rows for w in (r[9], r[23]) if w})
        return [
            Change(r[0], r[1], r[2], tuple(r[3] or ()), r[4], r[5], r[6], tuple(r[7] or ()), r[8],
                   # The amending law's record, citation, provision, part, link and words: none of
                   # them when that record is not public now. The change itself is still told.
                   *((None,) * 4 if r[9] in unnamed else r[9:13]),
                   {k: v for k, v in (r[13] or {}).items() if k not in ambiguous},
                   None if r[9] in unnamed else r[14], r[15], r[16], r[17], r[18],
                   None if r[9] in unnamed else r[19], *r[20:23],
                   *((None,) * 3 if r[23] in unnamed else r[23:26]))
            for r in rows
        ]  # fmt: skip


# --- for the surfaces ------------------------------------------------------------------------------------


def labeller(nodes, document_type: str | None) -> Callable[[str], str]:
    """A locator as its text cites it ("s. 5(2)"), from the text's structure (api.pinpoint); else the
    part's heading or label, else the locator itself."""
    from api import pinpoint

    by_id = {n.id: n for n in nodes}
    by_locator = {n.locator: n for n in nodes}
    cache: dict[str, str] = {}

    def label(locator: str) -> str:
        if locator in cache:
            return cache[locator]
        node = by_locator.get(locator)
        if node is None:
            cache[locator] = locator or ""
            return cache[locator]
        chain, at, steps = [node], node, 0
        while getattr(at, "parent_id", None) in by_id and steps < 64:
            at, steps = by_id[at.parent_id], steps + 1
            chain.append(at)
        cited = pinpoint.cite(chain[::-1], document_type)
        cache[locator] = cited[1] if cited else (node.heading or node.label or locator)
        return cache[locator]

    return label


def shared_labeller(structures, document_type: str | None) -> Callable[[str], str]:
    """A locator as every public text of the record that has it cites it, for a view that names no one
    text (a record's change list and summary; S1, Q04-T3): never one text's label borrowed for the others.
    Where the texts that have it cite it differently, the locator itself, which names no text's wording."""
    labels = [(labeller(nodes, document_type), {n.locator for n in nodes}) for nodes in structures]
    cache: dict[str, str] = {}

    def label(locator: str) -> str:
        if locator not in cache:
            found = {cite(locator) for cite, held in labels if locator in held}
            cache[locator] = found.pop() if len(found) == 1 else (locator or "")
        return cache[locator]

    return label


class Qualifier:
    """Qualifies reads for one request: the reviewed changes of each work, the amending provisions' anchors
    where the amending law is public, and the fields each surface adds."""

    def __init__(self, conn: Connection, service, today: date):
        self.changes = Changes(conn)
        self.service = service
        self.today = today
        self._anchors: dict[str, dict[str, str]] = {}

    def anchor_of(self, work: str, locator: str) -> str | None:
        if work not in self._anchors:
            found: dict[str, str] = {}
            try:
                source, rights = self.service._require(work)
                for version in self.service._approved(source, rights):
                    for node in self.service._ordered_nodes(version):
                        found.setdefault(node.locator, node.id)
                    break  # its first public text
            except Exception:  # noqa: BLE001 - not public here: no anchor, the citation stands
                found = {}
            self._anchors[work] = found
        return self._anchors[work].get(locator)

    def fields(self, source, version, locator: str, inner, nodes, as_of: date | None) -> dict:
        """``unapplied_changes`` and ``unapplied_changes_total`` for a read of ``locator`` in ``version``,
        or nothing when no change qualifies it."""
        from retrieval.legal_time import containing
        from schema.public import UnappliedChange

        changes = self.changes.of(source.id)
        if not changes:
            return {}
        outer = containing(nodes, [locator]).get(locator, frozenset())
        entries, total = unapplied(
            changes, locator, inner, outer, as_of, self.today, version.id,
            labeller(nodes, source.document_type), self.anchor_of,
        )  # fmt: skip
        if not total:
            return {}
        return {
            "unapplied_changes": tuple(UnappliedChange(**e) for e in entries),
            "unapplied_changes_total": total,
        }
