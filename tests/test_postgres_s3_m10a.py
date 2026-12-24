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
