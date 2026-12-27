"""What a judgment decided, and where it has authority, by two accounts (EDT-06).

A proposition is one passage of the judgment, in its own words, where one opinion decides one issue,
with its role: a holding, said in passing, or other. A reviewer proposes it; another account, an approver
who states a legal qualification, approves or rejects it. An approved proposition is never edited: it is
withdrawn, and a corrected one is another proposition.

An assessment says whether an approved proposition carries authority in one court, on one matter, from
one day. It rests on entries of that court's register (api.courts), each recorded with the digest it had
when assessed: when an entry changes, the assessment stops answering until it is assessed again. It too
is proposed by one account and approved by another.

The reviewer's statement of a proposition and the reasons of an assessment stay in the record: only the
judgment's words are published (EDT-08). The approved and withdrawn steps export as a precedent file for
``python -m operations.precedent stage``.
"""

import re
import uuid
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from api import courts
from operations.citations import words_of
from operations.precedent import ASSESSMENT_ID, PROPOSITION_ID, AssessmentIn, PrecedentFile, PropositionIn
from workbench import auth, content, publication
from workbench.citations import AGENT_WRITE_REFUSED, paragraphs
from workbench.editorial import head_of, histories, problems
from workbench.findings import said_otherwise
from workbench.store import Conflict

# Each status, the status it follows, and the role that may record it.
STEPS = {
    "approved": ({"proposed"}, "approver"),
    "rejected": ({"proposed"}, "approver"),
    "withdrawn": ({"approved"}, "approver"),
}
STAGED = ("approved", "withdrawn")
# What a proposer states; the rest is the item's ID, its revision and who proposed and approved it.
PROPOSITION = ("court", "decided_on", "opinion", "shared_rationale_verified", "locator", "quote", "language",
               "role", "issue", "statement")  # fmt: skip
ASSESSMENT = ("proposition", "forum", "forum_jurisdiction", "matter", "valid_from", "valid_until", "outcome",
              "reasons", "contrary_considered")  # fmt: skip
PENDING = "(not yet approved)"
JSON_BODY = Body(...)
KINDS = {
    "proposition": ("proposition_id", PROPOSITION_ID, "prp_", PropositionIn),
    "assessment": ("assessment_id", ASSESSMENT_ID, "fas_", AssessmentIn),
}


def _as_staged(item_id: str, held: dict, names: dict[str, str], revision: int, state: str) -> dict:
    """An item as the precedent file states it: its people by name, as the catalogue records them."""
    approval = held.get("approval") or {}
    stated = {k: v for k, v in held.items() if k not in ("approval", "proposed_by") and v is not None}
    return {
        "id": item_id,
        "revision": revision,
        **stated,
        "review_state": state,
        "proposed_by": names.get(held["proposed_by"]) or held["proposed_by"],
        "approved_by": names.get(approval.get("approved_by")) or approval.get("approved_by") or PENDING,
        "approver_qualification": approval.get("approver_qualification") or PENDING,
    }


def precedent_file(propositions: dict, assessments: dict, names: dict[str, str]) -> PrecedentFile:
    """Every approved and withdrawn step, oldest first, as ``python -m operations.precedent stage`` reads
    them: each numbered from its approval. An approved proposition is never edited, so an assessment is
    always of its revision 1."""
    out = {"propositions": [], "assessments": []}
    for group, items, field in (("propositions", propositions, "proposition"), ("assessments", assessments, "assessment")):  # fmt: skip
        for item_id, revisions in items.items():
            steps = [r for r in reversed(revisions) if r["status"] in STAGED]
            for number, step in enumerate(steps, start=1):
                out[group].append(_as_staged(item_id, step[field], names, number, step["status"]))
    return PrecedentFile.model_validate(out)


def _shown(revisions: list[dict], kind: str) -> dict:
    head, key = revisions[0], KINDS[kind][0]
    return {
        key: head[key],
        "revision": head["revision"],
        "status": head["status"],
        kind: head[kind],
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


def register_of(jurisdiction: str) -> courts.CourtRegister | None:
    """A jurisdiction's court register, or None where it is not a place code or does not load."""
    try:
        return courts.load(jurisdiction)
    except ValueError:
        return None


def _register_shown(register: courts.CourtRegister | None) -> dict:
    """The parts of a register a reviewer chooses from: its courts, its matters, and the entries an
    assessment can rest on (its precedent rule and its relations), with whether each is reviewed."""
    if register is None:
        return {"courts": [], "matters": [], "entries": []}
    rests = [*register.rules(), *register.relations]
    names = {c.id: c.name for c in register.courts}

    def label(entry) -> str:
        if isinstance(entry, courts.PrecedentRule):
            span = f" from {entry.valid_from}" if entry.valid_from else ""
            return "The precedent rule" + span + (f" until {entry.valid_until}" if entry.valid_until else "")
        on = names.get(entry.bound, entry.bound) if entry.bound else "the courts generally"
        limit = f", {entry.matter} matters" if entry.matter else ""
        return f"{names.get(entry.court, entry.court)} on {on}: {entry.relation.replace('_', ' ')}{limit}"

    return {
        "courts": [{"id": c.id, "name": c.name} for c in register.courts],
        "matters": [{"id": m.id, "name": m.name} for m in register.matters],
        "entries": [{"id": e.id, "reviewed": register.reviewed(e), "label": label(e)} for e in rests],
    }


def install(app: FastAPI, store, library, review) -> None:
    """A judgment's propositions and their assessments, beside its citations."""

    def document(act_id: str) -> dict:
        try:
            return library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error

    def text_of(act: dict) -> publication.Text:
        return publication.build(
            publication.as_confirmed(act, store),
            content.final_pages(library.reading(act["id"]), store.latest_pages(act["id"])),
        )

    def writer(request: Request, role: str) -> dict:
        who = auth.current(request, store, write=True, role=role)
        if who["operator"].get("agent"):
            raise HTTPException(403, AGENT_WRITE_REFUSED)
        return who

    def rows(kind: str, work: str) -> list[dict]:
        return (
            store.proposition_revisions(work) if kind == "proposition" else store.assessment_revisions(work)
        )

    def save(kind, item_id, body, who, act_id, work, held, status):
        write = store.save_proposition if kind == "proposition" else store.save_assessment
        try:
            return write(item_id, int(body.get("expected_revision", -1)), who["email"], work=work, act_id=act_id,
                         status=status, comment=str(body.get("comment", ""))[:2000], **{kind: held})  # fmt: skip
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    def checked(kind: str, item_id: str, held: dict, names: dict[str, str]):
        """The item as it would be staged, or 422 with what is wrong with it."""
        try:
            return KINDS[kind][3].model_validate(_as_staged(item_id, held, names, 1, "approved"))
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error

    def stated(body: dict, kind: str, allowed: tuple[str, ...]) -> dict:
        given = body.get(kind)
        if not isinstance(given, dict) or set(given) - set(allowed):
            raise HTTPException(422, f"A {kind} states only: {', '.join(allowed)}")
        return {key: value for key, value in given.items() if value not in (None, "", [])}

    @app.get("/api/documents/{act_id}/propositions")
    def listing(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        propositions = histories(store.proposition_revisions(work), "proposition_id")
        assessments = histories(store.assessment_revisions(work), "assessment_id")
        people = {
            r["author"] for group in (propositions, assessments) for revs in group.values() for r in revs
        }
        return {
            "work": work,
            "jurisdiction": act["jurisdiction"],
            "register": _register_shown(register_of(act["jurisdiction"])),
            "propositions": [_shown(revisions, "proposition") for revisions in propositions.values()],
            "assessments": [_shown(revisions, "assessment") for revisions in assessments.values()],
            "names": store.names(people),
        }

    @app.get("/api/court-registers/{jurisdiction}")
    def register(request: Request, jurisdiction: str):
        """Another jurisdiction's register, for an assessment in a court outside the judgment's own."""
        auth.current(request, store)
        return {"jurisdiction": jurisdiction, "register": _register_shown(register_of(jurisdiction))}

    @app.post("/api/documents/{act_id}/propositions/proposals")
    def propose(request: Request, act_id: str, body: dict = JSON_BODY):
        """A reviewer proposes one proposition of this judgment."""
        who = writer(request, "reviewer")
        act = document(act_id)
        if act.get("type") != "judgment":
            raise HTTPException(422, "A proposition is of a judgment")
        work = review.details_key(act)
        held = stated(body, "proposition", PROPOSITION)
        held |= {"decision": work, "jurisdiction": act["jurisdiction"], "proposed_by": who["email"]}
        item_id = f"prp_{uuid.uuid4()}"
        checked("proposition", item_id, held, {})
        book = register_of(act["jurisdiction"])
        if book is not None and book.courts and held["court"] not in {c.id for c in book.courts}:
            raise HTTPException(422, f"{held['court']} is not a court of the {act['jurisdiction']} register")
        paragraph = paragraphs(text_of(act)).get(str(held["locator"]))
        if paragraph is None:
            raise HTTPException(422, f"No paragraph {held['locator']} in this text")
        if words_of(str(held["quote"])) not in paragraph["words"]:
            raise HTTPException(422, "The passage is not this paragraph's words as the text now stands")
        if named := said_otherwise(paragraph.get("opinion") or "", str(held.get("opinion") or "")):
            raise HTTPException(
                422,
                f"The text heads this paragraph's opinion as a {named}: record the proposition as from that "
                "opinion, or correct the judgment's structure first",
            )
        revision = save(
            "proposition", item_id, body | {"expected_revision": 0}, who, act_id, work, held, "proposed"
        )
        return {"proposition_id": item_id, "revision": revision}

    @app.post("/api/documents/{act_id}/assessments/proposals")
    def assess(request: Request, act_id: str, body: dict = JSON_BODY):
        """A reviewer proposes whether an approved proposition of this judgment carries authority in one
        court. The register entries it rests on are recorded as they are now."""
        who = writer(request, "reviewer")
        act = document(act_id)
        work = review.details_key(act)
        held = stated(body, "assessment", (*ASSESSMENT, "rests_on"))
        of = head_of(store.proposition_revisions(work), "proposition_id", str(held.get("proposition") or ""))
        if of is None or of["status"] != "approved":
            raise HTTPException(422, "An assessment is of an approved proposition of this judgment")
        if held.get("outcome") == "binding" and of["proposition"]["role"] != "holding":
            raise HTTPException(422, "Only a holding is assessed as binding")
        held.setdefault("forum_jurisdiction", act["jurisdiction"])
        book = register_of(str(held["forum_jurisdiction"]))
        if book is None or not book.courts:
            raise HTTPException(422, f"No court register is written for {held['forum_jurisdiction']}")
        if held.get("forum") not in {c.id for c in book.courts}:
            raise HTTPException(
                422, f"{held.get('forum')} is not a court of the {book.jurisdiction} register"
            )
        if held.get("matter") and held["matter"] not in {m.id for m in book.matters}:
            raise HTTPException(422, f"{held['matter']} is not a matter of the {book.jurisdiction} register")
        entries = {e.id: e for e in [*book.rules(), *book.relations]}
        chosen = held.get("rests_on")
        if not isinstance(chosen, list) or set(chosen) - set(entries):  # an empty list was dropped above
            raise HTTPException(422, "Name the register entries the assessment rests on: its precedent rule or relations")  # fmt: skip
        unreviewed = sorted(e for e in chosen if not book.reviewed(entries[e]))
        if unreviewed:
            raise HTTPException(
                422, f"Not reviewed in the register, so nothing rests on it: {', '.join(unreviewed)}"
            )
        held["rests_on"] = {e: courts.digest(book, entries[e]) for e in sorted(chosen)}
        held |= {"proposition_revision": 1, "proposed_by": who["email"]}
        item_id = f"fas_{uuid.uuid4()}"
        checked("assessment", item_id, held, {})
        revision = save(
            "assessment", item_id, body | {"expected_revision": 0}, who, act_id, work, held, "proposed"
        )
        return {"assessment_id": item_id, "revision": revision}

    def decide(kind: str, request: Request, act_id: str, body: dict):
        key, pattern, prefix, _ = KINDS[kind]
        status = body.get("status")
        if status not in STEPS:
            raise HTTPException(422, f"status must be one of: {', '.join(STEPS)}")
        after, role = STEPS[status]
        who = writer(request, role)
        work = review.details_key(document(act_id))
        item_id = str(body.get(key) or "")
        if not re.fullmatch(pattern, item_id):
            raise HTTPException(422, f"{key} must be {prefix} followed by a UUID")
        now = head_of(rows(kind, work), key, item_id)
        if now is None:
            raise HTTPException(404, f"No such {kind} of this judgment")
        if now["status"] not in after:
            raise HTTPException(409, f"A {kind} is {status} after {' or '.join(sorted(after))}; this one is {now['status']}")  # fmt: skip
        held = dict(now[kind])
        if status in ("approved", "rejected") and who["email"].casefold() == held["proposed_by"].casefold():
            raise HTTPException(
                409, f"Another account approves or rejects a {kind}: not the one that proposed it"
            )
        if status == "approved":
            qualification = words_of(str(body.get("approver_qualification") or ""))
            if not qualification or len(qualification) > 300:
                raise HTTPException(422, "State your legal qualification for this jurisdiction")
            if kind == "assessment":
                of = head_of(store.proposition_revisions(work), "proposition_id", held["proposition"])
                if of is None or of["status"] != "approved":
                    raise HTTPException(409, "Its proposition is no longer approved")
                book = register_of(held["forum_jurisdiction"])
                entries = {e.id: e for e in book.entries()} if book is not None else {}
                moved = sorted(
                    name for name, seen in held["rests_on"].items()
                    if name not in entries or not book.reviewed(entries[name]) or courts.digest(book, entries[name]) != seen
                )  # fmt: skip
                if moved:
                    raise HTTPException(409, f"The register changed since this was proposed ({', '.join(moved)}): reject it and assess again")  # fmt: skip
            held["approval"] = {"approved_by": who["email"], "approver_qualification": qualification,
                                "approved_at": datetime.now(UTC).isoformat()}  # fmt: skip
            checked(kind, item_id, held, store.names({who["email"], held["proposed_by"]}))
        if status == "withdrawn" and not str(body.get("comment") or "").strip():
            raise HTTPException(422, "Say why")
        revision = save(kind, item_id, body, who, act_id, work, held, status)
        return {key: item_id, "revision": revision}

    @app.post("/api/documents/{act_id}/propositions")
    def decide_proposition(request: Request, act_id: str, body: dict = JSON_BODY):
        """The next step of a proposition, by an approver: approved (by another account, with a legal
        qualification) or rejected; an approved one withdrawn."""
        return decide("proposition", request, act_id, body)

    @app.post("/api/documents/{act_id}/assessments")
    def decide_assessment(request: Request, act_id: str, body: dict = JSON_BODY):
        """The next step of an assessment, by an approver."""
        return decide("assessment", request, act_id, body)

    @app.get("/api/documents/{act_id}/propositions/export")
    def export(request: Request, act_id: str):
        """The judgment's approved and withdrawn propositions and assessments, as a precedent file."""
        auth.current(request, store)
        work = review.details_key(document(act_id))
        propositions = histories(store.proposition_revisions(work), "proposition_id")
        assessments = histories(store.assessment_revisions(work), "assessment_id")
        people = set()
        for group, field in ((propositions, "proposition"), (assessments, "assessment")):
            for revisions in group.values():
                held = revisions[0][field]
                people |= {held["proposed_by"], (held.get("approval") or {}).get("approved_by")}
        try:
            found = precedent_file(propositions, assessments, store.names(people - {None}))
        except ValidationError as error:
            raise HTTPException(409, f"The file does not validate: {problems(error)}") from error
        return JSONResponse(
            found.model_dump(mode="json", exclude_none=True),
            headers={"Content-Disposition": f'attachment; filename="{work}.precedent.json"'},
        )
