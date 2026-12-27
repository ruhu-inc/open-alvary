"""The work queue (CPR-06): the work waiting for people, across documents, as tasks.

  review        pages to review whole against the image: under a routing decision those routed
                ``full``, those sampled for the audit (one list with the full ones: the audit is
                reviewed blind, CPR-01), every page after an escalation, and pages marked as needing
                attention or whose reading changed; without the decision, every page not yet checked
  flags         pages whose flags are to be resolved
  events        legal events proposed and waiting for an approver's review (CPR-02)
  instructions  amendment instructions waiting for an editor's review, or a second editor's (CPR-03)
  citations     a judgment's citations proposed and waiting for an approver to confirm or reject them
  propositions  what a judgment decided, and its weight in a court: proposed, or to be assessed again
  findings      how one judgment treats another: proposed, or to be assessed again (EDT-07)
  dated         wording by date: reviews, mappings and coverage statements proposed (M9b)

A task is one document's work of one kind and priority: pages with an open high flag first, then
pages to review whole, then flags to resolve, then proposals. Work in documents already started comes
before documents nobody has opened; within it, the longest waiting first. Documents nobody has opened
come by importance (IMPORTANCE), so the first texts published are the most needed: the constitution,
organic laws, laws, then orders and the rest; within a kind, those in force before those of unknown
currency and the repealed last, the newest first, and a work's language versions together. A task waits from its
pages' latest revisions (a page never saved: from when its document's review began) or its proposals'.
"""

from datetime import UTC, datetime

from workbench.editorial import histories
from workbench.review import to_do

PRIORITIES = ("high", "full", "flags", "proposal")
# The order of documents nobody has opened, by their kind (owner, 2026-10-21): any kind not listed
# comes after these.
IMPORTANCE = (
    ("constitution", "constitutional_amendment"),
    ("organic_law",),
    ("law", "act", "decree_law", "code"),
    ("presidential_order", "prime_ministers_order"),
    ("ministerial_order", "regulations", "instructions", "practice_direction"),
    ("ordinance", "decree", "royal_decree"),
    ("treaty", "convention", "protocol", "charter", "agreement"),
)
CURRENCY = {"in_force": 0, "unknown": 1, "repealed": 2}
WAITING = {  # the statuses a proposal waits in, and for what
    "events": ("event_id", {"proposed": "review"}),
    "instructions": ("instruction_id", {"proposed": "review", "reviewed": "second_review"}),
    "citations": ("citation_id", {"proposed": "review"}),
}
# Legal reviews: what the store holds of each kind, by the queue's name for it.
LEGAL = {
    "propositions": (("proposition_revisions", "proposition_id"), ("assessment_revisions", "assessment_id")),
    "findings": (("finding_revisions", "finding_id"),),
    "dated": (
        ("dated_review_revisions", "dated_review_id"),
        ("component_mapping_revisions", "mapping_id"),
        ("coverage_revisions", "coverage_id"),
    ),
}
KINDS = ("review", "details", "flags", *WAITING, *LEGAL)


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)  # SQLite keeps no time zone


def task(document: dict, kind: str, priority: str, count: int, since, **values) -> dict:
    return {
        "id": document["id"],
        "title": document["title"],
        "kind": kind,
        "priority": priority,
        "count": count,
        "since": since,
        "started": True,
        "pages": None,
        "step": None,
        **values,
    }


def page_tasks(
    document: dict, readiness: dict, latest: dict[int, dict], began: datetime | None
) -> list[dict]:
    """One document's pages still to do (workbench.review.to_do), a task per kind and priority; for one
    whose text is held, its details to confirm."""
    if readiness.get("text_held"):
        return [] if readiness["details"]["confirmed"] else [task(document, "details", "full", 1, began)]
    high = {flag["page"] for flag in readiness["open_high_flags"]}
    groups: dict[tuple[str, str], list[int]] = {}
    for page, kind in sorted(to_do(readiness).items()):
        priority = "high" if page in high else "full" if kind == "review" else "flags"
        groups.setdefault((kind, priority), []).append(page)
    tasks = []
    for (kind, priority), pages in sorted(groups.items(), key=lambda g: PRIORITIES.index(g[0][1])):
        times = [aware(t) for t in (latest[p]["created_at"] if p in latest else began for p in pages) if t]
        tasks.append(task(document, kind, priority, len(pages), min(times, default=None), pages=pages))
    return tasks


def importance(document: dict) -> tuple:
    """Where a document nobody has opened comes: its kind's rank, its currency (in force, unknown,
    repealed), the newest first, then its work, so a work's language versions come together."""
    kind = str(document.get("type") or document.get("document_type") or "").casefold()
    rank = next((n for n, kinds in enumerate(IMPORTANCE) if kind in kinds), len(IMPORTANCE))
    currency = document.get("currency")
    status = currency.get("status") if isinstance(currency, dict) else currency
    year = document.get("year")
    newest = -int(year) if isinstance(year, int) or str(year or "").isdigit() else 0
    return rank, CURRENCY.get(status, 1), newest, str(document.get("work") or document["id"]), document["id"]


def not_started(document: dict) -> dict:
    """A document nobody has opened, from its manifest entry alone (a corpus collection lists tens of
    thousands; their readings are not opened): its pages, and where it comes by importance; of two
    alike, first the one whose reading has high flags."""
    if document.get("text_held"):  # its details only: its text is held
        return task(document, "details", "full", 1, None, started=False, importance=importance(document))
    priority = "high" if (document.get("flag_counts") or {}).get("high") else "full"
    return task(
        document,
        "review",
        priority,
        document["page_count"],
        None,
        started=False,
        importance=importance(document),
    )


def proposal_tasks(events: list[dict], instructions: list[dict], document_of, citations=()) -> list[dict]:
    """Proposals waiting for review: a task per work, kind and step, shown on the document they were last
    saved on (``document_of`` gives its id and title)."""
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for kind, rows in (("events", events), ("instructions", instructions), ("citations", list(citations))):
        key, steps = WAITING[kind]
        for revisions in histories(rows, key).values():
            head = revisions[0]
            if head["status"] in steps:
                groups.setdefault((kind, steps[head["status"]], head["work"]), []).append(head)
    return [
        task(document_of(heads[-1]["act_id"]), kind, "proposal", len(heads),
             min(h["created_at"] for h in heads), step=step)
        for (kind, step, _), heads in groups.items()
    ]  # fmt: skip


def legal_tasks(store, again: dict[str, dict], document_of) -> list[dict]:
    """Legal reviews that wait: a task per work and kind for what is proposed, and another for what was
    approved and no longer stands as it was (``again``, workbench.case_law), with why."""
    groups: dict[tuple[str, str, str], list[tuple[str, datetime, str | None]]] = {}
    for kind, held in LEGAL.items():
        for rows, key in held:
            for revisions in histories(getattr(store, rows)(), key).values():
                head = revisions[0]
                if head["status"] == "proposed":
                    waiting = (head["act_id"], head["created_at"], None)
                    groups.setdefault((kind, "review", head["work"]), []).append(waiting)
    for found in again.values():
        groups.setdefault((found["kind"], "again", found["work"]), []).append(
            (found["document"], found["since"], found["why"])
        )
    return [
        task(document_of(items[-1][0]), kind, "proposal", len(items), min(aware(at) for _, at, _ in items),
             step=step, why=sorted({why for *_, why in items if why}))
        for (kind, step, _), items in groups.items()
    ]  # fmt: skip


def ordered(tasks: list[dict]) -> list[dict]:
    return sorted(
        tasks,
        key=lambda t: (
            not t["started"],
            t.get("importance") or (),  # documents nobody has opened: by importance, before priority
            PRIORITIES.index(t["priority"]),
            t["since"] is None,
            t["since"] or datetime.min,
            t["title"].lower(),
        ),
    )


def shown(found: dict, moment: datetime) -> dict:
    """A task as the queue lists it: since when it waits, and its age in days."""
    since = found["since"]
    age = round((moment - since).total_seconds() / 86400, 2) if since else None
    return {**found, "since": since.isoformat() if since else None, "age_days": age}
