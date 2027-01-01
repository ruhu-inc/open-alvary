"""Has a later law changed the section an answer rests on? Checked for every section, by rule, never by a
model's choice.

Four places are looked at, because no one of them is complete (2026-12-28: Rwanda's 2022 income tax law had
no reviewed change recorded although a published 2025 law raises its rate, and Nigeria's amending acts are
published but not linked to the acts they amend):

1. the changes reviewers recorded for the law;
2. the later laws its record names as amending, replacing or repealing it;
3. published later laws whose name is this law's, found by name;
4. published later laws that change this one in passing, found by searching their words.

A later law found by 2 to 4 is then read, and the sections it says it changes are taken from its own words.
What is found is told with the words that show it. Finding nothing is told as finding nothing: the laws
OpenAlvary does not hold cannot be searched."""

from __future__ import annotations

import re
import unicodedata
from concurrent.futures import Executor
from dataclasses import dataclass, replace

from api.ask.library import EFFECT, Law, Library, LibraryError, Passage, part_elsewhere, recorded

LATER = {"amended_by", "repealed_by", "replaced_by", "superseded_by"}
TOP = re.compile(r"^(?:sec|art|reg|rule)_([0-9]+[a-z]{0,2})(?:_|$)", re.I)
NUMBER = re.compile(
    r"\b(?:law|loi)\s*n\s*[o°º.]*\s*([0-9]+[a-z]*/[0-9]{4})", re.I
)  # Rwanda's laws go by number
ITEM = r"(?:\d+[A-Z]{0,2}(?:\s*\([^()]{1,6}\))*|\([^()]{1,6}\))"
SECTIONS = re.compile(
    rf"\b(?:[Ss]ections?|SECTIONS?|[Aa]rticles?|ARTICLES?|[Rr]egulations?|[Rr]ules?)\s+({ITEM}(?:\s*(?:,\s*and|,|and|to|&|[–-])\s*{ITEM})*)"
)
BEFORE = re.compile(
    r"(?:amendment (?:of|to)|insertion of (?:a )?new|repeal of|substitution of|deletion of|replacement of|"
    r"alteration of|amending|altering|deleting|repealing|replacing|substituting(?: for)?|inserting(?: after)?|a new|after)\s*(?:the\s+)?$",
    re.I,
)
AFTER = re.compile(
    r"^[^.;“\"\n]{0,200}?\b(?:(?:is|are|shall be)\s+(?:hereby\s+)?(?:further\s+)?(?:amended|repealed|deleted|substituted|replaced|"
    r"modified|altered)|of the principal (?:act|law))",
    re.I | re.S,
)
CHANGES = re.compile(r"\b(?:amend|alter|repeal|delet|substitut|replac)", re.I)
LEFT_OUT = re.compile(r"\bdo(?:es)? not (?:include|incorporate|reflect)\b|^Amended by (?!none)", re.I)
EVERYWHERE = re.compile(r"\b(?:wherever|throughout the principal|anywhere)\b", re.I)


@dataclass(frozen=True)
class Change:
    """One later law's change to one section."""

    effect: str
    by_title: str
    by_source: str | None
    by_provision: str
    words: str
    found: str  # "reviewed": recorded by a reviewer; "read": read in the later law by this check
    in_text: str = "unknown"  # whether the words shown already include it
    when: str | None = None
    passage: Passage | None = None
    whole: bool = False  # recorded for the law without saying which section
    more: tuple[Passage, ...] = ()  # the rest of its words, when they are too long for one passage
    event: str = ""  # a recorded change's ID: one change can be met from two laws, and is told once
    of: str = ""  # the part of another law that changed, where this section had only put the words there


def part_of(locator: str) -> str:
    """What a change is kept under: a section's number, or a schedule. Nothing for a chapter or a part, whose
    sections are not known here: such a change is told with every section."""
    if m := TOP.match(locator):
        return m[1].lower()
    first = locator.split("__")[0]
    return first if first.startswith("sch") else ""


@dataclass(frozen=True)
class LawCheck:
    """What was found about one law: its changes by section number, and what could not be settled."""

    sections: dict[str, tuple[Change, ...]]
    notes: tuple[str, ...]
    complete: bool = True


def plain(s: str) -> str:
    """Words alone, lower case, without what stands in brackets: names of laws are compared in this form."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\([^()]*\)", " ", s)
    s = re.sub(r"\betc\b\.?", " ", s.replace("&", " and ").replace("'", ""))
    return " ".join(re.findall(r"[a-z0-9]+", s))


def name_of(title: str) -> str:
    """The name a later law would call this one: its number in Rwanda, else its words up to Act, Law, Code..."""
    if m := NUMBER.search(title):
        return m[1].lower()
    words = plain(title)
    if words.startswith("constitution of"):
        return re.sub(r"\s+\d{4}\b.*$", "", words)
    m = re.match(r"(.*?\b(?:act|law|code|decree|ordinance|regulations?|rules|constitution))\b", words)
    return m[1] if m and " " in m[1] else ""


def names(text: str, name: str) -> bool:
    """Whether the words name the law, and not a longer name that ends the same way."""
    if not name:
        return False
    if "/" in name:
        return any(m[1].lower() == name for m in NUMBER.finditer(text))
    small = {
        "the",
        "to",
        "of",
        "and",
        "in",
        "amend",
        "repeal",
        "amends",
        "repeals",
        "a",
        "that",
        "under",
        "by",
    }
    said = plain(text)
    for m in re.finditer(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", said):
        before = said[: m.start()].split()
        if not before or before[-1] in small or before[-1].isdigit():
            return True
    return False


def unquoted(text: str) -> str:
    """The later law's own words, without the new words it gives the other law. A quotation left open runs
    to the end of its line."""
    text = re.sub(r"“[^”]*(?:”|$)", " ", text)
    text = re.sub(r'"[^"\n]*(?:"|$)', " ", text, flags=re.M)
    return re.sub(r"\b(No|Cap|Nos)\.", r"\1", text)


def headless(text: str) -> str:
    """Without the later law's own number at its head: "Article 2: Withholding" changes no article 2."""
    return re.sub(
        r"^\s*(?:(?:Section|Article|Regulation|Rule)\s+[\w ]{1,12}[:.—–-]|\d+[A-Z]?\.)",
        " ",
        text,
        count=1,
        flags=re.I,
    )


def numbers(said: str) -> list[str]:
    """25(2), (3), (4) and 29(3) -> 25, 29;  5 to 8 -> 5, 6, 7, 8."""
    out, last, span = [], None, False
    for m in re.finditer(r"\bto\b|[–-]|(\d+[A-Z]{0,2})(?:\s*\([^()]{1,6}\))*|\([^()]{1,6}\)", said):
        if m[1] is None:
            span = m[0] in ("to", "–", "-")
            continue
        if span and last and last.isdigit() and m[1].isdigit() and 0 < int(m[1]) - int(last) <= 60:
            out += [str(n) for n in range(int(last) + 1, int(m[1]))]
        out.append(m[1].lower())
        last, span = m[1], False
    return out


# An amending law may change a previous amendment and the principal law in
# one sentence. Only take a section attributed to the law being checked.
OF_LAW = re.compile(
    r"\s+of\s+(?:the\s+)?((?:[\w'-]+\s+){0,12}?(?:Act|Law|Constitution|Code|Decree|Regulations))\b", re.I
)


def changed_by(text: str, name: str = "") -> set[str]:
    """The sections these words of a later law say they change."""
    own, out = unquoted(headless(text)), set()
    for m in SECTIONS.finditer(own):
        target = OF_LAW.match(own, m.end())
        if name and target:
            named = plain(target[1])
            if " " in named and not named.startswith(("principal ", "said ")) and not name.startswith(named):
                continue
        if BEFORE.search(own[max(0, m.start() - 60) : m.start()]) or AFTER.match(own[m.end() :]):
            out.update(numbers(m[1]))
    return out


def clauses(text: str, name: str) -> list[str]:
    """In a law about something else: only the numbered clauses that name this law and change it."""
    parts = re.split(r"\n+(?=\s*(?:\d+[.\-—–]|\(\d+\)))|(?<=[.;])\s+(?=\(\d+\)\s)", text)
    return [p for p in parts if names(p, name) and CHANGES.search(unquoted(p))]


def _effect(words: str) -> str:
    own = unquoted(words).lower()
    if re.search(
        r"\b(?:is|are) (?:hereby )?(?:repealed|deleted)|\bby (?:deleting|repealing) (?:section|article)", own
    ):
        return "Repealed"
    return "Amended"


def read_later_law(
    library: Library, later: Law, name: str, about: bool
) -> tuple[dict[str, list[Change]], bool]:
    """The sections of the named law that ``later`` changes, and whether it changes words throughout it.
    ``about``: the later law exists to amend this one, so its sections need not name it each time."""
    found: dict[str, list[Change]] = {}
    everywhere = False
    for part in library.sections(later.id):
        whole = f"{part.heading}\n{part.text}" if not part.text.startswith(part.heading) else part.text
        for words in [whole] if about else clauses(part.text, name):
            hit = changed_by(words, name)
            if about and not hit and EVERYWHERE.search(unquoted(words)) and CHANGES.search(words):
                everywhere = True
            shown = part.but(text=words.strip() if not about else part.text)
            for n in hit:
                found.setdefault(n, []).append(
                    Change(
                        _effect(words),
                        later.title,
                        later.id,
                        part.citation,
                        shown.text,
                        "read",
                        passage=shown,
                    )
                )
    return found, everywhere


def _later_laws(library: Library, law: Law, name: str, jurisdiction: str, pool: Executor):
    """Published laws that may change this one: (law, whether it exists to amend this one)."""
    linked = pool.submit(library.links, law.id)
    by_name = pool.submit(library.catalogue, re.sub(r"[,(].*", "", law.title)[:200].strip(), jurisdiction)
    in_passing = pool.submit(
        library.search, f"{law.title} is amended repealed deleting section", jurisdiction
    )
    out: dict[str, tuple[Law, bool]] = {}
    unread: list[str] = []
    for link in linked.result():
        if link.get("kind") in LATER and link.get("source_id"):
            other = library.law(link["source_id"])
            if other and other.has_text:
                out[other.id] = (other, link["kind"] == "amended_by")
            else:
                verb = link["kind"].removesuffix("_by")
                unread.append(
                    f"{verb.capitalize()} by {link.get('title') or 'a later law'}, which is not held here to read."
                )
    newer: list[Law] = []
    amending: list[Law] = []
    for other in by_name.result():
        if other.id == law.id or not other.has_text or (law.year and other.year and other.year < law.year):
            continue
        same = bool(name) and name_of(other.title) == name and "/" not in name
        if re.search(r"\b(?:amend|alter)", other.title, re.I):
            if same or names(other.title, name):
                amending.append(other)
        elif same and law.year and other.year and other.year > law.year:
            newer.append(other)
    if newer:
        last = max(newer, key=lambda x: x.year)
        unread.append(f"A newer law has the same name: {last.title}.")
    for other in amending:
        # Acts made every year share a name: an amendment is of the one in force when it was made.
        if not any(other.year and n.year <= other.year for n in newer):
            out[other.id] = (other, True)
    for p in in_passing.result():
        if p.source_id not in out and p.source_id != law.id and clauses(p.text, name):
            other = library.law(p.source_id)
            if other and other.has_text and not (law.year and other.year and other.year < law.year):
                out[other.id] = (other, False)
    return list(out.values()), unread


def copy_notes(law: Law) -> list[str]:
    """What the record says a reader of this copy must know: that it leaves later changes out, which laws
    made them, or what took its place. The rest of a status note tells how it was checked."""
    said = re.split(r"(?<=[.;])\s+(?=[A-Z])", law.status_note.strip())
    if law.status in ("repealed", "superseded", "expired"):
        return [said[0][:400]] if said[0] else []
    return [s[:400] for s in said if LEFT_OUT.search(s)]


def check_law(library: Library, source_id: str, jurisdiction: str, pool: Executor) -> LawCheck:
    sections: dict[str, list[Change]] = {}
    notes: list[str] = []
    try:
        reviewed = pool.submit(library.reviewed_changes, source_id)
        law = library.law(source_id)
        if law is None:
            return LawCheck({}, (), False)
        notes += copy_notes(law)
        name = name_of(law.title)
        for c in reviewed.result():
            if c.get("superseded_by"):
                continue
            away = c.get("relation") == "on_words_put_in"
            seen = {t.get("in_this_text") for t in c.get("texts") or [] if t.get("language") == "en"}
            where = (
                [c.get("put_in_by_locator") or ""]
                if away
                else c.get("affected_locators") or [c.get("insert_after") or ""]
            )
            change = Change(
                EFFECT.get(c.get("effect"), "Changed"), c.get("amending_citation") or "a later law",
                c.get("amending_work_id"), c.get("amending_provision") or "", c.get("note") or "", "reviewed",
                seen.pop() if len(seen) == 1 else "unknown", c.get("effective_from"), event=c.get("event_id") or "",
                of=part_elsewhere(c) if away else "",
            )  # fmt: skip
            if words := recorded(source_id, c):
                change = replace(change, passage=words[0], more=tuple(words[1:]))
            hit = {k for x in where if (k := part_of(x))}
            for n in hit or {"*"}:
                sections.setdefault(n, []).append(change if hit else replace(change, whole=True))
        later, unread = _later_laws(library, law, name, jurisdiction, pool)
        notes += unread
        for other, about in later:
            hits, everywhere = read_later_law(library, other, name, about)
            for n, changes in hits.items():
                # A reviewer's record stands in place of what is read here, and keeps the words found for it.
                read = next((c.passage for c in changes if c.passage), None)
                sections[n] = [
                    replace(c, passage=read)
                    if c.found == "reviewed" and c.by_source == other.id and not c.passage
                    else c
                    for c in sections.get(n, ())
                ]
                known = {c.by_source for c in sections.get(n, ()) if c.found == "reviewed"}
                sections.setdefault(n, []).extend(c for c in changes if c.by_source not in known)
            if everywhere:
                notes.append(f"{other.title} changes words throughout this law.")
            elif about and not hits:
                notes.append(f"{other.title} amends this law; which sections it changes could not be read.")
        return LawCheck({n: tuple(c) for n, c in sections.items()}, tuple(dict.fromkeys(notes)))
    except LibraryError:
        return LawCheck({n: tuple(c) for n, c in sections.items()}, tuple(notes), False)


class Checker:
    """The laws of one question, each checked once. ``begin`` starts a check early; ``check`` waits for them."""

    def __init__(self, library: Library, jurisdiction: str, pool: Executor, inner: Executor):
        # ``inner`` runs the reads inside one law's check, so that waiting on them never fills ``pool``.
        self._ask = lambda law: pool.submit(check_law, library, law, jurisdiction, inner)
        self._begun: dict = {}

    def begin(self, laws: list[str]) -> None:
        for law in laws:
            if law not in self._begun:
                self._begun[law] = self._ask(law)

    def check(self, passages: list[Passage]) -> tuple[list[Passage], list[Passage]]:
        laws = list(dict.fromkeys(p.source_id for p in passages))
        self.begin(laws)
        return note(passages, {law: self._begun[law].result() for law in laws})


def note(passages: list[Passage], checks: dict[str, LawCheck]) -> tuple[list[Passage], list[Passage]]:
    """The passages with their later changes noted, and the later laws' own words, as passages to cite."""
    # A recorded change's words are one passage, whichever of two laws they were met from.
    key = lambda p: ("", p.locator) if p.recorded else (p.source_id, p.locator)  # noqa: E731
    out, held, added = [], {key(p) for p in passages}, []
    for p in passages:
        if p.recorded:  # a later law's own words, which are not the words these changes were made to
            out.append(p)
            continue
        found, part = checks[p.source_id], part_of(p.locator)
        changes = found.sections.get("*", ()) + (found.sections.get(part, ()) if part else ())
        notes = list(found.notes)
        if not found.complete:
            notes.append("The check for later changes could not be finished.")
        out.append(p.but(changes=changes, changes_note=" ".join(notes)))
        for c in changes:
            if c.passage and key(c.passage) not in held:
                held.add(key(c.passage))
                added += [c.passage, *c.more]
    return out, added
