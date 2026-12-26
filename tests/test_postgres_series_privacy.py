"""What may no longer be told of a record's publications stays untold (review of 25 December 2026:
W03, W04, W05, KW-SR-01, KW-SR-02, KW-SR-03, AG-WHOLE-06). The series and records here are made up."""

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_series_publishing import (
    GAZETTE,
    appearance,
    edit,
    events,
    export,
    occ,
    routes,
    rows,
    run,
    step,
    summary,
)
from test_postgres_series_publishing import public_catalogue as public_catalogue  # noqa: F401
from test_postgres_series_publishing import recording as recording  # noqa: F401

from changes import admin
from changes import series as by_series
from changes.feed import _Visibility
from changes.series import honoured, tables
from operations import publish

pytestmark = pytest.mark.postgres


def told(store, series=GAZETTE):
    """The changes whose route to the series may still be told: (kind, record)."""
    with store.engine.connect() as conn:
        t = tables(conn)
        found = conn.execute(
            text(
                f"SELECT e.event_type, e.work_id FROM {t['change_event']} e WHERE {honoured(t, ':series')}"
                " ORDER BY e.publication_revision, e.event_type"
            ),
            {"series": series},
        ).all()
    return [tuple(r) for r in found]


def names_publications(store, event) -> bool:
    with store.engine.connect() as conn:
        return _Visibility(conn).publications(event)


def test_each_withdrawal_in_confidence_is_applied_once_even_where_the_appearance_stands_again(recording):
    store, works, _ = recording
    work = works[0]
    run(store, export(appearance(1, work)))
    edit(store, summary(work, "Told to the gazette's followers."))
    assert told(store) == [("metadata_corrected", work), ("metadata_corrected", work)]
    # Checked, withdrawn in confidence (revision 2) and checked again (revision 3) before the next run.
    again = appearance(1, work, revision=3)
    report = run(store, export(again, confidential=[(1, work, 2)]))
    assert report["safety"]["withdrawn_in_confidence"] == 1
    [denial] = rows(store, "series_denial")
    assert (denial["occurrence_id"], denial["occurrence_revision"]) == (occ(1), 2)
    # Everything told before is cut off; the appearance is there again, as news of its own.
    [row] = rows(store, "source_publication", "corpus")
    assert (row["occurrence_id"], row["published_revision"]) == (occ(1), 3)
    assert told(store) == [("metadata_corrected", work)]
    assert routes(store)[-1] == ("metadata_corrected", work, GAZETTE, "current", [(occ(1), True)])
    # Read again by later runs, it is not applied again, and what was told since stands.
    edit(store, summary(work, "Told after it was checked again."))
    run(store, export(again, confidential=[(1, work, 2)]))
    assert len(rows(store, "series_denial")) == 1 and len(told(store)) == 2
    # Withdrawn in confidence a second time (revision 5): a second cut-off, for what was told between.
    report = run(store, export(confidential=[(1, work, 2), (1, work, 5)]))
    assert report["safety"]["withdrawn_in_confidence"] == 1
    assert [d["occurrence_revision"] for d in rows(store, "series_denial", order="denial_id")] == [2, 5]
    assert told(store) == [] and rows(store, "source_publication", "corpus") == []


def test_a_publication_taken_away_stays_a_cause_where_another_keeps_the_record_in_the_series(recording):
    store, works, before = recording
    work = works[0]
    run(store, export(appearance(1, work), appearance(2, work, facts={"number": "13"})))
    count = len(routes(store))
    # One of the two is withdrawn as a correction: the other keeps the record in the series.
    run(store, export(appearance(2, work, facts={"number": "13"})))
    assert routes(store)[count:] == [
        ("metadata_corrected", work, GAZETTE, "current", [(occ(1), True), (occ(2), False)])
    ]
    correction = events(store)[-1]
    assert names_publications(store, correction)
    # Its cause is later withdrawn in confidence. The route stands by the publication that stays, and
    # the correction no longer says that the record's publications changed.
    run(store, export(appearance(2, work, facts={"number": "13"}), confidential=[(1, work, 4)]))
    assert ("metadata_corrected", work) in told(store)
    assert not names_publications(store, correction)


def test_a_withdrawal_in_confidence_decided_while_the_run_was_going_is_applied_before_it_ends(recording):
    store, works, _ = recording
    work = works[0]
    run(store, export(appearance(1, work)))
    one = step(export(appearance(1, work)))
    one.safety(store.engine)
    # The register read again at the end of the run: the appearance was withdrawn in confidence since.
    one.withdrawn_since(export(confidential=[(1, work, 2)]), store.engine)
    report = one.finish(store.engine)
    assert "failed" not in report and report["safety"]["withdrawn_in_confidence"] == 1
    assert rows(store, "source_publication", "corpus") == [] and told(store) == []
    assert [d["occurrence_id"] for d in rows(store, "series_denial")] == [occ(1)]
    # Nothing new in a later read: nothing more is done.
    one.withdrawn_since(export(confidential=[(1, work, 2)]), store.engine)
    assert len(rows(store, "series_denial")) == 1


def test_a_run_that_cannot_read_the_register_is_refused(recording):
    class Unreadable:
        @property
        def engine(self):
            raise PermissionError("permission denied for table occurrence_revision")

    with pytest.raises(publish.Refused, match="series register could not be read"):
        publish.series_export(Unreadable())


def test_a_record_withdrawn_for_an_untold_reason_has_its_series_held_at_once_and_while_blocked(
    recording, monkeypatch
):
    store, works, _ = recording
    work = works[0]
    run(store, export(appearance(1, work)))
    edit(store, summary(work, "Told to the gazette's followers."))
    assert len(told(store)) == 2
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0
    # Before any publishing run: the hold, the denial, and no publication shown.
    [hold] = rows(store, "series_hold")
    assert (hold["work_id"], hold["reason"]) == (work, "privacy_hold")
    assert [(d["work_id"], d["reason"]) for d in rows(store, "series_denial")] == [(work, "held")]
    assert rows(store, "source_publication", "corpus") == [] and told(store) == []
    # The next run finds the record blocked and keeps the hold, though the register still has it.
    assert publish.privacy_blocked(store) == {work}
    one = publish.series_step_for(export(appearance(1, work)), store, [])
    one.safety(store.engine)
    report = one.finish(store.engine)
    assert report["safety"] == {"held": 1, "holds_begun": 0, "holds_ended": 0, "withdrawn_in_confidence": 0}
    assert [h["work_id"] for h in rows(store, "series_hold")] == [work]
    assert rows(store, "source_publication", "corpus") == [] and told(store) == []
    # The block lifted: the hold ends with the next run, and what was told before stays untold.
    assert admin.main(["lift-privacy-block", "--work", work]) == 0
    assert publish.privacy_blocked(store) == set()
    one = publish.series_step_for(export(appearance(1, work)), store, [])
    one.safety(store.engine)
    assert one.report["safety"]["holds_ended"] == 1 and rows(store, "series_hold") == []
    assert told(store) == []


def test_a_hold_on_the_kept_record_denies_what_was_told_under_the_ids_merged_into_it(recording):
    store, works, _ = recording
    work, kept = works[0], works[1]
    run(store, export(appearance(1, work)))
    edit(store, summary(work, "Told under its own ID."))
    assert told(store) == [("metadata_corrected", work), ("metadata_corrected", work)]

    def merge(corpus):
        target = next(s for s in corpus.sources if s.id == kept)
        target.former_ids = sorted({*target.former_ids, work})
        next(r for r in corpus.rights if r.source_id == work).metadata_public = False

    edit(store, merge, hook=step(export(appearance(1, work)), merges={work: kept}).copy)
    assert ("withdrawal", work) in told(store)
    # The kept record is held: nothing told of the series under either ID is told any more.
    held = step(export(appearance(1, work)), merges={work: kept}, held={kept: "names_withheld"})
    held.safety(store.engine)
    assert {d["work_id"] for d in rows(store, "series_denial")} == {work, kept}
    assert told(store) == []


def test_a_held_record_keeps_no_series_public_even_while_its_publication_row_is_there(recording):
    """The hold is asked for itself (AG-WHOLE-08, M17): a row not yet taken down shows nothing."""
    store, works, _ = recording
    run(store, export(appearance(1, works[0])))
    with store.engine.begin() as conn:
        assert set(by_series.public(conn, [GAZETTE])) == {GAZETTE}
        conn.execute(
            text(
                f"INSERT INTO {tables(conn)['series_hold']} (work_id, reason, since_revision)"
                " VALUES (:w, 'names_withheld', 0)"
            ),
            {"w": works[0]},
        )
        assert len(rows(store, "source_publication", "corpus")) == 1
        assert by_series.public(conn, [GAZETTE]) == {}
        conn.rollback()


def test_a_notice_for_everyone_stands_for_a_monitor_that_follows_a_series(recording):
    """A withdrawal that names nothing has no route and is told all the same (AG-WHOLE-08, M20)."""
    store, works, _ = recording
    run(store, export(appearance(1, works[0])))
    unnamed = {"event_id": "00000000-0000-4000-8000-000000000001", "event_revision": 1,
               "event_type": "withdrawal", "version_id": None, "payload": {}}  # fmt: skip
    routed_nowhere = unnamed | {"event_type": "metadata_corrected"}
    with store.engine.connect() as conn:
        assert by_series.notice(unnamed)
        assert by_series.stands(conn, unnamed, {"collection": [GAZETTE]})
        assert not by_series.stands(conn, routed_nowhere, {"collection": [GAZETTE]})
        assert by_series.stands(conn, routed_nowhere, {})


def test_the_filter_reads_live_rights_before_any_recorder_refresh(recording):
    from datetime import UTC, datetime

    from api.repositories import LegacyRepository
    from api.series import Series

    store, works, _ = recording
    run(store, export(appearance(1, works[0])))
    with store.engine.begin() as conn:
        for visible in (True, False, True):
            conn.execute(
                text(
                    "UPDATE rights SET payload = jsonb_set(payload::jsonb, '{metadata_public}',"
                    " to_jsonb(CAST(:visible AS boolean))) WHERE source_id=:w"
                ),
                {"w": works[0], "visible": visible},
            )
            assert Series(LegacyRepository(conn), datetime.now(UTC)).has_public_record(GAZETTE) is visible
            assert bool(by_series.public(conn, [GAZETTE])) is visible


def test_a_hold_on_a_merged_origin_hides_only_its_own_appearances(recording):
    store, works, _ = recording
    work, kept = works[:2]
    register = export(appearance(1, work), appearance(2, kept))
    run(store, register)

    def merge(corpus):
        target = next(s for s in corpus.sources if s.id == kept)
        target.former_ids = sorted({*target.former_ids, work})
        next(r for r in corpus.rights if r.source_id == work).metadata_public = False

    stale = step(register, merges={work: kept})
    edit(store, merge, hook=stale.copy)
    edit(store, summary(kept, "Two independent supports."))
    assert len(rows(store, "source_publication", "corpus")) == 2
    before = events(store)
    holder = step(register, merges={work: kept}, held={work: "names_withheld"})
    holder.safety(store.engine)
    # Neither the old copy nor a publishing pass started before the hold can bring it back.
    stale.finish(store.engine)
    [remaining] = rows(store, "source_publication", "corpus")
    assert remaining["origin_work_id"] == kept
    assert events(store) == before
    assert all(w == kept for _, w in told(store)) and told(store)
    assert any(
        d["occurrence_id"] == occ(1) and d["occurrence_revision"] is None
        for d in rows(store, "series_denial")
    )


def test_late_withdrawal_and_recheck_never_restore_the_old_facts(recording):
    store, works, _ = recording
    work = works[0]
    old = export(appearance(1, work, facts={"number": "private"}))
    run(store, old)
    pending = step(old)
    pending.safety(store.engine)
    with store.engine.begin() as conn:
        pending.copy(conn, only=[work])  # prime the lookup used by a bounded save
    newer = export(appearance(1, work, revision=3, facts={"number": "new"}), confidential=[(1, work, 2)])
    for _ in range(2):
        pending.withdrawn_since(newer, store.engine)
        assert "failed" not in pending.finish(store.engine)
        assert rows(store, "source_publication", "corpus") == []
        assert told(store) == []
        assert [r["occurrence_revision"] for r in rows(store, "series_denial")] == [2]
        with store.engine.connect() as conn:
            assert by_series.public(conn, [GAZETTE]) == {}
    run(store, newer)
    [current] = rows(store, "source_publication", "corpus")
    assert (current["published_revision"], current["facts"]["number"]) == (3, "new")
    assert told(store) == [("metadata_corrected", work)]


@pytest.mark.parametrize("operator_first", [True, False])
def test_pending_publisher_respects_operator_hold_on_merged_origin(recording, monkeypatch, operator_first):
    store, works, _ = recording
    origin, kept = works[:2]
    register = export(appearance(1, origin), appearance(2, kept))
    run(store, register)

    def merge(corpus):
        next(s for s in corpus.sources if s.id == kept).former_ids = [origin]
        next(r for r in corpus.rights if r.source_id == origin).metadata_public = False

    pending = step(register, merges={origin: kept})
    edit(store, merge, hook=pending.copy)
    edit(store, summary(kept, "Independent support."))
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    if not operator_first:
        pending.safety(store.engine)
    assert admin.main(["withdraw-confidentially", "--work", origin]) == 0
    before = told(store)
    if operator_first:
        pending.safety(store.engine)
    report = pending.finish(store.engine)
    assert "failed" not in report
    assert publish.privacy_blocked(store) == {origin}
    assert [row["work_id"] for row in rows(store, "series_hold")] == [origin]
    assert [row["origin_work_id"] for row in rows(store, "source_publication", "corpus")] == [kept]
    assert told(store) == before and all(work == kept for _, work in before) and before
    with store.engine.connect() as conn:
        assert set(by_series.public(conn, [GAZETTE])) == {GAZETTE}
