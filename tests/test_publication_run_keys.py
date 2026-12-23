"""S2 M7 step 5 (AR22): what a publishing run reconciled and the inputs it ran on are typed columns, which
the next run's plan reads, not fields of its JSON summary. An unknown scope is never a full reconciliation,
and a run the next start recorded as stopped keeps that against a late end (the stale writer)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from operations import publish
from workbench.store import PUBLISH_TIME_LIMIT, STOPPED_RUN, Store, connect, publication_run

INPUTS = "a" * 64


@pytest.fixture
def log(tmp_path):
    return publish.PublicationLog(Store(connect(f"sqlite:///{tmp_path / 'review.db'}")).engine)


def row(log, run):
    with log.engine.connect() as db:
        return db.execute(select(publication_run).where(publication_run.c.id == run)).one()


def test_a_run_ends_with_its_scope_and_inputs_as_columns(log):
    full, _, _ = log.start()
    log.finish(full, "succeeded", {"scope": {"bounded": False, "why": "x"}, "inputs": INPUTS})
    bounded, _, _ = log.start()
    log.finish(bounded, "succeeded", {"scope": {"bounded": True, "works": 2}, "inputs": INPUTS})
    assert (row(log, full).scope, row(log, full).inputs) == ("full", INPUTS)
    assert (row(log, bounded).scope, row(log, bounded).inputs) == ("bounded", INPUTS)
    status, inputs, full_at = log.last_outcome(bounded + 1)
    assert (status, inputs) == ("succeeded", INPUTS) and full_at == row(log, full).started_at.replace(
        tzinfo=UTC
    )


def test_a_run_whose_scope_is_unknown_is_never_taken_for_a_full_one(log):
    """A run that ended before the column was kept, or one whose summary says nothing of its scope."""
    run, _, _ = log.start()
    log.finish(run, "succeeded", {"inputs": INPUTS})
    old, _, _ = log.start()
    log.finish(old, "succeeded", {"scope": {"bounded": False}, "inputs": INPUTS})
    with log.engine.begin() as db:  # as a database from before the column holds it
        db.execute(update(publication_run).where(publication_run.c.id == old).values(scope=None))
    assert row(log, run).scope is None
    assert log.last_outcome(old + 1)[2] is None  # no full reconciliation: the next run is full


def test_the_summary_alone_no_longer_says_a_run_was_full(log):
    """The JSON summary is no competing writer: a summary edited to say full does not make it so."""
    run, _, _ = log.start()
    log.finish(run, "succeeded", {"scope": {"bounded": True, "works": 1}, "inputs": INPUTS})
    with log.engine.begin() as db:
        db.execute(
            update(publication_run)
            .where(publication_run.c.id == run)
            .values(summary={"scope": {"bounded": False}, "inputs": INPUTS})
        )
    assert log.last_outcome(run + 1)[2] is None


def test_a_late_end_does_not_overwrite_a_run_recorded_as_stopped(log):
    run, _, _ = log.start()
    with log.engine.begin() as db:  # it ran past the job's time limit
        db.execute(
            update(publication_run)
            .where(publication_run.c.id == run)
            .values(started_at=datetime.now(UTC) - PUBLISH_TIME_LIMIT - timedelta(minutes=1))
        )
    later, _, _ = log.start()  # records it as stopped
    assert not log.finish(run, "succeeded", {"scope": {"bounded": False}, "inputs": INPUTS})
    assert (row(log, run).status, row(log, run).error, row(log, run).scope) == ("failed", STOPPED_RUN, None)
    assert log.finish(later, "succeeded", {"scope": {"bounded": False}, "inputs": INPUTS})


@pytest.mark.parametrize(("column", "value"), [("scope", "partial"), ("inputs", "short")])
def test_the_columns_take_only_their_typed_values(log, column, value):
    run, _, _ = log.start()
    with pytest.raises(IntegrityError), log.engine.begin() as db:
        db.execute(update(publication_run).where(publication_run.c.id == run).values(**{column: value}))


def test_a_review_database_from_before_gains_the_columns_and_its_runs_read_as_unknown(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from workbench import store as workbench_store

    engine = create_engine(f"sqlite:///{tmp_path / 'before.db'}")
    with engine.begin() as db:
        db.execute(
            text("""CREATE TABLE publication_run (id INTEGER PRIMARY KEY, requested_at TIMESTAMP NOT NULL,
            "trigger" VARCHAR(20) NOT NULL, requested_by VARCHAR(320), status VARCHAR(20) NOT NULL,
            started_at TIMESTAMP, finished_at TIMESTAMP, summary JSON NOT NULL, error TEXT)""")
        )
        db.execute(
            text("""INSERT INTO publication_run (requested_at, "trigger", status, started_at, finished_at, summary)
            VALUES (:at, 'schedule', 'succeeded', :at, :at, '{"scope": {"bounded": false}}')"""),
            {"at": datetime.now(UTC)},
        )
    workbench_store._make_schema(engine)
    workbench_store._make_schema(engine)
    assert {"scope", "inputs"} <= {c["name"] for c in inspect(engine).get_columns("publication_run")}
    assert (
        publish.PublicationLog(engine).last_outcome(2)[2] is None
    )  # its full run is not trusted: full again
