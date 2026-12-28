"""Closed-by-default dated readings for reviewed, exact editions (Q04.1a).

An approval covers one printed provision and half-open interval. The reader
never creates wording or infers a renumbering from labels. Approval providers
are server dependencies, never request bodies. Nothing grants access to an edition.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from api.catalogue import SourceUnavailable

# What is unresolved when a day has no reviewed wording, in words a reader is told.
QUESTIONS = {
    "future_day": "The day asked for has not come yet. Days are counted in UTC. Reviewed wording is given only up to today.",
    "no_review": "No reviewed wording covers this day. It may be before the first day reviewed, after the last, or between two.",
    "overlap": "More than one reviewed wording claims this day, and it is not settled which one applies.",
    "several_provisions": "Several provisions have their own reviewed wording for this day. Ask for one of them.",
    "divided": "This provision was divided. Its wording for this day is in more than one provision: choose one.",
    "joined": "This provision joins several earlier ones. Its wording for this day is in more than one provision: choose one.",
    "provision": "This provision has no review of its wording by date.",
}


class Unresolved(SourceUnavailable):
    """No answer for the day asked, for a reason that may be told: it names no source and no person."""

    def __init__(self, question: str, choices: tuple[dict, ...] = ()):
        super().__init__(QUESTIONS[question])
        self.question = question
        self.choices = choices  # the reviewed passages to choose from, each by name; never one chosen


INCOMPLETE = "Coverage of amendments is incomplete. This quotation does not establish the wording in force on the requested date."


@dataclass(frozen=True)
class Pin:
    work: str
    language: str
    version: str
    content_hash: str
    anchor: str
    locator: str
    span_hash: str
    published: date

    def verify(self, service, day):
        view = service.anchor(self.anchor, as_of=day)
        edition, _, _ = service.version(self.version)
        if (
            (
                view.source_id,
                edition.language,
                view.version_id,
                view.content_hash,
                view.locator,
                view.span_hash,
            )
            != (self.work, self.language, self.version, self.content_hash, self.locator, self.span_hash)
            or edition.source_id != self.work
            or self.published > day
        ):
            raise SourceUnavailable("Dated source unavailable")
        return view


@dataclass(frozen=True)
class Review:
    reference: str
    start: date
    until: date | None
    reviewed_through: date
    kind: Literal["original", "consolidation", "translation"]
    result: Literal["reviewed", "no_consolidation", "language_gap", "incomplete"]
    selected: Pin
    # Only this exact earlier original may be offered if supporting evidence disappears.
    fallback: Pin | None = None
    requires: tuple[Pin, ...] = ()
    translation: Pin | None = None
    previous: Pin | None = None
    # The effective day comes from the review, never the publication date.
    absent_change: tuple[Pin, date] | None = None
    # The provision this review is of, where a work has reviews of more than one.
    component: str = ""
    # The review's own deadline has passed: its last check is overdue (Q04-T4).
    overdue: bool = False
    # The end of the interval is not known. That is not an open end.
    end_unknown: bool = False

    def pins(self):
        yield from filter(None, (self.selected, self.fallback, self.previous, self.translation))


def _named(service, pins, day) -> list[dict]:
    """Each passage as a reader is offered it, by its citation and edition, in the order of the text."""
    views = [(pin.published, pin.verify(service, day), pin) for pin in pins]
    return [
        {"version": pin.version, "anchor": pin.anchor, "locator": pin.locator, "citation": view.citation,
         "date": published.isoformat()}
        for published, view, pin in sorted(views, key=lambda one: (one[0], one[1].start_byte, one[2].anchor))
    ]  # fmt: skip


def _joined_to(service, records, pin, day, within, *, later: bool) -> list[dict]:
    """The passages reviewed mappings join ``pin`` to, before it or (``later``) after it by ``day``, in the
    order of their places. None of them when any may not be shown: an incomplete list would say that a
    provision was carried over whole when a part of it is held back."""
    found = {
        (r.selected if later else r.previous)
        for r in records
        if r.previous and r.reference and r.result == "reviewed" and not (r.overdue or r.end_unknown)
        and r.reviewed_through <= service.now.date()
        and pin == (r.previous if later else r.selected)
        and (not later or r.start <= day)
    }  # fmt: skip
    if any(one.version not in within for one in found):
        return []
    try:
        return _named(service, found, day)
    except SourceUnavailable:
        return []


OVERDUE = "The last check of this wording is overdue."


def choose(service, reviews, work, language, day, *, explicit=None, anchor=None, within):
    """The reviewed source for one day. ``within``: the editions this reading is open for (an approved
    cohort's, operations.cohorts.opened). One outside it is unavailable, and is named by none inside it."""
    records = tuple(reviews())
    service._require(work)  # a record that is not public is unavailable, whatever its reviews say
    mine = {p for r in records for p in r.pins() if p.work == work}
    here = {p.version for p in mine if p.language == language} or {p.version for p in mine}
    if here and not any(version in within for version in sorted(here)):
        raise SourceUnavailable("Dated source unavailable")  # not open for any of it: no question is named
    if day > service.now.date():
        raise Unresolved("future_day")
    if anchor is not None:
        # One provision of a work that has reviews of several: only the reviews of the provision asked.
        parts = {r.component for r in records if any((p.work, p.anchor) == (work, anchor) for p in r.pins())}
        if not parts:
            raise Unresolved("provision")
        if len(parts) > 1:
            joined = {r.component for r in records
                      if r.previous and anchor in (r.previous.anchor, r.selected.anchor)}  # fmt: skip
            if not parts <= joined:  # two reviews of one passage that no mapping relates: not settled
                raise Unresolved("overlap")
            return _among(service, records, sorted(parts), work, language, day, explicit, anchor, within)
        mine = tuple(r for r in records if r.component in parts or r.selected.work != work)
        return _chosen(service, mine, records, work, language, day, explicit, within)
    return _chosen(service, records, records, work, language, day, explicit, within)


def _among(service, records, parts, work, language, day, explicit, anchor, within):
    """A provision that was divided, or that joins several: the reviews of each part of it answer for
    themselves. One passage between them is the answer. More than one is a question with its choices, never
    the first of them (S4)."""
    found, none = [], None
    for part in parts:
        mine = tuple(r for r in records if r.component == part or r.selected.work != work)
        try:
            found.append(_chosen(service, mine, records, work, language, day, explicit, within))
        except Unresolved as refused:
            if refused.question != "no_review":
                raise
            none = refused
    if not found:
        raise none
    named = {(c["version"], c["anchor"]): c for c in found}
    if len(named) == 1:
        return found[0]
    if any(c["source_only"] for c in found):
        raise Unresolved("overlap")
    mapped = [(r.previous, r.selected) for r in records if r.previous and r.selected.work == work]
    after = {new.anchor for old, new in mapped if old.anchor == anchor}
    before = {old.anchor for old, new in mapped if new.anchor == anchor}
    here = {at for _, at in named}
    question = "divided" if here <= after else "joined" if here <= before else None
    if question is None:
        raise Unresolved("overlap")
    offered = {p for r in records for p in r.pins() if (p.version, p.anchor) in named}
    raise Unresolved(question, tuple(_named(service, offered, day)))


def _chosen(service, records, every, work, language, day, explicit, within):
    """The one review of ``records`` that answers for the day. ``every``: the work's reviews of all its
    provisions, which say what a passage was joined to."""
    choices = [
        r
        for r in records
        if r.selected.work == work
        and r.selected.language == language
        and r.start <= day <= r.reviewed_through
        and (r.until is None or day < r.until)
    ]
    if not choices:
        raise Unresolved("no_review")
    if len(choices) > 1:
        for one in choices:
            one.selected.verify(service, day)  # a hidden edition is never hinted at
        parts = {one.component for one in choices}
        raise Unresolved("several_provisions" if len(parts) == len(choices) else "overlap")
    review = choices[0]
    pin = review.selected
    if (
        not review.reference
        or review.reviewed_through > service.now.date()
        or (
            review.kind not in ("original", "consolidation", "translation")
            or review.result not in ("reviewed", "no_consolidation", "language_gap", "incomplete")
            or (review.result != "reviewed" and review.kind != "original")
        )
    ):
        raise SourceUnavailable("Incomplete date review")
    kind = review.kind
    result = review.result
    earlier, later, beside = [], [], []
    translation = None
    missing = None
    unsettled = review.overdue or review.end_unknown
    try:
        if unsettled and kind != "original":
            # No dated conclusion from a review that is overdue or whose end is not known: only the
            # separately reviewed original may still open.
            raise SourceUnavailable("Unsettled date review")
        view = pin.verify(service, day)
        for support in review.requires:
            support.verify(service, day)
        if review.absent_change:
            amendment, effective = review.absent_change
            if (
                amendment not in review.requires
                or effective > day
                or result not in ("no_consolidation", "language_gap")
            ):
                raise SourceUnavailable("Invalid amendment context")
            missing = (
                amendment.verify(service, day).citation
                + " took effect on "
                + effective.isoformat()
                + " and is absent from this edition."
            )
        if review.previous:
            prior = review.previous
            if (prior.work, prior.language) != (work, language) or prior.published >= pin.published:
                raise SourceUnavailable("Invalid dated correspondence")
            prior.verify(service, day)
        if kind in ("consolidation", "translation") and not review.requires:
            raise SourceUnavailable("No amendment support")
    except SourceUnavailable:
        if not review.fallback or (review.fallback.work, review.fallback.language) != (work, language):
            raise SourceUnavailable("Dated evidence unavailable") from None
        if review.fallback.published > pin.published or not any(
            r.selected == review.fallback
            and r.kind == "original"
            and r.reference
            and r.reviewed_through <= service.now.date()
            for r in records
        ):
            raise SourceUnavailable("Unverified original") from None
        pin = review.fallback
        view = pin.verify(service, day)
        result, kind = "incomplete", "original"
    if unsettled:
        result = "incomplete"
    if result == "reviewed":
        edition, _, _ = service.version(pin.version)
        changes = view.unapplied_changes or ()
        if (
            (edition.effective_from and day < edition.effective_from)
            or (edition.effective_until and day >= edition.effective_until)
            or (view.warnings and not changes)
            or (view.unapplied_changes_total or 0) != len(changes)
            or any(change.timing != "prospective" for change in changes)
        ):
            result = "incomplete"
    if explicit and pin.version != explicit:
        # Reopening a pin must never silently select a different printed edition.
        known = {
            (r.selected, r.kind)
            for r in every
            if (r.selected.work, r.selected.language, r.selected.version) == (work, language, explicit)
            and (r in records or (review.previous and r.selected == review.previous))
            and r.reference
            and r.reviewed_through <= service.now.date()
            and r.kind in ("original", "consolidation", "translation")
        }
        if len(known) != 1:
            raise SourceUnavailable("Unrecognised source designation")
        source, source_kind = known.pop()
        source_view = source.verify(service, service.now.date())
        if result == "reviewed" and source == review.previous:
            later = _joined_to(service, every, source, day, within, later=True)
        if result != "incomplete":
            result = "explicit"
        kind, pin, view = source_kind, source, source_view
    if pin.version not in within:
        raise SourceUnavailable("Dated source unavailable")
    if result == "reviewed" and review.previous:
        # The earlier passages reviewed mappings join this one to, to open on their own (AT11.1), and the
        # others each of those was divided into. Where one may not be shown, none is said to be the same.
        earlier = _joined_to(service, every, pin, day, within, later=False)
        for old in {r.previous for r in every if r.previous and r.selected == pin} if earlier else ():
            carried = _joined_to(service, every, old, day, within, later=True)
            if not carried:
                earlier, beside = [], []
                break
            beside += [one for one in carried if one["anchor"] != pin.anchor and one not in beside]
    if (
        result in ("language_gap", "no_consolidation")
        and review.translation
        and review.translation.published <= day
    ):
        tr = review.translation
        if tr.language == language and tr.work != work and tr.version in within:
            try:
                tr.verify(service, day)
            except SourceUnavailable:
                pass
            else:
                translation = {
                    "work": tr.work,
                    "version": tr.version,
                    "anchor": tr.anchor,
                    "locator": tr.locator,
                    "date": tr.published.isoformat(),
                }
    month = "January February March April May June July August September October November December".split()[
        day.month - 1
    ]
    when = f"{day.day} {month} {day.year}"
    warnings = {
        "reviewed": [],
        "explicit": [f"Explicit source only. This quotation does not establish the wording on {when}."],
        "no_consolidation": [
            f"No consolidated wording has been verified for {when}. This quotation is from the original enactment."
        ],
        "language_gap": [f"No consolidation in this language has been verified for {when}."],
        "incomplete": [INCOMPLETE],
    }[result]
    if missing and result in ("no_consolidation", "language_gap"):
        warnings.append(missing)
    if review.overdue:
        warnings.append(OVERDUE)
    return {
        "requested_day": day.isoformat(),
        "reviewed_through": review.reviewed_through.isoformat(),
        "edition_day": pin.published.isoformat(),
        "language": language,
        "edition": kind,
        "version": pin.version,
        "anchor": pin.anchor,
        "locator": pin.locator,
        "source_only": result != "reviewed",
        "warnings": warnings,
        "earlier": earlier,
        "beside": beside,
        "later": later,
        "translation": translation,
    }  # fmt: skip


def read(service, reviews, work, language, day, explicit=None, *, anchor=None, within):
    decision = choose(service, reviews, work, language, day, explicit=explicit, anchor=anchor, within=within)
    answer = service.reading(work, version_id=decision["version"], language=language)
    shown = answer["text"]
    if not shown or answer["missed"] or shown["id"] != decision["version"] or shown["language"] != language:
        raise SourceUnavailable("Dated source unavailable")
    # Limit the response to exactly the reviewed language and source.
    answer["texts"] = [t for t in answer["texts"] if t["id"] == shown["id"]]
    return answer | {
        "dated_context": decision,
        "dated_passages": True,
        "notice": " ".join(decision["warnings"]) or None,
    }


UNALIGNED = "The two passages are shown as two sources. Their correspondence has not been verified."
ONE_SIDE = "Only one of the two days has a reviewed source. This is not a comparison."


def compare(service, reviews, work, language, days, anchor=None, *, within):
    """Two days of one provision, side by side (Q04-T8). Each side is chosen as a reading of that day is,
    alone, and keeps its own day, edition, warnings and bytes. The pair is called verified only when both
    sides are reviewed wording and either both are the same passage of the same edition or a reviewed
    mapping joins the earlier passage to the later one. Nothing is inferred from numbering and no words
    are composed: a difference is told as two exact passages. Where a provision was divided or joined, the
    side that is in several passages gives none and names them all in ``choices``. A side with no reviewed source is absent,
    never replaced, and then there is no comparison at all: ``questions`` says what is unresolved about
    it, where that may be told. ``anchor`` names the provision, for a work with reviews of several."""
    sides, questions, refusals, choices = [], [], [], []
    for day in days:
        try:
            context = choose(service, reviews, work, language, day, anchor=anchor, within=within)
            passage = service.anchor(context["anchor"], as_of=day)
            if passage.version_id != context["version"]:
                raise SourceUnavailable("Dated source unavailable")
        except SourceUnavailable as refused:
            sides.append(None)
            refusals.append(refused)
            questions.append(str(refused) if isinstance(refused, Unresolved) else None)
            choices.append(list(getattr(refused, "choices", ())))
            continue
        questions.append(None)
        choices.append([])
        sides.append(
            {
                "requested_day": day.isoformat(),
                "dated_context": context,
                "version_id": passage.version_id,
                "anchor_id": passage.anchor_id,
                "locator": passage.locator,
                "citation": passage.citation,
                "text": passage.text,
                "content_hash": passage.content_hash,
                "span_hash": passage.span_hash,
                "official_url": passage.official_url,
            }
        )
    if all(side is None for side in sides):
        raise next((r for r in refusals if isinstance(r, Unresolved)), refusals[0])
    answer = {"language": language, "sides": sides, "questions": questions, "choices": choices, "verified": False,
              "relation": None, "notice": ONE_SIDE}  # fmt: skip
    if None in sides:
        return answer
    first, second = sorted(sides, key=lambda side: side["requested_day"])
    a, b = first["dated_context"], second["dated_context"]
    answer["notice"] = UNALIGNED
    if a["source_only"] or b["source_only"]:
        return answer
    if (a["version"], a["anchor"]) == (b["version"], b["anchor"]):
        relation = "same_passage"
    elif any((e["version"], e["anchor"]) == (a["version"], a["anchor"]) for e in b["earlier"]):
        # Reviewed mappings join the two: whole, or as one of the parts the earlier was divided into, or
        # as one of several the later joins.
        relation = "divided" if b["beside"] else "joined" if len(b["earlier"]) > 1 else "mapped"
    else:
        return answer
    return answer | {
        "verified": True,
        "relation": relation,
        "notice": None,
        "wording_differs": first["text"] != second["text"],
        "label_differs": first["locator"] != second["locator"],
    }
