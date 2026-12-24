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
