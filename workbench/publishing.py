"""Publishing in the workbench: where each document stands in public view, what the next run will do,
the runs so far, and a run asked for now.

Publishing itself is the publish job (operations.publish run): every night (ALVARY_PUBLISH_SCHEDULE),
or when an administrator asks here after a passkey check. The workbench never writes the public
catalogue: it asks for a run (a row the job takes up) and starts the job through Cloud Run's API
(ALVARY_PUBLISH_JOB, the job's full name), as its own service account, which may start that job and
nothing else. What a run did is in the review database's publishing tables (workbench.store), written
by the publisher's own login; what the next run would do is worked out here from the approvals and the
owner's decisions, as the run itself decides it.
"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from fastapi import FastAPI, Request

from workbench import auth, outcome
from workbench.privileged import fresh, refuse
from workbench.store import run_is_live

READERS = {"approver", "admin"}  # who sees the Publishing page
RUNNER = "admin"  # who may ask for a run now (with a passkey check)
COUNTRIES = {"rw": "Rwanda", "ng": "Nigeria"}
TEXT_WORDS = {
    "public": "Text public",
    "held": "Text held: not published",
    "not_covered": "Text not covered by the text decision",
    "no_decision": "Text not published: no text decision",
    "blocked": "Text not published",
    "withdrawn": "Text withdrawn",
    "waiting": "Text waits for approval",
}


def schedule() -> str:
    return os.environ.get("ALVARY_PUBLISH_SCHEDULE", "every night at 01:30 UTC")


def job() -> str | None:
    return os.environ.get("ALVARY_PUBLISH_JOB") or None


def decisions(jurisdiction: str) -> dict:
    """The owner's two decisions for a country, or why there is none (operations.publish)."""
    from operations import publish

    out: dict = {}
    try:
        found = publish.current_decision(jurisdiction)
        out["catalogue"] = {"until": found["expires_at"][:10], "by": found["decided_by"]}
    except publish.Refused as refused:
        out["catalogue"] = {"refused": str(refused)}
    try:
        found = publish.current_text_decision(jurisdiction)
        out["text"] = {
            "until": found["expires_at"][:10],
            "by": found["decided_by"],
            "types": found["document_types"],
        }
    except publish.Refused as refused:
        out["text"] = {"refused": str(refused)}
    return out


def kind_of(now: dict) -> str:
    """The text decision's kind for a document: its details' family and kind, as publishing reads them."""
    from operations import publish

    view = now.get("view") or {}
    return publish.document_type(view.get("family"), view.get("kind"))


def publication_problem(now: dict) -> str | None:
    """The publisher needs a named publication with a URL, even for an approved document."""
    values = (now.get("view") or {}).get("values") or {}
    if not (values.get("publication.url") or "").strip():
        return "The Official copy online link is missing. Save and confirm it with a Publication name in Details."
    if not (values.get("publication.name") or "").strip():
        return "Add the Publication name for the official link in Details, then save and confirm it."
    return None


def standing(
    act: dict,
    now: dict,
    status: dict | None,
    decided: dict,
    *,
    main_approved: bool = True,
    ready: bool = False,
) -> dict:
    """Where one document stands in public view, in words (_standing), with the five facts the lists and
    the Publishing page show beside it (workbench.outcome). `ready`: it could be approved as it stands."""
    where = _standing(act, now, status, decided, main_approved=main_approved)
    return where | {
        "outcome": outcome.facts(
            where["state"],
            head=now.get("head"),
            approved=bool(now.get("approved")),
            status=status,
            ready=ready,
            problem=publication_problem(now),
            undecided="refused" in decided["catalogue"],
        )
    }


def _standing(act: dict, now: dict, status: dict | None, decided: dict, *, main_approved: bool) -> dict:
    """Where one document stands in public view, and what the next run will do with it, in words:
    {"state", "words", "text"}. `now` is its review state (workbench.review), `status` what the latest
    run recorded, `decided` its country's decisions. A run takes down what was revoked, or now withholds
    names, before it looks at a decision (operations.publish), so a lapsed decision never keeps anything up.
    A change made after an approval takes nothing down: what is public stays until it is approved again."""
    head = now.get("head") or {}
    approved = bool(now.get("approved"))
    public = bool(status and status["details"] == "public")
    since = status and status.get("details_since")
    if public and "publication_evidence" in status and status["publication_evidence"] is None:
        from operations import publish

        if head.get("decision") != "revoked" and not publish.names_withheld(now):
            action = (
                "The next run will check the current approval. If this remains listed, compare the older public versions with the source."
                if approved
                else "Check the document and its public versions before approving any edits."
            )
            return {
                "state": "evidence_waits",
                "words": "The record is public. Its approval history is incomplete. " + action,
                "text": _text_words(act, kind_of(now), status, decided, False)
                if act.get("text_held")
                else "Text public."
                if status["text"] == "public"
                else None,
            }
    if not approved:
        if public and kept(now, status):
            has_text = status["text"] == "public"
            if act.get("text_held"):  # a held text never stays, whatever its approval keeps
                held = _text_words(act, kind_of(now), status, decided, False)
            return {
                "state": "public_edited",
                "words": f"Public since {_day(since)}, as it was last approved. It was changed after that "
                "approval: readers keep the approved version until this one is approved. To take it down "
                "instead, revoke the approval.",
                "text": held
                if act.get("text_held")
                else f"Text public since {_day(status.get('text_since'))}, as approved."
                if has_text
                else None,
            }
        if public and status["text"] == "withdrawn":
            return {
                "state": "text_withdrawn",
                "words": "Text withdrawn: its approval was revoked, or its names are withheld. The work's "
                "record stays public because another version of the work is approved. Approve this one "
                "again to publish its text.",
                "text": None,
            }
        if public:
            return {
                "state": "taken_down_next",
                "words": f"Public since {_day(since)}. Its approval was revoked, its details withhold names, "
                "or it was changed before a run published it as approved: the next run takes down its text, "
                "and the work's record unless another version of the work stays approved, whatever the "
                "owner's decisions say.",
                "text": None,
            }
        if status and status["details"] == "taken_down":
            return {
                "state": "taken_down",
                "words": "Taken down: its approval was revoked, its names are withheld, or it left the "
                "collection. Approve it again to publish it.",
                "text": None,
            }
        return {"state": "not_approved", "words": "", "text": None}
    comp = (now.get("component") or {}).get("values") or {}
    if comp.get("component_role", "main") != "main" and not main_approved:
        return {
            "state": "waiting_main",
            "words": "Approved: waiting for the Main Law to be approved before publishing.",
            "text": None,
        }
    if "refused" in decided["catalogue"]:
        return {
            "state": "blocked",
            "words": (
                f"An earlier publication is public. This approval is blocked. {decided['catalogue']['refused']}"
                if public
                else f"Approved, but not published: {decided['catalogue']['refused']}"
            ),
            "text": None,
        }
    approved_at = head.get("created_at")
    changed = bool(approved_at and status and _after(approved_at, status["updated_at"]))
    replacement = public and status.get("publication_evidence") and pending_record(status, head)
    blocked_at_last_run = status and status["details"] == "blocked" and not changed
    if (not public or changed or replacement) and (problem := publication_problem(now)):
        reason = status.get("reason") if blocked_at_last_run else None
        return {
            "state": "blocked",
            "words": ("An earlier record is public. " if public else "")
            + "Approved, but publication is blocked. "
            + problem
            + (f" The last run reported “{reason}”." if reason else ""),
            "text": _text_words(act, kind_of(now), status, decided, True)
            if act.get("text_held") or (public and status["text"] == "public")
            else "Text publication is blocked with the record.",
        }
    if replacement:
        return {
            "state": "blocked" if status.get("reason") and not changed else "next_run",
            "words": "An earlier record is public. This approval has not replaced it. "
            + (status.get("reason") or ""),
            "text": _text_words(act, kind_of(now), status, decided, True),
        }
    if blocked_at_last_run:
        # The latest run looked at this approval and could not publish it: say why, not "next run".
        return {
            "state": "blocked",
            "words": f"Not published at the last run: {status.get('reason') or 'see the Publishing page'}. "
            "Correct it and approve again.",
            "text": None,
        }
    pending = not public or changed
    text = _text_words(act, kind_of(now), status, decided, pending)
    if pending:
        return {
            "state": "next_run",
            "words": f"Approved: goes public at the next run ({schedule()}).",
            "text": text,
        }
    return {"state": "public", "words": f"Public since {_day(since)}.", "text": text}


def pending_record(status, head):
    """A blocked run's end time says nothing about which revision reached readers."""
    record = (status.get("publication_evidence") or {}).get("record") or {}
    if record.get("revision") is not None and head.get("revision") is not None:
        return record.get("answered_through", record["revision"]) != head["revision"]
    return bool(record.get("at") and head.get("created_at") and _after(head["created_at"], record["at"]))


def _text_words(act: dict, kind: str, status: dict | None, decided: dict, pending: bool) -> str:
    public = bool(status and status["text"] == "public")
    if act.get("text_held"):
        comes_down = " The text public now comes down at the next run." if public else ""
        return f"Text held: words are masked in the source; only the details are published.{comes_down}"
    if public and pending:
        if "refused" in decided["text"]:
            return f"The earlier text stays public unless withdrawn. Its replacement is blocked. {decided['text']['refused']}"
        return "The earlier text stays public until replaced or withdrawn."
    if "refused" in decided["text"]:
        if public:
            return (
                f"Text public since {_day(status.get('text_since'))}.{_too_large(status)} No other text goes "
                f"public: {decided['text']['refused']}"
            )
        return f"Text not published: {decided['text']['refused']}"
    if kind not in decided["text"]["types"]:
        covered = ", ".join(decided["text"]["types"])
        return f"Text not published: the text decision covers {covered} only."
    if public:
        return f"Text public since {_day(status.get('text_since'))}.{_too_large(status) or _not_replaced(status)}"
    if status and status["text"] in ("blocked", "not_covered") and status.get("reason") and not pending:
        return f"Text not published: {status['reason']}"
    return "Text goes public at the next run."


def _not_replaced(status: dict) -> str:
    """What to add when the latest run could not publish the text approved now, and one before it stays."""
    reason = status.get("reason") or ""
    return f" The text approved now is not published: {reason}" if reason else ""


def _too_large(status: dict) -> str:
    """What to add of a public text the website's record page cannot show, as the latest run found it
    (operations.record_page): it is published, and the page links the official copy."""
    from operations import record_page

    reason = status.get("reason") or ""
    if not reason.startswith(record_page.TOO_LARGE):
        return ""
    measured = reason.removeprefix(record_page.TOO_LARGE).lstrip(": ")
    return f" Too large for the record page ({measured}): the page links the official copy instead."


def edit(now: dict, history=None) -> dict | None:
    """What of a review state says whether its document stays public while a change waits for approval:
    small enough for the Documents list to carry for every row. None where no approval is out of date.
    `history()` gives every decision on the document where `now` was built from its latest alone (the
    lists): it is asked only for a document whose approval is out of date."""
    from operations import publish

    head = now.get("head")
    if not publish.edit_waits({"head": head, "approved": now.get("approved")}):
        return None
    approvals = history() if history else now.get("approvals") or ()
    # Carry only decision ordering and the withholding digest. No reviewer or private text.
    decisions = []
    for row in [head, *approvals]:
        decisions.append(
            {
                "created_at": row.get("created_at"),
                "revision": row.get("revision"),
                "decision": row["decision"],
                "materials": {"withheld_wording": (row.get("materials") or {}).get("withheld_wording")},
            }
        )
    return {"withheld": publish.names_withheld(now), "decisions": decisions}


def kept(now: dict, status: dict | None, found: dict | None = None) -> bool:
    """Use the same publication proof and intervening decisions as the publisher."""
    from operations import publish

    found = found or now.get("edit") or edit(now)
    if not found or found["withheld"] or not status:
        return False
    proof = publish.record_proof(status)
    evidence = status.get("publication_evidence") or {}
    if not proof and not evidence.get("versions"):
        return False
    revoked, unsafe, _ = publish.restrictions(found["decisions"], proof)
    return not revoked and not unsafe


def short(
    row_approval: str | None,
    status: dict | None,
    decided: dict,
    found: dict | None = None,
    *,
    head=None,
    missing_publication=False,
) -> str | None:
    """A document's publication in one word for the list: public, next_run, blocked, public_edited (changed
    after its approval and kept: `found` is its edit(now)), taken_down_next, text_withdrawn. The same words
    as the document's own page gives (standing)."""
    public = bool(status and status["details"] == "public")
    if public and "publication_evidence" in status and status["publication_evidence"] is None:
        if row_approval in (None, "revoked") or (found and found.get("withheld")):
            return "taken_down_next"
        return "evidence_waits"
    if row_approval == "approved":
        if "refused" in decided["catalogue"] or (status and status["details"] == "blocked"):
            return "blocked"
        if missing_publication and (not public or (head and pending_record(status, head))):
            return "blocked"
        if public and head and pending_record(status, head):
            changed = head.get("created_at") and _after(head["created_at"], status["updated_at"])
            return "blocked" if status.get("reason") and not changed else "next_run"
        return "public" if public else "next_run"
    if public and row_approval == "out_of_date" and kept({}, status, found):
        return "public_edited"
    if public and status["text"] == "withdrawn":
        return "text_withdrawn"
    return "taken_down_next" if public else None


def _day(value) -> str:
    if value is None:
        return "the latest run"
    return (value if isinstance(value, datetime) else datetime.fromisoformat(str(value))).date().isoformat()


def _after(first, second) -> bool:
    def aware(value):
        value = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    return aware(first) > aware(second)


def start_job(name: str) -> None:
    """Start the publish job now, as this service's own account (Cloud Run's API)."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    response = AuthorizedSession(credentials).post(
        f"https://run.googleapis.com/v2/{name}:run", json={}, timeout=30
    )
    if response.status_code >= 300:
        raise RuntimeError(f"Cloud Run refused to start the publish job ({response.status_code})")


def install(app: FastAPI, store, library, state, relying) -> None:
    """The Publishing page's API. `state(act)` is the review state (workbench.review)."""

    def reader(request: Request, *, write: bool = False) -> dict:
        found = auth.current(request, store, write=write)
        if not found["operator"]["roles"] & READERS:
            refuse(403, "role_forbidden", "Publishing is for approvers and administrators.")
        return found

    def runs() -> list[dict]:
        out = []
        for run in store.publication_runs(10):
            names = store.names([run["requested_by"]]) if run["requested_by"] else {}
            out.append(
                {
                    **{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in run.items()},
                    "requested_by_name": names.get((run["requested_by"] or "").lower()),
                }
            )
        return out

    pub_cache: dict[str, tuple[tuple, tuple[str, dict, dict] | None]] = {}
    pub_lock = threading.Lock()
    pub_cache_lock = threading.Lock()

    @app.get("/api/publishing")
    def overview(request: Request):
        found = reader(request)
        statuses = store.publication_statuses()
        countries: dict[str, dict] = {}
        approved_ids = sorted(store.approved_ids())
        candidates = [act_id for act_id in approved_ids if library.has(act_id)]

        with pub_lock:
            acts = store.activity_stamps()
            details = store.detail_stamps()
            comp_stamps = store.component_detail_stamps()
            loaded: list[tuple[str, dict, dict]] = []
            misses: list[tuple[str, str, tuple]] = []
            for act_id in candidates:
                listed = library.listed(act_id) if hasattr(library, "listed") else {}
                wid = listed.get("work") or act_id
                stamp = (acts.get(act_id), details.get(wid), comp_stamps.get(act_id))
                with pub_cache_lock:
                    cached = pub_cache.get(act_id)
                if cached is not None and cached[0] == stamp:
                    if cached[1] is not None:
                        loaded.append(cached[1])
                else:
                    misses.append((act_id, wid, stamp))

            if misses:
                comp_by_act = store.latest_component_details_all()
                chunk_size = 100
                for start in range(0, len(misses), chunk_size):
                    chunk = misses[start : start + chunk_size]
                    miss_ids = [act_id for act_id, _, _ in chunk]
                    miss_works = [wid for _, wid, _ in chunk]
                    pages_by_act = store.latest_pages_for(miss_ids)
                    details_by_work = store.latest_details_for(miss_works)
                    approvals_by_act = store.latest_approvals_for(miss_ids)
                    structures_by_act = store.structures_for(miss_ids)

                    def _load_one(
                        item: tuple[str, str, tuple],
                        _pages=pages_by_act,
                        _details=details_by_work,
                        _approvals=approvals_by_act,
                        _structures=structures_by_act,
                    ) -> tuple[str, dict, dict] | None:
                        act_id, wid, stamp = item
                        act = library.act(act_id)
                        if not (act.get("jurisdiction") or ""):
                            with pub_cache_lock:
                                pub_cache[act_id] = (stamp, None)
                            return None
                        prefetched = {
                            "latest": _pages.get(act_id, {}),
                            "record": _details.get(act.get("work") or act_id),
                            "component_record": comp_by_act.get(act_id),
                            "approvals": _approvals.get(act_id, []),
                            "structure": _structures.get(act_id),
                        }
                        now = state(act, prefetched=prefetched)
                        # Keep only the compact fields standing() needs so large reading/final payloads
                        # are released immediately and never accumulate across hundreds of documents.
                        slim_act = {
                            "id": act_id,
                            "work": act.get("work"),
                            "jurisdiction": act.get("jurisdiction"),
                            "title": act.get("title"),
                            "text_held": act.get("text_held"),
                        }
                        slim_now = {
                            "edit": edit(now, lambda: store.approvals(act_id)),
                            "ready": bool((now.get("readiness") or {}).get("ready")),
                            "head": now.get("head"),
                            "approved": now.get("approved"),
                            "component": now.get("component"),
                            "view": {
                                "family": (now.get("view") or {}).get("family"),
                                "kind": (now.get("view") or {}).get("kind"),
                                "values": {
                                    key: ((now.get("view") or {}).get("values") or {}).get(key)
                                    for key in (
                                        "profile.anonymisation",
                                        "profile.parties",
                                        "publication.url",
                                        "publication.name",
                                    )
                                },
                                "absent": (now.get("view") or {}).get("absent"),
                            },
                        }
                        entry = (act_id, slim_act, slim_now)
                        with pub_cache_lock:
                            pub_cache[act_id] = (stamp, entry)
                        return entry

                    if len(chunk) > 4:
                        with ThreadPoolExecutor(max_workers=6) as pool:
                            raw_loaded = list(pool.map(_load_one, chunk))
                    else:
                        raw_loaded = [_load_one(item) for item in chunk]
                    loaded.extend(item for item in raw_loaded if item is not None)
        approved_main_works: set[str] = set()
        for act_id, act, now in loaded:
            comp = (now.get("component") or {}).get("values") or {}
            if comp.get("component_role", "main") == "main" and now.get("approved"):
                approved_main_works.add(act.get("work") or act_id)
        for act_id, act, now in loaded:
            code = act.get("jurisdiction") or ""
            country = countries.setdefault(
                code,
                {
                    "code": code,
                    "name": COUNTRIES.get(code, code.upper()),
                    "decisions": decisions(code),
                    "documents": [],
                },
            )
            comp = (now.get("component") or {}).get("values") or {}
            is_main = comp.get("component_role", "main") == "main"
            wid = act.get("work") or act_id
            parent_ok = is_main or (wid in approved_main_works)
            where = standing(
                act,
                now,
                statuses.get(act_id),
                country["decisions"],
                main_approved=parent_ok,
                ready=now["ready"],
            )
            if where["state"] == "not_approved":
                continue
            country["documents"].append(
                {
                    "id": act_id,
                    "title": act.get("title") or act_id,
                    "component_role": comp.get("component_role", "main"),
                    "component_key": comp.get("component_key"),
                    **where,
                }
            )
        recent = runs()
        at = datetime.now(UTC)
        live = {r["id"] for r in store.publication_runs(10) if run_is_live(r, at)}
        waiting = next((r for r in recent if r["id"] in live), None)
        return {
            "schedule": schedule(),
            "configured": job() is not None,
            "can_run": job() is not None and relying is not None and RUNNER in found["operator"]["roles"],
            "waiting": waiting,
            "runs": recent,
            "countries": [countries[code] for code in sorted(countries)],
        }

    @app.post("/api/publishing/run")
    def run_now(request: Request):
        found = auth.current(request, store, write=True, role=RUNNER)
        fresh(found)  # a passkey check in the last 10 minutes (workbench/privileged.py)
        name = job()
        if name is None or relying is None:
            refuse(
                503, "publishing_off", "No publish job is set up for this workbench: the deployment sets it."
            )
        if any(run_is_live(r, datetime.now(UTC)) for r in store.publication_runs(5)):
            refuse(
                409,
                "run_waiting",
                "A run is already waiting or running: its result appears here when it ends.",
            )
        number = store.request_publication(found["email"])
        try:
            start_job(name)  # looked up here, so a test can stand in for Cloud Run
        except Exception as error:  # noqa: BLE001 - the request stays: the nightly run takes it up
            refuse(502, "start_failed", f"{error}. Your request is kept: the next nightly run takes it up.")
        return {"run": number}
