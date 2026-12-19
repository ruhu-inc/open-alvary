"""Independent reading of reviewed units. A marker invites inspection, never automatic promotion."""

import re
from bisect import bisect_right

from workbench.serialize import clean, unit_words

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
                                }
                            )
                        last = pos
                    _advance(quotes, line[last:])
                    offset += len(line[last:].encode()) + 1
    return found


def compare(markers, text):
    """Join after enumeration, leaving ambiguous cell and page-join coordinates unresolved."""
    leaves = {
        (u.page, u.unit, u.role, u.note if u.role == "note" else None): u for u in text.serialized.leaves
    }
    nodes = sorted(text.structure.nodes, key=lambda n: n.start)
    starts = [n.start for n in nodes]
    result = []
    for marker in markers:
        leaf = leaves.get(
            tuple(marker[k] for k in ("page", "unit", "role"))
            + (marker["detail"] if marker["role"] == "note" else None,)
        )
        at = None
        if leaf and marker["role"] != "table" and not leaf.joined:
            at = leaf.start + marker["offset"]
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
