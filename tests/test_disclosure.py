"""AR24: one last check for every answer of the site, REST and the AI tools. A record that leaves public
view after an answer is encoded and before its first byte is in none of them; a check that cannot be made
is never a yes; and the check belongs to the interface, so no route is left out by forgetting it."""

import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from test_mcp import rpc
from test_s3_m10a_fixtures import SQLITE_NAMES, _valid_arguments
from test_s4_m9d1_keyset import hide

from api import disclosure, emission
from api.disclosure import Disclosure, Verdict, decide
from api.main import create_app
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
