"""The laws named by a change and not held here, and what people decide about them (workbench.law_links):
the list "Waiting for the main law", joining two names, matching a name to a law that has been added, and
undoing a match. A person decides each; a match needs a second account. An agent account decides none."""

from fastapi import Body, FastAPI, HTTPException, Request

from workbench import auth, law_links
from workbench.editorial import histories, provisions_of, text_for
from workbench.inclusion import legal_digest
from workbench.store import Conflict

ACTIONS = {"join": "reviewer", "separate": "reviewer", "match": "reviewer", "undo": "approver"}
JSON_BODY = Body(...)


def waiting(store, known: dict | None = None) -> dict[str, dict]:
    """Every name changes are recorded under, joined names together: {key: {"names", "changes"}}, each
    change with whether it still waits. Rejected changes are left out."""
    known = law_links.heads(store.law_link_revisions()) if known is None else known
    out: dict[str, dict] = {}
    for event_id, (head, *_) in histories(store.legal_event_revisions(), "event_id").items():
        key = law_links.missing_key(head["event"])
        if not key or head["status"] == "rejected":
            continue
        item = out.setdefault(law_links.root(key, known), {"names": {}, "changes": []})
        item["names"].setdefault(key, head["event"]["change"]["affected_citation"])
        item["changes"].append(
            {
                "event_id": event_id,
                "head": head,
                "waiting": law_links.resolved(event_id, head["event"], known) is head["event"],
            }
        )
    return out


def install(app: FastAPI, store, library, review) -> None:
    def title_of(act_id: str | None) -> str | None:
        return library.listed(act_id).get("title") or act_id if act_id and library.has(act_id) else None

    def decided(row: dict | None) -> dict | None:
        return row and {
            "target": row["target"],
            "document": row["act_id"],
            "title": title_of(row["act_id"]) or row["target"],
            "sections": row["sections"],
            "author": row["author"],
            "at": row["created_at"].isoformat(),
            "comment": row["comment"],
        }

    def shown(change: dict, live: dict | None) -> dict:
        head, event = change["head"], change["head"]["event"]
        said = event["change"]
        return {
            "event_id": change["event_id"],
            "status": head["status"],
            "waiting": change["waiting"],
            "document": head["act_id"],
            "recorded_on": title_of(head["act_id"]) or head["work"],
            "effect": said["effect"],
            "section": said.get("affected_provision") or "the whole law",
            "inserted": said.get("inserted") or [],
            "asserting": ", ".join(
                x for x in (said.get("asserting_citation") or event.get("asserting_work"),
                            said.get("asserting_provision")) if x
            ),
            "date_from": event.get("date_from"),
            "put_in_by": said.get("put_in_by"),
            "place": ((live or {}).get("sections") or {}).get(change["event_id"]),
        }  # fmt: skip

    def same_named(key: str, names) -> list[dict]:
        """Documents here whose title is the name, chapter and year aside: to look at, never a match."""
        jurisdiction = key.split(":", 1)[0]
        bases = {law_links.base(n) for n in names} - {""}
        return [
            {"id": d["id"], "title": d.get("title") or d["id"]}
            for d in library.documents()
            if (d.get("jurisdiction") or "").lower() == jurisdiction
            and law_links.base(d.get("title") or "") in bases
        ][:10]

    @app.get("/api/law-links")
    def law_list(request: Request, document: str = ""):
        """The names changes wait under, most changes first; those a document's own changes use, if given."""
        auth.current(request, store)
        known = law_links.heads(store.law_link_revisions())
        out, people = [], set()
        for key, item in waiting(store, known).items():
            if document and not any(c["head"]["act_id"] == document for c in item["changes"]):
                continue
            state = known.get(key) or {"revision": 0, "live": None, "pending": None, "history": []}
            count = sum(c["waiting"] for c in item["changes"])
            history = [
                {k: r[k] for k in ("action", "status", "target", "author", "comment", "revision")}
                | {"at": r["created_at"].isoformat()}
                for r in state["history"]
            ]
            people |= {r["author"] for r in history}
            out.append(
                {
                    "key": key,
                    "jurisdiction": key.split(":", 1)[0],
                    "revision": state["revision"],
                    "name": item["names"].get(key) or next(iter(item["names"].values())),
                    "names": [
                        {"key": k, "name": n, "revision": (known.get(k) or {}).get("revision", 0)}
                        for k, n in item["names"].items()
                    ],
                    "waiting": count,
                    "changes": [shown(c, state["live"]) for c in item["changes"]],
                    "live": decided(state["live"]),
                    "pending": decided(state["pending"]),
                    "history": history,
                    "same_named": same_named(key, item["names"].values()) if count else [],
                }
            )
        return {
            "laws": sorted(out, key=lambda x: (-x["waiting"], x["name"])),
            "names": store.names(people),
        }

    def group_of(key: str, known: dict) -> tuple[str, dict]:
        key = law_links.root(key, known)
        item = waiting(store, known).get(key)
        if not item:
            raise HTTPException(404, "No change waits under that name")
        return key, item

    def target_of(act_id: str, key: str, item: dict) -> tuple[dict, str]:
        try:
            act = library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error
        if (act.get("jurisdiction") or "").lower() != key.split(":", 1)[0]:
            raise HTTPException(422, "That document is another country's law")
        work = review.details_key(act)
        for change in item["changes"]:
            event = change["head"]["event"]
            makers = {change["head"]["work"], event.get("asserting_work"),
                      (event["change"].get("put_in_by") or {}).get("work")}  # fmt: skip
            if work in makers:
                raise HTTPException(
                    422, "That document is one of the Acts that make these changes, not the law"
                )
        return act, work

    @app.get("/api/law-links/places")
    def suggested_places(request: Request, key: str, document: str):
        """Each change's section as cited, and where it is in a document's text, for a person to check."""
        auth.current(request, store)
        key, item = group_of(key, law_links.heads(store.law_link_revisions()))
        act, work = target_of(document, key, item)
        provisions = provisions_of(text_for(store, library, act))
        found = law_links.places(provisions)
        return {
            "document": document,
            "work": work,
            "title": act.get("title") or document,
            "provisions": provisions,
            "places": {
                c["event_id"]: found.get(
                    law_links.cited(c["head"]["event"]["change"].get("affected_provision") or "")
                )
                for c in item["changes"]
            },
        }

    def placed(item: dict, sections, provisions: list[dict]) -> dict:
        """Each change's place in the law's text, checked: every change has one."""
        if not isinstance(sections, dict):
            raise HTTPException(422, "Say where each change is in the law's text")
        held = {p["locator"] for p in provisions}
        out = {}
        for change in item["changes"]:
            event_id, event = change["event_id"], change["head"]["event"]
            said = event["change"]
            name = said.get("affected_provision") or "the whole law"
            given = sections.get(event_id)
            if not isinstance(given, dict):
                raise HTTPException(422, f"Check where {name} is in the law's text")
            locator = str(given.get("locator") or "").strip() or None
            place = {"digest": legal_digest(event)}
            if event["scope"] == "whole" and said["effect"] != "inserted":
                out[event_id] = place
                continue
            if locator:
                if locator not in held:
                    raise HTTPException(422, f"No provision {locator} in the law's text, given for {name}")
                place |= (
                    {"insert_after": locator} if said["effect"] == "inserted" else {"locators": [locator]}
                )
            elif given.get("not_in_text"):
                if not said.get("put_in_by") and not put_in_earlier(item, said["affected_provision"]):
                    raise HTTPException(
                        422,
                        f"{name} is not in the law's text, and no recorded change inserted it: record that "
                        "change first, or name the Act that put it in",
                    )
            else:
                raise HTTPException(422, f"Check where {name} is in the law's text")
            out[event_id] = place
        return out

    def put_in_earlier(item: dict, name: str) -> bool:
        return any(
            law_links.covers(new, name)
            for c in item["changes"]
            for new in c["head"]["event"]["change"].get("inserted") or []
        )

    @app.post("/api/law-links")
    def decide(request: Request, body: dict = JSON_BODY):
        """Join a name to another, take it apart, match it to a law here, confirm or reject the match, or
        undo one. Nothing is matched by its title alone: a person places every change."""
        action, status = body.get("action"), body.get("status") or "proposed"
        if action not in ACTIONS:
            raise HTTPException(422, f"action must be one of {', '.join(ACTIONS)}")
        if status not in ("proposed", "reviewed", "rejected"):
            raise HTTPException(422, "status must be proposed, reviewed or rejected")
        deciding = action == "match" and status != "proposed"
        role = "approver" if deciding else ACTIONS[action]
        who = auth.current(request, store, write=True, role=role)
        if who["operator"].get("agent"):
            raise HTTPException(403, "A person decides which law a name stands for, not an agent account")
        known = law_links.heads(store.law_link_revisions())
        key = str(body.get("key") or "")
        values = {"target": None, "act_id": None, "sections": None, "status": "reviewed"}
        if action in ("join", "separate"):
            names = {k for item in waiting(store, known).values() for k in item["names"]}
            if key not in names:
                raise HTTPException(404, "No change waits under that name")
            state = known.get(key) or {}
            if state.get("live") or state.get("pending"):
                raise HTTPException(409, "This name is matched to a law: undo the match first")
            if action == "join":
                other = str(body.get("target") or "")
                if other not in names or law_links.root(other, known) == law_links.root(key, known):
                    raise HTTPException(422, "Choose another name to join it to")
                if other.split(":", 1)[0] != key.split(":", 1)[0]:
                    raise HTTPException(422, "The two names are from different countries")
                if state.get("joined"):
                    raise HTTPException(409, "This name is joined to another already: take it apart first")
                values["target"] = other
            elif not state.get("joined"):
                raise HTTPException(409, "This name is not joined to another")
        else:
            key, item = group_of(key, known)
            state = known.get(key) or {"live": None, "pending": None}
            pending = state["pending"]
            if action == "undo":
                if not state["live"]:
                    raise HTTPException(409, "This name is not matched to a law")
                values["target"] = state["live"]["target"]
            elif status == "proposed":
                act, work = target_of(str(body.get("document") or ""), key, item)
                provisions = provisions_of(text_for(store, library, act))
                values |= {"target": work, "act_id": act["id"], "status": "proposed",
                           "sections": placed(item, body.get("sections"), provisions)}  # fmt: skip
            else:
                if not pending:
                    raise HTTPException(409, "No match is proposed for this name")
                if status == "reviewed":
                    if pending["author"] == who["email"]:
                        raise HTTPException(
                            403, "A match is confirmed by an account other than the one that proposed it"
                        )
                    act, _ = target_of(pending["act_id"], key, item)
                    now = {c["event_id"]: legal_digest(c["head"]["event"]) for c in item["changes"]}
                    held = {p["locator"] for p in provisions_of(text_for(store, library, act))}
                    places = pending["sections"]
                    if now != {i: p["digest"] for i, p in places.items()} or any(
                        x not in held for p in places.values()
                        for x in [*(p.get("locators") or []), *filter(None, [p.get("insert_after")])]
                    ):  # fmt: skip
                        raise HTTPException(
                            409, "The changes or the law's text are not as they were when this match was "
                            "proposed: propose it again",
                        )  # fmt: skip
                values |= {k: pending[k] for k in ("target", "act_id", "sections")} | {"status": status}
        try:
            revision = store.save_law_link(
                key,
                int(body.get("expected_revision", -1)),
                who["email"],
                action=action,
                comment=str(body.get("comment") or "")[:2000],
                **values,
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        return {"key": key, "revision": revision}
