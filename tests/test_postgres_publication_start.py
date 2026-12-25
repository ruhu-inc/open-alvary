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


def running(log):
    return sum(1 for status in statuses(log).values() if status == "running")


def test_two_starts_at_once_take_up_a_requested_run_once_and_run_one_after_the_other(log):
    """One publishing run at a time (owner, 25 December 2026; D5-1): the second start waits for the first
    run to end, then starts its own. The requested run is still taken up once."""
    store = review.Store(log.engine)
    for _ in range(5):
        asked = store.request_publication("boss@example.org")
        barrier, started, together = threading.Barrier(2), [], []

        def start(barrier=barrier, started=started, together=together):
            mine = publish.PublicationLog(log.engine)  # each run is a process of its own
            barrier.wait(5)
            run, trigger, _ = mine.start()
            together.append(running(log))
            started.append((run, trigger))
            assert mine.finish(run, "succeeded", {"scope": {"bounded": False}, "inputs": "a" * 64})

        threads = [threading.Thread(target=start) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert sorted(trigger for _, trigger in started) == ["manual", "schedule"], started
        assert [run for run, trigger in started if trigger == "manual"] == [asked]
        assert together == [1, 1]  # never two going at once
        assert set(statuses(log).values()) == {"succeeded"}


def test_a_start_that_cannot_wait_is_told_a_run_is_in_progress_and_changes_nothing(log, monkeypatch):
    store = review.Store(log.engine)
    first, _, _ = log.start()
    asked = store.request_publication("boss@example.org")
    monkeypatch.setenv("PUBLISH_RUN_WAIT_SECONDS", "0")
    other = publish.PublicationLog(log.engine)
    with pytest.raises(publish.RunInProgress, match="in progress"):
        other.start()
    assert statuses(log) == {first: "running", asked: "requested"}
    # The first run ends: the run asked for meanwhile is taken up by the next start.
    assert log.finish(first, "succeeded", {})
    run, trigger, _ = other.start()
    assert (run, trigger) == (asked, "manual")
    assert other.finish(run, "succeeded", {})


def test_a_run_whose_process_died_gives_up_the_turn_and_is_recorded_as_stopped(log):
    dead = publish.PublicationLog(log.engine)
    lost, _, _ = dead.start()
    dead._turn.close()  # the process is gone: its connection, and the turn with it
    dead._turn = None
    run, trigger, _ = log.start()  # at once: nothing waits three hours for a run that cannot end
    assert trigger == "schedule" and statuses(log) == {lost: "failed", run: "running"}
    with log.engine.connect() as db:
        assert (
            db.scalar(select(publication_run.c.error).where(publication_run.c.id == lost))
            == review.STOPPED_RUN
        )
    # Its late end, if its process were only cut off, is never written over the stop.
    assert not dead.finish(lost, "succeeded", {})
    assert log.finish(run, "succeeded", {})


def test_a_run_gives_the_turn_back_however_it_ends(log, monkeypatch):
    monkeypatch.setenv("PUBLISH_RUN_WAIT_SECONDS", "0")
    other = publish.PublicationLog(log.engine)
    for status in ("succeeded", "failed"):
        run, _, _ = log.start()
        assert log.finish(run, status, {}, None if status == "succeeded" else "It failed.")
        again, _, _ = other.start()
        assert other.finish(again, "succeeded", {})
    # publish.run gives it back even when the run never reached its end.
    run, _, _ = log.start()
    log.release()
    again, _, _ = other.start()
    assert statuses(log)[run] == "failed"  # stopped: the turn was free while it was still "running"
    assert other.finish(again, "succeeded", {})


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
