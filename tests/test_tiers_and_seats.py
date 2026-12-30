"""The plans' seats and listings in accounts/tiers.json (docs: teams-and-seats §2). The owner approved showing the
prices, and the Small team plan, on 2026-12-29; charging stays off until Stripe is set up. The seat rules
themselves are tested against PostgreSQL in tests/test_postgres_seats.py."""

import json
from pathlib import Path

TIERS = json.loads((Path(__file__).resolve().parents[1] / "accounts" / "tiers.json").read_text())
BY_ID = {tier["id"]: tier for tier in TIERS}


def test_each_plan_names_its_seats():
    assert {tier["id"]: tier["allowance"]["members"] for tier in TIERS} == {
        "starter": 1,
        "developer": 1,
        "small-team": 3,
        "team": 5,
        "enterprise": 10,
        "public-interest": 5,
        "pilot": 5,
        "partner": 10,
        "sovereign": 10,
        "law-check": 1,
    }


def test_developer_keeps_its_id_and_is_shown_as_pro():
    assert BY_ID["developer"]["name"] == "Pro" and BY_ID["team"]["name"] == "Team"


def test_the_listed_prices_are_the_ones_the_owner_approved():
    listed = {t["id"]: t["listing"].get("usd") for t in TIERS if "action" in t.get("listing", {})}
    assert listed == {
        "starter": None,
        "developer": {"month": 49, "year": 490},
        "small-team": {"month": 149, "year": 1490},
        "team": {"month": 399, "year": 3990},
        "enterprise": None,
    }
    for tier in TIERS:  # the words beside a price say the same figures
        if usd := tier.get("listing", {}).get("usd"):
            assert tier["listing"]["price"] == f"${usd['month']}"
            assert tier["listing"]["note"] == f"a month, or ${usd['year']:,} a year"


def test_checkout_sells_every_priced_plan_at_the_listed_price():
    from accounts.billing import LOOKUP_KEYS, PRICE_ENV, SELF_SERVE
    from tests.stripe_stand_in import PRICES

    priced = {t["id"]: t["listing"]["usd"] for t in TIERS if t.get("listing", {}).get("usd")}
    assert set(priced) == set(SELF_SERVE)
    assert LOOKUP_KEYS.keys() == PRICE_ENV.keys() == {(p, i) for p in priced for i in ("month", "year")}
    for (plan, interval), key in LOOKUP_KEYS.items():
        assert PRICES[key] == priced[plan][interval] * 100


def test_starter_and_pro_are_one_country_and_team_five_and_the_rest_cover_every_country():
    # The owner's decisions of 2026-11-24 (Pro was 2) and 2026-11-25 (Starter read every country).
    # Public interest keeps every country for an operator's grant; it is not listed (owner, 2026-11-25).
    assert {
        tier["id"]: tier["allowance"]["jurisdictions"]
        for tier in TIERS
        if "jurisdictions" in tier["allowance"]
    } == {
        "starter": 1,
        "developer": 1,
        "small-team": 3,
        "team": 5,
    }
    # Starter reads a default jurisdiction until an owner changes it (owner, 2026-11-25); no other plan has one.
    assert {
        tier["id"]: tier["allowance"]["default_jurisdiction"]
        for tier in TIERS
        if "default_jurisdiction" in tier["allowance"]
    } == {"starter": "ng"}


def test_public_interest_is_left_out_of_the_listed_plans_for_now():
    # Owner, 2026-11-25: not offered or listed; an operator can still grant it, as with the agreed plans.
    assert BY_ID["public-interest"]["published"] is False
    assert "action" not in BY_ID["public-interest"]["listing"]
