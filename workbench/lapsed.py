"""Conclusions that no longer stand as they were approved, and who looks at each again (GRF-11).

A conclusion rests on words, on another decision, on a register, or on two entries as they were compared.
When one of those moves, readers stop being told the conclusion at once and by itself: the catalogue and the
identity findings work that out at every read. What is left is the work, listed here with what moved, the
reviewer it was given to, the day it is due and the last attempt.

The list is a full comparison each time it is read, from what the workbench holds. A notice missed or told
twice changes nothing, and an item leaves the list only when it is reviewed again. A link between two
records is the exception: it is a fact of its own and stays public, so a person says that it still holds.
A dated review stays in use too, on the words it was made on, until another takes its place.
"""

import hashlib
import json
from datetime import UTC, date, datetime

from fastapi import Body, FastAPI, HTTPException, Request
from sqlalchemy import insert, select

from workbench import auth, case_law, dated, identity, law_links
from workbench.editorial import histories
from workbench.entered import Refused, _text
from workbench.store import Conflict, lapsed_followup, now, publication_run
from workbench.store import _aware as aware

JSON_BODY = Body(...)
ENTRY = "One of the two entries has changed since they were compared."
GONE = "One of the two entries is no longer held."
LINK = "No reviewed change is left behind this link between two records."


def dependency(kind: str, item: str, revision, why: str) -> str:
    """What a follow-up is on: this item, as it was approved, and this that moved under it."""
    return hashlib.sha256(json.dumps([kind, item, str(revision), why]).encode()).hexdigest()


def _links(store) -> dict[str, dict]:
    """The links the publishing runs said to look at again, each once, by the latest run that said so, and
    not those that a reviewed change stands behind again."""
    out: dict[str, dict] = {}
    with store.engine.connect() as db:
        runs = db.execute(
            select(publication_run.c.id, publication_run.c.finished_at, publication_run.c.summary).order_by(
                publication_run.c.id
            )
        ).all()

    def named(value):
        if isinstance(value, dict):
            for key, inner in value.items():
                if key == "links_to_recheck":
                    yield from inner or ()
                else:
                    yield from named(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from named(inner)

    for run in runs:
        summary = json.loads(run.summary) if isinstance(run.summary, str) else run.summary
        for link in named(summary):
            out[link["link"]] = {**link, "run": run.id, "since": run.finished_at}
    latest = {i: head for i, (head, *_) in histories(store.legal_event_revisions(), "event_id").items()}
    behind = {
        (head["event"].get("asserting_work"), head["event"].get("affected_work"))
        for head in law_links.apply(latest, law_links.heads(store.law_link_revisions())).values()
        if head["status"] == "reviewed"
    }
    return {item: link for item, link in out.items() if (link["source"], link["target"]) not in behind}


def items(store, library, passages) -> list[dict]:
    """Every conclusion that does not stand as approved, as what is held now says."""
    out = []

    def add(kind: str, item: str, revision, why: str, since, **more) -> None:
        out.append(
            {"dependency": dependency(kind, item, revision, why), "kind": kind, "item": item, "why": why,
             "since": aware(since) if since else None, **more}
        )  # fmt: skip

    for item, seen in (case_law.again(store, passages) | dated.again(store, library)).items():
        add(seen["kind"], item, seen["revision"], seen["why"], seen["since"], work=seen["work"],
            document=seen["document"])  # fmt: skip
    with store.engine.connect() as db:
        every = identity.histories(db)
    merged = identity.merged_into(library)
    for history in every.values():
        found = identity.standing(history)
        if found is None:
            continue
        pair = found["one"], found["other"]
        if merged.get(pair[0]) == pair[1] or merged.get(pair[1]) == pair[0]:
            continue
        now_ = identity.compared(store, library, found["kind"], *pair)
        seen = found["facts_sha256"], history[0]["facts_sha256"] if history[0]["decision"] is None else None
        if now_["facts_sha256"] not in seen or now_["missing"]:  # else it stands, or a new finding is waiting
            add("identity", found["pair_id"], f"{found['revision']}:{now_['facts_sha256']}",
                GONE if now_["missing"] else ENTRY, found["created_at"], pair=[found["kind"], *pair])  # fmt: skip
    for item, link in _links(store).items():
        add("links", item, link["run"], LINK, link["since"], work=link["source"], target=link["target"],
            document=link["source"])  # fmt: skip
    return out


def _followups(store) -> dict[str, list[dict]]:
    """What was done about each, the latest first."""
    out: dict[str, list[dict]] = {}
    with store.engine.connect() as db:
        for row in db.execute(select(lapsed_followup).order_by(lapsed_followup.c.id.desc())).mappings():
            out.setdefault(row["dependency"], []).append({**row, "created_at": aware(row["created_at"])})
    return out


def listed(store, library, passages, today: date) -> dict:
    """What waits, the overdue first and then what nobody has, and what was followed up and is settled."""
    done = _followups(store)
    waiting = []
    for item in items(store, library, passages):
        steps = done.get(item["dependency"], [])
        if any(step["action"] == "settled" for step in steps):
            continue
        given = next((s for s in steps if s["action"] == "assigned"), None)
        tried = next((s for s in steps if s["action"] == "tried"), None)
        document = item.get("document")
        title = library.listed(document).get("title") if document and library.has(document) else None
        waiting.append(
            {
                **item,
                "title": title,
                "reviewer": given and given["reviewer"],
                "due": given and given["due"],
                "overdue": bool(given and given["due"] < today.isoformat()),
                "tried": tried and {k: tried[k] for k in ("note", "author", "created_at")},
                "steps": len(steps),
            }
        )
    waiting.sort(
        key=lambda i: (
            not i["overdue"],
            i["reviewer"] is not None,
            i["due"] or "",
            str(i["since"]),
            i["item"],
        )
    )
    open_now = {i["dependency"] for i in waiting}
    settled = [
        {"what": steps[0]["what"], "by_hand": steps[0]["action"] == "settled", "note": steps[0]["note"],
         "author": steps[0]["author"], "at": steps[0]["created_at"]}
        for key, steps in done.items() if key not in open_now
    ]  # fmt: skip
    return {"items": waiting, "settled": settled[:20]}


def record(store, library, passages, who: dict, key: str, body: dict, today: date) -> dict:
    """One step on one item: given to a reviewer, tried, or, for a link, said to hold still."""
    item = next((i for i in listed(store, library, passages, today)["items"] if i["dependency"] == key), None)
    if item is None:
        raise Refused(
            404, "This is no longer waiting: it was reviewed again, or what it rests on moved again"
        )
    if body.get("steps") != item["steps"]:
        raise Conflict("Someone has acted on this since you opened the list: read it again")
    action, reviewer, due = body.get("action"), None, None
    note = _text(body.get("note"), 2000, "The note") or ""
    if action == "assigned":
        reviewer = str(body.get("reviewer") or "").strip().lower()
        person = store.operator(reviewer)
        if (
            not person
            or not person.get("active", True)
            or person.get("agent")
            or not ({"reviewer", "approver"} & set(person["roles"]))
        ):
            raise Refused(422, "Choose a person who reviews")
        try:
            due = date.fromisoformat(str(body.get("due") or "")).isoformat()
        except ValueError:
            raise Refused(422, "Give the day it is due") from None
        if due < today.isoformat():
            raise Refused(422, "The day it is due has passed")
    elif action == "tried":
        if not note:
            raise Refused(422, "Say what was tried and what is in the way")
    elif action == "settled":
        if item["kind"] != "links":
            raise Refused(422, "This is settled by reviewing it again")
        if "approver" not in who["operator"]["roles"] or who["operator"].get("agent"):
            raise Refused(403, "An approver says whether a link still holds")
        if not note:
            raise Refused(422, "Say what shows that the link still holds")
    else:
        raise Refused(422, "action must be assigned, tried or settled")
    what = {k: item.get(k) for k in ("kind", "item", "why", "work", "document", "title", "pair", "target")}
    with store.engine.begin() as db:
        db.execute(
            insert(lapsed_followup).values(
                dependency=key, sequence=item["steps"] + 1, action=action, reviewer=reviewer, due=due,
                note=note, what=what, author=who["email"], created_at=now(),
            )
        )  # fmt: skip
        store._audit(db, who["email"], f"lapsed_{action}", item.get("document"), None,
                     {"kind": item["kind"], "item": item["item"], "reviewer": reviewer, "due": due})  # fmt: skip
    return {"dependency": key, "action": action}


def install(app: FastAPI, store, library, passages) -> None:
    @app.get("/api/lapsed")
    def lapsed_list(request: Request):
        who = auth.current(request, store)
        found = listed(store, library, passages, datetime.now(UTC).date())
        roles = who["operator"]["roles"]
        people = [
            {"email": p["email"], "name": p["name"]}
            for p in store.operators()
            if p["active"] and not p.get("agent") and {"reviewer", "approver"} & set(p["roles"])
        ]
        said = {i["reviewer"] for i in found["items"]} | {s["author"] for s in found["settled"]}
        return {
            **found,
            "reviewers": people,
            "names_of": store.names(said | {i["tried"]["author"] for i in found["items"] if i["tried"]}),
            "may": {
                "act": bool({"reviewer", "approver"} & set(roles)),
                "settle": "approver" in roles and not who["operator"].get("agent"),
                "email": who["email"],
            },
        }

    @app.post("/api/lapsed/{key}")
    def lapsed_record(request: Request, key: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True)
        if not {"reviewer", "approver"} & set(who["operator"]["roles"]):
            raise HTTPException(403, "Only a reviewer or an approver may do this")
        try:
            return record(store, library, passages, who, key, body, datetime.now(UTC).date())
        except Refused as error:
            raise HTTPException(error.code, str(error)) from error
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
