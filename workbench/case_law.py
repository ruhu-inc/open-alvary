"""What is approved about a judgment and must be looked at again, and how far that review has come
(EDT-07, items 4 and 5).

An approved proposition, finding or assessment rests on words, on another decision, or on a court
register. When one of those changes, the catalogue stops telling the conclusion by itself
(operations.treatments, operations.precedent). Here the same change is made work: each such item is
listed with why, until an approver withdraws it and a fresh one is proposed. Nothing is decided here.
"""

import hashlib
import threading
from collections import OrderedDict
from datetime import date

from fastapi import FastAPI, Request

from api import courts
from operations.citations import words_of
from workbench import auth, content, publication
from workbench.citations import paragraphs, said_otherwise
from workbench.editorial import histories

KEPT = 256  # judgments whose paragraphs are remembered between requests
TEXT = "The passage it quotes is not in the judgment's text as it now stands."
OPINION = "The judgment's text now heads this passage's opinion differently."
PROPOSITION = "The proposition it rests on is no longer approved."
CITATION = "The citation it is on is no longer confirmed."
REGISTER = "The court register entries it rests on changed, or are no longer reviewed."


class Paragraphs:
    """Each judgment's paragraphs as its text now stands, built again only when its text changes."""

    def __init__(self, store, library):
        self.store, self.library = store, library
        self._kept: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._lock = threading.Lock()

    def __call__(self, act_id: str) -> dict[str, dict]:
        if not self.library.has(act_id):
            return {}
        act = publication.as_confirmed(self.library.act(act_id), self.store)
        final = content.final_pages(self.library.reading(act_id), self.store.latest_pages(act_id))
        seen = hashlib.sha256(repr((act, [(p["page"], p["units"]) for p in final])).encode()).hexdigest()
        with self._lock:
            if (act_id, seen) in self._kept:
                self._kept.move_to_end((act_id, seen))
                return self._kept[act_id, seen]
        found = paragraphs(publication.build(act, final))
        with self._lock:
            self._kept[act_id, seen] = found
            while len(self._kept) > KEPT:
                self._kept.popitem(last=False)
        return found


def _heads(rows: list[dict], key: str) -> dict[str, dict]:
    return {item: revisions[0] for item, revisions in histories(rows, key).items()}


def register_moved(held: dict) -> list[str]:
    """The register entries an assessment rests on that are gone, unreviewed or not as they were."""
    book = courts.known(held["forum_jurisdiction"])
    entries = {e.id: e for e in book.entries()} if book is not None else {}
    return sorted(
        name
        for name, seen in held["rests_on"].items()
        if name not in entries
        or not book.reviewed(entries[name])
        or courts.digest(book, entries[name]) != seen
    )


def again(store, passages, work: str | None = None) -> dict[str, dict]:
    """The approved items of one judgment, or of all, that no longer stand as they were approved, by ID:
    each with its kind, its document and why. ``passages`` gives a document's paragraphs."""
    decided = _heads(store.proposition_revisions(), "proposition_id")
    approved = {item for item, head in decided.items() if head["status"] == "approved"}
    out: dict[str, dict] = {}

    def of_text(head: dict, held: dict) -> str | None:
        paragraph = passages(head["act_id"]).get(held["locator"])
        if paragraph is None or words_of(str(held["quote"])) not in paragraph["words"]:
            return TEXT
        return OPINION if said_otherwise(paragraph["opinion"] or "", held.get("opinion") or "") else None

    def add(kind: str, item: str, head: dict, why: str | None) -> None:
        if why:
            out[item] = {"kind": kind, "work": head["work"], "document": head["act_id"], "why": why,
                         "since": head["created_at"], "revision": head["revision"]}  # fmt: skip

    for item, head in decided.items():
        if item in approved and work in (None, head["work"]):
            add("propositions", item, head, of_text(head, head["proposition"]))
    for item, head in _heads(store.assessment_revisions(work), "assessment_id").items():
        if head["status"] == "approved":
            held = head["assessment"]
            gone = held["proposition"] not in approved
            add(
                "propositions",
                item,
                head,
                PROPOSITION if gone else REGISTER if register_moved(held) else None,
            )
    confirmed = {
        item
        for item, head in _heads(store.citation_revisions(work), "citation_id").items()
        if head["status"] == "confirmed"
    }
    for item, head in _heads(store.finding_revisions(work), "finding_id").items():
        if head["status"] == "approved":
            held = head["finding"]
            why = CITATION if held["citation"] not in confirmed else of_text(head, held)
            # Only a proposition this workbench holds can be said to have been withdrawn here.
            if not why and held.get("proposition") in decided and held["proposition"] not in approved:
                why = PROPOSITION
            add("findings", item, head, why)
    return out


def progress(store, documents: list[dict], passages) -> list[dict]:
    """How far the case-law review has come, one line for each jurisdiction and language (never one total:
    each is its own programme). A judgment counts in one line only. How many judgments are expected is
    not known: no list of a court's decisions is recorded, so no share of a court is ever stated."""
    citations = _heads(store.citation_revisions(), "citation_id")
    found = _heads(store.finding_revisions(), "finding_id")
    due = {item for item, seen in again(store, passages).items() if seen["kind"] == "findings"}
    by_work: dict[str, list[tuple[str, dict]]] = {}
    for item, head in citations.items():
        by_work.setdefault(head["work"], []).append((item, head))
    on: dict[str, list[tuple[str, str]]] = {}
    for item, head in found.items():
        on.setdefault(head["finding"]["citation"], []).append((item, head["status"]))
    lines: dict[tuple[str, str], dict] = {}
    for document in documents:
        if (document.get("type") or document.get("document_type")) != "judgment":
            continue
        place = (document.get("jurisdiction") or "", document.get("language") or "")
        line = lines.setdefault(place, dict.fromkeys(
            ("held", "readable", "cited", "waiting", "citations", "assessed", "contested", "again"), 0))  # fmt: skip
        line["held"] += 1
        line["readable"] += not document.get("text_held")
        mine = by_work.pop(document.get("work") or document["id"], [])
        line["cited"] += bool(mine)
        line["waiting"] += sum(head["status"] == "proposed" for _, head in mine)
        for item, head in mine:
            if head["status"] != "confirmed" or head["citation"].get("cited_document_type") != "judgment":
                continue
            line["citations"] += 1
            states = on.get(item, [])
            line["assessed"] += any(status == "approved" and f not in due for f, status in states)
            line["contested"] += any(status == "contested" for _, status in states)
            line["again"] += any(status == "approved" and f in due for f, status in states)
    return [
        {"jurisdiction": place, "language": language, **line}
        for (place, language), line in sorted(lines.items())
    ]


def install(app: FastAPI, store, library, passages) -> None:
    @app.get("/api/case-law/progress")
    def case_law_progress(request: Request):
        auth.current(request, store)
        return {
            "lines": progress(store, library.documents(), passages),
            "as_of": date.today().isoformat(),
        }
