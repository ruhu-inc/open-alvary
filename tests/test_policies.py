"""The documents people accept (D25): the website shows the version the console records."""

import re
from pathlib import Path

from accounts import policies


def test_the_website_shows_the_version_people_accept():
    source = Path("web/src/legal.tsx").read_text()
    shown = re.search(r'LEGAL_VERSION = "(\d{4}-\d{2}-\d{2})"', source).group(1)
    assert set(policies.CURRENT.values()) == {shown}
    for path in policies.PATHS.values():
        assert f'pathname === "{path}"' in Path("web/src/main.tsx").read_text()


def test_the_current_version_says_what_it_changes_for_the_owners_notice():
    assert set(policies.CURRENT.values()) <= set(policies.CHANGES)


def test_the_paid_plan_terms_shown_are_the_ones_recorded_with_the_price():
    source = Path("web/src/legal.tsx").read_text()
    assert f'PLAN_TERMS_VERSION = "{policies.PLAN_TERMS}"' in source
    assert 'pathname === "/plan-terms"' in Path("web/src/main.tsx").read_text()
    assert 'href="/plan-terms"' in Path("web/src/console/pages.tsx").read_text()


def test_the_buyer_confirms_the_words_the_agreement_records():
    assert f'"{policies.BUYER_STATEMENT}"' in Path("web/src/console/pages.tsx").read_text()
    assert 'id="limits"' in Path("web/src/legal.tsx").read_text()


def test_new_terms_take_effect_when_published():
    assert "A new version takes effect when we publish it" in Path("web/src/legal.tsx").read_text()
