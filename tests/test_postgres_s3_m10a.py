"""S3 (M10a) step 1 on PostgreSQL: the two change-journal tools in the same matrix as the other twelve.

`list_changes` and `get_change` read the change journal, which exists on PostgreSQL only. Accepted and
refused calls on both protocol profiles, and every declared bound of both tools."""

import json

import pytest
from fastapi.testclient import TestClient
from test_mcp import rpc, rpc26
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_s3_m10a_inventory import PG_CASES, _marked, refused

from api.main import create_app
from api.store import Store, seed

pytestmark = pytest.mark.postgres
PROFILES = [pytest.param(rpc, id="2025-06-18"), pytest.param(rpc26, id="2026-07-28")]
NO_EVENT = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def journal(pg_engine, monkeypatch, cleared):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    store.save(cleared)  # a second publication, so the journal holds events
    return TestClient(create_app(store=store))


def _call(client, caller, name, arguments):
    return caller(client, "tools/call", {"name": name, "arguments": arguments})


@pytest.mark.parametrize("caller", PROFILES)
def test_the_journal_tools_accept_a_valid_call_on_both_profiles(journal, caller):
    listed = _call(journal, caller, "list_changes", {"limit": 5}).json()
    assert "error" not in listed and listed["result"]["isError"] is False, listed
    events = json.loads(listed["result"]["content"][0]["text"])["events"]
    assert events
    one = _call(journal, caller, "get_change", {"event_id": events[0]["event_id"]}).json()
    assert one["result"]["isError"] is False
    assert json.loads(one["result"]["content"][0]["text"])["event_id"] == events[0]["event_id"]
    missing = _call(journal, caller, "get_change", {"event_id": NO_EVENT}).json()
    assert missing["result"]["isError"] is True  # a well-formed ID that names nothing: a result, not a fault


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        pytest.param("list_changes", {"unexpected_field": "x"}, id="list_changes-unknown-field"),
        pytest.param("get_change", {"event_id": NO_EVENT, "unexpected_field": "x"}, id="get_change-unknown"),
        pytest.param("get_change", {}, id="get_change-missing-required"),
        pytest.param("get_change", {"event_id": NO_EVENT[:-1]}, id="35-characters"),
        pytest.param("get_change", {"event_id": NO_EVENT + "0"}, id="37-characters"),
    ],
)
def test_the_journal_tools_refuse_unknown_and_missing_fields(journal, caller, name, arguments):
    body = _call(journal, caller, name, arguments).json()
    assert "result" not in body and body["error"]["code"] == -32602, body


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize(("name", "field", "value"), _marked(PG_CASES))
def test_a_value_outside_a_declared_bound_of_a_journal_tool_is_refused(journal, caller, name, field, value):
    arguments = {"event_id": NO_EVENT} if name == "get_change" else {}
    body = _call(journal, caller, name, {**arguments, field: value}).json()
    assert refused(body, name), (name, field, body)


# --- MCP-T11 · a revoked session, with a real key and the mounted service ---------------------------

from test_postgres_api_v1 import _rpc26 as keyed26  # noqa: E402
from test_postgres_api_v1 import api as api  # noqa: E402, F401
from test_postgres_api_v1 import grant, key  # noqa: E402
from test_postgres_api_v1 import rpc as body25  # noqa: E402


def _keyed(client, profile, headers, name, arguments):
    params = {"name": name, "arguments": arguments}
    if profile == "2026-07-28":
        return keyed26(client, "tools/call", params, headers=headers)
    return client.post("/mcp", json=body25("tools/call", params), headers=headers)


@pytest.mark.parametrize("profile", ["2025-06-18", "2026-07-28"])
@pytest.mark.parametrize("how", ["key-revoked", "access-revoked"])
def test_after_revocation_every_tool_is_refused_and_the_old_answer_is_not_replayed(api, profile, how):
    client, accounts, person, organisation = api
    grant(accounts, organisation)
    headers = key(accounts, person, organisation)
    calls = {
        "get_source": {"source_id": "ng-foi-act-2011"},
        "search_catalogue": {"query": "information"},
        "get_coverage": {},
        "list_changes": {},
        "resolve_citation": {"citation": "Freedom of Information Act 2011"},
    }
    for name, arguments in calls.items():
        before = _keyed(client, profile, headers, name, arguments)
        assert before.status_code == 200 and before.json()["result"]["isError"] is False, (name, before.text)
    if how == "key-revoked":
        accounts.revoke_key(person, organisation, "key_" + headers["Authorization"].split("_")[2])
    else:
        accounts.revoke_access("op", organisation, "Test")
    for name, arguments in calls.items():
        after = _keyed(client, profile, headers, name, arguments)
        body = after.json()
        assert "result" not in body, (name, body)
        assert after.status_code == (401 if how == "key-revoked" else 403), (name, after.status_code)
        code = body.get("code") or body["error"]["data"]["code"]
        assert code == ("invalid_credentials" if how == "key-revoked" else "entitlement_lapsed")
        assert "Freedom of Information" not in after.text


# --- Q10-T5 · the reference client, REST and the AI tools give one answer -----------------------------

import importlib  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from test_v1_text import UNITS, publish_act, withdraw  # noqa: E402

from api.v1 import create_v1_app  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "clients" / "python"))
oa = importlib.import_module("open_alvary_client")
QUESTION = "repaid from salary"
PARITY = (  # what Q10-T5 says a client must keep: words, attribution, language, authority, warnings
    "text", "span_hash", "content_hash", "citation", "language", "source_id", "version_id", "anchor_id",
    "currentness", "authority", "attribution", "complete", "start_byte", "end_byte",
)  # fmt: skip


@pytest.fixture
def served(pg_engine, monkeypatch, tmp_path):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    _, version, nodes = publish_act(store, UNITS)
    rest = TestClient(create_v1_app(store, tmp_path, lambda: []))
    tools = TestClient(create_app(store, tmp_path))
    client = oa.Client("http://testserver", "k", transport=rest._transport)
    return store, rest, tools, client, version, nodes


def _tool(tools, caller, name, arguments):
    answer = caller(tools, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    assert answer["isError"] is False, answer
    return answer.get("structuredContent") or json.loads(answer["content"][0]["text"])


@pytest.mark.parametrize("caller", [rpc, rpc26])
def test_the_old_client_rest_and_the_tools_give_the_same_evidence_for_the_same_request(served, caller):
    store, rest, tools, client, version, nodes = served
    asked = {"max_units": 5, "max_evidence_bytes": 8192}
    answer = client.retrieve(QUESTION, **asked)
    direct = rest.get("/retrieve", params={"q": QUESTION, **asked}).json()
    by_tool = _tool(tools, caller, "retrieve_evidence", {"query": QUESTION, **asked})
    assert answer.pack == direct == by_tool and answer.checked and not answer.from_cache
    raw = version.canonical_text.encode()
    assert direct["evidence"], direct
    for cited, unit in zip(answer.units, direct["evidence"], strict=True):
        for field in PARITY:
            assert cited.unit.get(field) == unit.get(field), field
        # The words are the published bytes, in UTF-8, through the client as through REST.
        assert cited.unit["text"].encode() == raw[unit["start_byte"] : unit["end_byte"]]
    assert answer.pack["status"] == direct["status"] and answer.pack.get("notices") == direct.get("notices")
    # The check gives one answer on all three.
    items = [{"anchor_id": u["anchor_id"], "span_hash": u["span_hash"]} for u in direct["evidence"]]
    checked = client.check(items)
    assert checked["results"] == rest.post("/currentness", json={"items": items}).json()["results"]
    assert checked["results"] == _tool(tools, caller, "check_currentness", {"items": items})["results"]


def test_the_old_client_rejects_changed_bytes_and_stops_serving_a_withdrawn_text(served):
    store, rest, tools, client, version, nodes = served
    client.sync_changes()  # a feed position, so the pack may be cached
    first = client.retrieve(QUESTION)
    assert first.units and not first.from_cache
    assert client.retrieve(QUESTION).from_cache  # reused while nothing changed
    # A hash that is not the part's: the check names it, and it is not "unchanged".
    wrong = [{"anchor_id": first.units[0].unit["anchor_id"], "span_hash": "0" * 64}]
    assert client.check(wrong)["results"][0]["result"] != "unchanged"
    withdraw(store)
    client.feed_interval = client.feed_interval * 0  # read the feed before the next answer
    after = client.retrieve(QUESTION)
    assert not after.from_cache and after.pack["evidence"] == [], after.pack
    words = first.units[0].unit["text"]
    assert all(words != (record["unit"] or {}).get("text") for _, record in client.cache.scan("unit"))


@pytest.mark.parametrize(
    ("params", "status", "code"),
    [
        ({"cursor": "not-a-cursor"}, 400, "invalid_cursor"),
        ({"resume_token": "not-a-token"}, 400, "invalid_cursor"),
        ({"limit": 0}, 400, "invalid_input"),
        ({"event_type": "withdrawal"}, 400, "invalid_input"),  # a parameter the feed does not have
        ({"type": "no_such_kind"}, 400, "invalid_filter"),
        ({"class": "no_such_class"}, 400, "invalid_filter"),
        ({"start": "now", "cursor": "x"}, 400, None),
    ],
)
def test_a_continuation_or_filter_the_feed_cannot_use_is_refused_by_name(served, params, status, code):
    store, rest, *_ = served
    answer = rest.get("/changes", params=params)
    assert answer.status_code == status, answer.text
    assert answer.headers["content-type"] == "application/problem+json"
    assert code is None or answer.json()["code"] == code, answer.json()
    assert "events" not in answer.json()  # no part of a page beside a refusal
