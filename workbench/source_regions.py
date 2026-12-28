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
VERSION = "oa-source-1"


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
        given = Counter("".join(_page_words(page) for page in final))
        written = Counter(_solid(serialized.text))
        lost, added = given - written, written - given
        joins = sum(len(leaf.joined) for leaf in serialized.leaves)
        hyphens = set(lost) <= set(HYPHENS) and sum(lost.values()) <= joins
        if added or (lost and not hyphens):
            message = (
                "The text does not have exactly the reviewed words. This is a fault to report, not to edit."
            )
            found.append(Issue("error", "words_not_reconciled", None, None, message))
    return found


def _spans(serialized) -> dict[tuple[int, int], list[list[int]]]:
    spans = defaultdict(list)
    for leaf in serialized.leaves:
        for place in [(leaf.page, leaf.unit), *leaf.joined]:
            spans[tuple(place)].append([leaf.start, leaf.end])
    return spans


def _aligned(source: list[list[str]], units: list[list[str]]) -> list[tuple[int, list[int]]]:
    """For each source region: how many of its words are still there, and in which units, in order."""
    here = [(i, word) for i, words in enumerate(source) for word in words]
    there = [(i, word) for i, words in enumerate(units) for word in words]
    kept, places = Counter(), defaultdict(set)
    matcher = SequenceMatcher(None, [w for _, w in here], [w for _, w in there], autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        for step in range(size):
            region = here[a + step][0]
            kept[region] += 1
            places[region].add(there[b + step][0])
    # A region set in another place (a margin note moved beside its section) is out of order, not gone:
    # all its words stand together among the words nothing else accounts for.
    taken = {b + step for _, b, size in matcher.get_matching_blocks() for step in range(size)}
    for region, words in enumerate(source):
        for at in range(len(there) - len(words) + 1) if words and not kept[region] else ():
            run = range(at, at + len(words))
            if taken.isdisjoint(run) and [there[i] for i in run] == [(there[at][0], w) for w in words]:
                taken.update(run)
                kept[region], places[region] = len(words), {there[at][0]}
                break
    return [(kept[i], sorted(places[i])) for i in range(len(source))]


def _said(node: dict) -> str:
    return " ".join(filter(None, _parts(content.read_units({"nodes": [node]})[0])))


def _furniture(node: dict) -> str:
    return clean(str(node.get("text") or ""))


def manifest(document: dict, reading: dict, final: list[dict], text, provenance: dict | None = None) -> dict:
    """The record of one build: its inputs and every region's outcome. Private: never published."""
    spans, raw = _spans(text.serialized), text.serialized.text.encode()
    pages = []
    for page, now in zip(reading["pages"], final, strict=True):
        nodes = page["nodes"]
        printed = [i for i, node in enumerate(nodes) if node["kind"] != "furniture"]
        said = {i: _said(nodes[i]) for i in printed}
        units = [" ".join(_parts(unit)).split() for unit in now["units"]]
        moved = dict(zip(printed, _aligned([said[i].split() for i in printed], units), strict=True))
        regions = []
        for i, node in enumerate(nodes):
            if i not in moved:
                regions.append({"region": i, "outcome": "furniture", "words": _furniture(node)[:200]})
                continue
            total, (kept, reached) = len(said[i].split()), moved[i]
            outcome = "in_text" if kept == total else "changed" if kept else "left_out"
            row = {"region": i, "outcome": outcome, "units": reached}
            row["spans"] = [
                [*span, hashlib.sha256(raw[span[0] : span[1]]).hexdigest()[:16]]
                for unit in reached
                for span in spans.get((now["page"], unit), [])
            ]
            if outcome == "left_out":
                row["words"] = said[i][:200]
            regions.append(row)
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
