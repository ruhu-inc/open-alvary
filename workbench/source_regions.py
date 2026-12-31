"""What became of every region read from a document's pages (S1, S7.2).

Each region of the machine reading has one outcome: it is in the text, changed in review, left out in
review, or left out as page furniture. The manifest names the pages, the regions and the bytes of the
text each one reached; the same inputs always give the same manifest. The checks here compare the
reviewed units with the text directly, and never ask the structure reader."""

import hashlib
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import takewhile

from workbench import content
from workbench.page_hints import describes_picture
from workbench.serialize import Issue, clean

HYPHENS = "-\u00ad\u2010\u00ac"  # all that joining a paragraph over a page may take out of the words
REPEATED_FROM = 200  # characters: shorter pages (a stamp, "SCHEDULE") may well be printed twice
VERSION = (
    "oa-source-4"  # 2: each region has its own bytes. 3: every run dropped, and the reasons. 4: every word
)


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


# A word whose loss or change alters what the law says, however like it the word in its place is.
WEIGHTY = {
    "not", "no", "nor", "never", "neither", "none", "cannot", "without", "unless", "except", "nothing", "nobody",
    "ne", "non", "pas", "ni", "sans", "aucun", "aucune", "jamais", "sauf", "nul", "nulle", "nta", "ntabwo",
    "hapana", "si", "sio", "não", "nie", "nem",
    "shall", "may", "must", "will", "should", "and", "or", "any", "all", "every", "each", "only", "before",
    "after", "less", "more", "least", "most", "over", "under", "above", "below", "until", "if",
    "half", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty",
    "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion",
    "un", "deux", "trois", "quatre", "cinq", "sept", "huit", "neuf", "dix", "quinze", "vingt", "trente",
    "quarante", "cinquante", "soixante", "cent", "mille",
}  # fmt: skip
LIST_MARK = re.compile(r"(?:\([a-z0-9]{1,5}\))+|[a-z0-9]{1,3}\)", re.IGNORECASE)
ROMAN = re.compile(r"[ivxlcdm]{2,}")
TURNED = re.compile(r"(?:not|non|un|in|im|il|ir|dis|mis)[-/]?|\w+[-/]")  # a beginning that turns a word round
ALIKE, NEARLY = 0.75, 0.5  # how much of two words is one: a word respelt, and one a scan may have garbled
SAME_GLYPH = str.maketrans("lio|", "1101")  # what a scan cannot tell apart


DASHES = str.maketrans("‐‑‒–—−", "------")
JOINED = re.compile(r"(?<=[^\W\d])[-/]+(?=[^\W\d])")  # "not-transferable", "not/transferable"
HYPHEN = re.compile(r"(?<=[^\W\d])-+(?=[^\W\d])")  # between letters, where a line's end or a scan leaves one
THOUSANDS = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])")


@lru_cache(maxsize=1000)
def _measure(sign: str) -> bool:
    """Whether a sign says what a figure is, beside it or alone: any currency, any sign of arithmetic, and the
    few that are neither (D05). A scan draws "|" and "~" where nothing is printed."""
    return sign in "%‰‱°′″§" or (unicodedata.category(sign) in ("Sc", "Sm") and sign not in "|~")


@lru_cache(maxsize=100_000)  # a law says the same words again and again (F21)
def _bare(word: str) -> str:
    """A word as two readings of it are compared: no case, and no punctuation around it. A list mark keeps
    its brackets, and a figure its sign, its point and its measure (".5", "-12", "5%", "₦500": V05)."""
    if LIST_MARK.fullmatch(word):
        return word.casefold()
    word = word.casefold().translate(DASHES)
    if word == "&":
        return "and"
    core = re.sub(r"^\W+|\W+$", "", word).replace("’", "'")
    if not core:
        return "".join(filter(_measure, word))
    if core[0].isdigit() or core[-1].isdigit():
        at = word.find(core.replace("'", "’")) if core not in word else word.find(core)
        before, after = word[:at], word[at + len(core) :]
        if core[0].isdigit():
            point = before[len(before.rstrip(".")) :][:1]
            before = before.rstrip(".") if point else before
            signs = takewhile(lambda c: c == "-" or _measure(c), reversed(before))
            core = "".join(signs)[::-1] + point + core
        if core[-1].isdigit():
            core += "".join(takewhile(_measure, after))
    core = re.sub(r"(?<=[^\W\d])\.(?=\d)", "", core)  # "No.1" is "No. 1"
    return re.sub(r"(?<=\d)\s(?=\d{3})", "", core)


BRACKETED = re.compile(r"\(\s*([^\W_]{1,5})\s*\)")
BETWEEN = re.compile(r"(?<=[\d)])\s*([:/-])\s*(?=[(\d])")
BEFORE = re.compile(r"(?<![\w.,)])([.,])(?=\d)")


def _marks(words: list[str], first: int, last: int) -> Counter:
    """What stands beside the figures of some words of a line and says what they are: a number's brackets, a
    sign of money or measure, what parts two figures, and a decimal point before one. They are counted as they
    are written, before words are compared bare: "2(1)" is not "21", "US$" not "US", nor "12- 24" "12 24" (E04,
    E05). A scan's own confusions ("(1)" and "(l)") are one mark."""
    said = " ".join(words[first:last]).translate(DASHES)
    beside = " ".join(words[max(0, first - 1) : last + 1]).translate(DASHES)
    found = Counter(c for c in said if _measure(c))
    for inside in BRACKETED.findall(said):
        mark = inside.casefold()
        if len(mark) == 1 or ROMAN.fullmatch(mark) or any(c.isdigit() for c in mark):
            found[f"({mark.translate(SAME_GLYPH)})"] += 1
    found.update(BETWEEN.findall(beside))
    found.update(BEFORE.findall(said))
    return found


FIGURES = re.compile(r"\d+")
# One amount written in groups: "12,500", "12 500", "12, 000". "99, 100" may be two figures.
GROUPED = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:(?:,|\s|\s*,\s*(?=000))\d{3})+(?!\d|,\d)")
# "sections 44, 103" are two, whatever stands between them and however long the list; so is a figure after "12, 14,".
PROVISIONS = re.compile(
    r"\b(?:sections?|ss?|articles?|arts?|regulations?|regs?|rules?|paragraphs?|paras?|items?|parts?|chapters?|"
    r"orders?|schedules?|clauses?|subsections?|ingingo)\b\W*(?:(?:\d[\w()]*|[a-z](?=\))|and|or|to|et|ou|à|na)\W+)*$|\d\)?[,;]\s+$",
    re.IGNORECASE,
)


def _run_together(gone: list[str], new: list[str], before: str = "") -> bool:
    """Whether figures that stood apart are now one: "sections 5, 6" and "sections 56" (B-2), "44, 103" and "44103"
    (R5). An amount written in groups is one figure however they are parted, but not in a list of provisions."""
    was, now = " ".join(gone), " ".join(new)
    if not PROVISIONS.search(f"{before} "):
        was = GROUPED.sub(lambda amount: re.sub(r"[\s,]", "", amount[0]), was)
    # A barcode's long figures are no provision and no amount.
    apart = [figure for figure in FIGURES.findall(was) if len(figure) <= 4]
    joined = {"".join(apart[a:b]) for a in range(len(apart)) for b in range(a + 2, len(apart) + 1)}
    return any(figure in joined and figure not in apart for figure in FIGURES.findall(now))


def _only_spaced(was: list[str], now: list[str]) -> bool:
    """Whether the words are the same letter for letter but for the space beside a sign: "n ° 8/75" and "n° 8/75",
    "500 %" and "500%". A space closed or opened between letters or figures is another matter."""

    def spaces(words: list[str]) -> tuple[str, set[int]]:
        said, at = "", set()
        for word in words:
            at.add(len(said))
            said += word
        return said, at - {0}

    (one, first), (other, second) = spaces(was), spaces(now)
    return one == other and all(_measure(one[at - 1]) or _measure(one[at]) for at in first ^ second)


def _marks_changed(
    said: list[str], now: list[str], a: int, b: int, c: int
) -> list[tuple[int, int, int, int]]:
    """The words of an unchanged run that are the same bare, and have lost such a mark: each as (its place in the
    original, one past it, its place now, one past it). One that only passed to the word beside is there."""
    out = []
    for k in range(b - a):
        x, y = a + k, c + k
        if said[x] == now[y] or not _marks(said, x, x + 1) - _marks(now, y, y + 1):
            continue
        near = _marks(said, max(0, x - 1), x + 2) - _marks(now, max(0, y - 1), y + 2)
        if near:
            out.append((x, x + 1, y, y + 1))
    return out


def _bares(words: list[str]) -> list[str]:
    """Each word bare. A dash or a stroke by itself is a mark of the page, but between two figures it is
    part of what they say ("5 – 10 days"), a dash before a figure may be its sign ("− 12": D05), and a stroke
    between two words is their "or"."""
    out = [_bare(word) for word in words]
    for n in range(len(words) - 1):
        mark = words[n].translate(DASHES) if len(words[n]) == 1 else ""
        if not mark or mark not in "-/:":
            continue
        before = bool(n and re.search(r"\d\W*$", words[n - 1]))
        after = bool(re.search(r"^\W*\d", words[n + 1]))
        if after and (before or mark == "-") or mark == "/" and n:
            out[n] = mark
    return out


def _telling(word: str) -> bool:
    return bool(
        any(c.isnumeric() or _measure(c) for c in word)
        or word in ("-", "/", ":")
        or LIST_MARK.fullmatch(word)
        or ROMAN.fullmatch(word)
        or word in WEIGHTY
        or word.endswith("n't")
    )


def _weighed(words: list[str]) -> Counter:
    """The words that weigh among these, and those a dash joins to another: the "not" of "not-transferable"."""
    parts = (part for word in words for part in ([word] if _telling(word) else JOINED.split(word)))
    return Counter(filter(_telling, parts))


def _hidden(gone: list[str], new: list[str]) -> bool:
    """Whether what a word lost is a word that weighs, which the scan had joined to it: "shallnot" is now
    "shall", "nottransferable" "transferable" (B4)."""

    def cut(was: str, now: str) -> bool:
        size = len(was) - len(now)
        return size > 0 and any(
            was[at : at + size] in WEIGHTY and was[:at] + was[at + size :] == now
            for at in range(len(now) + 1)
        )

    if cut("".join(gone), "".join(new)):
        return True
    left = [word for word in new if word not in gone]
    return any(cut(word, other) for word in gone if word not in new for other in left)


def _respelt(
    gone: list[str], new: list[str], page_words: Counter, language: str | None = None, same_marks=False
) -> bool:
    """Whether the words now in a place are those that were there, read again: the same letters otherwise
    parted, a mark a scan cannot tell from another ("(1)" and "(l)"), or a word spelt nearly alike that weighs
    nothing by itself. "Lawful" is not "unlawful" respelt, nor "50" "500". A comma parts thousands in English
    ("12,000"); in French it is the decimal point, and where no language is recorded it may be (D05). ``same_marks``:
    the signs beside their figures are all there, so where a space stands says nothing ("US$ 500", "US$500")."""
    if language == "en":
        gone, new = ([THOUSANDS.sub(_whole_number, word) for word in words] for words in (gone, new))
    was, now = (HYPHEN.sub("", re.sub(r"[()]", "", "".join(words))) for words in (gone, new))
    if same_marks:
        was, now = (
            re.sub(r"(?<=\d)[:/-](?=\d)", "", "".join(c for c in said if not _measure(c)))
            for said in (was, now)
        )
    if was == now or was.translate(SAME_GLYPH) == now.translate(SAME_GLYPH):
        return True
    if not now or _weighed(gone) != _weighed(new) or _hidden(gone, new):
        return False
    pairs = list(zip(gone, new, strict=True)) if len(gone) == len(new) else [(was, now)]
    for one, other in pairs:
        if one == other:
            continue
        short, long = sorted((one, other), key=len)
        if long.endswith(short) and TURNED.fullmatch(long.removesuffix(short)):
            return False
        like = SequenceMatcher(None, one, other, autojunk=False).ratio()
        # A garbled word is one the page has nowhere else.
        if like < ALIKE and (like < NEARLY or page_words[one] != 1):
            return False
        # Cut short by a syllable or more, it is another word: "void" is not "voidable" respelt.
        if one.startswith(other) and len(one) - len(other) >= 3:
            return False
    return True


def _whole_number(found: re.Match) -> str:
    return found[0].replace(",", "")


class _Page:
    """One page's words as the machine read them and as they now stand, and what other readers made of it."""

    def __init__(self, source, units, parts: list[list[str]], checks: list, language: str | None, chosen=()):
        self.source, self.units, self.language = source, units, language
        # (What the machine read, what a person took from another reading instead, where on the page that was.)
        self.chosen = list(chosen)
        self.words = Counter(word for words in source for word in _bares(words))
        # Words now on the page that no part of the original accounts for: where something moved may be.
        self.whole_parts = [_bares(words) for words in parts]
        self.now = [word for words in units for word in _bares(words) if word]
        self.new: list[list[str]] = []
        self.checks, self.flat = checks, [word for words in source for word in _bares(words)]
        self.starts, at = [], 0
        for words in source:
            self.starts.append(at)
            at += len(words)
        self._maps: list[dict[int, int]] | None = None

    def was_chosen(self, gone: list[str], new: list[str], first: int, last: int) -> bool:
        """Whether a person answered a flag about these very words, the first to the last of the whole page, by
        taking the other reading of them: they are not asked again. Each such answer accounts for one change, and
        says nothing of the same word in another clause (B2)."""
        for one in self.chosen:
            read, taken, at = one
            if not _taken(gone, new, read, taken):
                continue
            size, places = at[1] - at[0], [at[0]]
            if read + taken == taken + read:
                # Of the same words twice running in one part, a comparison names either, and which of them went
                # makes no difference. Changed for others, or in the next paragraph, it does (R4).
                here = bisect_right(self.starts, at[0])
                near = (at[0] - size, at[0] + size)
                places += [p for p in near if p >= 0 and bisect_right(self.starts, p) == here]
            said = self.flat[at[0] : at[1]]
            if any(p <= first and last <= p + size and self.flat[p : p + size] == said for p in places):
                self.chosen.remove(one)
                return True
        return False

    def also_read(self, first: int, last: int, now: list[str]) -> bool:
        """Whether another reading of the page has ``now`` in the very place of the words first to last (of the
        whole page), between the same neighbours: the same words in another provision say nothing of this one
        (F04). Where the other readings differ, more of them must side with review than with the words it took
        out; and a reading that has those words elsewhere on the page, more often than the page now does, does
        not say they are not printed (V05, V07)."""
        was = [word for word in self.flat[first:last] if word]
        now = [word for word in now if word]
        if self._maps is None:
            self._maps = []
            for check in self.checks:
                matcher = SequenceMatcher(None, self.flat, check, autojunk=False)
                blocks = matcher.get_matching_blocks()
                self._maps.append({b.a + n: b.b + n for b in blocks for n in range(b.size)})
        sides = 0
        for check, places in zip(self.checks, self._maps, strict=True):
            before = places.get(first - 1) if first else -1
            after = places.get(last) if last < len(self.flat) else len(check)
            if before is None or after is None:
                continue
            there = [word for word in check[before + 1 : after] if word]
            sides -= there == was
            sides += there == now and (bool(now) or not self.more_of(was, check))
        return sides > 0

    def more_of(self, was: list[str], check: list[str]) -> bool:
        """Whether a reading has the words review took out more often than the page now does, all of them or a
        few together: two copies of one phrase are nowhere side by side in it, and the phrase is (V07, D04)."""
        size = min(len(was), 3)
        return any(
            _times(was[at : at + size], check) > _times(was[at : at + size], self.now)
            for at in range(len(was) - size + 1)
        )

    def printed_twice(self, gone: list[str]) -> bool:
        """Whether another reading has the words twice running too, as "cyane cyane" is written."""
        return any(_times([*gone, *gone], check) for check in self.checks)

    def moved(self, gone: list[str], there: list[str], first: bool) -> bool:
        """Whether a run stands elsewhere on the page, where it did not before: as a part of its own, as two
        words or more that weigh nothing alone, or, for the number a part began with (``first``), at the
        beginning of what the same part is now (``there``). Each such place accounts for one run. A word that
        turns or bounds a sentence stands in it or nowhere: "not" beside a paragraph says nothing (V04)."""
        if all(word in WEIGHTY for word in gone):
            return False
        if first and gone in self.new and gone[0] in there:
            if any(part[: len(gone)] == gone for part in self.whole_parts):
                self.new.remove(gone)
                return True
        if gone in self.new and gone in self.whole_parts:
            self.new.remove(gone)
            return True
        if len(gone) < 2 or any(map(_telling, gone)):
            return False
        for run in self.new:
            for at in range(len(run) - len(gone) + 1):
                if run[at : at + len(gone)] == gone:
                    self.new.remove(run)
                    self.new += [run[:at], run[at + len(gone) :]]
                    return True
        return False


def _dropped(
    said: list[str], now: list[str], page: _Page | None, start: int = 0, language: str | None = None
) -> list[tuple[str, str]]:
    """The runs of a part's words that review took out, or put others in the place of: every one, however
    short (R03, F05), but words respelt, words another reading of the page has as review left them where
    they weigh nothing by themselves, a word
    printed or read twice running, and words that have moved."""
    here, there = _bares(said), _bares(now)
    runs, places = [], []
    for how, a, b, c, d in SequenceMatcher(None, here, there, autojunk=False).get_opcodes():
        if how == "equal":
            places += [(*place, True) for place in _marks_changed(said, now, a, b, c)]
        elif how != "insert":
            places.append((a, b, c, d, False))
    for a, b, c, d, only_marks in places:
        gone, new = [w for w in here[a:b] if w], [w for w in there[c:d] if w]
        if not gone or _only_spaced(said[max(0, a - 1) : b + 1], now[max(0, c - 1) : d + 1]):
            continue
        unmarked = (
            only_marks
            or bool(_marks(said, a, b) - _marks(now, c, d))
            or _run_together(said[a:b], now[c:d], " ".join(said[:a]))
        )
        beside = (_marks(said, max(0, a - 1), b + 1), _marks(now, max(0, c - 1), d + 1))
        words, spoken = (page.words, page.language) if page else (Counter(), language)
        if not unmarked and _respelt(gone, new, words, spoken, beside[0] == beside[1]):
            continue
        if page and page.was_chosen(gone, new, start + a, start + b):
            continue
        twice = _doubled(said, here, a, b) and not (page and page.printed_twice(gone))
        if not new and (twice or page and page.moved(gone, there, a == 0)):
            continue
        # Another reading may have missed the very word that is lost: it excuses no figure, no sign and no word
        # that turns or bounds a sentence (E06). A person says so, by answering the flag or this question.
        weighs = unmarked or bool(_weighed(gone) - _weighed(new)) or _hidden(gone, new)
        if page and not weighs and page.also_read(start + a, start + b, there[c:d]):
            continue
        near = (
            f"after “{' '.join(said[max(0, a - 4) : a])}”" if a else f"before “{' '.join(said[b : b + 4])}”"
        )
        runs.append((" ".join(said[a:b]), near))
    return runs


def _taken(gone: list[str], new: list[str], read: list[str], taken: list[str]) -> bool:
    """Whether a change is one that taking another reading makes: it leaves the words taken, or is one of the
    places where the two readings differ. The figure deleted after "50" was taken for "500" is neither (AG-D2)."""
    size = len(gone)
    for at in range(len(read) - size + 1):
        if read[at : at + size] == gone and read[:at] + new + read[at + size :] == taken:
            return True
    changes = SequenceMatcher(None, read, taken, autojunk=False).get_opcodes()
    return any(how != "equal" and read[a:b] == gone and taken[c:d] == new for how, a, b, c, d in changes)


def _times(run: list[str], words: list[str]) -> int:
    """How often a run of words stands in others, in its order."""
    size = len(run)
    return sum(words[at : at + size] == run for at in range(len(words) - size + 1)) if run else 0


def _doubled(said: list[str], here: list[str], a: int, b: int) -> bool:
    """Whether the words are said again right beside them, written alike: "the the", or an item's mark read
    twice, once as a figure ("(1) (l) quarterly returns": F16). Not a word that weighs: "shall not, not later
    than" and two fines of 500 say each of theirs once (V05)."""
    size, gone = b - a, here[a:b]
    written, marks = [word.casefold() for word in said], all(map(LIST_MARK.fullmatch, gone))
    beside = (written[b : b + size], written[max(0, a - size) : a])
    if written[a:b] in beside and (marks or not any(map(_telling, gone))):
        return True
    beside = [*here[max(0, a - 1) : a], *here[b : b + 1]]
    return size == 1 and any({gone[0], other} == {"(1)", "(l)"} for other in beside)


def _said(node: dict) -> str:
    return " ".join(filter(None, _parts(content.read_units({"nodes": [node]})[0])))


def _furniture(node: dict) -> str:
    return clean(str(node.get("text") or ""))


SAYS_PAGE = re.compile(r"\W*page\s+\d{1,4}(?:\s*(?:of|sur|/)\s*\d{1,4})?[^\w%‰]*")
OF_PAGES = re.compile(r"\W*(\d{1,4})\s*(?:of|sur|/)\s*(\d{1,4})\W*")
FIGURE = re.compile(r"\d+")
# A line of the law or a sum, not one that runs over the pages.
SAYS_LAW = re.compile(
    r"\b(?:sections?|regulations?|rules?|articles?|paragraphs?|parts?|chapters?|schedules?|items?|forms?|tables?|"
    r"ingingo|umutwe|chapitre|titre|annexe?s?|fees?|fine|tax|sum|penalty|rate|payable|months?|days?|years?)\b|"
    r"[#\d][.)]\s+\w"
)
ALONE, WITH_WORDS = (
    5,
    8,
)  # pages on which a number goes up with the page before it is known for the page's own


def _numbered(words: str, page: int):
    """What each number of a short line would be if it were the page's own: (the line without it, how far it is
    ahead of the page). One number of a line at most is; the others are the same on every page."""
    said = " ".join(words.casefold().split())
    if len(said) > 120:
        return
    for found in FIGURE.finditer(said):
        if len(found[0]) <= 4:
            yield f"{said[: found.start()]}#{said[found.end() :]}", int(found[0]) - page


class Running:
    """The lines of a document that carry its pages' own numbers, as they were read: the same line on many pages,
    its number as far ahead of the page on every one (KW-LR-05). "Tax payable 500" and "501" are two sums."""

    def __init__(self, reading: dict):
        self.reading, self._seen = reading, None

    def own(self, words: str, page: int) -> str | None:
        if self._seen is None:
            self._seen = {}
            for one in self.reading["pages"]:
                for node in one["nodes"]:
                    for key in _numbered(_furniture(node), one["page"]):
                        self._seen.setdefault(key, set()).add(one["page"])
        for line, ahead in _numbered(words, page):
            alone = not re.search(r"\w", line) and not any(map(_measure, line))
            pages = len(self._seen.get((line, ahead), ()))
            if alone and (ahead == 0 or pages >= ALONE):
                return "#page"
            if pages >= WITH_WORDS and not SAYS_LAW.search(line) and not any(map(_measure, line)):
                return line
        return None


def running_head(words: str, page: int, pages: int, running: Running | None = None) -> str:
    """What a line left out shares with the same line on other pages, so that it is asked about once: its very
    words, but for the number of the page itself. Any other lines with different numbers are two questions,
    however they run on: "Tax payable 500", "501" and "502" are three sums (F06, D06)."""
    said = " ".join(words.casefold().split())
    counted = OF_PAGES.fullmatch(said)
    if SAYS_PAGE.fullmatch(said) or counted and (int(counted[1]), int(counted[2])) == (page, pages):
        return "#page"
    return running and running.own(words, page) or said


def _lost(page: dict) -> str:
    """The words another reader found on a page the layout read as empty (KF-GP-01), or ""."""
    for flag in page.get("flags") or []:
        if flag.get("kind") == "page_lost":
            read = (t for t in (flag.get("checks") or {}).values() if isinstance(t, str) and t.strip())
            return " ".join(next(read, str(flag.get("primary") or "words were read here")).split())
    return ""


ENOUGH = 0.5  # how much of what another reader found on a lost page is in what review typed for it


def _said_parts(node: dict) -> list[int]:
    """Where each part of a region (its mark and words, each of its notes) begins, in words."""
    starts, at = [], 0
    for part in _parts(content.read_units({"nodes": [node]})[0]):
        starts.append(at)
        at += len(part.split())
    return starts


def _notes(units: list[dict], parts: list[list[list[str]]]) -> list[tuple[int, int, int]]:
    """Each margin note as it now stands: (unit, its first word, one past its last), in words of the unit."""
    out = []
    for u, own in enumerate(parts):
        size = sum(map(len, own))
        lengths = [len(note.split()) for note in units[u].get("notes") or [] if note.strip()]
        at = size - sum(lengths)
        for length in lengths:
            out.append((u, at, at + length))
            at += length
    return out


def _lifted(source, starts, units, notes) -> tuple[dict, set]:
    """The notes whose words stand together in the original, one for one: {(region, word): (unit, word)} and
    the places they now have. A note that was a note already is matched with itself first."""
    from_: dict[tuple[int, int], tuple[int, int]] = {}
    to: set[tuple[int, int]] = set()
    for u, a, b in sorted(notes, key=lambda note: note[1] - note[2]):
        words = units[u][a:b]
        if all(map(_telling, _bares(words))):
            continue  # "not", or "500", beside a paragraph is no title of it
        places = [
            (at not in starts[r], r, at)
            for r, own in enumerate(source)
            for at in range(len(own) - len(words) + 1)
            if own[at : at + len(words)] == words and not any((r, at + n) in from_ for n in range(len(words)))
        ]
        if places:
            _, r, at = min(places)
            from_ |= {(r, at + n): (u, a + n) for n in range(len(words))}
            to |= {(u, n) for n in range(a, b)}
    return from_, to


def _theirs(moved: dict, left_units: list[list[int]]) -> dict[int, list[tuple[int, int]]]:
    """The words each region is now: its own, and those review put in beside them. Never another region's, though
    the two were joined into one paragraph: a "not" kept in the next clause is not this one's (V04)."""
    owner = {place: region for region, places in moved.items() for place in places}
    out: dict[int, list[tuple[int, int]]] = {region: [] for region in moved}
    for u, words in enumerate(left_units):
        owners = [owner.get((u, n)) for n in words]
        before, last = [], None
        for found in owners:
            last = last if found is None else found
            before.append(last)
        after, last = [], None
        for found in reversed(owners):
            last = last if found is None else found
            after.append(last)
        for n, one, other in zip(words, before, reversed(after), strict=True):
            for region in {one, other} - {None}:
                out[region].append((u, n))
    return out


SHOWN = 4000  # characters of one part a person is shown and signs for: longer than any paragraph seen


def _shown(words: str) -> str:
    """The words as a reason is given for them: whole, so that nobody answers for what they were not shown
    (V06). Past any paragraph's length, its beginning and end, and a mark that tells one from another."""
    if len(words) <= SHOWN:
        return words
    mark = hashlib.sha256(words.encode()).hexdigest()[:12]
    return f"{words[: SHOWN // 2]} […{len(words) - SHOWN} more characters, {mark}…] {words[-SHOWN // 2 :]}"


def _flagged(flag: dict, read: list[str], said: list[str]) -> tuple[int, int] | None:
    """Where on its page (``said``, bare) the words a flag is about stand: where the flag says, or the one place
    that has them. A flag counts the words of the page as the editor does (editor.js, tokenMap)."""
    first, last = flag["tokens"]
    if [word for word in said[first:last] if word] == read:
        return first, last
    solid = [at for at, word in enumerate(said) if word]
    words, size = [said[at] for at in solid], len(read)
    found = [at for at in range(len(words) - size + 1) if words[at : at + size] == read]
    return (solid[found[0]], solid[found[0] + size - 1] + 1) if len(found) == 1 else None


def _chosen(page: dict, now: dict, source: list[list[str]], lifted: dict) -> list[tuple]:
    """What a person said of the flags of a page as it now stands by taking another reader's words: (the words
    first read, the words taken, where they stand among the page's words but for those ``lifted`` out)."""
    answers = content.standing(page, now.get("resolutions")) if now.get("resolutions") else {}
    if not answers:
        return []
    said = [word for words in source for word in _bares(words)]
    out, places = [], [(r, n) for r, words in enumerate(source) for n in range(len(words))]
    before = [0]
    for place in places:
        before.append(before[-1] + (place not in lifted))
    for flag, own in zip(content.page_flags(page), page["flags"], strict=True):
        answer = answers.get(flag["id"]) or {}
        taken = (flag.get("checks") or {}).get(answer.get("reader"))
        if answer.get("decision") != "use_check" or not isinstance(taken, str):
            continue
        read, taken = (
            [w for w in _bares(words.split()) if w] for words in (str(flag.get("primary") or ""), taken)
        )
        at = _flagged(own, read, said) if read else None
        if at and before[at[1]] - before[at[0]] == at[1] - at[0]:
            out.append((read, taken, (before[at[0]], before[at[1]])))
    return out


def _outcomes(page: dict, now: dict, language: str | None = None) -> list[dict]:
    """What became of each region of one page: its outcome, the units it is in and its own words in them."""
    nodes = page["nodes"]
    printed = [i for i, node in enumerate(nodes) if node["kind"] != "furniture"]
    said = {i: _said(nodes[i]) for i in printed}
    parts = [[part.split() for part in _parts(unit) if part.strip()] for unit in now["units"]]
    units = [[word for part in own for word in part] for own in parts]
    source, notes = [said[i].split() for i in printed], _notes(now["units"], parts)
    # A margin note lifted out of the paragraph it was read in is where it belongs: it is matched first, so
    # that the words it shares with the paragraph do not hide it.
    from_, to = _lifted(source, [_said_parts(nodes[i]) for i in printed], units, notes)
    left_source = [[w for n, w in enumerate(words) if (r, n) not in from_] for r, words in enumerate(source)]
    left_units = [[n for n in range(len(words)) if (u, n) not in to] for u, words in enumerate(units)]
    found = _aligned(left_source, [[units[u][n] for n in own] for u, own in enumerate(left_units)])
    moved = {
        i: sorted(
            [(u, left_units[u][n]) for u, n in found[at]] + [to_ for (r, _), to_ in from_.items() if r == at]
        )
        for at, i in enumerate(printed)
    }
    runs, out = _own_words(moved, units), []
    checks = [
        _bares(words.split()) for words in (page.get("checks") or {}).values() if isinstance(words, str)
    ]
    whole = _Page(
        left_source,
        units,
        [part for own in parts for part in own],
        checks,
        language,
        _chosen(page, now, source, from_),
    )
    kept_words = {place for places in moved.values() for place in places}
    for unit, words in enumerate(units):
        run: list[str] = []
        bare = _bares(words)
        for n in range(len(words)):
            if (unit, n) in kept_words:
                whole.new.append(run)
                run = []
            elif bare[n]:
                run.append(bare[n])
        whole.new.append(run)
    whole.new = [run for run in whole.new if run]
    own = _theirs(moved, left_units)
    for at, i in enumerate(printed):
        total, kept = len(source[at]), len(moved[i])
        outcome = "in_text" if kept == total else "changed" if kept else "left_out"
        row = {"region": i, "outcome": outcome, "units": sorted({unit for unit, _ in moved[i]})}
        row["runs"] = runs.get(i, {})
        if outcome == "left_out" and describes_picture(said[i]):
            row["outcome"], row["words"] = "picture", _shown(said[i])  # the reader's own words, asked to go
        elif outcome == "left_out":
            row["words"] = _shown(said[i])
        elif outcome == "changed":
            there = [units[u][n] for u, n in own[i]]
            if dropped := _dropped(left_source[at], there, whole, whole.starts[at]):
                row["dropped"] = [
                    {"words": _shown(words), "near": near} for words, near in dropped
                ]  # the part is there, and these words are not
        out.append(row)
    out += [
        {"region": i, "outcome": "furniture", "words": _furniture(node)[:200]}
        for i, node in enumerate(nodes)
        if i not in moved
    ]
    out.sort(key=lambda row: row["region"])
    if lost := _lost(page):
        # The page has no part of its own to follow. Saved empty, or with other words, all of it is left out;
        # typed again, each word the other reader found and the text does not have is asked about (KT-LO-01).
        row = {"region": len(out), "outcome": "left_out", "units": [], "runs": {}, "words": _shown(lost)}
        if _share(lost.split(), units) >= ENOUGH:
            typed = [word for unit in units for word in unit]
            dropped = _dropped(lost.split(), typed, None, language=language)
            row = {**row, "outcome": "changed", "words": None}
            row["dropped"] = [{"words": _shown(words), "near": near} for words, near in dropped]
            del row["words"]
        if row["outcome"] == "left_out" or row["dropped"]:
            out.append(row)
    return out


def _share(words: list[str], units: list[list[str]]) -> float:
    wanted = Counter(filter(None, _bares(words)))
    found = Counter(word for unit in units for word in _bares(unit))
    return (wanted & found).total() / max(1, wanted.total())


LEFT_OUT = "left_out"
SAID = "Not in the text: "


# Why words of the original are not in the text. Words of the law are put back: that is no reason here.
REASONS = {
    "not_printed": "Nothing like it is printed there: the machine misread the page",
    "not_law": "It is printed, but is no part of the law: a stamp, a header, a handwritten mark",
    "elsewhere": "It is in the text already, in another place",
    # A Gazette prints the languages of one law side by side, and the reader may take a word across.
    "other_language": "It is another language's version of the law, printed on the same page",
}


def _as_read(page: dict, now: dict) -> bool:
    """Whether a page has the very words it was read with, in their order, however they are divided: nothing
    can be missing, and most pages need no closer look (F21: a list asks this of every page it counts)."""
    if _lost(page):
        return False
    words = [
        [word for unit in units for part in _parts(unit) for word in part.split()]
        for units in (content.read_units(page), now["units"])
    ]
    return words[0] == words[1]


def left_out(reading: dict, final: list[dict], language: str | None = None) -> list[Issue]:
    """Words read from the original that review took out, one issue for each part: a person says why each is
    not in the text, or puts it back, before the document can be approved (C08). ``language``: the document's."""
    found: list[Issue] = []
    pages, running = len(reading["pages"]), Running(reading)
    for page, now in zip(reading["pages"], final, strict=True):
        if not now.get("revision") or _as_read(page, now):
            continue
        for row in _outcomes(page, now, language):
            whole = [{"words": row["words"]}] if row["outcome"] == "left_out" else []
            for lost in whole or row.get("dropped") or []:
                if any(_bares(lost["words"].split())) or lost["words"].translate(DASHES) in "-/:":
                    # Rules and dots are no words; a stroke is here only where it stood beside a figure or a word.
                    near = f" ({lost['near']})" if "near" in lost else ""
                    message = f"{SAID}“{lost['words']}”{near}"
                    # One line on many pages is one question; words lost from within a part are each their own.
                    same = (
                        None if "near" in lost else running_head(lost["words"], now["page"], pages, running)
                    )
                    found.append(Issue("warning", LEFT_OUT, now["page"], None, message, same))
    return found


def manifest(
    document: dict,
    reading: dict,
    final: list[dict],
    text,
    provenance: dict | None = None,
    reasons=(),
) -> dict:
    """The record of one build: its inputs and every region's outcome. Private: never published."""
    places, raw = _spans(text.serialized), text.serialized.text.encode()
    pages = []
    for page, now in zip(reading["pages"], final, strict=True):
        regions = _outcomes(page, now, document.get("language"))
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
        # Why each part left out is not in the text, as the approver read it (R20).
        **({"reasons": list(reasons)} if reasons else {}),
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
                left += [{"page": page["page"], "words": d["words"], "part": True} for d in region["dropped"]]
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
