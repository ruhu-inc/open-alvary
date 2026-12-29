"""Changes by the series their record was published in (M11b-02 stage 5): the ``collection`` filter of
the feed, a change's ``collections``, monitors and packs that follow a series, and the one test of what
may still be told, asked again at each read and send.

The series, records and publications here are made up."""

import json
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import mcp_call
from test_postgres_series_publishing import (
    COPY,
    GAZETTE,
    OLD,
    REPORTS,
    a_series,
    appearance,
    edit,
    events,
    export,
    public,
    rows,
    run,
    step,
    summary,
)
from test_postgres_watches import person
from test_postgres_watches import world as world

from accounts.store import AccountError
from api.main import create_app
from api.service import create_service
from changes import digests, series, webhooks, worker
from changes.feed import Feed, Filters, Tokens
from changes.watches import SERIES_GONE

pytestmark = pytest.mark.postgres

EMPTY, PROPOSED, REPORTED = "ng-made-up-empty", "ng-made-up-proposed", "ng-made-up-law-reports"
NAME, OLD_NAME = "Made-up Gazette", "Made-up Old Gazette"
WORDS = (
    "You will hear about changes to records that Open Alvary holds and has linked to this series, from"
    " {since}. Not every issue is held, and not every record is linked yet. The first historic link to a"
    " record already public when recording began sends no alert. Changes to a whole place's coverage are not included."
)


def register(**more):
    return {
        GAZETTE: a_series(),
        OLD: a_series(name=OLD_NAME),
        EMPTY: a_series(name="Made-up Empty Gazette"),
        PROPOSED: a_series(checked=False, name="Made-up Withdrawn Gazette"),
        REPORTED: a_series(name="Made-up Law Reports") | {"kind": "law_report"},
        REPORTS: a_series(name="Made-up Reports"),
    } | more


@pytest.fixture
def followed(world, monkeypatch):
    """The public service and the monitors over one seeded catalogue, recording by series begun and the
    matcher started: (store, client, accounts, watches, works)."""
    for name in (
        "PUBLIC_DOMAIN",
        "ALVARY_ADMISSION_CONFIG",
        "ALVARY_SITE_ADMISSION_CONFIG",
        "ALVARY_FEED_KEYS",
        "ALVARY_RUNTIME_MODE",
        "CHANGES_COLLECTION_RECORDING",
        "CHANGES_COLLECTION_FILTER",
    ):
        monkeypatch.delenv(name, raising=False)
    store, accounts, watches = world
    one = step(export(series=register()))
    one.safety(store.engine)
    one.finish(store.engine)
    assert [w["kind"] for w in rows(store, "series_window")] == ["start"]
    assert worker.match(accounts) == 0  # the first pass starts at the end
    works = [s.id for s in store.load().sources if s.jurisdiction_id == "ng"][:4]
    return store, TestClient(create_service(store=store)), accounts, watches, works


def feed(client, path="/api/changes", **filters):
    answer = client.get(path, params=filters)
    assert answer.status_code == 200, answer.text
    return answer.json()["events"]


def kinds(events):
    return [(e["event_type"], e["work"] and e["work"]["id"]) for e in events]


def refusal(client, path="/api/changes", **filters):
    answer = client.get(path, params=filters)
    return answer.status_code, {k: v for k, v in answer.json().items() if k != "request_id"}


def inbox(watches, owner, organisation):
    return watches.inbox(owner, organisation, "https://open.example.org")["items"]


def test_the_feed_is_read_by_series_and_a_change_names_the_series_it_is_in(followed):
    store, client, _, _, works = followed
    first, second = works[0], works[1]
    run(store, export(appearance(1, first), series=register()))
    edit(store, summary(first, "A later correction of the record in the series."))
    edit(store, summary(second, "A correction of a record in no series."))
    by_series = feed(client, collection=GAZETTE)
    assert kinds(by_series) == [("metadata_corrected", first)] * 2
    assert by_series[0]["changed_fields"] == ["publications"]
    for event in by_series:
        assert event["collections"] == [{"id": GAZETTE, "name": NAME, "kind": "gazette"}]
    # The other record's change names no series, and the filter adds to the others: both must hold.
    [other] = [e for e in feed(client) if e["work"]["id"] == second]
    assert other["collections"] == []
    assert feed(client, collection=GAZETTE, work=second) == []
    assert len(feed(client, collection=GAZETTE, jurisdiction="ng")) == 2
    # Every way the log is read takes the filter and answers the same changes.
    wanted = [e["event_id"] for e in by_series]
    assert [e["event_id"] for e in feed(client, "/site/v1/changes", collection=GAZETTE)] == wanted
    recent = feed(client, "/api/changes/recent", collection=GAZETTE)
    assert sorted(e["event_id"] for e in recent) == sorted(wanted)
    for path in ("/api/changes/feed.atom", "/api/changes/feed.rss"):
        body = client.get(path, params={"collection": GAZETTE})
        assert body.status_code == 200 and all(event_id in body.text for event_id in wanted)
        assert second not in body.text
    # A page of one, continued: no change lost or told twice.
    paged, cursor = [], None
    while True:
        answer = client.get(
            "/api/changes",
            params={"collection": GAZETTE, "limit": 1} | ({"cursor": cursor} if cursor else {}),
        ).json()
        paged += [e["event_id"] for e in answer["events"]]
        cursor = answer.get("next_cursor")
        if not answer["has_more"]:
            break
    assert paged == wanted


def test_a_series_that_is_not_public_is_refused_in_the_same_words_whatever_the_reason(followed):
    store, client, _, watches, works = followed
    run(
        store,
        export(
            appearance(1, works[0]),
            appearance(2, works[1], REPORTED),
            appearance(3, works[2], PROPOSED),
            series=register(**{COPY: a_series(duplicate_of=GAZETTE, name="Made-up Gazette (entered twice)")}),
        ),
    )
    assert refusal(client, collection=GAZETTE)[0] == 200
    refused = [refusal(client, collection=s) for s in (EMPTY, PROPOSED, REPORTED, COPY, "ng-made-up-no-such")]
    assert refused[0][0] == 400 and refused[0][1]["code"] == "invalid_filter"
    assert all(answer == refused[0] for answer in refused)
    assert refusal(client, "/api/changes/feed.atom", collection=EMPTY)[1] == refused[0][1]
    # A monitor is refused as the feed is.
    accounts = watches.accounts
    owner, organisation = person(accounts, "amina")
    said = set()
    for refused_id in (EMPTY, PROPOSED, REPORTED, COPY, "ng-made-up-no-such"):
        with pytest.raises(AccountError) as error:
            watches.create(owner, organisation, {"name": "x", "filters": {"collection": [refused_id]}})
        said.add((error.value.code, str(error.value)))
    assert len(said) == 1 and next(iter(said))[0] == "invalid_filter"


def test_change_coverage_says_since_when_and_counts_nothing(followed, monkeypatch):
    store, client, _, _, works = followed
    told = client.get("/api/change-coverage").json()
    assert "collection" in told["supported_filters"]
    [start] = rows(store, "series_window")
    assert told["collection_filter_since_revision"] == start["from_revision"]
    assert told["collection_filter_since"] and told["collection_filter_gaps"] == []
    # The emergency stop declares a gap, which is said; the start does not move.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    edit(store, summary(works[0], "Written while recording is off."))
    monkeypatch.delenv("CHANGES_COLLECTION_RECORDING")
    edit(store, summary(works[0], "Written after it is on again."))
    after = client.get("/api/change-coverage").json()
    [gap] = after["collection_filter_gaps"]
    assert gap["to"] and gap["from_revision"] <= gap["to_revision"]
    assert after["collection_filter_since"] == told["collection_filter_since"]
    # With the filter off the feed refuses it, the coverage no longer offers it, and no change names a series.
    run(store, export(appearance(1, works[0]), series=register()))
    assert feed(client, collection=GAZETTE)[0]["collections"]
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    status, problem = refusal(client, collection=GAZETTE)
    assert status == 400 and problem["code"] == "unsupported_filter"
    assert "collection" not in client.get("/api/change-coverage").json()["supported_filters"]
    assert all(e["collections"] == [] for e in feed(client))


def test_a_record_moved_to_another_series_is_told_to_both_and_names_only_where_it_is(followed):
    store, client, _, _, works = followed
    work = works[0]
    # Another record stays in the gazette, so the gazette stays a series that can be asked for.
    run(store, export(appearance(1, work), appearance(2, works[1]), series=register()))
    run(store, export(appearance(1, work, OLD, revision=2), appearance(2, works[1]), series=register()))
    moved = feed(client, collection=GAZETTE)[-1]
    assert moved["changed_fields"] == ["publications"] and moved["previous"] == {}
    assert moved["collections"] == [{"id": OLD, "name": OLD_NAME, "kind": "gazette"}]
    assert feed(client, collection=OLD)[-1]["event_id"] == moved["event_id"]
    # Asked for both series, it is one change.
    both = client.get("/api/changes", params=[("collection", GAZETTE), ("collection", OLD)]).json()["events"]
    assert [e["event_id"] for e in both].count(moved["event_id"]) == 1


def test_a_series_recorded_twice_is_the_series_it_duplicates_both_ways(followed):
    store, client, accounts, watches, works = followed
    work = works[0]
    owner, organisation = person(accounts, "amina")
    run(store, export(appearance(1, work, OLD), series=register()))
    watch = watches.create(owner, organisation, {"name": "Old", "filters": {"collection": [OLD]}})
    token = client.get("/api/changes", params={"collection": OLD}).json()["resume_token"]
    # A reviewer finds that the old gazette and the gazette are one series: the publication keeps its ID.
    merged = register(**{OLD: a_series(duplicate_of=GAZETTE, name=OLD_NAME)})
    run(store, export(appearance(1, work, OLD), series=merged))
    edit(store, summary(work, "A correction after the two were found to be one."))
    under_real = feed(client, collection=GAZETTE)
    # The news recorded under the duplicate's ID is read under the real series, and named as it.
    assert len(under_real) == 2
    assert all(e["collections"] == [{"id": GAZETTE, "name": NAME, "kind": "gazette"}] for e in under_real)
    # Resolving a duplicate is not news of the record.
    assert [e["changed_fields"] for e in under_real] == [["publications"], ["summary"]]
    # Nor is moving its publications to the real series, which the workbench does with that decision (M11-32).
    before = len(events(store))
    run(store, export(appearance(1, work, GAZETTE, revision=2), series=merged))
    assert len(events(store)) == before
    assert [r["series_id"] for r in rows(store, "source_publication", "corpus")] == [GAZETTE]
    # A new filter on the duplicate is refused; a token issued for it before, and a saved monitor, go on.
    assert refusal(client, collection=OLD)[0] == 400
    resumed = client.get("/api/changes", params={"collection": OLD, "resume_token": token})
    assert [e["event_id"] for e in resumed.json()["events"]] == [under_real[-1]["event_id"]]
    assert worker.match(accounts) == 1
    [item] = inbox(watches, owner, organisation)
    assert item["event"]["event_id"] == under_real[-1]["event_id"]
    assert "collection" in item["match_reasons"]["matched"]
    [listed] = watches.listing(owner, organisation)["watches"]
    assert listed["id"] == watch["id"] and listed["filters"]["collection"] == [OLD]
    assert listed["collections"] == [
        {"id": GAZETTE, "name": NAME, "kind": "gazette", "jurisdiction_id": "ng"}
    ]
    assert SERIES_GONE not in listed["notices"]


def test_the_matcher_and_the_feed_select_the_same_changes(followed):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    run(store, export(appearance(1, works[0]), appearance(2, works[1], OLD), series=register()))
    start = client.get("/api/changes", params={"collection": GAZETTE, "start": "now"}).json()["resume_token"]
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    edit(store, summary(works[0], "In the gazette."))
    edit(store, summary(works[1], "In the old gazette."))
    edit(store, summary(works[2], "In no series."))
    run(store, export(appearance(1, works[0]), appearance(2, works[1], OLD), appearance(3, works[2]),
                      series=register()))  # fmt: skip
    worker.match(accounts)
    matched = sorted(i["event"]["event_id"] for i in inbox(watches, owner, organisation))
    served = client.get("/api/changes", params={"collection": GAZETTE, "resume_token": start}).json()
    assert matched == sorted(e["event_id"] for e in served["events"]) and len(matched) == 2
    assert {i["event"]["work"]["id"] for i in inbox(watches, owner, organisation)} == {works[0], works[2]}


def test_many_filters_select_the_same_changes_as_served_in_the_feed_and_in_monitors(followed, monkeypatch):
    """M11-T11 to its end (R13): each change projected as readers see it, with fields and publications hidden
    since, a record withdrawn and a hold on names, under filters of every dimension, series included."""
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    monkeypatch.setattr("changes.watches.plan_limits", lambda _: {"watches": 500, "digest": "daily"})
    one, two, three, four = works
    everywhere = [appearance(1, one), appearance(2, two, OLD), appearance(3, three), appearance(4, one, OLD)]
    run(store, export(*everywhere, series=register()))
    rng = random.Random(13)
    choices = {
        "collection": [GAZETTE, OLD], "jurisdiction": sorted({j.id for j in store.load().jurisdictions})[:2] + ["ng"], "work": works,
        "type": ["metadata_corrected", "withdrawal", "rights_changed"], "class": ["act", "judgment"],
        "q": ["harbour", "publications", "gazette", "corrected", "made-up"],
    }  # fmt: skip
    filters = [
        {},
        *({"q": [word]} for word in choices["q"]),
        *({"collection": [c]} for c in choices["collection"]),
    ]
    for _ in range(60):
        chosen = rng.sample(sorted(choices), rng.randrange(1, 4))
        filters.append({k: rng.sample(choices[k], 1 if k == "q" else rng.randrange(1, 3)) for k in chosen})
    filters = [{k: v[0] if k == "q" else v for k, v in f.items()} for f in filters]
    asked, tokens = {}, {}
    for n, values in enumerate(filters):
        values = values or {"jurisdiction": ["ng"]}
        made = watches.create(owner, organisation, {"name": f"m{n}", "filters": values})
        started = client.get("/api/changes", params=values | {"start": "now"})
        asked[made["id"]], tokens[made["id"]] = values, started.json()["resume_token"]

    def retitle(corpus):
        next(s for s in corpus.sources if s.id == one).title = "Made-up Harbour Dues Act"

    # A title and the publications in one correction, whose publications are then withdrawn in confidence.
    edit(store, retitle, hook=step(export(*everywhere, appearance(5, one), series=register())).copy)
    for work, words in (
        (one, "Harbour dues."),
        (two, "Corrected dues."),
        (three, "The gazette's."),
        (four, "None."),
    ):
        edit(store, summary(work, words))
    run(store, export(*everywhere, series=register(), confidential=[(5, one)]))
    edit(store, public(four, False))
    run(
        store, export(*everywhere, series=register(), confidential=[(5, one)]), held={three: "names_withheld"}
    )
    edit(store, summary(two, "Made-up words, corrected again."))
    worker.match(accounts)
    with accounts.engine.connect() as conn:
        matched = {watch: set() for watch in asked}
        for row in conn.execute(text(f"SELECT watch_id, event_id FROM {accounts._t(conn, 'inbox_item')}")):
            matched[row.watch_id].add(str(row.event_id))
    sizes = set()
    for watch, values in asked.items():
        served = {e["event_id"] for e in feed(client, limit=100, resume_token=tokens[watch], **values)}
        assert matched[watch] == served, values
        sizes.add(len(served))
    assert {0, 1} < sizes and max(sizes) >= 4  # they did tell the changes apart


def test_ten_thousand_changes_as_projected_are_matched_as_served(followed, monkeypatch):
    """M11-T11 whole (F20): ten thousand changes, each one projected as readers see it, under filters that
    join every dimension at once, the authority before and after among them. Each is a copy of a change that
    was really published here, of a record since corrected, withdrawn or held, with its own authority, language
    and words."""
    store, _, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    monkeypatch.setattr("changes.watches.plan_limits", lambda _: {"watches": 500, "digest": "daily"})
    one, two, three, four = works
    everywhere = [appearance(1, one), appearance(2, two, OLD), appearance(3, three), appearance(4, one, OLD)]
    run(store, export(*everywhere, series=register()))
    with accounts.engine.connect() as conn:
        reader = Feed(conn, None)
        issuers = sorted(a["id"] for places in reader.authorities().values() for a in places)[:3]
    assert len(issuers) > 1
    languages = sorted(language.id for language in store.load().languages)[:2]
    choices = {
        "collection": [GAZETTE, OLD], "jurisdiction": ["ng"], "work": works, "class": ["act", "judgment"],
        "type": ["metadata_corrected", "withdrawal", "rights_changed"], "language": languages,
        "issuer": issuers, "q": ["harbour", "water", "corrected"],
    }  # fmt: skip
    rng = random.Random(20)
    begun, tokens = {}, Tokens({"made-up": b"x" * 32}, "made-up")
    for n in range(24):
        chosen = sorted(choices) if n < 3 else rng.sample(sorted(choices), rng.randrange(1, 5))
        values = {
            k: rng.sample(choices[k], rng.randrange(1, len(choices[k]) + 1)) for k in chosen if k != "q"
        }
        if "q" in chosen:
            values["q"] = rng.choice(choices["q"])
        values = values if len(values) > 1 or "q" not in values else values | {"jurisdiction": ["ng"]}
        watch = watches.create(owner, organisation, {"name": f"m{n}", "filters": values})["id"]
        filters = Filters.parse({k: v if isinstance(v, list) else [v] for k, v in values.items()})
        with accounts.engine.connect() as conn:
            begun[watch] = filters, Feed(conn, tokens).page(filters, start_now=True)["resume_token"]
    for work in works:
        edit(store, summary(work, "Harbour dues, corrected."))
    edit(store, public(four, False))
    run(store, export(*everywhere, series=register()), held={three: "names_withheld"})
    with store.engine.begin() as conn:
        t = {n: accounts.namespace.qualified(conn, "changes", n) for n in ("change_event", "change_event_series", "change_event_series_support")}  # fmt: skip
        after = conn.scalar(text(f"SELECT min(start_revision) FROM {accounts._t(conn, 'watch')}"))
        real = list(
            conn.execute(
                text(f"SELECT * FROM {t['change_event']} WHERE publication_revision > :r"), {"r": after}
            ).mappings()
        )
        names = [c for c in real[0] if c not in ("committed_at", "series_writer")]
        kept = ("legal_effective", "payload")
        columns = ", ".join(f"CAST(:{c} AS jsonb)" if c in kept else f":{c}" for c in names)
        made, copies, at = [], [], max(r["publication_revision"] for r in real) + 1  # one publication
        for n in range(10_000):
            base, event_id = rng.choice(real), uuid.UUID(int=rng.getrandbits(128), version=4)
            payload = dict(base["payload"])
            if "summary" in payload:
                payload["summary"] = rng.choice(["Harbour dues.", "Water rates, corrected.", "Nothing much."])
            own = {
                "event_id": event_id, "logical_event_key": f"made-up-{n}", "language": rng.choice([*languages, None]),
                "issuer_id": rng.choice([*issuers, None]), "prev_issuer_id": rng.choice([*issuers, None]),
                "payload": json.dumps(payload), "legal_effective": base["legal_effective"] and json.dumps(base["legal_effective"]),
                "supersedes_event_id": None, "supersedes_revision": None, "event_revision": 1,
                "publication_revision": at,
            }  # fmt: skip
            made.append({c: base[c] for c in names} | own)
            copies.append({"new": event_id, "old": base["event_id"], "v": base["event_revision"]})
        conn.execute(text(f"INSERT INTO {t['change_event']} ({', '.join(names)}) VALUES ({columns})"), made)
        for table, more in (
            ("change_event_series", "series_id, role, publication_revision"),
            ("change_event_series_support", "series_id, occurrence_id, occurrence_revision"),
        ):
            told = more.replace("publication_revision", str(at))
            conn.execute(
                text(
                    f"INSERT INTO {t[table]} (event_id, event_revision, {more}) SELECT :new, 1, {told}"
                    f" FROM {t[table]} WHERE event_id = :old AND event_revision = :v"
                ),
                copies,
            )
    while worker.match(accounts):
        pass
    sizes = []
    with accounts.engine.connect() as conn:
        matched = {watch: set() for watch in begun}
        for row in conn.execute(text(f"SELECT watch_id, event_id FROM {accounts._t(conn, 'inbox_item')}")):
            matched[row.watch_id].add(str(row.event_id))
        for watch, (filters, start) in begun.items():
            served, where = set(), {"resume": start}
            while where:
                answer = Feed(conn, tokens).page(filters, 1000, **where)
                served |= {e["event_id"] for e in answer["events"]}
                where = {"cursor": answer["next_cursor"]} if answer.get("next_cursor") else None
            assert matched[watch] == served, filters
            sizes.append(len(served))
    assert max(sizes) > 1000 and len(set(sizes)) > 8, sizes  # and they told the changes apart


def test_what_may_no_longer_be_told_is_not_served_matched_shown_or_sent(followed):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    held, kept = works[0], works[1]
    what = export(appearance(1, held), appearance(2, kept), series=register())
    run(store, what)
    watch = watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    place = watches.create(owner, organisation, {"name": "Nigeria", "filters": {"jurisdiction": ["ng"]}})
    edit(store, summary(held, "Told while the record is in the series."))
    edit(store, summary(kept, "Told of the other record."))
    assert worker.match(accounts) == 4
    before = feed(client, collection=GAZETTE)
    assert {e["work"]["id"] for e in before} == {held, kept}
    told = next(e for e in before if e["work"]["id"] == held and e["changed_fields"] == ["summary"])
    with store.engine.connect() as conn:
        row = dict(
            conn.execute(
                text(
                    "SELECT * FROM " + series.tables(conn)["change_event"] + " WHERE event_id = CAST(:e AS uuid)"
                ),
                {"e": told["event_id"]},
            ).mappings().one()
        )  # fmt: skip
        assert webhooks._standing(conn, accounts, row, [watch["id"], place["id"]]) == [
            watch["id"],
            place["id"],
        ]
    # The record's names are withheld: nothing of it is read, matched or sent by the series.
    run(store, what, held={held: "names_withheld"})
    after = feed(client, collection=GAZETTE)
    assert {e["work"]["id"] for e in after} == {kept}
    assert told["event_id"] in [e["event_id"] for e in feed(client)]  # the change itself is still public
    assert all(e["collections"] == [] for e in feed(client, work=held))
    by_watch = {}
    for item in inbox(watches, owner, organisation):
        for name in [item["watch"]["name"], *(a["name"] for a in item["also"])]:
            by_watch.setdefault(name, set()).add(item["event"]["work"]["id"])
    assert by_watch == {"Gazette": {kept}, "Nigeria": {held, kept}}
    assert series.stands(store.engine.connect(), row, {"jurisdiction": ["ng"]})
    with store.engine.connect() as conn:
        assert not series.stands(conn, row, {"collection": [GAZETTE]})
        assert webhooks._standing(conn, accounts, row, [watch["id"], place["id"]]) == [place["id"]]
        assert webhooks._standing(conn, accounts, row, [watch["id"]]) == []
    edit(store, summary(held, "Corrected while held."))
    assert worker.match(accounts) == 1  # the place monitor alone
    # The hold ends. What was told up to it stays untold by the series; what comes after is told.
    run(store, what)
    edit(store, summary(held, "Corrected after the hold ended."))
    last = feed(client, collection=GAZETTE)
    assert [e["summary"] for e in last if e["work"]["id"] == held] == [last[-1]["summary"]]
    assert told["event_id"] not in [e["event_id"] for e in last]
    assert worker.match(accounts) == 2
    with store.engine.connect() as conn:
        assert not series.stands(conn, row, {"collection": [GAZETTE]})


def test_a_publication_withdrawn_in_confidence_takes_its_routes_and_leaves_the_others(followed):
    store, client, _, _, works = followed
    work = works[0]
    run(store, export(appearance(1, work), appearance(2, work, OLD), series=register()))
    edit(store, summary(work, "Told in both series."))
    assert len(feed(client, collection=GAZETTE)) == 2 and len(feed(client, collection=OLD)) == 2
    before = len(feed(client))
    run(store, export(appearance(2, work, OLD), series=register(), confidential=[(1, work)]))
    # Nothing rests on the gazette's publication any more; the old gazette's news stands, and names it alone.
    assert refusal(client, collection=GAZETTE)[0] == 400  # its last public record is gone from it
    still = feed(client, collection=OLD)
    assert len(still) == 2 and len(feed(client)) == before
    assert all([c["id"] for c in e["collections"]] == [OLD] for e in still)


def test_the_last_record_leaving_a_series_is_heard_by_those_who_follow_it(followed):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work = works[0]
    run(store, export(appearance(1, work), series=register()))
    watch = watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    token = client.get("/api/changes", params={"collection": GAZETTE, "start": "now"}).json()["resume_token"]
    # A correction: the record was in the old gazette all along.
    run(store, export(appearance(1, work, OLD, revision=2), series=register()))
    assert refusal(client, collection=GAZETTE)[0] == 400  # no new filter on a series with no public record
    resumed = client.get("/api/changes", params={"collection": GAZETTE, "resume_token": token}).json()
    [left] = resumed["events"]
    assert [c["id"] for c in left["collections"]] == [OLD]
    assert worker.match(accounts) == 1
    [item] = inbox(watches, owner, organisation)
    assert item["event"]["event_id"] == left["event_id"]
    [listed] = watches.listing(owner, organisation)["watches"]
    assert listed["collections"] == [] and SERIES_GONE in listed["notices"]
    assert GAZETTE not in json.dumps(listed["notices"]) and NAME not in json.dumps(listed["notices"])
    # The monitor can still be renamed; another series that is not public cannot be added to it.
    renamed = watches.update(
        owner, organisation, watch["id"], {"name": "Gazette (old)", "revision": listed["revision"]}
    )
    assert renamed["name"] == "Gazette (old)"
    with pytest.raises(AccountError):
        watches.update(
            owner, organisation, watch["id"],
            {"filters": {"collection": [GAZETTE, EMPTY]}, "revision": renamed["revision"]},
        )  # fmt: skip


def test_with_the_filter_off_series_monitors_pause_and_nothing_is_sent_for_that_time(followed, monkeypatch):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work = works[0]
    run(store, export(appearance(1, work), series=register()))
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    watches.create(owner, organisation, {"name": "Nigeria", "filters": {"jurisdiction": ["ng"]}})
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    assert worker.match(accounts) == 0  # the matcher notes the switch at the position it has reached
    edit(store, summary(work, "Corrected while the filter is off."))
    assert worker.match(accounts) == 1  # the place monitor is untouched
    [window] = [w for w in rows(store, "series_window") if w["kind"] == "filter_off"]
    assert window["to_revision"] is None
    by_name = {w["name"]: w for w in watches.listing(owner, organisation)["watches"]}
    assert any("switched off for now" in n for n in by_name["Gazette"]["notices"])
    assert by_name["Nigeria"]["notices"] == []
    # Recording went on: the routes are there, and are read again once the filter is on.
    monkeypatch.delenv("CHANGES_COLLECTION_FILTER")
    # The first write that finds the filter on again ends the period, before the matcher's next pass:
    # what is written from then on is matched (W08).
    edit(store, summary(work, "Corrected once the filter is on again."))
    [closed] = [w for w in rows(store, "series_window") if w["kind"] == "filter_off"]
    assert closed["to_revision"] is not None
    assert worker.match(accounts) == 2
    edit(store, summary(work, "Corrected after it is on."))
    assert worker.match(accounts) == 2
    matched = [i for i in inbox(watches, owner, organisation)
               if "Gazette" in [i["watch"]["name"], *(a["name"] for a in i["also"])]]  # fmt: skip
    assert sorted(i["event"]["summary"] for i in matched) == sorted(
        e["summary"] for e in feed(client, collection=GAZETTE)[-2:]
    )
    assert len(feed(client, collection=GAZETTE)) == 4  # the missed time is readable through the feed
    gazette = next(w for w in watches.listing(owner, organisation)["watches"] if w["name"] == "Gazette")
    assert any("was paused from" in n for n in gazette["notices"])
    # A signed, bounded replay covers the pause alone, even after more changes.
    response = client.get("/api" + gazette["missed_changes"])
    assert response.status_code == 200, response.text
    [missed] = response.json()["events"]
    assert missed["event_id"] == feed(client, collection=GAZETTE)[1]["event_id"]


def test_a_pack_offers_each_public_series_and_the_words_on_following_one_are_fixed(followed):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    run(store, export(appearance(1, works[0]), appearance(2, works[1], REPORTED), series=register()))
    [nigeria] = [p for p in watches.packs(owner, organisation)["packs"] if p["id"] == "ng"]
    offered = [m for m in nigeria["members"] if m["kind"] == "collection"]
    assert [(m["filters"], m["series_kind"], m["public_works"]) for m in offered] == [
        ({"collection": [GAZETTE]}, "gazette", None)
    ]
    assert offered[0]["name"].startswith(NAME)
    members = [{"name": m["name"], "filters": m["filters"]} for m in (nigeria["members"][0], offered[0])]
    looked = watches.pack_preview(owner, organisation, {"members": members})
    assert looked["fits"] and looked["quota"]["needs"] == 2
    made = watches.pack_create(owner, organisation, {"members": members, "consent": looked["consent"]})
    assert [w["filters"].get("collection") for w in made["watches"]] == [None, [GAZETTE]]
    # A change that both match is shown once.
    edit(store, summary(works[0], "Matched by the place and by the series."))
    assert worker.match(accounts) == 2
    [item] = inbox(watches, owner, organisation)
    assert len(item["also"]) == 1
    # The fixed words, with the day recording by series began.
    preview = watches.preview(owner, organisation, {"collection": [GAZETTE]}, "https://open.example.org")
    [start] = rows(store, "series_window")
    at = start["from_at"]
    assert preview["collection_notice"] == WORDS.format(
        since=f"{at.day} {series.MONTHS[at.month - 1]} {at.year}"
    )
    assert preview["collections"] == [
        {"id": GAZETTE, "name": NAME, "kind": "gazette", "jurisdiction_id": "ng"}
    ]
    assert preview["collection_filter_since"]
    assert series.FOLLOWING == WORDS


def test_an_ai_tool_reads_changes_by_series_as_the_feed_does(followed):
    store, client, _, _, works = followed
    run(store, export(appearance(1, works[0]), series=register()))
    edit(store, summary(works[1], "A correction of a record in no series."))
    tools = TestClient(create_app(store=store))  # the public API's AI tools, without a key
    told = mcp_call(tools, "list_changes", {"collection": [GAZETTE]})["events"]
    assert [e["event_id"] for e in told] == [e["event_id"] for e in feed(client, collection=GAZETTE)]
    assert told and all(e["collections"] == [{"id": GAZETTE, "name": NAME, "kind": "gazette"}] for e in told)
    # A series that may not be named is refused by the tool in the words the feed uses.
    answers = set()
    for series_id in (EMPTY, PROPOSED, REPORTED, "ng-no-such-series"):
        answer = tools.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_changes", "arguments": {"collection": [series_id]}},
            },
        ).json()
        answers.add(
            json.dumps(answer.get("error") or answer["result"], sort_keys=True).replace(series_id, "?")
        )
    assert len(answers) == 1 and "invalid_filter" in answers.pop()


def test_a_digest_lists_what_a_series_matched_only_while_it_may_be_told(followed):
    store, _, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    held, kept = works[0], works[1]
    what = export(appearance(1, held), appearance(2, kept), series=register())
    run(store, what)
    watches.create(
        owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}, "email": "weekly"}
    )
    edit(store, summary(held, "Told while the record is in the series."))
    edit(store, summary(kept, "Told of the other record."))
    assert worker.match(accounts) == 2
    window = {
        "person_id": owner,
        "cadence": "weekly",
        "window_start": datetime.now(UTC) - timedelta(days=1),
        "window_end": datetime.now(UTC) + timedelta(days=1),
    }

    def listed():
        with accounts.engine.connect() as conn:
            prepared = digests.prepare(accounts, watches, conn, "https://open.example.org", window)
        return {e["work"]["id"] for _, _, events in prepared.groups for e in events}

    assert listed() == {held, kept}
    run(store, what, held={held: "names_withheld"})
    assert listed() == {kept}


def test_the_list_to_choose_from_carries_the_fixed_words_only_when_a_series_is_offered(followed):
    store, _, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    offered = watches.packs(owner, organisation)
    assert not any(m["kind"] == "collection" for p in offered["packs"] for m in p["members"])
    assert offered["series_notice"] is None
    run(store, export(appearance(1, works[0]), series=register()))
    assert watches.packs(owner, organisation)["series_notice"].startswith(WORDS.split(" {since}")[0])


def of(items, name):
    """The inbox items a monitor matched, alone or with others."""
    return [i for i in items if name in [i["watch"]["name"], *(a["name"] for a in i["also"])]]


def test_the_switch_is_noted_by_the_first_write_and_a_notice_passes_a_pause(followed, monkeypatch):
    """W08: the period the filter is off begins at the first write that finds it off, not at the
    matcher's next pass; and a withdrawal that names nothing reaches a series monitor all the same."""
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work, other = works[0], works[1]
    run(store, export(appearance(1, work), series=register()))
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    edit(store, summary(work, "Written while the filter is on, not yet matched."))
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    edit(store, summary(work, "Written while the filter is off."))
    [window] = [w for w in rows(store, "series_window") if w["kind"] == "filter_off"]
    assert window["to_revision"] is None
    # A whole record is withdrawn while the filter is off: everyone is told to revalidate.
    edit(
        store, lambda c: setattr(next(r for r in c.rights if r.source_id == other), "metadata_public", False)
    )
    assert worker.match(accounts) == 2  # what was written before the switch, and the notice
    got = of(inbox(watches, owner, organisation), "Gazette")
    assert sorted(i["event"]["event_type"] for i in got) == ["metadata_corrected", "withdrawal"]
    # What was written while it was off is not among them, and is not sent later.
    monkeypatch.delenv("CHANGES_COLLECTION_FILTER")
    assert worker.match(accounts) == 0
    assert len(of(inbox(watches, owner, organisation), "Gazette")) == 2


def test_a_keyword_selects_nothing_by_a_field_the_change_no_longer_shows(followed):
    """W06: a correction that changed a title and the publications, later told without the publications."""
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work = works[0]
    run(store, export(series=register()))
    watch = watches.create(owner, organisation, {"name": "Word", "filters": {"q": "publications"}})

    def retitle(corpus):
        next(s for s in corpus.sources if s.id == work).title = "Made-up Harbour Dues Act"

    edit(store, retitle, hook=step(export(appearance(1, work), series=register())).copy)
    [told] = feed(client, q="publications")
    assert told["changed_fields"] == ["publications", "title"] and "publications" in told["summary"]
    assert worker.match(accounts) == 1
    [item] = inbox(watches, owner, organisation)
    assert "q" in item["match_reasons"]["matched"]
    assert set(item["match_reasons"]) == {"matched", "matcher_revision"}  # the words are kept, not served
    with store.engine.connect() as conn:
        row = dict(
            conn.execute(
                text("SELECT * FROM " + series.tables(conn)["change_event"] + " WHERE event_id = CAST(:e AS uuid)"),
                {"e": told["event_id"]},
            ).mappings().one()
        )  # fmt: skip
    # The publication is withdrawn in confidence: the correction is told of the title alone.
    run(store, export(series=register(), confidential=[(1, work)]))
    [shown] = [e for e in feed(client, q="harbour") if e["event_id"] == told["event_id"]]
    assert shown["changed_fields"] == ["title"] and "publications" not in shown["summary"]
    # No search for the hidden field finds it, in the feed, the inbox or a send.
    assert told["event_id"] not in [e["event_id"] for e in feed(client, q="publications")]
    assert inbox(watches, owner, organisation) == []
    with store.engine.connect() as conn:
        assert webhooks._standing(conn, accounts, row, [watch["id"]], shown) == []
    # A monitor on a word it still shows is told as before.
    assert told["event_id"] in [e["event_id"] for e in feed(client, q="harbour dues")]


def test_a_match_by_series_is_judged_by_what_it_matched_not_by_the_monitor_today(followed):
    """W07: the monitor stops following the series; what the series alone brought it is still denied."""
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work = works[0]
    what = export(appearance(1, work), series=register())
    run(store, what)
    watch = watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    edit(store, summary(work, "Told to the gazette's followers."))
    assert worker.match(accounts) == 1
    [item] = inbox(watches, owner, organisation)
    assert "collection" in item["match_reasons"]["matched"]
    assert set(item["match_reasons"]) == {"matched", "matcher_revision"}
    [kept] = rows(store, "inbox_item", "accounts")
    assert kept["match_reasons"]["collection"] == [GAZETTE]
    # The monitor now follows the place only; then the record's link to the series is denied.
    listed = watches.listing(owner, organisation)["watches"][0]
    watches.update(
        owner,
        organisation,
        watch["id"],
        {"filters": {"jurisdiction": ["ng"]}, "revision": listed["revision"]},
    )
    assert len(inbox(watches, owner, organisation)) == 1
    run(store, what, held={work: "names_withheld"})
    assert inbox(watches, owner, organisation) == []
    with store.engine.connect() as conn:
        row = dict(
            conn.execute(
                text("SELECT * FROM " + series.tables(conn)["change_event"] + " WHERE event_id = CAST(:e AS uuid)"),
                {"e": item["event"]["event_id"]},
            ).mappings().one()
        )  # fmt: skip
        assert webhooks._standing(conn, accounts, row, [watch["id"]]) == []


def test_a_legal_effect_on_a_record_in_a_series_is_routed_to_it(followed):
    """W14, AG-WHOLE-02: what the recorder adds after the records are compared (here a checked
    amendment, on a record the write did not concern) is routed like any other change."""
    from datetime import date

    from schema.models import Amendment

    store, client, accounts, watches, _ = followed
    owner, organisation = person(accounts, "amina")
    amended, amending = "ng-constitution-1999", "ng-foi-act-2011"
    run(store, export(appearance(1, amended), series=register()))
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    link = Amendment(
        id=f"link-{amending}-amends-{amended}", source_id=amending, target_source_id=amended, kind="amends",
        effective_date=date(2011, 5, 28), evidence_url="https://example.org/synthetic-amendment", verified=True,
    )  # fmt: skip
    edit(store, lambda c: c.amendments.append(link))
    effect = next(e for e in feed(client) if e["event_type"] == "legal_effect_recorded")
    assert effect["work"]["id"] == amended
    assert effect["event_id"] in [e["event_id"] for e in feed(client, collection=GAZETTE)]
    assert [c["id"] for c in effect["collections"]] == [GAZETTE]
    assert worker.match(accounts) == 1
    [item] = inbox(watches, owner, organisation)
    assert item["event"]["event_id"] == effect["event_id"]


def test_the_matchers_first_pass_starts_where_the_oldest_monitor_does(world, monkeypatch):
    """AG-WHOLE-10: a monitor made before the matcher first ran misses nothing recorded since."""
    for name in ("CHANGES_COLLECTION_RECORDING", "CHANGES_COLLECTION_FILTER"):
        monkeypatch.delenv(name, raising=False)
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    work = next(s.id for s in store.load().sources if s.jurisdiction_id == "ng")
    watches.create(owner, organisation, {"name": "Nigeria", "filters": {"jurisdiction": ["ng"]}})
    edit(store, summary(work, "Corrected before the matcher ever ran."))
    assert worker.match(accounts) == 1
    assert [i["event"]["work"]["id"] for i in inbox(watches, owner, organisation)] == [work]
    assert worker.match(accounts) == 0


def test_the_first_write_with_recording_on_is_inside_the_declared_start(world, monkeypatch):
    """W11: a real change in the very write that starts recording (or ends a gap) is not routed, and
    the start (or the gap's end) is at that write's own position, so nothing unrouted is outside it."""
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    store, _, _ = world
    work = next(s.id for s in store.load().sources if s.jurisdiction_id == "ng")
    run(store, export(appearance(1, work), series=register()))

    def last():
        return rows(store, "change_event", order="publication_revision")[-1]["publication_revision"]

    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    edit(store, summary(work, "The write that starts recording."))
    [start] = rows(store, "series_window")
    assert (start["kind"], start["from_revision"]) == ("start", last())
    assert rows(store, "change_event_series") == []
    edit(store, summary(work, "Routed: after the start."))
    assert len(rows(store, "change_event_series")) == 1
    # A gap: opened at the position reached, closed at the position of the write that ends it.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    before = last()
    edit(store, summary(work, "Written in the gap."))
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    edit(store, summary(work, "The write that ends the gap."))
    [gap] = [w for w in rows(store, "series_window") if w["kind"] == "recording_gap"]
    assert (gap["from_revision"], gap["to_revision"]) == (before, last())
    assert len(rows(store, "change_event_series")) == 1
    edit(store, summary(work, "Routed again."))
    assert len(rows(store, "change_event_series")) == 2


def test_the_badge_and_the_page_count_only_what_the_inbox_shows(followed):
    """W09: an item of a record since held back is not counted as unread, and a page of one item is
    the newest item that may be told, not an empty page behind a hidden one."""
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    held, kept = works[0], works[1]
    what = export(appearance(1, held), appearance(2, kept), series=register())
    run(store, what)
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    edit(store, summary(kept, "Told of the record that stays."))
    assert worker.match(accounts) == 1
    edit(store, summary(held, "The newest item, of a record held back later."))
    assert worker.match(accounts) == 1
    [listed] = watches.listing(owner, organisation)["watches"]
    assert listed["unread"] == 2
    run(store, what, held={held: "names_withheld"})
    [listed] = watches.listing(owner, organisation)["watches"]
    assert listed["unread"] == 1
    [item] = watches.inbox(owner, organisation, "https://open.example.org", limit=1)["items"]
    assert item["event"]["work"]["id"] == kept
    [unread] = watches.inbox(owner, organisation, "https://open.example.org", unread=True, limit=1)["items"]
    assert unread["id"] == item["id"]
    watches.mark_read(owner, organisation)
    assert watches.listing(owner, organisation)["watches"][0]["unread"] == 0


def test_matcher_first_to_observe_a_pause_links_the_unprocessed_backlog(followed, monkeypatch):
    store, client, accounts, watches, works = followed
    owner, organisation = person(accounts, "amina")
    work = works[0]
    run(store, export(appearance(1, work), series=register()))
    watches.create(owner, organisation, {"name": "Gazette", "filters": {"collection": [GAZETTE]}})
    edit(store, summary(work, "Already processed."))
    assert worker.match(accounts) == 1
    # Two revisions must survive in the link, even when the event IDs happen to
    # sort in the other order within a revision.
    edit(store, summary(work, "Waiting for the matcher."))
    edit(store, summary(work, "Still waiting at the switch."))
    monkeypatch.setenv("CHANGES_COLLECTION_FILTER", "off")
    assert worker.match(accounts) == 0
    monkeypatch.delenv("CHANGES_COLLECTION_FILTER")
    assert worker.match(accounts) == 0
    [watch] = watches.listing(owner, organisation)["watches"]
    page = client.get("/api" + watch["missed_changes"])
    assert page.status_code == 200
    expected = feed(client, collection=GAZETTE)[-2:]
    assert len(expected) == 2
    assert [e["event_id"] for e in page.json()["events"]] == [e["event_id"] for e in expected]
