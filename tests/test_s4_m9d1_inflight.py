"""S4 (M9d-1), API-T9 and the GRF-T11 transport boundary for a record's links.

An answer is read, encoded and then checked once more, in a fresh transaction, immediately before its
first byte goes out. If a link was withdrawn, a record left public view or a change behind a link was
corrected in between, nothing of the old answer is sent: no body, no count, no cursor, no validator. The
caller is told to ask again and then gets the new state. What was already sent cannot be recalled; the
next request never repeats it.
"""

import pytest
from fastapi.testclient import TestClient
from test_s4_m9d1_keyset import LAW, hide, many, without

from api.catalogue import LegacyCatalogue
from api.service import create_service
from api.v1 import create_v1_app

REST, SITE = f"/sources/{LAW}/relationships", f"/site/v1/sources/{LAW}/relationships"


@pytest.fixture
def served(catalogue, store, tmp_path):
    whole = many(catalogue, 45)
    store.save(whole)
    rest = TestClient(create_v1_app(store, tmp_path, lambda: []))
    site = TestClient(create_service(store, tmp_path))
    return rest, site, whole


def after_the_read(monkeypatch, change, reads=1):
    """Run ``change`` once, when the answer has been read (in ``reads`` reads of the links) and before
    the check that precedes sending."""
    real, done, count = LegacyCatalogue.relationships, [], []

    def reading(self, *args, **kwargs):
        found = real(self, *args, **kwargs)
        count.append(True)
        if not done and len(count) == reads:
            done.append(True)
            change()
        return found

    monkeypatch.setattr(LegacyCatalogue, "relationships", reading)
    return done


CHANGES = {
    "a link is withdrawn": lambda whole: without(whole, "made-003"),
    "a linked record leaves public view": lambda whole: hide(whole, "ng-order-007"),
    "the record itself leaves public view": lambda whole: hide(whole, LAW),
}


@pytest.mark.parametrize("what", CHANGES)
@pytest.mark.parametrize("params", [{"kind": "enables", "limit": 10}, {"limit": 100}])
def test_rest_sends_nothing_of_an_answer_that_changed_before_its_first_byte(
    served, store, monkeypatch, what, params
):
    rest, _, whole = served
    done = after_the_read(monkeypatch, lambda: store.save(CHANGES[what](whole)))
    answer = rest.get(REST, params=params)
    assert done and answer.status_code == 503, answer.text
    problem = answer.json()
    assert problem["code"] == "temporarily_unavailable" and answer.headers["cache-control"] == "no-store"
    assert "ng-order" not in answer.text and "items" not in problem and "total" not in problem
    assert "etag" not in answer.headers and "next_cursor" not in problem
    # Asked again, the caller gets the state as it now is, never the old answer.
    again = rest.get(REST, params=params)
    if what == "the record itself leaves public view":
        assert again.status_code == 404
    else:
        gone = "ng-order-003" if what == "a link is withdrawn" else "ng-order-007"
        assert again.status_code == 200 and gone not in again.text
        assert again.json()["total"] == rest.get(REST, params=params).json()["total"]


def test_rest_sends_nothing_of_a_later_page_that_changed_before_its_first_byte(served, store, monkeypatch):
    rest, _, whole = served
    first = rest.get(REST, params={"kind": "enables", "limit": 10}).json()
    done = after_the_read(monkeypatch, lambda: store.save(without(whole, "made-030")))
    answer = rest.get(REST, params={"kind": "enables", "limit": 10, "cursor": first["next_cursor"]})
    assert done and answer.status_code == 503 and "ng-order" not in answer.text
    # The retry with the same cursor is told to start again; the new list is whole.
    retry = rest.get(REST, params={"kind": "enables", "limit": 10, "cursor": first["next_cursor"]})
    assert retry.status_code == 409 and retry.json()["code"] == "stale_cursor"
    assert rest.get(REST, params={"kind": "enables", "limit": 10}).json()["total"] == 44


def test_an_answer_that_did_not_change_is_sent_as_before(served):
    rest, site, _ = served
    answer = rest.get(REST, params={"kind": "enables", "limit": 10})
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/json"
    body = answer.json()
    assert body["total"] == 45 and len(body["items"]) == 10 and body["next_cursor"].startswith("e1.")
    assert "etag" not in answer.headers  # a page with a cursor is never a cache validator
    assert site.get(SITE).status_code == 200


@pytest.mark.parametrize("what", CHANGES)
@pytest.mark.parametrize("params", [{}, {"list": "enables"}, {"list": "links"}])
def test_the_website_sends_nothing_of_a_list_that_changed_before_its_first_byte(
    served, store, monkeypatch, what, params
):
    _, site, whole = served
    # The record page's first read takes two reads of the links: its own, then those made under it.
    reads = 1 if params else 2
    done = after_the_read(monkeypatch, lambda: store.save(CHANGES[what](whole)), reads)
    answer = site.get(SITE, params=params)
    affected = not (params == {"list": "links"} and what != "the record itself leaves public view")
    assert done
    if not affected:  # the change was to the other list: this one is as it was read, and is sent
        assert answer.status_code == 200
        return
    assert answer.status_code == 503 and answer.json()["code"] == "temporarily_unavailable", answer.text
    assert "ng-order" not in answer.text and "items" not in answer.json()
    again = site.get(SITE, params=params)
    assert again.status_code == (404 if what == "the record itself leaves public view" else 200)


@pytest.mark.parametrize("what", CHANGES)
@pytest.mark.parametrize("caller", ["rpc", "rpc26"])
def test_the_tool_gives_nothing_of_an_answer_that_changed_before_it_was_handed_over(
    served, store, tmp_path, monkeypatch, what, caller
):
    import json

    import test_mcp

    from api.main import create_app

    _, _, whole = served
    tools = TestClient(create_app(store, tmp_path))
    ask = {
        "name": "get_relationships",
        "arguments": {"source_id": LAW, "relation_type": "enables", "limit": 10},
    }
    done = after_the_read(monkeypatch, lambda: store.save(CHANGES[what](whole)))
    reply = getattr(test_mcp, caller)(tools, "tools/call", ask).json()
    assert done and reply["result"]["isError"] is True, reply
    assert reply["result"]["structuredContent"]["code"] == "temporarily_unavailable"
    assert "ng-order" not in json.dumps(reply) and "next_cursor" not in json.dumps(reply)
    again = getattr(test_mcp, caller)(tools, "tools/call", ask).json()
    if what == "the record itself leaves public view":
        assert "ng-order" not in json.dumps(again)
    else:
        result = again["result"]
        body = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        assert body["total"] == 44 and len(body["items"]) == 10
