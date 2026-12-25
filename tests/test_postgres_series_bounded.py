"""The series step in a bounded publishing run (S2 M7 beside M11b-02): a run that read only the works of
its plan leaves every other record's hold and publications as they are (AG-WHOLE-03), and the copy inside
a bounded save writes for the works that save holds locked and no other (KW-M7-01, AG-WHOLE-05).

The series, records and publications here are made up."""

import pytest
from test_postgres import pg_engine as pg_engine
from test_postgres_series_publishing import (
    GAZETTE,
    appearance,
    export,
    rows,
    run,
    step,
)
from test_postgres_series_publishing import public_catalogue as public_catalogue
from test_postgres_series_publishing import recording as recording

from operations.series import Step

pytestmark = pytest.mark.postgres


def bounded(what, scope, held=None):
    return Step(what, approved={}, aliases={}, merges={}, held=held or {}, scope=scope)


def shown(store):
    return sorted(r["work_id"] for r in rows(store, "source_publication", "corpus"))


def test_a_bounded_run_ends_no_hold_and_shows_nothing_of_a_record_it_did_not_read(recording):
    store, works, _ = recording
    withheld, ordinary = works[0], works[1]
    what = export(appearance(1, withheld), appearance(2, ordinary))
    run(store, what, held={withheld: "names_withheld"})
    assert [h["work_id"] for h in rows(store, "series_hold")] == [withheld]
    assert shown(store) == [ordinary]
    # A routine run whose plan names the ordinary record alone: its readings say nothing of the other.
    one = bounded(what, {ordinary})
    one.safety(store.engine)
    report = one.finish(store.engine)
    assert report["safety"]["holds_ended"] == 0 and "failed" not in report
    assert [h["work_id"] for h in rows(store, "series_hold")] == [withheld]
    assert shown(store) == [ordinary]
    # A bounded run that did read it, and found it no longer withheld, ends the hold as a full run does.
    two = bounded(what, {withheld})
    two.safety(store.engine)
    two.finish(store.engine)
    assert rows(store, "series_hold") == [] and shown(store) == sorted([withheld, ordinary])


def test_a_full_run_still_ends_the_hold_of_a_record_no_longer_withheld(recording):
    store, works, _ = recording
    what = export(appearance(1, works[0]))
    run(store, what, held={works[0]: "names_withheld"})
    assert shown(store) == []
    run(store, what)
    assert rows(store, "series_hold") == [] and shown(store) == [works[0]]


def test_the_copy_in_a_bounded_save_writes_for_the_works_it_holds_and_finish_does_the_rest(recording):
    store, works, _ = recording
    locked, other = works[0], works[1]
    what = export(appearance(1, locked), appearance(2, other))
    one = step(what)
    with store.engine.begin() as conn:
        changed = one.copy(conn, {locked}, only={locked})
    assert changed == {locked} and shown(store) == [locked]
    # A series is not written inside a bounded save either: only what a record's lock covers.
    renamed = export(appearance(1, locked), appearance(2, other))
    renamed["series"][GAZETTE]["names"][0]["name"] = "Made-up Gazette, renamed"
    renamed["series"][GAZETTE]["revision"] = 2
    two = step(renamed)
    with store.engine.begin() as conn:
        assert two.copy(conn, {locked}, only={locked}) == set()
    assert [n["name"] for n in rows(store, "source_series_name", "corpus")] == [
        "Made-up Gazette",
        "Made-up Reports",
    ]
    # Under the catalogue lock, the rest.
    two.finish(store.engine)
    assert shown(store) == sorted([locked, other])
    assert "Made-up Gazette, renamed" in [n["name"] for n in rows(store, "source_series_name", "corpus")]
    # A removal waits the same way.
    gone = step(export(appearance(1, locked)))
    with store.engine.begin() as conn:
        assert gone.copy(conn, {locked}, only={locked}) == set()
    assert shown(store) == sorted([locked, other])
    gone.finish(store.engine)
    assert shown(store) == [locked]
