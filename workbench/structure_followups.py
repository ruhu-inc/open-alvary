"""Claimed, private preparation requests and source-specific observations."""

import secrets
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, select

from workbench import structure_inventory
from workbench.store import structure_command, structure_tasks
from workbench.store import structure_followup as log

MOST = 1000  # printed markers one reason may answer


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


def history(db, act_id, source_key, structure_key, file):
    """Every request and reason, newest first. `source_key` moves with any save of the document; `file` is
    the original the pages were read from. A decision about a printed number is about the words it stands in
    (each marker's `passage`) on that file, so a save elsewhere in the document does not undo it."""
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
                "markers": ev.get("markers") or [],
                "resolves": row["resolves"],
                "open": row["kind"] not in ("resolve", "keep_marker") and row["revision"] not in closed,
                "stale": ev["source"] != source_key or ev["structure"] != structure_key,
                "source_stale": ev["source"] != source_key,
                "file_changed": ev.get("file") != file,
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
    if kind in ("keep_marker", "check_marker") and set(action) == {"kind", "indexes"}:
        indexes, printed = action["indexes"], now["printed_markers"]
        if (
            not isinstance(indexes, list)
            or not 0 < len(indexes) <= MOST
            or any(type(i) is not int or not 0 <= i < len(printed) for i in indexes)
            or len(set(indexes)) != len(indexes)
        ):
            raise HTTPException(422, f"Choose from 1 to {MOST} printed markers.")
        # One reason may answer several; a referral asks a second reviewer about one.
        if kind == "check_marker" and len(indexes) > 1:
            raise HTTPException(422, "Refer one printed marker at a time.")
        found = structure_inventory.compare([printed[i] for i in sorted(indexes)], now["text"])
        pages = [marker["page"] for marker in found]
        return {"pages": [min(pages), max(pages)], "markers": found}
    if kind == "resolve" and set(action) == {"kind", "revision"} and type(action["revision"]) is int:
        prior = next((r for r in structure_tasks(db, act_id) if r["revision"] == action["revision"]), None)
        if not prior:
            raise HTTPException(409, "Reload the open review tasks.")
        if prior["author"] == author:
            raise HTTPException(403, "A different reviewer must check and close this task.")
        return {"pages": prior["evidence"]["pages"], "resolves": prior["revision"]}
    raise HTTPException(422, "Choose one preparation or review action.")


def run(db, store, body, now, act_id, author, source_key, revision, preview, digest, file):
    action = body["followup"]
    ev = proposal(action, now, db, act_id, author)
    ev.update(source=source_key, file=file, structure=now["text"].structure_sha256)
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
