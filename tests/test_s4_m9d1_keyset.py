"""S4 (M9d-1): the direct list of a record's links continues by a sealed position, not an offset
(API-02 addendum, API-T9).

A continuation is bound to the record, the filters, the page size, the caller, the day and the exact set
of links the caller may see. While that set is unchanged the next page starts after the last link shown;
when it changes the caller is told to start again (409 `stale_cursor`) and never gets a page with a link
skipped or repeated. A change to a link nobody may see is no change. An offset cursor from before is
refused the same way; it is never read as a position.
"""

import base64
import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_mcp import rpc, rpc26

from api.catalogue import InvalidSearch, LegacyCatalogue
from api.main import create_app
from api.repositories import LegacyRepository
from api.service import create_service
from api.v1 import create_v1_app
from changes.feed import FeedError
from schema.models import Amendment

LAW = "ng-isa-2025"


def many(catalogue, count, *, hidden=()):
    """`count` orders made under LAW, each a public record of its own; `hidden` are not public."""
    law = next(s for s in catalogue.sources if s.id == LAW)
    rights = next(r for r in catalogue.rights if r.source_id == law.id)
    for n in range(count):
        order = law.model_copy(update={"id": f"ng-order-{n:03d}", "title": f"Order {n}", "year": 2026})
        catalogue.sources.append(order)
        catalogue.rights.append(
            rights.model_copy(
                update={"id": f"rights-{order.id}", "source_id": order.id, "metadata_public": n not in hidden}
            )
        )
        catalogue.amendments.append(
            Amendment(
                id=f"made-{n:03d}",
                source_id=order.id,
                target_source_id=law.id,
                kind="made_under",
                evidence_url="https://example.org/order",
                verified=True,
            )  # fmt: skip
        )
    catalogue.amendments = [a.model_copy(update={"verified": True}) for a in catalogue.amendments]
    return catalogue


@contextmanager
def service(store):
    with store.engine.connect() as connection:
        yield LegacyCatalogue(LegacyRepository(connection))


def page(store, **options):
    with service(store) as catalogue:
        return catalogue.relationships(LAW, kinds=["enables"], **options)


def walk(store, **options):
    """Every page from the first, as (ids, pages)."""
    seen, pages, cursor = [], 0, None
    while True:
        found = page(store, cursor=cursor, **options)
        seen += [item.source_id for item in found.items]
        pages += 1
        cursor = found.next_cursor
        if cursor is None:
            return seen, pages


def without(catalogue, *edges):
    """The catalogue with these links no longer public: a reviewer's check withdrawn."""
    return catalogue.model_copy(
        update={
            "amendments": [
                a.model_copy(update={"verified": False}) if a.id in edges else a for a in catalogue.amendments
            ]
        }
    )


def hide(catalogue, *sources):
    return catalogue.model_copy(
        update={
            "rights": [
                r.model_copy(update={"metadata_public": False}) if r.source_id in sources else r
                for r in catalogue.rights
            ]
        }
    )


# --- continuation -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "limit", "pages"), [(30, 25, 2), (100, 25, 4), (101, 25, 5), (101, 100, 2), (7, 3, 3)]
)
def test_every_link_comes_once_in_order_and_the_last_page_says_so(catalogue, store, count, limit, pages):
    store.save(many(catalogue, count))
    seen, walked = walk(store, limit=limit)
    assert seen == [f"ng-order-{n:03d}" for n in range(count)] and walked == pages
    assert page(store, limit=limit).total == count  # the total is of the links the caller may see


def test_a_cursor_is_opaque_and_holds_no_readable_position(catalogue, store):
    store.save(many(catalogue, 30))
    cursor = page(store, limit=10).next_cursor
    assert cursor.startswith("e1.") and len(cursor) <= 200  # the wire limit of both interfaces
    raw = base64.urlsafe_b64decode(cursor[3:] + "=" * (-len(cursor[3:]) % 4))
    for told in (b"ng-order", b"enables", b"edges", LAW.encode(), b'"n"'):
        assert told not in raw
    assert page(store, limit=10).next_cursor != cursor  # sealed afresh each time


@pytest.mark.parametrize("victim", [12, 3, 100])
def test_a_link_withdrawn_between_pages_means_start_again_with_none_skipped_or_repeated(
    catalogue, store, victim
):
    whole = many(catalogue, 101)
    store.save(whole)
    first = page(store, limit=10)
    second = page(store, limit=10, cursor=first.next_cursor)
    store.save(without(whole, f"made-{victim:03d}"))
    with pytest.raises(FeedError) as refused:
        page(store, limit=10, cursor=second.next_cursor)
    assert (refused.value.status, refused.value.code) == (409, "stale_cursor")
    assert "ng-order" not in refused.value.detail  # it does not say which link went
    with pytest.raises(FeedError):  # the first page's cursor is as stale: no page of the old set is served
        page(store, limit=10, cursor=first.next_cursor)
    seen, _ = walk(store, limit=10)
    assert seen == [f"ng-order-{n:03d}" for n in range(101) if n != victim]


def test_the_other_record_leaving_public_view_is_the_same_as_its_link_going(catalogue, store):
    whole = many(catalogue, 30)
    store.save(whole)
    first = page(store, limit=10)
    store.save(hide(whole, "ng-order-012"))
    with pytest.raises(FeedError) as refused:
        page(store, limit=10, cursor=first.next_cursor)
    assert refused.value.code == "stale_cursor"
    seen, _ = walk(store, limit=10)
    assert "ng-order-012" not in seen and len(seen) == 29 == page(store, limit=10).total


def test_a_change_to_a_link_nobody_may_see_is_no_change(catalogue, store):
    whole = many(catalogue, 30, hidden={5, 17})
    store.save(whole)
    first = page(store, limit=10)
    assert first.total == 28
    # The hidden records' links are edited, removed and joined by another hidden one.
    edited = without(whole, "made-005")
    edited = many_more_hidden(edited)
    store.save(edited)
    second = page(store, limit=10, cursor=first.next_cursor)
    assert [i.source_id for i in second.items] == [
        f"ng-order-{n:03d}" for n in range(30) if n not in (5, 17)
    ][10:20]
    assert second.total == 28


def many_more_hidden(catalogue):
    law = next(s for s in catalogue.sources if s.id == LAW)
    rights = next(r for r in catalogue.rights if r.source_id == law.id)
    secret = law.model_copy(update={"id": "ng-order-00a", "title": "Unpublished order", "year": 2026})
    return catalogue.model_copy(
        update={
            "sources": [*catalogue.sources, secret],
            "rights": [
                *catalogue.rights,
                rights.model_copy(
                    update={"id": "rights-secret", "source_id": secret.id, "metadata_public": False}
                ),
            ],
            "amendments": [
                *catalogue.amendments,
                Amendment(
                    id="made-00a",
                    source_id=secret.id,
                    target_source_id=LAW,
                    kind="made_under",
                    evidence_url="https://example.org/order",
                    verified=True,
                ),  # fmt: skip
            ],
        }
    )


def test_a_cursor_belongs_to_its_record_filters_page_size_and_caller(catalogue, store):
    store.save(many(catalogue, 30))
    cursor = page(store, limit=10, audience="org-a").next_cursor
    assert page(store, limit=10, audience="org-a", cursor=cursor).items
    with service(store) as found:
        for other in (
            {"kinds": ["enables"], "limit": 5, "audience": "org-a"},  # another page size
            {"kinds": ["enables"], "limit": 10, "audience": "org-b"},  # another caller
            {"kinds": ["enables"], "limit": 10},  # no caller
            {"kinds": None, "limit": 10, "audience": "org-a"},  # other filters
            {"kinds": ["enables", "repeals"], "limit": 10, "audience": "org-a"},
            # The same thirty links are seen under this filter too (the law cites nothing): still another list.
            {"kinds": ["enables", "cites"], "limit": 10, "audience": "org-a"},
            {"kinds": ["enables"], "limit": 10, "audience": "org-a", "locator": "sec_1"},
        ):
            with pytest.raises(FeedError) as refused:
                found.relationships(LAW, cursor=cursor, **other)
            assert refused.value.code == "stale_cursor", other
        with pytest.raises(FeedError):  # another record
            found.relationships("ng-isa-2007", kinds=["enables"], limit=10, audience="org-a", cursor=cursor)


@pytest.mark.parametrize(
    "mangle",
    [
        lambda c: c[:-2] + ("AA" if not c.endswith("AA") else "BB"),
        lambda c: c[:20] + ("x" if c[20] != "x" else "y") + c[21:],
        lambda c: "e1." + c[3:][::-1],
        lambda c: "c1." + c[3:],  # a change-feed cursor's label on it
        lambda c: c + "A",
        lambda c: "not-a-cursor",
        lambda c: "e1.",
        lambda c: "",
    ],
)
def test_a_cursor_that_was_altered_or_made_up_is_refused_as_invalid_input(catalogue, store, mangle):
    store.save(many(catalogue, 30))
    cursor = page(store, limit=10).next_cursor
    with pytest.raises(InvalidSearch):
        page(store, limit=10, cursor=mangle(cursor))


@pytest.mark.parametrize("offset", [0, 10, 25, 100000])
def test_an_offset_cursor_from_before_is_refused_as_stale_and_never_read_as_a_position(
    catalogue, store, offset
):
    store.save(many(catalogue, 30))
    old = base64.urlsafe_b64encode(f"edges:{offset}".encode()).decode().rstrip("=")
    with pytest.raises(FeedError) as refused:
        page(store, limit=10, cursor=old)
    assert (refused.value.status, refused.value.code) == (409, "stale_cursor")
    assert "start again" in refused.value.detail.lower() or "restart" in refused.value.detail.lower()


def test_a_cursor_expires_and_does_not_outlive_its_day(catalogue, store, monkeypatch):
    import api.catalogue as module

    store.save(many(catalogue, 30))
    at = [1_798_000_000.0]  # 2026-12-23 04:26:40 UTC
    monkeypatch.setattr(module.time, "time", lambda: at[0])
    cursor = page(store, limit=10).next_cursor
    at[0] += 899
    assert page(store, limit=10, cursor=cursor).items
    at[0] += 2
    with pytest.raises(FeedError) as refused:
        page(store, limit=10, cursor=cursor)
    assert refused.value.code == "stale_cursor"
    # Issued two minutes before midnight UTC, used two minutes after: the day's answer may differ.
    at[0] = 1_798_070_280.0  # 23:58:00
    late = page(store, limit=10).next_cursor
    at[0] += 240
    with pytest.raises(FeedError):
        page(store, limit=10, cursor=late)


def test_links_that_tie_on_everything_but_their_own_id_keep_one_order(catalogue, store):
    whole = many(catalogue, 6)
    # Four links between the same two records, of the same kind: only the link's own id differs.
    twins = [
        Amendment(
            id=f"made-twin-{n}",
            source_id="ng-order-002",
            target_source_id=LAW,
            kind="made_under",
            evidence_url="https://example.org/order",
            verified=True,
        )  # fmt: skip
        for n in (3, 1, 2, 0)
    ]
    whole = whole.model_copy(update={"amendments": [*whole.amendments, *twins]})
    store.save(whole)
    seen, _ = walk(store, limit=2)
    assert len(seen) == 10 and seen == sorted(seen) and seen.count("ng-order-002") == 5
    assert seen == walk(store, limit=3)[0] == walk(store, limit=100)[0]


def test_an_inaccessible_record_is_unavailable_whatever_the_cursor(catalogue, store):
    from api.catalogue import SourceUnavailable

    whole = many(catalogue, 30)
    store.save(whole)
    cursor = page(store, limit=10).next_cursor
    store.save(hide(whole, LAW))
    for held in (cursor, "not-a-cursor", None):
        with pytest.raises(SourceUnavailable):
            page(store, limit=10, cursor=held)


# --- the same on both interfaces ------------------------------------------------------------------------


@pytest.fixture
def served(catalogue, store, tmp_path):
    whole = many(catalogue, 101)
    store.save(whole)
    v1 = TestClient(create_v1_app(store, tmp_path, lambda: []))
    v1.tools = TestClient(create_app(store, tmp_path))
    v1.site = TestClient(create_service(store, tmp_path))
    return v1, whole


def rest(client, **params):
    return client.get(f"/sources/{LAW}/relationships", params={"kind": "enables", **params})


def test_rest_pages_restarts_with_409_and_keeps_400_for_a_made_up_cursor(served, store):
    client, whole = served
    first = rest(client, limit=10).json()
    assert first.get("total") == 101 and len(first["items"]) == 10, first
    second = rest(client, limit=10, cursor=first["next_cursor"]).json()
    assert [i["source_id"] for i in second["items"]] == [f"ng-order-{n:03d}" for n in range(10, 20)]
    store.save(without(whole, "made-012"))
    stale = rest(client, limit=10, cursor=second["next_cursor"])
    assert stale.status_code == 409 and stale.headers["content-type"] == "application/problem+json"
    problem = stale.json()
    assert problem["code"] == "stale_cursor" and problem["status"] == 409 and "items" not in problem
    assert problem["request_id"] == stale.headers["x-request-id"]
    assert stale.headers["cache-control"] == "no-store"
    made_up = rest(client, limit=10, cursor="not-a-cursor")
    assert made_up.status_code == 400 and made_up.json()["code"] == "invalid_input"
    old = base64.urlsafe_b64encode(b"edges:10").decode().rstrip("=")
    assert rest(client, limit=10, cursor=old).json()["code"] == "stale_cursor"
    fresh = rest(client, limit=10).json()
    assert fresh["total"] == 100 and "ng-order-012" not in json.dumps(fresh)


@pytest.mark.parametrize("caller", [rpc, rpc26])
def test_the_tool_pages_and_restarts_with_the_same_code(served, store, caller):
    client, whole = served

    def call(**arguments):
        arguments = {"source_id": LAW, "relation_type": "enables", "limit": 10, **arguments}
        reply = caller(
            client.tools, "tools/call", {"name": "get_relationships", "arguments": arguments}
        ).json()
        return reply["result"] if "result" in reply else reply

    def answer(result):
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    first = answer(call())
    second = answer(call(cursor=first["next_cursor"]))
    assert [i["source_id"] for i in second["items"]] == [f"ng-order-{n:03d}" for n in range(10, 20)]
    assert rest(client, limit=10, cursor=first["next_cursor"]).json()["items"] == second["items"]
    store.save(without(whole, "made-012"))
    stale = call(cursor=second["next_cursor"])
    assert stale["isError"] is True and stale["structuredContent"]["code"] == "stale_cursor"
    assert "ng-order" not in json.dumps(stale)
    old = base64.urlsafe_b64encode(b"edges:10").decode().rstrip("=")
    assert call(cursor=old)["structuredContent"]["code"] == "stale_cursor"
    assert call(cursor="not-a-cursor")["error"]["code"] == -32602


def test_the_site_and_the_evidence_pack_still_read_their_first_page(served):
    client, _ = served
    site = client.site.get(f"/site/v1/sources/{LAW}/relationships")
    assert site.status_code == 200 and site.json()["enables_total"] == 101
