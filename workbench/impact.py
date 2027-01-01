"""What preparing the collections again would do to the review work already done (owner, 2026-10-30):
before the workbench is switched to a newly prepared copy of its collections, every document a
reviewer has worked on is looked up in the new copy and its work compared, nothing changed:

- a page checked: is its machine reading the same (its check stands), changed (to check again), or no
  longer in the document;
- a document no longer in the new copy (renamed, split or merged by a corrected reader): the documents
  of the same source and language that hold its pages now, where its reviewer would continue;
- an approval: does it still cover the document exactly in the new copy, or lapse;
- details saved for a work: does the work still exist.

python -m workbench.admin impact <place>[:<place>…] (ALVARY_REVIEW_COLLECTIONS for the new copy, the
current one from the environment) prints the summary and a line per document affected.

With --gate (docs/architecture/multi-country-ingestion-design.md, 4.4) it is the check before a switch,
and exits non-zero when the new copy would harm review work:

- a document or work key that any review table holds (page checks, details, component details,
  approvals, legal events and the works they name, consolidation instructions and their target works,
  citations and the works they cite, the audit log, claims, releases, page audits, publication status)
  and that the current copy holds, but the new copy does not;
- a checked page whose text changed, or that gained a medium or high flag, or that is no longer in its
  document (a page whose flags alone changed is carried by carry-unchanged after the switch);
- an approval that the new copy would not cover: its text or details changed, its original file or
  page span changed, or the text and structure publishing would build differ from what it bound.

Each is named by id; the owner may allow named ids (--allow), never a count. With --snapshot, when the
gate passes, the current copy's manifests are copied to work/<country>/manifests/ in the corpus bucket.
"""

import json
import os
from datetime import UTC, datetime

from sqlalchemy import select

from workbench import content, law_links
from workbench.review import Review
from workbench.store import (
    approval,
    assessment_revision,
    audit,
    citation_revision,
    component_detail_revision,
    component_mapping_revision,
    coverage_revision,
    dated_review_revision,
    detail_revision,
    finding_revision,
    identity_revision,
    inclusion_decision,
    instruction_revision,
    law_link_revision,
    legal_event_revision,
    page_revision,
    proposition_revision,
    publication_status,
    review_audit,
    source_manifest,
    structure_command,
    structure_followup,
    structure_hold_intent,
    structure_revision,
    warning_look,
    work_claim,
    work_release,
    work_status_revision,
)


def reviewed(store) -> dict[str, set[str]]:
    """Every document (or work) with review work saved: pages, details, approvals."""
    with store.engine.connect() as db:
        return {
            "pages": {row.act_id for row in db.execute(select(page_revision.c.act_id).distinct())},
            "details": {row.act_id for row in db.execute(select(detail_revision.c.act_id).distinct())},
            "approvals": {row.act_id for row in db.execute(select(approval.c.act_id).distinct())},
        }


def successors(old: dict, new_library: content.Library, pages: set[int]) -> list[str]:
    """The new copy's documents of the same source and language that hold any of these pages, or of
    the same language that list the old source among their other sources (the same instrument found in
    another file, its pages numbered there)."""
    out = []
    for document in new_library.documents():
        if document.get("language") != old.get("language"):
            continue
        if document.get("url") == old.get("url"):
            span = document.get("pages") or []
            if len(span) == 2 and any(span[0] <= page <= span[1] for page in pages):
                out.append(document["id"])
        elif old.get("url") and any(s.get("url") == old["url"] for s in document.get("other_sources") or []):
            out.append(document["id"])
    return sorted(out)


def report(store, current: content.Library, new: content.Library, profiles) -> dict:
    work = reviewed(store)
    review = Review(store, new, profiles)
    out: dict = {
        "documents_with_pages": 0,
        "pages_unchanged": 0,
        "pages_changed": 0,
        "pages_gone": 0,
        "documents_gone": [],
        "approvals_kept": [],
        "approvals_lapsing": [],
        "details_orphaned": [],
        "changed": [],
    }
    for act_id in sorted(work["pages"]):
        latest = store.latest_pages(act_id)
        if not new.has(act_id):
            old = current.listed(act_id) if current.has(act_id) else {"id": act_id}
            out["documents_gone"].append(
                {"id": act_id, "pages_checked": sorted(latest), "now_in": successors(old, new, set(latest))}
            )
            continue
        out["documents_with_pages"] += 1
        pages = {page["page"]: page for page in new.reading(act_id)["pages"]}
        changed, gone = [], []
        for number, revision in latest.items():
            page = pages.get(number)
            if page is None:
                gone.append(number)
            elif content.reading_sha256(page) != revision["reading_sha256"]:
                changed.append(number)
        out["pages_unchanged"] += len(latest) - len(changed) - len(gone)
        out["pages_changed"] += len(changed)
        out["pages_gone"] += len(gone)
        if changed or gone:
            out["changed"].append(
                {"id": act_id, "pages_to_check_again": changed, "pages_no_longer_here": gone}
            )
    for act_id in sorted(work["approvals"]):
        if not new.has(act_id):
            out["approvals_lapsing"].append({"id": act_id, "why": "the document is not in the new copy"})
            continue
        state = review.state(new.act(act_id))
        (out["approvals_kept"] if state.get("approved") else out["approvals_lapsing"]).append(
            {"id": act_id, **({} if state.get("approved") else {"why": "what it approved has changed"})}
        )
    works = {d.get("work") or d["id"] for d in new.documents()} | {d["id"] for d in new.documents()}
    out["details_orphaned"] = sorted(key for key in work["details"] if key not in works)
    out["summary"] = {
        "documents with checked pages": out["documents_with_pages"] + len(out["documents_gone"]),
        "pages unchanged (their check stands)": out["pages_unchanged"],
        "pages changed (check again)": out["pages_changed"],
        "pages no longer in their document": out["pages_gone"],
        "documents no longer in the new copy": len(out["documents_gone"]),
        "approvals kept": len(out["approvals_kept"]),
        "approvals lapsing": len(out["approvals_lapsing"]),
        "details whose work is gone": len(out["details_orphaned"]),
    }
    return out


# Every column of the review database that holds a document or work key, and the keys held inside JSON:
# the twelve tables of design 3.1, and those since. A table or key added to workbench.store that holds an id belongs here.
KEY_COLUMNS = {
    "structure_command": (structure_command, ("act_id",)),
    "structure_followup": (structure_followup, ("act_id",)),
    "structure_hold_intent": (structure_hold_intent, ("act_id",)),
    "structure_revision": (structure_revision, ("act_id",)),
    "page_revision": (page_revision, ("act_id",)),
    "detail_revision": (detail_revision, ("act_id",)),
    "component_detail_revision": (component_detail_revision, ("act_id",)),
    "approval": (approval, ("act_id",)),
    "source_manifest": (source_manifest, ("act_id",)),
    "legal_event_revision": (legal_event_revision, ("work", "act_id")),
    "inclusion_decision": (inclusion_decision, ("work", "document_id")),
    # Its target is a law's work for a match, and another name for a join, which no collection holds.
    "law_link_revision": (law_link_revision, ("act_id",)),
    "instruction_revision": (instruction_revision, ("work", "act_id", "target_work")),
    "citation_revision": (citation_revision, ("work", "act_id")),
    "finding_revision": (finding_revision, ("work", "act_id")),
    "dated_review_revision": (dated_review_revision, ("work", "act_id")),
    "component_mapping_revision": (component_mapping_revision, ("work", "act_id")),
    "coverage_revision": (coverage_revision, ("work", "act_id")),
    "proposition_revision": (proposition_revision, ("work", "act_id")),
    "assessment_revision": (assessment_revision, ("work", "act_id")),
    "audit_event": (audit, ("act_id",)),
    "work_claim": (work_claim, ("work_id",)),
    "work_release": (work_release, ("work_id",)),
    "review_audit": (review_audit, ("work_id", "act_id")),
    "publication_status": (publication_status, ("document_id", "work")),
    "warning_look": (warning_look, ("act_id",)),
    "work_status_revision": (work_status_revision, ("work", "act_id")),
    # A court's ID is held here too, and is in no collection: the gate counts only what the current copy holds.
    "identity_revision": (identity_revision, ("one", "other")),
}
# Tables that hold document keys only as a copy, made again from what they copy: a switch changes them by design,
# and the inventory guards its own removals (workbench.inventory, AR23). Never read here.
MIRRORS = {
    "inventory_document": "the verified inventory: the manifests' documents, by generation",
    "kept_summary": "each worked-on document's summary, from its review (workbench.kept_summaries)",
}
KEYS_IN_JSON = {
    "legal_event_revision": (legal_event_revision, "event", ("affected_work", "asserting_work")),
    "citation_revision": (citation_revision, "citation", ("cited_work",)),
}


def held_keys(store) -> dict[str, set[str]]:
    """Every document or work key each review table holds, by "table.column" (JSON keys as
    "table.column.key")."""
    out: dict[str, set[str]] = {}
    with store.engine.connect() as db:
        for name, (table, columns) in KEY_COLUMNS.items():
            for column in columns:
                rows = db.execute(select(table.c[column]).distinct())
                out[f"{name}.{column}"] = {row[0] for row in rows if row[0]}
        for name, (table, column, keys) in KEYS_IN_JSON.items():
            found: dict[str, set[str]] = {key: set() for key in keys}
            for (value,) in db.execute(select(table.c[column])):
                value = json.loads(value) if isinstance(value, str) else value or {}
                for key in keys:
                    if isinstance(value, dict) and value.get(key):
                        found[key].add(str(value[key]))
            for key in keys:
                out[f"{name}.{column}.{key}"] = found[key]
    return out


def known(library: content.Library) -> set[str]:
    """The document ids and work ids a library holds."""
    documents = library.documents()
    return {d["id"] for d in documents} | {d["work"] for d in documents if d.get("work")}


def _approval_problems(store, current, new, review: Review, act_id: str) -> list[str]:
    """Why the new copy would not cover a standing approval, or nothing."""
    if not new.has(act_id):
        return ["the document is not in the new copy"]
    problems = []
    if current.has(act_id):
        before, after = current.provenance(act_id), new.provenance(act_id)
        if before.get("sha256") and before.get("sha256") != after.get("sha256"):
            problems.append("its original file changed")
        if (current.listed(act_id).get("pages") or None) != (new.listed(act_id).get("pages") or None):
            problems.append("its page span changed")
    state = review.state(new.act(act_id), text=True)
    if not state.get("approved"):
        problems.append("its text or details changed")
    head = (store.approvals(act_id) or [{}])[0]
    if head.get("text_sha256"):
        built = state["text"]
        if (head.get("text_sha256"), head.get("structure_sha256")) != (
            built.text_sha256,
            built.structure_sha256,
        ):
            problems.append("the text or structure publishing would build differs from what it approved")
    return problems


def events_losing_provisions(store, current: content.Library, new: content.Library) -> list[tuple]:
    """Reviewed legal events and changes (Phase 2B) whose provisions are in the affected law's text in the
    current copy and not in the new one: publishing would hold them back after the switch (EDT-04), so the
    switch is stopped first. (event id, document, the provisions gone) for each."""
    from workbench import publication
    from workbench.editorial import NOT_PROVISIONS

    heads: dict[str, dict] = {}
    for row in store.legal_event_revisions():
        if row["event_id"] not in heads or row["revision"] > heads[row["event_id"]]["revision"]:
            heads[row["event_id"]] = row
    heads = law_links.apply(heads, law_links.heads(store.law_link_revisions()))
    by_work: dict[str, list[str]] = {}
    for listed in new.documents():
        by_work.setdefault(listed.get("work") or listed["id"], []).append(listed["id"])
    texts: dict[tuple[int, str], set[str]] = {}

    def provisions(library, act_id) -> set[str]:
        key = (id(library), act_id)
        if key not in texts:
            try:
                act = library.act(act_id)
                text = publication.build(
                    publication.as_confirmed(act, store),
                    content.final_pages(library.reading(act_id), store.latest_pages(act_id)),
                )
                texts[key] = {n.locator for n in text.structure.nodes if n.kind not in NOT_PROVISIONS}
            except Exception:  # noqa: BLE001 - a text that cannot be built here is the approvals' check
                texts[key] = set()
        return texts[key]

    found = []
    for event_id, head in sorted(heads.items()):
        if head["status"] != "reviewed":
            continue
        event = head["event"]
        named = list(event.get("locators") or [])
        if ((event.get("change") or {}).get("effect")) == "inserted":
            named.append(event["change"].get("insert_after"))
        named = [x for x in named if x]
        if not named:
            continue
        documents = by_work.get(event.get("affected_work") or head["work"], [])
        for act_id in documents:
            if not current.has(act_id):
                continue
            before, after = provisions(current, act_id), provisions(new, act_id)
            gone = [x for x in named if x in before and x not in after]
            if gone:
                found.append((event_id, act_id, gone))
                break
    return found


def gate(store, current: content.Library, new: content.Library, profiles, allow=()) -> dict:
    """The check before a switch (design 4.4): what the new copy would harm, by id, and whether that
    blocks. Only harm this switch would do blocks: a key, a page check or an approval that stands in the
    current copy and would not in the new one. What is already lost, stale or out of date in the current
    copy is listed apart ("already"), for the owner, and blocks nothing: it is the same before and after
    (measured 2026-12-05 on staging: the live collections reported against themselves named 4 documents
    gone, 18 checked pages changed or missing and 11 approvals no longer covering their text)."""
    allowed = set(allow)
    blocking: list[dict] = []
    already: list[dict] = []

    def block(kind: str, key: str, why: str, **more) -> None:
        blocking.append({"kind": kind, "id": key, "why": why, "allowed": key in allowed, **more})

    def note(kind: str, key: str, why: str, **more) -> None:
        already.append({"kind": kind, "id": key, "why": why, **more})

    before, after = known(current), known(new)
    for column, keys in sorted(held_keys(store).items()):
        for key in sorted(keys & before - after):
            block("key_lost", key, f"held in {column}, in the current copy, not in the new one")
    carried = carry_unchanged(store, current, new)
    after_switch = Review(store, new, profiles)
    moving = carry_moved(store, current, new, stands_approved=lambda a: after_switch.approved(new.act(a)))
    moving_from: dict[str, list[dict]] = {}
    for kind, rows in moving.items():
        for row in rows:
            moving_from.setdefault(row["from"], []).append({**row, "carry": kind})
    for kind, why in (
        ("text_changed", "a checked page's text changed"),
        ("new_flags", "a checked page gained a medium or high flag"),
    ):
        for act_id, pages in sorted(carried[kind].items()):
            block("page_" + kind, act_id, why, pages=pages)
    for act_id, pages in sorted(carried["not_as_checked"].items()):
        note(
            "page_stale", act_id, "checked on a reading the current copy already no longer shows", pages=pages
        )
    reviews = {"current": Review(store, current, profiles), "new": Review(store, new, profiles)}
    for act_id in sorted(reviewed(store)["approvals"]):
        head = (store.approvals(act_id) or [{}])[0]
        if head.get("decision") != "approved" or not current.has(act_id):
            continue  # revoked, or not in the current copy (a key lost earlier)
        if not reviews["current"].state(current.act(act_id)).get("approved"):
            note("approval", act_id, "its approval already does not cover the current copy")
            continue
        for why in _approval_problems(store, current, new, reviews["new"], act_id):
            block("approval", act_id, why)
    for act_id in sorted(reviewed(store)["pages"]):
        if not (new.has(act_id) and current.has(act_id)):
            continue
        checked = set(store.latest_pages(act_id))
        there = {p["page"] for p in current.reading(act_id)["pages"]}
        missing = checked - {p["page"] for p in new.reading(act_id)["pages"]}
        if missing & there:
            block(
                "page_gone",
                act_id,
                "checked pages would no longer be in the document",
                pages=sorted(missing & there),
                moves_to={row["page"]: row.get("to") for row in moving_from.get(act_id, [])},
            )
        if missing - there:
            note(
                "page_gone",
                act_id,
                "checked pages already not in the current copy",
                pages=sorted(missing - there),
            )
    for event_id, act_id, gone in events_losing_provisions(store, current, new):
        block("event_provision_gone", event_id, "a reviewed legal event or change names provisions the new "
              "copy's text would no longer have", act_id=act_id, provisions=gone)  # fmt: skip
    refused = [row for row in blocking if not row["allowed"]]
    return {
        "passes": not refused,
        "blocking": blocking,
        "already": already,
        "carried_after_switch": {k: v for k, v in carried["carried"].items()},
        "moved_after_switch": moving,
        "summary": {
            "blocking": len(refused),
            "allowed by id": len(blocking) - len(refused),
            "already so in the current copy (not blocking)": len(already),
            "pages carried after the switch (flags only)": sum(map(len, carried["carried"].values())),
            "checked pages moving to another document, carried after the switch (they read the same)": len(
                moving["carried"]
            ),
            "checked pages moving to another document, to check again there": sum(
                len(rows) for kind, rows in moving.items() if kind != "carried"
            ),
        },
    }


def snapshot_manifests(library: content.Library, store=None, at: datetime | None = None) -> list[str]:
    """Each of a library's collections' manifests, copied to work/<country>/manifests/<when>-<folder>.json
    in its bucket, before the switch away from it (design 4.2). Returns the names written."""
    from ingestion import corpus_store

    stamp = (at or datetime.now(UTC)).strftime("%Y-%m-%dT%H%M%SZ")
    written = []
    for manifest, _staging in library.collections:
        remote = manifest.get("_remote")
        if not remote:
            continue
        bucket = store or corpus_store.open_store(remote["bucket"])
        prefix = remote["prefix"].strip("/")
        folder, _, country = prefix.rpartition("/")
        name = f"work/{country}/manifests/{stamp}-{folder or 'collections'}.json"
        bucket.put(name, bucket.get(f"{prefix}/manifest.json"), "application/json", replace=False)
        written.append(name)
    return written


def libraries(places: str) -> tuple[content.Library, content.Library]:
    """The library as configured now, and one over the new copy's places."""
    current = content.Library()
    saved = os.environ.get("ALVARY_REVIEW_COLLECTIONS")
    os.environ["ALVARY_REVIEW_COLLECTIONS"] = places
    try:
        return current, content.Library()
    finally:
        if saved is None:
            os.environ.pop("ALVARY_REVIEW_COLLECTIONS", None)
        else:
            os.environ["ALVARY_REVIEW_COLLECTIONS"] = saved


def carry_unchanged(store, previous: content.Library, library: content.Library, apply: bool = False) -> dict:
    """Page checks kept where a newly prepared copy changed only a page's flags (owner, 2026-11-01: the
    comparison of readings stopped flagging words both readings have elsewhere on the page, and 89
    checked Nigerian pages whose text had not changed were to be checked again). A check is kept where
    it was made on the page as the previous copy reads it, the page's text reads exactly the same now,
    and none of its medium or high flags is new; its resolutions are kept for the flags it still has.
    Nothing is written unless `apply`. Returns the pages, by document, carried and held (text changed,
    a medium or high flag new, or checked on a reading older than the previous copy's)."""
    out: dict = {"carried": {}, "text_changed": {}, "new_flags": {}, "not_as_checked": {}}
    for act_id in sorted(reviewed(store)["pages"]):
        if not library.has(act_id) or not previous.has(act_id):
            continue  # a document gone or renamed: impact names it, carry moves its checks
        now = {page["page"]: page for page in library.reading(act_id)["pages"]}
        then = {page["page"]: page for page in previous.reading(act_id)["pages"]}
        for number, revision in sorted(store.latest_pages(act_id).items()):
            page, before = now.get(number), then.get(number)
            if page is None or content.reading_sha256(page) == revision["reading_sha256"]:
                continue  # no longer in the document, or its check stands
            flags = content.page_flags(page)
            if before is None or content.reading_sha256(before) != revision["reading_sha256"]:
                kind = "not_as_checked"
            elif content.canonical_json(page["nodes"]) != content.canonical_json(before["nodes"]):
                kind = "text_changed"
            else:
                had = {flag["id"] for flag in content.page_flags(before)}
                serious = [f for f in flags if f["severity"] in ("medium", "high") and f["id"] not in had]
                kind = "new_flags" if serious else "carried"
            out[kind].setdefault(act_id, []).append(number)
            if kind == "carried" and apply:
                kept = {flag["id"] for flag in flags}
                note = f"Carried over: page {number} reads the same; only its flags changed."
                store.save_page(
                    act_id,
                    number,
                    revision["revision"],
                    revision["author"],
                    reading_sha256=content.reading_sha256(page),
                    units=revision["units"],
                    status=revision["status"],
                    resolutions={k: v for k, v in revision["resolutions"].items() if k in kept},
                    comment=" ".join(filter(None, [note, revision.get("comment")])),
                )
    return out


def carry_moved(
    store,
    previous: content.Library,
    library: content.Library,
    apply: bool = False,
    stands_approved=None,
) -> dict:
    """Page checks carried to the document a page moved into (owner, 2026-12-06: the Rwanda switch moved
    each annex's own signature page from its law into the annex, and 136 annexes, their pages checked in
    the law, could not be approved again). A checked page that the previous copy has in a document and
    the new copy does not is looked for in the new copy's other documents of the same source file and
    language whose page span holds it. Its check is carried only where exactly one such document holds the
    page, it is not already checked there, and the page reads exactly as it did when it was checked; the
    check keeps its reviewer and says where it came from. Anything else is listed, never carried: a page
    that reads otherwise ("changed"), one found in no document or in more than one, one already checked.
    Nothing is written unless `apply`. Every switch runs it: what it would carry is in the gate's report.

    `stands_approved` (by id: an approval that still covers the document) keeps a carry out of a document
    that stands approved, as the guard keeps agents out: a carried check brings its reviewer's words, which
    could change an approved text and lapse it. Such pages are listed ("approved_there"), never written."""
    out: dict = {
        "carried": [],
        "changed": [],
        "already_checked": [],
        "approved_there": [],
        "no_home": [],
        "ambiguous": [],
    }
    homes: dict[tuple, list[dict]] = {}
    for document in library.documents():
        homes.setdefault((document.get("url"), document.get("language")), []).append(document)
    for act_id in sorted(reviewed(store)["pages"]):
        if not (library.has(act_id) and previous.has(act_id)):
            continue  # a document gone or renamed: impact names it, carry moves its checks
        latest = store.latest_pages(act_id)
        then = {page["page"] for page in previous.reading(act_id)["pages"]}
        now = {page["page"] for page in library.reading(act_id)["pages"]}
        moved = sorted((set(latest) & then) - now)
        if not moved:
            continue
        old = previous.listed(act_id)
        for number in moved:
            revision, row = latest[number], {"from": act_id, "page": number}
            found = []
            for document in homes.get((old.get("url"), old.get("language")), []):
                span = document.get("pages") or []
                if document["id"] == act_id or len(span) != 2 or not span[0] <= number <= span[1]:
                    continue
                page = next(
                    (p for p in library.reading(document["id"])["pages"] if p["page"] == number), None
                )
                if page is not None:
                    found.append((document["id"], page))
            if len(found) != 1:
                out["no_home" if not found else "ambiguous"].append(
                    {**row, "to": [f[0] for f in found] or None}
                )
                continue
            (target, page), row = found[0], {**row, "to": found[0][0]}
            if number in store.latest_pages(target):
                out["already_checked"].append(row)
            elif stands_approved is not None and stands_approved(target):
                out["approved_there"].append(row)
            elif content.reading_sha256(page) != revision["reading_sha256"]:
                out["changed"].append(row)
            else:
                out["carried"].append(row)
                if apply:
                    kept = {flag["id"] for flag in content.page_flags(page)}
                    note = f"Carried over from {act_id}, page {number}, which reads the same here."
                    store.save_page(
                        target,
                        number,
                        0,
                        revision["author"],
                        reading_sha256=revision["reading_sha256"],
                        units=revision["units"],
                        status=revision["status"],
                        resolutions={k: v for k, v in revision["resolutions"].items() if k in kept},
                        comment=" ".join(filter(None, [note, revision.get("comment")])),
                    )
    return out


def carry(store, library: content.Library, old: str, new: str, apply: bool = False) -> dict:
    """A document's page checks carried to the document that holds its pages now, renamed by a corrected
    reading (2026-11-01: RURA's Regulation 001/R/STD-CMR/RURA/018, its number read whole), where a page
    reads exactly as it did when it was checked; a page that reads otherwise is left to check again.
    Nothing is written unless `apply`. Each carried revision keeps its author and says where it came
    from. Returns the pages carried, changed, no longer in the document, and already checked there."""
    pages = {page["page"]: page for page in library.reading(new)["pages"]}
    there = store.latest_pages(new)
    out: dict = {"carried": [], "changed": [], "not_in_document": [], "already_checked": []}
    for number, revision in sorted(store.latest_pages(old).items()):
        page = pages.get(number)
        if page is None:
            out["not_in_document"].append(number)
        elif number in there:
            out["already_checked"].append(number)
        elif content.reading_sha256(page) != revision["reading_sha256"]:
            out["changed"].append(number)
        else:
            out["carried"].append(number)
            if apply:
                note = f"Carried over from {old}, page {number}, which reads the same."
                store.save_page(
                    new,
                    number,
                    0,
                    revision["author"],
                    reading_sha256=revision["reading_sha256"],
                    units=revision["units"],
                    status=revision["status"],
                    resolutions=revision["resolutions"],
                    comment=" ".join(filter(None, [note, revision.get("comment")])),
                )
    return out
