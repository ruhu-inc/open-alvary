"""Two faults of a machine reading that a reviewer settles on the page, found from the words alone.

- A printed list whose items were read as one paragraph: "1. Establishment. 2. Objects. 3. Head office". The
  items need a line each before the structure can be read: a contents list left so is read as the law itself.
- Words that say what a picture looks like ("Pure white background with no visible text"): the reader's own,
  never printed on the page.

Nothing is changed here. The page editor finds the same faults as the reviewer types (editor/src/hints.js);
both are held to tests/fixtures/page_hints.json, so a rule changed in one and not the other fails.
"""

import re

RUN = 3  # a run of plain numbers this long is a list; two may be a sentence that names a number
# What stands before an item of a lettered or bracketed list: the end of the item above it. Without it,
# "paragraphs (a), (b) and (c)" would be taken for a list.
ENDS = re.compile(r"[;:.—–][\"”’»]?\s*(?:(?:and|or|et|ou|na|cyangwa)\s+)?$")
# "section 2. The" and "sections 2 and 3. The" name provisions; they start none. A heading that ends with the
# word does: "51. Regulations 52. Interpretation", "implementation of this Chapter 210. Offences".
NAMES = re.compile(
    r"(?i)(?:(?<!this )\b(?:section|article|rule|regulation|paragraph|item|part|chapter)"
    r"|\b(?:art|arts|nos?|para|sec|s)\.?|\d\s*(?:and|or|to|et|ou))\s*$"
)
OPENS = r"[\"“‘«(]?[^\W\d_]"


def pages(text) -> dict[str, list[int]]:
    """The pages of a document with each fault. Only a list of plain numbers counts as joined here: read as
    one paragraph it hides sections, where "(a) … ; (b) …" is often printed so."""
    found: dict[str, set[int]] = {"joined": set(), "pictures": set()}
    for leaf in text.serialized.leaves if text else ():
        if leaf.role == "text" and _numbers(leaf.text):
            found["joined"].add(leaf.page)
        if describes_picture(leaf.text):
            found["pictures"].add(leaf.page)
    return {fault: sorted(on) for fault, on in found.items()}


def _capital(words: str) -> bool:
    found = re.match(OPENS, words)
    return bool(found) and found[0][-1].isupper()


def _numbers(text: str) -> list[int]:
    """Where the second and later items of "1. … 2. … 3. …" start, for a text that opens with its first."""
    first = re.match(r"\s*(\d{1,3})\.(?!\d)", text)
    if not first:
        return []
    found, wanted, at = [], int(first[1]) + 1, first.end()
    while True:
        for item in re.finditer(rf"(?<=\s){wanted}\.\s*", text[at:]):
            start = at + item.start()
            if _capital(text[at + item.end() :]) and not NAMES.search(text[:start]):
                break
        else:
            return found if len(found) + 1 >= RUN else []
        found.append(start)
        at, wanted = at + item.end(), wanted + 1


def _bracketed(text: str, labels: list[str]) -> list[int]:
    """Where the items of "(a) … ; (b) … ; (c) …" start, the first only where words lead up to it: not in
    "4.—(1) The capital", whose number opens the line."""
    found, at, last = [], 0, 0
    for index, label in enumerate(labels):
        for item in re.finditer(rf"(?<!\w)\({label}\)", text[at:]):
            start = at + item.start()
            before = text[:start]
            if (index == 0 and not before.strip()) or ENDS.search(before):
                break
        else:
            break
        if index or (re.search(r"[^\W\d_]{2}", before) and before[-1:].isspace()):
            found.append(start)
        at += item.end()
        last = index
    return found if last else []


def joined_items(text: str, *, numbers_only: bool = False) -> list[int]:
    """Where a new line belongs in a list read as one paragraph; none for any other text. The outermost
    list is found first: what is left in an item is found when that item is looked at in its turn."""
    if numbers_only:
        return _numbers(text)
    return (
        _numbers(text)
        or _bracketed(text, [str(n) for n in range(1, 100)])
        or _bracketed(text, [chr(n) for n in range(ord("a"), ord("z") + 1)])
    )


# The turns of phrase of a picture description. Each needs words no law, order or judgment prints of itself.
PICTURE = re.compile(
    r"(?i)\bno (?:visible|discernible|readable|legible) (?:text|words|symbols|objects|content|features)\b"
    r"|\bdiscernible (?:text|symbols|objects|features)\b"
    r"|^(?:a |an |the )?(?:pure |solid |plain |completely |entirely )*(?:white|black|blank|gr[ae]y) (?:background|image)(?: with\b|\W*$)"
    r"|^(?:the|this|an?) (?:image|picture|photograph|photo) (?:shows|depicts|contains|displays|features)\b"
)


def describes_picture(text: str) -> bool:
    return len(text) <= 600 and bool(PICTURE.search(text.strip()))
