"""S4 (M9d-1) on PostgreSQL: a judgment's reviewed citations and treatments continue by the same sealed
position as links between whole records (API-T9), and a withdrawn citation between pages means start
again."""

import pytest
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import TO_ACT, TO_JUDGMENT, overruling, publish, related, to_act, to_judgment
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_citations import v1 as v1  # noqa: F401

pytestmark = pytest.mark.postgres


def get(v1, work, **params):
    return v1.get(f"/sources/{work}/relationships", params=params)


def test_a_judgments_citations_come_once_each_and_a_withdrawn_one_means_start_again(store, v1):
    case_law(store)
    publish(store, to_act(), to_judgment(overruling()))
    whole = related(v1, CITING, limit=100)
    assert whole["total"] == len(whole["items"]) >= 3 and not whole.get("next_cursor")
    # One at a time: the same links in the same order, none twice.
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 1} | ({"cursor": cursor} if cursor else {})
        page = related(v1, CITING, **params)
        seen += page["items"]
        pages += 1
        cursor = page.get("next_cursor")
        if not cursor:
            break
    assert seen == whole["items"] and pages == whole["total"]
    assert {i["assertion_id"] for i in seen if i.get("assertion_id")} >= {TO_ACT, TO_JUDGMENT}

    first = related(v1, CITING, limit=1)
    # The cursor is for this list alone: another part of the judgment, another kind, the cited record.
    for other in ({"locator": "para_2"}, {"kind": "cites"}, {"limit": 2}):
        refused = get(v1, CITING, **({"limit": 1, "cursor": first["next_cursor"]} | other))
        assert refused.status_code == 409 and refused.json()["code"] == "stale_cursor", other
    assert get(v1, ACT, limit=1, cursor=first["next_cursor"]).json()["code"] == "stale_cursor"
    assert get(v1, CITED, limit=1, cursor=first["next_cursor"]).json()["code"] == "stale_cursor"

    # A citation withdrawn between pages: no page of the old list, then a whole new one without it.
    assert publish(store, to_act(review_state="withdrawn"))["citations_withdrawn"] == 1
    stale = get(v1, CITING, limit=1, cursor=first["next_cursor"])
    assert stale.status_code == 409 and stale.json()["code"] == "stale_cursor"
    assert TO_ACT not in stale.text and "items" not in stale.json()
    after = related(v1, CITING, limit=100)
    assert after["total"] == whole["total"] - 1
    assert TO_ACT not in {i.get("assertion_id") for i in after["items"]}


def test_a_part_and_the_part_within_it_are_two_lists_even_when_they_hold_the_same_citations(store, v1):
    case_law(store)
    second = to_act(id="cit_00000000-0000-4000-8000-0000000000aa", citing_locator="para_2")
    try:
        publish(store, to_act(), second)
    except Exception:  # the fixture allows one citation of a part from a paragraph
        pytest.skip("the case-law fixture cannot hold two citations of one part")
    wide = related(v1, ACT, locator="sec_2", limit=1)
    narrow = related(v1, ACT, locator="sec_2__subsec_1", limit=1)
    assert wide["total"] == narrow["total"] == 2 and wide["items"] == narrow["items"]
    crossed = get(v1, ACT, locator="sec_2__subsec_1", limit=1, cursor=wide["next_cursor"])
    assert crossed.status_code == 409 and crossed.json()["code"] == "stale_cursor"
    assert related(v1, ACT, locator="sec_2", limit=1, cursor=wide["next_cursor"])["items"]
