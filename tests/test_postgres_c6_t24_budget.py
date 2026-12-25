"""S2 M7 step 7 (C6-T24): the connection and policy budget.

A pooled connection carries nothing from one transaction to the next (no cross-request state, whoever
borrows it next); a deadline ends the query in the database too; and in persistent mode a catalogue pool
opened without an admission budget is fixed (api.store.DEFAULT_POOL_SIZE, no overflow, 5 s), so a pool used
up fails a request within its deadline. That last was a strict xfail until step 7: SQLAlchemy's default was
5 + 10 overflow and a 30 s wait. The other C6-T24 cases are mapped to existing tests in the step 7 plan.
"""

import time

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_activation import connection_url
from test_postgres_api_v1 import api as api  # noqa: F401

from api.store import engine_for

pytestmark = pytest.mark.postgres


def test_a_pooled_connection_carries_nothing_to_the_next_borrower(pg_engine):  # noqa: F811
    """No cross-request state: the settings a request makes are its transaction's alone (SET LOCAL and
    set_config(..., true)), so the next request on the same pooled connection sees the defaults."""
    engine = engine_for(connection_url(pg_engine), pool_size=1)
    try:
        with engine.begin() as first:
            pid = first.scalar(text("SELECT pg_backend_pid()"))
            default = first.scalar(text("SHOW statement_timeout"))
            first.execute(text("SET LOCAL statement_timeout = '123ms'"))
            first.execute(text("SELECT set_config('open_alvary.lift_privacy_block', 'on', true)"))
            first.execute(text("SELECT set_config('plan_cache_mode', 'force_custom_plan', true)"))
            assert first.scalar(text("SHOW statement_timeout")) == "123ms"
        with engine.begin() as second:
            assert second.scalar(text("SELECT pg_backend_pid()")) == pid  # the same pooled connection
            assert second.scalar(text("SHOW statement_timeout")) == default
            assert second.scalar(text("SELECT current_setting('open_alvary.lift_privacy_block', true)")) in (
                None,
                "",
            )
            assert second.scalar(text("SHOW plan_cache_mode")) == "auto"
    finally:
        engine.dispose()


def test_a_request_deadline_ends_the_query_in_the_database_too(pg_engine):  # noqa: F811
    """Downstream termination: a statement_timeout set from the deadline stops the backend's work, not only
    the caller's wait, and the connection goes back to the pool idle."""
    engine = engine_for(connection_url(pg_engine), pool_size=1)
    try:
        with engine.connect() as conn:
            pid = conn.scalar(text("SELECT pg_backend_pid()"))
            conn.commit()
            started = time.monotonic()
            with pytest.raises(Exception, match="statement timeout"):
                with conn.begin():
                    conn.execute(text("SET LOCAL statement_timeout = '200ms'"))
                    conn.execute(text("SELECT pg_sleep(5)"))
            assert time.monotonic() - started < 2
        with pg_engine.connect() as watcher:
            state = watcher.scalar(text("SELECT state FROM pg_stat_activity WHERE pid = :p"), {"p": pid})
        assert state in ("idle", None)
        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()


def test_a_catalogue_pool_in_persistent_mode_fails_closed_within_a_request_deadline(pg_engine, monkeypatch):  # noqa: F811
    """Exhaustion: every connection of a catalogue pool checked out, the next request is refused within a
    request's deadline (at most 5 s, as an admission-budgeted pool is), not after 30 s or by overflowing the
    database's budget."""
    monkeypatch.setenv("ALVARY_RUNTIME_MODE", "persistent")
    engine = engine_for(connection_url(pg_engine))
    held = []
    try:
        assert engine.pool._max_overflow == 0
        assert engine.pool._timeout <= 5
        for _ in range(engine.pool.size()):
            held.append(engine.connect())
        started = time.monotonic()
        with pytest.raises(Exception, match="QueuePool limit"):
            engine.connect()
        assert time.monotonic() - started <= 5.5
    finally:
        for conn in held:
            conn.close()
        engine.dispose()


def test_a_whole_mcp_tool_call_past_its_deadline_ends_its_query_in_the_database(api, pg_engine, monkeypatch):  # noqa: F811
    """G1 (step 7 plan): downstream termination through a full MCP tool call. The caller gets the safe 503
    at the deadline; the tool's own query, still running in its worker thread, is ended by the database
    (statement_timeout from the same deadline), its connection goes back to the pool, and the next call
    is answered."""
    import threading

    from test_postgres_api_v1 import grant, key, rpc

    from api.repositories import LegacyRepository

    client, accounts, person, organisation = api
    grant(accounts, organisation)
    headers = key(accounts, person, organisation)
    real, slow = LegacyRepository.source, {"on": True, "ended": threading.Event(), "error": None}

    def slow_source(self, source_id):
        if slow["on"]:
            try:
                self.connection.execute(text("SELECT pg_sleep(20) /* g1-slow-tool */"))
            except Exception as error:  # noqa: BLE001 - the test reads it
                slow["error"] = error
                raise
            finally:
                slow["ended"].set()
        return real(self, source_id)

    monkeypatch.setattr(LegacyRepository, "source", slow_source)
    service = client.app

    async def one_second(scope, receive, send):
        if scope["type"] == "http":
            scope.setdefault("state", {})["tool_deadline"] = time.monotonic() + 1.0
        await service(scope, receive, send)

    from fastapi.testclient import TestClient

    call = rpc("tools/call", {"name": "get_source", "arguments": {"source_id": "ng-foi-act-2011"}})
    with TestClient(one_second) as tight:
        started = time.monotonic()
        answer = tight.post("/mcp", json=call, headers=headers)
        assert (
            answer.status_code == 503 and answer.json()["error"]["data"]["code"] == "temporarily_unavailable"
        )
        assert time.monotonic() - started < 2.5
        assert "result" not in answer.json()
        # The query itself ended in the database, near the deadline, not after its 20 s.
        assert slow["ended"].wait(3), "the tool's query was still running after its deadline"
        assert "statement timeout" in str(slow["error"])
        with pg_engine.connect() as watcher:
            running = watcher.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE state = 'active'"
                    " AND query LIKE '%g1-slow-tool%' AND pid <> pg_backend_pid()"
                )
            )
        assert running == 0
        slow["on"] = False
        again = tight.post("/mcp", json=call, headers=headers).json()
        assert not again["result"]["isError"]  # the pooled connection was returned and works


SEARCH_TOOLS = [
    ("search_text", {"query": "freedom of information"}),
    ("retrieve_evidence", {"query": "freedom of information"}),
    ("search_catalogue", {"query": "freedom"}),
]


@pytest.mark.parametrize(("tool", "arguments"), SEARCH_TOOLS)
def test_a_search_tool_past_its_deadline_ends_its_query_in_the_database(
    api, pg_engine, monkeypatch, tool, arguments
):  # noqa: F811
    """AG-M7S7-01: a search through api.text_index keeps the caller's tighter timeout instead of widening it
    to its own 10 s, so a slow search ends at the deadline in the database too."""
    import threading
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from test_postgres_api_v1 import grant, key, rpc

    from api import text_index

    client, accounts, person, organisation = api
    grant(accounts, organisation)
    headers = key(accounts, person, organisation)
    real, slow = (
        text_index._deadline,
        {"entered": threading.Event(), "ended": threading.Event(), "error": None},
    )

    @contextmanager
    def slow_search(conn):
        with real(conn):
            slow["entered"].set()
            try:
                conn.execute(text("SELECT pg_sleep(20) /* g1-slow-search */"))
            except Exception as error:  # noqa: BLE001 - the test reads it
                slow["error"] = error
                raise
            finally:
                slow["ended"].set()
            yield

    monkeypatch.setattr(text_index, "_deadline", slow_search)
    service = client.app

    async def one_second(scope, receive, send):
        if scope["type"] == "http":
            scope.setdefault("state", {})["tool_deadline"] = time.monotonic() + 1.0
        await service(scope, receive, send)

    with TestClient(one_second) as tight:
        answer = tight.post(
            "/mcp", json=rpc("tools/call", {"name": tool, "arguments": arguments}), headers=headers
        )
        assert slow["entered"].wait(10), f"{tool} did not reach the search"
        assert answer.status_code == 503 and "result" not in answer.json()
        assert slow["ended"].wait(3), "the search query was still running after its deadline"
        assert "statement timeout" in str(slow["error"])
        with pg_engine.connect() as watcher:
            running = watcher.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE state = 'active'"
                    " AND query LIKE '%g1-slow-search%' AND pid <> pg_backend_pid()"
                )
            )
        assert running == 0


def test_a_search_never_widens_a_timeout_already_set(pg_engine):  # noqa: F811
    from api import text_index

    with pg_engine.begin() as conn:
        conn.execute(text("SET LOCAL statement_timeout = '300ms'"))
        assert text_index._statement_ms(conn) == 300
        conn.execute(text("SET LOCAL statement_timeout = 0"))
        assert text_index._statement_ms(conn) == text_index.TIMEOUT_MS


def test_the_final_policy_read_keeps_to_what_is_left_of_the_deadline():
    """AG-M7S7-02: four seconds at most, never past the request's deadline; past it, refused."""
    from api.structure_guard import CURRENT_DEADLINE
    from rights import structure_holds

    assert structure_holds._statement_ms() == 4000
    token = CURRENT_DEADLINE.set(time.monotonic() + 0.5)
    try:
        assert 1 <= structure_holds._statement_ms() <= 500
    finally:
        CURRENT_DEADLINE.reset(token)
    token = CURRENT_DEADLINE.set(time.monotonic() - 1)
    try:
        with pytest.raises(ValueError, match="deadline"):
            structure_holds._statement_ms()
    finally:
        CURRENT_DEADLINE.reset(token)


def test_the_guards_own_policy_reads_end_at_the_request_deadline(api, pg_engine, monkeypatch, tmp_path):  # noqa: F811
    """AG-M7S7F-01: the deadline reaches the reads StructureGuard itself makes. A slow final policy read is
    ended by PostgreSQL at the deadline, not left running for the full four seconds after the 503."""
    import threading
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from test_postgres_api_v1 import grant, key, rpc

    from api.structure_guard import current_deadline
    from rights import structure_holds

    client, accounts, person, organisation = api
    grant(accounts, organisation)
    headers = key(accounts, person, organisation)
    authority = structure_holds.install(pg_engine)
    witness = tmp_path / "continuity.json"
    monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_DATABASE_URL", connection_url(pg_engine))
    monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_AUTHORITY", str(authority))
    monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_CONTINUITY_FILE", str(witness))
    structure_holds.reset_pools(clear_watermarks=True)
    structure_holds.bootstrap_continuity(pg_engine, witness)
    real, calls = structure_holds._database, []
    slow = {"ended": threading.Event(), "error": None}

    @contextmanager
    def watched(write=False):
        with real(write) as (db, state):
            calls.append((current_deadline(), db.scalar(text("SHOW statement_timeout"))))
            if len(calls) == 2:  # the final policy read
                try:
                    db.execute(text("SELECT pg_sleep(3) /* f01-slow-policy */"))
                except Exception as error:  # noqa: BLE001 - the test reads it
                    slow["error"] = error
                    raise
                finally:
                    slow["ended"].set()
            yield db, state

    monkeypatch.setattr(structure_holds, "_database", watched)
    service = client.app

    async def short(scope, receive, send):
        if scope["type"] == "http":
            scope.setdefault("state", {})["tool_deadline"] = time.monotonic() + 0.6
        await service(scope, receive, send)

    try:
        with TestClient(short) as tight:
            started = time.monotonic()
            answer = tight.post(
                "/mcp", json=rpc("tools/call", {"name": "get_coverage", "arguments": {}}), headers=headers
            )
            assert answer.status_code == 503 and "result" not in answer.json()
            assert len(calls) >= 2 and all(deadline is not None for deadline, _ in calls), calls
            assert all(timeout != "4s" for _, timeout in calls), calls
            assert slow["ended"].wait(1.5), "the policy read was still running after its deadline"
            assert time.monotonic() - started < 2.5 and "statement timeout" in str(slow["error"])
            with pg_engine.connect() as watcher:
                running = watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE state = 'active'"
                        " AND query LIKE '%f01-slow-policy%' AND pid <> pg_backend_pid()"
                    )
                )
            assert running == 0
    finally:
        structure_holds.reset_pools(clear_watermarks=True)


def test_a_deadline_already_passed_never_waits_for_a_structural_connection(monkeypatch):
    """AG-M7S7F-01 (4): refused before the pool is asked for a connection."""
    from api.structure_guard import CURRENT_DEADLINE
    from rights import structure_holds

    asked = []
    monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/none")

    class Pool:
        def begin(self):
            asked.append(1)
            raise AssertionError("the pool was asked for a connection")

    monkeypatch.setattr(structure_holds, "_pool_for", lambda url: Pool())
    token = CURRENT_DEADLINE.set(time.monotonic() - 1)
    try:
        with pytest.raises(ValueError, match="Structural authority unavailable"):
            with structure_holds._database():
                pass
    finally:
        CURRENT_DEADLINE.reset(token)
    assert asked == []


def test_a_search_past_its_deadline_is_refused_before_it_runs(pg_engine):  # noqa: F811
    """AG-M7S7F-02: with nothing left of the deadline the search does not start."""
    from api import text_index
    from api.structure_guard import CURRENT_DEADLINE

    token = CURRENT_DEADLINE.set(time.monotonic() - 1)
    try:
        with pg_engine.begin() as conn, pytest.raises(TimeoutError, match="deadline"):
            text_index._statement_ms(conn)
    finally:
        CURRENT_DEADLINE.reset(token)
