"""SUB C1: the public change log records what each catalogue write changed, in LIF-02 order, and
serves it as a replayable feed, Atom/RSS windows, coverage and MCP tools (changes-contracts.md)."""

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_publish import both_decisions as both_decisions
from test_publish import decisions as decisions

from api.main import create_app
from api.store import Store, seed
from changes import admin
from changes.feed import Feed
from changes.record import namespace, sweep
from rights.database import PolicyNamespace, provision_roles
from schema.models import Amendment

pytestmark = pytest.mark.postgres


@pytest.fixture
def feed(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    return store, TestClient(create_app(store=store))


def events(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        return [
            dict(r)
            for r in conn.execute(
                text(f"SELECT * FROM {table} ORDER BY publication_revision, event_id, event_revision")
            ).mappings()
        ]


def edit(store, change, lift=False):
    """``lift``: the change takes a record out of an operator's privacy block, as only a lift may."""
    corpus = store.load()
    change(corpus)
    store.save(corpus, lift_privacy_block=lift)


def test_the_first_publication_is_a_baseline_and_reseeding_changes_nothing(feed):
    store, client = feed
    assert events(store) == []
    seed(store)
    assert events(store) == []
    coverage = client.get("/change-coverage").json()
    assert coverage["feed_started_at"] and [j["id"] for j in coverage["jurisdictions"]] == ["ng"]
    assert client.get("/changes").json()["events"] == []


def test_each_kind_of_change_is_one_event_and_one_save_shares_a_revision(feed, cleared):
    store, client = feed
    store.save(cleared)  # opens text and changes the rights record and rights status of the first source
    first = events(store)
    assert sorted(e["event_type"] for e in first) == [
        "metadata_corrected",
        "rights_changed",
        "text_version_published",
    ]
    assert len({e["publication_revision"] for e in first}) == 1
    text_event = next(e for e in first if e["event_type"] == "text_version_published")
    assert text_event["change_reason"] == "first_text" and text_event["version_id"] == "test-version"
    corrected = next(e for e in first if e["event_type"] == "metadata_corrected")
    assert corrected["payload"]["changed_fields"] == ["rights_status"]

    work = cleared.sources[1].id
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == work), "summary", "A new summary."))
    [summary] = events(store)[3:]
    assert summary["event_type"] == "metadata_corrected" and summary["payload"]["changed_fields"] == [
        "summary"
    ]
    assert summary["publication_revision"] > first[0]["publication_revision"]

    # Withdrawn, the record is not named; its earlier events disappear from the feed.
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", False))
    page = client.get("/changes").json()
    withdrawn = [e for e in page["events"] if e["event_type"] == "withdrawal"]
    assert len(withdrawn) == 1 and withdrawn[0]["work"] is None
    assert withdrawn[0]["withdrawal"]["scope_disclosure"] == "revalidate_releases"
    assert all((e["work"] or {}).get("id") != work for e in page["events"])
    # Restored, it is added again and named again, with its rights record's new revision.
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", True))
    last = [
        e for e in events(store) if e["publication_revision"] == events(store)[-1]["publication_revision"]
    ]
    [restored] = [e for e in last if e["event_type"] == "catalogue_added"]
    assert restored["change_reason"] == "restored"
    assert {e["event_type"] for e in last} == {"catalogue_added", "rights_changed"}
    assert sweep_count(store) == 0


def test_the_home_pages_change_count_is_what_the_feed_shows_from_the_last_days(feed, cleared):
    """api.public_stats counts the events the public feed would show, not the rows the log holds."""
    store, client = feed
    store.save(cleared)
    work = cleared.sources[0].id
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", False))
    shown = client.get("/changes").json()["events"]
    held = events(store)
    assert len(shown) < len(held)  # the withdrawn record's earlier events are no longer shown
    with store.engine.begin() as conn:
        count, newest, whole = Feed(conn, None).shown_since(30)
        assert (count, whole) == (len(shown), True)
        assert newest == max(e["committed_at"] for e in held)
        assert Feed(conn, None).shown_since(0)[:2] == (0, None)


def sweep_count(store):
    with store.engine.begin() as conn:
        return sweep(conn)


def test_pages_cursors_resume_tokens_and_their_refusals(feed, cleared):
    store, client = feed
    store.save(cleared)
    first = client.get("/changes", params={"limit": 1}).json()
    assert len(first["events"]) == 1 and first["has_more"] and first["next_cursor"]
    second = client.get("/changes", params={"limit": 1, "cursor": first["next_cursor"]}).json()
    assert second["events"][0]["event_id"] != first["events"][0]["event_id"]
    third = client.get("/changes", params={"limit": 1, "cursor": second["next_cursor"]}).json()
    assert third["events"][0]["event_id"] not in {e["event_id"] for e in first["events"] + second["events"]}
    rest = client.get("/changes", params={"limit": 1, "cursor": third["next_cursor"]}).json()
    assert rest["events"] == [] and not rest["has_more"]
    # From the window's resume token, only newer changes arrive.
    assert client.get("/changes", params={"resume_token": rest["resume_token"]}).json()["events"] == []
    edit(store, lambda c: setattr(c.sources[1], "summary", "Changed again."))
    newer = client.get("/changes", params={"resume_token": rest["resume_token"]}).json()["events"]
    assert [e["event_type"] for e in newer] == ["metadata_corrected"]
    now = client.get("/changes", params={"start": "now"}).json()
    assert now["events"] == [] and now["resume_token"]

    tampered = first["next_cursor"][:-4] + "AAAA"
    assert client.get("/changes", params={"limit": 1, "cursor": tampered}).json()["code"] == "invalid_cursor"
    other = client.get("/changes", params={"limit": 1, "cursor": first["next_cursor"], "type": "withdrawal"})
    assert other.status_code == 400 and other.json()["code"] == "invalid_cursor"
    assert client.get("/changes", params={"colour": "red"}).json()["code"] == "invalid_input"
    assert client.get("/changes", params={"topic": "x"}).json()["code"] == "unsupported_filter"
    # A series is a filter now; one that is not a public series is refused as any wrong value is.
    assert client.get("/changes", params={"collection": "x"}).json()["code"] == "invalid_filter"


def test_a_new_epoch_tells_clients_to_reconcile(feed, cleared, monkeypatch):
    store, client = feed
    store.save(cleared)
    token = client.get("/changes").json()["resume_token"]
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["new-epoch", "--reason", "Restore drill"]) == 0
    reset = client.get("/changes", params={"resume_token": token})
    assert reset.status_code == 409 and reset.json()["code"] == "feed_reset"


def test_a_mirror_recovers_what_its_filter_missed_and_what_happened_before_a_reset(
    feed, cleared, monkeypatch
):
    """M11-T9, as the guide says to do it: a copy followed by a keyword misses the withdrawal of a text whose
    record was renamed; the withdrawals read on their own have it; and after a reset, the steps for a reset
    leave the copy holding what is public and nothing else."""
    store, client = feed
    store.save(cleared)
    work = cleared.sources[0].id

    def record(corpus):
        return next(s for s in corpus.sources if s.id == work)

    word = record(cleared).title.split()[0]
    edit(store, lambda c: setattr(record(c), "title", word + " as first published"))
    ask = lambda **params: client.get("/changes", params=params).json()  # noqa: E731
    by_word, all_withdrawn = ask(q=word, start="now"), ask(type="withdrawal", start="now")

    def renamed(corpus):
        for field in ("title", "summary", "citation"):
            setattr(record(corpus), field, "Renamed")

    edit(store, renamed)
    held = {work: "test-version"}
    edit(
        store,
        lambda c: setattr(next(r for r in c.rights if r.source_id == work), "approved_content_hashes", []),
    )
    missed = ask(q=word, resume_token=by_word["resume_token"])["events"]
    assert not [e for e in missed if e["event_type"] == "withdrawal"]
    [told] = ask(type="withdrawal", resume_token=all_withdrawn["resume_token"])["events"]
    assert held.pop(told["work"]["id"]) == told["version"]["id"]

    # The service is restored: the copy also holds a record that is no longer public, and its token is dead.
    last = ask()["resume_token"]
    held = {s.id: "old" for s in cleared.sources}
    gone = cleared.sources[1].id
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == gone), "metadata_public", False))
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["new-epoch", "--reason", "Restore drill"]) == 0
    assert ask(resume_token=last)["code"] == "feed_reset"
    fresh = ask(start="now")["resume_token"]  # taken before the copy is loaded again
    held = {s["id"]: "new" for s in client.get("/sources", params={"limit": 100}).json()["items"]}
    assert gone not in held and work in held
    edit(store, lambda c: setattr(record(c), "summary", "Changed while the copy was loading."))
    [late] = ask(resume_token=fresh)["events"]
    assert late["work"]["id"] == work


def test_filters_single_events_feeds_and_mcp(feed, cleared):
    store, client = feed
    store.save(cleared)
    texts = client.get("/changes", params={"type": "text_version_published"}).json()["events"]
    assert len(texts) == 1 and texts[0]["version"]["id"] == "test-version"
    assert texts[0]["work"]["url"].endswith(f"/sources/{cleared.sources[0].id}")
    for unknown in ({"jurisdiction": "ke"}, {"work": "no-such-work"}, {"class": "novel"}, {"language": "xx"}):
        refused = client.get("/changes", params=unknown)
        assert refused.status_code == 400 and refused.json()["detail"] == "The filter is not valid."
    assert len(client.get("/changes", params={"jurisdiction": "ng"}).json()["events"]) == 3
    one = client.get(f"/changes/{texts[0]['event_id']}")
    assert one.json()["event_type"] == "text_version_published"
    assert client.get("/changes/00000000-0000-4000-8000-000000000000").status_code == 404

    atom = client.get("/changes/feed.atom")
    assert atom.headers["content-type"].startswith("application/atom+xml")
    assert len(ET.fromstring(atom.text).findall("{http://www.w3.org/2005/Atom}entry")) == 3
    rss = ET.fromstring(client.get("/changes/feed.rss", params={"type": "metadata_corrected"}).text)
    assert len(rss.findall("./channel/item")) == 1

    tools = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
    assert {"list_changes", "get_change"} <= {t["name"] for t in tools["result"]["tools"]}
    listed = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "list_changes", "arguments": {"type": ["text_version_published"]}},
        },
    ).json()["result"]
    assert not listed["isError"] and "test-version" in listed["content"][0]["text"]


def test_the_change_log_is_append_only(feed, cleared):
    store, _ = feed
    store.save(cleared)
    with pytest.raises(Exception, match="append_only"), store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        conn.execute(text(f"UPDATE {table} SET work_id = 'x'"))


def test_without_shared_keys_a_deployment_turns_replay_off_but_keeps_its_pages(feed, monkeypatch):
    from changes import routes

    store, client = feed
    monkeypatch.setenv("ALVARY_RUNTIME_MODE", "persistent")
    monkeypatch.delenv("ALVARY_FEED_KEYS", raising=False)
    routes.tokens.cache_clear()
    try:
        assert client.get("/changes").json()["code"] == "temporarily_unavailable"
        assert client.get("/changes/recent").status_code == 200
        assert client.get("/changes/feed.atom").status_code == 200
        assert client.get("/change-coverage").status_code == 200
    finally:
        routes.tokens.cache_clear()


def test_a_token_keeps_its_filters_after_the_work_they_name_is_withdrawn(feed, cleared):
    store, client = feed
    store.save(cleared)
    work = cleared.sources[0].id
    token = client.get("/changes", params={"work": work}).json()["resume_token"]
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", False))
    # A fresh request may not name a hidden record; the reader's own token still carries on.
    assert client.get("/changes", params={"work": work}).json()["code"] == "invalid_filter"
    later = client.get("/changes", params={"work": work, "resume_token": token}).json()
    assert [e["event_type"] for e in later["events"]] == ["withdrawal"] and later["events"][0]["work"] is None


def test_a_save_still_open_cannot_appear_behind_a_readers_position(feed, cleared):
    from api.store import tables
    from changes.record import publish

    store, client = feed
    store.save(cleared)
    work = cleared.sources[1].id
    sources = tables["sources"]
    with store.engine.connect() as writer:
        transaction = writer.begin()
        payload = writer.scalar(text("SELECT payload FROM sources WHERE id = :i"), {"i": work})
        writer.execute(
            sources.update().where(sources.c.id == work).values(payload=payload | {"summary": "In flight."})
        )
        assert publish(writer, [work]) == 1  # holds the publication revision, not yet committed
        seen = client.get("/changes").json()
        assert all(e["changed_fields"] != ["summary"] for e in seen["events"])
        transaction.commit()
    newer = client.get("/changes", params={"resume_token": seen["resume_token"]}).json()["events"]
    assert [(e["event_type"], e["changed_fields"]) for e in newer] == [("metadata_corrected", ["summary"])]


@pytest.fixture
def surfaces(pg_engine, monkeypatch):
    """The public service with accounts on, over a seeded catalogue, and the headers of a key whose
    organisation has access: (store, client, headers). The feed is at /api/changes (anonymous),
    /site/v1/changes (the website) and /api/v1/changes (keyed)."""
    from test_postgres_api_v1 import PEPPER, TIER, grant, key

    from accounts import policies
    from accounts.store import Accounts
    from api.service import create_service

    monkeypatch.setenv("ALVARY_ACCOUNTS", "1")
    monkeypatch.setenv("ALVARY_KEY_PEPPER", __import__("base64").b64encode(PEPPER).decode())
    for name in (
        "ALVARY_CONSOLE_CLIENT_ID",
        "ALVARY_ADMISSION_CONFIG",
        "ALVARY_SITE_ADMISSION_CONFIG",
        "PUBLIC_DOMAIN",
    ):
        monkeypatch.delenv(name, raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    with pg_engine.connect() as conn:
        accounts = Accounts(
            pg_engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))), key_pepper=PEPPER
        )
    accounts.set_tiers([TIER])
    signed = accounts.sign_in(
        issuer="https://login.example.test/",
        subject="email|a",
        method="email",
        email="a@example.org",
        label="a",
    )
    accounts.accept_policies(signed["id"], dict(policies.CURRENT))
    organisation = accounts.welcome(signed["id"], "Amina", "Amina")
    grant(accounts, organisation)
    return store, TestClient(create_service(store=store)), key(accounts, signed["id"], organisation)


def test_anonymous_keyed_and_website_routes_answer_the_same_changes(surfaces, cleared):
    store, client, headers = surfaces
    store.save(cleared)

    def ids(response):
        assert response.status_code == 200, response.text
        return [(e["event_id"], e["event_revision"]) for e in response.json()["events"]]

    anonymous = ids(client.get("/api/changes"))
    assert anonymous and anonymous == ids(client.get("/site/v1/changes"))
    keyed = client.get("/api/v1/changes", headers=headers)
    assert ids(keyed) == anonymous
    assert client.get("/api/v1/changes").status_code == 401  # the keyed surface still needs a key


def test_every_surface_answers_a_feed_refusal_with_its_request_id(surfaces, tmp_path):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))  # no middleware gives a request ID
    for refused in (
        client.get("/api/changes", params={"colour": "red"}),
        client.get("/site/v1/changes", params={"colour": "red"}),
        client.get("/api/v1/changes", params={"colour": "red"}, headers=headers),
        client.get("/api/v1/changes/not-a-change", headers=headers),
        bare.get("/changes", params={"limit": "0"}),
    ):
        assert (
            refused.status_code in (400, 404)
            and refused.headers["content-type"] == "application/problem+json"
        )
        assert refused.headers["x-request-id"] == refused.json()["request_id"], refused.request.url


# A record named by its IDs only, once it is no longer public (owner decision, 2026-10-22).
def by_ids(work, jurisdiction="ng"):
    return {
        "id": work,
        "title": None,
        "citation": None,
        "legal_status": None,
        "jurisdiction_id": jurisdiction,
        "document_class": None,
        "language": None,
        "url": None,
        "api_url": None,
    }


def feed_withdrawals(client, path, **kwargs):
    page = client.get(path, **kwargs)
    assert page.status_code == 200, page.text
    return [e for e in page.json()["events"] if e["event_type"] == "withdrawal"]


def test_a_record_withdrawn_for_a_reason_that_may_be_told_is_named_by_its_ids_to_keyed_callers(
    surfaces, cleared, tmp_path
):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    store.save(cleared)
    work = cleared.sources[0].id
    # Filtered consumers, keyed: by the record's country, by the record itself, and by a keyword.
    tokens = {
        name: client.get("/api/v1/changes", params=params, headers=headers).json()["resume_token"]
        for name, params in (("ng", {"jurisdiction": "ng"}), ("work", {"work": work}), ("q", {"q": "zebra"}))
    }
    # Its text's approval is withdrawn (named while the record is public), then its rights record no
    # longer allows its metadata: a withdrawal whose reason may be told.
    edit(store, lambda c: setattr(rights_of(c, work), "approved_content_hashes", []))
    edit(store, lambda c: setattr(rights_of(c, work), "metadata_public", False))
    [stored] = [e for e in events(store) if e["event_type"] == "withdrawal" and e["version_id"] is None]
    assert stored["payload"]["withdrawal"] == {
        "action": "stop_serving",
        "reason_code": "rights_changed",
        "versions": [],
    }

    for name, params in (("ng", {"jurisdiction": "ng"}), ("work", {"work": work}), ("q", {"q": "zebra"})):
        replay = feed_withdrawals(
            client, "/api/v1/changes", params=params | {"resume_token": tokens[name]}, headers=headers
        )
        text_, record = sorted(replay, key=lambda e: e["publication_revision"])
        assert record["work"] == by_ids(work) and record["version"] is None, name
        assert record["jurisdiction"] == {"id": "ng", "name": "Nigeria"}
        assert record["withdrawal"] == {
            "scope_disclosure": "named",
            "action": "stop_serving",
            "reason_code": "rights_changed",
        }
        assert record["summary"] == "A previously public record was withdrawn. Stop serving it and its texts."
        assert (record["sources"], record["changed_fields"], record["rights_revision"]) == ([], [], None)
        # The earlier stop_serving keeps its IDs, and only them, now that its record is withdrawn too.
        assert text_["work"] == by_ids(work) and text_["withdrawal"]["reason_code"] == "correction"
        assert text_["version"] == {"id": "test-version", "content_hash": None, "language": None}
        assert text_["withdrawal"]["scope_disclosure"] == "named"
    single = client.get(f"/api/v1/changes/{record['event_id']}", headers=headers).json()
    assert single["work"] == by_ids(work)

    # Without a key nothing names it, as before.
    for path in ("/api/changes", "/site/v1/changes"):
        for event in feed_withdrawals(client, path):
            assert event["work"] is None and event["version"] is None and event["jurisdiction"] is None
            assert event["withdrawal"] == {
                "scope_disclosure": "revalidate_releases",
                "action": "revalidate",
                "reason_code": None,
            }

    # Reads: a keyed caller is told it was withdrawn; without a key, and for a record never public, the
    # answer is unavailable.
    for path in (
        f"/api/v1/sources/{work}",
        f"/api/v1/rights/{work}",
        f"/api/v1/sources/{work}/versions",
        "/api/v1/versions/test-version/text",
        "/api/v1/versions/test-version/structure",
        "/api/v1/anchors/test-node",
    ):
        told = client.get(path, headers=headers)
        assert told.status_code == 410 and told.json()["code"] == "withdrawn", path
        assert told.headers["content-type"] == "application/problem+json"
        assert "withdrawn" in told.json()["detail"]
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))  # no gate: not keyed
    for unkeyed in (
        client.get(f"/site/v1/sources/{work}"),
        bare.get(f"/sources/{work}"),
        bare.get("/versions/test-version/text"),
        client.get("/api/v1/sources/no-such-record", headers=headers),
    ):
        assert unkeyed.status_code == 404 and unkeyed.json()["code"] == "unavailable", unkeyed.request.url

    items = {"items": [{"anchor_id": "test-node"}, {"version_id": "test-version", "locator": "section/1"},
                       {"anchor_id": "no-such-anchor"}]}  # fmt: skip
    checked = client.post("/api/v1/currentness", json=items, headers=headers).json()["results"]
    assert [r["result"] for r in checked] == ["withdrawn", "withdrawn", "unavailable"]
    unkeyed = bare.post("/currentness", json=items).json()["results"]
    assert [r["result"] for r in unkeyed] == ["unavailable"] * 3


def test_a_record_never_public_or_withdrawn_confidentially_is_never_named_or_told_apart(
    surfaces, cleared, monkeypatch
):
    from schema.models import RightsRecord, Source

    store, client, headers = surfaces
    store.save(cleared)
    work, other = cleared.sources[0].id, cleared.sources[1].id

    def private(corpus):  # a record catalogued but never public
        corpus.sources.append(
            Source(
                id="ng-never-public",
                jurisdiction_id="ng",
                authority_id=corpus.sources[0].authority_id,
                title="Synthetic record never made public",
                document_type="act",
                canonical_url="https://example.org/never-public",
                citation="Synthetic 1/2026",
            )
        )
        corpus.rights.append(RightsRecord(id="rights-ng-never-public", source_id="ng-never-public"))

    edit(store, private)
    # Withdrawn with the operator command for a confidential reason (privacy, a legal or court order).
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0
    # And another whose privacy review is now blocked: confidential too.
    edit(
        store,
        lambda c: [
            setattr(rights_of(c, other), "privacy_status", "blocked"),
            setattr(rights_of(c, other), "metadata_public", False),
        ],
    )
    stored = [e for e in events(store) if e["event_type"] == "withdrawal"]
    assert len(stored) == 2 and all("withdrawal" not in e["payload"] for e in stored)  # as before G15
    for event in feed_withdrawals(client, "/api/v1/changes", headers=headers):
        assert event["work"] is None and event["withdrawal"]["scope_disclosure"] == "revalidate_releases"
    for path in (f"/api/v1/sources/{work}", f"/api/v1/sources/{other}", "/api/v1/sources/ng-never-public",
                 "/api/v1/versions/test-version/text", "/api/v1/anchors/test-node"):  # fmt: skip
        refused = client.get(path, headers=headers)
        assert refused.status_code == 404 and refused.json()["code"] == "unavailable", path
    checked = client.post(
        "/api/v1/currentness", json={"items": [{"anchor_id": "test-node"}]}, headers=headers
    ).json()
    assert checked["results"][0]["result"] == "unavailable"

    # A withdrawal told before stops being told once the operator finds its reason must not be told,
    # and once a later withdrawal of the record is confidential.
    def told_of(work):
        named = [e for e in feed_withdrawals(client, "/api/v1/changes", headers=headers) if e["work"]]
        return client.get(f"/api/v1/sources/{work}", headers=headers).json()["code"], named

    def may_be_told(work):
        edit(
            store,
            lambda c: [
                setattr(rights_of(c, work), "privacy_status", "cleared"),
                setattr(rights_of(c, work), "metadata_public", True),
            ],
            lift=True,
        )
        edit(store, lambda c: setattr(rights_of(c, work), "metadata_public", False))
        code, named = told_of(work)
        assert code == "withdrawn" and [e["work"] for e in named] == [by_ids(work)]

    may_be_told(other)
    assert admin.main(["withdraw-confidentially", "--work", other]) == 0  # already withdrawn: withheld
    assert told_of(other) == ("unavailable", [])
    with pytest.raises(SystemExit):
        admin.main(["withdraw-confidentially", "--work", other])  # nothing left to withhold
    may_be_told(other)
    edit(store, lambda c: setattr(rights_of(c, other), "metadata_public", True))
    assert admin.main(["withdraw-confidentially", "--work", other]) == 0
    assert told_of(other) == ("unavailable", [])


UNNAMED = {"scope_disclosure": "revalidate_releases", "action": "revalidate", "reason_code": None}


def test_a_text_withdrawn_for_privacy_names_nothing_to_anyone_though_its_record_stays_public(
    surfaces, cleared, tmp_path
):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    store.save(cleared)
    work, other = cleared.sources[0].id, cleared.sources[1].id
    # Keyed consumers filtered by another record, by a keyword, and by the text's country.
    filters = {"other": {"work": other}, "q": {"q": "zebra"}, "ng": {"jurisdiction": "ng"}}
    tokens = {
        name: client.get("/api/v1/changes", params=params, headers=headers).json()["resume_token"]
        for name, params in filters.items()
    }
    # The record's privacy review no longer clears its text: the record stays public, its text is
    # withdrawn, and the reason is privacy.
    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "blocked"))
    [stored] = [e for e in events(store) if e["event_type"] == "withdrawal"]
    assert stored["version_id"] == "test-version"
    assert stored["payload"]["withdrawal"] == {"action": "stop_serving", "reason_code": "privacy"}
    # Nothing else in that write names the record: the withdrawal is alone in its publication revision.
    assert [
        e["event_type"] for e in events(store) if e["publication_revision"] == stored["publication_revision"]
    ] == ["withdrawal"]

    def unnamed(event):
        assert event["withdrawal"] == UNNAMED and event["summary"].startswith("A previously public record")
        assert (event["work"], event["version"], event["jurisdiction"]) == (None, None, None)
        assert (event["sources"], event["changed_fields"], event["rights_revision"]) == ([], [], None)

    for path, kwargs in (
        ("/api/v1/changes", {"headers": headers}),
        ("/api/changes", {}),
        ("/site/v1/changes", {}),
    ):
        [event] = feed_withdrawals(client, path, **kwargs)
        unnamed(event)
    for name, params in filters.items():  # a notice: every filter but the type selects it
        [event] = feed_withdrawals(
            client, "/api/v1/changes", params=params | {"resume_token": tokens[name]}, headers=headers
        )
        unnamed(event)
    unnamed(client.get(f"/api/v1/changes/{stored['event_id']}", headers=headers).json())
    assert client.get(f"/api/v1/sources/{work}", headers=headers).status_code == 200  # still public
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    for refused in (
        client.get("/api/v1/versions/test-version/text", headers=headers),
        client.get("/api/v1/anchors/test-node", headers=headers),
        bare.get("/versions/test-version/text"),
    ):
        assert refused.status_code == 404 and refused.json()["code"] == "unavailable", refused.request.url
    check = {"items": [{"anchor_id": "test-node"}]}
    assert (
        client.post("/api/v1/currentness", json=check, headers=headers).json()["results"][0]["result"]
        == "unavailable"
    )

    # The record is withdrawn later for a reason that may be told: it is named to keyed callers, and its
    # text, withdrawn for privacy, stays unnamed and unavailable.
    edit(
        store,
        lambda c: [
            setattr(rights_of(c, work), "privacy_status", "cleared"),
            setattr(rights_of(c, work), "metadata_public", False),
        ],
        lift=True,
    )
    text_, record = sorted(
        feed_withdrawals(client, "/api/v1/changes", headers=headers), key=lambda e: e["publication_revision"]
    )
    unnamed(text_)
    assert record["work"] == by_ids(work) and record["withdrawal"]["reason_code"] == "rights_changed"
    assert client.get(f"/api/v1/sources/{work}", headers=headers).json()["code"] == "withdrawn"
    assert client.get("/api/v1/versions/test-version/text", headers=headers).json()["code"] == "unavailable"


def mcp_call(client, name, arguments, headers=None):
    answer = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers=headers or {},
    )
    assert answer.status_code == 200, answer.text
    result = answer.json()["result"]
    assert not result["isError"], result
    return __import__("json").loads(result["content"][0]["text"])


def test_keyed_mcp_tools_are_told_of_withdrawals_what_the_keyed_feed_is(surfaces, cleared):
    store, client, headers = surfaces
    store.save(cleared)
    work = cleared.sources[0].id
    edit(store, lambda c: setattr(rights_of(c, work), "metadata_public", False))
    anonymous = TestClient(create_app(store=store))  # the public API's MCP, without a key
    [keyed] = [
        e for e in mcp_call(client, "list_changes", {}, headers)["events"] if e["event_type"] == "withdrawal"
    ]
    assert keyed["work"] == by_ids(work) and keyed["withdrawal"]["scope_disclosure"] == "named"
    assert mcp_call(client, "get_change", {"event_id": keyed["event_id"]}, headers)["work"] == by_ids(work)
    [plain] = [
        e for e in mcp_call(anonymous, "list_changes", {})["events"] if e["event_type"] == "withdrawal"
    ]
    assert plain["work"] is None and plain["withdrawal"] == UNNAMED
    assert mcp_call(anonymous, "get_change", {"event_id": keyed["event_id"]})["work"] is None
    items = {"items": [{"anchor_id": "test-node"}, {"anchor_id": "no-such-anchor"}]}
    checked = mcp_call(client, "check_currentness", items, headers)["results"]
    assert [r["result"] for r in checked] == ["withdrawn", "unavailable"]
    assert [r["result"] for r in mcp_call(anonymous, "check_currentness", items)["results"]] == [
        "unavailable",
        "unavailable",
    ]

    # The record reads answer as REST's do: withdrawn to a keyed caller, unavailable otherwise.
    def refusal(client, name, arguments, headers=None):
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        result = client.post("/mcp", json=call, headers=headers or {}).json()["result"]
        assert result["isError"], result
        return result["structuredContent"]["code"]

    for tool in ("get_source", "get_relationships", "list_expressions"):
        assert refusal(client, tool, {"source_id": work}, headers) == "withdrawn", tool
        assert refusal(anonymous, tool, {"source_id": work}) == "unavailable", tool
    assert refusal(client, "get_anchor", {"anchor_id": "test-node"}, headers) == "withdrawn"
    assert refusal(anonymous, "get_anchor", {"anchor_id": "test-node"}) == "unavailable"
    assert refusal(client, "get_source", {"source_id": "no-such-record"}, headers) == "unavailable"


def test_atom_and_rss_are_well_formed_and_escape_titles(feed, cleared):
    from email.utils import parsedate_to_datetime

    store, client = feed
    cleared.sources[0].title = 'Rights & "Duties" <Act> 2011'
    store.save(cleared)
    atom = ET.fromstring(client.get("/changes/feed.atom").text)
    a = "{http://www.w3.org/2005/Atom}"
    for name in ("id", "title", "updated", "author"):
        assert atom.find(a + name) is not None, name
    entries = atom.findall(a + "entry")
    assert entries
    for entry in entries:
        assert entry.find(a + "id").text.startswith("urn:uuid:")
        assert entry.find(a + "title").text and entry.find(a + "link").get("href").startswith("http")
        datetime.fromisoformat(entry.find(a + "updated").text.replace("Z", "+00:00"))
    assert any('Rights & "Duties" <Act> 2011' in e.find(a + "title").text for e in entries)

    channel = ET.fromstring(client.get("/changes/feed.rss").text).find("channel")
    for name in ("title", "link", "description"):
        assert channel.find(name).text, name
    for item in channel.findall("item"):
        assert item.find("guid").get("isPermaLink") == "false"
        parsedate_to_datetime(item.find("pubDate").text)


def test_a_feed_names_itself_by_its_https_address_behind_the_load_balancer(feed, monkeypatch):
    """The service sees plain http behind the load balancer; a feed's own address is still https."""
    _, client = feed
    monkeypatch.setenv("PUBLIC_DOMAIN", "open.alvary.ai")
    atom = ET.fromstring(client.get("/changes/feed.atom", params={"jurisdiction": "ng"}).text)
    a = "{http://www.w3.org/2005/Atom}"
    own = "https://testserver/changes/feed.atom?jurisdiction=ng"
    assert atom.find(a + "id").text == own
    assert [link.get("href") for link in atom.findall(a + "link") if link.get("rel") == "self"] == [own]
    channel = ET.fromstring(client.get("/changes/feed.rss").text).find("channel")
    self_link = channel.find("{http://www.w3.org/2005/Atom}link")
    assert self_link.get("href") == "https://testserver/changes/feed.rss"
    assert channel.find("link").text == "https://open.alvary.ai/changes"


def withdrawals(client):
    return [e for e in client.get("/changes").json()["events"] if e["event_type"] == "withdrawal"]


def test_a_withdrawn_text_version_is_named_with_what_to_do_and_why(feed, cleared):
    store, client = feed
    store.save(cleared)
    work = cleared.sources[0].id
    # The text's approval is withdrawn while the record stays public: a correction, named.
    edit(
        store,
        lambda c: setattr(next(r for r in c.rights if r.source_id == work), "approved_content_hashes", []),
    )
    [withdrawn] = withdrawals(client)
    assert withdrawn["work"]["id"] == work and withdrawn["version"]["id"] == "test-version"
    assert withdrawn["version"]["content_hash"] == cleared.versions[0].content_hash
    assert withdrawn["withdrawal"] == {
        "scope_disclosure": "named",
        "action": "stop_serving",
        "reason_code": "correction",
    }
    assert [e["version_id"] for e in events(store) if e["event_type"] == "withdrawal"] == ["test-version"]


def test_an_expired_rights_review_withdraws_its_text_within_one_worker_run(feed, cleared):
    from sqlalchemy import select, text, update

    from api.store import tables
    from changes.record import expired, namespace

    store, client = feed
    store.save(cleared)
    work = cleared.sources[0].id
    rights = tables["rights"]
    with store.engine.begin() as conn:  # an expiry date already past, written without publishing
        payload = conn.scalar(select(rights.c.payload).where(rights.c.source_id == work))
        payload["expires_at"] = "2020-01-01T00:00:00+00:00"
        conn.execute(update(rights).where(rights.c.source_id == work).values(payload=payload))
    assert withdrawals(client) == []  # unseen until something compares the work
    with store.engine.begin() as conn:
        assert expired(conn) == 2  # the withdrawal, and the rights record's revision with its new expiry
    [revised] = of_type(client, "rights_changed")[1:]
    assert revised["changed_fields"] == ["expires_at"] and revised["rights"]["decision"]["full_text"] is False
    [withdrawn] = withdrawals(client)
    assert withdrawn["version"]["id"] == "test-version"
    assert withdrawn["withdrawal"]["action"] == "stop_serving"
    assert withdrawn["withdrawal"]["reason_code"] == "rights_changed"

    def state_written():
        with store.engine.connect() as conn:
            published = namespace(conn).qualified(conn, "changes", "published_state")
            return conn.scalar(text(f"SELECT updated_at FROM {published} WHERE work_id = :w"), {"w": work})

    written = state_written()
    with store.engine.begin() as conn:
        assert expired(conn) == 0  # already compared: nothing new
    assert state_written() == written  # and nothing rewritten (findings 2026-11-16, item 12)
    with store.engine.begin() as conn:  # renewed, and that review has passed too: compared again
        payload = conn.scalar(select(rights.c.payload).where(rights.c.source_id == work))
        payload["expires_at"] = "2021-01-01T00:00:00+00:00"
        conn.execute(update(rights).where(rights.c.source_id == work).values(payload=payload))
    with store.engine.begin() as conn:
        assert expired(conn) == 1  # the rights record's revision
    assert state_written() > written


def test_a_published_text_says_when_its_official_file_was_retrieved_and_nothing_else_invents_a_time(
    feed, cleared
):
    store, client = feed
    store.save(cleared)
    served = {e["event_type"]: e for e in client.get("/changes").json()["events"]}
    assert set(served) == {"text_version_published", "metadata_corrected", "rights_changed"}
    # The fixture's official file was retrieved on 1 January 2026 (conftest.NOW).
    assert served["text_version_published"]["observed_at"] == "2026-01-01T00:00:00Z"
    assert (
        served["metadata_corrected"]["observed_at"] is None
        and served["rights_changed"]["observed_at"] is None
    )
    # No record or text keeps a publication date: null on every event, never guessed.
    assert all(e["publisher_published_at"] is None for e in served.values())
    stored = {e["event_type"]: e for e in events(store)}
    assert stored["text_version_published"]["observed_at"] == cleared.versions[0].retrieved_at


def test_each_change_to_a_rights_record_is_a_revision_the_text_events_name(feed, cleared, tmp_path):
    from api.v1 import create_v1_app

    store, client = feed
    v1 = TestClient(create_v1_app(store, tmp_path, lambda: []))
    work = cleared.sources[0].id
    baseline = v1.get(f"/rights/{work}/history").json()["revisions"]
    assert [(r["revision"], r["publication_revision"]) for r in baseline] == [(1, 0)]  # the seed's baseline
    store.save(cleared)  # opens the first work's text: its rights record changes
    history = v1.get(f"/rights/{work}/history").json()["revisions"]
    assert [r["revision"] for r in history] == [2, 1] and history[0]["publication_revision"] > 0
    assert history[0]["record"]["approved_content_hashes"] == [cleared.versions[0].content_hash]
    assert history[1]["record"]["approved_content_hashes"] == []
    assert v1.get(f"/rights/{work}").json()["revision"] == 2
    [published] = [
        e for e in client.get("/changes").json()["events"] if e["event_type"] == "text_version_published"
    ]
    assert published["rights_revision"] == 2
    store.save(cleared)  # nothing changed: no new revision
    assert len(v1.get(f"/rights/{work}/history").json()["revisions"]) == 2
    edit(store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", False))
    assert v1.get(f"/rights/{work}/history").json()["code"] == "unavailable"  # hidden: as if absent


def test_the_rights_history_downgrade_drops_a_baseline_but_never_history(feed, cleared, monkeypatch):
    from alembic import command
    from alembic.config import Config

    # Changes recorded with their authority stop a downgrade first (0082); off, it reaches these.
    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "off")
    # So does the start of recording by series (0087); off, no start is written.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    store, _ = feed  # seeded: each work's rights record is its baseline revision only
    config = Config("alembic.ini")

    def run(step, revision):
        with store.engine.begin() as conn:
            config.attributes["connection"] = conn
            step(config, revision)

    run(command.downgrade, "0028")
    run(command.upgrade, "head")
    store.save(cleared)  # a real revision: now history, and announced (0043 refuses first)
    with pytest.raises(RuntimeError, match="public rights history|Rights change events exist"):
        run(command.downgrade, "0028")


def of_type(client, kind):
    return [e for e in client.get("/changes").json()["events"] if e["event_type"] == kind]


def test_a_checked_repeal_or_amendment_is_a_legal_effect_and_its_correction_keeps_its_id(feed):
    from datetime import date

    from schema.models import Amendment

    store, client = feed
    assert of_type(client, "legal_effect_recorded") == []  # the seeded ISA repeal: a baseline, not news
    link = Amendment(
        id="link-ng-foi-act-2011-amends-ng-constitution-1999",
        source_id="ng-foi-act-2011",
        target_source_id="ng-constitution-1999",
        kind="amends",
        effective_date=date(2011, 5, 28),
        evidence_url="https://example.org/synthetic-amendment",
        verified=True,
    )
    edit(store, lambda c: c.amendments.append(link))
    [effect] = of_type(client, "legal_effect_recorded")
    assert effect["work"]["id"] == "ng-constitution-1999" and effect["schema_version"] == "change-event-1"
    assert (
        effect["legal_effect"]["kind"] == "amendment"
        and effect["legal_effect"]["by"]["id"] == "ng-foi-act-2011"
    )
    assert effect["legal_effect"]["effective_date"] == "2011-05-28"
    assert effect["legal_effective"] == {"from": "2011-05-28", "precision": "day"}
    assert effect["event_revision"] == 1 and effect["supersedes"] is None
    # A correction of the link is the same event's next revision, superseding the first.
    edit(
        store,
        lambda c: setattr(
            next(a for a in c.amendments if a.id == link.id), "effective_date", date(2011, 6, 1)
        ),
    )
    [first, corrected] = of_type(client, "legal_effect_recorded")
    assert corrected["event_id"] == first["event_id"] and corrected["event_revision"] == 2
    assert corrected["change_reason"] == "corrected"
    assert corrected["supersedes"] == {"event_id": first["event_id"], "event_revision": 1}
    assert corrected["legal_effect"]["effective_date"] == "2011-06-01"
    # An unchecked link is not news; nothing is said of a record that is no longer public.
    unchecked = link.model_copy(
        update={"id": "link-unchecked", "source_id": "ng-cbn-act-2007", "verified": False}
    )
    edit(store, lambda c: c.amendments.append(unchecked))
    assert len(of_type(client, "legal_effect_recorded")) == 2
    edit(
        store,
        lambda c: setattr(
            next(r for r in c.rights if r.source_id == "ng-foi-act-2011"), "metadata_public", False
        ),
    )
    assert of_type(client, "legal_effect_recorded") == []
    # The link left public view with its law: recorded as the event's withdrawal, shown only while public.
    [*_, gone] = [e for e in events(store) if e["event_type"] == "legal_effect_recorded"]
    assert gone["event_revision"] == 3 and gone["payload"]["legal_effect"]["review_state"] == "withdrawn"


DIRECTIVE = "aa-ecowas-synthetic-directive"
TRANSPOSITION = f"link-ng-foi-act-2011-transposes-{DIRECTIVE}"


def with_directive(corpus):
    """A synthetic ECOWAS directive (test only, not a real instrument), public like the Nigerian records,
    and a checked link saying the Freedom of Information Act transposes it."""
    from datetime import date

    from schema.models import Amendment, Authority, Jurisdiction, Source

    corpus.jurisdictions.append(
        Jurisdiction(id="aa-ecowas", name="Economic Community of West African States", country_code="AA")
    )
    corpus.authorities.append(
        Authority(
            id="aa-ecowas-synthetic",
            jurisdiction_id="aa-ecowas",
            name="Synthetic regional authority",
            kind="other",
            official_url="https://example.org/synthetic-authority",
        )
    )
    corpus.sources.append(
        Source(
            id=DIRECTIVE,
            jurisdiction_id="aa-ecowas",
            authority_id="aa-ecowas-synthetic",
            title="Synthetic Directive on Access to Information",
            document_type="other",
            canonical_url="https://example.org/synthetic-directive",
            citation="Synthetic Directive 1/2010",
        )
    )
    rights = next(r for r in corpus.rights if r.source_id == "ng-foi-act-2011")
    corpus.rights.append(rights.model_copy(update={"id": f"rights-{DIRECTIVE}", "source_id": DIRECTIVE}))
    corpus.amendments.append(
        Amendment(
            id=TRANSPOSITION,
            source_id="ng-foi-act-2011",
            target_source_id=DIRECTIVE,
            kind="transposes",
            effective_date=date(2011, 5, 28),
            evidence_url="https://example.org/synthetic-transposition",
            verified=True,
        )
    )


def test_a_transposition_is_an_effect_on_each_work_and_its_withdrawal_corrects_both(feed, tmp_path):
    from api.v1 import create_v1_app

    store, client = feed
    edit(store, with_directive)
    effects = of_type(client, "legal_effect_recorded")
    assert sorted(e["work"]["id"] for e in effects) == [DIRECTIVE, "ng-foi-act-2011"]  # one each
    on = {e["work"]["id"]: e for e in effects}
    assert on[DIRECTIVE]["legal_effect"]["kind"] == "transposition"
    assert on[DIRECTIVE]["legal_effect"]["by"]["id"] == "ng-foi-act-2011"
    assert on[DIRECTIVE]["summary"].endswith("was transposed by Freedom of Information Act 2011.")
    assert on["ng-foi-act-2011"]["legal_effect"]["of"] == {
        "id": DIRECTIVE,
        "title": "Synthetic Directive on Access to Information",
        "citation": "Synthetic Directive 1/2010",
    }
    assert "by" not in on["ng-foi-act-2011"]["legal_effect"]
    assert all(e["legal_effective"] == {"from": "2011-05-28", "precision": "day"} for e in effects)
    # Each side lists the other.
    api = TestClient(create_v1_app(store, tmp_path, lambda: []))

    def related(work):
        page = api.get(f"/sources/{work}/relationships").json()
        return [(i["kind"], i["source_id"]) for i in page["items"]]

    assert related("ng-foi-act-2011") == [("transposes", DIRECTIVE)]
    assert related(DIRECTIVE) == [("transposed_by", "ng-foi-act-2011")]
    assert api.get(f"/sources/{DIRECTIVE}/relationships", params={"kind": "transposes"}).json()["items"] == []

    # Withdrawn (no longer checked), each work's event is corrected once, naming the link.
    edit(store, lambda c: setattr(next(a for a in c.amendments if a.id == TRANSPOSITION), "verified", False))
    corrections = of_type(client, "legal_effect_recorded")[2:]
    assert sorted(e["work"]["id"] for e in corrections) == [DIRECTIVE, "ng-foi-act-2011"]
    for correction in corrections:
        first = on[correction["work"]["id"]]
        assert correction["event_id"] == first["event_id"] and correction["event_revision"] == 2
        assert correction["change_reason"] == "corrected"
        assert correction["supersedes"] == {"event_id": first["event_id"], "event_revision": 1}
        assert correction["legal_effect"]["review_state"] == "withdrawn"
        assert correction["legal_effect"]["kind"] == "transposition"
        assert correction["summary"] == (
            "The recorded transposition of Synthetic Directive on Access to Information by Freedom of"
            " Information Act 2011 was withdrawn."
        )
    assert {
        e["work"]["id"]: e["legal_effect"].get("by", e["legal_effect"].get("of"))["id"] for e in corrections
    } == {
        DIRECTIVE: "ng-foi-act-2011",
        "ng-foi-act-2011": DIRECTIVE,
    }
    assert related("ng-foi-act-2011") == [] and related(DIRECTIVE) == []
    assert sweep_count(store) == 0  # announced once
    # Checked again, the same events are corrected again.
    edit(store, lambda c: setattr(next(a for a in c.amendments if a.id == TRANSPOSITION), "verified", True))
    restored = of_type(client, "legal_effect_recorded")[4:]
    assert sorted((e["work"]["id"], e["event_revision"]) for e in restored) == [
        (DIRECTIVE, 3),
        ("ng-foi-act-2011", 3),
    ]
    assert all("review_state" not in e["legal_effect"] for e in restored)


def test_a_withdrawn_repeal_corrects_its_one_event_whatever_withdrew_it(feed):
    from datetime import date

    from schema.models import Amendment

    store, client = feed
    link = Amendment(
        id="link-ng-foi-act-2011-repeals-ng-cbn-act-2007",
        source_id="ng-foi-act-2011",
        target_source_id="ng-cbn-act-2007",
        kind="repeals",
        effective_date=date(2011, 5, 28),
        evidence_url="https://example.org/synthetic-repeal",
        verified=True,
    )
    edit(store, lambda c: c.amendments.append(link))
    [first] = of_type(client, "legal_effect_recorded")
    assert first["work"]["id"] == "ng-cbn-act-2007" and first["legal_effect"]["kind"] == "repeal"
    assert (
        first["summary"]
        == "Central Bank of Nigeria Act 2007 was repealed by Freedom of Information Act 2011."
    )
    assert "review_state" not in first["legal_effect"]
    # Deleted outright, the link's event is corrected on the repealed law only.
    with store.engine.begin() as conn:
        conn.execute(text("DELETE FROM amendments WHERE id = :id"), {"id": link.id})
        sweep(conn)
    [_, withdrawn] = of_type(client, "legal_effect_recorded")
    assert withdrawn["event_id"] == first["event_id"] and withdrawn["event_revision"] == 2
    assert (
        withdrawn["work"]["id"] == "ng-cbn-act-2007"
        and withdrawn["legal_effect"]["review_state"] == "withdrawn"
    )
    assert withdrawn["legal_effect"]["by"]["id"] == "ng-foi-act-2011"
    assert withdrawn["summary"] == (
        "The recorded repeal of Central Bank of Nigeria Act 2007 by Freedom of Information Act 2011 was withdrawn."
    )
    # Recorded again as an amendment instead: a new link, with its own event.
    edit(
        store, lambda c: c.amendments.append(link.model_copy(update={"id": "link-amends", "kind": "amends"}))
    )
    *_, amended = of_type(client, "legal_effect_recorded")
    assert amended["event_id"] != first["event_id"] and amended["legal_effect"]["kind"] == "amendment"
    assert len(of_type(client, "legal_effect_recorded")) == 3


def test_a_status_correction_says_what_it_was_and_only_for_fields_never_withheld(feed):
    store, client = feed
    work = "ng-foi-act-2011"
    # The catalogue records the Act as current (checkpoint 18290ac6); the correction sets it back.
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == work), "legal_status", "unknown"))
    [status] = of_type(client, "metadata_corrected")
    assert status["changed_fields"] == ["legal_status"] and status["previous"] == {"legal_status": "current"}
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == work), "summary", "A new summary."))
    summary = of_type(client, "metadata_corrected")[-1]
    assert summary["changed_fields"] == ["summary"] and summary["previous"] == {}
    # Each correction of the record is its own change, never a revision superseding the earlier one,
    # which stays readable as it was.
    assert summary["event_id"] != status["event_id"]
    assert (summary["event_revision"], summary["supersedes"]) == (
        status["event_revision"],
        status["supersedes"],
    )
    assert (status["event_revision"], status["supersedes"]) == (1, None)
    assert client.get(f"/changes/{status['event_id']}").json()["previous"] == {"legal_status": "current"}


def rights_of(corpus, work):
    return next(r for r in corpus.rights if r.source_id == work)


def test_every_revision_of_a_public_records_rights_record_is_announced(feed, cleared, tmp_path):
    from api.v1 import create_v1_app

    store, client = feed
    v1 = TestClient(create_v1_app(store, tmp_path, lambda: []))
    work = cleared.sources[0].id
    store.save(cleared)  # its text opened: revision 2 of its rights record
    [opened] = of_type(client, "rights_changed")
    assert opened["work"]["id"] == work and opened["rights_revision"] == 2
    assert opened["rights"] == {
        "revision": 2,
        "decision": {"metadata": True, "full_text": True, "reasons": []},
    }
    assert {"status", "licence"} <= set(opened["changed_fields"])
    assert "approved_content_hashes" not in opened["changed_fields"]  # text events say what text there is
    assert opened["rights"]["decision"] == v1.get(f"/rights/{work}").json()["decision"]
    # The other events of a record now name the revision in force too.
    [status] = of_type(client, "metadata_corrected")
    assert status["changed_fields"] == ["rights_status"] and status["rights_revision"] == 2

    def change(**fields):
        before = len(events(store))
        edit(store, lambda c: [setattr(rights_of(c, work), k, v) for k, v in fields.items()])
        return [e["event_type"] for e in events(store)[before:]], of_type(client, "rights_changed")[-1]

    # Conditions, attribution, licence and expiry: no status, text or catalogue detail changes, and
    # each is announced, with its new revision.
    kinds, met = change(conditions=["Show the publisher's notice."], conditions_satisfied=True)
    assert kinds == ["rights_changed"] and met["changed_fields"] == ["conditions", "conditions_satisfied"]
    kinds, reworded = change(conditions=["Show the publisher's notice with each text."])
    assert kinds == ["rights_changed"] and reworded["changed_fields"] == ["conditions"]
    assert reworded["rights_revision"] == reworded["rights"]["revision"] == 4
    assert reworded["summary"] == f"The rights record for {cleared.sources[0].title} changed (conditions)."
    assert v1.get(f"/rights/{work}").json()["revision"] == 4
    kinds, attributed = change(attribution_text="Synthetic test author, with thanks")
    assert kinds == ["rights_changed"] and attributed["changed_fields"] == ["attribution_text"]
    kinds, licensed = change(licence="TEST-ONLY-ANOTHER-LICENCE")
    assert kinds == ["rights_changed"] and licensed["changed_fields"] == ["licence"]
    kinds, renewed = change(expires_at=datetime.fromisoformat("2099-01-01T00:00:00+00:00"))
    assert kinds == ["rights_changed"] and renewed["changed_fields"] == ["expires_at"]
    assert renewed["rights"]["revision"] == 7 and renewed["change_reason"] is None
    # A status change is still a correction of the record's rights status as well.
    kinds, conditional = change(status="OPEN_WITH_CONDITIONS")
    assert sorted(kinds) == ["metadata_corrected", "rights_changed"]
    assert conditional["changed_fields"] == ["status"]
    assert of_type(client, "metadata_corrected")[-1]["previous"] == {"rights_status": "OPEN"}
    assert (
        len(of_type(client, "rights_changed"))
        == len(client.get("/changes", params={"type": "rights_changed"}).json()["events"])
        == 7
    )
    # A record that is not public is never named: its rights record's revisions are not announced.
    hidden = cleared.sources[1].id
    edit(store, lambda c: setattr(rights_of(c, hidden), "metadata_public", False))
    before = len(events(store))
    edit(store, lambda c: setattr(rights_of(c, hidden), "licence", "TEST-ONLY-HIDDEN"))
    assert events(store)[before:] == []
    assert all((e["work"] or {}).get("id") != hidden for e in of_type(client, "rights_changed"))


def test_a_text_that_replaces_another_names_the_provisions_it_adds_removes_and_changes(
    feed, cleared, tmp_path, monkeypatch
):
    from hashlib import sha256

    from schema.models import StructureNode

    store, client = feed
    store.save(cleared)  # the first text: one provision, "section/1"
    work = cleared.sources[0].id
    head = "Synthetic fixture — not legislation.\nSection 1. Test changed."
    text_ = head + "\nSection 2. Added.\n"
    digest = sha256(text_.encode()).hexdigest()
    replacement = cleared.versions[0].model_copy(
        update={
            "id": "test-version-2",
            "canonical_text": text_,
            "content_hash": digest,
            "prior_version_id": "test-version",
        }
    )

    def node(id_, locator, start, end):
        return StructureNode(
            id=id_, source_id=work, version_id="test-version-2", kind="section", locator=locator,
            order=0, start_byte=start, end_byte=end, source_hash=digest,
        )  # fmt: skip

    nodes = [
        node("test-node-2-1", "section/1", 0, len(head.encode())),
        node("test-node-2-2", "section/2", len(head.encode()) + 1, len(text_.encode()) - 1),
    ]

    def publish_replacement(corpus):
        corpus.versions.append(replacement)
        corpus.structure.extend(nodes)
        rights = next(r for r in corpus.rights if r.source_id == work)
        rights.approved_content_hashes = [*rights.approved_content_hashes, digest]
        rights.approved_versions = sorted({*rights.approved_versions, replacement.id})  # by name (Phase D)

    edit(store, publish_replacement)
    [event] = [e for e in of_type(client, "text_version_published") if e["version"]["id"] == "test-version-2"]
    assert event["change_reason"] == "extraction_correction"  # read again from the same original file
    assert event["work"]["legal_status"] == "current"  # as the catalogue has it now
    assert event["version_diff"] == {
        "prior_version_id": "test-version",
        "added": ["section/2"],
        "removed": [],
        "changed": ["section/1"],
        "truncated": False,
    }

    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository
    from changes.feed import Filters, Tokens
    from rights.policy import public_corpus

    with store.engine.connect() as conn:
        original_projection = Feed(conn, None).event(event["event_id"])
        assert original_projection["version_diff"] == event["version_diff"]
    policy = tmp_path / "lineage.json"
    with monkeypatch.context() as changes:
        changes.setenv("ALVARY_LINEAGE_RESTRICTIONS_FILE", str(policy))
        for hidden in (False, True):
            policy.write_text(
                json.dumps(
                    {
                        "deny_comparison": ["test-version"] if not hidden else [],
                        "deny_reference": ["test-version"] if hidden else [],
                    }
                )
            )
            with store.engine.connect() as conn:
                feed_reader = Feed(conn, Tokens({"local": b"4" * 32}, "local"), keyed=True)
                single = feed_reader.event(event["event_id"])
                events = feed_reader.page(Filters.parse({"type": ["text_version_published"]}))["events"]
                assert next(e for e in events if e["event_id"] == event["event_id"]) == single
                assert single["version_diff"] is None
                assert single["change_reason"] == ("unknown" if hidden else "extraction_correction")
                versions = LegacyCatalogue(LegacyRepository(conn)).versions(work).items
            for items in (versions, public_corpus(store.load()).versions):
                assert next(v for v in items if v.id == replacement.id).prior_version_id == (
                    None if hidden else "test-version"
                )
        policy.unlink()
        with store.engine.connect() as conn:
            assert Feed(conn, None).event(event["event_id"])["version_diff"] is None
    assert next(v for v in store.load().versions if v.id == replacement.id).prior_version_id == "test-version"
    with store.engine.connect() as conn:
        assert Feed(conn, None).event(event["event_id"]) == original_projection

    def retire_parent(corpus):
        next(r for r in corpus.rights if r.source_id == work).approved_content_hashes = [digest]

    # The publisher retires the replaced text in the same run: the comparison is still delivered.
    edit(store, retire_parent)
    [replayed] = [
        e for e in of_type(client, "text_version_published") if e["version"]["id"] == "test-version-2"
    ]
    assert replayed["event_id"] == event["event_id"]
    assert replayed["version_diff"] == event["version_diff"]

    # Both texts are withdrawn in confidence; only the newer one returns. The earlier one is not named again.
    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "blocked"))

    def clear(corpus):
        rights_of(corpus, work).privacy_status = "cleared"

    edit(store, clear, lift=True)
    again = [e for e in of_type(client, "text_version_published") if e["version"]["id"] == "test-version-2"]
    assert again and all(e["version_diff"] is None for e in again)

    # Reauthorising both versions does not clear a confidentiality cutoff on a past comparison.
    from changes.feed import Filters, Tokens

    old_hash = cleared.versions[0].content_hash
    edit(store, lambda c: setattr(rights_of(c, work), "approved_content_hashes", [old_hash, digest]))
    for retire in (False, True):
        if retire:
            edit(store, retire_parent)
        for keyed in (False, True):
            with store.engine.connect() as conn:
                replay = Feed(conn, Tokens({"local": b"1" * 32}, "local"), keyed=keyed)
                events = replay.page(Filters.parse({"type": ["text_version_published"]}))["events"]
            old = next(e for e in events if e["event_id"] == event["event_id"])
            assert old["version_diff"] is None


def test_a_country_losing_its_last_record_or_gaining_its_first_is_a_coverage_change(feed):
    store, client = feed

    def every_record(public):
        def change(corpus):
            for rights in corpus.rights:
                rights.metadata_public = public

        return change

    edit(store, every_record(False))
    [lost] = [e for e in events(store) if e["event_type"] == "coverage_changed"]
    assert lost["event_revision"] == 1 and lost["supersedes_event_id"] is None
    assert lost["payload"]["schema_version"] == "change-event-1"
    assert lost["payload"]["coverage"] == {"has_public_records": False}

    edit(store, every_record(True))
    gained = [e for e in events(store) if e["event_type"] == "coverage_changed"][-1]
    assert gained["event_id"] != lost["event_id"]
    assert gained["payload"]["coverage"] == {"has_public_records": True}
    served = of_type(client, "coverage_changed")
    assert served and all(e["schema_version"] == "change-event-1" for e in served)


# Migrations 0029-0031, 0034 and 0035 grant their tables only to capability roles that already exist;
# the provision bundles v0029-v0031, v0034 and v0035 grant the same to roles created afterwards. A key
# without a schema is in the changes schema.
LATER_TABLES = {
    "rights_revision": {"release": {"SELECT", "INSERT"}, "serving": {"SELECT"}},
    "link_state": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "text_unit": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "text_index_state": {"release": {"SELECT", "UPDATE"}, "serving": {"SELECT"}},
    "document_unit": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "event_state": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "index_generation": {"release": {"SELECT", "INSERT", "UPDATE"}, "serving": {"SELECT"}},
    "index_job": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "engine_state": {"release": {"SELECT", "INSERT", "UPDATE"}, "serving": {"SELECT"}},
    "membership_state": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "suspension_state": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    "treatment_state": {"release": {"SELECT", "INSERT", "UPDATE", "DELETE"}, "serving": {"SELECT"}},
    # The guard reads every table of the corpus schema (bundle v0003).
    "corpus.citation": {
        "release": {"SELECT", "INSERT", "UPDATE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
    "corpus.judicial_treatment": {
        "release": {"SELECT", "INSERT", "UPDATE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
    "corpus.membership": {
        "release": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
    "corpus.membership_suspension": {
        "release": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
    "corpus.legal_event": {
        "release": {"SELECT", "INSERT", "UPDATE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
    "corpus.currentness_profile": {
        "release": {"SELECT", "INSERT", "UPDATE"},
        "serving": {"SELECT"},
        "guard": {"SELECT"},
    },
}


@pytest.mark.fresh_migrations
def test_roles_provisioned_after_migrating_get_exactly_the_later_change_log_grants(pg_engine):
    migrate(pg_engine)
    with pg_engine.begin() as conn:
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        roles = provision_roles(conn, ns)
    try:
        with pg_engine.connect() as conn:
            privileges = ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"]
            if conn.scalar(text("SELECT current_setting('server_version_num')::int")) >= 170000:
                privileges.append("MAINTAIN")
            held = {
                table: {
                    kind: {
                        privilege
                        for privilege in privileges
                        if conn.scalar(
                            text("SELECT has_table_privilege(:role, :table, :privilege)"),
                            {
                                "role": role,
                                "table": ns.qualified(
                                    conn, *(table.split(".") if "." in table else ("changes", table))
                                ),
                                "privilege": privilege,
                            },
                        )
                    }
                    for kind, role in roles.items()
                }
                for table in LATER_TABLES
            }
            for kind in ("release", "serving"):
                assert conn.scalar(
                    text("SELECT has_schema_privilege(:role, :schema, 'USAGE')"),
                    {"role": roles[kind], "schema": ns.schema("changes")},
                )
        assert held == {
            table: {kind: expected.get(kind, set()) for kind in roles}
            for table, expected in LATER_TABLES.items()
        }
    finally:
        with pg_engine.begin() as conn:
            quote = conn.dialect.identifier_preparer.quote_identifier
            for kind in ("policy", "staging", "corpus"):
                conn.execute(text(f"DROP SCHEMA {quote(ns.schema(kind))} CASCADE"))
            for role in roles.values():
                conn.execute(text(f"DROP OWNED BY {quote(role)}"))
                conn.execute(text(f"DROP ROLE {quote(role)}"))


# --- a confidential withdrawal discloses nothing further -----------------------------------------------

# A privacy field, under any name, or a sentence saying where a privacy review stands.
PRIVATE = re.compile(
    r'"[a-z_]*privacy[a-z_]*"\s*:|privacy[ _]status|privacy review|"reason_code":\s*"privacy"', re.I
)
VERSION, ANCHOR = "test-version", "test-node"


def every_public_answer(store, client, headers, work, citation) -> dict[str, str]:
    """The body of every public answer that could name a record or a text or say why one left, keyed and
    not, by what was asked: the website's routes, the anonymous API, REST, MCP, the feeds, and each event as
    a keyed organisation's inbox, digests and webhooks read it (they all read through Feed.project)."""
    from changes.feed import Feed, _Visibility

    record = (
        f"/sources/{work}",
        f"/sources/{work}/versions",
        f"/sources/{work}/relationships",
        f"/rights/{work}",
    )
    feeds = (
        "/changes?limit=100",
        "/changes/recent",
        "/changes/feed.atom",
        "/changes/feed.rss",
        "/change-coverage",
    )
    lists = ("/sources?limit=100", "/search?q=act", "/coverage", "/releases")
    plain = [
        *(f"/site/v1{path}" for path in (*record, *feeds, *lists, "/project")),
        *(f"/api{path}" for path in (*record, *feeds, *lists, "/project")),
        "/sitemap.xml",
    ]
    keyed = [
        f"/api/v1{path}"
        for path in (
            *record, *feeds, *lists, f"/rights/{work}/history", f"/sources/{work}/expressions",
            f"/versions/{VERSION}/text", f"/versions/{VERSION}/structure", f"/anchors/{ANCHOR}",
            f"/citations/{quote(citation)}", "/search/text?q=Synthetic", "/retrieve?q=Synthetic",
            "/jurisdictions",
        )
    ]  # fmt: skip
    found = {path: client.get(path).text for path in plain}
    found |= {path: client.get(path, headers=headers).text for path in keyed}
    check = {"items": [{"anchor_id": ANCHOR}]}  # asked by version, the answer repeats what was asked
    found["POST /api/v1/currentness"] = client.post("/api/v1/currentness", json=check, headers=headers).text
    stored = events(store)
    for event in stored:
        found[f"/site/v1/changes/{event['event_id']}"] = client.get(
            f"/site/v1/changes/{event['event_id']}"
        ).text
        found[f"/api/v1/changes/{event['event_id']}"] = client.get(
            f"/api/v1/changes/{event['event_id']}", headers=headers
        ).text
    calls = [
        ("list_changes", {}), ("get_source", {"source_id": work}), ("get_relationships", {"source_id": work}),
        ("list_expressions", {"source_id": work}), ("get_anchor", {"anchor_id": ANCHOR}),
        ("search_catalogue", {"query": "act"}), ("search_text", {"query": "Synthetic"}),
        ("retrieve_evidence", {"query": "Synthetic"}), ("resolve_citation", {"citation": citation}),
        ("check_currentness", check), ("get_coverage", {}),
        *(("get_change", {"event_id": str(event["event_id"])}) for event in stored),
    ]  # fmt: skip
    anonymous = TestClient(create_app(store=store))
    for number, (tool, arguments) in enumerate(calls):
        call = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments},
        }  # fmt: skip
        found[f"MCP keyed {number} {tool}"] = client.post("/mcp", json=call, headers=headers).text
        found[f"MCP {number} {tool}"] = anonymous.post("/mcp", json=call).text
    with store.engine.connect() as conn:
        for name, keyed_reader in (("keyed", True), ("unkeyed", False)):
            reader, visible = Feed(conn, None, keyed=keyed_reader), _Visibility(conn)
            for event in stored:
                found[f"projected {name} {event['event_id']}"] = json.dumps(
                    reader.project(dict(event), visible)
                )
    return found


def released(store, root, name) -> dict[str, str]:
    """Every file of a metadata release and a full release made now, by path."""
    from exports.release import write_release

    corpus = store.load()
    folders = (
        write_release(corpus, root, name, "ng", metadata_only=True),
        write_release(corpus, root, name, "ng"),
    )
    return {str(path): path.read_text() for folder in folders for path in folder.iterdir()}


def said_of(answers: dict[str, str], *words: str) -> dict[str, list[str]]:
    return {word: [path for path, body in answers.items() if word in body] for word in words}


def withdrawing(store, cleared, tmp_path):
    """The record with its text, public; a link from it to another record, public; and a release that holds
    them; what a confidential withdrawal must then leave nothing of."""
    work = cleared.sources[0].id
    other = cleared.sources[1].id
    digest_ = next(v.content_hash for v in cleared.versions if v.id == VERSION)
    cleared.amendments.append(
        Amendment(
            id="link-under-test", source_id=work, target_source_id=other, kind="repeals",
            evidence_url="https://example.org/link", verified=True,
        )
    )  # fmt: skip
    store.save(cleared)
    return work, other, digest_


def test_a_record_withdrawn_in_confidence_is_named_nowhere_public(surfaces, cleared, tmp_path, monkeypatch):
    store, client, headers = surfaces
    work, other, digest_ = withdrawing(store, cleared, tmp_path)
    citation = cleared.sources[0].citation
    title = cleared.sources[0].title
    root = tmp_path / "releases"
    from api.release_adapter import LegacyReleases

    before = every_public_answer(store, client, headers, work, citation)
    made = released(store, root, "2026-11-01")
    reach = said_of(before | made, work, title, VERSION, digest_)
    assert all(reach.values()), reach  # the walk reaches every one of them while they are public
    assert LegacyReleases(store, root, bulk_text=True).listing()
    # The legal effect on the other record names it, while it is public.
    shown = client.get("/site/v1/changes", params={"limit": 100}).json()["events"]
    assert any(e["event_type"] == "legal_effect_recorded" and work in json.dumps(e) for e in shown)

    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0

    after = every_public_answer(store, client, headers, work, citation)
    assert LegacyReleases(store, root, bulk_text=True).listing() == []  # what was released names it
    after |= released(store, root, "2026-11-02")
    found = said_of(after, work, title, citation, VERSION, digest_)
    assert not any(found.values()), found
    assert not [path for path, body in after.items() if PRIVATE.search(body)]
    # The record it was linked to stays, and says nothing of it.
    assert client.get(f"/site/v1/sources/{other}").status_code == 200
    [withdrawal] = [e for e in events(store) if e["event_type"] == "withdrawal"]
    assert "withdrawal" not in withdrawal["payload"]


def test_a_text_withdrawn_in_confidence_is_named_nowhere_public_though_its_record_is(
    surfaces, cleared, tmp_path
):
    store, client, headers = surfaces
    work, _, digest_ = withdrawing(store, cleared, tmp_path)
    citation = cleared.sources[0].citation
    root = tmp_path / "releases"
    from api.release_adapter import LegacyReleases

    before = every_public_answer(store, client, headers, work, citation)
    made = released(store, root, "2026-11-01")
    reach = said_of(before | made, VERSION, digest_)
    assert all(reach.values()), reach
    history = client.get(f"/api/v1/rights/{work}/history", headers=headers).json()["revisions"]
    told_revision = client.get(f"/api/v1/rights/{work}", headers=headers).json()["revision"]
    assert history[0]["record"]["approved_content_hashes"] == [digest_]
    had = {str(e["event_id"]) for e in events(store)}

    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "blocked"))

    after = every_public_answer(store, client, headers, work, citation)
    assert LegacyReleases(store, root, bulk_text=True).listing() == []  # those bundles held the text
    after |= released(store, root, "2026-11-02")
    # Only a past revision still says what it said: no new answer names the text or its hash.
    found = said_of(after, VERSION, digest_)
    assert found == {VERSION: [], digest_: [f"/api/v1/rights/{work}/history"]}, found
    assert not [path for path, body in after.items() if PRIVATE.search(body)]
    # Its one new event names nothing, in every answer; nothing else names the record since.
    [new] = [e for e in events(store) if str(e["event_id"]) not in had]
    assert new["event_type"] == "withdrawal"
    for path, kwargs in (("/site/v1/changes", {}), ("/api/v1/changes", {"headers": headers})):
        shown = client.get(path, params={"limit": 100}, **kwargs).json()["events"]
        since = [e for e in shown if e["publication_revision"] >= new["publication_revision"]]
        assert [e["work"] for e in since] == [None]
    # No revision came of it, and what each past revision said it still says.
    assert client.get(f"/api/v1/rights/{work}/history", headers=headers).json()["revisions"] == history
    rights = client.get(f"/site/v1/rights/{work}").json()
    assert rights["revision"] == told_revision and rights["record"]["approved_content_hashes"] == []
    assert rights["decision"] == {"metadata": True, "full_text": False, "reasons": ["No matching version"]}
    # Cleared again: the same text, the same rights revision, and the text back in the feed.
    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "cleared"), lift=True)
    assert client.get(f"/site/v1/rights/{work}").json()["revision"] == told_revision
    assert client.get(f"/api/v1/versions/{VERSION}/text", headers=headers).status_code == 200


def test_a_hold_reads_as_a_lapse_in_every_rights_answer(surfaces, cleared, tmp_path):
    """Whatever someone could read of a record's rights, now or by comparing with an earlier read, is the
    same for a text held for privacy as for one whose approval lapsed: neither makes a revision."""
    store, client, headers = surfaces
    store.save(cleared)
    work = cleared.sources[0].id

    def answers():
        return {
            path: client.get(path, headers=headers).json()
            for path in (
                f"/api/v1/rights/{work}",
                f"/api/v1/rights/{work}/history",
                f"/api/v1/sources/{work}",
            )
        }

    before = answers()
    assert before[f"/api/v1/rights/{work}"]["record"]["approved_content_hashes"]
    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "blocked"))
    held = answers()
    edit(store, lambda c: setattr(rights_of(c, work), "privacy_status", "cleared"), lift=True)
    assert answers() == before  # lifted: as if it had never been
    count = len([e for e in events(store) if e["event_type"] == "rights_changed"])
    edit(store, lambda c: setattr(rights_of(c, work), "approved_content_hashes", []))
    assert answers() == held
    assert len([e for e in events(store) if e["event_type"] == "rights_changed"]) == count
    assert held[f"/api/v1/rights/{work}/history"] == before[f"/api/v1/rights/{work}/history"]
    # A later revision for another reason says the same of either too.
    edit(store, lambda c: setattr(rights_of(c, work), "licence", "A later licence"))
    lapsed_later = client.get(f"/api/v1/rights/{work}/history", headers=headers).json()["revisions"][0]
    assert lapsed_later["record"]["approved_content_hashes"] == []


def test_a_withdrawal_for_a_reason_that_may_be_told_is_still_named_to_keyed_callers(surfaces, cleared):
    """The owner's ruling, 2026-10-22, beside what the tests above take away."""
    store, client, headers = surfaces
    store.save(cleared)
    work = cleared.sources[0].id
    edit(store, lambda c: setattr(rights_of(c, work), "metadata_public", False))
    [keyed] = feed_withdrawals(client, "/api/v1/changes", headers=headers)
    assert keyed["work"] == by_ids(work) and keyed["withdrawal"]["reason_code"] == "rights_changed"
    assert client.get(f"/api/v1/sources/{work}", headers=headers).json()["code"] == "withdrawn"
    [plain] = feed_withdrawals(client, "/site/v1/changes")
    assert plain["work"] is None


def test_the_privacy_review_is_in_no_rights_view_or_event(feed, cleared, tmp_path):
    from api.v1 import create_v1_app

    store, client = feed
    v1 = TestClient(create_v1_app(store, tmp_path, lambda: []))
    work = cleared.sources[0].id
    store.save(cleared)
    [opened] = of_type(client, "rights_changed")
    assert "privacy_status" not in opened["changed_fields"]
    for path in (f"/rights/{work}", f"/rights/{work}/history", f"/sources/{work}/versions"):
        assert not PRIVATE.search(v1.get(path).text), path
    # A record no text was ever cleared for: its decision says why, without saying that.
    other = cleared.sources[1].id
    reasons = v1.get(f"/rights/{other}").json()["decision"]["reasons"]
    assert reasons and not any("rivacy" in reason for reason in reasons)
    # A change to its privacy review alone is no change anyone is told of: no event, no revision.
    revision = v1.get(f"/rights/{other}").json()["revision"]
    count = len(events(store))
    edit(store, lambda c: setattr(rights_of(c, other), "privacy_status", "blocked"))
    assert len(events(store)) == count and v1.get(f"/rights/{other}").json()["revision"] == revision
    # And a change to something else in the record says only that.
    edit(store, lambda c: setattr(rights_of(c, other), "licence", "A later licence"))
    latest = of_type(client, "rights_changed")[-1]
    assert latest["changed_fields"] == ["licence"]
    assert not PRIVATE.search(json.dumps(latest))


def test_what_else_a_confidential_write_changed_waits_for_the_records_next_comparison(feed, cleared):
    store, client = feed
    work = cleared.sources[0].id
    store.save(cleared)
    before = len(events(store))

    def blocked_with_more(corpus):
        record = rights_of(corpus, work)
        record.privacy_status = "blocked"
        record.reviewer = "A later reviewer"
        next(s for s in corpus.sources if s.id == work).summary = "A later summary."

    edit(store, blocked_with_more)
    assert [e["event_type"] for e in events(store)[before:]] == ["withdrawal"]
    with store.engine.begin() as conn:
        sweep(conn)
    later = events(store)[before + 1 :]
    assert sorted(e["event_type"] for e in later) == ["metadata_corrected", "rights_changed"]
    rights = next(e for e in later if e["event_type"] == "rights_changed")
    assert rights["payload"]["changed_fields"] == ["reviewer"]
    assert rights["publication_revision"] > events(store)[before]["publication_revision"]


def test_events_recorded_before_are_read_without_the_privacy_review(feed, cleared):
    from changes.record import _insert, _Recorder, current

    store, client = feed
    work = cleared.sources[0].id
    store.save(cleared)

    def recorded(key, changed):
        with store.engine.begin() as conn:
            rec = _Recorder(conn)
            title = current(conn, [work])[work]["projection"]["title"]
            rec.add(
                "rights_changed", f"{work}:rights:{key}", work, current(conn, [work])[work], changed=changed,
                summary=f"The rights record for {title} changed ({', '.join(f.replace('_', ' ') for f in changed)}).",
                extra={"rights": {"revision": key, "decision": {"metadata": True, "full_text": False,
                                                                "reasons": ["Privacy review is incomplete"]}}},
            )  # fmt: skip
            epoch = conn.scalar(text(f"SELECT epoch FROM {rec.t['feed_state']}"))
            _insert(rec, conn.scalar(text(f"SELECT {rec.allocate}")), epoch)
        return of_type(client, "rights_changed")

    alone = recorded(90, ["privacy_status"])
    assert not any(e["rights"]["revision"] == 90 for e in alone)  # it said nothing else: not told at all
    mixed = recorded(91, ["licence", "privacy_status"])[-1]
    assert mixed["changed_fields"] == ["licence"] and mixed["rights"]["decision"]["reasons"] == []
    assert not PRIVATE.search(json.dumps(mixed)) and mixed["summary"].endswith("changed (licence).")


def test_a_record_approved_but_never_public_can_be_held_back_for_a_confidential_reason(feed, monkeypatch):
    """Consolidated findings item 35: withdraw-confidentially refused a record that was not yet public,
    and the next publishing run published it."""
    from datetime import UTC, datetime

    from test_publish import rwanda_law

    from operations import publish

    store, _ = feed
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    work = "rw-law-055-2024"
    decision = {"basis": "b", "legal_note": "n", "expires_at": "2027-10-26T00:00:00+00:00", "evidence": []}
    from schema.record import Expression

    english = rwanda_law(expressions=(Expression(language="en", authority="authoritative", this_text=True),))
    approved = [publish.Approved(work, english, ["en"], "Ada Reviewer", datetime.now(UTC))]
    assert work not in {s.id for s in store.load().sources}
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0  # never public: held back
    report = publish.publish_records(store, "rw", approved, set(), decision)
    assert "held it back for a confidential reason" in report["skipped"][work]
    assert work not in {s.id for s in store.load().sources}
    assert admin.main(["lift-privacy-block", "--work", work]) == 0
    assert publish.publish_records(store, "rw", approved, set(), decision)["published"] == [work]
    with pytest.raises(SystemExit):
        admin.main(["lift-privacy-block", "--work", work])  # nothing held any more


def test_a_withdrawal_made_while_a_run_works_survives_its_save(feed, monkeypatch):
    """Consolidated findings item 36: Store.save rewrote every row it had loaded, so a confidential
    withdrawal committed between a publishing run's load and its save was undone, and announced as added."""
    from sqlalchemy.exc import DBAPIError

    from api.store import Conflict

    store, _ = feed
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    corpus = store.load()
    work = next(r.source_id for r in corpus.rights if r.metadata_public)
    left_alone, changed = store.load(), store.load()  # two runs, started before the withdrawal
    rights = next(r for r in changed.rights if r.source_id == work)
    changed.rights[changed.rights.index(rights)] = rights.model_copy(update={"legal_note": "Edited by a run"})
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0

    def held():
        return next(r for r in store.load().rights if r.source_id == work)

    store.save(left_alone)  # a run that did not touch the record writes nothing over the withdrawal
    assert held().privacy_status == "blocked" and not held().metadata_public
    with pytest.raises(Conflict, match=f"rights-{work}|{work}"):
        store.save(changed)  # one that did is stopped, and writes nothing
    assert held().privacy_status == "blocked" and held().legal_note != "Edited by a run"
    # The last guard: the database takes a row out of "blocked" only for the lift command.
    with pytest.raises(DBAPIError, match="lifted only by lift-privacy-block"):
        with store.engine.begin() as conn:
            conn.execute(
                text(
                    'UPDATE rights SET payload = (payload::jsonb || \'{"privacy_status": "cleared"}\')::json'
                    " WHERE source_id = :w"
                ),
                {"w": work},
            )
    assert admin.main(["lift-privacy-block", "--work", work]) == 0
    assert held().privacy_status == "pending"


# --- merged records (DAT-01; D2, owner 2026-12-06; docs/specification/merged-records-proposal.md) -----------


def _merge(store, work, kept):
    """What publishing writes for a merge (operations.publish._merge_records): in one save, the kept record
    names the merged one in former_ids, and the merged one stops being public."""

    def change(corpus):
        target = next(s for s in corpus.sources if s.id == kept)
        target.former_ids = sorted({*target.former_ids, work})
        rights_of(corpus, work).metadata_public = False

    edit(store, change)


def test_a_merged_record_is_named_to_every_caller_with_the_record_to_use_instead(surfaces, cleared, tmp_path):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    store.save(cleared)
    work, kept = cleared.sources[0].id, cleared.sources[1].id
    elsewhere = client.get("/api/changes", params={"class": "judgment"}).json()["resume_token"]
    _merge(store, work, kept)

    stored = [
        e for e in events(store) if e["publication_revision"] == events(store)[-1]["publication_revision"]
    ]
    [gone] = [e for e in stored if e["event_type"] == "withdrawal"]
    assert gone["payload"]["withdrawal"] == {
        "action": "stop_serving",
        "reason_code": "merged",
        "merged_into": kept,
        "versions": ["test-version"],
    }
    [corrected] = [e for e in stored if e["event_type"] == "metadata_corrected"]
    assert corrected["work_id"] == kept and corrected["payload"]["changed_fields"] == ["former_ids"]

    named = {
        "scope_disclosure": "named",
        "action": "stop_serving",
        "reason_code": "merged",
        "merged_into": kept,
    }
    for path, extra in (
        ("/api/changes", {}),
        ("/site/v1/changes", {}),
        ("/api/v1/changes", {"headers": headers}),
    ):
        [event] = [
            e for e in feed_withdrawals(client, path, **extra) if e["work"] and e["work"]["id"] == work
        ]
        assert event["withdrawal"] == named, path
        assert event["work"] == by_ids(work) | {"document_class": cleared.sources[0].document_type}
        assert event["summary"] == f"This record was merged into {kept}; use that record instead."
    # A merge is a named event: a watcher of another class of record is not sent it.
    later = client.get("/api/changes", params={"class": "judgment", "resume_token": elsewhere}).json()
    assert not [e for e in later["events"] if e["event_type"] == "withdrawal"]
    assert client.get(f"/api/v1/sources/{kept}", headers=headers).json()["former_ids"] == [work]

    # Reads, with a key or without: 410 withdrawn, naming the record to use instead.
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    for answer in (
        client.get(f"/api/v1/sources/{work}", headers=headers),
        bare.get(f"/sources/{work}"),
        bare.get("/versions/test-version/text"),
        bare.get("/anchors/test-node"),
        client.get(f"/site/v1/sources/{work}"),
        client.get(f"/site/v1/rights/{work}"),
    ):
        assert answer.status_code == 410, answer.request.url
        body = answer.json()
        assert (body["code"], body["reason_code"], body["merged_into"]) == ("withdrawn", "merged", kept)
        assert answer.headers["cache-control"] == "no-store"
    assert client.post(f"/site/v1/sources/{work}/cited").status_code == 404
    checked = bare.post("/currentness", json={"items": [{"anchor_id": "test-node"}]}).json()["results"]
    assert (checked[0]["result"], checked[0]["merged_into"]) == (
        "withdrawn",
        kept,
    )
    anonymous = TestClient(create_app(store=store))
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_source", "arguments": {"source_id": work}},
    }
    told = anonymous.post("/mcp", json=call).json()["result"]["structuredContent"]
    assert told == {"code": "withdrawn", "reason_code": "merged", "merged_into": kept}


def test_a_merge_points_nowhere_once_its_kept_record_or_itself_is_withdrawn_in_confidence(
    surfaces, cleared, monkeypatch, tmp_path
):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    store.save(cleared)
    work, kept = cleared.sources[0].id, cleared.sources[1].id
    _merge(store, work, kept)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert bare.get(f"/sources/{work}").status_code == 410

    # The merged ID withdrawn in confidence later: it leaves the kept record's former_ids, and nothing
    # tells where it went, or that it was ever public.
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0
    assert "former_ids" not in next(s for s in store.load().sources if s.id == kept).model_dump(mode="json")
    assert bare.get(f"/sources/{work}").status_code == 404
    assert client.get(f"/site/v1/sources/{work}").status_code == 404
    for event in feed_withdrawals(client, "/api/changes"):
        assert "merged_into" not in event["withdrawal"] and event["work"] is None


def ledger(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", "merged_identity")
        return dict(conn.execute(text(f"SELECT work_id, merged_into FROM {table}")).all())


def test_a_merged_id_is_never_published_again_on_its_own_even_after_confidential_cleanup(
    surfaces, cleared, monkeypatch, tmp_path
):
    """AR09 (D2 as amended by the owner, 19 December 2026), SUB-T-AR09: a merged ID made public again is
    refused under the write lock, before anything is written and with no event; through a chain; and still
    after a confidential withdrawal took it out of the kept record's former_ids and its block was lifted,
    because corpus.merged_identity keeps it and refuses to forget it."""
    from api.store import MergedRefused
    from api.v1 import create_v1_app
    from operations import publish

    store, client, headers = surfaces
    store.save(cleared)
    work, kept, third = (s.id for s in cleared.sources[:3])
    _merge(store, work, kept)
    assert ledger(store) == {work: kept}
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))

    def refused():
        before, logged = store.load().model_dump(mode="json"), events(store)
        for _ in range(2):  # retried: the same refusal, nothing written
            corpus = store.load()
            rights_of(corpus, work).metadata_public = True
            with pytest.raises(MergedRefused):
                store.save(corpus)
        assert store.load().model_dump(mode="json") == before and events(store) == logged

    refused()
    assert bare.get(f"/sources/{work}").json()["merged_into"] == kept  # the safe redirect stays
    # A chain: the kept record merged on into a third. Neither earlier ID returns.
    corpus = store.load()
    merged, apart = publish._merge_records(corpus, {kept: third}, set())
    assert merged == [{"merged": kept, "into": third}] and not apart
    store.save(corpus)
    assert next(s for s in store.load().sources if s.id == third).former_ids == sorted([work, kept])
    assert ledger(store) == {work: kept, kept: third}
    refused()
    # Confidential cleanup takes the ID out of every visible former_ids; the refusal holds.
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", work]) == 0
    assert work not in next(s for s in store.load().sources if s.id == third).former_ids
    assert ledger(store)[work] == kept
    assert admin.main(["lift-privacy-block", "--work", work]) == 0
    refused()
    with store.engine.begin() as conn, pytest.raises(Exception, match="kept for good"):
        table = namespace(conn).qualified(conn, "corpus", "merged_identity")
        conn.execute(text(f"DELETE FROM {table} WHERE work_id = :w"), {"w": work})
    assert ledger(store)[work] == kept


@pytest.mark.fresh_migrations
def test_merges_published_before_migration_0073_are_kept_by_it(pg_engine):
    migrate(pg_engine, "0072")
    store = Store(pg_engine)
    seed(store)
    work, kept = (s.id for s in store.load().sources[:2])
    _merge(store, work, kept)  # as publishing merges: named on the kept record, out of public view
    migrate(pg_engine)
    assert ledger(store) == {work: kept}


def test_a_merge_into_a_record_later_withdrawn_in_confidence_names_neither(surfaces, cleared, tmp_path):
    from api.v1 import create_v1_app

    store, client, headers = surfaces
    store.save(cleared)
    work, kept = cleared.sources[0].id, cleared.sources[1].id
    _merge(store, work, kept)
    edit(
        store,
        lambda c: [
            setattr(rights_of(c, kept), "privacy_status", "blocked"),
            setattr(rights_of(c, kept), "metadata_public", False),
        ],
    )
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert bare.get(f"/sources/{work}").status_code == 404
    assert client.get(f"/api/v1/sources/{work}", headers=headers).status_code == 404
    for path, extra in (("/api/changes", {}), ("/api/v1/changes", {"headers": headers})):
        for event in feed_withdrawals(client, path, **extra):
            assert "merged_into" not in event["withdrawal"], path
            assert event["work"] is None or event["work"]["id"] not in (kept,), path


def test_status_only_updates_announce_field_names_once_and_no_note_values(feed):
    store, client = feed
    work = "ng-foi-act-2011"

    def status(corpus):
        source = next(s for s in corpus.sources if s.id == work)
        source.legal_status_detail = "partly_in_force"
        source.status_note = "Fictional identifying note"
        source.status_as_of = datetime(2026, 12, 7).date()

    edit(store, status)
    edit(store, status)
    [event] = of_type(client, "metadata_corrected")
    assert event["changed_fields"] == ["legal_status_detail", "status_as_of", "status_note"]
    assert not event.get("previous")
    assert "Fictional identifying note" not in json.dumps(events(store), default=str)


def test_corrected_details_are_announced_by_name_and_first_ones_are_not_a_correction(feed):
    from schema.models import DetailPerson, RecordDetails

    store, client = feed
    work = "ng-foi-act-2011"

    def signed(name):
        def change(corpus):
            source = next(s for s in corpus.sources if s.id == work)
            source.details = RecordDetails(
                form="gazette_publication", version="As enacted", signed_by=DetailPerson(name=name)
            )

        return change

    edit(store, signed("First Fictional Signatory"))
    assert of_type(client, "metadata_corrected") == []
    edit(store, signed("Second Fictional Signatory"))
    edit(store, signed("Second Fictional Signatory"))
    [event] = of_type(client, "metadata_corrected")
    assert event["changed_fields"] == ["details"] and not event.get("previous")
    assert "Fictional Signatory" not in json.dumps(events(store), default=str)


def test_comparison_page_batches_visibility_and_retirement_checks(feed, cleared):
    from hashlib import sha256
    from time import monotonic

    from sqlalchemy import event

    from changes.feed import Filters, Tokens

    store, _ = feed
    source, rights, version, node = (
        cleared.sources[0],
        cleared.rights[0],
        cleared.versions[0],
        cleared.structure[0],
    )
    works = [f"ng-example-{i}" for i in range(200)]
    for work in works:
        cleared.sources.append(
            source.model_copy(update={"id": work, "title": f"Sample {work}", "citation": work})
        )
        cleared.rights.append(
            rights.model_copy(
                update={
                    "id": "rights-" + work,
                    "source_id": work,
                    "approved_versions": ["new-" + work, "old-" + work],
                }
            )
        )
        cleared.versions.append(version.model_copy(update={"id": "old-" + work, "source_id": work}))
        cleared.structure.append(
            node.model_copy(update={"id": "n-" + work, "source_id": work, "version_id": "old-" + work})
        )
    store.save(cleared)
    tokens = Tokens({"local": b"1" * 32}, "local")
    filters = Filters.parse({"type": ["text_version_published"]})
    with store.engine.connect() as conn:
        resume = Feed(conn, tokens).page(filters, limit=200, start_now=True)["resume_token"]
    words = version.canonical_text + " New."
    digest = sha256(words.encode()).hexdigest()
    for work in works:
        cleared.versions.append(
            version.model_copy(
                update={
                    "id": "new-" + work,
                    "source_id": work,
                    "canonical_text": words,
                    "content_hash": digest,
                    "prior_version_id": "old-" + work,
                }
            )
        )
        cleared.structure.append(
            node.model_copy(
                update={
                    "id": "next-" + work,
                    "source_id": work,
                    "version_id": "new-" + work,
                    "source_hash": digest,
                    "end_byte": len(words.encode()),
                }
            )
        )
        rights_of(cleared, work).approved_content_hashes = [digest]
    store.save(cleared)
    for keyed in (False, True):
        statements = []
        with store.engine.connect() as conn:
            event.listen(conn, "before_cursor_execute", lambda *args, log=statements: log.append(args[2]))
            start = monotonic()
            page = Feed(conn, tokens, keyed=keyed).page(filters, limit=200, resume=resume)
            print("Comparison page", keyed, len(statements), round(monotonic() - start, 3))
        assert len(page["events"]) == 200
        assert all(e["version_diff"]["prior_version_id"] == "old-" + e["work"]["id"] for e in page["events"])
        assert len(statements) < 30


@pytest.mark.parametrize("disagreement", ["parent", "role", "heading", "label"])
def test_matching_locator_alone_does_not_prove_a_feed_comparison(feed, cleared, disagreement):
    from changes.record import _version_diff

    store, client = feed
    store.save(cleared)
    work = cleared.versions[0].source_id
    new = cleared.versions[0].model_copy(update={"id": "second-reading", "prior_version_id": "test-version"})
    node = cleared.structure[0].model_copy(update={"id": "second-node", "version_id": new.id})
    extras = []
    if disagreement == "parent":
        extras.append(node.model_copy(update={"id": "schedule", "kind": "schedule", "locator": "sch_2"}))
        node = node.model_copy(update={"parent_id": "schedule"})
    else:
        node = node.model_copy(
            update={
                "role": {"kind": "article"},
                "heading": {"heading": "Other duty"},
                "label": {"label": "17."},
            }[disagreement]
        )

    def apply(c):
        c.versions.append(new)
        c.structure.extend([*extras, node])
        record = next(r for r in c.rights if r.source_id == work)
        record.approved_versions = sorted({*record.approved_versions, new.id})  # published: named (Phase D)

    edit(store, apply)
    with store.engine.connect() as conn:
        assert _version_diff(conn, new.id) is None
    rows = [e for e in of_type(client, "text_version_published") if e["version"]["id"] == new.id]
    assert rows and all(
        e["work"]["id"] == work and e["version_diff"] is None and e["change_reason"] == "unknown"
        for e in rows
    )


@pytest.mark.parametrize(
    "how", ["one party", "parties taken out", "name replaced", "two alike", "by an accent", "never named"]
)
def test_a_withheld_name_kept_in_the_title_reaches_no_reader_by_any_route(
    surfaces, both_decisions, tmp_path, how
):
    """R01, KR-LK-01: the first run took the record down and the second published the name again, in the
    title, the search and the changes, for a party withheld by taking the name out or writing over it. F01: one
    party's name nearly another's. F02: the title names someone the Details never did."""
    from test_publish import Collection, marked_withheld, named_judgment, two_alike

    from schema.record import Absent

    store, client, headers = surfaces
    title = "Ada Bello v Example Services Limited"
    collection = Collection(tmp_path)
    first, then, gone = named_judgment(title=title), None, "Ada Bello"
    if how == "two alike":
        first, gone = two_alike(), "Mariam Bello"
        then = {"record": two_alike(hidden=True), "anonymisation": "partial"}
    elif how == "by an accent":
        first, gone = two_alike("José Bello", "Jose Bello"), "José Bello"
        then = {"record": two_alike("José Bello", "Jose Bello", hidden=True), "anonymisation": "partial"}
    elif how == "never named":
        nobody = first.profile.model_copy(update={"parties": ()})
        first = first.model_copy(
            update={"profile": nobody, "absent": {"profile.parties": Absent(reason="unknown")}}
        )
        hidden = {"profile.parties": Absent(reason="withheld")}
        then = {
            "record": first.model_copy(update={"absent": hidden}),
            "absent": {"profile.parties": {"reason": "withheld"}},
            "cleared": [],  # nobody has said that the title tells of no one withheld
        }
    collection.add("rw-case", "rw-case", record=first)
    collection.run(store)
    routes = (
        ("/api/changes", {}), ("/site/v1/changes", {}), ("/api/v1/changes", {}),
        ("/site/v1/sources/rw-case", {}), ("/api/v1/sources/rw-case", {}),
        ("/site/v1/search", {"q": "Bello"}), ("/api/changes/feed.atom", {}), ("/api/changes/feed.rss", {}),
    )  # fmt: skip

    def said():
        return [
            client.get(path, params=params, headers=headers if path.startswith("/api/v1") else {})
            for path, params in routes
        ]

    assert sum(gone in answer.text for answer in said()) == len(routes)  # the routes do tell of it before
    collection.docs["rw-case"].update(then or marked_withheld(how, title=title))
    for _run in range(3):
        collection.run(store)
        for answer in said():
            words = answer.text.replace("q=Bello", "")
            for still in ("Maryam Bello", "Jose Bello"):  # the other party, still named
                words = words.replace(still, "")
            assert "Bello" not in words and "Mariam" not in words, answer.request.url
    # Where nobody has said that the title names no one withheld, it stays down.
    assert client.get("/site/v1/sources/rw-case").status_code == (404 if how == "never named" else 200)
