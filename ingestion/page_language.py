"""Which language each page of a South African file is written in, read from the page's own words.

South Africa prints many notices in English and another official language in one file, one after the
other, page by page, or both on one page. Each language's text is a document of its own (owner,
2026-12-14, structure rules plan P15), so the preparation finds each page's language here. The title is
never trusted: it often names languages the file does not hold.

A page is known by its letters: how often each run of three comes in each language, counted from the
Department of Justice's editions of one text, the Constitution (south_african_languages.json). The pages
are told together: each says how strongly it reads like each language, and a change of language between two
pages must be worth its price (SWITCH), so a page with few words (a table, a tariff schedule, a form) goes
with the pages around it. Where those differ and the page leans to neither, it goes with the collection's
own language and is listed. A file with a page that holds two languages in quantity is "mixed": no cut
between pages can part them, so it is left whole for a person.
"""

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

MODEL = Path(__file__).with_name("south_african_languages.json")
WORD = re.compile(r"[^\W\d_]{2,}")
UNSEEN = 20  # what a run of letters outside a language's 1,000 commonest counts for, in the model's tenths

# Measured on 2026-12-16: of 1,115 pages the counts were not taken from, 1,112 told right, 3 not told, none wrong.
FITS = 4.9  # how like a language a page's letters must be (prose 5.7 to 7.8, a tariff 4.9 to 5.9, addresses to 4.9)
SWITCH = 40  # what a change of language costs: isiXhosa, isiZulu and isiNdebele are close, and one
# page of doubtful words inside a run of another is no change
FAINT = 30  # the most a page of few or unlike words may count for or against a language
ENOUGH = 60  # runs of three letters below which a page's words are few
PARAGRAPH = 12  # runs a paragraph needs to be counted when looking for two languages on one page
PROSE = 5.5  # and how like a language it must be
BOTH = 220  # how strongly (in the model's units, summed) each of two languages must show on a mixed page
LONG = 400  # the letters in a piece of a long paragraph
EQUAL = 0.25  # a page that reads this nearly as well in two languages prints them side by side (its tables'
SIDE_BY_SIDE = 5.1  # cells hold both), where it reads this well in each and holds
FULL = 300  # this many runs of letters
WEAK = 8  # how strongly a page must lean to one of its neighbours' two languages, or it is listed
# A long Gazette is bound in parts, each with the Gazette's own cover and last page in English and
# Afrikaans: they are in no language, and stay with the text they fall inside.
COVER = re.compile(
    r"\bGovernment\s+Gazette\b.{0,200}\bStaatskoerant\b.*\bRepublic\s+of\s+South\s+Africa\b", re.I | re.S
)
LAST_PAGE = re.compile(
    r"^\W*(?:CONTINUES\s+ON\s+PAGE\s+\d+\s+OF\s+BOOK\s+\d+|Printed\s+by\s+and\s+obtainable\s+from\s+the\s+Government)",
    re.I,
)

NAMES = {
    "af": "Afrikaans",
    "en": "English",
    "nr": "isiNdebele",
    "nso": "Sepedi",
    "ss": "siSwati",
    "st": "Sesotho",
    "tn": "Setswana",
    "ts": "Xitsonga",
    "ve": "Tshivenda",
    "xh": "isiXhosa",
    "zu": "isiZulu",
}


@dataclass
class Found:
    """A file's pages by language: what each page is, and why a page was given its language."""

    pages: dict[int, str] = field(default_factory=dict)  # page -> language
    mixed: list[int] = field(
        default_factory=list
    )  # pages holding two languages, where no cut falls between pages
    unsure: list[int] = field(default_factory=list)  # between two languages: given the main one, listed


@cache
def model() -> dict[str, dict[str, int]]:
    return json.loads(MODEL.read_text())["languages"]


def runs(text: str) -> list[str]:
    out = []
    for word in WORD.findall((text or "").lower()):
        edged = f" {word} "
        out += [edged[i : i + 3] for i in range(len(edged) - 2)]
    return out


def scores(text: str) -> dict[str, float]:
    """How strongly a page's words count against each language: nothing for the one it reads most like."""
    found = runs(text)
    sums = {name: sum(known.get(r, UNSEEN) for r in found) / 10 for name, known in model().items()}
    best = max(sums.values())
    most = FAINT if len(found) < ENOUGH or best / len(found) < FITS else float("inf")
    return {name: max(value - best, -most) for name, value in sums.items()}


def page_texts(page: dict) -> list[str]:
    """A page's paragraphs and table rows, without its running heads."""
    out = []
    for node in page.get("nodes") or []:
        if node.get("kind") == "furniture":
            continue
        if node.get("kind") == "table":
            rows = [*(node.get("header_rows") or []), *(node.get("body_rows") or [])]
            out += [" ".join(str(cell.get("text") or "") for cell in row) for row in rows]
        else:
            out.append(str(node.get("text") or ""))
    return out


def is_cover(text: str) -> bool:
    """Whether a page is the Gazette's own cover or last page, bound inside a long notice."""
    return bool(COVER.search(text[:1500]) or LAST_PAGE.match(text))


def lean(text_runs: list[str], one: str, other: str) -> float:
    """How much more a text reads like one language than another (negative: the other)."""
    first, second = model()[one], model()[other]
    return sum(first.get(r, UNSEEN) - second.get(r, UNSEEN) for r in text_runs) / 10


def pieces(text: str) -> list[str]:
    """A long paragraph in pieces of about LONG letters, cut between words: a reader that runs a page
    together puts both languages in one paragraph."""
    if len(text) < 2 * LONG:
        return [text]
    out, line = [], ""
    for word in text.split():
        line = f"{line} {word}" if line else word
        if len(line) >= LONG:
            out.append(line)
            line = ""
    return [*out, line]


def is_mixed(texts: list[str], main: str) -> bool:
    """Whether a page holds the main language and another in quantity (a notice printed twice on one
    page). Told paragraph by paragraph: an English notice that names an Act in Afrikaans leans only a
    little to Afrikaans."""
    whole = runs("\n".join(texts))
    if len(whole) >= FULL:
        likeness = {
            name: sum(known.get(r, UNSEEN) for r in whole) / len(whole) / 10
            for name, known in model().items()
        }
        best = max(likeness.values())
        second = min(likeness["en"], likeness["af"])
        if best in (likeness["en"], likeness["af"]) and second >= SIDE_BY_SIDE and best - second < EQUAL:
            return True
    shown = []
    for text in [piece for whole_text in texts for piece in pieces(whole_text)]:
        found = runs(text)
        if len(found) < PARAGRAPH:
            continue
        likeness = max(sum(known.get(r, UNSEEN) for r in found) for known in model().values())
        if likeness / len(found) / 10 >= PROSE:
            shown.append(found)
    for other in model():
        if other == main:
            continue
        leans = [lean(found, main, other) for found in shown]
        if min(sum(v for v in leans if v > 0), -sum(v for v in leans if v < 0)) >= BOTH:
            return True
    return False


def find(pages: list[dict], main: str) -> Found:
    """Each page's language (pages in the Layout Parser's shape, in order). `main` is the collection's
    own language, which a page between two others goes to when its few words lean to neither."""
    texts = {page["page"]: page_texts(page) for page in pages}
    numbers = [page["page"] for page in pages]
    against = {}
    for number in numbers:
        text = "\n".join(texts[number])
        against[number] = dict.fromkeys(model(), 0.0) if is_cover(text) else scores(text)
    # Only a language some page is plainly written in: pages of addresses and codes, together, make none.
    plain = {main} | {
        max(against[n], key=against[n].get) for n in numbers if min(against[n].values()) < -FAINT
    }
    found = Found(pages=_path(numbers, against, main, plain))
    for position, number in enumerate(numbers):
        around = [found.pages[n] for n in numbers[max(0, position - 1) : position + 2]]
        if is_mixed(texts[number], main):
            # Inside one language's run (a form, an annexure in both) it is cut from nothing.
            before = found.pages[numbers[position - 1]] if position else None
            if before in [found.pages[n] for n in numbers[position + 1 : position + 4]]:
                found.pages[number] = before
            else:
                found.mixed.append(number)
        if len(around) == 3 and around[0] != around[2] and number not in found.mixed:
            own = against[number]
            if abs(own[around[0]] - own[around[2]]) < WEAK:
                found.unsure.append(number)
                found.pages[number] = main
    return found


def _path(
    numbers: list[int], against: dict[int, dict[str, float]], main: str, plain: set[str]
) -> dict[int, str]:
    """The languages of the pages that read best together, each change of language paid for; of two that
    read alike, the main one."""
    if not numbers:
        return {}
    names = sorted(plain, key=lambda name: (name != main, name))
    total = {name: against[numbers[0]][name] for name in names}
    came: list[dict[str, str]] = []
    for number in numbers[1:]:
        before = max(names, key=lambda name: total[name])
        step, new = {}, {}
        for name in names:
            stays = total[name] >= total[before] - SWITCH
            step[name] = name if stays else before
            new[name] = (total[name] if stays else total[before] - SWITCH) + against[number][name]
        came.append(step)
        total = new
    name = max(names, key=lambda n: total[n])
    out = {numbers[-1]: name}
    for number, step in zip(reversed(numbers[:-1]), reversed(came), strict=True):
        name = step[name]
        out[number] = name
    return dict(sorted(out.items()))
