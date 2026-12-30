"""The assistant's monthly allowance: what people are shown of it, when they are warned, and when it stops."""

import json
from datetime import date

import pytest

from accounts.assistant import DEFAULT, TYPICAL, allowance, next_month, rounded, standing
from accounts.store import TIERS

MID = date(2027, 1, 16)


def shown(messages, used_messages, day=MID):
    return standing(messages, round(used_messages * TYPICAL), day)


def test_what_is_used_is_told_as_a_percentage_and_the_rest_as_messages():
    told = shown(200, 64, date(2027, 1, 20))
    assert told["used_percent"] == 32 and told["about_left"] == 135 and told["about_total"] == 200
    assert told["resets_on"] == "2027-02-01" and told["state"] == "ok"


def test_nobody_is_shown_what_it_costs_us():
    assert set(shown(200, 63)) == {
        "state",
        "used_percent",
        "about_left",
        "about_total",
        "resets_on",
        "runs_out_on",
    }


@pytest.mark.parametrize(
    "used, percent, state",
    [
        (0, 0, "ok"),
        (0.01, 1, "ok"),
        (159.99, 79, "ok"),
        (160, 80, "low"),
        (199.9, 99, "low"),
        (200, 100, "used_up"),
        (207, 100, "used_up"),
    ],
)
def test_it_is_full_only_when_nothing_is_left(used, percent, state):
    told = shown(200, used, date(2027, 1, 31))
    assert (told["used_percent"], told["state"]) == (percent, state)


def test_a_fast_pace_is_warned_of_but_not_from_the_first_days():
    told = shown(200, 120)
    assert told["state"] == "pace" and told["runs_out_on"] == "2027-01-26"
    assert shown(200, 60, date(2027, 1, 2))["state"] == "ok"
    assert shown(200, 30)["state"] == "ok"
    assert shown(200, 100, date(2027, 1, 31))["runs_out_on"] is None


def test_a_month_is_a_calendar_month():
    assert next_month(date(2026, 12, 31)) == date(2027, 1, 1) and next_month(date(2028, 2, 29)) == date(
        2028, 3, 1
    )


def test_an_estimate_is_rounded_down():
    assert [rounded(n) for n in (0, 7, 19, 23, 137, 1994)] == [0, 7, 19, 20, 135, 1950]


def test_each_plan_holds_what_the_owner_decided():
    plans = {t["id"]: t["allowance"].get("ai_messages") for t in json.loads(TIERS.read_text())}
    assert (plans["starter"], plans["developer"], plans["small-team"], plans["team"]) == (
        20,
        200,
        600,
        2000,
    ) and plans["law-check"] == 0
    assert allowance({"state": "active", "tier": {"allowance": {}}}) == DEFAULT
    assert allowance({"state": "suspended", "tier": {"allowance": {"ai_messages": 200}}}) == 0
