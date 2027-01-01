"""Dated reviews, provision mappings and coverage statements, by two accounts (M9b; Q04.3, Q04.4).

A dated review says which printed edition's provision answers for a stretch of days, and what it rests
on. A mapping says a provision of one edition is the same provision in the next. A coverage statement
says a work's recorded changes were checked up to a day. A reviewer proposes each. Another account, an
approver who states their role, approves or rejects it: nobody approves their own. An approved one is
never edited. It is withdrawn; a different conclusion is another review that names the one it replaces.

Nothing here is public, and nothing here turns the public date control on. The workbench does not read
the catalogue, so a provision is named by what the workbench holds: the document, its approved text's
hash, the provision's locator and the hash of its bytes, with the day the edition was published, which
the reviewer states and the approver confirms (Q04.4: publication is recorded apart from legal effect).
One edition has one publication day in everything approved. The catalogue's version and anchor are
found from those when the approved items are staged (``operations.dated_reviews``), which refuses an
item whose provision the catalogue does not hold with those bytes.
"""

import hashlib
import re
import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from operations.coverage import ATTESTATION_ID, AttestationIn
from operations.dated_reviews import REVIEW_ID, UUID4, DatedReviewIn, too_early
from workbench import auth, content, law_links, publication, structure_edits
from workbench.editorial import head_of, histories, problems
from workbench.store import Conflict

MAPPING_ID = rf"^cmp_{UUID4}$"
AGENT_REFUSED = "Agent accounts do not record dated reviews, mappings or coverage statements."
# Each status, the status it follows, and the role that may record it.
STEPS = {
    "approved": ({"proposed"}, "approver"),
    "rejected": ({"proposed"}, "approver"),
    "withdrawn": ({"approved"}, "approver"),
}
# What a proposer states of a review. Its provisions are named by document and locator; the rest of each
# pin is read from the document as it stands approved.
PINS = ("selected", "fallback", "translation", "previous")
REVIEW_STATED = (
    "component", "reference", "starts_on", "ends_on", "end_state", "reviewed_through", "authority",
    "programme", "review_due", "kind", "result", "supersedes", "mapping", "reviewer_role", *PINS,
    "requires", "absent_change",
)  # fmt: skip
MAPPING_STATED = ("component", "from_pin", "to_pin")
COVERAGE_STATED = (
    "programme", "cutoff", "review_due", "evidence", "state", "language", "since", "exclusions",
)  # fmt: skip
# Stands in, while a review is checked here, for what only the catalogue knows of a provision.
AT_STAGING = "(found when staged)"
WORDS_SHOWN = 400
DUE_SOON_DAYS = 30
EDITION_MOVED = (
    "The words of {label} in {document} were corrected after this was approved. Readers of a date are still "
    "given the earlier words: propose it again on the corrected ones."
)
EDITION_GONE = "{document} is no longer approved, and this rests on it."
EDITION_HIDDEN = "Readers no longer have the text of {document}, and this rests on it."
CHANGES_MOVED = "The reviewed changes of this law are no longer the ones this statement lists."
JSON_BODY = Body(...)


def window(held: dict) -> tuple[date, date]:
    """The days a review answers for, first and last: from its start to the day before its end, and
    never past the day it was reviewed through. An end not known is not an open end, so it adds no day."""
    last = date.fromisoformat(held["reviewed_through"])
    if held.get("ends_on"):
        last = min(last, date.fromisoformat(held["ends_on"]) - timedelta(days=1))
    return date.fromisoformat(held["starts_on"]), last


def overlap(one: dict, other: dict) -> bool:
    (a, b), (c, d) = window(one), window(other)
    return a <= d and c <= b


def reach(held: dict, today: date | None = None) -> list[dict]:
    """What the review would answer on the days around its edges, in order: the check a reviewer and an
    approver read before saving. It is the review's own reach, not the public reader's answer."""
    today = today or datetime.now(UTC).date()
    first, last = window(held)
    due = date.fromisoformat(held["review_due"])
    said = {
        "reviewed": f"The words of {held['component']}, as the edition chosen prints them",
        "no_consolidation": "No consolidated wording: the changes are shown apart from the earlier words",
        "language_gap": "No wording in this language for these days",
        "incomplete": "Coverage of amendments is incomplete: the words are shown with that warning",
    }[held["result"]]
    days = [
        (first - timedelta(days=1), "No answer from this review: the day is before it starts"),
        (first, said),
        (last, said),
        (last + timedelta(days=1), _after(held)),
    ]
    out = [{"day": day.isoformat(), "answer": answer} for day, answer in days]
    if due < today:
        out.append({"day": today.isoformat(), "answer": "Overdue for review: nothing is answered until it is reviewed again"})  # fmt: skip
    return out


def _after(held: dict) -> str:
    if held.get("ends_on") and date.fromisoformat(held["ends_on"]) - timedelta(days=1) <= date.fromisoformat(
        held["reviewed_through"]
    ):
        return "No answer from this review: its effect ended the day before"
    if held["end_state"] == "unknown":
        return "No answer: the end is not known, and the review was made only up to the day before"
    return "No answer: the review was made only up to the day before"


def _staged_pin(pin: dict | None) -> dict | None:
    """A held pin in the shape the catalogue's model checks, with what only staging can find stood in for."""
    if pin is None:
        return None
    return {
        "work": pin["work"], "language": pin["language"], "version": AT_STAGING,
        "content_hash": pin["content_hash"], "anchor": AT_STAGING, "locator": pin["locator"],
        "span_hash": pin["span_hash"], "published": pin["published"],
    }  # fmt: skip


def check_review(review_id: str, held: dict, names: dict[str, str]) -> DatedReviewIn:
    """The review as it would be staged, checked by the catalogue's own rules. ValidationError if not."""
    approval = held.get("approval") or {}
    absent = held.get("absent_change")
    now = datetime.now(UTC).isoformat()
    return DatedReviewIn.model_validate(
        {
            "id": review_id,
            "revision": 1,
            **{k: held[k] for k in ("supersedes", "ends_on") if held.get(k)},
            **{k: held.get(k) for k in ("component", "reference", "starts_on", "end_state",
                                        "reviewed_through", "authority", "programme", "review_due", "kind",
                                        "result")},
            "mapping_revision": 1 if held.get("previous") else None,
            **{k: _staged_pin(held.get(k)) for k in PINS if held.get(k)},
            "requires": [_staged_pin(p) for p in held.get("requires") or ()],
            **({"absent_change": {"amendment": _staged_pin(absent["amendment"]),
                                  "effective": absent["effective"]}} if absent else {}),
            "reviewed_by": names.get(held["proposed_by"]) or held["proposed_by"],
            "reviewer_role": held.get("reviewer_role"),
            "approved_by": names.get(approval.get("approved_by")) or approval.get("approved_by") or AT_STAGING,
            "approver_role": approval.get("approver_role") or AT_STAGING,
            "reviewed_at": held.get("proposed_at") or now,
            "approved_at": approval.get("approved_at") or now,
        }
    )  # fmt: skip


def check_coverage(coverage_id: str, held: dict, names: dict[str, str]) -> AttestationIn:
    approval = held.get("approval") or {}
    now = datetime.now(UTC).isoformat()
    return AttestationIn.model_validate(
        {
            "id": coverage_id, "revision": 1, "work": held["work"],
            **{k: held.get(k) for k in ("programme", "cutoff", "review_due", "language", "since")},
            "state": held.get("state") or "complete", "exclusions": held.get("exclusions") or [],
            "inventory": held["inventory"], "evidence_work": held["evidence"]["work"],
            "reviewed_by": names.get(held["proposed_by"]) or held["proposed_by"],
            "approved_by": names.get(approval.get("approved_by")) or approval.get("approved_by") or AT_STAGING,
            "reviewed_at": held.get("proposed_at") or now,
            "approved_at": approval.get("approved_at") or now,
        }
    )  # fmt: skip


def _shown(revisions: list[dict], key: str, noun: str) -> dict:
    head = revisions[0]
    return {
        key: head[key],
        "revision": head["revision"],
        "status": head["status"],
        noun: head[noun],
        "comment": head["comment"],
        "author": head["author"],
        "at": head["created_at"].isoformat(),
        "document": head["act_id"],
        "history": [
            {"revision": r["revision"], "status": r["status"], "author": r["author"],
             "at": r["created_at"].isoformat(), "comment": r["comment"]}
            for r in revisions
        ],
    }  # fmt: skip


def _steps(revisions: list[dict]) -> list[dict]:
    """An item's approved and withdrawn steps, oldest first: each is a revision when staged."""
    return [r for r in reversed(revisions) if r["status"] in ("approved", "withdrawn")]


def held_file(store, work: str | None = None) -> dict:
    """Every approved and withdrawn step of the mappings, reviews and coverage statements, oldest first,
    with their people by name: what ``operations.dated_reviews`` completes and stages. A review names
    its mapping by the mapping's own ID; a mapping's place among its provision's mappings is numbered
    where it is staged."""
    out = {"mappings": [], "reviews": [], "coverage": []}
    kinds = (
        ("mappings", store.component_mapping_revisions(work), "mapping_id", "mapping"),
        ("reviews", store.dated_review_revisions(work), "dated_review_id", "review"),
        ("coverage", store.coverage_revisions(work), "coverage_id", "coverage"),
    )
    people = set()
    for _name, rows, _key, noun in kinds:
        for row in rows:
            held = row[noun]
            people |= {held.get("proposed_by"), (held.get("approval") or {}).get("approved_by")}
    names = store.names(people - {None})
    for name, rows, key, noun in kinds:
        for item, revisions in histories(rows, key).items():
            for number, step in enumerate(_steps(revisions), start=1):
                held = step[noun]
                approval = held["approval"]
                out[name].append(
                    {
                        "id": item,
                        "revision": number,
                        "review_state": step["status"],
                        **{k: v for k, v in held.items() if k not in ("approval", "proposed_by")},
                        "reviewed_by": names.get(held["proposed_by"]) or held["proposed_by"],
                        "approved_by": names.get(approval["approved_by"]) or approval["approved_by"],
                        "approver_role": approval.get("approver_role"),
                        "approved_at": approval["approved_at"],
                    }
                )
    return out


def pins_of(held: dict) -> list[dict]:
    out = [held[k] for k in (*PINS, "from_pin", "to_pin") if held.get(k)] + list(held.get("requires") or ())
    if held.get("absent_change"):
        out.append(held["absent_change"]["amendment"])
    return out


def text_held(store, library, act: dict, approval: dict | None = None) -> publication.Text:
    """A document's text and structure as the workbench holds them now, its structure correction included; or
    as they stood when ``approval`` was given, whatever was saved since."""
    reading, work = library.reading(act["id"]), act.get("work") or act["id"]
    if approval is None:
        latest = store.latest_pages(act["id"])
        record, component = store.latest_details(work), store.latest_component_details(act["id"])
        correction = store.structures_for([act["id"]]).get(act["id"])
    else:
        when, revision = approval["created_at"], approval.get("structure_revision")

        def standing(history):
            return next((row for row in history if row["created_at"] <= when), None)

        latest = store.pages_as_of(act["id"], when)
        record = standing(store.detail_history(work))
        component = standing(store.component_detail_history(act["id"]))
        correction = store.structure_at(act["id"], revision) if revision else None
    final = content.final_pages(reading, latest)
    text = publication.build(publication.as_confirmed(act, store, record=record), final, reading)
    return structure_edits.apply_saved(
        text,
        correction,
        content.content_sha256(final),
        content.details_sha256(record, component),
        structure_edits.source_state(reading, latest, record, component),
    )


def spans(text: publication.Text) -> dict[str, str]:
    """The hash of each provision's words, by its locator."""
    raw = text.serialized.text.encode()
    return {n.locator: hashlib.sha256(raw[n.start : n.end]).hexdigest() for n in text.structure.nodes}


def reviewed_events(store, work: str) -> list[str]:
    """The reviewed changes the workbench holds for the work: what a coverage statement is bound to. A change
    recorded here but made to another law is that law's, and one matched to this law is its own."""
    known = law_links.heads(store.law_link_revisions())
    rows = store.legal_events_concerning(work, law_links.matched_events(work, known))
    found = []
    for event_id, (head, *_) in histories(rows, "event_id").items():
        event = law_links.resolved(event_id, head["event"], known)
        effect = (event.get("change") or {}).get("effect")
        elsewhere = effect and event.get("affected_work") != work
        if head["status"] == "reviewed" and effect != "inserted" and not elsewhere:
            found.append(event_id)
    return sorted(found)


def again(store, library) -> dict[str, dict]:
    """The approved reviews, mappings and coverage statements that something has moved under, by ID, with
    why (GRF-11): the edition was approved again with other words in the provision, or its approval was
    revoked, or the work's reviewed changes are no longer the ones a statement lists. A correction that
    waits for approval moves nothing yet, and nor does one elsewhere in the text."""
    reviews = {
        i: head
        for i, (head, *_) in histories(store.dated_review_revisions(), "dated_review_id").items()
        if head["status"] == "approved"
    }
    replaced = {head["review"].get("supersedes") for head in reviews.values()}
    kept = [(i, head, "review") for i, head in reviews.items() if i not in replaced]
    for rows, key, noun in (
        (store.component_mapping_revisions(), "mapping_id", "mapping"),
        (store.coverage_revisions(), "coverage_id", "coverage"),
    ):
        kept += [(i, h, noun) for i, (h, *_) in histories(rows, key).items() if h["status"] == "approved"]
    pins = {pin["document"] for _i, head, noun in kept for pin in pins_of(head[noun])}
    approvals = store.latest_approvals_for(list(pins)) if pins else {}
    statuses = store.publication_statuses() if pins else {}
    words: dict[str, dict[str, str]] = {}

    def as_approved(document: str, approval: dict) -> dict[str, str]:
        """Each provision's words in the edition as its approval left it. A page or a structure saved since
        and not approved is no part of it, so a draft neither brings a review back nor sends one away (C05);
        an approved correction of the structure alone is part of it, though no word changed (C06)."""
        if document not in words:
            text = text_held(store, library, library.act(document), approval)
            words[document] = spans(text)
        return words[document]

    def moved(pin: dict) -> str | None:
        latest = (approvals.get(pin["document"]) or [None])[0]
        if not library.has(pin["document"]) or latest is None or latest["decision"] != "approved":
            return EDITION_GONE.format(**pin)
        if (statuses.get(pin["document"]) or {}).get("text") != "public":
            return EDITION_HIDDEN.format(**pin)  # a review rests on an edition readers have (KF-DT-02)
        same = as_approved(pin["document"], latest).get(pin["locator"]) == pin["span_hash"]
        return None if same else EDITION_MOVED.format(**pin)

    out = {}
    for item, head, noun in kept:
        held = head[noun]
        why = next((w for w in map(moved, pins_of(held)) if w), None)
        if noun == "coverage" and held["inventory"] != reviewed_events(store, head["work"]):
            why = CHANGES_MOVED
        if why:
            out[item] = {"kind": noun, "work": head["work"], "document": head["act_id"], "why": why,
                         "since": head["created_at"], "revision": head["revision"]}  # fmt: skip
    return out


def install(app: FastAPI, store, library, review, siblings=None) -> None:
    """A work's dated reviews, mappings and coverage statements, beside its status and changes.
    ``siblings`` gives a work's documents: its editions and language versions."""

    def document(act_id: str) -> dict:
        try:
            return library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error

    def writer(request: Request, role: str) -> dict:
        who = auth.current(request, store, write=True, role=role)
        if who["operator"].get("agent"):
            raise HTTPException(403, AGENT_REFUSED)
        return who

    def standing(act: dict) -> publication.Text:
        """The document's text, if it is the text that stands approved and public: a review rests only on
        a published edition, and names it by the bytes that were approved."""
        approvals = store.approvals(act["id"])
        if not approvals or approvals[0]["decision"] != "approved":
            raise HTTPException(
                422, f"{act['id']} is not approved: a review rests on an approved, published text"
            )
        text = text_held(store, library, act)
        if (approvals[0]["text_sha256"], approvals[0]["structure_sha256"]) != (
            text.text_sha256,
            text.structure_sha256,
        ):
            raise HTTPException(
                422, f"{act['id']} has changed since it was approved: approve it again before it is relied on"
            )
        status = store.publication_statuses().get(act["id"])
        if not status or status["text"] != "public":
            raise HTTPException(
                422, f"The text of {act['id']} is not public: a review rests on a published edition"
            )
        return text

    def editions(act: dict, work: str) -> list[dict]:
        """The work's documents, and whether each can be relied on as it stands, without reading its
        text: that is read, and checked against the approval, when its provisions are asked for."""
        documents = {d["id"]: d for d in (siblings(work) if siblings else [])} | {act["id"]: act}
        statuses = store.publication_statuses()
        approvals = store.latest_approvals_for(list(documents))
        days = {key: day for key, (day, _item) in edition_days().items()}
        out = []
        for doc_id, doc in sorted(documents.items()):
            status = statuses.get(doc_id) or {}
            approved = bool(approvals.get(doc_id)) and approvals[doc_id][0]["decision"] == "approved"
            why = None if approved else "not approved"
            if approved and status.get("text") != "public":
                why = "its text is not public"
            out.append(
                {
                    "document": doc_id,
                    "title": doc.get("title") or doc_id,
                    "language": doc.get("language"),
                    "usable": why is None,
                    "why": why,
                    "record_public": status.get("details") == "public",
                    # The day already approved for the text that stands approved now: stated once.
                    "published": days.get((doc_id, (approvals.get(doc_id) or [{}])[0].get("text_sha256"))),
                }
            )
        return out

    def provisions(act: dict, text: publication.Text) -> list[dict]:
        raw = text.serialized.text.encode()
        return [
            {
                "locator": n.locator,
                "kind": n.kind,
                "label": n.label,
                "heading": n.heading,
                "page": n.page_start,
                "words": raw[n.start : n.end].decode(errors="replace")[:WORDS_SHOWN],
                "span_hash": hashlib.sha256(raw[n.start : n.end]).hexdigest(),
            }
            for n in text.structure.nodes
            # A review is of a provision: not of the whole text, and not of a line of its contents page.
            if n.end > n.start and n.kind not in ("document", "contents_entry")
        ]

    def pin_of(stated, what: str) -> dict:
        """The provision a proposer named by document and locator, as the workbench holds it now."""
        if not isinstance(stated, dict) or set(stated) - {"document", "locator", "published"}:
            raise HTTPException(
                422, f"{what}: name the document, the provision's locator and the edition's publication day"
            )
        try:
            published = date.fromisoformat(str(stated.get("published") or ""))
        except ValueError:
            raise HTTPException(422, f"{what}: give the day the edition was published") from None
        if published > datetime.now(UTC).date():
            raise HTTPException(422, f"{what}: the edition's publication day has not come")
        act = document(str(stated.get("document") or ""))
        text = standing(act)
        found = next((p for p in provisions(act, text) if p["locator"] == stated.get("locator")), None)
        if found is None:
            raise HTTPException(422, f"{what}: no provision {stated.get('locator')} in {act['id']}")
        return {
            "document": act["id"],
            "work": review.details_key(act),
            "language": act.get("language") or "en",
            "locator": found["locator"],
            "label": found["label"] or found["heading"] or found["locator"],
            "content_hash": text.text_sha256,
            "span_hash": found["span_hash"],
            "published": published.isoformat(),
        }

    def edition_days() -> dict[tuple[str, str], tuple[str, str]]:
        """The publication day approved for each edition (a document as one approved text), and the item
        that says so: an edition has one day, whichever work's review names it."""
        out = {}
        for rows, key, noun in (
            (store.dated_review_revisions(), "dated_review_id", "review"),
            (store.component_mapping_revisions(), "mapping_id", "mapping"),
        ):
            for item, (head, *_) in histories(rows, key).items():
                if head["status"] == "approved":
                    for pin in pins_of(head[noun]):
                        out.setdefault((pin["document"], pin["content_hash"]), (pin["published"], item))
        return out

    def one_day(held: dict, item: str | None = None) -> str | None:
        """Why the item's editions' days disagree with each other or with what is approved, if they do."""
        days = {k: v for k, v in edition_days().items() if v[1] != item}
        for pin in pins_of(held):
            said, by = days.setdefault(
                (pin["document"], pin["content_hash"]), (pin["published"], "this proposal")
            )
            if said != pin["published"]:
                return (
                    f"{pin['document']} is recorded as published on {said} ({by}), not {pin['published']}: "
                    "an edition has one publication day"
                )
        return None

    def save(saver, item, body, who, act_id, work, noun, held, status):
        try:
            return saver(
                item,
                int(body.get("expected_revision", -1)),
                who["email"],
                work=work,
                act_id=act_id,
                status=status,
                comment=str(body.get("comment", ""))[:2000],
                **{noun: held},
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    def stated_of(body: dict, noun: str, allowed: tuple[str, ...]) -> dict:
        stated = body.get(noun)
        if not isinstance(stated, dict) or set(stated) - set(allowed):
            raise HTTPException(422, f"A {noun} states only: {', '.join(allowed)}")
        return {key: value for key, value in stated.items() if value not in (None, "", [])}

    def approved(rows: list[dict], key: str) -> dict[str, dict]:
        return {i: head for i, (head, *_) in histories(rows, key).items() if head["status"] == "approved"}

    def clash(work: str, review_id: str, held: dict) -> str | None:
        """Another approved review of the same provision and language that answers for one of this
        review's days, unless this review replaces it: two answers for one day are no answer (D4-4)."""
        for other, head in approved(store.dated_review_revisions(work), "dated_review_id").items():
            theirs = head["review"]
            if other in (review_id, held.get("supersedes")):
                continue
            same = (theirs["component"], theirs["selected"]["language"]) == (
                held["component"], held["selected"]["language"],
            )  # fmt: skip
            if same and overlap(theirs, held):
                first, last = window(theirs)
                return (
                    f"{other} is approved for {held['component']} in {held['selected']['language']} from "
                    f"{first} to {last}, which overlaps. Two answers for one day are no answer: withdraw "
                    "that one, or name it as the review this one replaces."
                )
        return None

    @app.get("/api/documents/{act_id}/dated")
    def listing(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        kinds = (
            ("reviews", store.dated_review_revisions(work), "dated_review_id", "review"),
            ("mappings", store.component_mapping_revisions(work), "mapping_id", "mapping"),
            ("coverage", store.coverage_revisions(work), "coverage_id", "coverage"),
        )
        people = {r["author"] for _n, rows, _k, _noun in kinds for r in rows}
        out = {name: [_shown(revisions, key, noun) for revisions in histories(rows, key).values()]
               for name, rows, key, noun in kinds}  # fmt: skip
        today = datetime.now(UTC).date()
        for item in out["reviews"]:
            item["reach"] = reach(item["review"], today)
            item["overdue"] = item["status"] == "approved" and date.fromisoformat(item["review"]["review_due"]) < today  # fmt: skip
        events = reviewed_events(store, work)
        for item in out["coverage"]:
            item["stale"] = item["status"] in ("proposed", "approved") and item["coverage"]["inventory"] != events  # fmt: skip
            item["overdue"] = item["status"] == "approved" and date.fromisoformat(item["coverage"]["review_due"]) < today  # fmt: skip
        return {
            "work": work,
            "document": act_id,
            **out,
            "events": events,
            "editions": editions(act, work),
            "names": store.names(people),
        }

    @app.get("/api/documents/{act_id}/dated/provisions")
    def offered(request: Request, act_id: str):
        """The provisions of one document that a review may rest on, or why it may not be rested on."""
        auth.current(request, store)
        act = document(act_id)
        text = standing(act)
        return {
            "document": act_id,
            "work": review.details_key(act),
            "language": act.get("language") or "en",
            "content_hash": text.text_sha256,
            "provisions": provisions(act, text),
        }

    @app.post("/api/documents/{act_id}/dated/reviews/proposals")
    def propose_review(request: Request, act_id: str, body: dict = JSON_BODY):
        who = writer(request, "reviewer")
        act = document(act_id)
        work = review.details_key(act)
        held = stated_of(body, "review", REVIEW_STATED)
        for key in PINS:
            if key in held:
                held[key] = pin_of(held[key], key)
        if "selected" not in held:
            raise HTTPException(422, "selected: choose the edition's provision the review rests on")
        if held["selected"]["work"] != work:
            raise HTTPException(
                422, "selected: the provision is of another work. Open that work to review it"
            )
        held["requires"] = [pin_of(p, "requires") for p in held.get("requires") or ()]
        if absent := held.get("absent_change"):
            if not isinstance(absent, dict) or set(absent) != {"amendment", "effective"}:
                raise HTTPException(422, "absent_change: name the amending provision and its effective day")
            held["absent_change"] = {"amendment": pin_of(absent["amendment"], "absent_change"),
                                     "effective": absent["effective"]}  # fmt: skip
        if ("previous" in held) != ("mapping" in held):
            raise HTTPException(422, "An earlier provision is named with the approved mapping that joins it")
        if "mapping" in held and not joined(work, held):
            raise HTTPException(422, "mapping: no approved mapping joins those two provisions as they stand")
        if held.get("supersedes"):
            if not re.fullmatch(REVIEW_ID, str(held["supersedes"])) or not head_of(
                store.dated_review_revisions(work), "dated_review_id", held["supersedes"]
            ):
                raise HTTPException(422, "supersedes: no such review of this work")
        held |= {"proposed_by": who["email"], "proposed_at": datetime.now(UTC).isoformat()}
        review_id = f"dtr_{uuid.uuid4()}"
        try:
            if early := too_early(check_review(review_id, held, {}).review()):
                raise HTTPException(422, early[0].upper() + early[1:] + ".")
            answers = reach(held)
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error
        if differs := one_day(held):
            raise HTTPException(422, differs)
        if bool(body.get("preview")):
            return {
                "preview": True,
                "reach": answers,
                "conflict": clash(work, review_id, held),
                "review": held,
            }
        revision = save(store.save_dated_review, review_id, body | {"expected_revision": 0}, who, act_id,
                        work, "review", held, "proposed")  # fmt: skip
        return {"dated_review_id": review_id, "revision": revision, "reach": answers,
                "conflict": clash(work, review_id, held)}  # fmt: skip

    @app.post("/api/documents/{act_id}/dated/mappings/proposals")
    def propose_mapping(request: Request, act_id: str, body: dict = JSON_BODY):
        who = writer(request, "reviewer")
        work = review.details_key(document(act_id))
        held = stated_of(body, "mapping", MAPPING_STATED)
        component = " ".join(str(held.get("component") or "").split())
        if not component or len(component) > 200:
            raise HTTPException(422, "component: name the provision, in up to 200 characters")
        pins = {side: pin_of(held.get(side), side) for side in ("from_pin", "to_pin")}
        if {(p["work"], p["language"]) for p in pins.values()} != {(work, pins["to_pin"]["language"])}:
            raise HTTPException(422, "A mapping is within one work and one language")
        if pins["from_pin"]["content_hash"] == pins["to_pin"]["content_hash"]:
            raise HTTPException(
                422, "A mapping runs from an earlier edition to a later one: these are one text"
            )
        if pins["from_pin"]["published"] >= pins["to_pin"]["published"]:
            raise HTTPException(
                422, "A mapping runs from an earlier edition to a later one: check the two publication days"
            )
        held = {"component": component, "language": pins["to_pin"]["language"], **pins,
                "proposed_by": who["email"], "proposed_at": datetime.now(UTC).isoformat()}  # fmt: skip
        if differs := one_day(held):
            raise HTTPException(422, differs)
        mapping_id = f"cmp_{uuid.uuid4()}"
        revision = save(store.save_component_mapping, mapping_id, body | {"expected_revision": 0}, who,
                        act_id, work, "mapping", held, "proposed")  # fmt: skip
        return {"mapping_id": mapping_id, "revision": revision}

    @app.post("/api/documents/{act_id}/dated/coverage/proposals")
    def propose_coverage(request: Request, act_id: str, body: dict = JSON_BODY):
        who = writer(request, "reviewer")
        work = review.details_key(document(act_id))
        held = stated_of(body, "coverage", COVERAGE_STATED)
        evidence = held.get("evidence")
        if not isinstance(evidence, dict) or set(evidence) != {"document"}:
            raise HTTPException(422, "evidence: name the document the statement rests on")
        source = document(str(evidence["document"]))
        status = store.publication_statuses().get(source["id"])
        if not status or status["details"] != "public":
            raise HTTPException(422, f"{source['id']} is not public: a statement rests on a public record")
        held |= {
            "work": work,
            "evidence": {"document": source["id"], "work": review.details_key(source)},
            # Bound to exactly the reviewed changes held now: one more, or one fewer, and it says nothing.
            "inventory": reviewed_events(store, work),
            "proposed_by": who["email"],
            "proposed_at": datetime.now(UTC).isoformat(),
        }
        coverage_id = f"cov_{uuid.uuid4()}"
        try:
            check_coverage(coverage_id, held, {})
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error
        revision = save(store.save_coverage, coverage_id, body | {"expected_revision": 0}, who, act_id,
                        work, "coverage", held, "proposed")  # fmt: skip
        return {"coverage_id": coverage_id, "revision": revision, "inventory": held["inventory"]}

    def joined(work: str, held: dict) -> bool:
        """Whether the mapping a review names is approved now and joins its two provisions."""
        mapped = approved(store.component_mapping_revisions(work), "mapping_id").get(held["mapping"])
        return bool(mapped) and all(
            mapped["mapping"][side][k] == held[pin][k]
            for side, pin in (("from_pin", "previous"), ("to_pin", "selected"))
            for k in ("document", "locator", "content_hash", "span_hash", "published")
        )

    def decide(request: Request, act_id: str, body: dict, kind: str):
        rows_of, saver, key, noun, pattern = {
            "reviews": (store.dated_review_revisions, store.save_dated_review, "dated_review_id", "review", REVIEW_ID),
            "mappings": (store.component_mapping_revisions, store.save_component_mapping, "mapping_id", "mapping", MAPPING_ID),
            "coverage": (store.coverage_revisions, store.save_coverage, "coverage_id", "coverage", ATTESTATION_ID),
        }[kind]  # fmt: skip
        status = body.get("status")
        if status not in STEPS:
            raise HTTPException(422, f"status must be one of: {', '.join(STEPS)}")
        after, role = STEPS[status]
        who = writer(request, role)
        work = review.details_key(document(act_id))
        item = str(body.get(key) or "")
        if not re.fullmatch(pattern, item):
            raise HTTPException(422, f"{key} is not an ID of this kind")
        now = head_of(rows_of(work), key, item)
        if now is None:
            raise HTTPException(404, f"No such {noun} of this work")
        if now["status"] not in after:
            raise HTTPException(409, f"A {noun} is {status} after {' or '.join(sorted(after))}; this one is {now['status']}")  # fmt: skip
        held = dict(now[noun])
        if status in ("approved", "rejected") and who["email"].casefold() == held["proposed_by"].casefold():
            raise HTTPException(
                409, f"Another account approves or rejects a {noun}: not the one that proposed it"
            )
        if status != "approved" and not str(body.get("comment") or "").strip():
            raise HTTPException(422, "Say why")
        if kind == "mappings" and status == "withdrawn":
            # The catalogue keeps every mapping it was given; what goes out of use is a review. So a
            # mapping is withdrawn after the reviews that rest on it, and never leaves one standing.
            rest = [
                head["review"]
                for head in approved(store.dated_review_revisions(work), "dated_review_id").values()
                if head["review"].get("mapping") == item
            ]
            if rest:
                first = f"{rest[0]['component']} from {rest[0]['starts_on']}"
                more = f" and {len(rest) - 1} more" if len(rest) > 1 else ""
                raise HTTPException(
                    409, f"Approved reviews rest on this mapping: withdraw them first ({first}{more})"
                )
        if status == "approved":
            role_said = " ".join(str(body.get("approver_role") or "").split())
            if not role_said or len(role_said) > 300:
                raise HTTPException(422, "State your role and qualification for this decision")
            held["approval"] = {"approved_by": who["email"], "approver_role": role_said,
                                "approved_at": datetime.now(UTC).isoformat()}  # fmt: skip
            names = store.names({who["email"], held["proposed_by"]})
            # What it rests on is read again: an edition changed or taken down since it was proposed is
            # not approved on (Q04.3: "confirms with an expected revision").
            for pin in pins_of(held):
                fresh = pin_of({k: pin[k] for k in ("document", "locator", "published")}, pin["label"])
                if (fresh["content_hash"], fresh["span_hash"]) != (pin["content_hash"], pin["span_hash"]):
                    raise HTTPException(
                        409,
                        f"{pin['label']} of {pin['document']} has changed since this was proposed: propose it again",
                    )
            if differs := one_day(held, item):
                raise HTTPException(409, differs)
            if kind == "reviews" and "mapping" in held and not joined(work, held):
                raise HTTPException(
                    409, "The mapping this review names is no longer approved: propose the review again"
                )
            try:
                if kind == "reviews":
                    # Asked again here: one proposed before the rule is not approved past it (KT-AP-05).
                    if early := too_early(check_review(item, held, names).review()):
                        raise HTTPException(409, f"{early[0].upper()}{early[1:]}. Propose the review again.")
                    if found := clash(work, item, held):
                        raise HTTPException(409, found)
                elif kind == "coverage":
                    check_coverage(item, held, names)
                    if held["inventory"] != reviewed_events(store, work):
                        raise HTTPException(
                            409,
                            "The reviewed changes of this work are not the ones this statement lists: propose it again",
                        )
            except ValidationError as error:
                raise HTTPException(422, problems(error)) from error
        revision = save(saver, item, body, who, act_id, work, noun, held, status)
        return {key: item, "revision": revision}

    @app.post("/api/documents/{act_id}/dated/reviews")
    def decide_review(request: Request, act_id: str, body: dict = JSON_BODY):
        """Approve or reject a proposed review (another account, an approver, with their role), or
        withdraw an approved one."""
        return decide(request, act_id, body, "reviews")

    @app.post("/api/documents/{act_id}/dated/mappings")
    def decide_mapping(request: Request, act_id: str, body: dict = JSON_BODY):
        return decide(request, act_id, body, "mappings")

    @app.post("/api/documents/{act_id}/dated/coverage")
    def decide_coverage(request: Request, act_id: str, body: dict = JSON_BODY):
        return decide(request, act_id, body, "coverage")

    @app.get("/api/dated/due")
    def due(request: Request):
        """The approved reviews and coverage statements overdue or due within 30 days, most overdue
        first: once overdue each answers nothing, so each is work for the queue (Q04-T4)."""
        auth.current(request, store)
        today = datetime.now(UTC).date()
        items = []
        for rows, key, noun in (
            (store.dated_review_revisions(), "dated_review_id", "review"),
            (store.coverage_revisions(), "coverage_id", "coverage"),
        ):
            for head, *_ in histories(rows, key).values():
                day = date.fromisoformat(head[noun]["review_due"])
                if head["status"] == "approved" and day <= today + timedelta(days=DUE_SOON_DAYS):
                    items.append(
                        {
                            "document": head["act_id"],
                            "work": head["work"],
                            "what": head[noun].get("component") or "Coverage of changes",
                            "review_due": day.isoformat(),
                            "overdue": day < today,
                        }
                    )
        return {"items": sorted(items, key=lambda i: (i["review_due"], i["work"], i["what"]))}

    @app.get("/api/dated/export")
    def export(request: Request):
        """Every approved and withdrawn step, for staging. An approver's download: it names people."""
        auth.current(request, store, role="approver")
        return JSONResponse(
            held_file(store), headers={"Content-Disposition": 'attachment; filename="dated.held.json"'}
        )
