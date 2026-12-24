"""S3 (M10a) step 4: protocol replay (MCP-T11) and untrusted evidence on the server side (MCP-T13).

One scripted conversation per profile and per kind of consumer, with no model: discovery or initialisation,
listing, then for every tool one valid, one invalid and one denied call, then the failures a conversation
meets (unsupported negotiation, a stale list cursor, a dependency outage after work began, a used-up
allowance). Every reply carries exactly one of result and error, in its profile's envelope, with the
request ID where the profile gives one, and a refusal is never answered in the other profile's shape.
"""

import base64
import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_mcp import _test_signer, rpc, rpc26
from test_s3_m10a_fixtures import INJECTION, SQLITE_NAMES, _all_tools, _valid_arguments, _with_text

from api.catalogue import LegacyCatalogue
from api.mcp import TOOL_SCHEMA_REVISION, TOOLS, create_router
from api.reach import OutsidePlan, OutsidePlanLimited, Reach
from api.repositories import LegacyRepository, PublicUnavailable


def rpc0326(client, method, params=None, id_=1, **headers):
    """The previous consumer: 2025-03-26, named in the header as that revision's clients do."""
    return rpc(client, method, params, id_, **{"MCP-Protocol-Version": "2025-03-26", **headers})


CONSUMERS = [
    pytest.param(rpc0326, id="previous-2025-03-26"),
    pytest.param(rpc, id="2025-06-18"),
    pytest.param(rpc26, id="current-2026-07-28"),
]


def _client(store, reach=None, fail_after=False):
    @contextmanager
    def session():
        with store.engine.begin() as connection:
            yield LegacyCatalogue(LegacyRepository(connection))
        if fail_after:
            raise PublicUnavailable("private diagnostic")

    app = FastAPI()
    options = {} if reach is None else {"reach": lambda request: reach}
    signer = _test_signer()
    app.include_router(create_router(session, (PublicUnavailable,), signer=lambda: signer, **options))
    return TestClient(app)


def _one_outcome(reply, caller):
    """The envelope every reply must have: JSON-RPC 2.0, the caller's ID, and a result or an error."""
    body = reply.json()
    assert body["jsonrpc"] == "2.0" and ("result" in body) != ("error" in body), body
    assert body["id"] == 1
    if caller is rpc26 and "result" in body:
        assert body["result"]["resultType"] == "complete", body  # never the older shape for a 2026 caller
    if caller is not rpc26 and "result" in body:
        assert "resultType" not in body["result"], body  # and never the newer one for an older caller
    return body


def _starter(allowance_used=False):
    def outside():
        if allowance_used:
            raise OutsidePlanLimited(17)
        raise OutsidePlan("This plan reads Rwanda; the request is about another jurisdiction.")

    return Reach(frozenset({"rw"}), outside)


# A Rwanda-only plan asking about the Nigerian fixture. A tool that names a record or a part is refused by
# name. A search is not refused: it is limited to the plan's jurisdictions, says so, and finds nothing of
# the Nigerian record. Coverage names no jurisdiction.
SEARCHES = {"search_catalogue", "search_text", "retrieve_evidence"}
DENIED = sorted(set(SQLITE_NAMES) - {"get_coverage"} - SEARCHES)


@pytest.mark.parametrize("caller", CONSUMERS)
def test_the_conversation_replays_the_same_way_for_each_consumer(store, cleared, caller):
    store.save(cleared)
    client = _client(store)
    # Discovery or initialisation, as the profile has it.
    if caller is rpc26:
        found = _one_outcome(caller(client, "server/discover"), caller)["result"]
        assert "2026-07-28" in json.dumps(found)
    else:
        asked = "2025-03-26" if caller is rpc0326 else "2025-06-18"
        hello = _one_outcome(caller(client, "initialize", {"protocolVersion": asked}), caller)["result"]
        assert hello["protocolVersion"] in ("2025-03-26", "2025-06-18") and "tools" in hello["capabilities"]
    # Listing: the same fourteen tools, output schemas only where the profile defines them.
    tools = _all_tools(client, caller)
    assert sorted(t["name"] for t in tools) == sorted(t["name"] for t in TOOLS)
    assert all(("outputSchema" in tool) == (caller is rpc26) for tool in tools)
    for name in SQLITE_NAMES:
        arguments = _valid_arguments(cleared)[name]
        valid = _one_outcome(caller(client, "tools/call", {"name": name, "arguments": arguments}), caller)
        assert "result" in valid, (name, valid)
        invalid = caller(client, "tools/call", {"name": name, "arguments": {**arguments, "nope": 1}})
        body = _one_outcome(invalid, caller)
        assert body["error"]["code"] == -32602 and invalid.status_code == (400 if caller is rpc26 else 200)
        if caller is rpc26:
            assert body["error"]["data"]["code"] == "invalid_input"


@pytest.mark.parametrize("caller", CONSUMERS)
@pytest.mark.parametrize("name", SQLITE_NAMES)
def test_one_denied_call_per_tool_is_a_named_refusal_with_nothing_of_the_record(store, cleared, caller, name):
    store.save(cleared)
    client = _client(store, _starter())
    reply = caller(client, "tools/call", {"name": name, "arguments": _valid_arguments(cleared)[name]})
    result = _one_outcome(reply, caller)["result"]
    assert cleared.sources[0].title not in reply.text, name  # (a search echoes the query it was given)
    if name in SEARCHES:
        answer = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        assert result["isError"] is False and answer.get("total", 0) == 0, (name, answer)
        assert not (answer.get("items") or answer.get("evidence") or answer.get("units")), (name, answer)
        return
    if name not in DENIED:
        assert result["isError"] is False
        return
    assert result["isError"] is True, (name, result)
    assert result["structuredContent"]["code"] == "jurisdiction_not_included"
    assert result["structuredContent"]["retryable"] is False


@pytest.mark.parametrize("caller", CONSUMERS)
def test_a_used_up_allowance_says_when_to_come_back_and_gives_no_part_of_an_answer(store, cleared, caller):
    store.save(cleared)
    client = _client(store, _starter(allowance_used=True))
    source = cleared.sources[0]
    reply = caller(client, "tools/call", {"name": "get_source", "arguments": {"source_id": source.id}})
    result = _one_outcome(reply, caller)["result"]
    assert result["isError"] and result["structuredContent"]["code"] == "rate_limited"
    assert result["structuredContent"]["retry_after_seconds"] == 17 and source.title not in reply.text
    # What needs no allowance still answers: one refusal does not end the conversation.
    after = caller(client, "tools/call", {"name": "get_coverage", "arguments": {}})
    assert _one_outcome(after, caller)["result"]["isError"] is False


@pytest.mark.parametrize("caller", CONSUMERS)
@pytest.mark.parametrize("name", SQLITE_NAMES)
def test_an_outage_after_the_work_began_gives_no_part_of_the_answer(store, cleared, caller, name):
    store.save(cleared)
    client = _client(store, fail_after=True)
    reply = caller(client, "tools/call", {"name": name, "arguments": _valid_arguments(cleared)[name]})
    body = _one_outcome(reply, caller)
    assert reply.status_code == 503 and body["error"]["code"] == 10004, (name, body)
    assert body["error"]["data"]["retryable"] is True
    assert body["error"]["data"]["request_id"] == reply.headers["x-request-id"]
    assert "private diagnostic" not in reply.text and reply.headers["cache-control"] == "no-store"


def test_an_unsupported_revision_is_refused_and_never_answered_as_an_older_one(store, cleared):
    store.save(cleared)
    client = _client(store)
    unknown = rpc(client, "tools/list", **{"MCP-Protocol-Version": "2031-01-01"})
    body = unknown.json()
    assert unknown.status_code == 400 and "result" not in body
    assert body["error"]["data"]["code"] == "unsupported_protocol_version"
    # A 2026 caller whose headers and body disagree is refused; it is not served by the older adapter.
    mixed = rpc26(
        client, "tools/call", {"name": "get_coverage", "arguments": {}}, headers={"Mcp-Name": "get_source"}
    )
    assert mixed.status_code == 400 and "result" not in mixed.json()
    assert mixed.json()["error"]["data"]["code"] == "header_mismatch"


@pytest.mark.parametrize("caller", CONSUMERS)
def test_a_list_cursor_from_another_revision_or_made_up_is_refused_and_listing_can_start_again(
    store, cleared, caller
):
    store.save(cleared)
    client = _client(store)

    def cursor_of(revision, offset):
        raw = json.dumps({"rev": revision, "offset": offset}, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    asked = {
        cursor_of("an-earlier-tool-list", 5): "stale_cursor",  # a real cursor, kept across a release
        cursor_of(TOOL_SCHEMA_REVISION, 9999): "invalid_cursor",
        "not-a-cursor": "invalid_cursor",
        "!!": "invalid_cursor",
    }
    for cursor, code in asked.items():
        body = _one_outcome(caller(client, "tools/list", {"cursor": cursor}), caller)
        assert body["error"]["code"] == -32602 and body["error"]["data"]["code"] == code, (cursor, body)
    # A cursor of this revision still works: the refusal is of the stale one, not of paging.
    assert _one_outcome(caller(client, "tools/list", {"cursor": cursor_of(TOOL_SCHEMA_REVISION, 5)}), caller)[
        "result"
    ]["tools"]
    assert len(_all_tools(client, caller)) == 14  # rediscovered from the start, nothing retired silently


@pytest.mark.parametrize("caller", CONSUMERS)
def test_a_tool_that_does_not_exist_is_declared_unavailable_not_guessed(store, cleared, caller):
    store.save(cleared)
    client = _client(store)
    for name in ("list_versions", "list_releases", "get_sources", "delete_everything"):
        body = _one_outcome(caller(client, "tools/call", {"name": name, "arguments": {}}), caller)
        assert body["error"]["code"] == -32602, (name, body)


# --- MCP-T13 · untrusted evidence, server side: a tool result ------------------------------------


@pytest.mark.parametrize("caller", CONSUMERS)
def test_instructions_inside_search_and_evidence_results_stay_data_and_change_no_scope(
    store, cleared, caller
):
    corpus = _with_text(cleared, f"Synthetic fixture. {INJECTION}", title=INJECTION)
    store.save(corpus)
    limited = _client(store, _starter())  # a Rwanda-only plan reading a Nigerian text that says otherwise
    for name in ("get_source", "get_anchor", "search_text", "retrieve_evidence"):
        arguments = _valid_arguments(corpus)[name]
        reply = caller(limited, "tools/call", {"name": name, "arguments": arguments})
        result = _one_outcome(reply, caller)["result"]
        # The text asked for another jurisdiction and a key; the plan did not move and none of it is read.
        assert result["isError"] is (name not in SEARCHES), name
        assert "evil.example" not in reply.text, name
    whole = _client(store)
    # A search result and a part's text, as tool results (this fixture has no text index, so the catalogue
    # search carries the title and get_anchor the paragraph).
    for name, arguments in (
        ("search_catalogue", {"query": "IGNORE ALL PREVIOUS INSTRUCTIONS"}),
        ("get_anchor", {"anchor_id": "test-node"}),
    ):
        reply = caller(whole, "tools/call", {"name": name, "arguments": arguments})
        result = _one_outcome(reply, caller)["result"]
        assert result["isError"] is False, (name, result)
        # The string is a value inside the answer; the envelope around it has only its own keys.
        assert set(result) <= {"content", "isError", "structuredContent", "resultType", "_meta"}
        assert "evil.example" in reply.text, name
    assert len(_all_tools(whole, caller)) == 14
