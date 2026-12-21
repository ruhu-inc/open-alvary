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
