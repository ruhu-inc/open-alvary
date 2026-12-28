"""What became of every region read from a document's pages (S1, S7.2).

Each region of the machine reading has one outcome: it is in the text, changed in review, left out in
review, or left out as page furniture. The manifest names the pages, the regions and the bytes of the
text each one reached; the same inputs always give the same manifest. The checks here compare the
reviewed units with the text directly, and never ask the structure reader."""

import hashlib
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from workbench import content
from workbench.serialize import Issue, clean

HYPHENS = "-\u00ad\u2010\u00ac"  # all that joining a paragraph over a page may take out of the words
REPEATED_FROM = 200  # characters: shorter pages (a stamp, "SCHEDULE") may well be printed twice
VERSION = "oa-source-2"  # 2: each region has its own bytes, and what was dropped from it is named


def _solid(words: str) -> str:
    return re.sub(r"\s+", "", clean(words))


def _parts(unit: dict) -> list[str]:
    """Every string of a unit a reader is given."""
    own = (
        [unit.get("caption") or "", *(cell for row in unit.get("rows") or [] for cell in row)]
        if unit.get("kind") == "table"
        else [unit.get("marker") or "", unit.get("text") or ""]
    )
    return [*own, *(unit.get("notes") or [])]


def _page_words(page: dict) -> str:
    return "".join(_solid(part) for unit in page["units"] for part in _parts(unit))


def issues(final: list[dict], serialized) -> list[Issue]:
    """Pages with no words, pages with another's words, and any reviewed word the text does not have."""
    found, seen = [], {}
    for page in final:
        words, number = _page_words(page), page["page"]
        if not words:
            if not page.get("revision"):  # a reviewer who saved the page empty has seen that it is
                found.append(
                    Issue(
                        "warning",
                        "page_without_words",
                        number,
                        None,
                        "No words were read on this page: check that it is blank",
                    )
                )
        elif len(words) >= REPEATED_FROM and words in seen:
            message = f"This page has the same words as page {seen[words]}: printed twice, or scanned twice?"
            found.append(Issue("warning", "page_repeated", number, None, message))
        seen.setdefault(words, number)
    if not serialized.errors:  # what they name is already said to be left out
        where = _not_as_reviewed(final, serialized)
        if where is not None:
            message = (
                "The text does not have exactly the reviewed words. This is a fault to report, not to edit."
            )
            found.append(Issue("error", "words_not_reconciled", *where, message))
    return found


def _reviewed(final: list[dict]) -> list[tuple[int, int, str, dict]]:
    """Every string a reader is to be given, in the order of the pages: (page, unit, words, its unit)."""
    out = []
    for page in sorted(final, key=lambda p: p["page"]):
        for index, unit in enumerate(page["units"]):
            if unit.get("kind") == "table":
                cells = " ".join(clean(cell) for row in unit.get("rows") or [] for cell in row)
                parts = [clean(unit.get("caption") or ""), cells]
            else:
                notes = [clean(note) for note in unit.get("notes") or []]
                parts = [*notes, f"{clean(unit.get('marker') or '')} {clean(unit.get('text') or '')}"]
            out += [(page["page"], index, " ".join(p.split()), unit) for p in parts if p.split()]
    return out


def _not_as_reviewed(final: list[dict], serialized) -> tuple[int | None, int | None] | None:
    """Where the text first differs from the reviewed words, word by word and in order, or None. Each block of
    the text is read from its own bytes and compared with the words of the units it names: the same letters in
    another order, a figure turned round or two words run together are not the same words (C09)."""
    raw, reviewed, between = serialized.text.encode(), iter(_reviewed(final)), 0
    for leaf in serialized.leaves:
        written = " ".join(raw[leaf.start : leaf.end].decode(errors="replace").split())
        if raw[between : leaf.start].strip():
            return leaf.page, leaf.unit
        between = leaf.end
        if not written and leaf.role == "table":  # a table of marked or empty cells
            continue
        page, unit, words, _ = next(reviewed, (None, None, None, None))
        if (page, unit) != (leaf.page, leaf.unit):
            return leaf.page, leaf.unit
        for place in leaf.joined:
            page, unit, more, how = next(reviewed, (None, None, "", {}))
            if (page, unit) != tuple(place):
                return leaf.page, leaf.unit
            if how.get("dehyphenate") and words[-1:] in tuple(HYPHENS):
                words = words[:-1] + more
            else:
                words += more if how.get("keep_hyphen") else f" {more}"
        if words != written:
            return leaf.page, leaf.unit
    left = next(reviewed, None)
    if raw[between:].strip() or left:
        return (left[0], left[1]) if left else (None, None)
    return None


def _words(value: str, start: int = 0) -> list[list[int]]:
    """Where each word of a string stands, in bytes."""
    at, out = start, []
    for piece in re.findall(r"\s+|\S+", value):
        size = len(piece.encode())
        if not piece.isspace():
            out.append([at, at + size])
        at += size
    return out


def _spans(serialized) -> dict[tuple[int, int], list[list[int]]]:
    """Where each word of every reviewed unit stands in the text, in the order of _parts (margin notes last)."""
    raw, spans, notes = serialized.text.encode(), defaultdict(list), defaultdict(list)
    for leaf in serialized.leaves:
        edges = [0, *leaf.parts, leaf.end - leaf.start]
        for place, a, b in zip([(leaf.page, leaf.unit), *leaf.joined], edges, edges[1:], strict=False):
            piece = raw[leaf.start + a : leaf.start + b].decode(errors="replace")
            (notes if leaf.role == "note" else spans)[tuple(place)] += _words(piece, leaf.start + a)
    return {place: spans[place] + notes[place] for place in {*spans, *notes}}


def _aligned(source: list[list[str]], units: list[list[str]]) -> list[list[tuple[int, int]]]:
    """For each source region, its words that are still there: (unit, which word of it), in order."""
    here = [(i, word) for i, words in enumerate(source) for word in words]
    there = [(i, n, word) for i, words in enumerate(units) for n, word in enumerate(words)]
    places = defaultdict(set)
    matcher = SequenceMatcher(None, [w for _, w in here], [w for *_, w in there], autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        for step in range(size):
            places[here[a + step][0]].add(there[b + step][:2])
    # A region set in another place (a margin note moved beside its section) is out of order, not gone:
    # all its words stand together among the words nothing else accounts for.
    taken = {b + step for _, b, size in matcher.get_matching_blocks() for step in range(size)}
    for region, words in enumerate(source):
        for at in range(len(there) - len(words) + 1) if words and not places[region] else ():
            run = range(at, at + len(words))
            if taken.isdisjoint(run) and [(there[i][0], there[i][2]) for i in run] == [
                (there[at][0], w) for w in words
            ]:
                taken.update(run)
                places[region] = {there[i][:2] for i in run}
                break
    return [sorted(places[i]) for i in range(len(source))]


def _own_words(moved: dict[int, list[tuple[int, int]]], units: list[list[str]]) -> dict[int, dict[int, list]]:
    """Each region's own runs of words in the units it reached: {region: {unit: [[first, last], …]}}. Two
    parts of the original joined into one paragraph each keep their own place in it. A word review put in
    belongs to the part it follows."""
    owner = {place: region for region, places in moved.items() for place in places}
    out: dict[int, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for unit, words in enumerate(units):
        owners = [owner.get((unit, n)) for n in range(len(words))]
        last = next((o for o in owners if o is not None), None)
        for n, found in enumerate(owners):
            before, last = last, last if found is None else found
            if last is None:
                break
            runs = out[last][unit]
            if runs and before == last:
                runs[-1][1] = n
            else:
                runs.append([n, n])
    return out


DROPPED_RUN = 3  # words missing in a row from a part that is otherwise there: more than a correction


def _dropped(said: list[str], units: list[list[str]], reached: list[int]) -> str:
    """The longest run of a part's words that review took out, with nothing or far less in place of it."""
    now = [word for unit in reached for word in units[unit]]
    everywhere = f" {' '.join(word for unit in units for word in unit)} "
    runs = [
        " ".join(said[a:b])
        for how, a, b, c, d in SequenceMatcher(None, said, now, autojunk=False).get_opcodes()
        if how in ("delete", "replace") and (b - a) - (d - c) >= DROPPED_RUN
    ]
    return max((run for run in runs if f" {run} " not in everywhere), key=len, default="")


def _said(node: dict) -> str:
    return " ".join(filter(None, _parts(content.read_units({"nodes": [node]})[0])))


def _furniture(node: dict) -> str:
    return clean(str(node.get("text") or ""))


def _lost(page: dict) -> str:
    """The words another reader found on a page the layout read as empty (KF-GP-01), or ""."""
    for flag in page.get("flags") or []:
        if flag.get("kind") == "page_lost":
            read = (t for t in (flag.get("checks") or {}).values() if isinstance(t, str) and t.strip())
            return " ".join(next(read, str(flag.get("primary") or "words were read here")).split())
    return ""


def _outcomes(page: dict, now: dict) -> list[dict]:
    """What became of each region of one page: its outcome, the units it is in and its own words in them."""
    nodes = page["nodes"]
    printed = [i for i, node in enumerate(nodes) if node["kind"] != "furniture"]
    said = {i: _said(nodes[i]) for i in printed}
    units = [" ".join(_parts(unit)).split() for unit in now["units"]]
    moved = dict(zip(printed, _aligned([said[i].split() for i in printed], units), strict=True))
    runs, out = _own_words(moved, units), []
    for i, node in enumerate(nodes):
        if i not in moved:
            out.append({"region": i, "outcome": "furniture", "words": _furniture(node)[:200]})
            continue
        total, kept = len(said[i].split()), len(moved[i])
        outcome = "in_text" if kept == total else "changed" if kept else "left_out"
        row = {"region": i, "outcome": outcome, "units": sorted({unit for unit, _ in moved[i]})}
        row["runs"] = runs.get(i, {})
        if outcome == "left_out":
            row["words"] = said[i][:200]
        elif outcome == "changed" and (dropped := _dropped(said[i].split(), units, row["units"])):
            row["dropped"] = dropped[:200]  # the part is there, and some of its words are not
        out.append(row)
    if (lost := _lost(page)) and not any(units):
        # The page has no part of its own to follow: saved empty, it is words left out, not a blank page.
        out.append({"region": len(out), "outcome": "left_out", "units": [], "runs": {}, "words": lost[:200]})
    return out


LEFT_OUT = "left_out"
# Why words of the original are not in the text. Words of the law are put back: that is no reason here.
REASONS = {
    "not_printed": "Nothing like it is printed there: the machine misread the page",
    "not_law": "It is printed, but is no part of the law: a stamp, a header, a handwritten mark",
    "elsewhere": "It is in the text already, in another place",
}


def left_out(reading: dict, final: list[dict]) -> list[Issue]:
    """Words read from the original that review took out, one issue for each part: a person says why each is
    not in the text, or puts it back, before the document can be approved (C08)."""
    found = []
    for page, now in zip(reading["pages"], final, strict=True):
        if not now.get("revision"):
            continue
        for row in _outcomes(page, now):
            words = row["words"] if row["outcome"] == "left_out" else row.get("dropped") or ""
            if re.search(r"\w", words):  # rules and dots are no words
                found.append(Issue("warning", LEFT_OUT, now["page"], None, f"Not in the text: “{words}”"))
    return found


def manifest(document: dict, reading: dict, final: list[dict], text, provenance: dict | None = None) -> dict:
    """The record of one build: its inputs and every region's outcome. Private: never published."""
    places, raw = _spans(text.serialized), text.serialized.text.encode()
    pages = []
    for page, now in zip(reading["pages"], final, strict=True):
        regions = _outcomes(page, now)
        for row in regions:
            if "runs" not in row:
                continue
            row["spans"] = []
            for unit, runs in sorted(row.pop("runs").items()):
                at = places.get((now["page"], unit), [])
                for first, last in runs:
                    if last < len(at):
                        a, b = at[first][0], at[last][1]
                        row["spans"].append([a, b, hashlib.sha256(raw[a:b]).hexdigest()[:16]])
        pages.append({"page": now["page"], "revision": now.get("revision", 0), "regions": regions})
    out = {
        "version": VERSION,
        "document": document["id"],
        "language": document.get("language"),
        "type": document.get("document_type") or document.get("type"),
        "file_sha256": (provenance or {}).get("sha256"),
        "reading": reading.get("input_sha256"),
        "readers": {"primary": reading.get("primary"), "checks": reading.get("checks")},
        "profile": text.profile_id,
        "rules": text.rules_id,
        "text_sha256": text.text_sha256,
        "structure_sha256": text.structure_sha256,
        "pages": pages,
    }
    return out | {"digest": hashlib.sha256(content.canonical_json(out).encode()).hexdigest()}


def summary(document: dict, made: dict, serialized_issues: list[Issue]) -> dict:
    """What a reviewer or approver is told: how much is in the text, and each thing that is not."""
    counts = Counter(r["outcome"] for page in made["pages"] for r in page["regions"])
    furniture, left = defaultdict(list), []
    for page in made["pages"]:
        for region in page["regions"]:
            if region["outcome"] == "furniture" and region["words"]:
                # "Page 3" and "Page 4" are one running foot.
                furniture[re.sub(r"\d+", "#", region["words"])].append((page["page"], region["words"]))
            elif region["outcome"] == "left_out" and region["words"]:
                left.append({"page": page["page"], "words": region["words"]})
            elif region.get("dropped"):
                left.append({"page": page["page"], "words": region["dropped"], "part": True})
    first, last = (document.get("pages") or [None, None])[:2]
    read = {page["page"] for page in made["pages"]}
    return {
        "digest": made["digest"],
        "pages": len(made["pages"]),
        "counts": {k: counts[k] for k in ("in_text", "changed", "left_out", "furniture")},
        "left_out": left,
        "furniture": [
            {"words": found[0][1], "pages": [n for n, _ in found]}
            for found in sorted(furniture.values(), key=lambda found: (-len(found), found[0][0]))
        ],
        # A Gazette prints other languages and other instruments between: these pages belong to them.
        "other_pages": [n for n in range(first, last + 1) if n not in read] if first and last else [],
        "checks": [
            {"code": issue.code, "page": issue.page, "message": issue.message}
            for issue in serialized_issues
            if issue.code in ("page_without_words", "page_repeated", "words_not_reconciled")
        ],
    }
