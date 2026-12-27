"""Claimed, private preparation requests and source-specific observations."""

import secrets
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, select

from workbench import structure_inventory
from workbench.store import structure_command, structure_tasks
from workbench.store import structure_followup as log


def version(db, act_id):
    return db.scalar(select(func.max(log.c.revision)).where(log.c.act_id == act_id)) or 0


def outstanding(store, act_id):
    with store.engine.connect() as db:
        return len(structure_tasks(db, act_id))


def tasks(store):
    with store.engine.connect() as db:
        result = {}
        for item in structure_tasks(db):
            count, since = result.get(item["act_id"], (0, item["created_at"]))
            result[item["act_id"]] = (count + 1, min(since, item["created_at"]))
        return result


def history(db, act_id, source_key, structure_key):
    rows = db.execute(select(log).where(log.c.act_id == act_id).order_by(log.c.revision.desc())).mappings()
    closed = set()
    out = []
    for row in rows:
        ev = row["evidence"]
        if row["resolves"]:
            closed.add(row["resolves"])
        out.append(
            {
                "revision": row["revision"],
                "kind": row["kind"],
                "reason": row["reason"],
                "author": row["author"],
                "pages": ev["pages"],
                "marker": ev.get("marker"),
                "resolves": row["resolves"],
                "open": row["kind"] not in ("resolve", "keep_marker") and row["revision"] not in closed,
                "stale": ev["source"] != source_key or ev["structure"] != structure_key,
                "source_stale": ev["source"] != source_key,
            }
        )
    return out


def proposal(action, now, db, act_id, author):
    if not isinstance(action, dict):
        raise HTTPException(422, "Choose a preparation or review action.")
    kind = action.get("kind")
    if kind in ("mixed_language", "mixed_instrument") and set(action) == {"kind", "first", "last"}:
        a, b = action["first"], action["last"]
        pages = {p["page"] for p in now["final"]}
        if (
            type(a) is not int
            or type(b) is not int
            or not (a in pages and b in pages and 0 <= b - a < len(pages))
            or any(i not in pages for i in range(a, b + 1))
        ):
            raise HTTPException(422, "Choose a consecutive range of existing pages.")
        return {"pages": [a, b]}
    if kind in ("keep_marker", "check_marker") and set(action) == {"kind", "index"}:
        index = action["index"]
        if type(index) is not int or not 0 <= index < len(now["printed_markers"]):
            raise HTTPException(422, "Choose one printed marker.")
        marker = structure_inventory.compare([now["printed_markers"][index]], now["text"])[0]
        return {"pages": [marker["page"]] * 2, "marker": marker}
    if kind == "resolve" and set(action) == {"kind", "revision"} and type(action["revision"]) is int:
        prior = next((r for r in structure_tasks(db, act_id) if r["revision"] == action["revision"]), None)
        if not prior:
            raise HTTPException(409, "Reload the open review tasks.")
        if prior["author"] == author:
            raise HTTPException(403, "A different reviewer must check and close this task.")
        return {"pages": prior["evidence"]["pages"], "resolves": prior["revision"]}
    raise HTTPException(422, "Choose one preparation or review action.")


def run(db, store, body, now, act_id, author, source_key, revision, preview, digest):
    action = body["followup"]
    ev = proposal(action, now, db, act_id, author)
    ev.update(source=source_key, structure=now["text"].structure_sha256)
    kind = action["kind"]
    if any(r["kind"] == kind and r["evidence"] == ev for r in structure_tasks(db, act_id)):
        raise HTTPException(409, "This task is already open.")
    reason = body["reason"]
    outcome = digest([body["base"], action, reason, ev])
    if preview:
        command = secrets.token_hex(24)
        db.execute(
            structure_command.insert().values(
                id=command,
                act_id=act_id,
                author=author,
                issued_at=datetime.now(UTC),
                digest=digest([body["base"], {"followup": action}, reason, outcome]),
            )
        )
        return {"command": command, "comparison": outcome, "evidence": ev, "kind": kind}
    if outcome != body.get("comparison"):
        raise HTTPException(409, "The comparison changed. Reload it.")
    db.execute(
        log.insert().values(
            act_id=act_id,
            revision=revision + 1,
            author=author,
            created_at=datetime.now(UTC),
            kind=kind,
            resolves=ev.get("resolves"),
            evidence=ev,
            reason=reason,
            command=body["command"],
        )
    )
    store._audit(
        db, author, "structure_followup", act_id, None, {"revision": revision + 1, "digest": outcome}
    )
    return {
        "followup_revision": revision + 1,
        "replayed": False,
        "open_tasks": len(structure_tasks(db, act_id)),
    }
