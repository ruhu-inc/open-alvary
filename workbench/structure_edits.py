"""Reviewed boundaries on immutable canonical bytes. Structural operations never edit page units."""

import hashlib
import hmac
import json
import os
import secrets
from copy import copy, deepcopy
from datetime import UTC, datetime
from difflib import SequenceMatcher
from hashlib import sha256

from fastapi import HTTPException, Request
from sqlalchemy import select

from rights import structure_holds
from workbench import (
    auth,
    claims,
    publication,
    structure_changes,
    structure_followups,
    structure_inventory,
    structure_issues,
    structure_words,
)
from workbench.serialize import Issue
from workbench.store import (
    approval,
    command_current,
    lock_review,
    operator,
    publication_status,
    session_authorized,
    structure_command,
    structure_followup,
    structure_hold_intent,
    structure_revision,
    structure_tasks,
)


def digest(data):
    return sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def basis(text, content, details):
    return digest([content, details, text.profile_id, text.rules_id, text.text_sha256, text.structure_sha256])


# What a reviewer's comparison was read from, in the order its parts stand in the base they send back.
SEEN = (
    ("pages", "the pages"),
    ("details", "the Details"),
    ("rules", "the machine reading or its rules"),
    ("structure", "the saved structure"),
    ("tasks", "the review tasks"),
    ("approval", "the approval"),
    ("claim", "your claim"),
)


def seen(parts: dict) -> str:
    """One short digest for each part, so a refusal can name what moved instead of only that something did."""
    return ".".join(digest(parts[name])[:24] for name, _ in SEEN)


def moved(base, current: str) -> list[str]:
    then, now = str(base).split("."), current.split(".")
    if len(then) != len(now):
        return [name for name, _ in SEEN]
    return [name for (name, _), a, b in zip(SEEN, then, now, strict=True) if a != b]


def refuse_moved(base, current: str):
    changed = moved(base, current)
    named = ", ".join(words for name, words in SEEN if name in changed)
    raise HTTPException(
        409, {"message": f"This document changed after you opened it: {named}.", "changed": changed}
    )


def source_state(reading, latest, record, component):
    """No routing assignments, reviewer labels or audit-sample flags in the digest."""
    return {
        "source_sha256": reading.get("input_sha256"),
        "pages": [
            [page["page"], (latest.get(page["page"]) or {}).get("revision", 0)] for page in reading["pages"]
        ],
        "details_revision": (record or {}).get("revision", 0),
        "component_revision": (component or {}).get("revision", 0),
    }


def evidence(base, result, source, prior, change):
    return {
        "source": source,
        "prior_revision": prior,
        "text_sha256": result.text_sha256,
        "rules": result.rules_id,
        "profile": result.profile_id,
        "machine_sha256": base.structure_sha256,
        "result_sha256": result.structure_sha256,
        "nodes": result.structure.canonical(),
        "changes": change["changes"],
        "ranges": structure_changes.partition(result),
    }


def offset_for_selection(value, position):
    # A DOM selection counts UTF-16 code units. Never round a split surrogate,
    # strip leading spaces, or apply a different Unicode normalization.
    if type(position) is not int or position < 0 or position > 2 * len(value):
        raise ValueError("Select a character in the reviewed text.")
    raw = value.encode("utf-16-le")
    if position * 2 > len(raw):
        raise ValueError("The selection is outside the reviewed text.")
    try:
        return len(raw[: position * 2].decode("utf-16-le").encode())
    except UnicodeDecodeError as exc:
        raise ValueError("The selection splits a Unicode character.") from exc


def enabled(act_id):
    """Limit new corrections to named pilot documents. Existing revisions still render."""
    ids = {i.strip() for i in os.getenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS", "").split(",") if i.strip()}
    return act_id in ids or "*" in ids


def impact(before, after):
    if before.serialized.text.encode() != after.serialized.text.encode():
        raise ValueError("A structure edit cannot change the source bytes.")
    source = {node["locator"]: node for node in before.structure.canonical()}
    changed = {node["locator"]: node for node in after.structure.canonical()}
    if len(changed) != len(after.structure.nodes):
        raise ValueError("Two parts share the same locator.")
    delta = sorted(k for k in source.keys() | changed.keys() if source.get(k) != changed.get(k))
    links = sorted(
        {
            node["locator"]
            for node in [*source.values(), *changed.values()]
            if node.get("target") in delta or (node.get("target") and node["locator"] in delta)
        }
    )
    for node in after.structure.nodes:
        if node.target and node.target not in changed and node.target in source:
            raise ValueError("Relink contents before removing a target.")
        if node.parent and not node.parent.start <= node.start < node.end <= node.parent.end:
            raise ValueError("A provision falls outside its parent.")
        if any(a.end > b.start for a, b in zip(node.children, node.children[1:], strict=False)):
            raise ValueError("The change would overlap adjacent provisions.")
    pages = set()
    for key in set(delta) | set(links):
        for node in (source.get(key), changed.get(key)):
            if node and node["page_start"] and node["page_end"]:
                pages.update(range(node["page_start"], node["page_end"] + 1))
    return {
        "affected_pages": sorted(pages),
        "destinations": [
            {
                "entry": key,
                "before": source.get(source.get(key, {}).get("target")),
                "after": changed.get(changed.get(key, {}).get("target")),
            }
            for key in links
        ],
        "word_changes": int(before.text_sha256 != after.text_sha256),
        "changed_parts": delta,
        "affected_links": links,
        "changes": [{"before": source.get(k), "after": changed.get(k)} for k in delta],
    }


def incoming(db, work, changed_parts):
    """Summarise live review references without disclosing a foreign draft or author.

    Test the target on the newest revision, including moves away from this work.
    A replacement with the same count must still invalidate the preview.
    """
    from collections import Counter

    from sqlalchemy import func

    from workbench import law_links
    from workbench.store import (
        citation_revision,
        instruction_revision,
        law_link_revision,
        legal_event_revision,
    )

    changed = set(changed_parts)
    links = db.execute(select(law_link_revision).order_by(law_link_revision.c.id)).mappings()
    known = law_links.heads([dict(row) for row in links])
    counts = Counter()
    bindings = []
    for kind, table, key, targets in (
        (
            "citation",
            citation_revision,
            "citation_id",
            citation_revision.c.citation["cited_work"].as_string() == work,
        ),
        ("instruction", instruction_revision, "instruction_id", instruction_revision.c.target_work == work),
        (
            "legal event",
            legal_event_revision,
            "event_id",
            (legal_event_revision.c.affected_work == work)
            | (
                legal_event_revision.c.affected_work.is_(None)
                & (legal_event_revision.c.event["affected_work"].as_string() == work)
            )
            # A change placed in this text by a match, or to words a section here put into another law.
            | legal_event_revision.c.event_id.in_(law_links.matched_events(work, known))
            | (legal_event_revision.c.event[("change", "put_in_by", "work")].as_string() == work),
        ),
    ):
        identity = table.c[key]
        heads = select(func.max(table.c.id)).group_by(identity)
        query = select(table).where(
            table.c.id.in_(heads), targets, table.c.status.not_in(("withdrawn", "rejected"))
        )
        for row in db.execute(query).mappings():
            if kind == "citation":
                locations = [row["citation"].get("cited_locator")]
            elif kind == "instruction":
                locations = [row["instruction"].get("target")]
            else:
                event = law_links.resolved(row["event_id"], row["event"], known)
                change, locations = event.get("change") or {}, []
                if work in (event.get("affected_work"), row["affected_work"]):
                    locations = [*(event.get("locators") or []), change.get("insert_after")]
                if (change.get("put_in_by") or {}).get("work") == work:
                    locations.append(change["put_in_by"]["locator"])
            for locator in changed.intersection(locations):
                counts[kind, locator] += 1
                bindings.append([kind, locator, row[key], row["revision"]])
    return {
        "incoming": [
            {"kind": kind, "locator": part, "count": n} for (kind, part), n in sorted(counts.items())
        ],
        "reference_digest": digest(sorted(bindings)),
    }


def merge_previous(text, locator):
    """Fold a false split into its preceding peer, preserving complete children."""
    node = structure_changes._lookup(text, locator)
    parent = node.parent
    if not parent or node.kind not in structure_changes.LEVELS or node.order == 0:
        raise ValueError("Choose adjacent provisions at the same level.")
    prior = parent.children[node.order - 1]
    if prior.kind != node.kind or node.opens_at is not None:
        raise ValueError("Check the inline label or the preceding level first.")
    if any(n.target == node.locator for n in text.structure.nodes):
        raise ValueError("Relink contents before removing a target.")
    prior.end, prior.page_end = node.end, node.page_end
    for i in node.leaves:
        if i not in prior.leaves:
            prior.leaves.append(i)
            if i in node.trim:
                prior.trim[i] = node.trim[i]
    for child in node.children:
        structure_changes._attach(prior, child)
    structure_changes._order(prior)
    del parent.children[node.order]
    structure_changes._order(parent)


def split(text, at):
    return structure_changes.start_provision(text, at)


def _offset(base, op):
    if "start_section" in op:
        return op["start_section"]
    return offset_for_selection(base.serialized.text, op["start_character"])


def _boundary_evidence(base, at):
    """Exact source unit plus surrounding UTF-8 bytes, without inferring scan coordinates; and what makes the
    place certain when the page is read again (_found_again): its whole line and the lines beside it, how many
    copies of it the page had and how many of those stood between the very same lines (its twins: F03), the lines
    that said nearly the same (V03), and all of the page before and after it."""
    raw = base.serialized.text.encode()
    leaf = next(leaf for leaf in base.serialized.leaves if leaf.start <= at < leaf.end)
    lines = _printed_lines(base, leaf.page)
    here = max((n for n, (start, _line) in enumerate(lines) if start <= at), default=None)
    place = {
        "page": leaf.page,
        "unit": leaf.unit,
        "byte": at,
        "before": raw[:at].decode()[-120:],
        "unit_line": raw[leaf.start : at].count(b"\n") + 1,
        "after": raw[at : leaf.end].decode()[:120],
    }
    if here is None:
        return place
    start, printed = lines[here]
    beside = _beside(lines, here)
    copies = [n for n, (_at, line) in enumerate(lines) if line == printed]
    return (
        place
        | beside
        | {
            # The whole line: "Section 1" is not "Section 10" (KF-H1-01, -02).
            "printed": printed,
            "into": at - start,  # how far into it the place is, in bytes
            "copies": len(copies),
            "twins": sum(_between_the_same(_beside(lines, n), beside) for n in copies),
            # The same, with the lines that say nearly the same: neighbours tell none of these from another (E07).
            "doubles": sum(
                _between_the_same(_beside(lines, n), beside)
                for n, (_at, line) in enumerate(lines)
                if line == printed or _alike(line, printed)
            ),
            "others": sorted({line for _at, line in lines if _alike(line, printed)}),
        }
    )


def _placed(op):
    return "start_section" in op or "start_character" in op


def places(base, operations):
    """The printed words at each place a correction names, in the order of its changes."""
    return [_boundary_evidence(base, _offset(base, op)) if _placed(op) else None for op in operations]


ALIKE = 0.75  # how much of two lines, after the first word of each, is the same where one may be the other


def _printed_lines(base, page):
    """The lines of a page that have words, in order: (where each begins, its words)."""
    raw, found = base.serialized.text.encode(), []
    for leaf in base.serialized.leaves:
        at = leaf.start
        for line in raw[leaf.start : leaf.end].split(b"\n") if leaf.page == page else ():
            if line.strip():
                found.append((at, line.decode()))
            at += len(line) + 1
    return found


def _beside(lines, n):
    """The lines a line stands between, and all of the page on each side of it ("" where there is none)."""
    earlier, later = [line for _at, line in lines[:n]], [line for _at, line in lines[n + 1 :]]
    whole = [
        hashlib.sha256("\n".join(side).encode()).hexdigest() if side else "" for side in (earlier, later)
    ]
    return {
        "above": earlier[-1] if earlier else "",
        "below": later[0] if later else "",
        "earlier": whole[0],
        "later": whole[1],
    }


def _between_the_same(one, other):
    return (one["above"], one["below"]) == (other["above"], other["below"])


def _alike(line, other):
    """Whether two different lines say nearly the same, whatever number each begins with: one may be the other
    corrected or renumbered, or another provision."""
    one, two = (words.split(None, 1) for words in (line, other))
    if line == other or len(one) < 2 or len(two) < 2:
        return False
    match = SequenceMatcher(None, one[1], two[1], autojunk=False)
    return match.quick_ratio() >= ALIKE and match.ratio() >= ALIKE


KEPT = {"printed", "into", "copies", "twins", "doubles", "others", "above", "below", "earlier", "later"}


def _found_again(base, place):
    """Where the line of a saved place now stands, on its own page, if that is certain; else None, and the
    correction is reported lost. A place is never guessed (C03, D07). It is certain where

    - the line is the only one of its kind, then and now: no copy of it, and none that says nearly the same;
    - or it stands between the very two lines it stood between, itself or corrected, and so do as many as did
      then; where that was more than one, or a line that says nearly the same stood or stands between two such
      lines too, all of the page before it or after it is as it was (E07: a new date, and the old one quoted);
    - or no copy of it is gone, and all of the page before this one or after it is as it was.
    """
    if not KEPT <= place.keys():  # kept by an earlier form of this record, which does not tell copies apart
        return None
    lines, printed = _printed_lines(base, place["page"]), place["printed"]
    copies = [n for n, (_at, line) in enumerate(lines) if line == printed]
    alike = [n for n, (_at, line) in enumerate(lines) if _alike(line, printed)]
    beside = {n: _beside(lines, n) for n in (*copies, *alike)}

    def as_it_was(n):
        return any(place[side] and beside[n][side] == place[side] for side in ("earlier", "later"))

    def at(n):
        return lines[n][0] + place["into"]

    if len(copies) == place["copies"] == 1 and not alike and not place["others"]:
        return at(copies[0])
    # A line that says nearly the same is this one corrected only where a copy of this one is gone, the number is
    # the same, and it did not stand there already.
    corrected = [
        n
        for n in alike
        if len(copies) < place["copies"]
        and not place["into"]
        and lines[n][1].split(None, 1)[0] == printed.split(None, 1)[0]
        and lines[n][1] not in place["others"]
    ]
    between = [n for n in (*copies, *corrected) if _between_the_same(beside[n], place)]
    doubles = sum(_between_the_same(beside[n], place) for n in (*copies, *alike))
    if len(between) == place["twins"] == place["doubles"] == doubles == 1:
        return at(between[0])
    sure = [n for n in between if as_it_was(n)] if len(between) == place["twins"] else []
    if not sure and len(copies) >= place["copies"]:
        sure = [n for n in copies if as_it_was(n)]
    return at(sure[0]) if len(sure) == 1 else None


def carried(base, row):
    """A saved correction on the text as it now stands: its changes, each at the words it was made at, and how
    many had to be left out because those words are gone. It is offered to the reviewer, never applied."""
    operations = row.get("operations") or []
    known = (row.get("evidence") or {}).get("places")
    if not known or len(known) != len(
        operations
    ):  # saved before the words were kept: nothing to find them by
        return [], len(operations)
    text, now, lost = base.serialized.text, [], 0
    for op, place in zip(operations, known, strict=True):
        if place is None:
            now.append(op)
            continue
        at = _found_again(base, place)
        if at is None:
            lost += 1
        elif "start_section" in op:
            now.append(op | {"start_section": at})
        else:
            characters = len(text.encode()[:at].decode().encode("utf-16-le")) // 2
            now.append(op | {"start_character": characters})
    return now, lost


def corrected(base, operations, *, legacy=False):
    if not isinstance(operations, list) or len(operations) > 100:
        raise ValueError("Supply at most 100 changes.")
    text = deepcopy(base)
    for i, op in enumerate(operations, 1):
        try:
            if not isinstance(op, dict):
                raise ValueError("Invalid operation.")
            if set(op) == {"start_section"}:
                structure_changes.start_provision(text, op["start_section"], legacy=legacy)
            elif "start_character" in op and set(op) <= {"start_character", "kind", "numbering_exception"}:
                structure_changes.start_provision(
                    text,
                    _offset(base, op),
                    op.get("kind", "section"),
                    op.get("numbering_exception", False),
                    legacy=legacy,
                )
            elif set(op) == {"move", "parent", "kind"}:
                structure_changes.reparent(text, op["move"], op["parent"], op["kind"])
            elif set(op) == {"scope", "first", "last"}:
                if op["scope"] == "list":
                    structure_changes.mark_list(text, op["first"], op["last"])
                else:
                    structure_changes.mark_scope(text, op["first"], op["last"], op["scope"])
            elif set(op) == {"merge_previous"}:
                merge_previous(text, op["merge_previous"])
            elif set(op) == {"unlink_entry"}:
                entry = next((n for n in text.structure.nodes if n.locator == op["unlink_entry"]), None)
                if entry is None or entry.kind != "contents_entry" or not entry.target:
                    raise ValueError("Choose a linked printed contents entry.")
                entry.target = None
            elif set(op) == {"entry", "target"}:
                by = {n.locator: n for n in text.structure.nodes}
                a, b = op["entry"], op["target"]
                if not isinstance(a, str) or not isinstance(b, str) or a not in by or b not in by:
                    raise ValueError("Both nodes must be in this text.")
                entry, target = by[a], by[b]
                if (
                    entry.kind != "contents_entry"
                    or target.kind != "section"
                    or target.start <= entry.end
                    or not target.label
                    or entry.label.strip(". ") != target.label.strip(". ")
                ):
                    raise ValueError("The contents entry must name that printed section.")
                entry.target = b
            else:
                raise ValueError("Unknown structure operation.")
            if len({n.locator for n in text.structure.nodes}) != len(text.structure.nodes):
                raise ValueError("Two parts share the same locator.")
            structure_changes.partition(text)
        except ValueError as exc:
            raise ValueError(f"Change {i}. {exc}") from exc
    try:
        impact(base, text)
        if operations:
            structure_changes.refresh(text)
    except ValueError as exc:
        if not operations:
            raise
        raise ValueError(f"After change {len(operations)}. {exc}") from exc
    return text


def apply_saved(base, row, content, details, source):
    if not row or not row["operations"]:
        return base
    if row["base_digest"] == basis(base, content, details):
        try:
            saved = row.get("evidence")
            legacy = saved is None or (isinstance(saved, dict) and "references" not in saved)
            result = corrected(base, row["operations"], legacy=legacy)
            # Earlier revisions predate the evidence column. Continue comparing their
            # base and approval digest without claiming retrospective evidence.
            if saved is None or (
                isinstance(saved, dict)
                and saved.get("source") == source
                and saved.get("result_sha256") == result.structure_sha256
                and saved.get("nodes") == result.structure.canonical()
                and saved.get("prior_revision") == row["revision"] - 1
                and saved.get("text_sha256") == result.text_sha256
                and digest(saved.get("ranges")) == digest(structure_changes.partition(result))
            ):
                return result
        except ValueError:
            pass
    # On a copy: the machine's own reading stays clean, or each trial of the correction on the text as it
    # now stands would count this as a problem of its own.
    stale = copy(base)
    stale.issues = [
        *base.issues,
        Issue(
            "error",
            "stale_structure",
            None,
            None,
            "The text or the rules changed after the correction was saved. Check it on the structure screen "
            "and save it again.",
        ),
    ]
    return stale


def published_assertions(db, document, work, language, base, result):
    """Use the version actually served, even after subsequent unsigned edits."""
    row = (
        db.execute(
            select(publication_status)
            .where(publication_status.c.document_id == document)
            .with_for_update(read=True)
        )
        .mappings()
        .first()
    )
    if not row or row["text"] != "public":
        return None, {}
    versions = (row["publication_evidence"] or {}).get("versions")
    conflict = HTTPException(409, "Verify the published edition and approval before suppressing links.")
    if not versions or row["work"] != work:
        raise conflict
    matches = []
    for version, proof in versions.items():
        if not version or not proof.get("revision") or not proof.get("language"):
            raise conflict
        if proof["language"] != language:
            continue
        signed = (
            db.execute(
                select(approval).where(
                    approval.c.act_id == document,
                    approval.c.revision == proof["revision"],
                    approval.c.decision == "approved",
                )
            )
            .mappings()
            .first()
        )
        if not signed or not signed["text_sha256"]:
            raise conflict
        if signed["text_sha256"] != base.text_sha256:
            continue
        previous = base
        if signed["structure_revision"]:
            ops = db.scalar(
                select(structure_revision.c.operations).where(
                    structure_revision.c.act_id == document,
                    structure_revision.c.revision == signed["structure_revision"],
                )
            )
            if ops is None:
                raise conflict
            try:
                previous = corrected(base, ops)
            except ValueError as exc:
                raise conflict from exc
        if previous.structure_sha256 != signed["structure_sha256"]:
            raise conflict
        matches.append((version, previous))
    if not matches:
        return None, {}
    if len(matches) != 1:
        raise conflict
    version, previous = matches[0]
    return version, structure_holds.pending(work, language, previous, result, version)


def _operator_has_role(db, email: str, role: str) -> bool:
    row = db.execute(select(operator).where(operator.c.email == email)).mappings().one_or_none()
    if row is None or not row["active"] or row["agent"]:
        return False
    roles = {r.strip() for r in (row["roles"] or "").split(",") if r.strip()}
    return role in roles


def pending_hold_intents(db, act_id: str | None = None) -> list[dict]:
    query = select(structure_hold_intent).where(structure_hold_intent.c.state == "pending")
    if act_id is not None:
        query = query.where(structure_hold_intent.c.act_id == act_id)
    rows = db.execute(query.order_by(structure_hold_intent.c.created_at)).mappings().all()
    return [
        {
            "id": r["id"],
            "act_id": r["act_id"],
            "action": r["action"],
            "event": r["target_event_id"],
            "result_event_id": r["result_event_id"],
            "version": r["version"],
            "locator": r["locator"],
            "actor": r["actor"],
            "created_at": r["created_at"].isoformat()
            if hasattr(r["created_at"], "isoformat")
            else str(r["created_at"]),
        }
        for r in rows
    ]


def reconcile_hold_intents(store, act_id: str | None = None, *, execute: bool = False) -> dict:
    """Discover and resolve pending structural hold intents deterministically.

    An intent alone never grants access. If the external decision already committed
    (crash after decide before workbench commit), this completes the private audit
    from the durable intent record. If the target was superseded or the operator lost
    authority, the intent is closed as stale/refused without touching external holds.
    """
    counts = {"completed": 0, "stale": 0, "refused": 0, "pending": 0}
    with store.engine.connect() as db:
        query = select(structure_hold_intent).where(structure_hold_intent.c.state == "pending")
        if act_id is not None:
            query = query.where(structure_hold_intent.c.act_id == act_id)
        rows = db.execute(query.order_by(structure_hold_intent.c.created_at)).mappings().all()
    for row in rows:
        doc = row["act_id"]
        role = "approver" if row["action"] == "reinstate" else "reviewer"
        committed = structure_holds.lookup_event(doc, row["result_event_id"])
        if committed is not None:
            matches = (
                committed["action"] == row["action"]
                and committed.get("parent") == row["target_event_id"]
                and committed["actor"] == structure_holds.token(row["actor"])
                and committed["reason"] == structure_holds.token(row["reason"])
            )
            with store.engine.begin() as db:
                lock_review(db, doc)
                updated = db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == row["id"],
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(
                        state="completed" if matches else "stale",
                        resolved_at=datetime.now(UTC),
                        resolution_note="reconciled_external_commit"
                        if matches
                        else "conflicting_external_event",
                    )
                ).rowcount
                if updated and matches:
                    store._audit(
                        db,
                        row["actor"],
                        "structure_" + row["action"],
                        doc,
                        None,
                        {
                            "intent_id": row["id"],
                            "reason": row["reason"],
                            "event": row["target_event_id"],
                            "result_event_id": row["result_event_id"],
                            "version": row["version"],
                            "locator": row["locator"],
                            "reconciled": True,
                        },
                    )
            counts["completed" if matches else "stale"] += 1
            continue
        with store.engine.begin() as db:
            lock_review(db, doc)
            authorized = _operator_has_role(db, row["actor"], role)
            if not authorized:
                db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == row["id"],
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(
                        state="refused",
                        resolved_at=datetime.now(UTC),
                        resolution_note="operator_revoked",
                    )
                )
                counts["refused"] += 1
                continue
        current = structure_holds.describe(doc, row["target_event_id"])
        valid_transition = (
            current is not None
            and (current["action"], row["action"]) in (("hold", "request"), ("request", "reinstate"))
            and (
                row["action"] != "reinstate"
                or structure_holds.token(row["actor"]) not in (current["actor"], current["originator"])
            )
        )
        if not valid_transition:
            with store.engine.begin() as db:
                lock_review(db, doc)
                db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == row["id"],
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(
                        state="stale",
                        resolved_at=datetime.now(UTC),
                        resolution_note="superseded",
                    )
                )
            counts["stale"] += 1
            continue
        if not execute:
            counts["pending"] += 1
            continue
        try:
            structure_holds.decide(
                doc,
                row["target_event_id"],
                row["action"],
                row["actor"],
                row["reason"],
                idempotent=True,
            )
        except PermissionError:
            with store.engine.begin() as db:
                lock_review(db, doc)
                db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == row["id"],
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(
                        state="refused",
                        resolved_at=datetime.now(UTC),
                        resolution_note="independent_confirmation_required",
                    )
                )
            counts["refused"] += 1
            continue
        except structure_holds.StaleDecision:
            with store.engine.begin() as db:
                lock_review(db, doc)
                db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == row["id"],
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(
                        state="stale",
                        resolved_at=datetime.now(UTC),
                        resolution_note="superseded",
                    )
                )
            counts["stale"] += 1
            continue
        with store.engine.begin() as db:
            lock_review(db, doc)
            updated = db.execute(
                structure_hold_intent.update()
                .where(
                    structure_hold_intent.c.id == row["id"],
                    structure_hold_intent.c.state == "pending",
                )
                .values(
                    state="completed",
                    resolved_at=datetime.now(UTC),
                    resolution_note="executed_during_reconcile",
                )
            ).rowcount
            if updated:
                store._audit(
                    db,
                    row["actor"],
                    "structure_" + row["action"],
                    doc,
                    None,
                    {
                        "intent_id": row["id"],
                        "reason": row["reason"],
                        "event": row["target_event_id"],
                        "result_event_id": row["result_event_id"],
                        "version": row["version"],
                        "locator": row["locator"],
                        "reconciled": True,
                    },
                )
        counts["completed"] += 1
    return counts


def register(app, store, state, act_or_404, still_approved, provenance):
    def check(db, who, act, request):
        key, _ = claims._extract_work_id(act)
        holder = claims._held(db, key)
        token = request.headers.get("X-Claim-Token", "")
        if (
            claims.claims_mode() != "enforce"
            or not holder
            or not holder.live
            or holder.task != "review"
            or holder.account != who["email"]
            or not token
            or not hmac.compare_digest(holder.token_hash, claims.digest(token))
            or claims.is_label_blocked(db, holder.account, holder.label)
        ):
            raise HTTPException(403, "A current review claim for this work is required.")
        claims.check_approved_guard(db, [act["id"]], who, still_approved)
        return holder.token_hash

    def run(request, act_id, action, body):
        who = auth.current(request, store, write=action != "read", role="reviewer")
        act = act_or_404(act_id)
        author = who["email"]
        if action != "read" and not enabled(act_id):
            raise HTTPException(403, "Structure editing is disabled for this document.")
        with store.engine.begin() as db:
            if action == "save":
                lock_review(db, act_id)
            if not session_authorized(db, who, "reviewer"):
                raise HTTPException(403, "The current review role or session has changed.")
            claim_id = check(db, who, act, request)
            followup = "followup" in body
            if not followup and set(body) - {"base", "reason", "operations", "command", "comparison"}:
                raise HTTPException(422, "Unknown fields in this structure request.")
            if followup and set(body) - {"base", "reason", "followup", "command", "comparison"}:
                raise HTTPException(422, "Review one task separately from any structural change.")
            if action == "save":
                command = body.get("command")
                if not isinstance(command, str):
                    raise HTTPException(422, "Preview first.")
                row = (
                    db.execute(
                        select(structure_command).where(
                            structure_command.c.id == command,
                            structure_command.c.act_id == act_id,
                            structure_command.c.author == author,
                        )
                    )
                    .mappings()
                    .first()
                )
                if not row or not command_current(row["issued_at"]):
                    raise HTTPException(409, "Preview expired. Compare again.")
                if (
                    digest(
                        [
                            body.get("base"),
                            {"followup": body["followup"]} if followup else body.get("operations"),
                            body.get("reason"),
                            body.get("comparison"),
                        ]
                    )
                    != row["digest"]
                ):
                    raise HTTPException(409, "The proposed edit changed.")
                if followup:
                    prior = db.scalar(
                        select(structure_followup.c.revision).where(
                            structure_followup.c.command == command,
                            structure_followup.c.act_id == act_id,
                            structure_followup.c.author == author,
                        )
                    )
                    if prior:
                        return {
                            "followup_revision": prior,
                            "replayed": True,
                            "open_tasks": len(structure_tasks(db, act_id)),
                        }
                prior = db.scalar(
                    select(structure_revision.c.revision).where(structure_revision.c.command == command)
                )
                if prior:
                    try:
                        live = state(act, text=True)
                        current = {
                            "revision": (live.get("structure_edit") or {}).get("revision", 0),
                            "approved": live["approved"],
                            "approval_revision": (live.get("head") or {}).get("revision", 0),
                        }
                    except Exception:
                        current = None
                    return {"revision": prior, "replayed": True, "current": current}
            now = state(act, text=True)
            text = now["text"]
            saved = now.get("structure_edit") or {}
            revision = saved.get("revision", 0)
            base = now["base_structure"]
            key = basis(base, now["content_sha256"], now["details_sha256"])
            source = source_state(now["reading"], now["latest"], now["record"], now["component_record"])
            stale = any(issue.code == "stale_structure" for issue in text.errors)
            followup_revision = structure_followups.version(db, act_id)
            source_key = digest([key, source])
            comparison = seen(
                {
                    "pages": [now["content_sha256"], source["pages"], digest(now["printed_markers"])],
                    "details": [
                        now["details_sha256"],
                        source["details_revision"],
                        source["component_revision"],
                        now["component"].get("revision", 0),
                    ],
                    "rules": [base.profile_id, base.rules_id, source["source_sha256"]],
                    "structure": [revision, text.structure_sha256],
                    "tasks": [followup_revision, now["readiness"].get("ready")],
                    "approval": (now.get("head") or {}).get("revision"),
                    "claim": claim_id,
                }
            )

            def looked():  # the warnings a person marked as looked at, here or on the document's page
                return {k for k, m in store.warning_looks(act_id, db).items() if m["looked"]}

            if action == "read":
                followups = structure_followups.history(
                    db, act_id, source_key, text.structure_sha256, source["source_sha256"]
                )
                markers = structure_inventory.compare(now["printed_markers"], text)
                operations, lost = carried(base, saved) if stale else (saved.get("operations", []), 0)
                return {
                    "base": comparison,
                    "draft_scope": digest(["structure-draft", act_id, claim_id, who["token_hash"]]),
                    "followups": followups,
                    "revision": revision,
                    "operations": operations,
                    "lost": lost,
                    "reason": saved.get("reason") or "",
                    "current": publication.canonical(text),
                    "markers": markers,
                    "issues": structure_issues.listed(text, markers, followups, looked()),
                    "set_aside": structure_issues.set_aside(text, markers),
                    "source": publication.canonical(base),
                    "units": [
                        {
                            "page": u.page,
                            "unit": u.unit,
                            "role": u.role,
                            "start": u.start,
                            "end": u.end,
                            "last_page": u.last_page,
                            "joined": bool(u.joined),
                        }
                        for u in base.serialized.leaves
                    ],
                    "stale": stale,
                }
            if action == "reading":  # the correction in hand, as the public reader would open it
                from workbench import reader_preview

                if set(body) != {"base", "operations"}:
                    raise HTTPException(422, "Send the structure and the correction in hand.")
                if body["base"] != comparison:
                    refuse_moved(body["base"], comparison)
                try:
                    proposed = corrected(base, body["operations"])
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                return reader_preview.shown(act, provenance(act_id), now["view"], proposed)
            if body.get("base") != comparison:
                refuse_moved(body.get("base"), comparison)
            operations = body.get("operations")
            reason = body.get("reason")
            # A reviewer sees what a correction would do before writing why. Nothing is saved without
            # a reason: the save is bound to the reason previewed, and a blank one is refused here.
            looking = action == "preview" and not followup and reason == ""
            if not looking and (not isinstance(reason, str) or not reason.strip() or len(reason) > 1000):
                raise HTTPException(422, "Give a reason of at most 1,000 characters.")
            if followup:
                return structure_followups.run(
                    db,
                    store,
                    body,
                    now,
                    act_id,
                    author,
                    source_key,
                    followup_revision,
                    action == "preview",
                    digest,
                    source["source_sha256"],
                )
            if operations == saved.get("operations", []) and not stale:
                raise HTTPException(422, "There is no structure change.")
            if not base.rules_id or act.get("text_held"):
                raise HTTPException(422, "This text cannot be structurally edited.")
            try:
                result = corrected(base, operations)
                if result.structure_sha256 == text.structure_sha256 and not stale:
                    raise ValueError("The proposed boundaries and links are unchanged.")
                change = impact(text, result)
                proof = evidence(base, result, source, revision, change)
                proof["places"] = places(base, operations)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            work, _ = claims._extract_work_id(act)
            change.update(incoming(db, work, change["changed_parts"]))
            proof["references"] = {"digest": change["reference_digest"], "unresolved": change["incoming"]}
            version, holds = None, {}
            if structure_holds.enabled():
                version, holds = published_assertions(
                    db, act_id, work, act.get("language") or "en", base, result
                )
            active = version is not None
            outcome = digest(
                [comparison, proof, operations, reason, change["reference_digest"], active, sorted(holds)]
            )
            if action == "preview":
                command = secrets.token_hex(24)
                db.execute(
                    structure_command.insert().values(
                        id=command,
                        act_id=act_id,
                        author=author,
                        issued_at=datetime.now(UTC),
                        digest=digest([comparison, operations, reason, outcome]),
                    )
                )
                markers = structure_inventory.compare(now["printed_markers"], result)
                return {
                    "command": command,
                    "comparison": outcome,
                    "saveable": not looking,
                    "proposed": publication.canonical(result),
                    "structural_denials": len(holds),
                    "denial_enabled": active,
                    "markers": markers,
                    # What would still be unsettled if this were saved.
                    "issues": structure_issues.listed(
                        result,
                        markers,
                        structure_followups.history(
                            db, act_id, source_key, result.structure_sha256, source["source_sha256"]
                        ),
                        looked(),
                    ),
                    **change,
                    "told": structure_words.told(text, result, change),
                    "approval_revision": (now.get("head") or {}).get("revision"),
                    "warnings": structure_words.messages(result),
                    "source_sha256": base.serialized.content_hash,
                    "boundaries": [
                        place | {"kind": op.get("kind", "section")}
                        for op, place in zip(operations, proof["places"], strict=True)
                        if place
                    ],
                    "errors": len(result.errors),
                }
            if body.get("comparison") != outcome:
                raise HTTPException(409, "Preview changed. Compare again.")
            if holds and active:
                try:
                    structure_holds.record(
                        holds, command=command, document=act_id, version=version, actor=author, reason=reason
                    )
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        503, "Cannot confirm link suppression. Recheck the public reading."
                    ) from exc
            db.execute(
                structure_revision.insert().values(
                    act_id=act_id,
                    revision=revision + 1,
                    author=author,
                    created_at=datetime.now(UTC),
                    operations=operations,
                    command=command,
                    reason=reason,
                    base_digest=key,
                    evidence=proof,
                )
            )
            store._audit(
                db,
                author,
                "structure_saved",
                act_id,
                None,
                {
                    "revision": revision + 1,
                    "digest": outcome,
                    "structural_denials": sorted(holds) if active else [],
                },
            )
            return {
                "revision": revision + 1,
                "replayed": False,
                "approved": False,
                "structure_sha256": result.structure_sha256,
                "errors": len(result.errors),
                "warnings": len(result.warnings),
            }

    @app.get("/api/documents/{act_id}/structure")
    def read(request: Request, act_id: str):
        return run(request, act_id, "read", {})

    @app.post("/api/documents/{act_id}/structure/preview")
    def compare(request: Request, act_id: str, body: dict):
        return run(request, act_id, "preview", body)

    @app.post("/api/documents/{act_id}/structure/reading")
    def reading(request: Request, act_id: str, body: dict):
        return run(request, act_id, "reading", body)

    @app.post("/api/documents/{act_id}/structure")
    def save(request: Request, act_id: str, body: dict):
        return run(request, act_id, "save", body)

    def hold_review(request, act_id, body=None):
        action = None if body is None else body.get("action")
        who = auth.current(request, store, write=body is not None)
        act = act_or_404(act_id)
        if not enabled(act_id) or not structure_holds.enabled() or who["operator"].get("agent"):
            raise HTTPException(403, "Human structural review required.")
        role = "approver" if action == "reinstate" else "reviewer"
        if body is None:
            with store.engine.begin() as db:
                if not session_authorized(db, who, role) and not session_authorized(db, who, "approver"):
                    raise HTTPException(403, "Current review authority required.")
                pending = pending_hold_intents(db, act_id)
            try:
                return {"items": structure_holds.outstanding(act_id), "pending_intents": pending}
            except (ValueError, OSError) as exc:
                raise HTTPException(503, "Cannot verify current structural decisions.") from exc

        reason = body.get("reason")
        target = body.get("event")
        if (
            action not in ("request", "reinstate")
            or not isinstance(target, str)
            or not isinstance(reason, str)
            or not reason.strip()
            or len(reason) > 1000
        ):
            raise HTTPException(422, "Identify the suppression and give the verification evidence.")

        result_event_id = structure_holds.token(action, target)

        def _close_intent(intent_id: str, new_state: str, note: str) -> None:
            with store.engine.begin() as db:
                lock_review(db, act_id)
                db.execute(
                    structure_hold_intent.update()
                    .where(
                        structure_hold_intent.c.id == intent_id,
                        structure_hold_intent.c.state == "pending",
                    )
                    .values(state=new_state, resolved_at=datetime.now(UTC), resolution_note=note)
                )

        # Phase 1: commit durable private intent + attribution BEFORE calling structure_holds.
        # An intent alone never grants access.
        with store.engine.begin() as db:
            lock_review(db, act_id)
            if not session_authorized(db, who, role):
                raise HTTPException(403, "Current review authority required.")
            if action == "request":
                check(db, who, act, request)
            completed = (
                db.execute(
                    select(structure_hold_intent.c.id).where(
                        structure_hold_intent.c.result_event_id == result_event_id,
                        structure_hold_intent.c.state == "completed",
                    )
                )
                .scalars()
                .first()
            )
            if completed is not None:
                raise HTTPException(409, "Decision changed. Reload the suppressed links.")
            existing_pending = (
                db.execute(
                    select(structure_hold_intent).where(
                        structure_hold_intent.c.act_id == act_id,
                        structure_hold_intent.c.target_event_id == target,
                        structure_hold_intent.c.action == action,
                        structure_hold_intent.c.actor == who["email"],
                        structure_hold_intent.c.state == "pending",
                    )
                )
                .mappings()
                .first()
            )
            if existing_pending is not None:
                intent_id = existing_pending["id"]
                intent_reason = existing_pending["reason"]
                version = existing_pending["version"]
                locator = existing_pending["locator"]
            else:
                try:
                    info = structure_holds.describe(act_id, target)
                except (ValueError, OSError) as exc:
                    raise HTTPException(503, "Cannot verify current structural decisions.") from exc
                if info is None or (info["action"], action) not in (
                    ("hold", "request"),
                    ("request", "reinstate"),
                ):
                    raise HTTPException(409, "Decision changed. Reload the suppressed links.")
                if action == "reinstate" and structure_holds.token(who["email"]) in (
                    info["actor"],
                    info["originator"],
                ):
                    raise HTTPException(403, "A different person must confirm this request.")
                intent_id = secrets.token_hex(24)
                intent_reason = reason
                version = info["version"]
                locator = info["locator"]
                db.execute(
                    structure_hold_intent.insert().values(
                        id=intent_id,
                        act_id=act_id,
                        version=version,
                        assertion=info["key"],
                        locator=locator,
                        target_event_id=target,
                        result_event_id=result_event_id,
                        action=action,
                        actor=who["email"],
                        reason=intent_reason,
                        state="pending",
                        created_at=datetime.now(UTC),
                    )
                )
                store._audit(
                    db,
                    who["email"],
                    "structure_" + action + "_intent",
                    act_id,
                    None,
                    {
                        "intent_id": intent_id,
                        "reason": intent_reason,
                        "event": target,
                        "result_event_id": result_event_id,
                        "version": version,
                        "locator": locator,
                    },
                )

        try:
            structure_holds.decide(act_id, target, action, who["email"], intent_reason, idempotent=True)
        except PermissionError as exc:
            _close_intent(intent_id, "refused", "independent_confirmation_required")
            raise HTTPException(403, "A different person must confirm this request.") from exc
        except structure_holds.StaleDecision as exc:
            _close_intent(intent_id, "stale", "superseded")
            raise HTTPException(409, "Decision changed. Reload the suppressed links.") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(503, "Cannot verify current structural decisions.") from exc

        # Phase 3: finalise intent and record completion audit. If this transaction fails,
        # the durable Phase 1 intent preserves full private attribution for reconciliation.
        with store.engine.begin() as db:
            lock_review(db, act_id)
            db.execute(
                structure_hold_intent.update()
                .where(
                    structure_hold_intent.c.id == intent_id,
                    structure_hold_intent.c.state == "pending",
                )
                .values(state="completed", resolved_at=datetime.now(UTC))
            )
            store._audit(
                db,
                who["email"],
                "structure_" + action,
                act_id,
                None,
                {
                    "intent_id": intent_id,
                    "reason": intent_reason,
                    "event": target,
                    "result_event_id": result_event_id,
                    "version": version,
                    "locator": locator,
                },
            )
        return {"recorded": True, "intent_id": intent_id}

    @app.get("/api/documents/{act_id}/structure/holds")
    def list_holds(request: Request, act_id: str):
        return hold_review(request, act_id)

    @app.post("/api/documents/{act_id}/structure/holds")
    def review_hold(request: Request, act_id: str, body: dict):
        return hold_review(request, act_id, body)
