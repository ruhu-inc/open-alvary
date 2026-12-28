"""Independent reading of reviewed units. A marker invites inspection, never automatic promotion."""

import re
from bisect import bisect_right
from hashlib import sha256

from workbench.serialize import Issue, clean, unit_words

TOKEN = re.compile(
    r"(?<!\S)[“‘«\"']?(?P<label>\d{1,8}[A-Z]{0,2}\.|\(\w{1,8}\)|[a-zA-Z][.)]|"
    r"(?i:section|article|art\.|part|chapter|chapitre|titre|schedule|annex(?:e)?|appendix|order|opinion)"
    r"(?:[ \t]+[\w.-]+)?)(?=\s|$|[—–:])"
)
QUOTES = re.compile(r"[“”«»\"]|(?<!\w)[‘']|[’'](?!\w)")


def _regions(unit):
    if unit.get("kind") == "table":
        yield "caption", clean(unit.get("caption") or ""), None
        for row, cells in enumerate(unit.get("rows") or []):
            for column, value in enumerate(cells):
                yield "table", clean(value), [row, column]
    else:
        for i, note in enumerate(n for n in unit.get("notes") or [] if clean(n)):
            yield "note", clean(note), i
        yield "text", unit_words(unit), None


def _advance(quotes, chunk):
    for q in QUOTES.findall(chunk):
        if quotes and quotes[-1] == q:
            quotes.pop()
        elif q in "“«‘\"'":
            quotes.append({"“": "”", "«": "»", "‘": "’"}.get(q, q))


def scan(pages):
    """No input from a rules family, parser, serialized tree, warning list or audit policy."""
    found = []
    for page in sorted(pages, key=lambda p: p["page"]):
        for unit, item in enumerate(page["units"]):
            for role, words, detail in _regions(item):
                offset = 0
                quotes = []
                passage = sha256(words.encode()).hexdigest()[:16]

                for line_no, line in enumerate(words.split("\n"), 1):
                    last = 0
                    for match in TOKEN.finditer(line):
                        pos = match.start("label")
                        before = line[last : match.start()].rstrip()
                        _advance(quotes, line[last:pos])
                        offset += len(line[last:pos].encode())
                        if (not last and not before) or (before and before[-1] in ".!?:;–—-"):
                            found.append(
                                {
                                    "page": page["page"],
                                    "unit": unit,
                                    "role": role,
                                    "detail": detail,
                                    "line": line_no,
                                    "offset": offset,
                                    "label": match["label"],
                                    "snippet": line[pos : pos + 96],
                                    "quoted": bool(quotes),
                                    "passage": passage,  # the words it stands in: a decision is about them
                                }
                            )
                        last = pos
                    _advance(quotes, line[last:])
                    offset += len(line[last:].encode()) + 1
    return found


def compare(markers, text):
    """Join after enumeration, leaving a table's cells unresolved. A paragraph joined across a page break
    is one leaf: each page's part of it begins at a known byte, so a number in either has its place."""
    leaves = {}
    for u in text.serialized.leaves:
        leaves[u.page, u.unit, u.role, u.note if u.role == "note" else None] = u, u.start
        for (page, unit), begins in zip(u.joined, u.parts, strict=True):
            leaves[page, unit, "text", None] = u, u.start + begins
    nodes = sorted(text.structure.nodes, key=lambda n: n.start)
    starts = [n.start for n in nodes]
    result = []
    for marker in markers:
        leaf, begins = leaves.get(
            tuple(marker[k] for k in ("page", "unit", "role"))
            + (marker["detail"] if marker["role"] == "note" else None,),
            (None, None),
        )
        at = None
        if leaf and marker["role"] != "table":
            at = begins + marker["offset"]
        owner = None
        if at is not None:
            index = bisect_right(starts, at) - 1
            owner = nodes[index] if index >= 0 else None
            while owner and not owner.start <= at < owner.end:
                owner = owner.parent
        status = "check on page" if not owner else "inside passage"
        if owner:
            if owner.start == at:
                status = "at boundary"
            elif owner.label and owner.label.strip(". ") == marker["label"].strip(". ") and leaf.start == at:
                status = "label after opening material"
            ancestor = owner
            while ancestor:
                if ancestor.kind in ("quotation", "contents", "table", "notice", "opinion", "contents_entry"):
                    status = ancestor.kind
                    break
                ancestor = ancestor.parent
        if marker["quoted"]:
            status = "possible quotation"
        result.append(marker | {"byte": at, "owner": owner.locator if owner else None, "status": status})
    return result


NUMBER = re.compile(r"\d[\w.]*\w|\d")
NOT_THE_TEXT_ITSELF = ("quotation", "contents", "contents_entry", "notice", "opinion")


def _first_printed(number, words):
    """Where `words` first print `number` as a number of its own ("5" is not in "15", "5A", "5.1" or "1.5").
    Letters may stand right before it, as in "SOUS-TITRE4" and "R4." (C16, KF-H1-04)."""
    return re.search(rf"(?<!\d)(?<!\d\.){re.escape(number)}(?!\w|\.\d)", words, re.IGNORECASE)


def _elsewhere(entries, nodes):
    """Contents entries that open a provision out of the list's own order while another provision of the same
    kind and number stands where the list has it: title 1 of book 4 for title 1 of book 1 (S3, C10)."""
    lists = {}
    for entry in entries:
        lists.setdefault(entry.parent.locator if entry.parent else None, []).append(entry)
    alike = {}
    for node in nodes.values():
        number = NUMBER.search(node.label or "")
        if number and node.kind != "contents_entry":
            alike.setdefault((node.kind, number[0].casefold()), []).append(node)
    found = {}
    for listed in lists.values():
        places = [(e, nodes[e.target]) for e in sorted(listed, key=lambda e: e.start)]
        for i, (entry, target) in enumerate(places):
            number = NUMBER.search(target.label or "")
            low = places[i - 1][1].start if i else entry.end
            high = places[i + 1][1].start if i + 1 < len(places) else None
            if not number or low < target.start and (high is None or target.start < high):
                continue
            if any(
                other is not target and low < other.start and (high is None or other.start < high)
                for other in alike[target.kind, number[0].casefold()]
                if target.kind != "contents_entry"
            ):
                found[entry.locator] = "out of the order of the list, though the one it lists is in its place"
    return found


def _opening(raw, node):
    """The first printed line of a passage."""
    return raw[node.start : node.end].decode().strip().split("\n", 1)[0]


def _titled(entry, opening):
    """Whether a contents entry prints the title a passage opens with."""
    title = " ".join(re.findall(r"\w+", opening.casefold()))
    return bool(title) and f" {title} " in f" {' '.join(re.findall(r'\w+', entry.casefold()))} "


def destinations(serialized, root):
    """Printed contents entries whose stored destination is wrong (S3.1): it is quoted words or another
    list, or it does not print the entry's own number. The entry is compared with the words the
    destination covers, never with what the structure reader says of it, so a changed or misread
    destination is caught even where every menu and lookup still answers. An entry with no
    destination is another matter (contents_unmatched), and one with no figure is not judged."""
    raw = serialized.text.encode()
    nodes = {node.locator: node for node in root.walk()}
    found = []
    misplaced = _elsewhere(
        [n for n in nodes.values() if n.kind == "contents_entry" and n.target in nodes], nodes
    )
    for entry in nodes.values():
        target = nodes.get(entry.target) if entry.kind == "contents_entry" and entry.target else None
        if target is None:
            continue
        around = target
        while around and around.kind not in NOT_THE_TEXT_ITSELF:
            around = around.parent
        number = NUMBER.search(entry.label or "")
        why = None
        if around:
            why = "quoted words" if around.kind == "quotation" else "not a provision of this text"
        elif target is root:
            why = "the whole document"
        elif (
            number
            and not target.label
            and not _first_printed(number[0], _opening(raw, target))
            # Printed without its number, which the list gives it (number_from_contents): its title must be there.
            and not _titled(raw[entry.start : entry.end].decode(), _opening(raw, target))
        ):
            why = f"where “{number[0]}” is not the printed number"
        elif number and target.label and NUMBER.search(target.label):
            words = raw[target.start : target.end].decode()
            at = _first_printed(number[0], words)
            own = NUMBER.search(target.label)[0]
            if own.casefold() != number[0].casefold() or not at:
                why = f"where “{number[0]}” is not the printed number"
        why = why or misplaced.get(entry.locator)
        if why:
            leaf = serialized.leaves[entry.leaves[0]] if entry.leaves else None
            message = f"The contents list opens “{entry.label}” at {target.label or target.locator}, {why}"
            found.append(
                Issue("error", "contents_wrong", leaf and leaf.page, leaf.unit if leaf else None, message)
            )
    return found
