"""Where a record was published, and the series themselves, as the public reads them (M11b-02 stage 4:
api.series, the routes in api.v1 and api.site, and what the change feed still tells of a publication).

The series, records and publications here are made up."""

import json

import pytest
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import mcp_call
from test_postgres_changes import surfaces as surfaces
from test_postgres_series_publishing import (
    COPY,
    GAZETTE,
    OLD,
    REPORTS,
    a_series,
    appearance,
    edit,
    export,
    occ,
    public,
    rows,
    run,
    step,
    summary,
)

from operations.series import mirrored

pytestmark = pytest.mark.postgres

EMPTY, PROPOSED, REPORTED = "ng-made-up-empty", "ng-made-up-proposed", "ng-made-up-law-reports"


@pytest.fixture
def served(surfaces, monkeypatch):
    """Every public surface over a seeded catalogue, with recording switched off until a test starts it."""
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    monkeypatch.delenv("CHANGES_COLLECTION_FILTER", raising=False)
    store, client, headers = surfaces
    works = [s.id for s in store.load().sources if s.jurisdiction_id == "ng"][:4]
    assert len(works) == 4
    return store, client, headers, works


def register(**more):
    return {
        GAZETTE: a_series(relations=[(OLD, "succeeded_by"), (EMPTY, "split_into")]),
        OLD: a_series(name="Made-up Old Gazette"),
        COPY: a_series(duplicate_of=GAZETTE, name="Made-up Gazette (entered twice)"),
        EMPTY: a_series(name="Made-up Empty Gazette"),
        PROPOSED: a_series(checked=False, name="Made-up Withdrawn Gazette"),
        REPORTED: a_series(name="Made-up Law Reports") | {"kind": "law_report"},
        REPORTS: a_series(name="Made-up Reports"),
    } | more


def record(client, headers, work):
    answer = client.get(f"/api/v1/sources/{work}", headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def problem(answer):
    return {k: v for k, v in answer.json().items() if k != "request_id"}


def test_one_record_says_where_it_was_published_and_no_list_does(served):
    store, client, headers, works = served
    first, second = works[0], works[1]
    run(
        store,
        export(
            # A republication, with its link; an older one recorded under the duplicate's ID; one in a
            # law report, which is not shown in this version; one of the French edition alone; one of a
            # single text, not shown.
            appearance(1, first, facts={"name": "Made-up Gazette", "number": "12", "volume": "106",
                                        "issue": "extraordinary", "date": "2031-03-04", "pages": "3-4",
                                        "notice": "S.I. 4", "url": "https://gazette.example.org/12"}),
            appearance(2, first, COPY, facts={"number": "3", "date": "2030"}),
            appearance(3, first, REPORTED, facts={"number": "1", "date": "2029"}),
            appearance(4, first, OLD, facts={"number": "9"}) | {"scope": {"language": "fr"}},
            appearance(5, first, OLD, facts={"number": "10", "date": "2028"}) | {"scope": {"version": "v1"}},
            series=register(),
        ),
    )  # fmt: skip
    told = record(client, headers, first)["publications"]
    assert told == [
        {"series": {"id": GAZETTE, "name": "Made-up Gazette", "kind": "gazette"}, "number": "3",
         "date": "2030"},
        {"series": {"id": GAZETTE, "name": "Made-up Gazette", "kind": "gazette"}, "name": "Made-up Gazette",
         "number": "12", "volume": "106", "issue": "extraordinary", "date": "2031-03-04", "pages": "3-4",
         "notice": "S.I. 4", "url": "https://gazette.example.org/12"},
        {"series": {"id": OLD, "name": "Made-up Old Gazette", "kind": "gazette"}, "number": "9",
         "language": "fr"},
    ]  # fmt: skip
    # Absent, not empty, on a record with none; and never in a list, a search or the website's lists.
    assert "publications" not in record(client, headers, second)
    listed = client.get("/api/v1/sources", params={"jurisdiction": "ng", "limit": 100}, headers=headers)
    assert all("publications" not in item for item in listed.json()["items"])
    found = client.get("/api/v1/search", params={"q": "act", "jurisdiction": "ng"}, headers=headers)
    assert found.status_code == 200 and "publications" not in found.text
    # The website's record and the AI tool say the same.
    assert client.get(f"/site/v1/sources/{first}").json()["publications"] == told
    assert mcp_call(client, "get_source", {"source_id": first}, headers)["publications"] == told
    assert "publications" not in client.get("/site/v1/sources", params={"jurisdiction": "ng"}).text


def test_a_tied_publication_shows_no_link_of_its_own_and_a_held_record_shows_nothing(served):
    from test_postgres_series_publishing import printed

    store, client, headers, works = served
    what = export(
        appearance(1, works[0], tied=True, url=True),
        appearance(2, works[1], facts={"number": "7", "url": "https://gazette.example.org/7"}),
        series=register(),
    )
    run(store, what, approved={works[0]: printed()})
    [tied] = record(client, headers, works[0])["publications"]
    assert tied == {"series": {"id": GAZETTE, "name": "Made-up Gazette", "kind": "gazette"},
                    "name": "Made-up Gazette", "number": "12", "date": "2031-03-04", "pages": "3-4"}  # fmt: skip
    assert record(client, headers, works[1])["publications"][0]["url"] == "https://gazette.example.org/7"
    # Held back (names withheld): nothing of where it was published is shown, though the record is public.
    run(store, what, approved={works[0]: printed()}, held={works[1]: "names_withheld"})
    assert "publications" not in record(client, headers, works[1])
    # A hold written since the last copy hides it at once, whatever rows are left.
    with store.engine.begin() as conn:
        from sqlalchemy import text

        from changes.record import namespace

        hold = namespace(conn).qualified(conn, "changes", "series_hold")
        conn.execute(
            text(f"INSERT INTO {hold} (work_id, reason, since_revision) VALUES (:w, 'privacy_hold', 0)"),
            {"w": works[0]},
        )
    assert "publications" not in record(client, headers, works[0])
    assert client.get(f"/api/v1/series/{GAZETTE}", headers=headers).status_code == 404


def test_a_series_is_public_only_while_checked_shown_and_holding_a_public_record(served):
    store, client, headers, works = served
    run(
        store,
        export(
            appearance(1, works[0]),
            appearance(2, works[1], OLD),
            appearance(3, works[2], REPORTED),
            appearance(4, works[3], COPY),
            series=register(),
        ),
    )
    listed = client.get("/api/v1/series", params={"jurisdiction": "ng"}, headers=headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert [s["id"] for s in items] == [GAZETTE, OLD]
    gazette = items[0]
    assert gazette == {
        "id": GAZETTE, "name": "Made-up Gazette", "kind": "gazette", "jurisdiction_id": "ng",
        "lifecycle": "active", "publisher": "Made-up Printer", "languages": ["en"],
        "names": [{"name": "Made-up Gazette", "language": "en", "role": "current"}],
        # The relation to a series with no public record is left out: its name is not public.
        "relations": [{"kind": "succeeded_by", "series": {"id": OLD, "name": "Made-up Old Gazette",
                                                          "kind": "gazette"}}],
    }  # fmt: skip
    one = client.get(f"/api/v1/series/{GAZETTE}", headers=headers)
    assert one.status_code == 200 and one.json() == gazette
    # Nothing is counted (D13): no figure says how much of a series is held.
    assert not {"count", "records", "total", "linked", "unlinked"} & set(gazette)
    # Unknown, never checked, a duplicate, empty, of a kind not shown: one answer, word for word.
    refused = [
        problem(client.get(f"/api/v1/series/{series_id}", headers=headers))
        for series_id in ("ng-made-up-unknown", PROPOSED, COPY, EMPTY, REPORTED)
    ]
    assert all(r == refused[0] for r in refused) and refused[0]["status"] == 404
    assert refused[0]["code"] == "unavailable" and "series" in refused[0]["detail"]
    # The website's routes mirror them, with the place's name.
    site = client.get("/site/v1/series", params={"jurisdiction": "ng"}).json()
    assert site["items"] == items and site["jurisdiction_id"] == "ng" and site["jurisdiction_name"]
    assert client.get(f"/site/v1/series/{GAZETTE}").json() == gazette | {
        "jurisdiction_name": site["jurisdiction_name"]
    }
    missing = [problem(client.get(f"/site/v1/series/{s}")) for s in ("ng-made-up-unknown", COPY, EMPTY)]
    assert all(m == missing[0] for m in missing) and missing[0]["status"] == 404
    assert client.get("/site/v1/series").status_code == 400  # a place is needed: no list of everything
    assert client.get("/api/v1/series", headers=headers).status_code == 400
    assert client.get("/api/v1/series", params={"jurisdiction": "NG!"}, headers=headers).status_code == 400
    assert client.get("/api/v1/series", params={"jurisdiction": "rw"}, headers=headers).json() == {
        "items": []
    }
    assert client.get(f"/api/v1/series/{GAZETTE}").status_code == 401  # the keyed surface needs a key


def test_a_series_page_lists_its_public_records_and_never_counts_them(served, monkeypatch):
    """M11-34: by the latest printed date, a page at a time; a held or withdrawn record is left out at once."""
    store, client, _, works = served
    dated = lambda day: {"number": "1", "date": day}  # noqa: E731
    what = export(
        appearance(1, works[0], facts=dated("2030-01-02")),
        appearance(2, works[1], COPY, facts=dated("2031")),  # recorded under the duplicate
        appearance(3, works[2], facts={"number": "4"}),
        appearance(4, works[2], facts=dated("2029-05-06")),  # twice in the series, listed once
        appearance(5, works[3], OLD, facts=dated("2032")),
        series=register(),
    )
    run(store, what)

    def listed(series=GAZETTE, **params):
        return client.get(f"/site/v1/series/{series}/records", params=params)

    answer = listed().json()
    assert set(answer) == {"page", "more", "items"} and answer["more"] is False
    assert [i["id"] for i in answer["items"]] == [works[1], works[0], works[2]]
    assert all("publications" not in item for item in answer["items"])
    assert [i["appearance"] for i in answer["items"]] == [
        dated("2031"),
        dated("2030-01-02"),
        dated("2029-05-06"),
    ]  # the latest issue, as printed
    assert [i["id"] for i in listed(OLD).json()["items"]] == [works[3]]
    monkeypatch.setattr("api.site.PAGE_SIZE", 2)
    assert [listed().json()["more"], listed(page=2).json()["more"]] == [True, False]
    assert [i["id"] for i in listed(page=2).json()["items"]] == [works[2]]
    assert listed(page=26).status_code == 400 and listed(limit=100).status_code == 400
    edit(store, public(works[1], False))
    run(store, what, held={works[0]: "names_withheld"})
    assert [i["id"] for i in listed().json()["items"]] == [works[2]]
    # A series that is not public, unknown or a duplicate is told no differently from any other.
    refused = {i: listed(i) for i in (COPY, EMPTY, PROPOSED, "ng-nothing-like-it")}
    assert {a.status_code for a in refused.values()} == {404}
    assert len({json.dumps(problem(a)) for a in refused.values()}) == 1
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    assert listed().status_code == 404


def test_series_that_are_not_public_take_no_place_in_the_list(served, monkeypatch):
    """W18: more empty series than a list holds, named before the one that is public, and more records
    out of public view than are read at a time before the one that is public. The list and the series
    are what they would be without them."""
    from api import series as public_series

    monkeypatch.setattr(public_series, "MAX_SERIES", 3)
    monkeypatch.setattr(public_series, "CANDIDATES", 1)
    store, client, headers, works = served
    empty = {f"ng-a-made-up-empty-{n}": a_series(name=f"Made-up Empty {n}") for n in range(7)}
    late = "ng-z-made-up-late"
    run(
        store,
        export(
            *(appearance(n + 1, work, late) for n, work in enumerate(sorted(works))),
            series=register(**empty) | {late: a_series(name="Made-up Late Gazette")},
        ),
    )
    # Every record of the series but its last leaves public view before any run.
    for work in sorted(works)[:-1]:
        edit(store, public(work, False))
    listed = client.get("/api/v1/series", params={"jurisdiction": "ng"}, headers=headers)
    assert [s["id"] for s in listed.json()["items"]] == [late]
    assert client.get(f"/api/v1/series/{late}", headers=headers).status_code == 200


def test_empty_and_unknown_series_take_the_same_queries(served):
    """W18. A checked but empty series should need no per-record query, even for a picker."""
    from datetime import UTC, datetime

    from sqlalchemy import event

    from api.repositories import LegacyRepository
    from api.series import Series, SeriesUnavailable
    from changes import series

    store, _, _, works = served
    run(store, export(appearance(1, works[0]), series=register()))
    with store.engine.connect() as conn:
        queries = []
        event.listen(conn, "before_cursor_execute", lambda c, cur, sql, *args: queries.append(sql))

        def compare(series_id):
            reader = Series(LegacyRepository(conn), datetime.now(UTC))
            queries.clear()
            with pytest.raises(SeriesUnavailable):
                reader.one(series_id)
            detail = list(queries)
            queries.clear()
            assert series.public(conn, [series_id]) == {}
            return detail, list(queries)

        assert compare(EMPTY) == compare("ng-no-such-gazette")


def test_a_series_stops_being_public_with_its_last_public_record_before_any_run(served):
    store, client, headers, works = served
    run(store, export(appearance(1, works[0], OLD), series=register()))
    assert client.get(f"/api/v1/series/{OLD}", headers=headers).status_code == 200
    # The record leaves public view; no publishing run has copied the series since.
    edit(store, public(works[0], False))
    assert rows(store, "source_publication", "corpus")
    assert client.get(f"/api/v1/series/{OLD}", headers=headers).status_code == 404
    assert client.get("/api/v1/series", params={"jurisdiction": "ng"}, headers=headers).json() == {
        "items": []
    }
    assert client.get(f"/site/v1/series/{OLD}").status_code == 404


@pytest.mark.parametrize("route", ["one", "list"])
def test_the_site_names_no_series_that_stopped_being_public_while_it_answered(served, monkeypatch, route):
    """W20: the series' last public record leaves public view after the answer is read and before its
    first byte. The answer is not sent."""
    from api.catalogue import LegacyCatalogue

    store, client, headers, works = served
    run(store, export(appearance(1, works[0], OLD), series=register()))
    name = "series" if route == "one" else "series_of"
    real, calls = getattr(LegacyCatalogue, name), []

    def read_then_withdrawn(self, *args, **kwargs):
        found = real(self, *args, **kwargs)
        if not calls:
            calls.append(1)
            edit(store, public(works[0], False))
        return found

    monkeypatch.setattr(LegacyCatalogue, name, read_then_withdrawn)
    address = f"/site/v1/series/{OLD}" if route == "one" else "/site/v1/series?jurisdiction=ng"
    answer = client.get(address)
    assert answer.status_code == 503 and "Made-up Old Gazette" not in answer.text
    again = client.get(address)
    assert (again.status_code == 404) if route == "one" else (again.json()["items"] == [])


def test_the_filter_switch_hides_the_series_routes_and_leaves_the_record(served, monkeypatch):
    store, client, headers, works = served
    run(store, export(appearance(1, works[0]), series=register()))
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    hidden = client.get(f"/api/v1/series/{GAZETTE}", headers=headers)
    assert hidden.status_code == 404 and hidden.json()["code"] == "not_found_route"
    assert client.get("/api/v1/series", params={"jurisdiction": "ng"}, headers=headers).status_code == 404
    assert client.get(f"/site/v1/series/{GAZETTE}").status_code == 404
    assert client.get("/site/v1/series", params={"jurisdiction": "ng"}).json()["items"] == []
    assert record(client, headers, works[0])["publications"]
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "on")
    assert client.get(f"/api/v1/series/{GAZETTE}", headers=headers).status_code == 200


def test_a_link_at_a_retrieval_mirror_is_never_published(served):
    store, client, headers, works = served
    assert mirrored("https://www.mirror.example.org/a.pdf", {"mirror.example.org"})
    assert mirrored("https://files.mirror.example.org/a.pdf", {"mirror.example.org"})
    assert not mirrored("https://notmirror.example.org/a.pdf", {"mirror.example.org"})
    assert not mirrored(None, {"mirror.example.org"}) and not mirrored("https://a.example.org/", {""})
    what = export(
        appearance(1, works[0], facts={"number": "12", "url": "https://files.mirror.example.org/12.pdf"}),
        appearance(2, works[0], facts={"number": "13", "url": "https://gazette.example.org/13.pdf"}),
        series=register(),
    )
    one = step(what)
    one.mirrors = frozenset({"mirror.example.org"})
    one.safety(store.engine)
    report = one.finish(store.engine)
    assert report["skipped"] == {"link_at_a_retrieval_mirror": 1}
    told = {p["number"]: p.get("url") for p in record(client, headers, works[0])["publications"]}
    assert told == {"12": None, "13": "https://gazette.example.org/13.pdf"}


# --- recording, on from the first write -------------------------------------------------------------


def changes(client, work=None):
    answer = client.get("/api/changes", params={"work": work} if work else {})
    assert answer.status_code == 200, answer.text
    return answer.json()["events"]


def corrections(client, work):
    return [e for e in changes(client, work) if e["event_type"] == "metadata_corrected"]


@pytest.fixture
def recorded(served, monkeypatch):
    """Recording as it is unless switched off: on, its start written by the first run."""
    store, client, headers, works = served
    monkeypatch.delenv("CHANGES_COLLECTION_RECORDING", raising=False)
    one = step(export(series=register()))
    one.safety(store.engine)
    one.finish(store.engine)
    assert [w["kind"] for w in rows(store, "series_window")] == ["start"]
    told = one.window(store.engine)["recording"]
    assert told["on"] and told["start_at"] and told["start_revision"] >= 0 and told["gap_since"] is None
    return store, client, headers, works


def test_recording_is_on_unless_switched_off_and_a_new_publication_is_news(recorded):
    store, client, headers, works = recorded
    work = works[0]
    assert corrections(client, work) == []
    run(store, export(appearance(1, work), series=register()))
    [said] = corrections(client, work)
    assert said["changed_fields"] == ["publications"] and "publications" in said["summary"]
    assert said["previous"] == {}
    # The website's card names the field in plain words.
    recent = client.get("/site/v1/changes/recent", params={"work": work}).json()["events"]
    assert "Where it was published" in str(recent)
    # The same publishing again says nothing more.
    run(store, export(appearance(1, work), series=register()))
    assert len(corrections(client, work)) == 1


def test_a_publication_withdrawn_in_confidence_is_no_longer_told_to_anyone(recorded):
    store, client, headers, works = recorded
    work = works[0]
    run(store, export(appearance(1, work), series=register()))
    [said] = corrections(client, work)
    by_id = f"/api/changes/{said['event_id']}"
    assert client.get(by_id).status_code == 200
    before = len(changes(client))
    run(store, export(series=register(), confidential=[(1, work)]))
    assert corrections(client, work) == []
    assert client.get(by_id).status_code == 404
    assert client.get(f"/site/v1/changes/{said['event_id']}").status_code == 404
    assert client.get(f"/api/v1/changes/{said['event_id']}", headers=headers).status_code == 404
    # Nothing new was said either: the withdrawal itself is not news.
    assert len(changes(client)) == before - 1
    assert "publications" not in record(client, headers, work)
    assert occ(1) not in client.get("/api/changes").text


def test_a_correction_that_also_named_a_publication_is_told_without_it(recorded):
    store, client, headers, works = recorded
    work = works[0]
    one = step(export(appearance(1, work), series=register()))
    one.safety(store.engine)
    # The record's own correction and its new publication, in one write: one change naming both.
    edit(store, summary(work, "A made-up correction."), one.copy)
    [said] = corrections(client, work)
    assert said["changed_fields"] == ["publications", "summary"]
    run(store, export(series=register(), confidential=[(1, work)]))
    [left] = corrections(client, work)
    assert left["event_id"] == said["event_id"]
    assert left["changed_fields"] == ["summary"] and "publications" not in left["summary"]


def test_what_was_told_of_a_record_before_it_was_held_stays_untold_after_the_hold_ends(recorded):
    store, client, headers, works = recorded
    work = works[0]
    what = export(appearance(1, work), series=register())
    run(store, what)
    assert len(corrections(client, work)) == 1
    run(store, what, held={work: "names_withheld"})
    assert corrections(client, work) == [] and "publications" not in record(client, headers, work)
    # The hold ends: the publication is shown again, nothing is said, and the old news stays untold.
    run(store, what)
    assert corrections(client, work) == []
    assert len(record(client, headers, work)["publications"]) == 1
    # A publication recorded after the hold is news as any other.
    run(store, export(appearance(1, work), appearance(2, work, OLD), series=register()))
    [said] = corrections(client, work)
    assert said["changed_fields"] == ["publications"]


def test_one_of_two_publications_withdrawn_in_confidence_leaves_the_news_of_the_other(recorded):
    store, client, headers, works = recorded
    work = works[0]
    run(store, export(appearance(1, work), appearance(2, work, OLD), series=register()))
    [said] = corrections(client, work)
    run(store, export(appearance(2, work, OLD), series=register(), confidential=[(1, work)]))
    [left] = corrections(client, work)
    assert left["event_id"] == said["event_id"] and left["changed_fields"] == ["publications"]
    assert [p["series"]["id"] for p in record(client, headers, work)["publications"]] == [OLD]
