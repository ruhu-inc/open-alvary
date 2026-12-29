"""AR24: one last check for every answer of the site, REST and the AI tools. A record that leaves public
view after an answer is encoded and before its first byte is in none of them; a check that cannot be made
is never a yes; and the check belongs to the interface, so no route is left out by forgetting it."""

import json
import time
from contextlib import contextmanager
from urllib.parse import quote

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_mcp import rpc
from test_s3_m10a_fixtures import SQLITE_NAMES, _valid_arguments
from test_s4_m9d1_keyset import hide

from api import disclosure, emission
from api.catalogue import LegacyCatalogue
from api.disclosure import Disclosure, Verdict, decide
from api.main import create_app
from api.repositories import LegacyRepository
from api.service import create_service
from api.v1 import create_v1_app
from rights.lineage import Restrictions


def race(monkeypatch, change):
    """Run ``change`` once, as the last check of the next answer begins."""
    real, done = decide, []

    def racing(asked):
        if not done:
            done.append(asked)
            change()
        return real(asked)

    monkeypatch.setattr(emission, "decide", racing)
    monkeypatch.setattr(disclosure, "decide", racing)
    return done


def hidden(store, corpus):
    """The first record leaves public view."""
    return lambda: store.save(hide(corpus, corpus.sources[0].id))


def is_hidden(store, source_id):
    return [r.metadata_public for r in store.load().rights if r.source_id == source_id] == [False]


REST = ["/sources", "/sources/{id}", "/sources/{id}/expressions", "/sources/{id}/versions",
        "/sources/{id}/legal-changes", "/search?q={title}", "/citations/{citation}", "/rights/{id}",
        "/versions/test-version/text", "/anchors/test-node"]  # fmt: skip
SITE = ["/sources", "/sources/{id}", "/sources/{id}/text", "/search?q={title}", "/rights/{id}",
        "/sources/{id}/relationships", "/sources/{id}/legal-changes"]  # fmt: skip


@pytest.mark.parametrize("path", [("rest", p) for p in REST] + [("site", p) for p in SITE], ids=str)
def test_a_record_that_leaves_public_view_before_the_first_byte_is_in_no_answer(
    cleared, store, tmp_path, monkeypatch, path
):
    store.save(cleared)
    kind, route = path
    source = cleared.sources[0]
    route = route.format(
        id=source.id, title=source.title.split()[0], citation=quote(source.citation or source.title)
    )
    if kind == "rest":
        client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    else:
        client, route = TestClient(create_service(store, tmp_path)), "/site/v1" + route
    before = client.get(route)
    assert before.status_code == 200, before.text
    done = race(monkeypatch, hidden(store, cleared))
    answer = client.get(route)
    assert done and is_hidden(store, source.id)
    [asked] = done
    assert asked.operation.startswith("GET /") and asked.lineage == Restrictions()
    assert answer.status_code == 503, answer.text
    assert answer.json()["code"] == "temporarily_unavailable" and "etag" not in answer.headers
    assert source.title not in answer.text and "Test only" not in answer.text


@pytest.mark.parametrize("name", [n for n in SQLITE_NAMES if n not in ("get_coverage", "check_claim")])
def test_no_ai_tool_sends_a_record_that_left_public_view(cleared, store, tmp_path, monkeypatch, name):
    store.save(cleared)
    client = TestClient(create_app(store, tmp_path))
    call = {"name": name, "arguments": _valid_arguments(cleared)[name]}
    before = rpc(client, "tools/call", call)
    assert before.json()["result"]["isError"] is False, before.text
    names_it = cleared.sources[0].id in before.text
    done = race(monkeypatch, hidden(store, cleared))
    answer = rpc(client, "tools/call", call)
    assert done and is_hidden(store, cleared.sources[0].id)
    assert answer.status_code == 200, answer.text
    result = answer.json()["result"]
    if names_it:
        assert result["isError"] is True, answer.text
        assert result["structuredContent"] == {"code": "temporarily_unavailable"}
        assert cleared.sources[0].title not in answer.text and "Test only" not in answer.text


def renamed(store, corpus, title):
    """The first record is published again, as public as before, without the words it had."""

    def change():
        fresh = corpus.model_copy(deep=True)
        fresh.sources[0] = fresh.sources[0].model_copy(update={"title": title, "details": None})
        store.save(fresh)

    return change


@pytest.mark.parametrize("path", [("rest", p) for p in REST] + [("site", p) for p in SITE], ids=str)
def test_words_taken_out_of_a_record_that_stays_public_are_in_no_answer(
    cleared, store, tmp_path, monkeypatch, path
):
    """C02, KF-LK-01: the record is public before and after under one ID, and what it says is not the same."""
    store.save(cleared)
    kind, route = path
    source = cleared.sources[0]
    route = route.format(
        id=source.id, title=source.title.split()[0], citation=quote(source.citation or source.title)
    )
    if kind == "rest":
        client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    else:
        client, route = TestClient(create_service(store, tmp_path)), "/site/v1" + route
    before = client.get(route)
    assert before.status_code == 200, before.text
    told = source.title in before.text
    done = race(monkeypatch, renamed(store, cleared, "A record named again"))
    answer = client.get(route)
    assert done
    assert source.title not in answer.text or not told
    if told:
        assert answer.status_code == 503 and "etag" not in answer.headers
    after = client.get(route)
    assert after.status_code == 200 and source.title not in after.text


@pytest.mark.parametrize("name", [n for n in SQLITE_NAMES if n not in ("get_coverage", "check_claim")])
def test_no_ai_tool_sends_words_taken_out_of_a_record(cleared, store, tmp_path, monkeypatch, name):
    store.save(cleared)
    client = TestClient(create_app(store, tmp_path))
    call = {"name": name, "arguments": _valid_arguments(cleared)[name]}
    title = cleared.sources[0].title
    before = rpc(client, "tools/call", call).json()["result"]
    assert before["isError"] is False
    race(monkeypatch, renamed(store, cleared, "A record named again"))
    result = rpc(client, "tools/call", call).json()["result"]
    if title in str(before):
        assert result["isError"] is True and title not in str(result)
        assert result["structuredContent"] == {"code": "temporarily_unavailable"}


def test_a_search_by_an_ai_tool_is_not_sent_with_words_taken_out_of_a_record(
    cleared, store, tmp_path, monkeypatch
):
    """KR-LK-02: a search is not worked out twice, so only the comparison with what was read can tell."""
    store.save(cleared)
    client = TestClient(create_app(store, tmp_path))
    title = cleared.sources[0].title
    call = {"name": "search_catalogue", "arguments": {"query": title}}
    before = rpc(client, "tools/call", call).json()["result"]
    assert before["isError"] is False and title in str(before)
    assert race(monkeypatch, renamed(store, cleared, "A record named again")) == []
    result = rpc(client, "tools/call", call).json()["result"]
    assert result["isError"] is True and title not in str(result)
    assert result["structuredContent"] == {"code": "temporarily_unavailable"}


@pytest.mark.parametrize("payload", ["named", "plain words"])
def test_a_routes_own_check_also_asks_whether_its_records_are_as_they_were_read(cleared, store, payload):
    """KR-LK-02: the route's check says yes, and the record says something else than the answer has."""
    store.save(cleared)
    source = cleared.sources[0]

    @contextmanager
    def session():
        with store.engine.begin() as connection:
            yield LegacyCatalogue(LegacyRepository(disclosure.snapshot(connection)))

    with session() as service:
        read = dict(service.repository.visible([source.id]))
    words = json.dumps({"source_id": source.id}).encode() if payload == "named" else source.title.encode()
    asked = Disclosure("GET /made-up", (source.id,), lambda: True)
    final = disclosure.also_as_read(session, asked, words, read)
    assert final.holds() is True
    renamed(store, cleared, "A record named again")()
    assert final.holds() is False


@pytest.mark.parametrize("named", [True, False])
def test_a_route_with_its_own_check_is_asked_that_too_by_the_interface(cleared, store, named):
    """LK-NEW-01: only the function was tried, and no route of the interface through it."""
    store.save(cleared)
    source = cleared.sources[0]
    rename = [renamed(store, cleared, "A record named again")] * named

    @contextmanager
    def session():
        with store.engine.begin() as connection:
            yield LegacyCatalogue(LegacyRepository(disclosure.snapshot(connection)))

    def refusal(request):
        return lambda status, detail: JSONResponse({"detail": detail}, status)

    app = FastAPI()
    router = APIRouter(route_class=disclosure.checked_route(session, refusal))

    @router.get("/made-up")
    def made_up(request: Request):
        with session() as service:
            [(record, _)] = service.repository.visible([source.id]).values()
        words = json.dumps({"source_id": record.id, "title": record.title}).encode()
        for change in rename:
            change()
        return emission.CheckedResponse(words, disclosure.of(request, lambda: True), refusal=refusal(request))

    app.include_router(router)
    answer = TestClient(app).get("/made-up")
    assert (answer.status_code, source.title in answer.text) == ((409, False) if named else (200, True))


def test_no_ai_tool_sends_a_text_withdrawn_from_a_record_that_stays_as_it_was(
    cleared, store, tmp_path, monkeypatch
):
    """LK-NEW-02: the record says the same and is as public, and the words of its text are gone."""
    store.save(cleared)
    client = TestClient(create_app(store, tmp_path))
    call = {"name": "check_currentness", "arguments": _valid_arguments(cleared)["check_currentness"]}
    before = rpc(client, "tools/call", call).json()["result"]
    assert before["isError"] is False and "test-version" in str(before)

    def withdrawn():
        fresh = cleared.model_copy(deep=True)
        [text] = [v for v in fresh.versions if v.id == "test-version"]
        text.verification_status, text.content_verifier, text.content_verified_at = "pending", None, None
        store.save(fresh)

    race(monkeypatch, withdrawn)
    result = rpc(client, "tools/call", call).json()["result"]
    assert result["isError"] is True and "test-version" not in str(result)
    assert result["structuredContent"] == {"code": "temporarily_unavailable"}
    assert cleared.sources[0] in store.load().sources  # the record itself is as it was


def test_a_check_that_cannot_be_made_is_never_a_yes(monkeypatch):
    def failing():
        raise RuntimeError("store unavailable")

    asked = Disclosure("GET /x", ("x",), lambda: True)
    assert decide(asked) is Verdict.ALLOWED
    assert decide(Disclosure("GET /x", ("x",), lambda: False)) is Verdict.CHANGED
    assert decide(Disclosure("GET /x", ("x",), lambda: None)) is Verdict.CHANGED
    assert decide(Disclosure("GET /x", ("x",), failing)) is Verdict.UNAVAILABLE
    assert decide(Disclosure("GET /x", ("x",), lambda: True, deadline=0.0)) is Verdict.UNAVAILABLE
    # Allowed, but only after its time was over: the answer is not sent.
    late = Disclosure("GET /x", ("x",), lambda: time.sleep(0.03) or True, deadline=time.monotonic() + 0.01)
    assert decide(late) is Verdict.UNAVAILABLE
    # A restriction that arrives while it looks again.
    now = [Restrictions()]
    monkeypatch.setattr(disclosure, "restrictions", lambda: now[0])

    def restricted():
        now[0] = Restrictions(references=frozenset({"v"}))
        return True

    assert decide(Disclosure("GET /x", ("x",), restricted, lineage=Restrictions())) is Verdict.RESTRICTED


def test_what_is_named_is_found_at_any_depth():
    answer = {
        "items": [{"id": "a", "title": "A", "jurisdiction_id": "ng", "links": [{"work_id": "b"}]}],
        "unapplied_changes": [{"amending_work_id": "c", "event_id": "not-a-record"}],
        "text": {"version_id": "v1", "prior_version_id": None},
        "id": "not-a-record",
    }
    assert disclosure.named(answer) == ({"a", "b", "c"}, {"v1"})


def test_a_change_corrected_while_the_answer_is_made_is_not_sent(cleared, store, tmp_path, monkeypatch):
    """KF-LK-02: the last read of a record's legal changes is compared with the first."""
    store.save(cleared)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    route = f"/sources/{cleared.sources[0].id}/legal-changes"
    assert client.get(route).status_code == 200
    from api.catalogue import LegacyCatalogue

    real, calls = LegacyCatalogue.legal_changes, []

    def corrected(self, *args, **asked):
        page = real(self, *args, **asked)
        calls.append(page)
        return page if len(calls) == 1 else page.model_copy(update={"total": page.total + 1})

    monkeypatch.setattr(LegacyCatalogue, "legal_changes", corrected)
    answer = client.get(route)
    assert len(calls) == 2 and answer.status_code == 503 and "total" not in answer.json()
