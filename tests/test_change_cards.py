"""M11a (M11-T3, M11-T6a): a change's card says what was observed and no more, and a list of matches says
what it may be taken to mean."""

import json
import re

import pytest

from changes import cards
from changes.cards import (
    DIFF_LIMITED,
    DIFF_WORDING,
    EMPTY,
    NO_COMPARISON,
    NO_PROVISION_DIFFERS,
    POSITIVE,
    card,
)

RECORDED = "2026-12-01T09:30:00Z"


def published(diff):
    return {"event_type": "text_version_published", "committed_at": RECORDED, "version_diff": diff}


def value(found, label):
    return next((line["value"] for line in found["lines"] if line["label"] == label), None)


@pytest.mark.parametrize("listed", [1, 5, 6, 199, 200])
def test_a_text_card_counts_only_what_the_change_lists(listed):
    diff = {
        "prior_version_id": "v1",
        "added": [f"s-{i}" for i in range(listed)],
        "removed": [],
        "changed": [],
    }
    found = card(published(diff))
    assert value(found, "Provisions added").startswith(f"{listed} listed: s-0")
    assert ("more listed" in value(found, "Provisions added")) == (listed > 5)
    assert value(found, "Provisions removed") is None and value(found, "Provisions changed") is None
    assert found["notes"] == [DIFF_WORDING]


@pytest.mark.parametrize("real", [201, 205, 2005])
def test_a_limited_list_says_so_and_never_how_many_it_left_out(real):
    # As recorded (changes.record._version_diff): each list is cut at 200 and the cut is flagged.
    diff = {
        "prior_version_id": "v1",
        "added": [f"s-{i}" for i in range(real)][:200],
        "removed": ["sch-1", "sch-1-para-2"],
        "changed": [f"s-{i}" for i in range(real)][:200],
        "truncated": True,
    }
    found = card(published(diff))
    assert found["notes"] == [DIFF_WORDING, DIFF_LIMITED]
    said = json.dumps(found)
    assert "200 listed" in said and "2 listed: sch-1, sch-1-para-2" in said
    # No count of what is not listed: the only numbers said are those of the lists themselves.
    numbers = {
        int(n) for line in found["lines"] for n in re.findall(r"(?<![-\w])\d+(?![-\w])", line["value"])
    }
    assert numbers == {200, 195, 2}


def test_a_missing_comparison_is_only_unavailable():
    for diff in (None, "hidden", []):
        found = card(published(diff))
        assert found["lines"] == [] and found["notes"] == [NO_COMPARISON]
        assert not any(
            w in json.dumps(found).lower() for w in ("earlier", "parent", "prior", "hidden", "withheld")
        )
    same = card(published({"prior_version_id": "v1", "added": [], "removed": [], "changed": []}))
    assert value(same, "Compared with the earlier text") == NO_PROVISION_DIFFERS
    assert "No numbered provision differs" in NO_PROVISION_DIFFERS and "not compared" in NO_PROVISION_DIFFERS


def effect(**fields):
    base = {
        "kind": "amended",
        "scope": "provisions",
        "provisions": ["s. 4", "s. 9(2)"],
        "review_state": "reviewed",
    }
    return {
        "event_type": "legal_effect_recorded",
        "committed_at": RECORDED,
        "legal_effect": base | fields,
        "legal_effective": None,
    }


@pytest.mark.parametrize(
    "date, precision, shown",
    [
        ("2024-03-05", "day", "5 March 2024"),
        ("2024-03-01", "month", "March 2024"),
        ("2024-03", "month", "March 2024"),
        ("2024-01-01", "year", "2024"),
        ("2024", "year", "2024"),
        ("2024-03-05", "unknown", "Date not recorded"),
        ("2024-03-05", None, "Date not recorded"),
        (None, "day", "Date not recorded"),
        ("2024-13-45", "day", "Date not recorded"),
    ],
)
def test_a_legal_date_is_shown_as_precisely_as_recorded_and_no_more(date, precision, shown):
    found = card(effect(effective_date=date, precision=precision))
    assert value(found, "Takes effect") == shown
    # A calendar date: no day invented, no time, no time zone.
    assert not any(mark in shown for mark in ("T", "UTC", ":", "+"))


def test_a_legal_effect_card_says_direction_scope_review_and_conditions():
    found = card(
        effect(by={"id": "ng-act-2", "title": "Finance Act 2024", "citation": None})
        | {
            "legal_effective": {
                "from": "2024-03-05",
                "precision": "day",
                "conditions": ["On notice in the Gazette"],
            }
        }
    )
    assert value(found, "Effect") == "Amended" and value(found, "Applies to") == "s. 4, s. 9(2)"
    by = next(line for line in found["lines"] if line["label"] == "Asserted by")
    assert (by["value"], by["work_id"]) == ("Finance Act 2024", "ng-act-2")
    assert value(found, "Takes effect") == "5 March 2024"
    assert value(found, "Condition") == "On notice in the Gazette"
    assert value(found, "Review") == "Checked by a reviewer"
    whole = card(effect(scope="whole", provisions=[], of={"id": "x", "title": "Old Act"}))
    assert value(whole, "Applies to") == "The whole record" and value(whole, "Affects") == "Old Act"
    # A record that is not public is not named, and nothing stands in for it.
    unnamed = card(effect(by={"id": "ng-hidden"}))
    assert value(unnamed, "Asserted by") is None and "ng-hidden" not in json.dumps(unnamed)
    assert value(card(effect(review_state="withdrawn")), "Review") == "Withdrawn after review"


def test_the_three_dates_of_a_change_each_keep_their_own_name():
    found = card(
        published(None) | {"observed_at": "2026-11-30T08:00:00Z", "publisher_published_at": "2026-11-28"}
    )
    assert [(d["label"], d["value"], d["kind"]) for d in found["dates"]] == [
        ("Recorded by Open Alvary", RECORDED, "instant"),
        ("Observed at the source", "2026-11-30T08:00:00Z", "instant"),
        ("Published by the source", "2026-11-28", "as_given"),
    ]
    assert [d["label"] for d in card(published(None))["dates"]] == ["Recorded by Open Alvary"]


def test_a_correction_names_its_fields_and_never_their_values():
    event = {
        "event_type": "metadata_corrected",
        "committed_at": RECORDED,
        "changed_fields": [
            "legal_status_detail",
            "status_as_of",
            "status_note",
            "title",
            "status_note",
            "new_thing",
        ],
        "previous": {"title": "Old secret title", "status_note": "Privileged note"},
        "summary": "Details corrected.",
    }
    found = card(event)
    assert value(found, "Fields corrected") == (
        "Legal status detail, Status date, Status note, Title, New thing"
    )
    said = json.dumps(found)
    assert "Old secret title" not in said and "Privileged note" not in said
    assert card(event | {"changed_fields": []})["lines"] == []


def test_other_kinds_of_change_have_no_lines_and_with_card_keeps_the_event():
    event = {"event_type": "withdrawal", "committed_at": RECORDED, "summary": "Withdrawn."}
    assert card(event)["lines"] == [] and card(event)["notes"] == []
    assert cards.with_card(event) == event | {"card": card(event)}


PLACES = {
    "jurisdictions": [
        {
            "id": "ng",
            "name": "Nigeria",
            "last_change_at": RECORDED,
            "last_checked_at": None,
            "known_gaps": None,
        },
        {
            "id": "gh",
            "name": "Ghana",
            "last_change_at": None,
            "last_checked_at": RECORDED,
            "known_gaps": None,
        },
        {
            "id": "rw",
            "name": "Rwanda",
            "last_change_at": RECORDED,
            "last_checked_at": RECORDED,
            "known_gaps": ["Official Gazette no. 12 of 2025 is missing", "French texts are overdue"],
        },
    ]
}


def test_coverage_wording_differs_for_an_empty_and_a_non_empty_list():
    assert cards.coverage(0, PLACES, ["gh"])["wording"] == EMPTY
    # A country never checked, or not covered at all: an empty list there is not a checked one.
    assert cards.coverage(0, PLACES)["wording"] == cards.UNCHECKED
    assert cards.coverage(0, PLACES, ["gh", "ke"])["wording"] == cards.UNCHECKED
    assert cards.coverage(1, PLACES)["wording"] == cards.coverage(40, PLACES)["wording"] == POSITIVE
    assert EMPTY != POSITIVE and "No matching records were observed" in EMPTY
    for wording in (EMPTY, POSITIVE):
        assert wording.endswith("Some sources may be delayed, missing, or unreviewed.")
        assert "no changes" not in wording.lower() and "nothing changed" not in wording.lower()


def test_coverage_says_what_is_known_of_each_country_looked_at():
    found = cards.coverage(0, PLACES)
    states = {s["id"]: s["state"] for s in found["status"]}
    assert states == {"ng": "unavailable", "gh": "checked", "rw": "incomplete"}
    wording = {s["id"]: s["wording"] for s in found["status"]}
    assert "not recorded" in wording["ng"] and "no gaps recorded" in wording["gh"]
    assert "Gazette no. 12 of 2025 is missing; French texts are overdue." in wording["rw"]
    # Only the countries a monitor looks at, and one that holds nothing public is said not to be covered.
    one = cards.coverage(3, PLACES, ["rw", "ke"])
    assert [s["id"] for s in one["status"]] == ["rw"] and one["not_covered"] == ["ke"]
    assert cards.coverage(0, {"jurisdictions": []}) == {
        "wording": cards.UNCHECKED,
        "status": [],
        "not_covered": [],
    }
