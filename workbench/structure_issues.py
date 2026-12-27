"""The reviewer's list of things to settle in a text's structure, one plain sentence each.

Nothing here decides anything. The printed markers come from the independent reading
(structure_inventory) and the warnings from the structure reader; this module only puts the ones
still unsettled in reading order, says each in words a reviewer can act on, and names the
corrections that answer it. The sentence is written here so that the screen, the queue and the
audit say the same thing.
"""

from hashlib import sha256

# A printed marker in one of these places has been looked at by the rules or by a reviewer. A
# provision's own number printed under its heading ("label after opening material") is where it
# belongs: nearly every section of an Act with headings is printed so.
SETTLED = {
    "at boundary",
    "label after opening material",
    "quotation",
    "contents",
    "table",
    "notice",
    "opinion",
    "contents_entry",
}
IDENTITY = ("page", "unit", "role", "detail", "line", "offset", "label")
# Warnings and errors about where provisions start and what the contents open. Wording, tables and
# page joins are corrected in the page editor, not here.
STRUCTURAL = {
    "contents_mostly_unmatched": ("relink_entry", "remove_link"),
    "contents_unmatched": ("relink_entry", "remove_link"),
    "contents_wrong": ("relink_entry", "remove_link"),
    "contents_unclosed": ("mark_range",),
    "number_from_contents": ("relink_entry", "remove_link"),
    "repeated_provision": ("merge_previous", "mark_range"),
    "repeated_locator": ("merge_previous", "change_parent"),
    "section_order": ("start_here", "merge_previous", "numbering_exception"),
    "article_order": ("start_here", "merge_previous", "numbering_exception"),
    "paragraph_order": ("change_parent", "merge_previous"),
    "two_numbers": ("merge_previous",),
    "outside_section": ("change_parent", "start_here"),
    "outside_article": ("change_parent", "start_here"),
    "outside_schedule": ("change_parent",),
    "no_provisions": ("start_here",),
}
KINDS = {"contents_entry": "contents entry", "document": "the text"}


def _id(*parts):
    return sha256(repr(parts).encode()).hexdigest()[:16]


def named(node):
    """A provision as a reviewer says it: "section 14", "paragraph (a)", "Schedule 2"."""
    if node is None:
        return "no provision"
    if node.kind == "document":
        return "the opening of the text"
    kind = KINDS.get(node.kind, node.kind.replace("_", " "))
    label = (node.label or "").strip().rstrip(".")
    return f"{kind} {label}" if label else f"{kind} “{node.heading}”" if node.heading else kind


def same_marker(a, b):
    return all(a.get(k) == b.get(k) for k in IDENTITY) and a.get("owner") == b.get("owner")


def _marker(index, marker, nodes, followups):
    owner = nodes.get(marker["owner"])
    where = named(owner)
    label, page, status = marker["label"], marker["page"], marker["status"]
    if status == "possible quotation":
        kind = "possible_quotation"
        words = (
            f"“{label}” on page {page} is inside quotation marks in {where}. "
            "It may be quoted words, not a provision of this text."
        )
        # No provision of this text starts inside quoted words: the server refuses one there.
        choices = ("keep_inside", "mark_quotation", "refer")
    elif status == "check on page":
        kind = "marker_without_place"
        words = (
            f"“{label}” on page {page} is in a table or across a page break. "
            "Its place in the words cannot be shown; check it on the original page."
        )
        choices = ("keep_inside", "refer")
    else:
        kind = "number_inside_provision"
        words = (
            f"The printed number “{label}” on page {page} is inside {where}, not at the start of a provision."
        )
        choices = ("start_here", "keep_inside", "refer")
    # A provision that starts exactly at the marker: the thing to mark as quoted words, if it is.
    starts = owner is not None and marker["byte"] is not None and owner.start == marker["byte"]
    if starts and kind == "possible_quotation":
        words = (
            f"“{label}” on page {page} starts {where} inside quotation marks. "
            "It may be quoted words, not a provision of this text."
        )
        choices = ("mark_quotation", "keep_inside", "refer")
    else:
        choices = tuple(c for c in choices if c != "mark_quotation")
    if marker["byte"] is None or starts:
        choices = tuple(c for c in choices if c != "start_here")
    state, task, referred_by = "open", None, None
    for item in followups:
        if not item.get("marker") or item.get("source_stale") or not same_marker(item["marker"], marker):
            continue
        if item["kind"] == "keep_marker":
            return None  # a reviewer recorded why it stays; it returns if the words or its owner change
        if item["kind"] == "check_marker" and item["open"]:
            state, task, referred_by = "referred", item.get("revision"), item.get("author")
    end = None if marker["byte"] is None else marker["byte"] + len(marker["snippet"].encode())
    return {
        "id": _id("marker", *(marker.get(k) for k in IDENTITY)),
        "kind": kind,
        "state": state,
        "sentence": words,
        "page": page,
        "unit": marker["unit"],
        "start_byte": marker["byte"],
        "end_byte": end,
        "owner": marker["owner"],
        "marker": index,
        "label": label,
        "node": marker["owner"] if starts else None,
        "task": task,
        "referred_by": referred_by,
        "blocks_approval": state == "referred",  # an open referral stops a new approval
        # A referral is closed by a second reviewer, never by the one who made it.
        "choices": list(choices) if state == "open" else ["close_referral"],
    }


def listed(text, markers, followups):
    """Unsettled issues in reading order. `markers` is structure_inventory.compare's answer for `text`."""
    nodes = {n.locator: n for n in text.structure.nodes}
    spans = {}
    for leaf in text.serialized.leaves:
        spans.setdefault((leaf.page, leaf.unit), (leaf.start, leaf.end))
    found = []
    for index, marker in enumerate(markers):
        if marker["status"] in SETTLED:
            continue
        issue = _marker(index, marker, nodes, followups)
        if issue:
            found.append(((marker["page"], marker["unit"], marker["offset"], 0), issue))
    seen = set()
    for item in [*text.errors, *text.warnings]:
        if item.code not in STRUCTURAL:
            continue
        key = _id("text", item.code, item.page, item.unit, item.message)
        if key in seen:
            continue
        seen.add(key)
        start, end = spans.get((item.page, item.unit), (None, None))
        message = item.message.rstrip(".") + "."
        found.append(
            (
                (item.page or 0, -1 if item.unit is None else item.unit, 0, 1),
                {
                    "id": key,
                    "kind": item.code,
                    "state": "open",
                    "sentence": message if item.page is None else f"Page {item.page}: {message}",
                    "page": item.page,
                    "unit": item.unit,
                    "start_byte": start,
                    "end_byte": end,
                    "owner": None,
                    "marker": None,
                    "label": None,
                    "blocks_approval": item.level == "error",
                    "choices": list(STRUCTURAL[item.code]),
                },
            )
        )
    return [issue for _, issue in sorted(found, key=lambda pair: pair[0])]
