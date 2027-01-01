"""A work's legal status, kept outside its text's approval (legal-status plan, Phase 1b, 2026-12-06).

Status research (status.md in the workbench-review skill) says whether a law is in force, when that was
checked, against what, and whether later laws change it. Kept in the work's Details, every re-check changed
an approved law's Details and took its text down at the next publishing run until approved again. Here it
is a record of its own, revised like the rest of the workbench:

- anyone with the reviewer role proposes a status (agent accounts included: status research is theirs);
- another account checks it, confirming it unchanged: a reviewer, or an approver in its approval pass (an
  approver-only account included, which needs no claim for it; owner, 2026-12-10: Review → Approval, no
  separate status pass); a status that says the law has ceased (repealed, expired, superseded, struck down, lapsed,
  withdrawn) or is suspended is checked by an approver (CPR-02, EDT-04; plan review D-D);
- a check needs the day it was checked and either a legal status other than "Not yet checked" or a note.

The work's Details keep a copy of the status they were confirmed with, taken from the latest checked status
when they are saved (``details_copy``), so an approval binds the status that was checked with it and a later
check leaves it alone. Publishing reads the copy until Phase 2A publishes this record.
"""

import re
from datetime import date

from fastapi import Body, FastAPI, HTTPException, Request

from schema import record as R
from workbench import auth, claims, record_view
from workbench.store import Conflict

STATUS_KEYS = ("status.legal", "status.as_of", "status.note")
# Each state and the roles that may record it (any one of them).
STATES = {"proposed": ("reviewer",), "checked": ("reviewer", "approver"), "rejected": ("approver",)}
# A status that says the law no longer applies (or is suspended) is checked by an approver.
CEASED = frozenset({"repealed", "expired", "superseded", "struck_down", "lapsed", "withdrawn", "suspended"})
NOTE_LIMIT = 4000
URL = re.compile(r"https?://\S{3,990}")
MOVED_BY = "moved-from-details"
JSON_BODY = Body(...)


def _day(value, what: str) -> str | None:
    value = (str(value).strip() if value is not None else "") or None
    if value is None:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{what} must be a date (YYYY-MM-DD)") from error
    return value


def status_values(given: dict) -> dict:
    """A status as the editor gave it, checked (raises ValueError)."""
    if not isinstance(given, dict):
        raise ValueError("the status must be an object")
    legal = str(given.get("legal_status") or "unknown")
    if legal not in R.LEGAL_STATUS:
        raise ValueError(f"legal status must be one of {', '.join(R.LEGAL_STATUS)}")
    note = (str(given.get("note") or "").strip()) or None
    if note and len(note) > NOTE_LIMIT:
        raise ValueError(f"the note is longer than {NOTE_LIMIT:,} characters")
    url = (str(given.get("evidence_url") or "").strip()) or None
    if url and not URL.fullmatch(url):
        raise ValueError("the evidence address must be a web address (https://…)")
    return {
        "legal_status": legal,
        "as_of": _day(given.get("as_of"), "the day it was checked"),
        "note": note,
        "evidence_url": url,
        "no_changes_found_as_of": _day(given.get("no_changes_found_as_of"), "no changes found as of"),
    }


def same(row: dict, values: dict) -> bool:
    return all((row.get(k) or None) == (values.get(k) or None) for k in values)


def researched(values: dict) -> bool:
    """Whether a status says something: a legal status other than "Not yet checked", or a note."""
    return (values.get("legal_status") or "unknown") != "unknown" or bool((values.get("note") or "").strip())


def as_details(row: dict) -> dict:
    """A status revision as the Details' copy of it."""
    out = {"status.legal": row["legal_status"]}
    if row.get("as_of"):
        out["status.as_of"] = row["as_of"]
    if row.get("note"):
        out["status.note"] = row["note"]
    return out


def details_values(record: dict | None) -> dict:
    """A Details record's values in the record view's keys."""
    values = (record or {}).get("details") or {}
    if values and not record_view.is_view(values):
        values = record_view.from_legacy(values, (record or {}).get("absent") or {})[0]
    return values


def details_copy(store, work: str) -> dict | None:
    """What a Details save keeps as its status: the work's latest checked status, so an approval binds the
    status checked with it. None while the work has no checked status: the form's own is kept, as before
    this record existed (a reviewer following the earlier instructions loses nothing)."""
    checked = store.latest_statuses([work]).get(work, {}).get("checked")
    return as_details(checked) if checked else None


def pending_for(row: dict | None) -> bool | None:
    """Whether a work's status research is still to do, by its status record: None when it has none (the
    Details decide, as before), else whether its latest proposal or check says nothing yet."""
    if not row or row["status"] == "rejected":
        return None
    return not researched(row)


def shown(row: dict) -> dict:
    return {**{k: v for k, v in row.items() if k != "id"}, "created_at": row["created_at"].isoformat()}


def install(app: FastAPI, store, library, review, leads=None) -> None:
    from workbench import repeals  # it reads this module's CEASED

    def document(act_id: str) -> dict:
        try:
            return library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error

    def recorded(act: dict, work: str) -> tuple[list[dict], dict]:
        changes = repeals.of_work(store, work)
        return changes, repeals.standing(
            changes, work, lambda: repeals.provisions_of(repeals.text_for(store, library, act))
        )

    @app.get("/api/documents/{act_id}/status")
    def legal_status(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        history = store.status_revisions(work)
        copy = details_values(store.latest_details(work))
        checked = next((r for r in history if r["status"] == "checked"), None)
        changes, found = recorded(act, work)
        return {
            "work": work,
            "choices": [{"value": v, "label": record_view.label_of(v)} for v in R.LEGAL_STATUS],
            "ceased": sorted(CEASED),
            "note_limit": NOTE_LIMIT,
            "latest": shown(history[0]) if history else None,
            "checked": shown(checked) if checked else None,
            "history": [shown(r) for r in history],
            "details_copy": {k: copy.get(k) for k in STATUS_KEYS},
            "names": store.names({r["author"] for r in history}),
            # What the changes recorded on the law mean for its status (workbench.repeals).
            "changes": {
                "current": len(changes),
                "repealed": found["repealed"],
                "sections": found["sections"],
                "all_repealed": found["all"],
                "unsettled": repeals.unsettled(checked, found),
            },
            # What the text and the collection suggest: the status, and the later laws that changed it.
            "leads": leads(act_id) if leads else {"status": None, "relations": None},
        }

    @app.post("/api/documents/{act_id}/status")
    def save_legal_status(request: Request, act_id: str, body: dict = JSON_BODY):
        """Propose a status; check one another account proposed, unchanged; or reject one (an approver)."""
        state = body.get("status")
        if state not in STATES:
            raise HTTPException(422, "status must be proposed, checked or rejected")
        who = auth.current(request, store, write=True)
        if not set(STATES[state]) & set(who["operator"]["roles"]):
            raise HTTPException(403, f"This needs the {' or '.join(STATES[state])} role")
        act = document(act_id)
        work = review.details_key(act)
        history = store.status_revisions(work)
        head = history[0] if history else None
        try:
            values = status_values(body)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if state == "proposed" and not researched(values):
            # "Not yet checked" with no note says nothing for another account to check.
            raise HTTPException(
                422, "Choose the status, or say in the note what was searched and why it is not known"
            )
        if (
            state != "rejected"
            and values["no_changes_found_as_of"]
            and not body.get(
                "further_changes"
            )  # the form asks "No further changes found" where there are some
            and repeals.of_work(store, work)
        ):
            raise HTTPException(
                422,
                "A later law's change is recorded here, so “No later law changes it” cannot be said. Load the "
                "page again: it asks for “No further changes found” instead",
            )
        if state == "rejected":
            if not head or head["status"] != "proposed":
                raise HTTPException(409, "Only a proposed status can be rejected")
            values = {k: head[k] for k in values}
        if state == "checked":
            if not head or head["status"] != "proposed":
                raise HTTPException(409, "Propose the status first: another account checks it")
            if head["author"] == who["email"]:
                raise HTTPException(
                    403, "A status is checked by an account other than the one that proposed it"
                )
            if not same(head, values):
                raise HTTPException(
                    409, "A check confirms the status exactly as proposed: to change it, propose it again"
                )
            if values["legal_status"] in CEASED and "approver" not in who["operator"]["roles"]:
                raise HTTPException(
                    403, "A status saying the law has ceased or is suspended is checked by an approver"
                )
            if not values["as_of"] or not researched(values):
                raise HTTPException(422, "A checked status has the day it was checked and a status or a note")
        with store.engine.begin() as db:
            # One agent per work at a time, as for the rest of the work's review; a status is not part of
            # the approval, so an approved document does not refuse it. An approver's check or rejection
            # needs no claim: it is made in the approval pass, as the approval is.
            claims.guard(db, act, who, token=request.headers.get("X-Claim-Token"), write=True,
                         act_id=act_id, approved_act_ids=[],
                         approver_action=state != "proposed" and "approver" in who["operator"]["roles"])  # fmt: skip
        try:
            revision = store.save_status(
                work,
                int(body.get("expected_revision", -1)),
                who["email"],
                act_id=act_id,
                status=state,
                comment=str(body.get("comment") or "")[:2000],
                **values,
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        return {"work": work, "revision": revision, "status": state}


def move_from_details(store, apply: bool = False) -> dict:
    """Phase 1b's data move: each work whose latest confirmed Details say something about its status (a
    legal status other than "Not yet checked", or a note; a judgment's default "Decided" is left) and that
    has no status record yet gets one,
    checked, as the Details say it, by "moved-from-details". Statuses not yet researched are left for
    research. The Details are not touched, so no approval lapses. Lists by default; writes with apply."""
    from sqlalchemy import func, select

    from workbench.store import detail_revision

    with store.engine.connect() as db:
        latest = (
            select(detail_revision.c.act_id, func.max(detail_revision.c.revision).label("rev"))
            .group_by(detail_revision.c.act_id)
            .subquery()
        )
        rows = db.execute(
            select(detail_revision).join(
                latest,
                (detail_revision.c.act_id == latest.c.act_id) & (detail_revision.c.revision == latest.c.rev),
            )
        ).all()
    have = store.latest_statuses([row.act_id for row in rows])
    out: dict = {"moved": {}, "not_researched": 0, "not_confirmed": 0, "already": 0}
    for row in rows:
        record = dict(row._mapping)
        work = record["act_id"]
        if record["status"] != "confirmed":
            out["not_confirmed"] += 1
            continue
        if have.get(work):
            out["already"] += 1
            continue
        values = details_values(record)
        given = {
            "legal_status": values.get("status.legal") or "unknown",
            "as_of": values.get("status.as_of"),
            "note": values.get("status.note"),
        }
        if not researched(given):
            out["not_researched"] += 1
            continue
        if given["legal_status"] == "decided":
            # A judgment's "Decided" is its family's default, not a check (owner, 2026-11-18): not moved.
            out["judgments_left"] = out.get("judgments_left", 0) + 1
            continue
        status = status_values(given)
        out["moved"][status["legal_status"]] = out["moved"].get(status["legal_status"], 0) + 1
        if apply:
            store.save_status(
                work, 0, MOVED_BY, act_id=work, status="checked",
                comment="Moved from the work's confirmed Details (legal-status plan, Phase 1b)", **status,
            )  # fmt: skip
    out["moved_total"] = sum(out["moved"].values())
    return out
