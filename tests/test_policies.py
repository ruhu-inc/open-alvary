"""The documents people accept (D25): the website shows the version the console records."""

import re
from datetime import timedelta
from pathlib import Path

import pytest

from accounts import policies
from accounts.billing import Billing
from accounts.store import AccountError


def test_the_website_and_the_console_agree_on_the_versions_and_the_day():
    dates = Path("web/src/policy-dates.ts").read_text()
    said = dict(re.findall(r'export const (\w+) = "(\d{4}-\d{2}-\d{2})"', dates))
    assert said == {
        "IN_FORCE": policies.IN_FORCE,
        "NEW_VERSION": policies.NEW,
        "TAKES_EFFECT": policies.TAKES_EFFECT.isoformat(),
    }
    routes = Path("web/src/main.tsx").read_text()
    for path in policies.PATHS.values():
        assert f'pathname === "{path}"' in routes and f'pathname === "{path}/next"' in routes
    # The version in force until then is kept whole, beside the new one.
    assert Path(f"web/src/legal-{policies.IN_FORCE}.tsx").is_file()


def test_the_new_version_takes_over_on_its_day_and_not_before(monkeypatch):
    monkeypatch.setattr(policies, "today", lambda: policies.TAKES_EFFECT - timedelta(days=1))
    assert set(policies.current().values()) == {policies.IN_FORCE}
    assert policies.coming() == {
        "version": policies.NEW,
        "takes_effect": policies.TAKES_EFFECT.isoformat(),
        "paths": {
            "terms": "/terms/next",
            "acceptable_use": "/acceptable-use/next",
            "privacy": "/privacy/next",
        },
    }
    monkeypatch.setattr(policies, "today", lambda: policies.TAKES_EFFECT)
    assert set(policies.current().values()) == {policies.NEW} and policies.coming() is None


def test_no_plan_is_sold_before_the_terms_it_rests_on(monkeypatch):
    agreed = {"terms_agreed": True, "business_confirmed": True, "dialog_nonce": "n" * 20}
    monkeypatch.setattr(policies, "today", lambda: policies.TAKES_EFFECT - timedelta(days=1))
    with pytest.raises(AccountError) as refused:
        Billing._common(None, agreed)
    assert refused.value.code == "plans_not_open"
    monkeypatch.setattr(policies, "today", lambda: policies.TAKES_EFFECT)
    assert Billing._common(None, agreed) == ("n" * 20, policies.NEW)


def test_each_version_says_what_it_changes_for_the_owners_notice():
    assert {policies.IN_FORCE, policies.NEW} <= set(policies.CHANGES)


def test_the_paid_plan_terms_shown_are_the_ones_recorded_with_the_price():
    source = Path("web/src/legal.tsx").read_text()
    assert f'PLAN_TERMS_VERSION = "{policies.PLAN_TERMS}"' in source
    assert 'pathname === "/plan-terms"' in Path("web/src/main.tsx").read_text()
    assert 'href="/plan-terms"' in Path("web/src/console/pages.tsx").read_text()


def test_the_buyer_confirms_the_words_the_agreement_records():
    assert f'"{policies.BUYER_STATEMENT}"' in Path("web/src/console/pages.tsx").read_text()
    assert 'id="limits"' in Path("web/src/legal.tsx").read_text()
