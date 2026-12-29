"""The reviewer's list of things to settle in a text's structure, one plain sentence each.

Nothing here decides anything about the law. The printed markers come from the independent reading
(structure_inventory) and the warnings from the structure reader; this module sets aside the markers that
are plainly not the start of a provision (`aside`, counted for the reviewer), puts what is left in reading
order, says each in words a reviewer can act on, and names the corrections that answer it. One cause is one
issue: twenty numbers run together in one paragraph are asked about once, with each of them behind it.

A correction is offered only where the rules would accept it (structure_changes.starts). Where they would
not, the words are usually on the wrong line, and the issue leads to the page editor instead.
"""

import re
from collections import Counter
from hashlib import sha256
from itertools import zip_longest

from workbench import looks, page_hints, structure_changes
from workbench.structure import RW_LAW, RW_TREATY
from workbench.structure_words import named, spoken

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
IDENTITY = ("page", "unit", "role", "detail", "line", "offset", "label", "passage")
# Warnings and errors about where provisions start and what the contents open. Wording, tables and
# page joins are corrected in the page editor, not here. The first answer is the likeliest.
STRUCTURAL = {
    "contents_mostly_unmatched": ("relink_entry", "remove_link"),
    "contents_unmatched": ("relink_entry", "remove_link"),
    "contents_wrong": ("relink_entry", "remove_link"),
    "contents_shared": ("relink_entry", "remove_link"),
    "contents_unclosed": ("mark_range", "edit_page"),
    "number_from_contents": ("relink_entry", "remove_link"),
    "repeated_provision": ("edit_page", "merge_previous", "mark_range"),
    "repeated_locator": ("edit_page", "merge_previous", "change_parent"),
    "section_order": ("edit_page", "merge_previous", "numbering_exception"),
    "sections_missing": ("edit_page",),
    "number_not_read": ("edit_page",),
    "article_order": ("edit_page", "merge_previous", "numbering_exception"),
    "paragraph_order": ("edit_page", "change_parent", "merge_previous"),
    "two_numbers": ("edit_page", "merge_previous"),
    "outside_section": ("change_parent", "edit_page"),
    "outside_article": ("change_parent", "edit_page"),
    "outside_schedule": ("change_parent", "edit_page"),
    "no_provisions": ("edit_page",),
}
# Warnings one cause repeats down a text (a contents list read as the body): asked about together.
REPEATING = {"repeated_locator", "outside_section", "outside_article", "outside_schedule"}
TOGETHER = 3  # this many in a row are one issue
RUNNING = 3  # a line printed on this many pages is a running heading
# Families whose smallest address is the article: a printed item inside one starts nothing.
ARTICLES_ONLY = {RW_LAW, RW_TREATY}

WORD = re.compile(
    r"(?i:section|article|art\.|part|chapter|chapitre|titre|schedule|annex(?:e)?|appendix|order|opinion)(?!\w)"
)
ROMAN = re.compile(r"(?i)[ivxl]{1,6}")
# What a number is after "Section": "37", "l5", "II", "A", "premier".
ORDINAL = re.compile(r"[ \t]*(?:\S*\d\S*|[IVXLC]+\b|[A-Z]\b|premi(?:er|[èe]re)\b|unique\b)?[ \t]*")
PINPOINT = re.compile(r"(?:\(\w{1,8}\)[ \t]*)+")


def _id(*parts):
    return sha256(repr(parts).encode()).hexdigest()[:16]


def same_marker(a, b):
    return all(a.get(k) == b.get(k) for k in IDENTITY) and a.get("owner") == b.get("owner")


def _shape(label):
    """What kind of number a marker is, or None where it numbers nothing ("(sé)", "(2023)", "(511)")."""
    if WORD.match(label):
        return "word"
    inner = label.strip("().")
    if inner.isdigit() or re.fullmatch(r"\d+[A-Z]{1,2}", inner):
        return "number" if len(re.match(r"\d+", inner)[0]) <= (2 if label[0] == "(" else 4) else None
    if len(inner) == 1 or inner[0] * len(inner) == inner or ROMAN.fullmatch(inner):
        return "letter"
    return None


def _refers(words):
    """Whether a line opening with "Section", "Article" … goes on as a sentence about that provision
    ("Section 37 (1) of the Principal Act is amended") and not as a heading ("Article 12 - Tariffs")."""
    word = WORD.match(words)[0]
    if word.isupper():  # printed as a heading, whatever a misread number after it looks like
        return False
    rest = words[len(word) :]
    after = rest[ORDINAL.match(rest).end() :]
    pinpoint = PINPOINT.match(after)
    after = after[pinpoint.end() :] if pinpoint else after
    first = next(iter(after.split("\n")[0].strip()), "")
    return first.islower() or first == "," or bool(pinpoint and not first)


def _columns(markers):
    """The markers that number a table's columns: "(1)", "(2)", "(3)" … along one row."""
    rows = {}
    for index, marker in enumerate(markers):
        if marker["role"] == "table":
            rows.setdefault((marker["page"], marker["unit"], marker["detail"][0]), []).append(index)
    found = set()
    for row in rows.values():
        numbers = [markers[i]["label"].strip("().") for i in row]
        if len(row) >= TOGETHER and numbers == [str(n + 1) for n in range(len(row))]:
            found.update(row)
    return found


def _figure(label):
    """The number a printed label names ("97." is 97), or None."""
    found = re.fullmatch(r"(\d+[A-Z]{0,2})\.?", (label or "").strip())
    return found[1] if found else None


def _aside(marker, owner, text, running):
    """Why a printed marker needs no answer, or None where a reviewer should look."""
    shape = _shape(marker["label"])
    if shape is None:
        return "words in brackets"
    if shape == "word" and _refers(marker["snippet"]):
        return "references to a provision"
    if shape == "word" and marker["snippet"] in running:
        return "running headings"
    if owner is None:
        return None
    before = text.serialized.text.encode()[owner.start : marker["byte"]].decode()
    if re.search(r"\(\w{1,4}\)[”\"]?\s*(?:[-–—,]|and|or|to)\s*[“\"]?$", before):
        # "for paragraphs (d) - (h)", "subsections (7) and (8)"
        return "references to a provision"
    if shape != "word" and owner.kind == "article" and text.rules_id in ARTICLES_ONLY:
        return "items listed inside an article"
    inside = owner
    while inside:
        if inside.kind == "quotation":
            return "quoted words"
        inside = inside.parent
    if shape != "word" and marker["status"] == "possible quotation" and owner.start != marker["byte"]:
        rest = text.serialized.text.encode()[marker["byte"] : owner.end].decode()
        if re.search(r"[”»\"]", rest):  # the quotation ends in the same provision: nothing starts in it
            return "quoted words"
    return None


def _marker(index, marker, nodes, followups, missing):
    owner = nodes.get(marker["owner"])
    where = named(owner)
    label, page, status = marker["label"], marker["page"], marker["status"]
    # A provision that starts exactly at the marker: the thing to mark as quoted words, if it is.
    begins = owner is not None and marker["byte"] is not None and owner.start == marker["byte"]
    if status == "possible quotation" and begins:
        kind = "possible_quotation"
        words = (
            f"“{label}” on page {page} starts {where} inside quotation marks. "
            "It may be quoted words, not a provision of this text."
        )
        choices = ("mark_quotation", "keep_inside", "refer")
    elif status == "possible quotation":
        kind = "possible_quotation"
        words = (
            f"“{label}” on page {page} is inside quotation marks in {where}, and the quotation is not closed. "
            "Check where the quoted words end."
        )
        choices = ("edit_page", "keep_inside", "refer")
    elif status == "check on page":
        kind = "marker_without_place"
        words = (
            f"“{label}” on page {page} is {'in a table' if marker['role'] == 'table' else 'not in the text as read'}. "
            "If it numbers a provision, set those lines as text in the page editor."
        )
        choices = ("keep_inside", "edit_page", "refer")
    elif marker["snippet"].strip() == label:
        kind = "number_inside_provision"
        words = (
            f"The printed number “{label}” on page {page} stands at the end of {where}, with no words after it. "
            "It probably begins the next passage: move it there in the page editor."
        )
        choices = ("edit_page", "keep_inside", "refer")
    else:
        kind = "number_inside_provision"
        words = (
            f"The printed number “{label}” on page {page} is inside {where}, not at the start of a provision."
        )
        choices = ("start_here", "edit_page", "keep_inside", "refer")
    expected = _figure(label) in missing
    if expected:  # good evidence that a provision was read into something else
        words += " The contents list has this number."
        if choices[0] == "keep_inside":
            choices = ("edit_page", "keep_inside", "refer")
    state, task, referred_by = "open", None, None
    for item in followups:
        if item.get("file_changed") or not any(same_marker(m, marker) for m in item.get("markers") or ()):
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
        "markers": [index],
        "label": label,
        "node": marker["owner"] if begins else None,
        "expected": expected,
        "warning": None,
        "starts": [],
        "members": [],
        "task": task,
        "referred_by": referred_by,
        "blocks_approval": state == "referred",  # an open referral stops a new approval
        # A referral is closed by a second reviewer, never by the one who made it.
        "choices": list(choices) if state == "open" else ["close_referral"],
    }


def _joined_contents(text, item):
    """The pages of a contents list read as one paragraph, where that is why the contents were taken to end:
    its entries then pass for sections of the law, and the sections themselves for something else."""
    leaves = [leaf for leaf in text.serialized.leaves if leaf.role == "text"]
    at = next((i for i, leaf in enumerate(leaves) if (leaf.page, leaf.unit) == (item.page, item.unit)), None)
    found, pages = at, []
    while found is not None:
        near = range(found, min(found + 4, len(leaves)))
        found = next((i for i in near if page_hints.joined_items(leaves[i].text, numbers_only=True)), None)
        if found is not None:
            pages.append(leaves[found].page)
            found += 1
    return sorted(set(pages))


def _warnings(text, nodes, looked):
    """The structure reader's own warnings and errors. A warning marked as looked at, here or on the
    document's page, is settled: the page prints it as the text has it."""
    spans = {}
    for leaf in text.serialized.leaves:
        spans.setdefault((leaf.page, leaf.unit), (leaf.start, leaf.end))
    found = [(item, None) for item in text.errors]
    found += [
        (item, key) for item, key in zip(text.warnings, looks.keys(text), strict=True) if key not in looked
    ]
    # The first of several repeated numbers is said twice: once for the text, once for itself.
    repeated = {(i.page, i.unit) for i, _ in found if i.code == "repeated_locator"}
    seen = set()
    for item, key in found:
        same = _id("text", item.code, item.page, item.unit, item.message)
        if item.code not in STRUCTURAL or same in seen:
            continue
        if item.code == "repeated_provision" and (item.page, item.unit) in repeated:
            continue
        seen.add(same)
        start, end = spans.get((item.page, item.unit), (None, None))
        message = spoken(item.message, nodes)
        message = message if message.endswith("?") else message.rstrip(".") + "."
        choices = [c for c in STRUCTURAL[item.code] if c != "edit_page" or item.page is not None]
        page, sentence = item.page, message if item.page is None else f"Page {item.page}: {message}"
        joined = _joined_contents(text, item) if item.code == "contents_unclosed" else []
        if joined:
            page, choices = joined[0], ["edit_page", "mark_range"]
            where = f"page {joined[0]}" if len(joined) == 1 else "pages " + " and ".join(map(str, joined))
            sentence = (
                f"The contents list on {where} was read as one paragraph, so its entries are taken for the law's "
                "sections. Split it into lines in the page editor; the sections are then read again."
            )
        if key:
            choices.insert(1, "as_printed")
        yield {
            "id": same,
            "kind": item.code,
            "state": "open",
            "sentence": sentence,
            "page": page,
            "unit": item.unit,
            "start_byte": start,
            "end_byte": end,
            "owner": None,
            "markers": [],
            "label": None,
            "node": None,
            "expected": False,
            "warning": key,
            "starts": [],
            "members": [],
            "task": None,
            "referred_by": None,
            "blocks_approval": item.level == "error",
            "choices": choices,
        }


def _pages(issues):
    first, last = issues[0]["page"], issues[-1]["page"]
    return f"page {first}" if first == last else f"pages {first} to {last}"


def _together(issues, nodes):
    """One issue for several with one cause, each still there to be opened on its own (`members`)."""
    first, count = issues[0], len(issues)
    kind, where = first["kind"], _pages(issues)
    if first["markers"]:
        labels = f"“{first['label']}” to “{issues[-1]['label']}”"
        if kind == "marker_without_place":
            words = (
                f"The table on {where} has {count} printed numbers, {labels}. "
                "If they number provisions, set those lines as text in the page editor."
            )
            choices = ["keep_inside", "edit_page"]
            wanted = [f"“{i['label']}”" for i in issues if i["expected"]]
            if wanted:
                words += f" The contents list has {', '.join(wanted)}."
                choices.reverse()
        else:
            words = (
                f"{count} printed numbers, {labels}, are inside {named(nodes.get(first['owner']))} on {where}. "
                "If they begin provisions, give each its own line in the page editor."
            )
            choices = ["edit_page", "keep_inside"]
        if all(i["starts"] for i in issues):  # each can be started where it stands
            return _row(issues, words, ["show_each", *choices])
    else:
        said = first["sentence"].split(": ", 1)[-1]
        if kind == "repeated_locator":
            words = (
                f"{count} provisions on {where} have a number the text already used. A contents list may have "
                f"been read as the body, or another document's text is inside this one. The first: {said}"
            )
            choices = ["mark_range", "edit_page"]
        else:
            words = f"{count} passages on {where} have the same problem. {said}"
            choices = [c for c in first["choices"] if c != "as_printed"]
    return _row(issues, words, [*choices, "show_each"])


def _row(issues, words, choices):
    first = issues[0]
    return first | {
        "id": _id("together", *(i["id"] for i in issues)),
        "sentence": words[0].upper() + words[1:],
        "markers": [n for i in issues for n in i["markers"]],
        "node": None,
        "warning": None,
        "blocks_approval": any(i["blocks_approval"] for i in issues),
        "choices": choices,
        "starts": [],
        "members": issues,
    }


def _grouped(issues, nodes):
    """`issues`, in reading order, with those of one cause in a row as one. A row is broken by an issue
    of its own sort elsewhere, never by one of another sort printed between them."""
    rows, last = [], {}
    for issue, after in zip_longest(issues, issues[1:]):
        table = issue["kind"] == "marker_without_place"
        if issue["state"] != "open" or issue["node"]:
            rows.append([issue])
            continue
        if not issue["markers"] and issue["kind"] not in REPEATING:
            rows.append([issue])
            continue
        sort = "marker" if issue["markers"] else issue["kind"]
        # A number that can start a section is a question of its own among the items of a list, but not
        # where it is the first of a run of them ("2." to "35.", a contents list read as the body).
        run = after and after["owner"] == issue["owner"] and (after["label"] or "")[:1].isdigit()
        begins = issue["starts"][:1] == ["section"] and not run
        same = (issue["kind"], issue["owner"], begins, (issue["page"], issue["unit"]) if table else None)
        if sort in last and last[sort][0] == same:
            last[sort][1].append(issue)
        else:
            row = [issue]
            rows.append(row)
            last[sort] = (same, row)
    for row in rows:
        # The numbers of one table are always one question.
        if len(row) >= (2 if row[0]["kind"] == "marker_without_place" else TOGETHER):
            yield _together(row, nodes)
        else:
            yield from row


def _order(issue):
    unit = -1 if issue["unit"] is None else issue["unit"]
    return issue["page"] or 0, unit, issue["start_byte"] or 0, not issue["markers"]


def _read(text, markers):
    """The markers still to be looked at, and how many of each sort are set aside."""
    nodes = {n.locator: n for n in text.structure.nodes}
    pages = {}
    for marker in markers:
        pages.setdefault(marker["snippet"], set()).add(marker["page"])
    running = {words for words, on in pages.items() if len(on) >= RUNNING}
    columns = _columns(markers)
    kept, aside = [], Counter()
    for index, marker in enumerate(markers):
        if marker["status"] in SETTLED:
            continue
        why = (
            "column numbers"
            if index in columns
            else _aside(marker, nodes.get(marker["owner"]), text, running)
        )
        if why:
            aside[why] += 1
        else:
            kept.append((index, marker))
    return nodes, kept, aside


def set_aside(text, markers):
    """How many printed markers of each sort the list leaves out, so that nothing is left out unsaid."""
    return dict(_read(text, markers)[2].most_common())


def listed(text, markers, followups, looked=frozenset()):
    """Unsettled issues in reading order. `markers` is structure_inventory.compare's answer for `text`;
    `looked`, the keys of the warnings a person has marked as looked at (workbench.looks)."""
    nodes, kept, _ = _read(text, markers)
    warned = list(_warnings(text, nodes, looked))
    missing = {
        _figure(n.label): n for n in nodes.values() if n.kind == "contents_entry" and n.target not in nodes
    }
    missing.pop(None, None)
    # A passage already said to be in no provision is not asked about again for the numbers in it.
    lost = {(i["page"], i["unit"]) for i in warned if i["kind"].startswith("outside_")}
    found = []
    for index, marker in kept:
        if (marker["page"], marker["unit"]) in lost:
            continue
        issue = _marker(index, marker, nodes, followups, missing)
        if not issue:
            continue
        if "start_here" in issue["choices"]:
            kinds = _levels(marker["label"], nodes.get(marker["owner"]))
            issue["starts"] = structure_changes.starts(text, marker["byte"], kinds)
            if not issue["starts"]:
                issue["choices"].remove("start_here")
        found.append(issue)
    # A contents entry that opens nothing because its number was read into another passage: the number is
    # what is to be settled, and the entry finds its provision once it is.
    leaves = text.serialized.leaves
    waiting = [missing[_figure(i["label"])] for i in found if i["expected"]]
    entries = {(leaves[n.leaves[0]].page, leaves[n.leaves[0]].unit) for n in waiting if n.leaves}
    found += [i for i in warned if i["kind"] != "contents_unmatched" or (i["page"], i["unit"]) not in entries]
    return list(_grouped(sorted(found, key=_order), nodes))


def _levels(label, owner):
    """The levels a printed number like this can have, the usual one first."""
    if _shape(label) == "word":
        return ()  # an article, a schedule: no correction on this screen starts one
    if label[0].isdigit():
        return ("section",)
    if label[1].isdigit():
        return ("subsection", "subparagraph")
    if ROMAN.fullmatch(label.strip("().")) and owner and owner.kind in ("paragraph", "subparagraph"):
        return ("subparagraph", "paragraph")
    return ("paragraph", "subparagraph")
