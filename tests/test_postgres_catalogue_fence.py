"""S2 M7 step 4 on PostgreSQL (AG-M7S4-03): every writer of the catalogue or the change log outside a
bounded Store.save takes the whole-catalogue lock exclusively before it writes or locks any row. A bounded
save holds that lock shared and then takes row locks; a writer that held a row and then waited on the
catalogue lock would wait on it in a circle. Each test holds the lock shared, as a bounded save in flight
does, and checks the writer waits on it holding no row it wrote or locked."""

import pytest
from sqlalchemy import text
from test_citations import ACT, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import publish as publish_citations
from test_postgres_citations import to_act
from test_postgres_events import UNITS as EVENT_UNITS
from test_postgres_events import an_event
from test_postgres_events import publish as publish_events
from test_postgres_legal_changes import UNITS as CHANGE_UNITS
from test_postgres_legal_changes import head
from test_postgres_legal_changes import publish as publish_changes
from test_postgres_memberships import FIXTURE, SUSPENSIONS, write
from test_postgres_unapplied_changes import store as store  # noqa: F401
from test_postgres_work_locks import holding, in_thread
from test_v1_text import publish_act

from api.store import CATALOGUE_LOCK, seed

pytestmark = pytest.mark.postgres


def waits_before_writing(store, run):  # noqa: F811
    """``run`` waits on the catalogue lock, held shared, without a row written or locked; then commits."""
    release = holding(store, f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})")
    done, errors = in_thread(run)
    try:
        assert not done.wait(1.5), errors  # waits on the lock
        with store.engine.connect() as conn:
            waiting = conn.scalars(
                text(
                    "SELECT pid FROM pg_stat_activity WHERE wait_event = 'advisory'"
                    " AND datname = current_database() AND pid <> pg_backend_pid()"
                )
            ).all()
            assert len(waiting) == 1
            held = conn.scalars(
                text(
                    "SELECT relation::regclass::text FROM pg_locks WHERE pid = :pid AND granted"
                    " AND locktype = 'relation' AND mode IN ('RowExclusiveLock', 'RowShareLock')"
                ),
                {"pid": waiting[0]},
            ).all()
        # The legacy-authority row every writer reads FOR SHARE before the fence (check_legacy_authority),
        # Store.save included: shared by all of them, it orders nothing against the catalogue lock.
        held = [r for r in held if not r.startswith("identity_migration_state")]
        assert held == []  # nothing written or locked FOR UPDATE before the fence
    finally:
        release()
    assert done.wait(30) and errors == []


@pytest.mark.parametrize("command", ["withdraw-confidentially", "lift-privacy-block"])
def test_the_operators_commands_fence_the_catalogue_first(store, monkeypatch, command):  # noqa: F811
    from changes import admin

    case_law(store)
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    if command == "lift-privacy-block":
        assert admin.main(["withdraw-confidentially", "--work", ACT]) == 0
    waits_before_writing(store, lambda: admin.main([command, "--work", ACT]))


def test_publishing_citations_fences_the_catalogue_first(store):  # noqa: F811
    case_law(store)
    waits_before_writing(store, lambda: publish_citations(store, to_act()))


def test_publishing_events_fences_the_catalogue_first(store):  # noqa: F811
    from datetime import date

    publish_act(store, EVENT_UNITS, effective_from=date(2023, 6, 12))
    waits_before_writing(store, lambda: publish_events(store, an_event("commenced", "2023-06-12")))


def test_publishing_legal_changes_fences_the_catalogue_first(store, monkeypatch):  # noqa: F811
    """Its own write of corpus.legal_change, with the events it then publishes (fenced on their own, above)
    left out."""
    from datetime import date

    from operations import events

    publish_act(store, CHANGE_UNITS, effective_from=date(2023, 6, 12))
    monkeypatch.setattr(events, "publish", lambda *args, **kwargs: {"events_added": 0, "unchanged": 0})
    waits_before_writing(store, lambda: publish_changes(store, dict([head("substituted")])))


def test_publishing_memberships_fences_the_catalogue_first(store, tmp_path):  # noqa: F811
    from operations import memberships

    seed(store)
    register = write(tmp_path / "memberships.json", FIXTURE, SUSPENSIONS)
    waits_before_writing(store, lambda: memberships.publish(store.engine, register))


def test_building_the_section_index_fences_the_catalogue_first(store):  # noqa: F811
    """AG-M7S4F-01: text_index.ensure, which the change and retrieval workers run, rebuilds beside the
    catalogue; it takes the catalogue lock before any row lock."""
    from api import text_index
    from changes.record import namespace

    case_law(store)
    with store.engine.begin() as conn:
        state = namespace(conn).qualified(conn, "changes", "text_index_state")
        conn.execute(text(f"UPDATE {state} SET built = false"))

    def build():
        with store.engine.begin() as conn:
            assert text_index.ensure(conn)

    waits_before_writing(store, build)


def test_withholding_a_withdrawal_fences_the_catalogue_first_whoever_calls_it(store):  # noqa: F811
    """AG-M7S4F-03: changes.record.withhold fences itself, not only through changes.admin."""
    from changes.record import withhold

    case_law(store)

    def call():
        with store.engine.begin() as conn:
            withhold(conn, ACT)

    waits_before_writing(store, call)


def test_a_late_fence_publish_on_an_unbaselined_feed_refuses_and_never_waits_for_the_exclusive_lock(store):  # noqa: F811
    """AG-M7S4F-02: changes.record.publish itself, not only through Store.save, never upgrades the catalogue
    lock a bounded save holds shared: it refuses at once."""
    import time

    from api.store import Conflict
    from changes import record

    case_law(store)
    with store.engine.begin() as conn:
        table = record.namespace(conn).qualified(conn, "changes", "feed_state")
        conn.execute(text(f"UPDATE {table} SET baselined = false"))
    release = holding(store, f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})")  # another bounded save
    try:
        began = time.monotonic()
        with pytest.raises(Conflict, match="no baseline"), store.engine.begin() as conn:
            conn.execute(
                text("SET LOCAL lock_timeout = '3s'")
            )  # a wait for the exclusive lock fails, not hangs
            conn.execute(text(f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})"))  # as Store.save does
            record.publish(conn, [ACT], late_fence=True)
        assert time.monotonic() - began < 1.5
    finally:
        release()
