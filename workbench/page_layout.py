"""How a machine reading's units are laid out before anyone has reviewed them, for the families whose
structure rules tell it (Uganda's Acts and statutory instruments, the review pilots of December 2026).

Document AI reads the words; what it says of their layout varies from page to page for the same print.
These things are put right in the units the workbench opens a page with. No word is changed, and the only one
left out is a section's number put a second time in front of an item above its heading:

- A heading's number on the item before it. The check reading can print "9." a line early, and the number
  restored to "(3)" came back as "9. (3)" though "9. Compensatory claims" is the heading below: "(3)" again.
- Definitions run together. A run the gazette prints as paragraphs of its own ("… Cap. 84; “Authority”
  means …; “fund” means …") comes back as one; each definition becomes a unit of its own.
- Other lines run together. "(Under section …)" and "IN EXERCISE of …" are two paragraphs, the first centred; the
  signer's name and office are two lines at the right, apart from the paragraph they are run into.
- Roman numerals. "(i)", "(v)" and "(x)" are also letters, so on their own they are shown at the letters'
  level; those that structure.roman_items reads as roman numerals are set at the sub-paragraphs' level.
- The rank of a heading, by what the rules say it heads, as reviewers set it: 1 the title, 2 a part, chapter
  or schedule, 3 a section, 4 what a provision quotes and the contents list. Any other heading inside a division
  ranks below it; one in the front matter that is not the title keeps the reading's rank.
- The place of a numbered heading: printed at the left margin, where an unmarked heading is centred.

A page someone has saved is theirs: only units no one has reviewed are laid out here, each time a reading is
loaded, and the reading itself (its nodes, its flags, the hash a review is bound to) stays as it was made.
"""

import re

from workbench import serialize, structure

FAMILIES = (structure.UG_ACT, structure.UG_INSTRUMENT)
TITLE, DIVISION, PROVISION, INNER = 1, 2, 3, 4  # ranks of a heading
DIVISIONS = ("part", "chapter", "schedule")
BODY = {*DIVISIONS, "section", "quotation"}  # what a heading after the front matter is inside
ROMAN_LEVEL = 3  # the indent level of a sub-paragraph
# Where a definition may begin inside a unit: after the mark that ends the one before, or the words introducing
# the first, never after a comma ("In this section, “holder” means …" is one paragraph).
BREAK = re.compile(r"(?<=[;:.—–-])\s+(?=[“\"‘'])")
# A section's number and an item's, both restored to the item: "9. (3)", "44. (b)".
TWO_NUMBERS = re.compile(r"^(\d{1,3}[A-Z]{0,2})\.\s+(\(\w{1,5}\))$")
HEADING_NUMBER = re.compile(r"^[“\"‘']{0,2}(\d{1,3}[A-Z]{0,2})\.(?=\s|$|[—–-])")
# "(Under section 101 of the …) IN EXERCISE of the powers …".
MADE_UNDER = re.compile(r"^\((?:made\s+)?under\b", re.I)
ENABLING = re.compile(r"(?<=[).,;\]])\s*(?=IN\s+(?:THE\s+)?EXERCISE\b)")
SIGNATURE_WITHIN = 400  # a name and office are the last words of a unit: no more of it is searched
# A numbered heading, with the mark that opens a quotation before it: "5. Registration …", "“5. Registration …".
NUMBERED_HEADING = re.compile(r"^[“\"‘']{0,2}\d{1,3}[A-Z]{0,2}\.(?=\s|$|[—–-])")


def laid_out(document: dict, pages: list[dict]) -> list[dict]:
    """The pages ({"page", "units"}) as a reviewer should first see them; those of other families unchanged."""
    rules_id = structure.rules_for(document)
    if rules_id not in FAMILIES:
        return pages
    title = structure.DRAFTING[rules_id].title
    pages = [{**page, "units": apart(page["units"])} for page in pages]
    serialized = serialize.serialize(pages)
    built = structure.for_document(document, serialized, pages)
    units = {(page["page"], at): unit for page in pages for at, unit in enumerate(page["units"])}
    leaves = serialized.leaves
    romans = structure.roman_items([leaf.text if leaf.role == "text" else "" for leaf in leaves])
    for index in romans:
        units[leaves[index].page, leaves[index].unit]["level"] = ROMAN_LEVEL
    for node in built.root.walk():
        for index in node.leaves:
            leaf = leaves[index]
            unit = units[leaf.page, leaf.unit]
            if leaf.role == "text" and unit["kind"] == "heading":
                set_heading(unit, leaf.text, node, index == node.leaves[0], built.root, title)
    return pages


def numbers_in_place(units: list[dict], flags: list[dict]) -> tuple[list[dict], list[int]]:
    """The units, without a section's number in front of an item's where the next numbered heading on the page
    prints that number; and the places, among the page's words, of the numbers left out (content.page_flags counts
    words to place a flag). A number a flag is about stays where it is."""
    numbers = [
        HEADING_NUMBER.match(unit.get("text") or "") if unit["kind"] == "heading" else None for unit in units
    ]
    out, moved, at = [], [], 0
    for index, unit in enumerate(units):
        both = TWO_NUMBERS.match(unit.get("marker") or "")
        following = next((number[1] for number in numbers[index + 1 :] if number), None)
        flagged = any(flag["tokens"][0] <= at < flag["tokens"][1] for flag in flags)
        if both and both[1] == following and not flagged:
            unit = {**unit, "marker": both[2]}
            moved.append(at)
        out.append(unit)
        at += word_count(units[index])
    return out, moved


def word_count(unit: dict) -> int:
    """A unit's words as the editor counts them (editor.js, tokenMap)."""
    if unit["kind"] == "table":
        return sum(len(words.split()) for words in [unit.get("caption") or "", *sum(unit["rows"], [])])
    return sum(
        len(words.split()) for words in [unit.get("marker") or "", unit["text"], *(unit.get("notes") or [])]
    )


def apart(units: list[dict]) -> list[dict]:
    """The units, each paragraph run into the one before in a unit of its own."""
    out = []
    for unit in units:
        # The editor finds a flag by counting words, a unit's margin notes after its own: one with notes stays whole.
        whole = unit["kind"] not in ("paragraph", "list_item") or bool(unit.get("notes"))
        places = {} if whole else paragraphs_in(unit["text"])  # where each begins, and its alignment
        if not places:
            out.append(dict(unit))
            continue
        text, marks = unit["text"], unit.get("marks") or []
        places = {0: None, **places}
        starts = sorted(places)
        for start, end in zip(starts, [*starts[1:], len(text)], strict=True):
            words = text[start:end].rstrip()
            if start == 0:  # the first keeps the printed number and the level
                piece = {**unit, "text": words}
                piece.pop("marks", None)
            else:
                piece = {"kind": "paragraph", "text": words}
            kept = [
                {**mark, "start": mark["start"] - start, "end": mark["end"] - start}
                for mark in marks
                if start <= mark["start"] and mark["end"] <= start + len(words)
            ]
            if kept:
                piece["marks"] = kept
            if places[start]:
                piece["align"] = places[start]
            out.append(piece)
    return out


def paragraphs_in(text: str) -> dict[int, str | None]:
    """Where the paragraphs inside a unit's words begin, each with its alignment where the print has one."""
    places: dict[int, str | None] = dict.fromkeys(definitions_in(text))
    if MADE_UNDER.match(text) and (enabling := ENABLING.search(text)):
        places |= {0: "center", enabling.end(): None}
    if signed := structure.UG_SIGNED.search(text, max(0, len(text) - SIGNATURE_WITHIN)):
        places |= {signed.start("name"): "right", signed.start("office"): "right"}
    return places


def definitions_in(text: str) -> list[int]:
    """Where the definitions inside a unit's words begin. None where the words are an amendment that quotes them
    ("(a) by inserting the following definitions— ““copy” means …"): what it quotes stays with it."""
    if structure.UG_AMENDS_INLINE.search(text):
        return []
    return [
        found.end() for found in BREAK.finditer(text) if structure.UG_DEFINITION.match(text[found.end() :])
    ]


def set_heading(
    unit: dict, text: str, node: structure.Node, first: bool, root: structure.Node, title: re.Pattern
) -> None:
    numbered = bool(NUMBERED_HEADING.match(text))
    inside = {above.kind for above in ancestors(node)}
    if "contents" in inside:
        unit["rank"] = PROVISION if node.kind == "contents" else INNER  # its own heading; what it lists
    elif "quotation" in inside and numbered:
        unit["rank"], unit["align"] = INNER, "left"
    elif node.kind in ("section", "paragraph") and numbered:
        unit["rank"], unit["align"] = PROVISION, "left"
    elif node.kind in DIVISIONS and (first or same_words(text, node.heading or "")):
        unit["rank"] = DIVISION  # "PART I", then "PRELIMINARY" under it
    elif inside & BODY:
        unit["rank"] = max(unit.get("rank") or PROVISION, PROVISION)  # below its division
    elif title.match(text) or same_words(text, root.heading or ""):
        unit["rank"] = TITLE  # printed on the cover, above the contents and again over the preamble


def ancestors(node: structure.Node):
    """The node and those it is inside."""
    while node is not None:
        yield node
        node = node.parent


def same_words(one: str, other: str) -> bool:
    return serialize.clean(one).casefold() == serialize.clean(other).casefold()
