"""The series register's tables in the public database (migration 0087, M11b-02 stage 1).

Nothing writes these tables yet. What is proved here is what must hold before anything does: a route is
written with its change and never afterwards, never edited, and goes only with its change; the start of
recording never moves and a denial is never taken back; the revision goes back only before first use;
and reading by series walks its index in feed order, at a size near the real one, without losing or
repeating a change.

Scale limits, written down before any measurement (design draft 3, section 6). At 2,000,000 changes and
55,000 records, a page of 2,000 positions must run in at most 150 ms for one common series, 50 ms for
the whole of a rare one, and 600 ms for twenty series at once, read no table from end to end, and touch
at most 30,000 buffers. The suite runs the same test at 200,000 changes; SERIES_SCALE_EVENTS sets the
size for a full run.
"""

import json
import os
import re

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine

from changes import series
from changes.record import DISCLOSED_REASONS, namespace

pytestmark = pytest.mark.postgres

BUDGET = 2000
START = (0, "00000000-0000-0000-0000-000000000000", 0)
# An appearance ID made from a number, in the form the tables require.
OCC = (
    "'occ_' || substr(md5(CAST({n} AS text)), 1, 8) || '-' || substr(md5(CAST({n} AS text)), 9, 4) || '-4'"
    " || substr(md5(CAST({n} AS text)), 14, 3) || '-a' || substr(md5(CAST({n} AS text)), 18, 3) || '-'"
    " || substr(md5(CAST({n} AS text)), 21, 12)"
)


def t(conn, name, schema="changes"):
    return namespace(conn).qualified(conn, schema, name)


def event(conn, revision, work="ng-work-1", kind="metadata_corrected", version="v1", old=False):
    """One made-up change at a publication revision; its ID."""
    return conn.scalar(
        text(
            f"INSERT INTO {t(conn, 'change_event')} (event_id, event_revision, event_type, logical_event_key,"
            " reviewed_revision, publication_revision, feed_epoch, jurisdiction_id, work_id, version_id,"
            " payload, payload_hash, committed_at) SELECT gen_random_uuid(), 1, :kind,"
            f" 'made-up-' || gen_random_uuid(), 1, :rev, (SELECT epoch FROM {t(conn, 'feed_state')}), 'ng',"
            " :work, :version, '{}'::jsonb, repeat('0', 64),"
            " statement_timestamp() - CASE WHEN :old THEN interval '500 days' ELSE interval '0' END"
            " RETURNING event_id"
        ),
        {"kind": kind, "rev": revision, "work": work, "version": version, "old": old},
    )


def route(conn, event_id, series_id, revision, role="current", occurrence=1):
    conn.execute(
        text(
            f"INSERT INTO {t(conn, 'change_event_series')} (event_id, event_revision, series_id, role,"
            " publication_revision) VALUES (:e, 1, :s, :role, :rev)"
        ),
        {"e": event_id, "s": series_id, "role": role, "rev": revision},
    )
    if occurrence is not None:
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'change_event_series_support')} (event_id, event_revision, series_id,"
                f" occurrence_id, occurrence_revision) VALUES (:e, 1, :s, {OCC.format(n=':n')}, 1)"
            ),
            {"e": event_id, "s": series_id, "n": occurrence},
        )


def refused(conn, statement, params=None, match="append_only"):
    with pytest.raises(DBAPIError, match=match), conn.begin_nested():
        conn.execute(text(statement), params or {})


def test_a_route_is_written_with_its_change_and_never_afterwards_or_edited(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        routes = t(conn, "change_event_series")
        first = event(conn, 10)
        route(conn, first, "ng-official-gazette", 10)
        route(conn, first, "ng-law-reports", 10, role="left", occurrence=2)
        # A route carries its change's own position.
        with pytest.raises(DBAPIError, match="route_position"), conn.begin_nested():
            route(conn, event(conn, 10), "ng-official-gazette", 9, occurrence=None)
        with pytest.raises(DBAPIError), conn.begin_nested():
            conn.execute(
                text(
                    f"INSERT INTO {routes} VALUES (gen_random_uuid(), 1, 'ng-official-gazette', 'current', 10)"
                )
            )
        # Once a later publication has recorded a change, an earlier one gains no route.
        second = event(conn, 11)
        earlier = event(conn, 10)
        with pytest.raises(DBAPIError, match="route_late"), conn.begin_nested():
            route(conn, earlier, "ng-official-gazette", 10, occurrence=None)
        route(conn, second, "ng-official-gazette", 11, occurrence=3)
    # Nor does the newest change, once the transaction that wrote it is over: a reader may have read
    # that position already (W12). The same holds for what a route rests on.
    with pg_engine.begin() as conn:
        with pytest.raises(DBAPIError, match="route_late"), conn.begin_nested():
            route(conn, second, "ng-law-reports", 11, occurrence=None)
        with pytest.raises(DBAPIError, match="route_late"), conn.begin_nested():
            conn.execute(
                text(
                    f"INSERT INTO {t(conn, 'change_event_series_support')} (event_id, event_revision, series_id,"
                    f" occurrence_id, occurrence_revision) VALUES (:e, 1, 'ng-official-gazette', {OCC.format(n=77)}, 1)"
                ),
                {"e": second},
            )
    with pg_engine.begin() as conn:
        routes = t(conn, "change_event_series")
        for statement in (
            f"UPDATE {routes} SET role = 'left'",
            f"DELETE FROM {routes}",
            f"UPDATE {t(conn, 'change_event_series_support')} SET caused = true",
            f"DELETE FROM {t(conn, 'change_event_series_support')}",
        ):
            refused(conn, statement)
        refused(
            conn, f"INSERT INTO {routes} VALUES (:e, 1, 'Not An ID', 'current', 11)", {"e": second}, "check"
        )
        refused(
            conn, f"INSERT INTO {routes} VALUES (:e, 1, 'ng-other', 'former', 11)", {"e": second}, "check"
        )
        assert conn.scalar(text(f"SELECT count(*) FROM {routes}")) == 3


def test_a_second_writer_at_the_same_position_cannot_amend_the_first_writers_routes(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        first = event(conn, 10)
        route(conn, first, "ng-official-gazette", 10)
    with pg_engine.begin() as conn:
        # A savepoint can own the event or the route. Both belong to this transaction.
        with conn.begin_nested():
            second = event(conn, 10)
        with conn.begin_nested():
            route(conn, second, "ng-law-reports", 10)
        with pytest.raises(DBAPIError, match="route_late"), conn.begin_nested():
            route(conn, first, "ng-law-reports", 10, occurrence=None)
        with pytest.raises(DBAPIError, match="route_late"), conn.begin_nested():
            conn.execute(
                text(
                    f"INSERT INTO {t(conn, 'change_event_series_support')} (event_id, event_revision, series_id,"
                    f" occurrence_id, occurrence_revision) VALUES (:e, 1, 'ng-official-gazette', {OCC.format(n=99)}, 1)"
                ),
                {"e": first},
            )


def test_a_route_goes_only_when_the_purge_removes_its_change(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        old = event(conn, 10, old=True)
        route(conn, old, "ng-official-gazette", 10)
        kept = event(conn, 11)
        route(conn, kept, "ng-official-gazette", 11, occurrence=2)
        purge = namespace(conn).qualified(conn, "changes", "purge_change_log")
        assert conn.scalar(text(f"SELECT {purge}(400)")) == 1
        left = conn.execute(text(f"SELECT event_id FROM {t(conn, 'change_event_series')}")).scalars().all()
        assert left == [kept]
        support = t(conn, "change_event_series_support")
        assert conn.scalar(text(f"SELECT count(*) FROM {support}")) == 1
        refused(conn, f"DELETE FROM {t(conn, 'change_event_series')}")


def test_the_start_of_recording_never_moves_and_a_denial_is_never_taken_back(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        window, denial = t(conn, "series_window"), t(conn, "series_denial")
        add = f"INSERT INTO {window} (kind, from_revision, from_at) VALUES (:k, :r, statement_timestamp())"
        conn.execute(text(add), {"k": "start", "r": 40})
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text(add), {"k": "start", "r": 41})
        refused(conn, f"UPDATE {window} SET from_revision = 1 WHERE kind = 'start'")
        refused(conn, f"DELETE FROM {window}")
        # A gap is opened, closed once, and then stays as it is; one is open at a time.
        conn.execute(text(add), {"k": "recording_gap", "r": 50})
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text(add), {"k": "recording_gap", "r": 51})
        close = f"UPDATE {window} SET to_revision = :to, to_at = statement_timestamp() WHERE kind = 'recording_gap'"
        refused(conn, f"UPDATE {window} SET from_revision = 49 WHERE kind = 'recording_gap'")
        refused(
            conn,
            f"UPDATE {window} SET reason = 'different', to_revision = 60,"
            " to_at = statement_timestamp() WHERE kind = 'recording_gap'",
        )
        conn.execute(text(close), {"to": 60})
        refused(conn, close, {"to": 70})
        conn.execute(text(add), {"k": "recording_gap", "r": 80})
        assert conn.scalar(text(f"SELECT from_revision FROM {window} WHERE kind = 'start'")) == 40

        conn.execute(
            text(f"INSERT INTO {denial} (work_id, through_revision, reason) VALUES ('ng-work-1', 60, 'held')")
        )
        refused(conn, f"UPDATE {denial} SET through_revision = 0")
        refused(conn, f"DELETE FROM {denial}")


def test_the_catalogue_keeps_one_current_name_a_language_and_one_tie_a_record(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        one, names, held = (
            t(conn, n, "corpus") for n in ("source_series", "source_series_name", "source_publication")
        )
        add = (
            f"INSERT INTO {one} (series_id, published_revision, jurisdiction_id, kind, lifecycle, languages,"
            " duplicate_of, listed) VALUES (:id, 1, 'ng', 'gazette', 'active', ARRAY['en'], :dup, :listed)"
        )
        conn.execute(text(add), {"id": "ng-made-up-gazette", "dup": None, "listed": True})
        conn.execute(text(add), {"id": "ng-made-up-twice", "dup": "ng-made-up-gazette", "listed": False})
        for bad in (
            {"id": "ng-listed-duplicate", "dup": "ng-made-up-gazette", "listed": True},
            {"id": "ng-itself", "dup": "ng-itself", "listed": False},
            {"id": "Made Up", "dup": None, "listed": True},
            {"id": "ng-orphan", "dup": "ng-nowhere", "listed": False},
        ):
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.execute(text(add), bad)
        name = f"INSERT INTO {names} (series_id, position, language, name, role) VALUES ('ng-made-up-gazette', :p, :l, :n, :r)"
        conn.execute(text(name), {"p": 1, "l": "en", "n": "Made-up Gazette", "r": "current"})
        conn.execute(text(name), {"p": 2, "l": "en", "n": "Made-up Gazette of Old", "r": "former"})
        conn.execute(text(name), {"p": 3, "l": "fr", "n": "Journal inventé", "r": "current"})
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text(name), {"p": 4, "l": "en", "n": "A Second Current Name", "r": "current"})
        appear = (
            f"INSERT INTO {held} (occurrence_id, published_revision, work_id, origin_work_id, series_id, tied,"
            f" facts, facts_hash) VALUES ({OCC.format(n=':n')}, 1, :w, :w, 'ng-made-up-gazette', :tied,"
            " '{}'::jsonb, repeat('0', 64))"
        )
        conn.execute(text(appear), {"n": 1, "w": "ng-work-1", "tied": True})
        conn.execute(text(appear), {"n": 2, "w": "ng-work-1", "tied": False})
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text(appear), {"n": 3, "w": "ng-work-1", "tied": True})
        # A series row is kept for good: an appearance still points at it.
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text(f"DELETE FROM {one} WHERE series_id = 'ng-made-up-gazette'"))


def test_the_revision_goes_back_and_forth_while_empty_and_not_after_first_use(pg_engine):
    migrate(pg_engine)
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0086")
        assert conn.scalar(text("SELECT to_regclass(:t)"), {"t": t(conn, "change_event_series")}) is None
        gone = conn.scalar(
            text("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                 " WHERE n.nspname = :s AND p.proname LIKE 'series_%'"),
            {"s": namespace(conn).schema("changes")},
        )  # fmt: skip
        assert gone == 0
        command.upgrade(config, "head")
    uses = {
        "series_window": "(kind, from_revision, from_at) VALUES ('start', 1, statement_timestamp())",
        "series_hold": "(work_id, reason, since_revision) VALUES ('ng-work-1', 'privacy_hold', 1)",
        "series_denial": "(work_id, through_revision, reason) VALUES ('ng-work-1', 1, 'held')",
        "publication_state": "(work_id, public_before_start, set_hash) VALUES ('ng-work-1', true, repeat('0', 64))",
    }
    for table, values in uses.items():
        with pg_engine.connect() as conn:
            conn.execute(text(f"INSERT INTO {t(conn, table)} {values}"))
            config.attributes["connection"] = conn
            with pytest.raises(RuntimeError, match="in use"):
                command.downgrade(config, "0086")
            conn.rollback()
    with pg_engine.connect() as conn:
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'source_series', 'corpus')} (series_id, published_revision,"
                " jurisdiction_id, kind, lifecycle, languages, listed) VALUES ('ng-made-up-gazette', 1, 'ng',"
                " 'gazette', 'active', ARRAY['en'], false)"
            )
        )
        config.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="in use"):
            command.downgrade(config, "0086")
        conn.rollback()


def read_all(conn, wanted, high, budget=BUDGET):
    """Every position page() gives for the series, page after page; and the rows."""
    position, rows = START, []
    while True:
        got = series.page(conn, wanted, position, high, budget)
        rows += got
        if len(got) < budget:
            return rows
        position = (got[-1]["publication_revision"], got[-1]["event_id"], got[-1]["event_revision"])


def test_reading_by_series_gives_each_change_once_with_the_notices_and_says_what_may_be_told(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        gazette, reports = "ng-official-gazette", "ng-law-reports"
        both = event(conn, 10, "ng-work-1")
        route(conn, both, gazette, 10, occurrence=1)
        route(conn, both, reports, 10, occurrence=2)
        other = event(conn, 10, "ng-work-2")
        route(conn, other, "ng-other-series", 10, occurrence=3)
        unrouted = event(conn, 10, "ng-work-3")
        notice = event(conn, 11, "ng-work-4", kind="withdrawal", version=None)
        moved = event(conn, 12, "ng-work-5")
        route(conn, moved, gazette, 12, role="left", occurrence=4)
        held = event(conn, 13, "ng-work-6")
        route(conn, held, gazette, 13, occurrence=5)
        two = event(conn, 14, "ng-work-7")  # in the gazette by two appearances, one later denied
        route(conn, two, gazette, 14, occurrence=6)
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'change_event_series_support')} (event_id, event_revision, series_id,"
                f" occurrence_id, occurrence_revision) VALUES (:e, 1, :s, {OCC.format(n=7)}, 1)"
            ),
            {"e": two, "s": gazette},
        )
        one = event(conn, 15, "ng-work-8")  # in the gazette by one appearance, later denied
        route(conn, one, gazette, 15, occurrence=8)
        after = event(conn, 16, "ng-work-9")  # held once, up to revision 15: this later route stands
        route(conn, after, gazette, 16, occurrence=9)
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'series_hold')} (work_id, reason, since_revision) VALUES ('ng-work-6', 'names_withheld', 13)"
            )
        )
        denial = (
            f"INSERT INTO {t(conn, 'series_denial')} (work_id, occurrence_id, occurrence_revision,"
            " through_revision, reason) VALUES "
        )
        # Denied by the appearance, under whichever ID the record has now: ng-work-7 was merged into
        # another record since its change was recorded (KW-SR-02).
        conn.execute(text(denial + f"('ng-work-70', {OCC.format(n=6)}, 2, 20, 'confidential_withdrawal')"))
        # Through revision 15, and the change is at 15: the last change covered is denied too (M15).
        conn.execute(text(denial + f"('ng-work-8', {OCC.format(n=8)}, 2, 15, 'confidential_withdrawal')"))
        conn.execute(text(denial + "('ng-work-9', NULL, NULL, 15, 'held')"))

        rows = read_all(conn, [gazette, reports], 100, budget=3)
        told = {r["event_id"]: (r["series_notice"], r["series_honoured"]) for r in rows}
        assert [r["event_id"] for r in rows] == sorted(
            told,
            key=lambda e: next(
                (r["publication_revision"], str(r["event_id"])) for r in rows if r["event_id"] == e
            ),
        )
        # A route that may no longer be told is not a position of the page at all: how many there are
        # is not to be read off where a page ends (W09).
        assert len(rows) == len(told) == 5 and other not in told and unrouted not in told
        assert told[both] == (False, True) and told[moved] == (False, True)
        assert told[notice] == (True, False)
        assert held not in told, "a record held back now"
        assert told[two] == (False, True), "one of two appearances still stands"
        assert one not in told, "its only appearance was withdrawn in confidence"
        assert told[after] == (False, True), "a denial reaches only up to its revision"
        # Up to a frozen revision, and from a position on.
        assert {r["event_id"] for r in read_all(conn, [gazette], 12)} == {both, notice, moved}
        assert [r["event_id"] for r in series.page(conn, [reports], (10, both, 1), 100, 10)] == [notice]
        assert [r["event_id"] for r in read_all(conn, ["ng-no-such-series"], 100)] == [notice]


@pytest.mark.parametrize("hidden", [0, 1, 19])
def test_a_page_by_series_is_the_same_however_many_routes_may_no_longer_be_told(pg_engine, hidden):
    """W09: the routes of a record held back are left out before the page is cut. With none, one or
    many of them between two changes that are told, the pages and where they end are the same."""
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        first = event(conn, 20, "ng-work-1")
        route(conn, first, "ng-official-gazette", 20, occurrence=1)
        for n in range(hidden):
            untold = event(conn, 21 + n, "ng-work-2")
            route(conn, untold, "ng-official-gazette", 21 + n, occurrence=2)
        last = event(conn, 40, "ng-work-1")
        route(conn, last, "ng-official-gazette", 40, occurrence=1)
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'series_hold')} (work_id, reason, since_revision)"
                " VALUES ('ng-work-2', 'privacy_hold', 1)"
            )
        )
        page = series.page(conn, ["ng-official-gazette"], START, 100, 2)
        assert [(r["publication_revision"], r["series_honoured"]) for r in page] == [(20, True), (40, True)]
        assert series.page(conn, ["ng-official-gazette"], (40, last, 1), 100, 2) == []
        assert [r["event_id"] for r in series.page(conn, ["ng-official-gazette"], START, 100, 1)] == [first]


def plan_of(conn, wanted, position=START, high=10**12):
    params = series.page_params(wanted, position, high, BUDGET)
    lines = conn.execute(
        text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + series.page_sql(series.tables(conn))),
        params,
    ).scalar()
    plan = lines[0] if isinstance(lines, list) else json.loads(lines)[0]
    flat = json.dumps(plan)
    top = plan["Plan"]
    buffers = top.get("Shared Hit Blocks", 0) + top.get("Shared Read Blocks", 0)
    return plan["Execution Time"], buffers, flat


def test_reading_by_series_walks_its_index_at_scale_and_loses_or_repeats_nothing(pg_engine):
    migrate(pg_engine)
    size = int(os.environ.get("SERIES_SCALE_EVENTS", "200000"))
    full = size >= 2_000_000
    with pg_engine.begin() as conn:
        events, routes, support = (
            t(conn, n) for n in ("change_event", "change_event_series", "change_event_series_support")
        )
        # Made-up rows, each change at a revision of its own, so the guard for real writes is set aside
        # for the load and put back.
        conn.execute(text(f"ALTER TABLE {routes} DISABLE TRIGGER change_event_series_with_change"))
        conn.execute(text(f"ALTER TABLE {support} DISABLE TRIGGER change_event_series_support_with_change"))
        conn.execute(
            text(
                f"INSERT INTO {events} (event_id, event_revision, event_type, logical_event_key,"
                " reviewed_revision, publication_revision, feed_epoch, jurisdiction_id, work_id, version_id,"
                " payload, payload_hash) SELECT md5('e' || n)::uuid, 1,"
                " CASE WHEN n % 500 = 0 THEN 'withdrawal' ELSE 'metadata_corrected' END, 'k' || n, 1, 1000 + n,"
                f" (SELECT epoch FROM {t(conn, 'feed_state')}), 'ng', 'ng-work-' || (n % 55000),"
                " CASE WHEN n % 500 = 0 THEN NULL ELSE 'v1' END, '{}'::jsonb, repeat('0', 64)"
                " FROM generate_series(1, :size) n"
            ),
            {"size": size},
        )
        # Every change is in one of 400 series; a third are also in a very common one, so many changes
        # are routed twice; a rare series has forty changes in all; one series is only ever left.
        conn.execute(
            text(
                f"INSERT INTO {routes} (event_id, event_revision, series_id, role, publication_revision)"
                " SELECT md5('e' || n)::uuid, 1, s, role, 1000 + n FROM generate_series(1, :size) n"
                " CROSS JOIN LATERAL (VALUES ('ng-s-' || (n % 400), 'current', true),"
                " ('ng-common', 'current', n % 3 = 0), ('ng-rare', 'current', n % (:size / 40) = 0),"
                " ('ng-left', 'left', n % 1000 = 0)) AS r(s, role, wanted) WHERE wanted AND n % 500 <> 0"
            ),
            {"size": size},
        )
        conn.execute(
            text(
                f"INSERT INTO {support} (event_id, event_revision, series_id, occurrence_id, occurrence_revision)"
                f" SELECT event_id, 1, series_id, {OCC.format(n='(publication_revision % 60000)')}, 1 FROM {routes}"
            )
        )
        conn.execute(text(f"ALTER TABLE {routes} ENABLE TRIGGER change_event_series_with_change"))
        conn.execute(text(f"ALTER TABLE {support} ENABLE TRIGGER change_event_series_support_with_change"))
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'series_denial')} (work_id, through_revision, reason)"
                " SELECT 'ng-work-' || n, 5000, 'held' FROM generate_series(1, 2000) n"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO {t(conn, 'series_hold')} (work_id, reason, since_revision)"
                " SELECT 'ng-work-' || n, 'privacy_hold', 1 FROM generate_series(50000, 50500) n"
            )
        )
        loaded = (events, routes, support, t(conn, "series_denial"), t(conn, "series_hold"))
    # As the tables are kept in use: vacuumed, so that an index says by itself which rows are there.
    with pg_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for table in loaded:
            conn.execute(text(f"VACUUM (ANALYZE, PARALLEL 0) {table}"))
    with pg_engine.begin() as conn:
        twenty = [f"ng-s-{n}" for n in range(20)]
        cases = {
            "one common series": (["ng-common"], START, 150),
            "one common series, deep in the log": (["ng-common"], (1000 + size * 9 // 10, START[1], 0), 150),
            "one of the 400": (["ng-s-7"], START, 150),
            "a rare series": (["ng-rare"], START, 50),
            "a series only ever left": (["ng-left"], START, 150),
            "twenty series": (twenty, START, 600),
            "overlapping series": (["ng-common", "ng-s-0", "ng-s-3"], START, 600),
            "no such series": (["ng-none"], START, 50),
            "past the end": (["ng-common"], (1000 + size + 1, START[1], 0), 50),
        }
        measured = {}
        for name, (wanted, position, limit) in cases.items():
            plan_of(conn, wanted, position)  # warm
            took, buffers, flat = plan_of(conn, wanted, position)
            measured[name] = (round(took, 1), buffers)
            # The log and its routes are never read from end to end; a small table (the holds) may be.
            whole = re.findall(r'"Node Type": "Seq Scan".*?"Relation Name": "(\w+)"', flat)
            assert not {"change_event", "change_event_series", "change_event_series_support"} & set(whole), (
                name,
                whole,
            )
            assert "change_event_series_position" in flat or name == "past the end", name
            assert "change_event_notice" in flat, name
            if full:
                assert took <= limit and buffers <= 30000, (name, took, buffers)
        print("\nseries scale", size, json.dumps(measured))

        # Paging through, against the same set worked out the plain way.
        for wanted in (["ng-rare"], ["ng-left"], ["ng-common", "ng-s-0", "ng-s-3"]):
            high = 1000 + min(size, 60000)
            expected = conn.execute(
                text(
                    f"SELECT {series.POSITION} FROM {events} e WHERE e.publication_revision <= :h AND"
                    f" (({series.NOTICE}) OR {series.honoured(series.tables(conn))})"
                    f" ORDER BY {series.POSITION}"
                ),
                {"h": high, "series": wanted, "disclosed": list(DISCLOSED_REASONS)},
            ).all()
            got = [
                (r["publication_revision"], r["event_id"], r["event_revision"])
                for r in read_all(conn, wanted, high)
            ]
            assert got == [tuple(row) for row in expected] and len(set(got)) == len(got), wanted
            assert len(got) > 100


def test_the_review_tables_hold_the_same_rules_on_postgresql(pg_engine):
    from test_series_review_tables import TABLES, check

    from workbench import store

    store.metadata.create_all(pg_engine, tables=list(TABLES))
    check(pg_engine)


def test_the_workbench_rules_for_series_and_appearances_hold_on_postgresql(pg_engine):
    """The same flow the SQLite tests run through the routes, here on PostgreSQL with its lock and its
    partial index: propose and check a series, tie a record to it, and the refusals between."""
    from workbench import series as register
    from workbench import store as review

    review.metadata.create_all(pg_engine)
    store = review.Store(pg_engine)
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    reviewer = {"email": "reviewer@example.org", "operator": {"roles": ["reviewer"]}}
    approver = {"email": "approver@example.org", "operator": {"roles": ["reviewer", "approver"]}}
    gazette = {
        "jurisdiction": "ng", "kind": "gazette", "languages": ["en"], "evidence_url": "https://example.org/g",
        "names": [{"language": "en", "name": "Made-up Official Gazette", "role": "current"}],
    }  # fmt: skip
    made = register.propose_series(store, reviewer, gazette)
    assert made == {"series_id": "ng-made-up-official-gazette", "revision": 1}
    with pytest.raises(register.Refused):
        register.propose_series(store, reviewer, gazette)  # the ID is taken
    with pytest.raises(register.Refused):
        register.decide_series(store, reviewer, made["series_id"], {"revision": 1, "decision": "checked"})
    register.decide_series(store, approver, made["series_id"], {"revision": 1, "decision": "checked"})
    back = {**gazette, "relations": [{"other_series": made["series_id"], "kind": "succeeded_by"}]}
    with pytest.raises(register.Refused):
        register.propose_series(store, reviewer, {**back, "expected_revision": 1}, made["series_id"])

    work = "ng-made-up-act"
    values = {
        "identity.family": "legislation",
        "publication.kind": "gazette",
        "publication.name": "Made-up Official Gazette",
    }
    store.save_details(work, 0, "reviewer@example.org", details=values, absent={}, status="confirmed")
    body = {"kind": "tied", "series_id": made["series_id"], "evidence": {"page": 1}}
    tied = register.propose_appearance(store, approver, work, work, body)
    with pytest.raises(register.Refused) as second:
        register.propose_appearance(store, reviewer, work, work, body)
    assert second.value.code == 409 and "already has an appearance" in str(second.value)
    with pytest.raises(register.Refused):
        register.decide_appearance(
            store, approver, work, work, tied["occurrence_id"], {"revision": 1, "decision": "checked"}
        )
    done = register.decide_appearance(
        store, reviewer, work, work, tied["occurrence_id"], {"revision": 1, "decision": "checked"}
    )
    assert done["decision"] == "checked"
    shown = register.appearances(store, work)["appearances"][0]
    assert (shown["state"], shown["in_force"], shown["series"]["name"]) == (
        "checked",
        1,
        "Made-up Official Gazette",
    )
    assert register.register(store, "ng", "official")[0]["appearances"] == 1
