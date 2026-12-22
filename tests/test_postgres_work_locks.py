"""S2 M7 step 4 on PostgreSQL (AR20, C2-T20): work locks. Saves of different works commit at once, a save of
the same work waits, a whole-catalogue writer excludes them all, lock order is fixed, a row read and
changed since refuses the save, and the change feed stays gap-free in commit order."""

import threading
import time

import pytest
from sqlalchemy import text
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import store as store  # noqa: F401

from api.store import CATALOGUE_LOCK, WORK_LOCK, Conflict, work_lock_keys

pytestmark = pytest.mark.postgres


def holding(store, sql, params=None):  # noqa: F811
    """A transaction on its own connection holding a lock until released."""
    conn = store.engine.connect()
    trans = conn.begin()
    conn.execute(text(sql), params or {})

    def release():
        trans.rollback()
        conn.close()

    return release


def in_thread(fn):
    done, errors = threading.Event(), []

    def target():
        try:
            fn()
        except Exception as error:  # noqa: BLE001 - the test reads it
            errors.append(error)
        finally:
            done.set()

    threading.Thread(target=target, daemon=True).start()
    return done, errors


def retitled(store, work, title):  # noqa: F811
    corpus = store.load_works([work])
    source = next(s for s in corpus.sources if s.id == work)
    source.title = title
    return corpus


def revisions(store):  # noqa: F811
    from changes.record import namespace

    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        return [r for (r,) in conn.execute(text(f"SELECT publication_revision FROM {table} ORDER BY 1"))]


def test_a_bounded_save_does_not_wait_for_another_works_lock(store):  # noqa: F811
    case_law(store)
    release = holding(
        store, f"SELECT pg_advisory_xact_lock({WORK_LOCK})", {"key": f"open-alvary:work:{CITING}"}
    )
    try:
        corpus = retitled(store, CITED, "Bello v. The State, as reported")
        assert f"open-alvary:work:{CITING}" not in work_lock_keys(corpus)
        started = time.monotonic()
        store.save(corpus, bounded=True)
        assert time.monotonic() - started < 2
    finally:
        release()


def test_a_bounded_save_of_a_held_work_waits_then_commits(store):  # noqa: F811
    case_law(store)
    release = holding(store, f"SELECT pg_advisory_xact_lock({WORK_LOCK})", {"key": f"open-alvary:work:{ACT}"})
    done, errors = in_thread(lambda: store.save(retitled(store, ACT, "The Act, retitled"), bounded=True))
    try:
        assert not done.wait(1.5)  # waits on the work's lock
    finally:
        release()
    assert done.wait(10) and errors == []
    assert next(s for s in store.load().sources if s.id == ACT).title == "The Act, retitled"


def test_a_whole_catalogue_writer_and_bounded_saves_exclude_each_other(store):  # noqa: F811
    case_law(store)
    release = holding(
        store, f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})"
    )  # a bounded save in flight
    done, errors = in_thread(lambda: store.save(retitled(store, ACT, "Whole")))  # not bounded: exclusive
    try:
        assert not done.wait(1.5)
    finally:
        release()
    assert done.wait(10) and errors == []
    release = holding(store, f"SELECT pg_advisory_xact_lock({CATALOGUE_LOCK})")  # a full run in flight
    done, errors = in_thread(lambda: store.save(retitled(store, CITED, "Bounded"), bounded=True))
    try:
        assert not done.wait(1.5)
    finally:
        release()
    assert done.wait(10) and errors == []


def test_saves_locking_the_same_works_in_any_order_never_deadlock(store):  # noqa: F811
    """Each save holds both ends of the link it reads (ACT and CITING): taken sorted, never in a circle."""
    from schema.models import Amendment

    case_law(store)
    corpus = store.load()
    corpus.amendments.append(
        Amendment(id="amendment-lock", source_id=CITING, target_source_id=ACT, kind="amends",
                  effective_date="2024-01-01", evidence_url="https://example.org/l", verified=True)
    )  # fmt: skip
    store.save(corpus)
    for round_ in range(10):
        barrier = threading.Barrier(2)
        results = []

        def save(work, n, round_=round_, barrier=barrier, results=results):
            corpus = retitled(store, work, f"{work} round {round_} by {n}")
            barrier.wait(5)
            try:
                store.save(corpus, bounded=True)
                results.append("saved")
            except Conflict as conflict:
                assert "changed while this was prepared" in str(conflict)
                results.append("conflict")

        threads = [threading.Thread(target=save, args=(w, n)) for n, w in enumerate((ACT, CITING))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        # Both finish, neither by a deadlock: the second may be refused by the recheck, since it read the
        # first's work (a link end) before the first changed it. A run then starts again (publish.run).
        assert len(results) == 2 and "saved" in results, (round_, results)


def test_a_row_read_and_changed_since_refuses_the_save_though_it_does_not_write_it(store):  # noqa: F811
    """The recheck under the fence: CITED's rights are read by a save of CITING (a link end), not written."""
    from schema.models import Amendment

    case_law(store)
    corpus = store.load()
    corpus.amendments.append(
        Amendment(id="amendment-recheck", source_id=CITING, target_source_id=CITED, kind="amends",
                  effective_date="2024-01-01", evidence_url="https://example.org/r", verified=True)
    )  # fmt: skip
    store.save(corpus)
    planned = retitled(store, CITING, "Planned from what it read")
    other = store.load_works([CITED])
    next(r for r in other.rights if r.source_id == CITED).legal_note = "Changed by another writer."
    store.save(other, bounded=True)
    with pytest.raises(Conflict):
        store.save(planned, bounded=True)


def test_two_saves_creating_one_new_work_are_serialised_and_the_later_refused(store):  # noqa: F811
    """The creation fence: a work not yet stored is locked by its key; the later save finds it written."""
    case_law(store)
    base = store.load_works([ACT])
    first, second = base.model_copy(deep=True), base.model_copy(deep=True)
    first._loaded = second._loaded = dict(base._loaded)
    for corpus, title in ((first, "First"), (second, "Second")):
        new = next(s for s in corpus.sources if s.id == ACT).model_copy(
            update={"id": "ng-new-work", "title": title}
        )
        corpus.sources.append(new)
    store.save(first, bounded=True)
    with pytest.raises(Conflict):
        store.save(second, bounded=True)
    assert next(s for s in store.load().sources if s.id == "ng-new-work").title == "First"


def test_concurrent_disjoint_saves_keep_the_feed_gap_free_in_commit_order(store):  # noqa: F811
    case_law(store)
    before = revisions(store)
    barrier = threading.Barrier(3)
    errors = []

    def save(work, n):
        try:
            corpus = retitled(store, work, f"{work} concurrent {n}")
            barrier.wait(5)
            store.save(corpus, bounded=True)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=save, args=(w, n)) for n, w in enumerate((ACT, CITED, CITING))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert errors == []
    after = sorted(set(revisions(store)) - set(before))
    assert len(after) == 3 and after == list(range(after[0], after[0] + 3))  # one each, no gap


def test_a_save_interrupted_before_commit_leaves_nothing(store, monkeypatch):  # noqa: F811
    from changes import record

    case_law(store)
    before, titles = revisions(store), {s.id: s.title for s in store.load().sources}
    real = record.publish

    def then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise ConnectionError("the connection went away before commit")

    monkeypatch.setattr(record, "publish", then_fail)
    with pytest.raises(ConnectionError):
        store.save(retitled(store, ACT, "Never committed"), bounded=True)
    monkeypatch.setattr(record, "publish", real)
    assert revisions(store) == before
    assert {s.id: s.title for s in store.load().sources} == titles


def test_after_a_lost_acknowledgement_the_same_save_again_adds_nothing(store):  # noqa: F811
    case_law(store)
    store.save(retitled(store, ACT, "Committed, reply lost"), bounded=True)
    after_first = revisions(store)
    store.save(retitled(store, ACT, "Committed, reply lost"), bounded=True)  # the caller tries again
    assert revisions(store) == after_first


def test_the_lock_keys_are_sorted_and_cover_both_ends_of_every_link(store):  # noqa: F811
    from schema.models import Amendment

    case_law(store)
    corpus = store.load()
    corpus.amendments.append(
        Amendment(id="amendment-ends", source_id=CITING, target_source_id=ACT, kind="amends",
                  effective_date="2024-01-01", evidence_url="https://example.org/e", verified=True)
    )  # fmt: skip
    store.save(corpus)
    keys = work_lock_keys(store.load_works([CITING]))
    assert keys == sorted(keys) and f"open-alvary:work:{ACT}" in keys
    # A save of CITING waits for a writer holding ACT, the other end of its link.
    release = holding(store, f"SELECT pg_advisory_xact_lock({WORK_LOCK})", {"key": f"open-alvary:work:{ACT}"})
    done, errors = in_thread(
        lambda: store.save(retitled(store, CITING, "Waits for its link end"), bounded=True)
    )
    try:
        assert not done.wait(1.5)
    finally:
        release()
    assert done.wait(10) and errors == []


def test_a_whole_catalogue_save_takes_the_exclusive_lock_before_it_writes(store, monkeypatch):  # noqa: F811
    """Not only through the change log's own fence: with the log out of the way, it still waits."""
    from changes import record

    case_law(store)
    monkeypatch.setattr(record, "publish", lambda *args, **kwargs: 0)
    release = holding(store, f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})")
    done, errors = in_thread(lambda: store.save(retitled(store, ACT, "Whole, no log")))
    try:
        assert not done.wait(1.5)
    finally:
        release()
    assert done.wait(10) and errors == []
