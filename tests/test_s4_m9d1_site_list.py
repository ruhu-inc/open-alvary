"""S4 (M9d-1): the website's own route for a record's links, a page at a time (Q07.5).

`GET /site/v1/sources/{id}/relationships` answers the record page as before and now says where each of
its two lists continues. With `list` it answers one page of one list, optionally of one kind, and
continues it from a sealed cursor. A list that changed between pages answers 409 `stale_cursor`: the
page starts again rather than show a mix.
"""

import pytest
from fastapi.testclient import TestClient
from test_s4_m9d1_keyset import LAW, hide, many, page, without

from api.service import create_service

URL = f"/site/v1/sources/{LAW}/relationships"


@pytest.fixture
def site(catalogue, store, tmp_path):
    whole = many(catalogue, 45)
    store.save(whole)
    client = TestClient(create_service(store, tmp_path))
    client.whole = whole
    return client


def test_the_record_page_reads_as_before_and_learns_where_each_list_continues(site):
    page = site.get(URL).json()
    assert page["enables_total"] == 45 and len(page["enables"]) == 20
    assert page["enables_next_cursor"].startswith("e1.")
    assert page["total"] == len(page["items"]) and page["next_cursor"] is None  # its own links fit a page
    assert {"source_id", "legal_status", "current", "total", "items", "enables", "enables_total"} <= set(page)


def test_one_list_comes_a_page_at_a_time_to_its_end(site, store):
    first = site.get(URL).json()
    seen, cursor, pages = [i["source_id"] for i in first["enables"]], first["enables_next_cursor"], 1
    while cursor:
        more = site.get(URL, params={"list": "enables", "cursor": cursor})
        assert more.status_code == 200 and more.headers["cache-control"] == "no-store"
        body = more.json()
        assert set(body) == {"source_id", "list", "kind", "total", "items", "next_cursor"}
        assert body["list"] == "enables" and body["total"] == 45 and body["kind"] is None
        seen += [i["source_id"] for i in body["items"]]
        cursor, pages = body["next_cursor"], pages + 1
    assert seen == [f"ng-order-{n:03d}" for n in range(45)] and pages == 3


def test_a_list_that_changed_between_pages_answers_409_and_starts_again_whole(site, store):
    first = site.get(URL).json()
    store.save(without(site.whole, "made-030"))
    stale = site.get(URL, params={"list": "enables", "cursor": first["enables_next_cursor"]})
    assert stale.status_code == 409 and stale.headers["content-type"] == "application/problem+json"
    problem = stale.json()
    assert problem["code"] == "stale_cursor" and "items" not in problem and "ng-order" not in stale.text
    assert stale.headers["cache-control"] == "no-store"
    again = site.get(URL, params={"list": "enables"}).json()
    assert again["total"] == 44 and [i["source_id"] for i in again["items"]][:2] == [
        "ng-order-000",
        "ng-order-001",
    ]


def test_a_filter_is_applied_to_the_whole_list_and_the_total_is_of_that_kind(site):
    links = site.get(URL, params={"list": "links"}).json()
    kinds = sorted({i["kind"] for i in links["items"]})
    assert kinds and links["total"] == len(links["items"])
    for kind in kinds:
        only = site.get(URL, params={"list": "links", "kind": kind}).json()
        assert only["kind"] == kind and {i["kind"] for i in only["items"]} == {kind}
        assert only["total"] == sum(1 for i in links["items"] if i["kind"] == kind)
    none = site.get(URL, params={"list": "links", "kind": "overruled_by"}).json()
    assert none["items"] == [] and none["total"] == 0 and none["next_cursor"] is None
    made = site.get(URL, params={"list": "links", "kind": "enables"})
    assert made.status_code == 400  # the instruments made under it are the other list


@pytest.mark.parametrize(
    "params",
    [
        {"list": "everything"},
        {"kind": "enables"},  # a filter or a cursor says which list it is for
        {"cursor": "e1.abc"},
        {"list": "links", "kind": "no_such_kind"},
        {"list": "enables", "kind": "cited_by"},
        {"list": "enables", "cursor": "not-a-cursor"},
        {"list": "enables", "cursor": "x" * 201},
        {"list": "enables", "limit": "5"},
        {"list": "enables", "depth": "2"},
    ],
)
def test_what_the_route_does_not_take_is_refused(site, params):
    answer = site.get(URL, params=params)
    assert answer.status_code == 400 and answer.json()["code"] == "invalid_input", (params, answer.text)


def test_a_cursor_from_the_website_is_no_use_on_the_other_list_or_another_record(site):
    first = site.get(URL).json()
    cursor = first["enables_next_cursor"]
    assert site.get(URL, params={"list": "links", "cursor": cursor}).json()["code"] == "stale_cursor"
    other = site.get(
        "/site/v1/sources/ng-isa-2007/relationships", params={"list": "enables", "cursor": cursor}
    )
    assert other.json()["code"] == "stale_cursor"


def test_a_record_that_left_public_view_is_unavailable_whatever_the_cursor(site, store):
    cursor = site.get(URL).json()["enables_next_cursor"]
    store.save(hide(site.whole, LAW))
    for params in ({}, {"list": "enables"}, {"list": "enables", "cursor": cursor}):
        gone = site.get(URL, params=params)
        assert gone.status_code == 404 and gone.json()["code"] == "unavailable", params


# The page's own list (web/src/links.tsx), as far as its source can be held to Q07.5 and Q07.6 without a
# browser: what it reads, what it never keeps, and the states it must have. Its behaviour in a browser was
# checked by hand on a local build (the implementation record says how).
LIST = open("web/src/links.tsx").read()
RECORD = open("web/src/record.tsx").read()


def test_the_list_reads_only_the_websites_own_route_and_keeps_nothing():
    assert "/site/v1${record(sourceId)}/relationships?" in LIST
    assert (
        "fetch(" in LIST and LIST.count("fetch(") == 1 and "api.open.alvary.ai" not in LIST
    )  # never the API
    for kept in ("localStorage", "sessionStorage", "pushState", "replaceState", "location.hash", "cookie"):
        assert kept not in LIST, kept  # no cursor, filter or link in the address, storage or counts
    assert "navigator.sendBeacon" not in LIST and "X-Result-Opened" not in LIST


def test_the_list_has_the_states_the_specification_names():
    assert (
        "answer.status === 409 && cursor" in LIST and "load(filter, null, true)" in LIST
    )  # start again, whole
    assert "answer.status === 404 || answer.status === 410" in LIST
    assert 'role="status" aria-live="polite"' in LIST and 'role="alert"' in LIST
    assert "request.current?.abort()" in LIST and "mine !== ticket.current" in LIST  # a late page is dropped
    assert "event.persisted" in LIST  # a page from the back-forward cache is read again
    assert "heading.current?.focus()" in LIST and "tabIndex={-1}" in LIST
    for words in ("Show all kinds", "Try again", "Show more", "whole record"):
        assert words in LIST, words
    assert "has not been assessed" in LIST  # an absent link is never a finding
    assert 'which="links"' in RECORD and 'which="enables"' in RECORD


def test_the_websites_cursor_and_the_apis_are_no_use_to_each_other(site, store):
    """The website's list is anonymous and bounded; the API's belongs to a caller. A cursor taken from
    one is refused by the other as stale, so neither can be continued through the other's limits."""
    from changes.feed import FeedError

    own = site.get(URL).json()["enables_next_cursor"]
    with pytest.raises(FeedError) as refused:
        page(store, limit=20, cursor=own)
    assert refused.value.status == 409 and refused.value.code == "stale_cursor"
    api = page(store, limit=20).next_cursor
    crossed = site.get(URL, params={"list": "enables", "cursor": api})
    assert crossed.status_code == 409 and crossed.json()["code"] == "stale_cursor"


def test_the_page_shows_a_links_reviewed_changes_and_where_to_read_them():
    history = open("web/src/history.tsx").read()
    assert "export function reach(item: Related)" in history and "with differing dates recorded" in history
    assert "reach(item)" in LIST and "reach(item)" in RECORD
    assert LIST.count('href="#law-changes"') == 1 and RECORD.count('href="#law-changes"') == 1
    assert "listed on that record" in LIST and "listed on that record" in RECORD
