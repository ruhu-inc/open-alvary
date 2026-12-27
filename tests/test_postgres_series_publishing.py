"""Publishing copies the series and each record's publications in them, and the change log routes each
change to the series its record is in (M11b-02 stage 3: operations.series, changes.series).

The series, records and publications here are made up. Recording is switched off here unless a test turns
it on, so that each test chooses its own start."""

import hashlib
import json
from datetime import date
from types import SimpleNamespace as N

import pytest
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine

from api.store import Store, seed
from changes.record import current, namespace
from operations.series import Step, fingerprint

pytestmark = pytest.mark.postgres

GAZETTE, REPORTS, COPY, OLD = "ng-made-up-gazette", "ng-made-up-reports", "ng-made-up-copy", "ng-made-up-old"


def occ(n: int) -> str:
    h = hashlib.md5(str(n).encode()).hexdigest()  # noqa: S324 - a made-up ID
    return f"occ_{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"


def a_series(revision=1, checked=True, duplicate_of=None, relations=(), name="Made-up Gazette"):
    return {
        "revision": revision, "checked": checked, "jurisdiction": "ng", "kind": "gazette",
        "lifecycle": "active", "publisher": "Made-up Printer", "languages": ["en"], "numbering_note": None,
        "duplicate_of": duplicate_of,
        "names": [{"position": 1, "language": "en", "name": name, "role": "current", "used_from": None,
                   "used_to": None}],
        "relations": [{"other_series": o, "kind": k, "effective": None} for o, k in relations],
    }  # fmt: skip


def appearance(n, work, series=GAZETTE, *, revision=1, tied=False, facts=None, url=True, historic=False,
               reason=None, name="Made-up Gazette"):  # fmt: skip
    return {
        "occurrence_id": occ(n), "origin_work": work, "revision": revision, "series_id": series,
        "kind": "tied" if tied else "extra", "scope": None,
        "facts": facts if facts is not None else {"number": "12", "date": "2031-03-04"},
        "tie_fingerprint": fingerprint("gazette", name) if tied else None,
        "evidence": {"url": "https://example.org/made-up", "checked_on": "2031-03-05", "capture_sha256": "a" * 64} if url
        else {"document": work, "page": 1},
        "page_count": None if url else 3,
        "historic": historic, "historic_reason": reason,
    }  # fmt: skip


def export(*appearances, series=None, confidential=()):
    return {
        "series": series or {GAZETTE: a_series(), REPORTS: a_series(name="Made-up Reports")},
        "appearances": list(appearances),
        # (n, work) or (n, work, the revision that withdrew it): the second revision unless said.
        "confidential": [
            {"occurrence_id": occ(c[0]), "origin_work": c[1], "revision": c[2] if len(c) > 2 else 2}
            for c in confidential
        ],
    }


def printed(name="Made-up Gazette", number="12", when=date(2031, 3, 4), kind="gazette"):
    """A record as approved, as far as the step reads it: its first publication."""
    return N(publications=[N(kind=kind, name=name, number=number, volume=None, part=None, issue=None,
                             pages="3-4", notice=None, when=N(value=when, precision="day"))])  # fmt: skip


def step(what, *, approved=None, merges=None, held=None, texts=None):
    return Step(what, approved=approved or {}, aliases={}, merges=merges or {}, held=held or {}, texts=texts)


def run(store, what, **given):
    """A publishing run that writes no record: the safety part, then the copy on its own."""
    one = step(what, **given)
    one.safety(store.engine)
    report = one.finish(store.engine)
    assert "failed" not in report, report
    return report


def rows(store, name, schema="changes", order="1"):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, schema, name)
        return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table} ORDER BY {order}")).mappings()]


def events(store):
    return rows(store, "change_event", order="publication_revision, event_type, event_id")


def routes(store):
    """Each route as (kind of change, record, series, role, the publications it rests on with `caused`)."""
    with store.engine.connect() as conn:
        ns = namespace(conn)
        found = conn.execute(
            text(
                "SELECT e.event_type, e.work_id, r.series_id, r.role, r.publication_revision = e.publication_revision"
                " AS together, coalesce((SELECT jsonb_agg(jsonb_build_array(s.occurrence_id, s.caused) ORDER BY"
                f" s.occurrence_id) FROM {ns.qualified(conn, 'changes', 'change_event_series_support')} s WHERE"
                " (s.event_id, s.event_revision, s.series_id) = (r.event_id, r.event_revision, r.series_id)),"
                f" '[]'::jsonb) AS support FROM {ns.qualified(conn, 'changes', 'change_event_series')} r"
                f" JOIN {ns.qualified(conn, 'changes', 'change_event')} e USING (event_id, event_revision)"
                " ORDER BY e.publication_revision, r.series_id, r.role"
            )
        ).all()
    assert all(r.together for r in found)
    return [(r.event_type, r.work_id, r.series_id, r.role, [tuple(s) for s in r.support]) for r in found]


def edit(store, change, hook=None):
    corpus = store.load()
    change(corpus)
    store.before_changes = hook
    try:
        store.save(corpus)
    finally:
        store.before_changes = None


def summary(work, words):
    return lambda c: setattr(next(s for s in c.sources if s.id == work), "summary", words)


def public(work, shown):
    return lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", shown)


@pytest.fixture
def public_catalogue(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    # Recording is on unless it is switched off (stage 4). These tests turn it on themselves, at a start
    # each one chooses, so the catalogue is made with it off.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    works = [s.id for s in store.load().sources][:4]
    return store, works


@pytest.fixture
def recording(public_catalogue, monkeypatch):
    """The catalogue with recording turned on and its start written by a first run that finds nothing."""
    store, works = public_catalogue
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    run(store, export())
    edit(store, summary(works[3], "A first write with recording on."))
    assert [w["kind"] for w in rows(store, "series_window")] == ["start"]
    return store, works, len(events(store))


def test_with_recording_off_the_series_and_publications_are_copied_and_nothing_is_routed(public_catalogue):
    store, works = public_catalogue
    report = run(store, export(appearance(1, works[0])))
    assert report["series"] == {"added": 2, "updated": 0, "unchanged": 0}
    assert report["publications"] == {"added": 1, "updated": 0, "unchanged": 0, "removed": 0}
    [row] = rows(store, "source_publication", "corpus")
    assert (row["work_id"], row["series_id"], row["tied"]) == (works[0], GAZETTE, False)
    assert row["facts"] == {"number": "12", "date": "2031-03-04"}
    assert [n["name"] for n in rows(store, "source_series_name", "corpus", "name")] == [
        "Made-up Gazette", "Made-up Reports",
    ]  # fmt: skip
    for name in ("change_event_series", "publication_state", "series_window", "change_event"):
        assert rows(store, name) == []
    # A second run with nothing new writes nothing.
    again = run(store, export(appearance(1, works[0])))
    assert again["series"]["unchanged"] == 2 and again["publications"]["unchanged"] == 1
    assert "announced" not in again


def test_the_start_is_written_once_by_the_first_write_and_marks_every_record_then_public(
    public_catalogue, monkeypatch
):
    store, works = public_catalogue
    run(store, export(appearance(1, works[0])))
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    edit(store, summary(works[1], "Words."))
    [start] = rows(store, "series_window")
    assert start["kind"] == "start" and start["to_revision"] is None
    states = {s["work_id"]: s for s in rows(store, "publication_state")}
    assert set(works) <= set(states) and all(s["public_before_start"] for s in states.values())
    [kept] = rows(store, "publication_state_occurrence")
    assert (kept["work_id"], kept["occurrence_id"], kept["present"]) == (works[0], occ(1), True)
    assert routes(store) == []  # what was there at the start is not news
    # Another write does not move it, and nothing routed at the start becomes news later.
    edit(store, summary(works[1], "Other words."))
    assert rows(store, "series_window") == [start]
    assert routes(store) == []  # that record is in no series


def test_a_publication_added_is_one_correction_naming_publications_routed_to_its_series(recording):
    store, works, before = recording
    report = run(store, export(appearance(1, works[0])))
    assert report["announced"] == 1
    [event] = events(store)[before:]
    assert event["event_type"] == "metadata_corrected" and event["work_id"] == works[0]
    assert event["payload"]["changed_fields"] == ["publications"] and "previous" not in event["payload"]
    assert routes(store) == [("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), True)])]
    # Run again, and retried: nothing.
    run(store, export(appearance(1, works[0])))
    assert len(events(store)) == before + 1


def test_a_publication_joins_the_records_own_correction_and_later_changes_go_to_its_series(recording):
    store, works, before = recording
    one = step(export(appearance(1, works[0])))
    edit(store, summary(works[0], "New words."), hook=one.copy)
    [event] = events(store)[before:]
    assert event["payload"]["changed_fields"] == ["publications", "summary"]
    assert "publications" in event["payload"]["summary"]
    # Any later change of the record goes to the series it is in, resting on the publication, not caused by it.
    edit(store, summary(works[0], "Newer words."), hook=one.copy)
    assert routes(store)[1:] == [("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), False)])]
    # A record in no series is routed nowhere.
    edit(store, summary(works[1], "Words."), hook=one.copy)
    assert len(routes(store)) == 2


def test_a_record_first_published_with_its_publications_is_one_change_told_to_each_series(recording):
    store, works, before = recording
    edit(store, public(works[0], False))
    gone = len(events(store))
    one = step(export(appearance(1, works[0]), appearance(2, works[0], REPORTS)))
    edit(store, public(works[0], True), hook=one.copy)
    new = events(store)[gone:]
    assert "catalogue_added" in [e["event_type"] for e in new]
    assert not any("publications" in e["payload"].get("changed_fields", ()) for e in new)
    told = [r for r in routes(store) if r[0] == "catalogue_added"]
    assert told == [
        ("catalogue_added", works[0], GAZETTE, "current", [(occ(1), False)]),
        ("catalogue_added", works[0], REPORTS, "current", [(occ(2), False)]),
    ]
    # It was not public at the start... it was: it stays marked so. A record never seen before is not.
    assert next(s for s in rows(store, "publication_state") if s["work_id"] == works[0])[
        "public_before_start"
    ]


def test_a_historic_publication_of_a_record_public_before_the_start_is_not_news(recording):
    store, works, before = recording
    old = {"number": "3", "date": "1999-05-06"}
    report = run(
        store,
        export(
            appearance(1, works[0], facts=old, historic=True),
            # No printed date: honoured for the reason an approver checked it with.
            appearance(2, works[1], facts={"number": "4"}, historic=True, reason="Printed long ago."),
            # Marked historic, but printed after the start: it is news.
            appearance(3, works[2], historic=True),
            # No printed date and no reason: news.
            appearance(4, works[3], REPORTS, facts={"number": "9"}, historic=True),
        ),
    )
    assert report["publications"]["added"] == 4
    marked = {r["occurrence_id"]: r["historic"] for r in rows(store, "source_publication", "corpus")}
    assert marked == {occ(1): True, occ(2): True, occ(3): False, occ(4): False}
    assert sorted(r[1] for r in routes(store)) == sorted([works[2], works[3]])
    # A later change of the record is routed to the series all the same.
    edit(store, summary(works[0], "Words."))
    assert routes(store)[-1] == ("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), False)])


def test_a_tied_publication_reads_the_approved_details_and_a_correction_or_move_is_told(recording):
    store, works, before = recording
    tied = appearance(1, works[0], tied=True, facts={"second_number": "S.I. 5"}, url=True)
    run(store, export(tied), approved={works[0]: printed()})
    [row] = rows(store, "source_publication", "corpus")
    assert row["tied"] and row["facts"] == {
        "name": "Made-up Gazette", "number": "12", "pages": "3-4", "date": "2031-03-04", "second_number": "S.I. 5",
    }  # fmt: skip
    # Its number corrected in the approved Details: a correction to the series, with no earlier value.
    run(store, export(tied), approved={works[0]: printed(number="13")})
    assert rows(store, "source_publication", "corpus")[0]["facts"]["number"] == "13"
    assert routes(store)[-1] == ("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), True)])
    assert "previous" not in events(store)[-1]["payload"]
    # Its Details not read as approved in this run (an edit waits): what is public stays.
    waiting = run(store, export(tied))
    assert waiting["publications"] == {"added": 0, "updated": 0, "unchanged": 1, "removed": 0}
    # Moved to another series by a new checked revision: told to the one it is in and the one it left.
    moved = appearance(1, works[0], REPORTS, revision=2)
    count = len(routes(store))
    run(store, export(moved))
    assert routes(store)[count:] == [
        ("metadata_corrected", works[0], GAZETTE, "left", [(occ(1), True)]),
        ("metadata_corrected", works[0], REPORTS, "current", [(occ(1), True)]),
    ]
    # The name in the approved Details changed: the tie no longer stands, and the publication waits.
    count = len(routes(store))
    report = run(store, export(tied), approved={works[0]: printed(name="Another Gazette")})
    assert report["skipped"] == {"tie_no_longer_stands": 1} and report["publications"]["removed"] == 1
    assert rows(store, "source_publication", "corpus") == []
    assert routes(store)[count:] == [("metadata_corrected", works[0], REPORTS, "left", [(occ(1), True)])]
    # Taken away and added again is told, but the recorder still knows it had been seen.
    [seen] = rows(store, "publication_state_occurrence")
    assert seen["present"] is False


def test_a_page_is_evidence_only_of_a_document_this_run_publishes(public_catalogue, cleared):
    """W10: a record with a public text, and an appearance shown by a page of another document of it
    that is not published. The record's public text shows nothing of that page: the appearance waits.
    One already public stays while its document is not read as approved (an edit waits)."""
    store, works = public_catalogue
    store.save(cleared)
    work = cleared.sources[0].id
    what = export(appearance(1, work, url=False), series={GAZETTE: a_series()})
    what["appearances"][0]["evidence"] = {"document": "ng-made-up-unpublished-document", "page": 3}
    public_ids = {v.id for v in cleared.versions}
    report = run(store, what, texts={"ng-made-up-published-document": public_ids})
    assert report["skipped"] == {"evidence_not_published": 1}
    assert rows(store, "source_publication", "corpus") == []
    # Of a document of another record: no evidence of this one's page either.
    report = run(store, what, texts={"ng-made-up-unpublished-document": {"other-version"}})
    assert report["skipped"] == {"evidence_not_published": 1}
    # Matching the exact document does not make a page past its end valid.
    what["appearances"][0]["evidence"]["page"] = 9999
    report = run(store, what, texts={"ng-made-up-unpublished-document": public_ids})
    assert report["skipped"] == {"evidence_not_published": 1}
    assert rows(store, "source_publication", "corpus") == []
    what["appearances"][0]["evidence"]["page"] = 3
    # Its own document published, and evidence on its final page: shown.
    report = run(store, what, texts={"ng-made-up-unpublished-document": public_ids})
    assert report["publications"]["added"] == 1
    # Not read as approved in a later run: what is public stays.
    report = run(store, what, texts={})
    assert report["publications"]["unchanged"] == 1 and report["skipped"] == {}
    assert len(rows(store, "source_publication", "corpus")) == 1
    # A sibling still being served cannot keep a withdrawn document's appearance public.
    report = run(store, what, texts={"ng-made-up-unpublished-document": set()})
    assert report["publications"]["removed"] == 1 and report["skipped"] == {"evidence_not_published": 1}


def test_a_page_of_one_language_edition_needs_that_edition_public(public_catalogue, cleared):
    """KW-SR-04: an appearance of the French edition, shown by a page, while only another edition of
    the record is public: it waits. Of the edition that is public: shown."""
    store, works = public_catalogue
    store.save(cleared)
    work = cleared.sources[0].id
    with store.engine.connect() as conn:
        [language] = {v["language"] for v in current(conn, [work])[work]["versions"].values()}
    other = "fr" if language != "fr" else "en"
    absent, present = appearance(1, work, url=False), appearance(2, work, url=False)
    absent["scope"], present["scope"] = {"language": other}, {"language": language}
    report = run(store, export(absent, present, series={GAZETTE: a_series()}))
    assert report["skipped"] == {"evidence_not_published": 1}
    assert [r["occurrence_id"] for r in rows(store, "source_publication", "corpus")] == [occ(2)]
    # The same answer once the record is read from what was recorded of it, not afresh.
    report = run(store, export(absent, present, series={GAZETTE: a_series()}))
    assert report["skipped"] == {"evidence_not_published": 1} and report["publications"]["unchanged"] == 1


def test_an_appearance_scoped_to_one_text_supplies_no_route(public_catalogue):
    """W10: an appearance scoped more narrowly than a language edition is shown nowhere, so it is no
    change of the record's publications and no route to its series."""
    store, works = public_catalogue
    narrow = appearance(1, works[0])
    narrow["scope"] = {"language": "en", "version": "ng-made-up-version"}
    whole = appearance(2, works[1])
    run(store, export(narrow, whole, series={GAZETTE: a_series()}))
    assert len(rows(store, "source_publication", "corpus")) == 2
    told = {r[1] for r in routes(store)}
    assert works[0] not in told and told <= {works[1]}


def test_what_is_not_ready_is_skipped_and_said_and_is_no_error(public_catalogue, cleared):
    store, works = public_catalogue
    store.save(cleared)  # the first record has a public text; the others have none
    works = [cleared.sources[0].id, *[w for w in works if w != cleared.sources[0].id]]
    edit(store, public(works[2], False))
    series = {GAZETTE: a_series(), REPORTS: a_series(checked=False, name="Made-up Reports")}
    what = export(
        appearance(1, works[0], url=False),  # a page of its own public text
        appearance(2, works[1], url=False),  # no public text to show the page
        appearance(3, works[2]),  # not a public record
        appearance(4, works[3], REPORTS),  # its series is withdrawn
        appearance(5, works[3], "ng-made-up-unknown"),
        appearance(6, works[3], tied=True),  # tied, and its Details were never read as approved
        series=series,
    )
    report = run(store, what)
    assert report["publications"]["added"] == 1 and "failed" not in report
    assert report["skipped"] == {
        "details_not_approved": 1, "evidence_not_published": 1, "record_not_public": 1, "series_not_in_force": 2,
    }  # fmt: skip
    assert report["skipped_examples"]["record_not_public"] == [occ(3)]
    # And of each publication, for the workbench to say on its record (M11-31).
    looked = step(what)
    looked.safety(store.engine)
    looked.finish(store.engine, dry_run=True)
    assert looked.outcomes == {
        occ(1): (1, "published"), occ(2): (1, "evidence_not_published"), occ(3): (1, "record_not_public"),
        occ(4): (1, "series_not_in_force"), occ(5): (1, "series_not_in_force"), occ(6): (1, "details_not_approved"),
    }  # fmt: skip
    assert [r["occurrence_id"] for r in rows(store, "source_publication", "corpus")] == [occ(1)]


def test_a_series_once_public_always_resolves_and_a_duplicate_is_the_series_it_duplicates(recording):
    store, works, before = recording
    series = {
        GAZETTE: a_series(relations=[(REPORTS, "succeeded_by"), (OLD, "merged_into")]),
        REPORTS: a_series(name="Made-up Reports"),
        COPY: a_series(duplicate_of=GAZETTE, name="Made-up Gazette (copy)"),
        OLD: a_series(checked=False, name="Made-up Old Gazette"),  # checked once, withdrawn since
    }
    run(store, export(appearance(1, works[0], COPY), series=series))
    held = {s["series_id"]: s for s in rows(store, "source_series", "corpus")}
    assert {i: s["listed"] for i, s in held.items()} == {
        GAZETTE: True,
        REPORTS: True,
        COPY: False,
        OLD: False,
    }
    assert held[COPY]["duplicate_of"] == GAZETTE
    # A relation to a series that is not listed is left out.
    assert [
        (r["series_id"], r["other_series_id"]) for r in rows(store, "source_series_relation", "corpus")
    ] == [(GAZETTE, REPORTS)]
    # A change routed through the duplicate goes to the series itself.
    assert routes(store) == [("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), True)])]
    # Dropped from what the workbench gives, a series stays; withdrawn, it stays unlisted.
    series[REPORTS] = a_series(revision=2, checked=False, name="Made-up Reports")
    del series[OLD]
    run(store, export(appearance(1, works[0], COPY), series=series))
    held = {s["series_id"]: s for s in rows(store, "source_series", "corpus")}
    assert set(held) == {GAZETTE, REPORTS, COPY, OLD} and not held[REPORTS]["listed"]
    assert rows(store, "source_series_relation", "corpus") == []
    assert len(routes(store)) == 1


def test_a_held_record_shows_nothing_and_what_was_told_of_it_is_denied_whatever_the_switch(
    recording, monkeypatch
):
    store, works, before = recording
    what = export(appearance(1, works[0]), appearance(2, works[1]))
    run(store, what)
    told = len(events(store))
    assert told == before + 2
    # Held, with recording turned off and the copy failing: the hold and the denial are written all the same.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    broken = step(
        {**what, "series": {GAZETTE: a_series() | {"kind": "not a kind"}}}, held={works[0]: "names_withheld"}
    )
    broken.safety(store.engine)
    report = broken.finish(store.engine)
    assert "failed" in report and report["safety"]["holds_begun"] == 1
    [hold] = rows(store, "series_hold")
    [denial] = rows(store, "series_denial")
    assert (hold["work_id"], hold["reason"]) == (works[0], "names_withheld")
    assert (denial["work_id"], denial["occurrence_id"], denial["reason"]) == (works[0], None, "held")
    assert denial["through_revision"] == events(store)[-1]["publication_revision"]
    assert [r["work_id"] for r in rows(store, "source_publication", "corpus")] == [works[1]]
    assert len(events(store)) == told
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    edit(store, summary(works[3], "Recording is back."))  # closes the gap, silently
    # Still held: nothing of it is copied or said, and a change of the record is routed nowhere.
    held = run(store, what, held={works[0]: "names_withheld"})
    assert held["skipped"] == {"record_held": 1} and "skipped_examples" not in held
    count = len(routes(store))
    edit(store, summary(works[0], "Words."))
    assert len(routes(store)) == count
    # No longer held: its publication is back, and that is not news. The denial stays.
    told = len(events(store))
    released = run(store, what)
    assert released["safety"]["holds_ended"] == 1 and released["publications"]["added"] == 1
    assert rows(store, "series_hold") == [] and len(rows(store, "series_denial")) == 1
    assert len(events(store)) == told
    # From here it is routed again.
    edit(store, summary(works[0], "More words."))
    assert routes(store)[-1] == ("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), False)])


def test_a_publication_withdrawn_is_told_to_the_series_it_left_unless_withdrawn_in_confidence(recording):
    store, works, before = recording
    run(store, export(appearance(1, works[0]), appearance(2, works[1])))
    count, told = len(routes(store)), len(events(store))
    # One withdrawn as a correction, one in confidence.
    report = run(store, export(confidential=[(2, works[1])]))
    assert report["safety"]["withdrawn_in_confidence"] == 1 and report["publications"]["removed"] == 1
    assert rows(store, "source_publication", "corpus") == []
    assert routes(store)[count:] == [("metadata_corrected", works[0], GAZETTE, "left", [(occ(1), True)])]
    assert len(events(store)) == told + 1
    [denial] = rows(store, "series_denial")
    assert (denial["work_id"], denial["occurrence_id"], denial["reason"]) == (
        works[1], occ(2), "confidential_withdrawal",
    )  # fmt: skip
    # The same withdrawal read again by later runs writes no second denial.
    run(store, export(confidential=[(2, works[1])]))
    assert len(rows(store, "series_denial")) == 1 and len(events(store)) == told + 1


def test_a_merge_takes_the_publication_to_the_kept_record_silently_and_tells_the_series_of_the_withdrawal(
    recording,
):
    store, works, before = recording
    work, kept = works[0], works[1]
    run(store, export(appearance(1, work)))
    count, told = len(routes(store)), len(events(store))

    def merge(corpus):
        target = next(s for s in corpus.sources if s.id == kept)
        target.former_ids = sorted({*target.former_ids, work})
        next(r for r in corpus.rights if r.source_id == work).metadata_public = False

    one = step(export(appearance(1, work)), merges={work: kept})
    edit(store, merge, hook=one.copy)
    [row] = rows(store, "source_publication", "corpus")
    assert (row["work_id"], row["origin_work_id"]) == (kept, work)
    new = routes(store)[count:]
    # The merged record's withdrawal goes to those who followed the series it was in.
    assert ("withdrawal", work, GAZETTE, "left", [(occ(1), False)]) in new
    # What the kept record gained is not said as a correction of its publications.
    assert not any("publications" in e["payload"].get("changed_fields", ()) for e in events(store)[told:])


def test_a_failed_copy_is_undone_alone_and_the_write_it_was_in_goes_on(recording):
    store, works, before = recording
    run(store, export(appearance(1, works[0])))
    bad = export(appearance(1, works[0], facts={"number": "99"}), appearance(2, works[1]))
    bad["series"][REPORTS]["kind"] = (
        "not a kind"  # refused by the catalogue, after the first series is written
    )
    one = step(bad)
    edit(store, summary(works[2], "The write goes on."), hook=one.copy)
    assert "failed" in one.report
    assert next(s for s in store.load().sources if s.id == works[2]).summary == "The write goes on."
    [row] = rows(store, "source_publication", "corpus")
    assert row["facts"]["number"] == "12"  # as last published


def test_turning_recording_off_declares_a_gap_and_coming_back_takes_a_silent_baseline(recording, monkeypatch):
    store, works, before = recording
    [start] = rows(store, "series_window")
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    run(store, export(appearance(1, works[0])))
    edit(store, summary(works[0], "Unrouted."))
    edit(store, summary(works[0], "Unrouted again."))
    windows = rows(store, "series_window")
    assert [w["kind"] for w in windows] == ["start", "recording_gap"] and windows[1]["to_revision"] is None
    assert routes(store) == [] and rows(store, "publication_state_occurrence") == []
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    edit(store, summary(works[0], "Back."))
    windows = rows(store, "series_window")
    assert windows[0] == start and windows[1]["to_revision"] >= windows[1]["from_revision"]
    assert routes(store) == []  # the write that closes the gap is the baseline
    assert [o["occurrence_id"] for o in rows(store, "publication_state_occurrence")] == [occ(1)]
    edit(store, summary(works[0], "Routed."))
    assert routes(store) == [("metadata_corrected", works[0], GAZETTE, "current", [(occ(1), False)])]


def test_the_workbench_gives_publishing_what_is_checked_and_what_was_withdrawn_in_confidence():
    """workbench.series.export, on the review tables: see tests/test_workbench_series.py for the rules."""
    assert json.loads(json.dumps(export(appearance(1, "w")))) == export(appearance(1, "w"))


def test_a_record_compared_again_with_nothing_changed_is_not_written_again(recording):
    """W19: a later write compares a record whose publications are as recorded. Only the moment of the
    comparison is kept; no publication of it is written again."""
    store, works, _ = recording
    what = export(appearance(1, works[0]), appearance(2, works[0], REPORTS))
    run(store, what)

    def kept():
        with store.engine.connect() as conn:
            ns = namespace(conn)
            rows_ = conn.execute(
                text(
                    "SELECT occurrence_id, xmin::text FROM "
                    + ns.qualified(conn, "changes", "publication_state_occurrence")
                    + " ORDER BY 1"
                )
            ).all()
            at = conn.scalar(
                text(
                    "SELECT updated_at FROM "
                    + ns.qualified(conn, "changes", "publication_state")
                    + " WHERE work_id = :w"
                ),
                {"w": works[0]},
            )
        return [tuple(r) for r in rows_], at

    before, compared = kept()
    assert len(before) == 2
    edit(store, summary(works[0], "A correction that touches no publication."))
    after, again = kept()
    assert after == before and again > compared
    # And one that does change is written.
    changed = appearance(1, works[0], facts={"number": "13", "date": "2031-03-04"}, revision=2)
    run(store, export(changed, appearance(2, works[0], REPORTS)))
    assert kept()[0] != before


def test_a_changed_original_needs_new_page_evidence(public_catalogue, cleared):
    store, _ = public_catalogue
    store.save(cleared)
    version = cleared.versions[0]
    work = version.source_id
    page = appearance(1, work, url=False)
    page["evidence"]["raw_hash"] = version.raw_hash
    proof = {work: {version.id}}
    checked = export(page)
    assert run(store, checked, texts=proof)["publications"]["added"] == 1
    page["evidence"]["raw_hash"] = "0" * 64 if version.raw_hash != "0" * 64 else "1" * 64
    assert run(store, checked, texts=proof)["skipped"] == {"evidence_not_published": 1}
    assert rows(store, "source_publication", "corpus") == []


def test_a_link_without_a_retrievable_passage_supplies_no_support(recording):
    store, works, _ = recording
    a = appearance(1, works[0])
    del a["evidence"]["capture_sha256"]
    assert run(store, export(a))["skipped"] == {"evidence_capture_missing": 1}
    assert rows(store, "source_publication", "corpus") == []


def test_per_record_copies_never_count_all_appearances_or_read_the_whole_register(recording):
    from sqlalchemy import event

    store, works, _ = recording
    run(store, export(appearance(1, works[0]), appearance(2, works[1])))
    one = step(export(appearance(1, works[0], revision=2), appearance(2, works[1])))
    seen = []
    with store.engine.begin() as conn:
        event.listen(conn, "before_cursor_execute", lambda c, cur, sql, *args: seen.append(sql))
        assert one.copy(conn, [works[0]], only=[works[0]]) == {works[0]}
        assert one.copy(conn, [works[0]], only=[works[0]]) == set()
        assert "failed" not in one.report
    reads = [
        s for s in seen if s.startswith("SELECT") and "source_publication" in s and "to_regclass" not in s
    ]
    assert reads and all("WHERE" in s and "count(" not in s.lower() for s in reads)
    assert not any("source_series_name" in s for s in seen)
