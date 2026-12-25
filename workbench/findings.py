"""Scoped findings on a judgment's confirmed citations, by two accounts (EDT-07).

A confirmed citation says only that a paragraph cites a judgment. What the judgment does with the one it
cites is recorded here, one finding at a time: which opinion, in which paragraph and words, treats which
proposition of the cited judgment and how; or what a court did to the order. A reviewer proposes a
finding. Another account, an approver who states a legal qualification, approves or rejects it: nobody
approves their own. An approved finding is never edited. It is marked contested, when reviewers disagree
and neither view may be told, or withdrawn; a different conclusion is another finding.

A finding's passage must be in the citing paragraph as the judgment's text now stands. Its proposition is
named by ID and revision (operations.precedent); that it is an approved proposition of the cited judgment
is checked when the findings are staged, where the catalogue holds them.

The approved, contested and withdrawn findings export as a findings file for
``python -m operations.treatments stage``.
"""

import re
import uuid
from datetime import UTC, datetime

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from operations.citations import words_of
from operations.treatments import ASSERTION_ID, AssertionFile, AssertionIn
from workbench import auth, content, publication
from workbench.citations import AGENT_WRITE_REFUSED, paragraphs
from workbench.editorial import head_of, histories, problems
from workbench.store import Conflict

# Each status, the status it follows, and the role that may record it.
STEPS = {
    "approved": ({"proposed"}, "approver"),
    "rejected": ({"proposed"}, "approver"),
    "contested": ({"approved"}, "approver"),
    "withdrawn": ({"approved", "contested"}, "approver"),
}
STAGED = {"approved": "approved", "contested": "contested", "withdrawn": "withdrawn"}
# What a proposer states; the rest of a finding is its ID, its revision and who proposed and approved it.
STATED = (
    "citation", "family", "opinion", "proposition", "proposition_revision", "treatment", "direction",
    "outcome", "order_scope", "issue", "forum", "forum_jurisdiction", "matter", "assessed_on", "locator",
    "quote", "reasons", "contrary_considered",
)  # fmt: skip
PENDING = "(not yet approved)"
JSON_BODY = Body(...)


def _as_staged(finding_id: str, held: dict, names: dict[str, str], revision: int, state: str) -> dict:
    """A finding as the findings file states it: its people by name, as the catalogue records them."""
    approval = held.get("approval") or {}
    return {
        "id": finding_id,
        "revision": revision,
        **{key: held.get(key) for key in STATED if held.get(key) is not None},
        "review_state": state,
        "proposed_by": names.get(held["proposed_by"]) or held["proposed_by"],
        "approved_by": names.get(approval.get("approved_by")) or approval.get("approved_by") or PENDING,
        "approver_qualification": approval.get("approver_qualification") or PENDING,
    }


def findings_file(items: dict[str, list[dict]], names: dict[str, str]) -> AssertionFile:
    """Every approved, contested and withdrawn step of a judgment's findings, oldest first, as
    ``python -m operations.treatments stage`` reads them: the catalogue takes each finding's revisions in
    order, so each is listed, numbered from the approval."""
    found = []
    for finding_id, revisions in items.items():
        steps = [r for r in reversed(revisions) if r["status"] in STAGED]
        for number, step in enumerate(steps, start=1):
            found.append(_as_staged(finding_id, step["finding"], names, number, STAGED[step["status"]]))
    return AssertionFile.model_validate({"assertions": found})


def _shown(revisions: list[dict]) -> dict:
    head = revisions[0]
    return {
        "finding_id": head["finding_id"],
        "revision": head["revision"],
        "status": head["status"],
        "finding": head["finding"],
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


# What an opinion's own heading says it is, where it says so in these words.
HEADED = (("dissent", re.compile(r"\bdissent", re.I)), ("concurrence", re.compile(r"\bconcurr", re.I)))


def said_otherwise(heading: str, opinion: str) -> str | None:
    """The kind of opinion the paragraph's heading names, when the finding states another: a paragraph
    under "DISSENTING JUDGMENT" is not recorded as the majority's, so no overruling rests on it
    (KW-S4-01). A heading that names neither says nothing, and nothing is guessed from it."""
    for named, pattern in HEADED:
        if pattern.search(heading) and opinion != named:
            return named
    return None


def install(app: FastAPI, store, library, review) -> None:
    """A judgment's scoped findings, beside its citations."""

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

    def save(finding_id, body, who, act_id, work, finding, status):
        try:
            return store.save_finding(
                finding_id,
                int(body.get("expected_revision", -1)),
                who["email"],
                work=work,
                act_id=act_id,
                finding=finding,
                status=status,
                comment=str(body.get("comment", ""))[:2000],
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    def confirmed(work: str) -> dict[str, dict]:
        """The judgment's confirmed citations of judgments: what a finding can be on."""
        items = histories(store.citation_revisions(work), "citation_id")
        return {
            citation_id: head["citation"]
            for citation_id, (head, *_) in items.items()
            if head["status"] == "confirmed" and head["citation"].get("cited_document_type") == "judgment"
        }

    def checked(finding_id: str, held: dict, names: dict[str, str], state: str = "approved") -> AssertionIn:
        """The finding as it would be staged, or 422 with what is wrong with it."""
        try:
            return AssertionIn.model_validate(_as_staged(finding_id, held, names, 1, state))
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error

    @app.get("/api/documents/{act_id}/findings")
    def findings(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        items = histories(store.finding_revisions(work), "finding_id")
        people = {r["author"] for revisions in items.values() for r in revisions}
        cited = confirmed(work)
        return {
            "work": work,
            "citations": [
                {"citation_id": citation_id, "citing_locator": c["citing_locator"], "cited_work": c["cited_work"],
                 "cited_title": c.get("cited_title"), "printed": c["printed"]}
                for citation_id, c in cited.items()
            ],
            # The approved propositions of each cited judgment, to choose from: a finding names one by
            # ID and revision, which nobody should have to type (KW-UI-02).
            "propositions": {
                other: [
                    {"id": revisions[0]["proposition_id"], "revision": revisions[0]["revision"],
                     **{k: revisions[0]["proposition"].get(k) for k in ("locator", "opinion", "issue", "quote")}}
                    for revisions in histories(store.proposition_revisions(other), "proposition_id").values()
                    if revisions[0]["status"] == "approved"
                ]
                for other in sorted({c["cited_work"] for c in cited.values()})
            },
            "findings": [_shown(revisions) for revisions in items.values()],
            "names": store.names(people),
        }  # fmt: skip

    @app.post("/api/documents/{act_id}/findings/proposals")
    def propose(request: Request, act_id: str, body: dict = JSON_BODY):
        """A reviewer proposes one finding on a confirmed citation of this judgment."""
        who = writer(request, "reviewer")
        act = document(act_id)
        work = review.details_key(act)
        stated = body.get("finding")
        if not isinstance(stated, dict) or set(stated) - set(STATED):
            raise HTTPException(422, f"A finding states only: {', '.join(STATED)}")
        held = {key: value for key, value in stated.items() if value not in (None, "", [])}
        held["proposed_by"] = who["email"]
        citation = confirmed(work).get(str(held.get("citation") or ""))
        if citation is None:
            raise HTTPException(422, "A finding is on a confirmed citation of a judgment by this judgment")
        finding_id = f"tas_{uuid.uuid4()}"
        checked(finding_id, held, {})
        paragraph = paragraphs(text_of(act)).get(str(held["locator"]))
        if paragraph is None:
            raise HTTPException(422, f"No paragraph {held['locator']} in this text")
        if words_of(str(held["quote"])) not in paragraph["words"]:
            raise HTTPException(422, "The passage is not this paragraph's words as the text now stands")
        if named := said_otherwise(paragraph.get("opinion") or "", str(held.get("opinion") or "")):
            raise HTTPException(
                422,
                f"The text heads this paragraph's opinion as a {named}: record the finding as from that "
                "opinion, or correct the judgment's structure first",
            )
        revision = save(finding_id, body | {"expected_revision": 0}, who, act_id, work, held, "proposed")
        return {"finding_id": finding_id, "revision": revision}

    @app.post("/api/documents/{act_id}/findings")
    def decide(request: Request, act_id: str, body: dict = JSON_BODY):
        """The next step of a finding, by an approver: a proposed one approved (by another account, with
        a legal qualification) or rejected; an approved one marked contested; either of those withdrawn."""
        status = body.get("status")
        if status not in STEPS:
            raise HTTPException(422, f"status must be one of: {', '.join(STEPS)}")
        after, role = STEPS[status]
        who = writer(request, role)
        act = document(act_id)
        work = review.details_key(act)
        finding_id = str(body.get("finding_id") or "")
        if not re.fullmatch(ASSERTION_ID, finding_id):
            raise HTTPException(422, "finding_id must be tas_ followed by a UUID")
        rows = store.finding_revisions(work)
        now = head_of(rows, "finding_id", finding_id)
        if now is None:
            raise HTTPException(404, "No such finding of this judgment")
        if now["status"] not in after:
            raise HTTPException(409, f"A finding is {status} after {' or '.join(sorted(after))}; this one is {now['status']}")  # fmt: skip
        held = dict(now["finding"])
        if status in ("approved", "rejected") and who["email"].casefold() == held["proposed_by"].casefold():
            raise HTTPException(
                409, "Another account approves or rejects a finding: not the one that proposed it"
            )
        if status == "approved":
            qualification = words_of(str(body.get("approver_qualification") or ""))
            if not qualification or len(qualification) > 300:
                raise HTTPException(422, "State your legal qualification for this jurisdiction")
            held["approval"] = {"approved_by": who["email"], "approver_qualification": qualification,
                                "approved_at": datetime.now(UTC).isoformat()}  # fmt: skip
            mine = checked(finding_id, held, store.names({who["email"], held["proposed_by"]}))
            for other, (head, *_) in histories(rows, "finding_id").items():
                if other == finding_id or head["status"] != "approved":
                    continue
                if checked(other, head["finding"], {}).scope() == mine.scope():
                    raise HTTPException(
                        409,
                        f"{other} is approved for the same opinion, proposition, forum and matter. Two "
                        "conclusions on one scope are a disagreement: mark that one contested first, "
                        "then this one after approving it.",
                    )
        if status in ("contested", "withdrawn") and not str(body.get("comment") or "").strip():
            raise HTTPException(422, "Say why")
        revision = save(finding_id, body, who, act_id, work, held, status)
        return {"finding_id": finding_id, "revision": revision}

    @app.get("/api/documents/{act_id}/findings/export")
    def export(request: Request, act_id: str):
        """The judgment's approved, contested and withdrawn findings, as a findings file."""
        auth.current(request, store)
        work = review.details_key(document(act_id))
        items = histories(store.finding_revisions(work), "finding_id")
        people = set()
        for revisions in items.values():
            held = revisions[0]["finding"]
            people |= {held["proposed_by"], (held.get("approval") or {}).get("approved_by")}
        try:
            found = findings_file(items, store.names(people - {None}))
        except ValidationError as error:
            raise HTTPException(409, f"The findings do not validate: {problems(error)}") from error
        return JSONResponse(
            found.model_dump(mode="json", exclude_none=True),
            headers={"Content-Disposition": f'attachment; filename="{work}.findings.json"'},
        )
