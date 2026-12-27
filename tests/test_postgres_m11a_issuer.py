"""M11a-01 (M11-T1): the change log read by the authority that issued a record.

The seed has two authorities: the National Assembly, with four records, and the Federal Government, with
one (the Constitution), so moving or withholding that one record leaves an authority with none.
"""

import json
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import edit, events
from test_postgres_watches import person

from accounts.store import TIERS, AccountError, Accounts
from api.main import create_app
from api.store import Store, seed
from changes import worker
from changes.feed import Feed, Filters
from changes.record import digest, namespace
from changes.watches import NO_PUBLIC_WORKS, Watches
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres
ASSEMBLY, GOVERNMENT, CONSTITUTION = "ng-national-assembly", "ng-federal-government", "ng-constitution-1999"
BASE = "https://open.example.org"


@pytest.fixture
def feed(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    monkeypatch.delenv("CHANGES_ISSUER_FILTER", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    return store, TestClient(create_app(store=store))


def source(corpus, work):
    return next(s for s in corpus.sources if s.id == work)


def summarise(store, work, words):
    edit(store, lambda c: setattr(source(c, work), "summary", words))


def move(store, work, authority):
    edit(store, lambda c: setattr(source(c, work), "authority_id", authority))


def withhold(store, work):
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", False))


def listed(client, **params):
    answer = client.get("/changes", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def refusal(client, **params):
    answer = client.get("/changes", params=params)
    body = answer.json()
    return answer.status_code, {k: v for k, v in body.items() if k != "request_id"}


def test_a_change_carries_its_records_authority_and_the_filter_selects_by_it(feed):
    store, client = feed
    summarise(store, "ng-foi-act-2011", "Words about access to records.")
    summarise(store, CONSTITUTION, "Words about the Constitution.")
    assert [e["issuer_id"] for e in events(store)] == [ASSEMBLY, GOVERNMENT]
    assert [e["prev_issuer_id"] for e in events(store)] == [None, None]

    [mine] = listed(client, issuer=GOVERNMENT)["events"]
    assert mine["work"]["id"] == CONSTITUTION
    assert mine["issuer"] == {"id": GOVERNMENT, "name": "Federal Government of Nigeria", "kind": "government"}
    assert [e["work"]["id"] for e in listed(client, issuer=ASSEMBLY)["events"]] == ["ng-foi-act-2011"]
    both = listed(client, issuer=[ASSEMBLY, GOVERNMENT])["events"]
    assert len(both) == 2
    # With another dimension, both must hold.
    assert listed(client, issuer=GOVERNMENT, work="ng-foi-act-2011")["events"] == []

    coverage = client.get("/change-coverage").json()
    assert "issuer" in coverage["supported_filters"]
    assert coverage["issuer_filter_since_revision"] == events(store)[0]["publication_revision"]
    assert coverage["issuer_filter_since"].endswith("Z")
    # The name is the authority's current one, the ID the one recorded with the change.
    edit(
        store,
        lambda c: setattr(next(a for a in c.authorities if a.id == GOVERNMENT), "name", "The Presidency"),
    )
    assert listed(client, issuer=GOVERNMENT)["events"][0]["issuer"]["name"] == "The Presidency"


def test_an_unknown_authority_and_one_with_no_public_record_are_refused_alike(feed):
    store, client = feed
    summarise(store, CONSTITUTION, "Words about the Constitution.")
    assert listed(client, issuer=GOVERNMENT)["events"]
    withhold(store, CONSTITUTION)  # the Federal Government's only record
    unknown = refusal(client, issuer="ng-no-such-body")
    assert unknown[0] == 400 and unknown[1]["code"] == "invalid_filter"
    assert refusal(client, issuer=GOVERNMENT) == unknown
    assert refusal(client, issuer="not an id") == unknown
    assert refusal(client, issuer=[ASSEMBLY, GOVERNMENT]) == unknown
    assert client.get("/changes/feed.atom", params={"issuer": GOVERNMENT}).status_code == 400
    # An authority is accepted for as long as it has a public record.
    assert [e["event_type"] for e in listed(client, issuer=ASSEMBLY)["events"]] == ["withdrawal"]


def test_changes_recorded_before_authorities_were_are_not_matched(feed, monkeypatch):
    """The way back after use (M11-T12b): off, nothing new carries an authority and the filter is refused;
    every earlier row and its authority stay; on again, the filter answers from where it began."""
    store, client = feed
    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "off")
    summarise(store, "ng-foi-act-2011", "Recorded with no authority.")
    [early] = events(store)
    assert early["issuer_id"] is None
    off = client.get("/change-coverage").json()
    assert "issuer" not in off["supported_filters"] and off["issuer_filter_since_revision"] is None
    assert refusal(client, issuer=ASSEMBLY)[1]["code"] == "unsupported_filter"
    assert listed(client)["events"][0]["issuer"] is None

    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "on")
    summarise(store, "ng-foi-act-2011", "Recorded with its authority.")
    later = events(store)[-1]
    assert later["issuer_id"] == ASSEMBLY
    assert [e["event_id"] for e in listed(client, issuer=ASSEMBLY)["events"]] == [str(later["event_id"])]
    assert (
        client.get("/change-coverage").json()["issuer_filter_since_revision"] == later["publication_revision"]
    )
    # Off again: the rows are as they were, and a saved monitor's filters are still read.
    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "off")
    assert events(store)[-1]["issuer_id"] == ASSEMBLY
    assert Filters.parse({"issuer": [ASSEMBLY]}, stored=True).issuer == (ASSEMBLY,)
    assert refusal(client, issuer=ASSEMBLY)[1]["code"] == "unsupported_filter"


def test_a_record_moved_to_another_authority_is_told_to_both_and_names_only_the_new_one(feed):
    store, client = feed
    summarise(store, CONSTITUTION, "Before the move.")
    resume = listed(client, issuer=GOVERNMENT)["resume_token"]
    move(store, CONSTITUTION, ASSEMBLY)  # the Federal Government's last record
    moved = events(store)[-1]
    assert (moved["event_type"], moved["issuer_id"], moved["prev_issuer_id"]) == (
        "metadata_corrected",
        ASSEMBLY,
        GOVERNMENT,
    )
    # A reader already following the authority it left is told in the next window; so is the new one's.
    [left] = listed(client, issuer=GOVERNMENT, resume_token=resume)["events"]
    [arrived] = listed(client, issuer=ASSEMBLY)["events"]
    assert left == arrived and left["changed_fields"] == ["authority_id"]
    assert left["issuer"]["id"] == ASSEMBLY and left["previous"] == {}
    assert GOVERNMENT not in json.dumps(left) and "prev_issuer" not in json.dumps(left)
    assert GOVERNMENT not in json.dumps(client.get(f"/changes/{left['event_id']}").json())
    # A new reader cannot start on an authority with no public record.
    assert refusal(client, issuer=GOVERNMENT)[0] == 400
    # A later change to the record reaches only its new authority.
    summarise(store, CONSTITUTION, "After the move.")
    after = listed(client, issuer=GOVERNMENT, resume_token=resume)["events"]
    assert [e["event_id"] for e in after] == [left["event_id"]]
    assert len(listed(client, issuer=ASSEMBLY)["events"]) == 2


def test_withholding_an_authoritys_last_record_says_nothing_about_the_authority(feed):
    store, client = feed
    summarise(store, CONSTITUTION, "Before it is withheld.")
    followed = listed(client, issuer=GOVERNMENT)["resume_token"]
    other = listed(client, issuer=ASSEMBLY)["resume_token"]
    withhold(store, CONSTITUTION)
    assert events(store)[-1]["prev_issuer_id"] is None
    mine = listed(client, issuer=GOVERNMENT, resume_token=followed)["events"]
    theirs = listed(client, issuer=ASSEMBLY, resume_token=other)["events"]
    # Everyone gets the same notice that names nothing, whatever they follow.
    assert mine == theirs and [e["event_type"] for e in mine] == ["withdrawal"]
    assert mine[0]["work"] is None and mine[0]["issuer"] is None
    assert GOVERNMENT not in json.dumps(mine) and CONSTITUTION not in json.dumps(mine)


def test_a_change_about_a_jurisdiction_is_never_selected_by_an_authority():
    chosen = Filters.parse({"issuer": ["ng-cbn"]})
    place = {"event_type": "coverage_changed", "payload": {}, "issuer_id": None, "prev_issuer_id": None}
    assert chosen.matches(place) is None
    assert chosen.matches(place | {"event_type": "metadata_corrected", "issuer_id": "ng-cbn"}) == ["issuer"]
    assert chosen.matches(place | {"event_type": "metadata_corrected", "prev_issuer_id": "ng-cbn"}) == [
        "issuer"
    ]
    assert chosen.matches(place | {"event_type": "metadata_corrected", "issuer_id": "ng-sec"}) is None
    # A change recorded before authorities were has neither column in an older reader's row.
    assert chosen.matches({"event_type": "metadata_corrected", "payload": {}}) is None
    # An earlier filter keeps its hash, and so its tokens and monitors.
    assert "issuer" not in Filters.parse({"jurisdiction": ["ng"]}).canonical()
    before = {"jurisdiction": ["ng"], "work": [], "type": [], "class": [], "language": [], "q": None}
    assert Filters.parse({"jurisdiction": ["ng"]}).hash() == digest(before)[:32]
    assert chosen.canonical()["issuer"] == ["ng-cbn"] and chosen.hash() != Filters().hash()


def test_the_authority_filter_reads_its_indexes_not_the_whole_log(feed):
    store, client = feed
    summarise(store, CONSTITUTION, "One real change.")
    with store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        epoch = conn.scalar(text(f"SELECT feed_epoch FROM {table} LIMIT 1"))
        conn.execute(
            text(
                f"INSERT INTO {table} (event_id, event_revision, event_type, logical_event_key,"
                " reviewed_revision, publication_revision, feed_epoch, jurisdiction_id, work_id, issuer_id,"
                " payload, payload_hash) SELECT gen_random_uuid(), 1, 'metadata_corrected', 'k' || n, 1,"
                " 1000 + n, :epoch, 'ng', 'ng-work-' || n, 'ng-body-' || (n % 400), '{}'::jsonb,"
                " repeat('0', 64) FROM generate_series(1, 40000) n"
            ),
            {"epoch": epoch},
        )
        conn.execute(text(f"ANALYZE {table}"))
        where, params = Filters.parse({"issuer": [GOVERNMENT]}).sql()
        plan = "\n".join(
            row[0]
            for row in conn.execute(
                text(
                    f"EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM {table} e WHERE (e.publication_revision,"
                    f" e.event_id, e.event_revision) > (0, '{'0' * 8}-0000-0000-0000-{'0' * 12}', 0)"
                    f" AND e.publication_revision <= 100000 AND {where}"
                    " ORDER BY e.publication_revision, e.event_id, e.event_revision LIMIT 2000"
                ),
                params,
            )
        )
    assert "change_event_issuer" in plan and "change_event_prev_issuer" in plan, plan
    assert "change_event_notice" in plan, plan
    assert "Seq Scan" not in plan, plan
    assert len(listed(client, issuer=GOVERNMENT)["events"]) == 1


@pytest.fixture
def world(pg_engine, monkeypatch):
    monkeypatch.delenv("CHANGES_ISSUER_FILTER", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    with pg_engine.connect() as conn:
        accounts = Accounts(pg_engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))
    accounts.set_tiers(json.loads(TIERS.read_text()))
    return store, accounts, Watches(accounts)


def test_a_monitor_follows_an_authority_and_its_preview_says_what_that_covers(world, monkeypatch):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    summarise(store, CONSTITUTION, "Before the monitor.")
    preview = watches.preview(owner, organisation, {"issuer": [GOVERNMENT]}, BASE)
    [told] = preview["issuers"]
    assert (told["id"], told["name"], told["kind"], told["public_works"]) == (
        GOVERNMENT,
        "Federal Government of Nigeria",
        "government",
        1,
    )
    assert told["last_change_at"] and preview["issuer_filter_since"]
    assert "one of them only" in preview["issuer_notice"] and "coverage" in preview["issuer_notice"]
    since = datetime.fromisoformat(preview["issuer_filter_since"])
    assert f"before {since.day} {since:%B} {since.year} are not matched" in preview["issuer_notice"]
    assert watches.preview(owner, organisation, {"jurisdiction": ["ng"]}, BASE)["issuer_notice"] is None

    watch = watches.create(owner, organisation, {"name": "Presidency", "filters": {"issuer": [GOVERNMENT]}})
    assert watch["filters"]["issuer"] == [GOVERNMENT] and watch["notices"] == []
    worker.match(accounts)
    summarise(store, "ng-foi-act-2011", "Another authority's record.")
    summarise(store, CONSTITUTION, "After the monitor.")
    assert worker.match(accounts) == 1
    [item] = watches.inbox(owner, organisation, BASE)["items"]
    assert item["event"]["work"]["id"] == CONSTITUTION and item["match_reasons"]["matched"] == [
        "issuer",
        "type",
    ]
    for refused in ("ng-no-such-body", "not an id"):
        with pytest.raises(AccountError) as error:
            watches.create(owner, organisation, {"name": "x", "filters": {"issuer": [refused]}})
        assert error.value.code == "invalid_filter"
    with pytest.raises(AccountError) as empty:
        watches.create(owner, organisation, {"name": "x", "filters": {"issuer": []}})
    assert empty.value.code == "invalid_input"
    # Turned off, the saved monitor is still read and matched against; new changes carry no authority.
    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "off")
    summarise(store, CONSTITUTION, "While the filter is off.")
    assert worker.match(accounts) == 0
    assert watches.listing(owner, organisation)["watches"][0]["filters"]["issuer"] == [GOVERNMENT]
    with pytest.raises(AccountError) as off:
        watches.create(owner, organisation, {"name": "y", "filters": {"issuer": [GOVERNMENT]}})
    assert off.value.code == "unsupported_filter"


@pytest.mark.parametrize("how", ["moved", "withheld"])
def test_a_monitor_whose_authority_has_no_public_record_stays_usable_with_one_notice(world, how):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    both = {"issuer": [GOVERNMENT, ASSEMBLY]}
    watch = watches.create(owner, organisation, {"name": "Two bodies", "filters": both})
    worker.match(accounts)
    move(store, CONSTITUTION, ASSEMBLY) if how == "moved" else withhold(store, CONSTITUTION)
    worker.match(accounts)
    [shown] = watches.listing(owner, organisation)["watches"]
    # The same words whether its last record moved away or was withheld.
    assert shown["notices"] == [NO_PUBLIC_WORKS]
    if how == "moved":
        [item] = watches.inbox(owner, organisation, BASE)["items"]
        assert item["event"]["changed_fields"] == ["authority_id"]
    # It can be renamed with its filters as they are, paused, and narrowed to the authority that remains.
    renamed = watches.update(owner, organisation, watch["id"], {"name": "Renamed", "filters": both})
    assert renamed["name"] == "Renamed" and renamed["filters"]["issuer"] == sorted(both["issuer"])
    assert watches.update(owner, organisation, watch["id"], {"state": "paused"})["state"] == "paused"
    narrowed = watches.update(owner, organisation, watch["id"], {"filters": {"issuer": [ASSEMBLY]}})
    assert narrowed["filters"]["issuer"] == [ASSEMBLY]
    assert watches.listing(owner, organisation)["watches"][0]["notices"] == []
    # Once dropped, the authority cannot be taken up again, nor by a new monitor.
    for attempt in (
        lambda: watches.update(owner, organisation, watch["id"], {"filters": both}),
        lambda: watches.create(owner, organisation, {"name": "New", "filters": {"issuer": [GOVERNMENT]}}),
    ):
        with pytest.raises(AccountError) as error:
            attempt()
        assert error.value.code == "invalid_filter"
    watches.delete(owner, organisation, watch["id"])
    assert watches.listing(owner, organisation)["watches"] == []


def test_the_log_is_still_append_only_and_the_revision_goes_back_only_before_use(pg_engine, monkeypatch):
    # With recording by series on, migration 0087 is in use after the first write and refuses first.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    monkeypatch.delenv("CHANGES_ISSUER_FILTER", raising=False)
    migrate(pg_engine)
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0081")
        command.upgrade(config, "head")
    store = Store(pg_engine)
    seed(store)
    summarise(store, CONSTITUTION, "Now in use.")
    with pg_engine.begin() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        with pytest.raises(DBAPIError, match="append_only"), conn.begin_nested():
            conn.execute(text(f"UPDATE {table} SET issuer_id = NULL"))
        assert Feed(conn, None).state()["issuer_since_revision"] is not None
        config.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="turn the filter off"):
            command.downgrade(config, "0081")
