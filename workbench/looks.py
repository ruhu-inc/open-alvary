"""Warnings a person has looked at (the review test of 2026-12-08, point 3).

A warning about a document's text ("Two numbers in a row") asks for a look and never blocks approval. Where
the page prints what the text says, nothing on the page is to change, so the warning used to stay on the
checklist for good. Here a reviewer or an approver marks it looked at, in their name, and may show it again.

A mark holds for one warning on one text: its key is made from the warning's kind, page and words and from the
words it points at (the whole text, for a warning about the document). Where any of them changes, the key does,
and the warning is shown again. One kind does wait for an answer: words of the original that review left out.
Marking one says why it is not in the text (source_regions.REASONS), and until each has a reason the document is
not ready for approval. A mark is no part of the text or the Details, so marking one changes neither, and pages
are routed to review as before; those reasons are signed with the approval, and stand while it does (R20). An error cannot be marked: it is fixed.
"""

import hashlib
import json
from collections import Counter

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from workbench import auth, claims, publication, source_regions, structure_words

JSON_BODY = Body(...)


def keys(text: publication.Text) -> list[str]:
    """One key for each of the text's warnings, in their order."""
    words: dict[tuple[int, int], list[str]] = {}
    for leaf in text.serialized.leaves:
        for place in [(leaf.page, leaf.unit), *leaf.joined]:
            words.setdefault(place, []).append(leaf.text)
    seen: Counter = Counter()
    out = []
    for issue in text.warnings:
        at = (issue.page, issue.unit)
        # With no page, the warning is about the whole text. An empty unit or table has no words: its page
        # and the warning's own words say which it is.
        about = words.get(at, []) if issue.page is not None else [text.text_sha256]
        body = json.dumps([issue.code, issue.page, issue.message, about], ensure_ascii=False)
        key = hashlib.sha256(body.encode()).hexdigest()
        seen[key] += 1  # the same warning twice on the same words: each is marked by itself
        out.append(key if seen[key] == 1 else hashlib.sha256(f"{key}:{seen[key]}".encode()).hexdigest())
    return out


def unanswered(text: publication.Text, store, act_id: str) -> list:
    """The parts of the original left out of the text with nobody's reason yet: these wait for one before
    approval, though no other warning does (C08)."""
    if not any(issue.code == source_regions.LEFT_OUT for issue in text.warnings):
        return []
    marks = store.warning_looks(act_id)
    return [
        issue
        for issue, key in zip(text.warnings, keys(text), strict=True)
        if issue.code == source_regions.LEFT_OUT
        and not (key in marks and marks[key]["looked"] and marks[key]["reason"] in source_regions.REASONS)
    ]


def reasons(text: publication.Text, store, act_id: str) -> list[dict]:
    """Each part left out and why, as someone said: what an approval signs with the text (R20)."""
    left = [
        (issue, key)
        for issue, key in zip(text.warnings, keys(text), strict=True)
        if issue.code == source_regions.LEFT_OUT
    ]
    marks = store.warning_looks(act_id) if left else {}
    said = [(issue, marks.get(key) or {}) for issue, key in left]
    return [
        {"page": issue.page, "words": issue.message, "why": mark["reason"] if mark.get("looked") else None}
        for issue, mark in said
    ]


def summary(text: publication.Text, store, act_id: str) -> dict:
    """The text's check as the document page shows it: each warning with its key and, where someone looked
    at it, who and when. ``words`` is the message as a person reads it, without the addresses in it."""
    out = publication.summary(text)
    nodes = {n.locator: n for n in text.structure.nodes} if text.structure else {}
    for issue in (*out["errors"], *out["warnings"]):
        issue["words"] = structure_words.spoken(issue["message"], nodes)
    if not out["warnings"]:
        return out
    out["left_out_reasons"] = source_regions.REASONS
    marks = store.warning_looks(act_id)
    same = {key: issue.same for issue, key in zip(text.warnings, keys(text), strict=True)}
    names = store.names({m["author"] for m in marks.values() if m["looked"]})
    for warning, key in zip(out["warnings"], keys(text), strict=True):
        warning["key"] = key
        if warning["code"] == source_regions.LEFT_OUT:
            warning["like"] = same[key]
        mark = marks.get(key)
        warning["looked"] = (
            {
                "by": names.get(mark["author"], mark["author"]),
                "at": mark["created_at"].isoformat(),
                **({"why": source_regions.REASONS.get(mark["reason"])} if mark["reason"] else {}),
            }
            if mark and mark["looked"]
            else None
        )
    return out


def install(app: FastAPI, store, library, review, *, siblings, evict) -> None:
    @app.post("/api/documents/{act_id}/warnings")
    def look(request: Request, act_id: str, body: dict = JSON_BODY):
        """Mark one of the document's present warnings looked at, or show it again. One line left out of several
        pages is one question: ``also`` names the other warnings the person was shown with it, and no other is
        answered (F06)."""
        who = auth.current(request, store, write=True)
        roles = set(who["operator"]["roles"])
        if not roles & {"reviewer", "approver"}:
            raise HTTPException(403, "This needs the reviewer or approver role")
        key, looked = body.get("key"), body.get("looked")
        if not isinstance(key, str) or not isinstance(looked, bool):
            raise HTTPException(422, "Name the warning (key), and whether it was looked at (true or false)")
        also = body.get("also") or []
        if not isinstance(also, list) or not all(isinstance(k, str) for k in also) or len(also) > 5000:
            raise HTTPException(422, "Name the other warnings answered with it as a list of keys (also)")
        try:
            act = library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error
        now = review.state(act, text=True)
        text = now["text"]
        present = dict(zip(keys(text), text.warnings, strict=True))
        warning = present.get(key)
        if warning is None or any(k not in present for k in also):
            raise HTTPException(
                409,
                "This warning or the words it is about have changed. Reload the document to see it as it is.",
            )
        if any(warning.same is None or present[k].same != warning.same for k in also):
            raise HTTPException(422, "Those are not the same words: say why each is not in the text.")
        reason = body.get("reason")
        if warning.code == source_regions.LEFT_OUT and looked:
            if not isinstance(reason, str) or reason not in source_regions.REASONS:
                raise HTTPException(
                    422,
                    "Say why these words are not in the text. If they are part of the law, put them back.",
                )
        else:
            reason = None

        def signed_already():
            if warning.code != source_regions.LEFT_OUT or not review.approved(act):
                return
            given = (store.warning_looks(act_id).get(key) or {}).get("looked")
            raise HTTPException(
                409,
                "This reason was signed with the approval, and stands while the document is approved."
                if given
                else "This document was approved before these words were asked about. Say why at its next approval.",
            )

        signed_already()
        chosen = [(k, present[k]) for k in dict.fromkeys([key, *also])]
        with store.engine.begin() as db:
            # An approval being signed holds this lock: one signed since the check above signed the reasons as
            # they were then, so a change to them is refused, never written beside it (F09).
            store.lock_review(db, act_id)
            signed_already()
            # One agent per work at a time, as for the rest of the review. An approved document does not refuse
            # it, since a mark is no part of what was approved; an approver marks in the approval pass, with no
            # claim (as for a status it checks).
            claim = claims.guard(db, act, who, token=request.headers.get("X-Claim-Token"), write=True,
                                 act_id=act_id, approved_act_ids=[],
                                 approver_action="approver" in roles)  # fmt: skip
            for each, found in chosen:
                store.mark_warning(db, act_id, each, looked, who["email"],
                                   code=found.code, page=found.page, message=found.message, reason=reason)  # fmt: skip
        out: dict = {"key": key, "looked": looked, "marked": len(chosen)}
        if claim and claim.get("implicit") and claim.get("claim_token"):
            work = review.details_key(act)
            evict(work)
            out |= {
                "claim_token": claim["claim_token"],
                "claim_label": claim["label"],
                "claim_expires_at": claim["claim_expires_at"],
                "claim_work_id": work,
                "claim_documents": sorted(siblings(act)),
            }
            return JSONResponse(out, headers={"X-Claim-Token": claim["claim_token"]})
        return out
