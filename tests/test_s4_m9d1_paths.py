"""S4 (M9d-1), GRF-T9: one step of permitted links at a time (GRF-09).

A reader follows a link, then asks again from the new record. Nothing is inferred across two links, a
record out of public view leaves no trace in order, counts, continuation or refusals (each answer is
compared with a catalogue that never held it), a loop is only ever one direct list, parallel links
stay distinct, and a withdrawn link takes nothing with it but itself.
"""

import json

import pytest
from fastapi.testclient import TestClient
from test_mcp import rpc, rpc26

from api.catalogue import LegacyCatalogue
from api.main import create_app
from api.repositories import LegacyRepository
from api.store import Store, metadata
from api.v1 import create_v1_app
from schema.models import Amendment

A, B, C, D, H = "ng-path-a", "ng-path-b", "ng-path-c", "ng-path-d", "ng-path-hidden"
TITLES = {A: "Path Act A", B: "قانون المسار ب", C: "የመንገድ ሕግ ሐ", D: "Loi du chemin D", H: "Unpublished Act"}
# A→B→C and A→D→C, a loop back to A, two parallel links A→B, and a branch through the hidden record.
LINKS = [
    (A, "amends", B), (A, "repeals", B), (B, "amends", C), (A, "amends", D), (D, "amends", C),
    (C, "cross_reference", A), (A, "amends", H), (H, "amends", C),
]  # fmt: skip


def graph(catalogue, *, hidden=(H,), absent=(), unchecked=()):
    """The path fixture on top of the seed catalogue. ``hidden`` records are held but not public;
    ``absent`` ones and their links were never there; ``unchecked`` links lost their reviewer's check."""
    catalogue = catalogue.model_copy(deep=True)
    model = next(s for s in catalogue.sources if s.id == "ng-isa-2025")
    rights = next(r for r in catalogue.rights if r.source_id == model.id)
    for work, title in TITLES.items():
        if work in absent:
            continue
        catalogue.sources.append(model.model_copy(update={"id": work, "title": title, "citation": title}))
        catalogue.rights.append(
            rights.model_copy(
                update={"id": f"rights-{work}", "source_id": work, "metadata_public": work not in hidden}
            )
        )
    for newer, kind, older in LINKS:
        if newer in absent or older in absent:
            continue
        link = f"path-{newer}-{kind}-{older}"
        catalogue.amendments.append(
            Amendment(
                id=link,
                source_id=newer,
                target_source_id=older,
                kind=kind,
                evidence_url="https://example.org/official",
                verified=link not in unchecked,
            )  # fmt: skip
        )
    return catalogue


@pytest.fixture
def other_store():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    yield Store(engine)
    engine.dispose()


def links(store, root, **options):
    with store.engine.connect() as connection:
        return LegacyCatalogue(LegacyRepository(connection)).relationships(root, **options)


def seen(store, root, **options):
    return [(i.kind, i.source_id) for i in links(store, root, **options).items]


def clean(answer):
    """An answer without what differs between any two requests: its request id and its cursor's bytes."""
    body = answer.json()
    body.pop("request_id", None)
    body["next_cursor"] = bool(body.get("next_cursor"))
    return answer.status_code, body


def test_each_answer_is_one_step_and_no_link_is_inferred_across_two(catalogue, store):
    store.save(graph(catalogue))
    assert seen(store, A) == [("repeals", B), ("amends", B), ("amends", D), ("cross_reference", C)]
    assert seen(store, B) == [("repealed_by", A), ("amended_by", A), ("amends", C)]
    assert seen(store, C) == [("amended_by", B), ("amended_by", D), ("cross_reference", A)]
    # A reaches C by two routes, and C is on A's list only by the direct link that is really there.
    assert [k for k, other in seen(store, A) if other == C] == ["cross_reference"]
    # Two links between the same records are two entries, each with its own kind.
    assert [k for k, other in seen(store, A) if other == B] == ["repeals", "amends"]
    # Following the loop is asking four times: each answer is the same direct list as before.
    step = A
    for expected in (B, C, A, B):
        step = next(other for _, other in seen(store, step) if other == expected)
    assert seen(store, A) == [("repeals", B), ("amends", B), ("amends", D), ("cross_reference", C)]


def test_a_hidden_branch_leaves_no_trace_beside_a_catalogue_that_never_held_it(
    catalogue, store, other_store, tmp_path
):
    store.save(graph(catalogue))  # holds the hidden record and its two links
    other_store.save(graph(catalogue, absent=(H,)))  # never held them
    held = TestClient(create_v1_app(store, tmp_path, lambda: []))
    never = TestClient(create_v1_app(other_store, tmp_path, lambda: []))
    for root in (A, B, C, D):
        for params in (
            {},
            {"limit": 1},
            {"limit": 2},
            {"kind": "amends"},
            {"kind": "amended_by", "limit": 1},
        ):
            path = f"/sources/{root}/relationships"
            one, two = held.get(path, params=params), never.get(path, params=params)
            assert clean(one) == clean(two), (root, params)
            assert H not in one.text
            # Continuation: the same pages to the same end, and a cursor from either works on the other,
            # for both describe the same list the public may see.
            a, b = one.json().get("next_cursor"), two.json().get("next_cursor")
            while a or b:
                assert a and b, (root, params)
                crossed = never.get(path, params={**params, "cursor": a})
                one, two = held.get(path, params={**params, "cursor": b}), crossed
                assert one.status_code == two.status_code == 200 and clean(one) == clean(two), (root, params)
                a, b = one.json().get("next_cursor"), two.json().get("next_cursor")
    # Asked for by name, the hidden record and one that never existed are refused alike, with no reason
    # that tells them apart.
    for client in (held, never):
        for path in (f"/sources/{H}", f"/sources/{H}/relationships", f"/sources/{H}/relationships?limit=1"):
            assert clean(client.get(path)) == clean(never.get(path.replace(H, "ng-never-existed")))


def test_a_withdrawn_link_goes_alone_and_the_other_route_stays(catalogue, store):
    store.save(graph(catalogue, unchecked=(f"path-{B}-amends-{C}",)))
    assert seen(store, B) == [("repealed_by", A), ("amended_by", A)]
    assert seen(store, C) == [("amended_by", D), ("cross_reference", A)]
    assert seen(store, A) == [("repeals", B), ("amends", B), ("amends", D), ("cross_reference", C)]
    assert seen(store, D) == [("amended_by", A), ("amends", C)]  # A→D→C is untouched


def test_every_step_is_authorised_afresh(catalogue, store):
    whole = graph(catalogue)
    store.save(whole)
    assert ("amends", B) in seen(store, A)
    hidden = graph(catalogue, hidden=(H, B))
    store.save(hidden)  # B leaves public view after A's list named it
    from api.catalogue import SourceUnavailable

    with pytest.raises(SourceUnavailable):
        links(store, B)
    assert all(other != B for _, other in seen(store, A))
    assert seen(store, C) == [("amended_by", D), ("cross_reference", A)]


@pytest.mark.parametrize("count", [299, 300, 301])
def test_a_record_with_hundreds_of_links_is_read_in_bounded_pages_and_never_called_complete(
    catalogue, store, count
):
    from test_s4_m9d1_keyset import LAW, many

    store.save(many(catalogue, count))
    got, cursor, pages = [], None, 0
    while True:
        page = links(store, LAW, kinds=["enables"], limit=100, cursor=cursor)
        assert page.total == count and len(page.items) <= 100
        got += [i.source_id for i in page.items]
        pages += 1
        # A page that is not the last always says there is more: a bounded answer is never the whole.
        assert (page.next_cursor is None) == (len(got) == count)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert got == [f"ng-order-{n:03d}" for n in range(count)] and pages == -(-count // 100)
    with pytest.raises(Exception, match="page size"):
        links(store, LAW, kinds=["enables"], limit=101)


def test_no_interface_takes_a_request_to_expand_further(catalogue, store, tmp_path):
    store.save(graph(catalogue))
    rest = TestClient(create_v1_app(store, tmp_path, lambda: []))
    direct = rest.get(f"/sources/{A}/relationships").json()
    for extra in ({"depth": 2}, {"expand": "all"}, {"hops": 3}, {"transitive": "true"}):
        asked = rest.get(f"/sources/{A}/relationships", params=extra)
        # REST ignores a parameter it does not know (as before): the answer is the direct list, no more.
        assert asked.status_code in (200, 400)
        if asked.status_code == 200:
            assert asked.json()["items"] == direct["items"]
    tools = TestClient(create_app(store, tmp_path))
    for caller in (rpc, rpc26):
        for extra in ({"depth": 2}, {"expand": True}):
            reply = caller(
                tools, "tools/call", {"name": "get_relationships", "arguments": {"source_id": A, **extra}}
            ).json()
            assert reply["error"]["code"] == -32602, reply  # an unknown argument is refused, not obeyed
        listed = caller(
            tools, "tools/call", {"name": "get_relationships", "arguments": {"source_id": A}}
        ).json()
        result = listed["result"]
        body = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        assert [(i["kind"], i["source_id"]) for i in body["items"]] == [
            ("repeals", B), ("amends", B), ("amends", D), ("cross_reference", C)
        ]  # fmt: skip
        assert body["items"][0]["title"] == TITLES[B] and H not in json.dumps(listed)
