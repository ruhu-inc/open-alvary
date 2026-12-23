"""S2 M7 step 5 follow-up on PostgreSQL (AG-M7S5-01): a requested publishing run is taken up by one start
only, and a start never sets a run that another start took up, or that has ended since, back to running."""

import threading
from uuid import uuid4

import pytest
from postgres_support import validated_test_url
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.pool import NullPool

from operations import publish
from workbench import store as review
from workbench.store import publication_run

pytestmark = pytest.mark.postgres


@pytest.fixture
def log(monkeypatch):
    monkeypatch.delenv("ALVARY_REVIEW_PUBLISHER_DATABASE_URL", raising=False)
    url = validated_test_url()
    name = "oa_" + uuid4().hex + "_test"
    admin = create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
        conn.execute(text(f"ALTER DATABASE \"{name}\" SET lock_timeout = '5s'"))  # a wait fails, not hangs
    engine = review.connect(url.set(database=name).render_as_string(hide_password=False))
    try:
        review.Store(engine).add_operator("boss@example.org", "Boss", {"admin"})
        yield publish.PublicationLog(engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def statuses(log):
    with log.engine.connect() as db:
        return dict(db.execute(select(publication_run.c.id, publication_run.c.status)).all())


def test_two_starts_at_once_take_up_a_requested_run_once(log):
    store = review.Store(log.engine)
    for _ in range(10):
        asked = store.request_publication("boss@example.org")
        barrier, started = threading.Barrier(2), []

        def start(barrier=barrier, started=started):
            barrier.wait(5)
            started.append(log.start())

        threads = [threading.Thread(target=start) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        assert sorted(trigger for _, trigger, _ in started) == ["manual", "schedule"], started
        assert [run for run, trigger, _ in started if trigger == "manual"] == [asked]
        for run, _, _ in started:
            assert log.finish(run, "succeeded", {"scope": {"bounded": False}, "inputs": "a" * 64})
        assert set(statuses(log).values()) == {"succeeded"}


def test_a_start_skips_a_run_another_start_is_taking_up_and_never_writes_over_its_end(log):
    """The race Antigravity reproduced: another start holds the requested run (here, an open transaction
    with its row locked), takes it up and ends it. This start neither waits for it nor writes over it: it
    starts a scheduled run, and the other run keeps the end it was given."""
    import time

    store = review.Store(log.engine)
    asked = store.request_publication("boss@example.org")
    with log.engine.connect() as other:
        held = other.begin()
        other.execute(select(publication_run).where(publication_run.c.id == asked).with_for_update())
        began = time.monotonic()
        run, trigger, _ = log.start()
        assert time.monotonic() - began < 2  # skipped, not waited for
        assert trigger == "schedule" and run != asked
        other.execute(update(publication_run).where(publication_run.c.id == asked).values(status="succeeded"))
        held.commit()
    assert statuses(log)[asked] == "succeeded" and statuses(log)[run] == "running"
