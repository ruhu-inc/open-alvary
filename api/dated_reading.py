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
    "future_day": "The day asked for has not come yet. Reviewed wording is given only up to today.",
    "no_review": "No reviewed wording covers this day. It may be before the first day reviewed, after the last, or between two.",
    "overlap": "More than one reviewed wording claims this day, and it is not settled which one applies.",
    "several_provisions": "Several provisions have their own reviewed wording for this day. Ask for one of them.",
    "provision": "This provision has no review of its wording by date.",
}


class Unresolved(SourceUnavailable):
    """No answer for the day asked, for a reason that may be told: it names no source and no person."""

    def __init__(self, question: str):
        super().__init__(QUESTIONS[question])
        self.question = question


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
        if len(parts) != 1:
            raise Unresolved("overlap" if parts else "provision")
        records = tuple(r for r in records if r.component in parts or r.selected.work != work)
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
    previous = None
    mapped_to = None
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
            previous = prior.anchor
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
        result, kind, previous = "incomplete", "original", None
    if unsettled:
        result, previous = "incomplete", None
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
            for r in records
            if (r.selected.work, r.selected.language, r.selected.version) == (work, language, explicit)
            and r.reference
            and r.reviewed_through <= service.now.date()
            and r.kind in ("original", "consolidation", "translation")
        }
        if len(known) != 1:
            raise SourceUnavailable("Unrecognised source designation")
        source, source_kind = known.pop()
        source_view = source.verify(service, service.now.date())
        if result == "reviewed" and source.anchor == previous:
            mapped_to = {"anchor": pin.anchor, "version": pin.version, "locator": pin.locator}
        if result != "incomplete":
            result = "explicit"
        kind, pin, view, previous = source_kind, source, source_view, None
    if pin.version not in within:
        raise SourceUnavailable("Dated source unavailable")
    if previous and review.previous.version not in within:
        previous = None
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
        "previous_anchor": previous if result == "reviewed" else None,
        # The earlier passage a reviewed mapping joins this one to, to open on its own (AT11.1).
        "previous": {"version": review.previous.version, "anchor": previous,
                     "locator": review.previous.locator, "date": review.previous.published.isoformat()}
        if previous and result == "reviewed" else None,
        "translation": translation,
        "mapped_to": mapped_to,
    }  # fmt: skip


def read(service, reviews, work, language, day, explicit=None, *, within):
    decision = choose(service, reviews, work, language, day, explicit=explicit, within=within)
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
    are composed: a difference is told as two exact passages. A side with no reviewed source is absent,
    never replaced, and then there is no comparison at all: ``questions`` says what is unresolved about
    it, where that may be told. ``anchor`` names the provision, for a work with reviews of several."""
    sides, questions, refusals = [], [], []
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
            continue
        questions.append(None)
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
    answer = {"language": language, "sides": sides, "questions": questions, "verified": False,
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
    elif b["previous_anchor"] == a["anchor"]:
        relation = "mapped"  # the later review names the earlier passage, by a reviewed mapping
    else:
        return answer
    return answer | {
        "verified": True,
        "relation": relation,
        "notice": None,
        "wording_differs": first["text"] != second["text"],
        "label_differs": first["locator"] != second["locator"],
    }
