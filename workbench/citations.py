"""A judgment's citations, reviewed beside its pages and details (EDT-01).

Proposals come from the judgment's published paragraphs: ``python -m operations.citations propose --work
<judgment>`` reads them with the catalogue's citation resolver and prints a proposals file, which a
reviewer imports here. Each names the citing paragraph, the cited work and, when its pinpoint resolved,
the cited part; it is recorded once, and only if that paragraph, with those words, is in the judgment's
text as it now stands. Nothing proposed is published.

An approver confirms or rejects each, stating their role: whether the paragraph cites that work or part is
a fact anyone can check against the text (a structural review), so no qualification is asked. A confirmed
citation is never edited: it is withdrawn, and another confirmed in its place.

How the paragraph treats a judgment it cites is not recorded here: it is a scoped finding on the
published citation, by two accounts (operations.treatments).

The confirmed citations and the withdrawn ones export as a citations file for
``python -m operations.citations publish``.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from operations.citations import (
    CITATION_ID,
    CitationFile,
    words_of,
)
from workbench import auth, content, publication, structure
from workbench.editorial import head_of, histories, problems
from workbench.store import Conflict

# Each status and the role that may record it.
STATUSES = {"proposed": "reviewer", "confirmed": "approver", "rejected": "approver", "withdrawn": "approver"}
AGENT_WRITE_REFUSED = "Agent accounts may not change legal events, amendment instructions, or citations."
JSON_BODY = Body(...)


class Proposal(BaseModel):
    """A proposal as operations.citations prints it: what the paragraph cites, as the resolver read it."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    citing_locator: str = Field(min_length=1, max_length=300)
    citing_pinpoint: str | None = Field(None, max_length=100)
    cited_work: str = Field(min_length=1, max_length=160)
    cited_title: str | None = Field(None, max_length=1000)
    cited_citation: str | None = Field(None, max_length=500)
    cited_document_type: str | None = Field(None, max_length=40)
    cited_locator: str | None = Field(None, min_length=1, max_length=300)
    cited_pinpoint: str | None = Field(None, max_length=300)
    unresolved_pinpoint: str | None = Field(None, max_length=40)
    printed: str = Field(min_length=1, max_length=500)
    quote: str = Field(min_length=1, max_length=2000)
    evidence_url: str = Field(pattern=r"^https://", max_length=2000)
    extraction: Literal["citations-1"] = "citations-1"

    def key(self) -> str:
        return f"{self.citing_locator}|{self.cited_work}|{self.cited_locator or ''}"[:400]


def is_judgment(text: publication.Text) -> bool:
    """Whether a document's text is read as a judgment's paragraphs (structure rules judgment-paragraphs-1)."""
    return text.rules_id == structure.JUDGMENT


def paragraphs(text: publication.Text) -> dict[str, dict]:
    """A judgment's numbered paragraphs by locator: printed number, the opinion they are in, page and words."""
    raw = text.serialized.text.encode()
    return {
        node.locator: {
            "locator": node.locator,
            "label": node.label,
            "opinion": node.parent.label if node.parent is not None and node.parent.kind == "opinion" else "",
            "author": getattr(node.parent, "author", "") if node.parent is not None else "",
            "page": node.page_start,
            "words": words_of(raw[node.start : node.end].decode()),
        }
        for node in text.structure.nodes
        if node.kind == "paragraph"
    }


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


def citation_file(items: dict[str, list[dict]], names: dict[str, str], work: str) -> CitationFile:
    """The confirmed and withdrawn citations of a judgment, as ``python -m operations.citations
    publish`` reads them: each reviewed by the approver who confirmed it (by name), with their role."""
    found = []
    for citation_id, (head, *_) in items.items():
        held, review = head["citation"], head["citation"].get("review")
        if head["status"] not in ("confirmed", "withdrawn") or review is None:
            continue
        found.append(
            {
                "id": citation_id,
                "citing_work": work,
                "citing_locator": held["citing_locator"],
                "cited_work": held["cited_work"],
                "cited_locator": held.get("cited_locator"),
                "printed": held["printed"],
                "quote": held["quote"],
                "evidence_url": held["evidence_url"],
                "extraction": held.get("extraction", "citations-1"),
                "review_state": "reviewed" if head["status"] == "confirmed" else "withdrawn",
                "reviewed_by": names.get(review["reviewed_by"]) or review["reviewed_by"],
                "reviewer_role": review["reviewer_role"],
                "reviewed_at": review["reviewed_at"],
            }
        )
    return CitationFile.model_validate({"citations": found})


def _shown(revisions: list[dict]) -> dict:
    head = revisions[0]
    return {
        "citation_id": head["citation_id"],
        "revision": head["revision"],
        "status": head["status"],
        "citation": head["citation"],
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


def install(app: FastAPI, store, library, review) -> None:
    """A judgment's citations and their treatment, beside its pages and details."""

    def document(act_id: str) -> dict:
        try:
            return library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error

    def text_of(act: dict) -> publication.Text:
        """The judgment's text as it now stands: what proposals and passages are checked against."""
        return publication.build(
            publication.as_confirmed(act, store),
            content.final_pages(library.reading(act["id"]), store.latest_pages(act["id"])),
        )

    def save(citation_id, body, who, act_id, work, citation, status, proposed_from=None):
        try:
            return store.save_citation(
                citation_id,
                int(body.get("expected_revision", -1)),
                who["email"],
                work=work,
                act_id=act_id,
                citation=citation,
                status=status,
                proposed_from=proposed_from,
                comment=str(body.get("comment", ""))[:2000],
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    def head(work: str, citation_id: str) -> dict:
        if not re.fullmatch(CITATION_ID, citation_id):
            raise HTTPException(422, "citation_id must be cit_ followed by a UUID")
        found = head_of(store.citation_revisions(work), "citation_id", citation_id)
        if found is None:
            raise HTTPException(404, "No such citation of this judgment")
        return found

    @app.get("/api/documents/{act_id}/citations")
    def citations(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        text = text_of(act)
        items = histories(store.citation_revisions(work), "citation_id")
        people = {r["author"] for revisions in items.values() for r in revisions}
        for revisions in items.values():
            held = revisions[0]["citation"]
            people |= {held["review"]["reviewed_by"]} if held.get("review") else set()
        return {
            "work": work,
            "judgment": is_judgment(text),
            "jurisdiction": act.get("jurisdiction"),
            "paragraphs": [{k: v for k, v in p.items() if k != "words"} for p in paragraphs(text).values()],
            "citations": [_shown(revisions) for revisions in items.values()],
            "names": store.names(people),
        }

    @app.post("/api/documents/{act_id}/citations/proposals")
    def import_proposals(request: Request, act_id: str, body: dict = JSON_BODY):
        """Record, as proposals, the citations a proposals file (operations.citations propose) names that
        this judgment's text holds as it now stands and that are not recorded yet, even if rejected."""
        who = auth.current(request, store, write=True, role="reviewer")
        if who["operator"].get("agent"):
            raise HTTPException(403, AGENT_WRITE_REFUSED)
        act = document(act_id)
        work = review.details_key(act)
        text = text_of(act)
        if not is_judgment(text):
            raise HTTPException(
                422, "Citations are read from a judgment's paragraphs; this is not a judgment"
            )
        if body.get("work") != work:
            raise HTTPException(
                422, f"These proposals are for {body.get('work')!r}, not this judgment ({work})"
            )
        if not isinstance(body.get("proposals"), list):
            raise HTTPException(422, "A proposals file lists its proposals")
        held = paragraphs(text)
        recorded = {r["proposed_from"] for r in store.citation_revisions(work) if r["proposed_from"]}
        added, skipped = [], []
        for given in body["proposals"][:1000]:
            try:
                proposal = Proposal.model_validate(given)
            except ValidationError as error:
                key = given.get("key", "") if isinstance(given, dict) else ""
                skipped.append({"key": str(key)[:400], "reason": problems(error)})
                continue
            paragraph, key = held.get(proposal.citing_locator), proposal.key()
            reason = (
                "already recorded"
                if key in recorded
                else f"no paragraph {proposal.citing_locator} in this text"
                if paragraph is None
                else "its words are not this paragraph's as the text now stands"
                if words_of(proposal.quote) not in paragraph["words"]
                else None
            )
            if reason:
                skipped.append({"key": key, "reason": reason})
                continue
            citation_id = f"cit_{uuid.uuid4()}"
            citation = proposal.model_dump() | {"review": None}
            body_of = {
                "expected_revision": 0,
                "comment": f"Proposed from the published text: “{proposal.printed}”",
            }
            save(citation_id, body_of, who, act_id, work, citation, "proposed", key)
            recorded.add(key)
            added.append(citation_id)
        return {"added": added, "skipped": skipped}

    @app.post("/api/documents/{act_id}/citations")
    def save_citation(request: Request, act_id: str, body: dict = JSON_BODY):
        """A new revision of a proposed citation: confirmed by an approver who states their role, or
        rejected; or a confirmed one withdrawn."""
        status = body.get("status")
        who = auth.current(request, store, write=True, role=STATUSES.get(status, "approver"))
        if who["operator"].get("agent"):
            raise HTTPException(403, AGENT_WRITE_REFUSED)
        if status not in ("confirmed", "rejected", "withdrawn"):
            raise HTTPException(422, "status must be confirmed, rejected or withdrawn")
        act = document(act_id)
        work = review.details_key(act)
        now = head(work, str(body.get("citation_id") or ""))
        citation = dict(now["citation"])
        if status in ("confirmed", "rejected") and now["status"] != "proposed":
            raise HTTPException(409, f"Only a proposed citation is {status}; this one is {now['status']}")
        if status == "withdrawn" and now["status"] != "confirmed":
            raise HTTPException(409, "Only a confirmed citation is withdrawn")
        if status == "confirmed":
            role = words_of(str(body.get("reviewer_role") or ""))
            if not role or len(role) > 300:
                raise HTTPException(422, "State your role, such as owner or Nigerian advocate")
            citation["review"] = {"reviewer_role": role, "reviewed_by": who["email"], "reviewed_at": _now()}
        revision = save(now["citation_id"], body, who, act_id, work, citation, status, now["proposed_from"])
        return {"citation_id": now["citation_id"], "revision": revision}

    @app.get("/api/documents/{act_id}/citations/export")
    def export_citations(request: Request, act_id: str):
        """The judgment's confirmed and withdrawn citations, as a citations file."""
        auth.current(request, store)
        work = review.details_key(document(act_id))
        items = histories(store.citation_revisions(work), "citation_id")
        people = set()
        for revisions in items.values():
            held = revisions[0]["citation"]
            people |= {held["review"]["reviewed_by"]} if held.get("review") else set()
        try:
            found = citation_file(items, store.names(people), work)
        except ValidationError as error:
            raise HTTPException(409, f"The confirmed citations do not validate: {problems(error)}") from error
        return JSONResponse(
            found.model_dump(mode="json", exclude_none=True),
            headers={"Content-Disposition": f'attachment; filename="{work}.citations.json"'},
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()
