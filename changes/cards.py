"""What a change says of itself on a page: the "what changed" card and the coverage wording (M11a).

One wording for the website and the console, made from a change as it is served (changes.feed.Feed.project),
so a card can never say more than the feed does. A card shows what was observed and counts only what it
lists: it never says how many differences a limited list left out, never hints that a comparison exists
where none is told, and names the fields a correction changed, not their values.
"""

from datetime import date

DIFF_WORDING = (
    "These are observed text differences. More differences may exist when the list is limited."
    " A missing comparison means no verified comparison is available."
)
DIFF_LIMITED = "The list of differences is limited. More differences may exist."
NO_PROVISION_DIFFERS = (
    "No numbered provision differs. The title, notes, quoted words or layout may: they are not compared."
)
NO_COMPARISON = "No verified comparison is available."
EMPTY = (
    "No matching records were observed in the sources listed for this period."
    " Some sources may be delayed, missing, or unreviewed."
)
# Where no check of the sources is recorded, an empty list may not be read as a checked one.
UNCHECKED = (
    "No matching records were observed. When these sources were last checked is not recorded, so an empty"
    " list does not mean that nothing changed."
)
POSITIVE = (
    "Showing observed matches from the listed sources. Some sources may be delayed, missing, or unreviewed."
)
SHOWN = 5  # provisions named on a card, of those the change lists

FIELDS = {
    "title": "Title",
    "citation": "Citation",
    "legal_status": "Legal status",
    "legal_status_detail": "Legal status detail",
    "status_as_of": "Status date",
    "status_note": "Status note",
    "authority_id": "Authority",
    "jurisdiction_id": "Jurisdiction",
    "document_type": "Document type",
    "language": "Language",
    "summary": "Summary",
    "canonical_url": "Official source",
    "date_enacted": "Date made",
    "date_published": "Date published",
    "date_commenced": "Commencement date",
    "relations": "Related records",
    "publications": "Where it was published",
    "details": "Details of how it was made",
}
REVIEW = {
    "reviewed": "Checked by a reviewer",
    "approved": "Checked by a reviewer",
    "proposed": "Proposed, not yet checked",
    "machine": "Found by machine, not yet checked",
    "withdrawn": "Withdrawn after review",
}
MONTHS = "January February March April May June July August September October November December".split()


def _words(value: str) -> str:
    return value.replace("_", " ").strip().capitalize()


def a_date(value, precision: str | None) -> str | None:
    """A legal date as precisely as it was recorded and no more: a day, a month or a year. A date is a
    calendar date: it has no time and no time zone. None when no date, or no usable one, was recorded."""
    if not isinstance(value, str) or precision not in ("day", "month", "year"):
        return None
    try:
        year, month, day = int(value[:4]), int(value[5:7] or 1), int(value[8:10] or 1)
        date(year, month, day)
    except ValueError:
        return None
    if precision == "year":
        return str(year)
    if precision == "month":
        return f"{MONTHS[month - 1]} {year}"
    return f"{day} {MONTHS[month - 1]} {year}"


def _listed(label: str, locators: list) -> dict | None:
    """A line for the provisions the change lists: how many are listed, and the first few."""
    if not locators:
        return None
    named = ", ".join(str(v) for v in locators[:SHOWN])
    more = len(locators) - SHOWN
    return {
        "label": label,
        "value": f"{len(locators)} listed: {named}" + (f" and {more} more listed" if more > 0 else ""),
    }


def _text_published(event: dict) -> tuple[list, list]:
    diff = event.get("version_diff")
    if not isinstance(diff, dict):
        return [], [NO_COMPARISON]
    lines = [
        _listed(label, diff.get(key) or [])
        for label, key in (
            ("Provisions added", "added"),
            ("Provisions removed", "removed"),
            ("Provisions changed", "changed"),
        )
    ]
    lines = [line for line in lines if line]
    if not lines:
        # The comparison is of provisions only. A correction to a title, a note or quoted words is not in it, and
        # the text was replaced for some reason: "no differences" would be false.
        lines = [{"label": "Compared with the earlier text", "value": NO_PROVISION_DIFFERS}]
    return lines, [DIFF_WORDING] + [DIFF_LIMITED] * bool(diff.get("truncated"))


def _legal_effect(event: dict) -> tuple[list, list]:
    effect = event.get("legal_effect")
    if not isinstance(effect, dict):
        return [], []
    lines = [{"label": "Effect", "value": _words(str(effect.get("kind") or "")) or "Not recorded"}]
    for side, label in (("by", "Asserted by"), ("of", "Affects")):
        other = effect.get(side)
        # A record that is not public is not named, and nothing is said in its place.
        if isinstance(other, dict) and other.get("title"):
            lines.append({"label": label, "value": other["title"], "work_id": other.get("id")})
    provisions = effect.get("provisions") or []
    if effect.get("scope") in (None, "whole", "record") or not provisions:
        lines.append({"label": "Applies to", "value": "The whole record"})
    else:
        lines.append({"label": "Applies to", "value": ", ".join(str(p) for p in provisions)})
    when = event.get("legal_effective") or {}
    precision = effect.get("precision") or when.get("precision")
    shown = a_date(effect.get("effective_date") or when.get("from"), precision)
    lines.append({"label": "Takes effect", "value": shown or "Date not recorded"})
    for condition in when.get("conditions") or effect.get("conditions") or []:
        if isinstance(condition, str) and condition.strip():
            lines.append({"label": "Condition", "value": condition.strip()})
    if effect.get("review_state"):
        state = str(effect["review_state"])
        lines.append({"label": "Review", "value": REVIEW.get(state, _words(state))})
    return lines, []


def _corrected(event: dict) -> tuple[list, list]:
    fields = [FIELDS.get(f, _words(str(f))) for f in event.get("changed_fields") or []]
    if not fields:
        return [], []
    return [{"label": "Fields corrected", "value": ", ".join(dict.fromkeys(fields))}], []


# The whole of what a reference says. It is never a reading of how one record treats the other.
REFERENCE_NOTE = "No assessment of judicial treatment."


def _reference(event: dict) -> tuple[list, list]:
    reference = event.get("reference")
    by = (reference or {}).get("by") if isinstance(reference, dict) else None
    # A citing record that is not public is not named, and nothing is said in its place.
    if not isinstance(by, dict) or not by.get("title"):
        return [], []
    lines = [{"label": "Cited by", "value": by["title"], "work_id": by.get("id")}]
    title = (event.get("work") or {}).get("title")
    if title:
        lines.append(
            {"label": "Reviewed reference to", "value": title, "work_id": (event.get("work") or {}).get("id")}
        )
    if reference.get("review_state"):
        state = str(reference["review_state"])
        lines.append({"label": "Review", "value": REVIEW.get(state, _words(state))})
    return lines, [REFERENCE_NOTE]


KINDS = {
    "reference_recorded": _reference,
    "text_version_published": _text_published,
    "legal_effect_recorded": _legal_effect,
    "metadata_corrected": _corrected,
}


def card(event: dict) -> dict:
    """What to show under a change's summary: ``lines`` of {label, value} (``work_id`` where the value
    names a public record), ``notes`` to read with them, and the three dates a change can carry, each
    under its own name."""
    lines, notes = KINDS.get(event.get("event_type"), lambda e: ([], []))(event)
    dates = [{"label": "Recorded by Open Alvary", "value": event.get("committed_at"), "kind": "instant"}]
    if event.get("observed_at"):
        dates.append({"label": "Observed at the source", "value": event["observed_at"], "kind": "instant"})
    if event.get("publisher_published_at"):
        dates.append(
            {"label": "Published by the source", "value": event["publisher_published_at"], "kind": "as_given"}
        )
    return {"lines": lines, "notes": notes, "dates": dates}


def with_card(event: dict) -> dict:
    return event | {"card": card(event)}


def coverage(matches: int, feed_coverage: dict, jurisdictions: list[str] | None = None) -> dict:
    """What a list of matches may be taken to mean: the wording for an empty and for a non-empty list,
    and, for each country looked at, what is known of how complete its record is. Where a check, a
    cadence or a list of gaps is not recorded, it is said to be unavailable, never left to look complete."""
    wanted = set(jurisdictions or ())
    status = []
    for place in feed_coverage.get("jurisdictions") or []:
        if wanted and place["id"] not in wanted:
            continue
        gaps = place.get("known_gaps")
        status.append(
            {
                "id": place["id"],
                "name": place["name"],
                "last_change_at": place.get("last_change_at"),
                "last_checked_at": place.get("last_checked_at"),
                "known_gaps": gaps,
                "state": "incomplete"
                if gaps
                else "unavailable"
                if place.get("last_checked_at") is None
                else "checked",
                "wording": (
                    "Known gaps in what is held: " + "; ".join(str(g) for g in gaps) + "."
                    if gaps
                    else "When this country's sources were last checked is not recorded."
                    if place.get("last_checked_at") is None
                    else "Sources checked; no gaps recorded."
                ),
            }
        )
    missing = sorted(wanted - {s["id"] for s in status})
    return {
        "wording": POSITIVE
        if matches
        else EMPTY
        if status and not missing and all(s["last_checked_at"] is not None for s in status)
        else UNCHECKED,
        "status": status,
        # A country chosen that holds no public record: nothing can be observed there.
        "not_covered": missing,
    }
