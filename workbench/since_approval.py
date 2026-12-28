"""What changed since a document was last approved (E4), for the person about to approve it again.

The text, the structure, the Details and the links a reader follows are compared separately, because
each asks for a different check. The approved reading is built again from the revisions that stood when
it was approved. An approval records what it covered, so the rebuilt reading is checked against it: where
the machine's reading or the structure rules changed since, the comparison says it is not exact instead
of passing a later reading off as the approved one."""

import difflib
from collections import Counter

from schema.record import ABSENT
from workbench import content, structure_edits, structure_words
from workbench.record_view import withheld_in

SHOWN = 100  # differences listed of each kind; the counts are always whole
LONG = 600  # characters shown of one side of a difference


def last_approved(approvals: list[dict]) -> dict | None:
    return next((row for row in approvals if row["decision"] == "approved"), None)


def as_approved(review, document: dict, head: dict, reading: dict) -> tuple[dict, dict]:
    """The review state `head` approved, and which parts of it are exactly what was approved."""
    store, when = review.store, head["created_at"]

    def standing(history):
        return next((row for row in history if row["created_at"] <= when), None)

    revision = head.get("structure_revision")
    then = review.state(
        document,
        text=True,
        prefetched={
            "latest": store.pages_as_of(document["id"], when),
            "record": standing(store.detail_history(review.details_key(document))),
            "component_record": standing(store.component_detail_history(document["id"])),
            "approvals": [head],
            "structure": store.structure_at(document["id"], revision) if revision else None,
        },
    )
    text = then["text"]
    exact = {
        "text": then["content_sha256"] == head["content_sha256"]
        and head.get("text_sha256") in (None, text.text_sha256),
        "structure": head.get("structure_sha256") in (None, text.structure_sha256),
        "details": then["details_sha256"] == head.get("details_sha256"),
    }
    return then, exact


def cut(words: str) -> str:
    return words if len(words) <= LONG else words[:LONG].rstrip() + "…"


def words_changed(before: list[dict], after: list[dict]) -> list[dict]:
    """The paragraphs of each page that differ, in the order of the pages."""
    old = {page["page"]: page for page in before}
    new = {page["page"]: page for page in after}
    found = []
    for number in sorted(old.keys() | new.keys()):
        if old.get(number, {}).get("units") == new.get(number, {}).get("units"):
            continue
        sides = [
            content.plain_text([side[number]]).splitlines() if number in side else [] for side in (old, new)
        ]
        for kind, a, b, c, d in difflib.SequenceMatcher(None, *sides, autojunk=False).get_opcodes():
            if kind != "equal":
                found.append(
                    {
                        "page": number,
                        "before": cut("\n".join(sides[0][a:b])),
                        "after": cut("\n".join(sides[1][c:d])),
                    }
                )
    return found


def returned(store, act_id: str, reading: dict, then: dict, now: dict) -> list[dict]:
    """Pages that now read as they did before the approved correction: a fault put right and brought back."""
    machine = {page["page"]: content.units_from(page) for page in reading["pages"]}
    approved = {page["page"]: page for page in then["final"]}
    found = []
    for page in now["final"]:
        number, was = page["page"], approved.get(page["page"])
        if not was or not was["revision"] or was["units"] == page["units"]:
            continue
        earlier = next(
            (
                row["revision"]
                for row in store.page_history(act_id, number)
                if row["revision"] < was["revision"] and row["units"] == page["units"]
            ),
            None,
        )
        if earlier or machine.get(number) == page["units"]:
            found.append({"page": number, "revision": earlier or 0})
    return found


def parts_changed(before, after) -> list[dict]:
    """The parts added, removed or changed. A part whose own words and place in the law are the same is
    not a change, though every byte after an edited word has moved."""

    names = {n.locator: structure_words.titled(n) for text in (before, after) for n in text.structure.nodes}

    def told(text):
        raw = text.serialized.text.encode()
        return {
            node["locator"]: node
            | {"words": raw[node["start_byte"] : node["end_byte"]].decode(errors="replace").strip()}
            for node in text.structure.canonical()
            if node["kind"] != "document"
        }

    old, new = told(before), told(after)
    order = {key: at for at, key in enumerate([*new, *(k for k in old if k not in new)])}
    found = []
    for key in sorted(old.keys() | new.keys(), key=order.get):
        a, b = old.get(key), new.get(key)
        if not a or not b:
            found.append({"part": names[key], "locator": key, "change": "added" if b else "removed"})
            continue
        differs = [
            said
            for field, said in (
                ("kind", "level"), ("parent", "place"), ("label", "number"), ("heading", "heading"),
                ("author", "author"), ("cell_states", "table marks"),
            )
            if a.get(field) != b.get(field)
        ]  # fmt: skip
        # A part's words include its children's: only the innermost part that differs is worth naming.
        if a["words"] != b["words"] and not any(
            child["parent"] == key and child["words"] != old.get(at, {}).get("words")
            for at, child in new.items()
        ):
            differs.append("extent" if before.text_sha256 == after.text_sha256 else "words")
        if differs:
            found.append({"part": names[key], "locator": key, "change": "changed", "what": differs})
    return found


def entries_changed(before, after) -> list[dict]:
    """The contents entries that open something else, and those that now open nothing."""
    old, new = ({n["locator"]: n for n in text.structure.canonical()} for text in (before, after))
    was_named, now_named = (
        {n.locator: structure_words.titled(n) for n in text.structure.nodes} for text in (before, after)
    )
    found = []
    for key in dict.fromkeys([*old, *new]):
        a, b = old.get(key, {}), new.get(key, {})
        if "contents_entry" not in (a.get("kind"), b.get("kind")):
            continue
        was, now = was_named.get(a.get("target")), now_named.get(b.get("target"))
        if was != now or bool(a) != bool(b):
            found.append(
                {
                    "entry": (b or a).get("heading") or (b or a).get("label") or key,
                    "before": was,
                    "after": now,
                    "gone": not b,
                }
            )
    return found


def said(value) -> str:
    if value in (None, "", [], {}):
        return ""
    if isinstance(value, dict):
        return ", ".join(f"{k.replace('_', ' ')}: {said(v)}" for k, v in value.items() if said(v))
    if isinstance(value, list):
        return "; ".join(said(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def reason_said(why) -> str:
    reason, note = (why.get("reason"), why.get("note")) if isinstance(why, dict) else (why, None)
    return ": ".join(part for part in (ABSENT.get(reason, reason), note) if part)


def withholding_changed(then: dict, now: dict) -> str | None:
    """What a change of withholding does to the public record, said before it is approved."""
    before, after = (withheld_in(s["view"]["values"], s["view"].get("absent") or {}) for s in (then, now))
    if before == after:
        return None
    return "withheld" if after else "lifted"


def details_changed(then: dict, now: dict) -> list[dict]:
    """The Details fields that differ, by the names the form gives them."""
    labels = {spec.key: spec.label for view in (then["view"], now["view"]) for spec in view["specs"]}
    found = []

    def compare(before: dict, after: dict, label):
        for key in dict.fromkeys([*labels, *before, *after]):
            a, b = said(before.get(key)), said(after.get(key))
            if a != b:
                found.append({"field": label(key), "before": cut(a), "after": cut(b)})

    compare(then["view"]["values"], now["view"]["values"], lambda key: labels.get(key, key))
    # Why a detail is not given is signed with the rest, and "Withheld" changes what readers get of the
    # whole record: a changed reason is a change, though the field is empty before and after (C18).
    compare(
        {key: reason_said(why) for key, why in (then["view"].get("absent") or {}).items()},
        {key: reason_said(why) for key, why in (now["view"].get("absent") or {}).items()},
        lambda key: f"{labels.get(key, key)} (why it is not given)",
    )
    compare(
        then["component"]["values"], now["component"]["values"],
        lambda key: key.removeprefix("component_").replace("_", " ").capitalize() + " (this file)",
    )  # fmt: skip
    return found


def comparison(review, document: dict, now: dict, siblings: list[dict]) -> dict | None:
    """`now` (a review state with its text) against the document's last approval; None where it has none."""
    head = last_approved(now["approvals"])
    if head is None:
        return None
    then, exact = as_approved(review, document, head, now["reading"])
    words = words_changed(then["final"], now["final"])
    parts = parts_changed(then["text"], now["text"])
    links = entries_changed(then["text"], now["text"])
    fields = details_changed(then, now)
    moved = [part["locator"] for part in parts]
    with review.store.engine.connect() as db:
        incoming = (
            structure_edits.incoming(db, review.details_key(document), moved)["incoming"] if moved else []
        )
    named = {part["locator"]: part["part"] for part in parts}
    kinds = Counter(part["change"] for part in parts)
    return {
        "approved": {
            "revision": head["revision"],
            "at": head["created_at"].isoformat(),
            "by": head["author"],
        },
        "exact": exact,
        "text": {
            "total": len(words),
            "changes": words[:SHOWN],
            "returned": returned(review.store, document["id"], now["reading"], then, now),
        },
        "structure": {"total": len(parts), "kinds": dict(kinds), "changes": parts[:SHOWN]},
        "details": {
            "total": len(fields),
            "changes": fields[:SHOWN],
            "withholding": withholding_changed(then, now),
            # The Details are the whole work's: a change to them asks for every file's approval again.
            "siblings": [
                {
                    "id": other["id"],
                    "title": other.get("title") or other["id"],
                    "approved": review.approved(other),
                }
                for other in siblings
                if other["id"] != document["id"] and last_approved(review.store.approvals(other["id"]))
            ]
            if fields
            else [],
        },
        "links": {
            "total": len(links) + kinds["removed"] + sum(link["count"] for link in incoming),
            "entries": links[:SHOWN],
            # Addresses of parts that are gone: a saved or cited link to one no longer finds its words.
            "lost": [part["part"] for part in parts if part["change"] == "removed"][:SHOWN],
            "incoming": [link | {"part": named[link["locator"]]} for link in incoming[:SHOWN]],
        },
    }
