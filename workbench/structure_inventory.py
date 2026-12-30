"""Independent reading of reviewed units. A marker invites inspection, never automatic promotion."""

import re
from bisect import bisect_right
from hashlib import sha256
from itertools import takewhile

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


# What a printed division calls itself, in the languages of the texts: a list's "TITRE 1" never opens "LIVRE 1".
DIVISIONS = {
    "part": "part", "partie": "part", "book": "book", "livre": "book", "title": "title", "titre": "title",
    "sous-titre": "subtitle", "subtitle": "subtitle", "chapter": "chapter", "chapitre": "chapter",
    "umutwe": "chapter", "schedule": "schedule", "annex": "annex", "annexe": "annex", "appendix": "appendix",
}  # fmt: skip
WITHIN_A_PROVISION = ("subsection", "paragraph", "subparagraph")


def _figure(label):
    """A label's number as two printings of it are compared: "1.0" is "1", "2A" is "2a"."""
    found = NUMBER.search(label or "")
    return re.sub(r"(?:\.0+)+$", "", found[0].casefold()) if found else None


def _division(label):
    words = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", (label or "").casefold())
    return next((DIVISIONS[word] for word in words if word in DIVISIONS), None)


def _other_level(entry, target):
    """Whether an entry opens another kind of passage than it lists: "1." or "Section 1" a schedule or a
    subsection, "TITRE 1" a book (R09, KR-H1-01, F15). Told from what each prints of itself."""
    listed, opened = _division(entry.label), _division(target.label)
    if listed is None and re.match(r"\W*(?:\d|(?:section|article|art|ingingo)\b)", entry.label or "", re.I):
        item = target.kind == "paragraph" and target.parent and target.parent.kind == "schedule"
        return opened is not None or target.kind in WITHIN_A_PROVISION and not item
    return bool(listed and opened and listed != opened)


# The numbers divisions are given in words ("FIRST SCHEDULE", "DEUXIEME PARTIE", "PART TWO").
IN_WORDS = {
    word: n
    for n, words in enumerate(
        (
            "first one premier premiere première un", "second two deuxieme deuxième seconde deux",
            "third three troisieme troisième trois", "fourth four quatrieme quatrième quatre",
            "fifth five cinquieme cinquième cinq", "sixth six sixieme sixième", "seventh seven septieme septième sept",
            "eighth eight huitieme huitième huit", "ninth nine neuvieme neuvième neuf",
            "tenth ten dixieme dixième dix", "eleventh eleven", "twelfth twelve",
        ),
        start=1,
    )
    for word in words.split()
}  # fmt: skip
ROMAN = re.compile(r"(?=[ivxlc])(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})")
VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _count(label):
    """The number a division's label gives it however it is written, "PART IV", "FOURTH SCHEDULE" or "PART 4";
    its letter, for "SCHEDULE B"; None where it has none that can be told (KT-RL-01)."""
    if figure := _figure(label):
        # "1er" is "premier", and "2nd" is "second" (KU-ST-02).
        return re.sub(r"^(\d+)(?:er|re|ère|ere|e|ème|eme|nd|nde|st|rd|th)$", r"\1", figure.casefold())
    said = re.findall(r"[^\W\d_]+", (label or "").casefold())
    for i, word in enumerate(said):
        if word in DIVISIONS:
            for near in (said[i + 1 : i + 2], said[max(0, i - 1) : i]):
                if near and near[0] in IN_WORDS:
                    return str(IN_WORDS[near[0]])
            after = said[i + 1] if i + 1 < len(said) else ""
            if ROMAN.fullmatch(after):
                worth = [VALUES[c] for c in after]
                return str(sum(-n if n < max(worth[k:]) else n for k, n in enumerate(worth)))
            return after if len(after) == 1 else None
    return None


def _another_number(entry, target):
    """Whether two divisions of one kind, or two numbers with letters before them ("A4", "R4"), are not one."""
    if _division(entry.label) and _division(entry.label) == _division(target.label):
        listed, opened = _count(entry.label), _count(target.label)
        return bool(listed and opened and listed != opened)
    letters = [re.match(r"\W*([^\W\d_]{1,2})\d", n.label or "") for n in (entry, target)]
    return all(letters) and letters[0][1].casefold() != letters[1][1].casefold()


def _another_branch(places, i):
    """Whether an entry opens a passage outside the division listed above it, though that division has one of
    the same kind and number: title 1 of book 4, listed under book 1 (R09)."""
    entry, target = places[i]
    figure = _figure(target.label)
    if _division(entry.label) is None:
        return False  # sections are numbered through the whole text, not within each division
    for _entry, above in reversed(places[:i]):
        if above is target or figure is None:
            return False
        inside = list(above.walk())[1:]
        if target in inside:
            return False
        if any(n.kind == target.kind and n.label and _figure(n.label) == figure for n in inside):
            return True
        if above.kind != target.kind and above.children and not above.parent.parent:
            return False  # the outermost division listed above has none: the list says no more
    return False


def _elsewhere(entries, nodes):
    """Contents entries that open a provision out of the list's own order while another provision of the same
    kind and number stands where the list has it: title 1 of book 4 for title 1 of book 1 (S3, C10)."""
    lists = {}
    for entry in entries:
        lists.setdefault(entry.parent.locator if entry.parent else None, []).append(entry)
    alike = {}
    for node in nodes.values():
        number = _figure(node.label)
        if number and node.kind != "contents_entry":
            alike.setdefault((node.kind, number), []).append(node)
    found = {}
    for listed in lists.values():
        places = [(e, nodes[e.target]) for e in sorted(listed, key=lambda e: e.start)]
        for i, (entry, target) in enumerate(places):
            if _another_branch(places, i):
                found[entry.locator] = "in another division than the one it is listed under"
                continue
            number = _figure(target.label)
            low = places[i - 1][1].start if i else entry.end
            high = places[i + 1][1].start if i + 1 < len(places) else None
            if not number or low < target.start and (high is None or target.start < high):
                continue
            if any(
                other is not target and low < other.start and (high is None or other.start < high)
                for other in alike[target.kind, number]
                if target.kind != "contents_entry"
            ):
                found[entry.locator] = "out of the order of the list, though the one it lists is in its place"
    return found


def _opening(raw, node):
    """The first printed line of a passage."""
    return raw[node.start : node.end].decode().strip().split("\n", 1)[0]


def _opens_with(number, opening):
    """Whether a line starts with a number of its own, or with it after what it numbers ("Section 2 -")."""
    at = _first_printed(number, opening)
    return bool(at) and len(re.findall(r"\w+", opening[: at.start()])) <= 2


def _titled(entry, opening):
    """Whether a contents entry prints the title a passage opens with."""
    title = " ".join(re.findall(r"\w+", opening.casefold()))
    return bool(title) and f" {title} " in f" {' '.join(re.findall(r'\w+', entry.casefold()))} "


def _words(words):
    return " ".join(re.findall(r"\w+", words.casefold()))


def _listed_title(raw, entry):
    """The title a contents entry prints after its label, less the page it gives."""
    listed = raw[entry.start : entry.end].decode().split("\n", 1)[0].strip()
    return _words(re.sub(r"[\s.…]*\d+\s*$", "", listed[len(entry.label or "") :]))


def _lists_title(raw, entry, node):
    """Whether a passage opens with the title a contents entry gives it, printed over its number or after it."""
    title = _listed_title(raw, entry)
    lines = [line for line in raw[node.start : node.end].decode().split("\n") if line.strip()][:2]
    return bool(title) and f" {title} " in f" {_words(' '.join(lines))} "


def names_item(raw, entry, node, nodes):
    """Whether an entry lists an item of a schedule ("1. Forms", V10): it has the item's number, and its title
    or a place among the entries under that schedule."""
    inside = node.parent
    while inside and inside.kind != "schedule":
        inside = inside.parent
    if not inside or _figure(entry.label) != _figure(node.label):
        return False
    return _lists_title(raw, entry, node) or entry.locator in _items_listed(inside, nodes)


def _items_listed(schedule, nodes):
    """The entries listed under a schedule, each with the item it lists: only where the list has as many as the
    schedule has items, under the same numbers. Another language's list may begin there instead."""
    items = [n for n in schedule.children if n.kind == "paragraph" and _figure(n.label)]
    for entry in nodes.values():
        if entry.kind != "contents_entry" or entry.target != schedule.locator or not items:
            continue
        beside = sorted((e for e in entry.parent.children if e.start > entry.start), key=lambda e: e.start)
        under = list(takewhile(lambda e: e.kind == "contents_entry" and _division(e.label) is None, beside))
        if [_figure(e.label) for e in under] == [_figure(n.label) for n in items]:
            return {e.locator: n for e, n in zip(under, items, strict=True)}
    return {}


def _opened_twice(raw, root):
    """The entries of a contents list that open a passage another entry of it opens too, under another title:
    a schedule's own items, say, whose numbers are the Act's as well (V10, KU-ST-05)."""
    nodes = {node.locator: node for node in root.walk()}
    together = {}
    for entry in nodes.values():
        if entry.kind == "contents_entry" and entry.target in nodes:
            together.setdefault((entry.parent.locator, entry.target), []).append(entry)
    for (_, target), entries in together.items():
        entries = [e for e in entries if _listed_title(raw, e)]
        if len({_listed_title(raw, e) for e in entries}) > 1:
            named = [_lists_title(raw, e, nodes[target]) for e in entries]
            yield from (e for at, e in enumerate(entries) if not named[at] and (any(named) or at))


ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split()
CARDINALS = "one two three four five six seven eight nine ten eleven twelve".split()
ROMAN = re.compile(r"(?=[ivxl])x{0,3}(?:ix|iv|v?i{0,3})|(?=l)l?x{0,3}(?:ix|iv|v?i{0,3})")
A_SCHEDULE = re.compile(
    rf"^\W*(?:(?:(?P<ordinal>{'|'.join(ORDINALS)})|(?P<nth>\d{{1,2}}(?:st|nd|rd|th)))\s+"
    r"(?P<after>schedule|appendix|annex(?:ure|e)?)\b"
    r"|(?P<name>schedule|appendix|annex(?:ure|e)?)\b(?:\s*[:.—–-]?\s*[\"“'‘]?(?:(?:no|number)\b\.?\s*|n°\s*)?"
    rf"(?P<number>(?:\d{{1,3}}|{'|'.join(CARDINALS)})(?P<more>(?:[-./]?[a-z](?![a-z])|(?-i:(?!ER|RE|ST|ND|RD|TH)[A-Z]{{2}})(?![a-z])|[-./]\d{{1,3}}"
    r"|\s*\(\s*(?:[a-z]{1,2}|\d{1,2})\s*\)|\s(?:bis|ter)\b|\s(?-i:[A-Z]{1,2})(?=\W*$|\s*[—–:-]))*)"
    r"|[ivxl]{1,7}(?P<roman_more>(?:(?-i:[A-H])|[-./](?-i:[A-Z])|[-./]?\d{1,3}|\s*\(\s*(?:[a-z]|\d{1,2})\s*\)"
    r"|\s(?:bis|ter)\b|\s(?-i:[A-H])(?=\W*$|\s*[—–:-]))*)"
    r"|(?-i:[A-Z])(?P<letter_more>(?:[-./]?\d{1,3}|\s*\(\s*(?:[a-z]|\d{1,2})\s*\))*))(?!\w))?)",
    re.I,
)
# "SCHEDULE (I)", "ANNEX [2]": the whole number in brackets.
IN_BRACKETS = re.compile(
    r"^(\W*(?:schedule|appendix|annex(?:ure|e)?)\b\s*(?:no\b\.?\s*)?)[(\[]\s*(\d{1,3}|[ivxl]{1,7}|[a-z])\s*[)\]]",
    re.I,
)


def _schedule_named(words):
    """What a line that names a schedule calls it: its kind, the number as printed, and what that number is:
    "Second", "Two", "2", "II" and "B" are (2,), and "1A" is (1, "a"). None: the line names none."""
    found = A_SCHEDULE.match(IN_BRACKETS.sub(r"\1 \2", words))
    if not found:
        return None
    name = (found["after"] or found["name"]).casefold()
    name = "annex" if name.startswith("annex") else name
    if said := (found["ordinal"] or found["nth"] or "").casefold():
        return name, said, (ORDINALS.index(said) + 1 if said in ORDINALS else int(said[:-2]),)
    if not found["number"]:
        return name, None, None
    more = (found["more"] or found["roman_more"] or found["letter_more"] or "").casefold()
    said = found["number"].casefold()
    first = said.removesuffix(more)
    parts = tuple(re.findall(r"[a-z]+|\d+", more))
    if first.isdigit():
        number = int(first)
    elif first in CARDINALS:
        number = CARDINALS.index(first) + 1
    elif not (number := _roman(first)):
        # A scan reads "II" as "Il".
        number = ord(first) - ord("a") + 1 if len(first) == 1 else _roman(first.replace("l", "i"))
    return name, first + "".join(parts), number and (number, *parts)


def _roman(said):
    if not ROMAN.fullmatch(said):
        return None
    figures = [{"i": 1, "v": 5, "x": 10, "l": 50}[c] for c in said]
    return sum(-a if a < b else a for a, b in zip(figures, [*figures[1:], 0], strict=True))


def _schedules_called(said, others, beside):
    """Which of these schedules are the one a line names: those printed with its very number, or else those of
    the same number otherwise written. "I" is one, but the ninth letter where the others beside it are lettered
    ("A", "B"); where some are and some are Roman, it is nobody's guess (B1)."""

    def number(one, group):
        if one[1] not in ("i", "v", "x", "l"):
            return one[2]
        alike = [o[1] for o in group if o and o[1] and o[0] == one[0]]
        lettered = any(len(o) == 1 and o.isalpha() and o not in "ivxl" for o in alike)
        if not lettered:
            return one[2]
        roman = any(len(o) > 1 and _roman(o) for o in alike)
        return None if roman else (ord(one[1]) - ord("a") + 1,)

    same = [at for at, one in enumerate(others) if one and one[0] == said[0] and one[1] == said[1]]
    wanted = number(said, beside)
    return same or [
        at
        for at, one in enumerate(others)
        if one and one[0] == said[0] and wanted and wanted == number(one, others)
    ]


def _link_schedules(raw, nodes):
    """Point an entry that names a schedule at the schedule of that name (E12): "Schedule Two" opened the first
    one, whose rate is another. Where the schedule it opens is not the one it names, and no single other one is,
    it opens nothing. Returns the entries that open nothing, and those that opened none and now do."""
    named = {n.locator: _schedule_named(_opening(raw, n)) for n in nodes.values() if n.kind == "schedule"}
    places, others = list(named), list(named.values())
    entries = [(n, _schedule_named(_listed(raw, n))) for n in nodes.values() if n.kind == "contents_entry"]
    lost, joined = [], []
    for entry, said in entries:
        if not said or not said[1]:
            continue
        there = named.get(entry.target)
        those = [places[at] for at in _schedules_called(said, others, [one for _, one in entries])]
        if entry.target not in nodes:
            if len(those) == 1:
                entry.target = those[0]
                joined.append(entry)
        elif there and said[0] == there[0] and entry.target not in those:
            if not there[1] and said[2] == (1,):
                continue  # the one schedule of a text, printed without its number
            entry.target = those[0] if len(those) == 1 else None
            if entry.target is None:
                lost.append(entry)
    return lost + _two_names(raw, nodes, named), joined


def _more_name(words):
    """What a line that names a schedule prints right after the number read of it, where that may be more of its
    number: the "X" of "SCHEDULE 1 X", and all of "SCHEDULE 1ABC". Never its title."""
    words = IN_BRACKETS.sub(r"\1 \2", words)
    found = A_SCHEDULE.match(words)
    after = re.findall(r"\w+", words[found.end() :].casefold()) if found else []
    short = takewhile(lambda w: re.search(r"\d", w) or len(w) <= 2 and w not in SMALL_WORDS, after)
    return tuple(short)


SMALL_WORDS = {*"of for the to on in and or by an de des du la le les under with".split()}


def _two_names(raw, nodes, schedules):
    """The entries of one list that opened a schedule another entry of it names better, and now open nothing: no
    schedule is both "SCHEDULE 1" and "SCHEDULE 1 X", however the number is written (R3)."""
    together, lost = {}, []
    for entry in nodes.values():
        if (
            entry.kind == "contents_entry"
            and entry.target in schedules
            and _schedule_named(_opening(raw, entry))
        ):
            together.setdefault((entry.parent.locator, entry.target), []).append(entry)
    for (_, target), entries in together.items():
        names = [_more_name(_listed(raw, entry)) for entry in entries]
        if len(set(names)) > 1:
            own = _more_name(_opening(raw, nodes[target]))
            for entry, name in zip(entries, names, strict=True):
                if name != own:
                    entry.target = None
                    lost.append(entry)
    return lost


PAGE_GIVEN = re.compile(r"\s*(?:\.\s?|…\s?){2,}\w*\s*$|\s*…\s*\w*\s*$|[\s.,]+\d+\s*$")


def _listed(raw, entry):
    """A contents entry's first line, less the page it gives after it: "SCHEDULE 1 A ...... 15". The number of
    "SCHEDULE 1" is no page."""
    whole = _opening(raw, entry)
    less = PAGE_GIVEN.sub("", whole)
    named, short = _schedule_named(whole), _schedule_named(less)
    return whole if named and named[1] and not (short and short[1]) else less


def _goes_on(raw, at):
    """Whether what is printed at a place goes on from the line above it: "Amendment of the First", "Schedule to
    the principal Act"."""
    above = raw[:at].decode().rstrip()
    last = re.search(r"(\w+)\W*$", above.rsplit("\n", 1)[-1])
    return above.endswith(",") or bool(last) and last[1].casefold() in {*SMALL_WORDS, *ORDINALS}


def _schedule_lines(raw, contents, entries):
    """Where a contents list has a line that names a schedule and was read as no entry ("ANNEX B"). One above the
    whole list is what the list itself is in."""
    out, at = [], contents.start if contents else 0
    for line in raw[contents.start : contents.end].split(b"\n") if contents else ():
        words = line.decode().strip()
        if words and len(words.split()) <= 12 and _schedule_named(words):
            inside = any(e.start <= at < e.end for e in entries)
            if at > entries[0].start and not inside and not _goes_on(raw, at):
                out.append(at)
        at += len(line) + 1
    return out


def _leave_schedules(raw, nodes):
    """The entries listed under a schedule that opened a passage outside it, and now open nothing: "2. Rates" under
    Schedule I is no section 2, which has another rate (R1, R2). One whose title that passage has, where no
    other entry has it, stays: the list goes on after its schedule. A schedule's own Parts are its own as well."""
    lists, opened, lost = {}, {}, []
    for entry in sorted((n for n in nodes.values() if n.kind == "contents_entry"), key=lambda n: n.start):
        lists.setdefault(entry.parent.locator, []).append(entry)
        opened.setdefault(entry.target, []).append(entry)
    for contents, entries in lists.items():
        # What is listed last above: a schedule's entry, or a line that names one and is no entry (``True``).
        over, names = None, _schedule_lines(raw, nodes.get(contents), entries)
        for entry in entries:
            while names and names[0] < entry.start:
                names.pop(0)
                over = True
            if _schedule_named(_opening(raw, entry)):
                over = over if _goes_on(raw, entry.start) else entry
                continue
            target = nodes.get(entry.target)
            schedule = nodes.get(over.target) if over and over is not True else None
            if not over or not target or schedule and schedule.start <= target.start < schedule.end:
                continue
            others = (e for e in opened[entry.target] if e is not entry)
            if not _lists_title(raw, entry, target) or any(_lists_title(raw, e, target) for e in others):
                entry.target = None
                lost.append(entry)
            elif _division(entry.label):
                over = None  # a part of the text itself, listed after its schedule
    return lost


def link_items(serialized, root):
    """Point an entry that opens a passage another entry opens at the one other passage that has both its
    number and its title, where there is one. Returns a warning for each entry that names a schedule no one
    passage is, and where the entries stand that the text was said not to have and that now open theirs."""
    raw = serialized.text.encode()
    lost, joined = _link_schedules(raw, {node.locator: node for node in root.walk()})
    _link_strays(raw, root)
    astray = _leave_schedules(raw, {node.locator: node for node in root.walk()})
    out = []
    for entry in lost + astray:
        leaf = serialized.leaves[entry.leaves[0]] if entry.leaves else None
        what = (
            "no one schedule of the text" if entry in lost else "no item of the schedule it is listed under"
        )
        message = f"“{_opening(raw, entry)[:60]}” in the contents matches {what}"
        out.append(
            Issue("warning", "contents_unmatched", leaf and leaf.page, leaf.unit if leaf else None, message)
        )
    found = {(leaf.page, leaf.unit) for e in joined for leaf in (serialized.leaves[i] for i in e.leaves)}
    return out, found


def _link_strays(raw, root):
    strays = list(_opened_twice(raw, root))
    if not strays:
        return
    nodes = {node.locator: node for node in root.walk()}
    placed = set()
    for schedule in [n for n in nodes.values() if n.kind == "schedule"]:
        for locator, item in _items_listed(schedule, nodes).items():
            nodes[locator].target = item.locator
            placed.add(locator)
    for entry in strays:
        if entry.locator in placed:  # under its own schedule: never another one's item of that title (E12)
            continue
        listed = nodes[entry.target].kind
        titled = [
            n
            for n in _titled_alike(raw, entry, nodes)
            if n.kind == listed or names_item(raw, entry, n, nodes)
        ]
        if len(titled) == 1:
            entry.target = titled[0].locator
    # Where the title is not printed as it is listed, the entries above and below it may show which one it is.
    entries = [n for n in nodes.values() if n.kind == "contents_entry" and n.target in nodes]
    misplaced = _elsewhere(entries, nodes)
    for entry in entries:
        if entry.locator not in misplaced:
            continue
        beside = sorted((e for e in entries if e.parent is entry.parent), key=lambda e: e.start)
        i = beside.index(entry)
        if not 0 < i < len(beside) - 1:
            continue
        low, high, now = (nodes[e.target] for e in (beside[i - 1], beside[i + 1], entry))
        between = [
            n
            for n in nodes.values()
            if n.kind == now.kind
            and low.start < n.start < high.start
            and _figure(n.label) == _figure(entry.label)
        ]
        if len(between) == 1:
            entry.target = between[0].locator


def _titled_alike(raw, entry, nodes):
    """The passages of the text with an entry's own number and title."""
    number = _figure(entry.label)
    return [
        n
        for n in nodes.values()
        if number
        and n.kind not in NOT_THE_TEXT_ITSELF
        and _figure(n.label) == number
        and _lists_title(raw, entry, n)
    ]


def _shared(serialized, root, wrong):
    """One warning for the entries that still open what another entry opens, those in ``wrong`` apart."""
    strays = [e for e in _opened_twice(serialized.text.encode(), root) if e.locator not in wrong]
    strays.sort(key=lambda e: e.start)
    if not strays:
        return []
    leaf = serialized.leaves[strays[0].leaves[0]] if strays[0].leaves else None
    first = serialized.text.encode()[strays[0].start : strays[0].end].decode().split("\n", 1)[0][:60]
    many = f"{len(strays)} contents entries open" if len(strays) > 1 else "A contents entry opens"
    message = (
        f"{many} a provision that another entry opens too, under another title. The first is “{first}”. "
        "Entries for a schedule's own items open the wrong place; the same list in another language does not"
    )
    return [Issue("warning", "contents_shared", leaf and leaf.page, leaf.unit if leaf else None, message)]


def destinations(serialized, root):
    """Printed contents entries whose stored destination is wrong (S3.1): it is quoted words or another
    list, or it does not print the entry's own number. The entry is compared with the words the
    destination covers, never with what the structure reader says of it, so a changed or misread
    destination is caught even where every menu and lookup still answers. An entry with no
    destination is another matter (contents_unmatched), and one with no figure is not judged."""
    raw = serialized.text.encode()
    nodes = {node.locator: node for node in root.walk()}
    found, wrong = [], set()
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
        elif _other_level(entry, target):
            why = "which is another kind of passage"
        elif _another_number(entry, target):
            why = "which has another number"
        elif (
            number
            and not target.label
            and not _opens_with(number[0], _opening(raw, target))
            # Printed without its number, which the list gives it (number_from_contents): its title must be there.
            and not _titled(raw[entry.start : entry.end].decode(), _opening(raw, target))
        ):
            why = f"where “{number[0]}” is not the printed number"
        elif number and target.label and NUMBER.search(target.label):
            words = raw[target.start : target.end].decode()
            own = NUMBER.search(target.label)[0]
            at = _first_printed(number[0], words) or _first_printed(own, words)
            if _figure(own) != _figure(number[0]) or not at:
                why = f"where “{number[0]}” is not the printed number"
        # Out of the list's order, but the one passage with its number and its title: a second language's list.
        if not why and entry.locator in misplaced and _titled_alike(raw, entry, nodes) != [target]:
            why = misplaced[entry.locator]
        if why:
            wrong.add(entry.locator)
            leaf = serialized.leaves[entry.leaves[0]] if entry.leaves else None
            message = f"The contents list opens “{entry.label}” at {target.label or target.locator}, {why}"
            found.append(
                Issue("error", "contents_wrong", leaf and leaf.page, leaf.unit if leaf else None, message)
            )
    return found + _shared(serialized, root, wrong)
