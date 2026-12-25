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

from api.store import CATALOGUE_LOCK, WORK_LOCK, Conflict, lock_plan, work_lock_keys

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


def in_thread(fn, name=None):
    done, errors = threading.Event(), []

    def target():
        try:
            fn()
        except Exception as error:  # noqa: BLE001 - the test reads it
            errors.append(error)
        finally:
            done.set()

    threading.Thread(target=target, daemon=True, name=name).start()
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
        store.save(corpus, bounded=True, works=[CITED])
        assert time.monotonic() - started < 2
    finally:
        release()


def test_a_bounded_save_of_a_held_work_waits_then_commits(store):  # noqa: F811
    case_law(store)
    release = holding(store, f"SELECT pg_advisory_xact_lock({WORK_LOCK})", {"key": f"open-alvary:work:{ACT}"})
    done, errors = in_thread(
        lambda: store.save(retitled(store, ACT, "The Act, retitled"), bounded=True, works=[ACT])
    )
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
    done, errors = in_thread(
        lambda: store.save(retitled(store, CITED, "Bounded"), bounded=True, works=[CITED])
    )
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
                store.save(corpus, bounded=True, works=[work])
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
    store.save(other, bounded=True, works=[CITED])
    with pytest.raises(Conflict):
        store.save(planned, bounded=True, works=[CITING])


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
    store.save(first, bounded=True, works=[ACT])
    with pytest.raises(Conflict):
        store.save(second, bounded=True, works=[ACT])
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
            store.save(corpus, bounded=True, works=[work])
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
        store.save(retitled(store, ACT, "Never committed"), bounded=True, works=[ACT])
    monkeypatch.setattr(record, "publish", real)
    assert revisions(store) == before
    assert {s.id: s.title for s in store.load().sources} == titles


def test_after_a_lost_acknowledgement_the_same_save_again_adds_nothing(store):  # noqa: F811
    case_law(store)
    store.save(retitled(store, ACT, "Committed, reply lost"), bounded=True, works=[ACT])
    after_first = revisions(store)
    store.save(
        retitled(store, ACT, "Committed, reply lost"), bounded=True, works=[ACT]
    )  # the caller tries again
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
        lambda: store.save(retitled(store, CITING, "Waits for its link end"), bounded=True, works=[CITING])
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


def paused_in(module, name, thread, entered, go):
    """``module.name`` that, in the thread called ``thread`` only, signals ``entered`` and waits for ``go``
    after it ran (before it, for the change log's publish)."""
    real = getattr(module, name)

    def paused(*args, **kwargs):
        mine = threading.current_thread().name == thread
        if mine and name == "publish":
            entered.set()
            go.wait(15)
        result = real(*args, **kwargs)
        if mine and name != "publish":
            entered.set()
            go.wait(15)
        return result

    return paused


def test_two_bounded_saves_in_flight_of_different_works_do_not_wait_on_each_other(store, monkeypatch):  # noqa: F811
    """AG-M7S4-01: every work here shares one jurisdiction and one language. A save locks only the
    reference rows it adds or changes, so the first, in flight with its locks, does not hold the second."""
    from changes import record

    case_law(store)
    entered, go = threading.Event(), threading.Event()
    monkeypatch.setattr(record, "publish", paused_in(record, "publish", "first", entered, go))
    done, errors = in_thread(
        lambda: store.save(retitled(store, ACT, "First, in flight"), bounded=True, works=[ACT]), name="first"
    )
    try:
        assert entered.wait(10)  # holding its locks, in the change log
        started = time.monotonic()
        store.save(retitled(store, CITED, "Second, not waiting"), bounded=True, works=[CITED])
        assert time.monotonic() - started < 2
    finally:
        go.set()
    assert done.wait(15) and errors == []
    titles = {s.id: s.title for s in store.load().sources}
    assert titles[ACT] == "First, in flight" and titles[CITED] == "Second, not waiting"
    # Unchanged reference rows are not locked; one a save changes is.
    corpus = store.load_works([ACT])
    assert all(key.startswith("open-alvary:work:") for key in work_lock_keys(corpus, corpus._loaded))
    corpus.languages[0].name = "Renamed"
    keys = work_lock_keys(corpus, corpus._loaded)
    assert f"open-alvary:languages:{corpus.languages[0].id}" in keys and keys == sorted(keys)


def test_a_save_changing_a_reference_row_waits_for_a_save_in_flight_that_read_it(store, monkeypatch):  # noqa: F811
    """AG-M7S4-01: a reference row a save only read it holds shared, so a save that changes it waits."""
    from changes import record

    case_law(store)
    entered, go = threading.Event(), threading.Event()
    monkeypatch.setattr(record, "publish", paused_in(record, "publish", "first", entered, go))
    done, errors = in_thread(
        lambda: store.save(retitled(store, ACT, "Read the language"), bounded=True, works=[ACT]), name="first"
    )
    renamed = store.load_works([CITED])
    language = renamed.languages[0]
    language.name = f"{language.name}, renamed"
    plan = dict(lock_plan(renamed, renamed._loaded))
    assert plan[f"open-alvary:languages:{language.id}"] is True
    assert all(exclusive is False for key, exclusive in plan.items() if ":jurisdictions:" in key)
    try:
        assert entered.wait(10)
        waited, wait_errors = in_thread(lambda: store.save(renamed, bounded=True, works=[CITED]))
        assert not waited.wait(1.5)  # waits for the first, which read the language
    finally:
        go.set()
    assert done.wait(15) and errors == []
    assert waited.wait(15) and wait_errors == []
    assert next(x for x in store.load().languages if x.id == language.id).name == language.name


def test_bounded_saves_before_the_feed_baseline_are_exclusive_and_never_deadlock(store, monkeypatch):  # noqa: F811
    """AG-M7S4-02: before the baseline a save is a whole-catalogue write; it never takes the catalogue lock
    shared and then exclusively, which two at once would deadlock on."""
    from changes import record

    case_law(store)
    real = record.publish
    for round_ in range(3):
        with store.engine.begin() as conn:
            table = record.namespace(conn).qualified(conn, "changes", "feed_state")
            conn.execute(text(f"UPDATE {table} SET baselined = false"))
        barrier, errors = threading.Barrier(2), []

        def met(*args, barrier=barrier, **kwargs):
            try:
                barrier.wait(2)  # both in the change log at once, if their locks let them
            except threading.BrokenBarrierError:
                pass
            return real(*args, **kwargs)

        monkeypatch.setattr(record, "publish", met)

        def save(work, n, round_=round_, errors=errors):
            try:
                store.save(retitled(store, work, f"{work} {round_} {n}"), bounded=True, works=[work])
            except Exception as error:  # noqa: BLE001 - the test reads it
                errors.append(error)

        threads = [threading.Thread(target=save, args=(w, n)) for n, w in enumerate((ACT, CITED))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        assert errors == [], (round_, errors)


def test_a_confidential_withdrawal_and_a_bounded_save_of_the_same_work_never_deadlock(store, monkeypatch):  # noqa: F811
    """AG-M7S4-03: the operator's withdrawal takes the catalogue lock before it updates the rights row, so
    it waits for the bounded save in flight rather than holding the row that save is about to write."""
    from api import store as store_module
    from changes import admin

    case_law(store)
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    entered, go = threading.Event(), threading.Event()
    monkeypatch.setattr(store_module, "_recheck", paused_in(store_module, "_recheck", "save", entered, go))
    planned = store.load_works([ACT])
    next(r for r in planned.rights if r.source_id == ACT).legal_note = "Noted by a routine run."
    saved, save_errors = in_thread(lambda: store.save(planned, bounded=True, works=[ACT]), name="save")
    try:
        assert entered.wait(10)  # locks held, nothing written yet
        withdrawn, admin_errors = in_thread(lambda: admin.main(["withdraw-confidentially", "--work", ACT]))
        assert not withdrawn.wait(1.5)  # waits on the catalogue lock
    finally:
        go.set()
    assert saved.wait(20) and withdrawn.wait(20)
    assert save_errors == [] and admin_errors == []
    rights = next(r for r in store.load().rights if r.source_id == ACT)
    assert not rights.metadata_public and rights.legal_note == "Noted by a routine run."


def test_an_operators_hold_made_while_a_save_was_planned_refuses_it(store):  # noqa: F811
    """AG-M7S4-04: corpus.privacy_hold is read under the lock, not only when the run planned."""
    from changes.record import namespace

    case_law(store)
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == ACT).metadata_public = False
    store.save(corpus)
    planned = store.load_works([ACT])
    next(r for r in planned.rights if r.source_id == ACT).metadata_public = True
    with store.engine.begin() as conn:
        hold = namespace(conn).qualified(conn, "corpus", "privacy_hold")
        conn.execute(text(f"INSERT INTO {hold} (work_id) VALUES (:w)"), {"w": ACT})
    with pytest.raises(Conflict, match="held back by an operator"):
        store.save(planned, bounded=True, works=[ACT])
    assert not next(r for r in store.load().rights if r.source_id == ACT).metadata_public


def test_a_link_added_to_a_locked_work_since_it_was_read_refuses_the_save(store):  # noqa: F811
    """AG-M7S4-04: the recheck reads the works again, so a row added since (here an amendment naming the
    work) refuses the save as a changed one does."""
    from schema.models import Amendment

    case_law(store)
    planned = retitled(store, CITING, "Planned before the link")
    corpus = store.load()
    corpus.amendments.append(
        Amendment(id="amendment-added", source_id=CITED, target_source_id=CITING, kind="amends",
                  effective_date="2024-01-01", evidence_url="https://example.org/a", verified=True)
    )  # fmt: skip
    store.save(corpus)
    with pytest.raises(Conflict, match="amendments amendment-added"):
        store.save(planned, bounded=True, works=[CITING])
    assert next(s for s in store.load().sources if s.id == CITING).title != "Planned before the link"


def test_a_feed_state_change_between_the_early_read_and_the_fence_refuses_the_save(store, monkeypatch):  # noqa: F811
    """AG-M7S4-05: a bounded save compares its works before it fences the feed; if the feed's state moved
    in between (a new epoch), it writes nothing."""
    from api import text_index
    from changes import record

    case_law(store)
    real = text_index.sync

    def then_new_epoch(*args, **kwargs):
        real(*args, **kwargs)  # the last step before the fence
        with store.engine.begin() as other:
            table = record.namespace(other).qualified(other, "changes", "feed_state")
            other.execute(text(f"UPDATE {table} SET epoch = gen_random_uuid()"))

    monkeypatch.setattr(text_index, "sync", then_new_epoch)
    before = revisions(store)
    with pytest.raises(Conflict, match="feed changed state"):
        store.save(retitled(store, ACT, "Prepared in the old epoch"), bounded=True, works=[ACT])
    assert revisions(store) == before
    assert next(s for s in store.load().sources if s.id == ACT).title != "Prepared in the old epoch"
