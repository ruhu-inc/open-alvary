"""S3 (M10a) step 3: one deadline and one last disclosure check for every tool, and the two size limits.

MCP-03 "Deadline and disclosure": the clock runs from admission to the first byte and no stage resets it;
a success that arrives late is dropped; the disclosure policy is checked again after the answer is encoded;
the payload limit (60 KiB) and the complete wire envelope limit (64 KiB) hold separately. No model call.
"""

import json
import threading
import time
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_mcp import rpc, rpc26
from test_s3_m10a_fixtures import ENVELOPE_LIMIT, SQLITE_NAMES, _all_tools, _valid_arguments, _with_text

from api.catalogue import LegacyCatalogue
from api.mcp import MAX_TOOL_BYTES, create_router
from api.repositories import LegacyRepository, PublicUnavailable
from rights.lineage import Restrictions

PROFILES = [pytest.param(rpc, id="2025-06-18"), pytest.param(rpc26, id="2026-07-28")]


# The work a dropped answer leaves running: a test ends only once it has, so that the store is never
# closed under a worker thread still reading it (AG-WHOLE-07: a crash of the whole run, not a failure).
_RUNNING: list[threading.Event] = []


@pytest.fixture(autouse=True)
def _work_ends_before_the_store_closes(store):
    _RUNNING.clear()
    yield
    for ended in _RUNNING:
        assert ended.wait(10), "work started in this test was still running ten seconds after it"
    _RUNNING.clear()


def _app(store, *, slow=0.0, middleware=None, **options):
    opened = {"count": 0}

    @contextmanager
    def session():
        opened["count"] += 1
        ended = threading.Event()
        _RUNNING.append(ended)
        try:
            time.sleep(slow)
            with store.engine.begin() as connection:
                yield LegacyCatalogue(LegacyRepository(connection))
        finally:
            ended.set()

    app = FastAPI()
    if middleware is not None:
        app.middleware("http")(middleware)
    app.include_router(create_router(session, (PublicUnavailable,), **options))
    return TestClient(app), opened


def _is_the_bounded_timeout(reply):
    body = reply.json()
    assert reply.status_code == 503 and "result" not in body, body
    assert body["error"]["code"] == 10004 and body["error"]["data"]["code"] == "temporarily_unavailable"
    assert reply.headers["cache-control"] == "no-store"


# --- The clock ------------------------------------------------------------------------------------


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize("name", SQLITE_NAMES)
def test_a_success_that_arrives_after_the_deadline_is_dropped(store, cleared, caller, name):
    # The work starts in time and ends late: its answer is never sent, on any tool.
    store.save(cleared)
    client, opened = _app(store, slow=0.4, tool_timeout=0.15)
    began = time.monotonic()
    reply = caller(client, "tools/call", {"name": name, "arguments": _valid_arguments(cleared)[name]})
    _is_the_bounded_timeout(reply)
    assert opened["count"] == 1 and time.monotonic() - began < 0.4 + 2.0


@pytest.mark.parametrize("caller", PROFILES)
def test_time_spent_before_the_tool_counts_and_no_stage_resets_the_clock(store, cleared, caller):
    # Nine and three quarter seconds went on admission and queueing; the tool has a quarter of a second
    # left, not a fresh ten.
    store.save(cleared)

    async def queued(request, call_next):
        request.state.request_started = time.monotonic() - 9.75
        return await call_next(request)

    client, opened = _app(store, slow=0.6, middleware=queued)
    began = time.monotonic()
    reply = caller(client, "tools/call", {"name": "get_coverage", "arguments": {}})
    _is_the_bounded_timeout(reply)
    assert time.monotonic() - began < 3.0 and opened["count"] == 1


@pytest.mark.parametrize("caller", PROFILES)
def test_a_tighter_caller_deadline_wins_over_the_ten_seconds(store, cleared, caller):
    store.save(cleared)

    async def tight(request, call_next):
        request.state.tool_deadline = time.monotonic() + 0.1
        return await call_next(request)

    client, _ = _app(store, slow=0.5, middleware=tight)
    _is_the_bounded_timeout(caller(client, "tools/call", {"name": "get_coverage", "arguments": {}}))


def test_the_router_never_allows_more_than_ten_seconds(store, cleared):
    store.save(cleared)

    async def spent(request, call_next):
        request.state.request_started = time.monotonic() - 10.01
        return await call_next(request)

    client, opened = _app(store, middleware=spent, tool_timeout=3600.0)
    _is_the_bounded_timeout(rpc(client, "tools/call", {"name": "get_coverage", "arguments": {}}))
    assert opened["count"] == 0


# --- The last disclosure check --------------------------------------------------------------------

# The policy is read when the call is admitted (1), after the work (2), and by the
# shared final check after the answer is encoded: before it looks again (3) and after (4).
POINTS = [
    pytest.param(2, id="during-the-work"),
    pytest.param(3, id="between-encoding-and-send"),
    pytest.param(4, id="during-the-final-check"),
]


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize("changes_at", POINTS)
@pytest.mark.parametrize("name", SQLITE_NAMES)
def test_a_policy_change_before_the_first_byte_withholds_the_answer(
    store, cleared, monkeypatch, caller, changes_at, name
):
    if name == "check_claim" and changes_at >= 3:
        # With no signing key in this fixture check_claim answers with a tool error, raised before the
        # check after the work: it has no read after the work.
        changes_at -= 1
    store.save(cleared)
    reads = {"count": 0}

    def policy():
        reads["count"] += 1
        return Restrictions(closed=True) if reads["count"] >= changes_at else Restrictions()

    monkeypatch.setattr("api.mcp.restrictions", policy)
    monkeypatch.setattr("api.disclosure.restrictions", policy)
    client, _ = _app(store)
    reply = caller(client, "tools/call", {"name": name, "arguments": _valid_arguments(cleared)[name]})
    _is_the_bounded_timeout(reply)
    assert reads["count"] == changes_at, name  # refused at that check, with no later read or retry


@pytest.mark.parametrize("caller", PROFILES)
def test_a_policy_change_after_the_answer_left_reaches_the_next_call_not_this_one(
    store, cleared, monkeypatch, caller
):
    store.save(cleared)
    reads = {"count": 0}

    def policy():
        reads["count"] += 1
        return Restrictions(closed=True) if reads["count"] == 6 else Restrictions()

    monkeypatch.setattr("api.mcp.restrictions", policy)
    monkeypatch.setattr("api.disclosure.restrictions", policy)
    client, _ = _app(store)
    first = caller(client, "tools/call", {"name": "get_coverage", "arguments": {}})
    assert first.status_code == 200 and first.json()["result"]["isError"] is False and reads["count"] == 4
    # The fifth read admits the second call; the sixth, after its work, finds the policy changed.
    _is_the_bounded_timeout(caller(client, "tools/call", {"name": "get_coverage", "arguments": {}}))


# --- The two size limits ---------------------------------------------------------------------------


def _anchor(store, cleared, caller, text):
    store.save(_with_text(cleared, text))
    client, _ = _app(store)
    return caller(client, "tools/call", {"name": "get_anchor", "arguments": {"anchor_id": "test-node"}})


def _answer(result):
    """The whole answer: structuredContent where the profile carries it, else the JSON in the text part."""
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


# Text whose every character is escaped on the wire: a quote and a new line take two bytes each there.
ESCAPED = '"\n'
# Two-byte letters that are not escaped.
PLAIN = "é"


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize("unit", [ESCAPED, PLAIN, "\U0001d518"], ids=["escaped", "two-byte", "astral"])
@pytest.mark.parametrize("kib", [4, 20, 28, 31, 40, 58])
def test_no_reply_leaves_over_64_kib_and_none_is_cut_short(store, cleared, caller, unit, kib):
    text = unit * (kib * 1024 // len(unit.encode()))
    reply = _anchor(store, cleared, caller, text)
    assert reply.status_code == 200 and len(reply.content) <= ENVELOPE_LIMIT, len(reply.content)
    result = reply.json()["result"]
    if result["isError"]:
        # Refused whole, by name, with nothing of the text: never a shortened passage.
        assert result["structuredContent"]["code"] == "result_too_large", result
        assert unit * 50 not in reply.text and len(reply.content) < 4096
    else:
        answer = _answer(result)
        assert answer["text"] == text  # every character, or none
        assert len(json.dumps(answer, ensure_ascii=False).encode()) <= MAX_TOOL_BYTES
        shown = result["content"][0]["text"]
        if not shown.startswith("{"):
            # Too large to carry twice: the text part is the profile's short summary, never half a passage.
            assert caller is rpc26 and len(shown.encode()) <= 2048 and unit * 3 not in shown
        else:
            assert json.loads(shown) == answer


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize(
    ("unit", "kib", "outcome"),
    [
        pytest.param(ESCAPED, 4, "whole", id="small"),
        # Under the 60 KiB payload limit, over the 64 KiB envelope once every character is escaped.
        pytest.param(ESCAPED, 40, "refused", id="escaped-40"),
        # Fits once and not twice: whole on both profiles, with a summary as the text part on 2026-07-28.
        pytest.param(PLAIN, 40, "whole", id="two-byte-40"),
        pytest.param(PLAIN, 58, "whole", id="two-byte-58"),
    ],
)
def test_the_two_limits_are_separate_and_the_outcome_is_the_same_on_both_profiles(
    store, cleared, caller, unit, kib, outcome
):
    text = unit * (kib * 1024 // len(unit.encode()))
    result = _anchor(store, cleared, caller, text).json()["result"]
    if outcome == "refused":
        assert len(text.encode()) < MAX_TOOL_BYTES < ENVELOPE_LIMIT < len(json.dumps(text).encode())
        assert result["isError"] and result["structuredContent"]["code"] == "result_too_large"
        assert result.get("resultType") == ("complete" if caller is rpc26 else None)
    else:
        assert result["isError"] is False and _answer(result)["text"] == text


@pytest.mark.parametrize("caller", PROFILES)
def test_the_tool_list_fits_the_envelope_on_every_page(store, cleared, caller):
    store.save(cleared)
    client, _ = _app(store)
    cursor, pages = None, 0
    while True:
        reply = caller(client, "tools/list", {"cursor": cursor} if cursor else None)
        assert len(reply.content) <= ENVELOPE_LIMIT, (pages, len(reply.content))
        pages, cursor = pages + 1, reply.json()["result"].get("nextCursor")
        if cursor is None:
            break
    assert len(_all_tools(client, caller)) == 14


@pytest.mark.parametrize("caller", PROFILES)
def test_the_largest_declared_currentness_call_is_answered_whole_on_both_profiles(store, cleared, caller):
    # A hundred items is the declared maximum. Its answer is inside the payload limit; written with its
    # usual spaces it is over the wire limit on 2025-06-18, and carried twice it is on 2026-07-28. Neither
    # profile refuses it and neither drops an item.
    store.save(cleared)
    client, _ = _app(store)
    items = [{"anchor_id": "test-node", "jurisdiction": "ng", "as_of": "2020-01-01"} for _ in range(100)]
    reply = caller(client, "tools/call", {"name": "check_currentness", "arguments": {"items": items}})
    result = reply.json()["result"]
    assert result["isError"] is False and len(reply.content) <= ENVELOPE_LIMIT, len(reply.content)
    assert len(_answer(result)["results"]) == 100
    if caller is rpc:
        assert len(json.loads(result["content"][0]["text"])["results"]) == 100  # still JSON, without spaces


@pytest.mark.parametrize("caller", PROFILES)
def test_an_answer_that_fits_is_sent_exactly_as_before(store, cleared, caller):
    # The fallbacks touch only what would not fit: an ordinary answer keeps its spaces and, on
    # 2026-07-28, the same JSON in its text part as in structuredContent.
    store.save(cleared)
    client, _ = _app(store)
    result = caller(client, "tools/call", {"name": "get_coverage", "arguments": {}}).json()["result"]
    shown = result["content"][0]["text"]
    assert shown == json.dumps(json.loads(shown), ensure_ascii=False) and '": ' in shown
    if caller is rpc26:
        assert json.loads(shown) == result["structuredContent"]


def test_the_payload_limit_includes_exactly_sixty_kibibytes():
    from api.mcp import TooLarge, _bounded

    empty = len(json.dumps({"text": ""}).encode())
    exact = {"text": "é" + "a" * (60 * 1024 - empty - 2)}
    assert len(json.dumps(exact, ensure_ascii=False).encode()) == MAX_TOOL_BYTES == 60 * 1024
    assert _bounded(exact) == exact
    with pytest.raises(TooLarge):
        _bounded({"text": exact["text"] + "a"})


@pytest.mark.parametrize("caller", PROFILES)
def test_the_deadline_is_checked_again_after_encoding(store, cleared, caller, monkeypatch):
    from types import SimpleNamespace

    from api import mcp

    store.save(cleared)
    real, elapsed = mcp.JSONResponse, [0]

    def encode(*args, **kwargs):
        reply = real(*args, **kwargs)
        elapsed[0] = 15
        return reply

    clock = time.monotonic
    monkeypatch.setattr(mcp, "time", SimpleNamespace(monotonic=lambda: clock() + elapsed[0]))
    monkeypatch.setattr("api.disclosure.monotonic", lambda: clock() + elapsed[0])
    monkeypatch.setattr(mcp, "JSONResponse", encode)
    client, _ = _app(store)
    _is_the_bounded_timeout(caller(client, "tools/call", {"name": "get_coverage", "arguments": {}}))
    assert elapsed[0] == 15
