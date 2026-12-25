"""M11b-04 (M11-T7, the log and monitor part): a reviewed reference between two public records is a
change told only to those who ask for it.

The seed's records stand for the works: the Freedom of Information Act and the CBN Act cite the
Constitution through a checked `cites` link of their details. A judgment's reviewed citations (the
case-law fixture) are the other source of a reference.
"""

import json
import threading

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import edit, events
from test_postgres_citations import publish, to_act, to_judgment
from test_postgres_watches import person

from accounts.store import TIERS, AccountError, Accounts
from api.main import create_app
from api.store import Store, seed
from changes import admin, cards, worker
from changes import record as recorder
from changes.feed import OPT_IN, TYPES, Feed, Filters, _Visibility
from changes.record import namespace
from changes.watches import FIXED_KINDS, KINDS, MATCHER, REFERENCES_NOTICE, Watches
from rights.database import PolicyNamespace
from schema.models import Amendment

pytestmark = pytest.mark.postgres
FOI, CONSTITUTION, CBN = "ng-foi-act-2011", "ng-constitution-1999", "ng-cbn-act-2007"
BASE = "https://open.example.org"
ASKED = {"type": "reference_recorded"}


@pytest.fixture
def feed(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    monkeypatch.delenv("CHANGES_REFERENCE_EVENTS", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    return store, TestClient(create_app(store=store))


@pytest.fixture
def world(feed, pg_engine):
    store, client = feed
    with pg_engine.connect() as conn:
        accounts = Accounts(pg_engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))
    accounts.set_tiers(json.loads(TIERS.read_text()))
    return store, client, accounts, Watches(accounts)


def link(by, target):
    return f"link-{by}-cites-{target}"


def refer(store, by, target, verified=True):
    """A checked `cites` link of the citing record's details; ``verified`` False leaves it unchecked."""
    made = Amendment(
        id=link(by, target), source_id=by, target_source_id=target, kind="cites",
        evidence_url="https://example.org/cited", verified=verified,
    )  # fmt: skip

    def write(corpus):
        corpus.amendments[:] = [a for a in corpus.amendments if a.id != made.id] + [made]

    edit(store, write)


def unrefer(store, by, target):
    refer(store, by, target, verified=False)


def withhold(store, work, public=False):
    edit(
        store, lambda c: setattr(next(r for r in c.rights if r.source_id == work), "metadata_public", public)
    )


def title(store, work):
    return next(s.title for s in store.load().sources if s.id == work)


def recorded(store):
    return [e for e in events(store) if e["event_type"] == "reference_recorded"]


def asked(client, **params):
    answer = client.get("/changes", params=ASKED | params)
    assert answer.status_code == 200, answer.text
    return answer.json()["events"]


def state(store):
    with store.engine.connect() as conn:
        ns = namespace(conn)
        rows = conn.execute(
            text(
                "SELECT state_key, projection, event_revision FROM "
                + ns.qualified(conn, "changes", "reference_state")
                + " ORDER BY 1"
            )
        ).all()
        told = conn.execute(
            text(
                "SELECT references_baselined, references_baseline_revision FROM "
                + ns.qualified(conn, "changes", "feed_state")
            )
        ).one()
    return {r.state_key: (r.projection.get("review_state", "reviewed"), r.event_revision) for r in rows}, told


def test_a_reference_is_one_change_on_the_record_cited_told_only_when_asked_for(feed):
    store, client = feed
    assert state(store)[1] == (True, 0)  # the first publication recorded what was there, as no news
    refer(store, FOI, CONSTITUTION)
    [event] = recorded(store)
    assert (event["work_id"], event["logical_event_key"]) == (CONSTITUTION, f"ref:{FOI}:{CONSTITUTION}")
    assert (event["event_revision"], event["change_reason"]) == (1, None)
    # What is kept names the citing record by its ID alone: its title is read when the change is served.
    assert event["payload"]["reference"] == {"by": {"id": FOI}, "assertion": "reviewed_citation"}
    assert title(store, FOI) not in json.dumps(event["payload"])

    # A read that names no kind leaves it out, on every route; so does one that names other kinds.
    assert client.get("/changes").json()["events"] == []
    assert client.get("/changes", params={"type": "metadata_corrected"}).json()["events"] == []
    assert client.get("/changes/recent").json()["events"] == []
    assert "reference" not in client.get("/changes/feed.atom").text.lower()
    [shown] = asked(client)
    assert shown["work"]["id"] == CONSTITUTION and shown["event_type"] == "reference_recorded"
    assert shown["reference"] == {
        "by": {"id": FOI, "title": title(store, FOI), "citation": shown["reference"]["by"]["citation"]},
        "assertion": "reviewed_citation",
    }
    assert shown["summary"] == (
        f"Reviewed reference to {title(store, CONSTITUTION)} in {title(store, FOI)}."
        " No assessment of judicial treatment."
    )
    # It is no treatment and no legal effect, and says nothing that reads as one.
    assert shown["treatment"] is None and shown["legal_effect"] is None
    assert "treatment" not in json.dumps(shown["reference"])
    assert client.get(f"/changes/{shown['event_id']}").json()["reference"] == shown["reference"]
    assert title(store, FOI) in client.get("/changes/feed.atom", params=ASKED).text
    # With the other filters, all must hold; with other kinds, either.
    assert asked(client, work=FOI) == [] and len(asked(client, work=CONSTITUTION)) == 1
    both = client.get("/changes", params={"type": ["reference_recorded", "withdrawal"]}).json()["events"]
    assert [e["event_id"] for e in both] == [shown["event_id"]]
    assert "reference_recorded" in TYPES and OPT_IN == ("reference_recorded",)

    card = cards.card(shown)
    assert [(line["label"], line["value"], line["work_id"]) for line in card["lines"]] == [
        ("Cited by", title(store, FOI), FOI),
        ("Reviewed reference to", title(store, CONSTITUTION), CONSTITUTION),
    ]
    assert card["notes"] == ["No assessment of judicial treatment."]
    assert cards.card(shown | {"reference": {"by": {"id": FOI, "title": None}}})["lines"] == []


def test_a_pair_of_records_is_one_reference_however_many_places_cite(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    store = Store(pg_engine)
    case_law(store)
    assert publish(store, to_act())["announced"] == 1
    [event] = recorded(store)
    assert event["logical_event_key"] == f"ref:{CITING}:{ACT}" and event["work_id"] == ACT
    # A checked link of the judgment's details to the same Act: the reference is already told.
    refer(store, CITING, ACT)
    assert len(recorded(store)) == 1
    # The citation withdrawn: the reference still stands, on the link. The link unchecked too: it does
    # not, and the same event says so.
    assert publish(store, to_act(review_state="withdrawn"))["announced"] == 0
    assert len(recorded(store)) == 1
    unrefer(store, CITING, ACT)
    first, withdrawn = recorded(store)
    assert withdrawn["event_id"] == first["event_id"] and withdrawn["event_revision"] == 2
    assert withdrawn["payload"]["reference"]["review_state"] == "withdrawn"
    # A citation of another judgment is a reference to that judgment, with its own event.
    assert publish(store, to_judgment())["announced"] == 1
    assert recorded(store)[-1]["work_id"] == CITED and recorded(store)[-1]["event_id"] != first["event_id"]


def test_a_withdrawn_reference_is_corrected_under_its_id_and_a_return_corrects_it_again(feed):
    store, client = feed
    refer(store, FOI, CONSTITUTION)
    [first] = asked(client)
    unrefer(store, FOI, CONSTITUTION)
    [_, correction] = recorded(store)
    assert (str(correction["event_id"]), correction["event_revision"]) == (first["event_id"], 2)
    assert (correction["change_reason"], correction["supersedes_revision"]) == ("corrected", 1)
    # Only the last word on a reference is told: the withdrawal, not what it withdrew.
    [shown] = asked(client)
    assert (shown["event_revision"], shown["reference"]["review_state"]) == (2, "withdrawn")
    assert shown["supersedes"] == {"event_id": first["event_id"], "event_revision": 1}
    assert shown["summary"] == (
        f"The recorded reference to {title(store, CONSTITUTION)} in {title(store, FOI)} was withdrawn."
    )
    assert cards.card(shown)["lines"][-1] == {"label": "Review", "value": cards.REVIEW["withdrawn"]}
    # Said once: saved again unchecked, nothing more is recorded. Checked again, the same event is
    # corrected a second time.
    unrefer(store, FOI, CONSTITUTION)
    assert len(recorded(store)) == 2
    refer(store, FOI, CONSTITUTION)
    [again] = asked(client)
    assert (again["event_id"], again["event_revision"]) == (first["event_id"], 3)
    assert "review_state" not in again["reference"]
    assert state(store)[0] == {f"ref:{FOI}:{CONSTITUTION}": ("reviewed", 3)}


def test_a_reference_moved_to_another_record_withdraws_the_one_and_records_the_other(feed):
    store, client = feed
    refer(store, FOI, CONSTITUTION)
    [to_a] = asked(client)

    def retarget(corpus):
        corpus.amendments[:] = [
            a.model_copy(update={"target_source_id": CBN}) if a.id == link(FOI, CONSTITUTION) else a
            for a in corpus.amendments
        ]

    edit(store, retarget)
    shown = {e["work"]["id"]: e for e in asked(client)}
    assert set(shown) == {CONSTITUTION, CBN}
    assert shown[CONSTITUTION]["event_id"] == to_a["event_id"]
    assert (shown[CONSTITUTION]["event_revision"], shown[CONSTITUTION]["reference"]["review_state"]) == (
        2,
        "withdrawn",
    )
    assert shown[CBN]["event_id"] != to_a["event_id"] and shown[CBN]["event_revision"] == 1
    assert state(store)[0] == {
        f"ref:{FOI}:{CBN}": ("reviewed", 1),
        f"ref:{FOI}:{CONSTITUTION}": ("withdrawn", 2),
    }


def bulk(store, count):
    """``count`` reviewed citations between the case-law fixture's records, written as an import would."""
    with store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "corpus", "citation")
        conn.execute(
            text(
                f"INSERT INTO {table} (citation_id, citing_work, citing_locator, citing_pinpoint, citing_order,"
                " cited_work, printed, quote, evidence_url, extraction, review_state, reviewed_by,"
                " reviewer_role, reviewed_at) SELECT 'cit_' || gen_random_uuid(), :citing, 'para_' || n,"
                " '[' || n || ']', n, CASE WHEN n % 2 = 0 THEN :act ELSE :cited END, 'printed', 'quote',"
                " 'https://example.org/e', 'manual', 'reviewed', 'Someone', 'owner', now()"
                " FROM generate_series(1, :count) n"
            ),
            {"citing": CITING, "act": ACT, "cited": CITED, "count": count},
        )


@pytest.mark.parametrize("count", [1000, 50000])
def test_references_public_before_recording_began_are_never_news(pg_engine, monkeypatch, count):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    monkeypatch.setenv("CHANGES_REFERENCE_EVENTS", "off")  # as before this was built
    migrate(pg_engine)
    store = Store(pg_engine)
    case_law(store)
    bulk(store, count)
    assert state(store) == ({}, (False, None))
    monkeypatch.delenv("CHANGES_REFERENCE_EVENTS")

    # A first comparison that fails part-way leaves nothing behind, and the next one starts over.
    with pytest.raises(RuntimeError, match="interrupted"), store.engine.begin() as conn:
        recorder.publish(conn, [CITING])
        assert state_in(conn) == 2
        raise RuntimeError("interrupted")
    assert state(store) == ({}, (False, None))

    # While it runs, a citation published by someone else waits, then is the first one announced.
    first = store.engine.connect()
    transaction = first.begin()
    recorder.publish(first, [ACT])
    high = first.scalar(
        text(
            "SELECT max(publication_revision) FROM "
            + namespace(first).qualified(first, "changes", "change_event")
        )
    )
    report, other = {}, "ng-third-judgment"
    waiting = threading.Thread(target=lambda: report.update(publish_to_new(store, other)))
    waiting.start()
    waiting.join(timeout=2)
    assert waiting.is_alive() and report == {}
    transaction.commit()
    first.close()
    waiting.join(timeout=120)
    assert report["announced"] == 1
    held, told = state(store)
    assert told == (True, high or 0)
    assert held == {
        f"ref:{CITING}:{ACT}": ("reviewed", None),
        f"ref:{CITING}:{CITED}": ("reviewed", None),
        f"ref:{CITING}:{other}": ("reviewed", 1),
    }
    [only] = recorded(store)
    assert only["work_id"] == other

    # One that was there before, withdrawn: its first and only word is the withdrawal.
    with store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "corpus", "citation")
        conn.execute(
            text(f"UPDATE {table} SET review_state = 'withdrawn' WHERE cited_work = :w"), {"w": CITED}
        )
        assert recorder.publish(conn, [CITED]) == 1
    last = recorded(store)[-1]
    assert (last["work_id"], last["event_revision"], last["supersedes_event_id"]) == (CITED, 1, None)
    assert last["payload"]["reference"]["review_state"] == "withdrawn"
    client = TestClient(create_app(store=store))
    assert {(e["work"]["id"], e["reference"].get("review_state")) for e in asked(client)} == {
        (other, None),
        (CITED, "withdrawn"),
    }


def state_in(conn):
    return conn.scalar(
        text("SELECT count(*) FROM " + namespace(conn).qualified(conn, "changes", "reference_state"))
    )


def publish_to_new(store, other):
    """A third public judgment, and a reviewed citation of it by the citing judgment."""
    from test_citations import JUDGMENT, published

    published(store, other, "Chukwu v. The State", "[2020] NGSC 9", "judgment", JUDGMENT)
    return publish(
        store,
        to_judgment(id="cit_00000000-0000-4000-8000-0000000000cc", cited_work=other, printed="[2020] NGSC 9"),
    )


def test_a_reference_with_an_end_that_is_not_public_is_not_recorded_until_both_are(feed):
    store, client = feed
    withhold(store, FOI)
    refer(store, FOI, CONSTITUTION)  # the citing record is not public
    withhold(store, CBN)
    refer(store, CONSTITUTION, CBN)  # the record cited is not public
    assert recorded(store) == [] and state(store)[0] == {}
    withhold(store, FOI, public=True)
    assert [e["reference"]["by"]["id"] for e in asked(client)] == [FOI]
    withhold(store, CBN, public=True)
    assert sorted(state(store)[0]) == [f"ref:{CONSTITUTION}:{CBN}", f"ref:{FOI}:{CONSTITUTION}"]
    assert all(e["event_revision"] == 1 for e in asked(client))


def test_it_is_told_only_while_both_records_and_the_reference_may_be(feed, monkeypatch):
    store, client = feed
    refer(store, FOI, CONSTITUTION)
    refer(store, CBN, CONSTITUTION)
    assert len(asked(client)) == 2
    foi_title = title(store, FOI)

    def told_of(work):
        with store.engine.connect() as conn:
            return Feed(conn, None, BASE, keyed=True).told_of([work]).get(work, {"words": [], "links": []})

    # What the log tells of the citing record includes the reference on the other record: its title in
    # the words, and its ID, which is part of its address, in the links.
    said = told_of(FOI)
    assert any(foi_title in words for words in said["words"]) and FOI in said["links"]

    # The citing record no longer public: its reference is told nowhere, nor is its withdrawal.
    withhold(store, FOI)
    assert [e["reference"]["by"]["id"] for e in asked(client)] == [CBN]
    assert [e["payload"]["reference"].get("review_state") for e in recorded(store)] == [
        None,
        None,
        "withdrawn",
    ]
    everything = client.get("/changes", params={"type": list(TYPES)}).text
    assert foi_title not in everything and FOI not in everything
    after = told_of(FOI)
    assert not any(foi_title in words for words in after["words"]) and FOI not in after["links"]
    # Public again: the reference is recorded again, as the next word on the same event.
    withhold(store, FOI, public=True)
    back = next(e for e in asked(client) if e["reference"]["by"]["id"] == FOI)
    assert back["event_revision"] == 3 and "review_state" not in back["reference"]

    # The record cited no longer public: nothing about it is told, the references to it included.
    withhold(store, CONSTITUTION)
    assert asked(client) == []
    withhold(store, CONSTITUTION, public=True)
    assert len(asked(client)) == 2

    # The citing record withdrawn in confidence, then public again: what was announced before is never
    # told again, only what is recorded after.
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", CBN]) == 0
    assert [e["reference"]["by"]["id"] for e in asked(client)] == [FOI]
    with store.engine.connect() as conn:
        feed_, visible = Feed(conn, None, BASE), _Visibility(conn)
        hidden = [e for e in recorded(store) if e["payload"]["reference"]["by"]["id"] == CBN]
        assert hidden and all(feed_.project(dict(e), visible) is None for e in hidden)


def test_a_monitor_is_told_of_references_only_if_it_lists_them(world):
    store, client, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    country = {"jurisdiction": ["ng"]}
    plain = watches.create(owner, organisation, {"name": "Nigeria", "filters": country})
    # A monitor saved now lists its kinds of change, the kinds told on request left out.
    assert plain["matcher_revision"] == MATCHER == "lexical-2"
    assert plain["filters"]["type"] == list(KINDS) and "reference_recorded" not in KINDS
    assert plain["kinds_notice"] == FIXED_KINDS
    opted = watches.create(
        owner,
        organisation,
        {"name": "Nigeria, with references", "filters": country | {"type": [*KINDS, "reference_recorded"]}},
    )
    assert "reference_recorded" in opted["filters"]["type"]
    # One saved before kinds were listed: it names none, and is read as it always was.
    with store.engine.begin() as conn:
        old = Filters.parse({"jurisdiction": ["ng"]})
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'watch')} SET filters = CAST(:f AS jsonb), filter_hash = :h,"
                " matcher_revision = 'lexical-1' WHERE id = :w"
            ),
            {"f": json.dumps(old.canonical()), "h": old.hash(), "w": plain["id"]},
        )
    worker.match(accounts)
    refer(store, FOI, CONSTITUTION)
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == FOI), "summary", "Other words."))
    assert worker.match(accounts) == 3
    # Each monitor's own matches (the list of all shows a change both matched once).
    items = [
        i
        for w in watches.listing(owner, organisation)["watches"]
        for i in watches.inbox(owner, organisation, BASE, watch_id=w["id"])["items"]
    ]
    by_watch = {
        name: sorted(i["event"]["event_type"] for i in items if i["watch"]["name"] == name)
        for name in ("Nigeria", "Nigeria, with references")
    }
    assert by_watch == {
        "Nigeria": ["metadata_corrected"],
        "Nigeria, with references": ["metadata_corrected", "reference_recorded"],
    }
    told = next(i for i in items if i["event"]["event_type"] == "reference_recorded")
    assert told["event"]["card"]["notes"] == ["No assessment of judicial treatment."]
    assert told["match_reasons"]["matcher_revision"] == "lexical-2"
    assert {i["match_reasons"]["matcher_revision"] for i in items if i["watch"]["name"] == "Nigeria"} == {
        "lexical-1"
    }

    # Renamed, or sent back with its filters as they were kept, the earlier monitor stays as it was.
    same = watches.update(owner, organisation, plain["id"], {"name": "Nigeria", "filters": country})
    assert (same["matcher_revision"], same["filters"]["type"], same["kinds_notice"]) == (
        "lexical-1",
        [],
        None,
    )
    # Given new filters, it lists its kinds from then on, and the preview says what that means.
    preview = watches.preview(owner, organisation, country | {"class": ["act"]}, BASE)
    assert preview["kinds"] == list(KINDS) and preview["kinds_notice"] == FIXED_KINDS
    assert "not added" in FIXED_KINDS and preview["references_notice"] is None
    edited = watches.update(owner, organisation, plain["id"], {"filters": country | {"class": ["act"]}})
    assert (edited["matcher_revision"], edited["filters"]["type"]) == ("lexical-2", list(KINDS))
    with_references = watches.preview(owner, organisation, country | {"type": ["reference_recorded"]}, BASE)
    assert with_references["references_notice"] == REFERENCES_NOTICE
    assert [e["event_type"] for e in with_references["events"]] == ["reference_recorded"]
    assert "webhook" in REFERENCES_NOTICE and "never a reading" in REFERENCES_NOTICE


def test_what_the_feed_selects_and_what_a_monitor_matches_are_the_same(feed):
    store, client = feed
    refer(store, FOI, CONSTITUTION)
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == FOI), "summary", "Other words."))
    withhold(store, CBN)
    rows = events(store)
    variants = [
        {},
        {"type": ["reference_recorded"]},
        {"type": ["metadata_corrected", "reference_recorded"]},
        {"type": ["withdrawal"]},
        {"jurisdiction": ["ng"]},
        {"work": [CONSTITUTION]},
        {"work": [CONSTITUTION], "type": ["reference_recorded"]},
        {"q": ["Constitution"]},
        {"q": ["Constitution"], "type": ["reference_recorded"]},
        {"class": ["act"], "type": ["reference_recorded"]},
    ]
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        for values in variants:
            filters = Filters.parse(values)
            where, params = filters.sql()
            chosen = {
                (r.event_id, r.event_revision)
                for r in conn.execute(text(f"SELECT * FROM {table} e WHERE {where}"), params).mappings()
                if filters.keyword(dict(r))
            }
            matched = {(r["event_id"], r["event_revision"]) for r in rows if filters.matches(r) is not None}
            assert chosen == matched, values
            assert bool(matched & {(r["event_id"], r["event_revision"]) for r in recorded(store)}) == (
                "reference_recorded" in values.get("type", [])
                and values.get("class") != ["act"]  # the Constitution is no Act
            ), values


def test_recording_can_be_turned_off_and_on_again_without_losing_anything(world, monkeypatch):
    """The way back after use (M11-T12b)."""
    store, client, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    opted = {"jurisdiction": ["ng"], "type": ["reference_recorded", "withdrawal"]}
    watch = watches.create(owner, organisation, {"name": "References", "filters": opted})
    worker.match(accounts)
    refer(store, FOI, CONSTITUTION)
    [first] = asked(client)
    cursor = client.get("/changes", params=ASKED).json()

    monkeypatch.setenv("CHANGES_REFERENCE_EVENTS", "off")
    refer(store, CBN, CONSTITUTION)
    unrefer(store, FOI, CONSTITUTION)
    assert len(recorded(store)) == 1 and state(store)[0] == {f"ref:{FOI}:{CONSTITUTION}": ("reviewed", 1)}
    # Asking for the kind is refused; a reader who never asked sees what they always saw.
    refused = client.get("/changes", params=ASKED)
    assert (refused.status_code, refused.json()["code"]) == (400, "unsupported_filter")
    assert client.get("/changes").status_code == 200
    with pytest.raises(AccountError) as off:
        watches.create(owner, organisation, {"name": "x", "filters": opted})
    assert off.value.code == "unsupported_filter"
    # The saved monitor is still read, shown and matched against; what was recorded is still served by ID.
    assert watches.listing(owner, organisation)["watches"][0]["filters"]["type"] == sorted(opted["type"])
    assert worker.match(accounts) == 1
    assert client.get(f"/changes/{first['event_id']}").status_code == 200
    assert watches.update(owner, organisation, watch["id"], {"name": "Renamed"})["name"] == "Renamed"

    monkeypatch.delenv("CHANGES_REFERENCE_EVENTS")
    edit(store, lambda c: setattr(next(s for s in c.sources if s.id == CONSTITUTION), "summary", "Again."))
    # What happened meanwhile is told now: the one that came, and the one that went.
    shown = {e["reference"]["by"]["id"]: e for e in asked(client)}
    assert shown[CBN]["event_revision"] == 1 and "review_state" not in shown[CBN]["reference"]
    assert (shown[FOI]["event_id"], shown[FOI]["event_revision"]) == (first["event_id"], 2)
    assert shown[FOI]["reference"]["review_state"] == "withdrawn"
    # A reader who kept their place goes on from it.
    resumed = client.get("/changes", params=ASKED | {"cursor": cursor.get("next_cursor") or ""})
    assert resumed.status_code in (200, 400)
    assert worker.match(accounts) == 2


def test_the_revision_goes_back_only_before_a_reference_is_recorded(pg_engine, monkeypatch):
    """M11-T12a."""
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    # With recording by series on, migration 0087 is in use after the first write and refuses first.
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")
    monkeypatch.delenv("CHANGES_REFERENCE_EVENTS", raising=False)
    migrate(pg_engine)
    config = Config("alembic.ini")

    def checked(conn):
        return conn.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname ="
                " 'change_event_event_type_check' AND conrelid = to_regclass(:t)"
            ),
            {"t": namespace(conn).qualified(conn, "changes", "change_event")},
        )

    with pg_engine.begin() as conn:
        before = checked(conn)
        assert "reference_recorded" in before and all(kind in before for kind in TYPES)
        config.attributes["connection"] = conn
        command.downgrade(config, "0084")
        assert "reference_recorded" not in checked(conn)
        assert all(kind in checked(conn) for kind in TYPES if kind != "reference_recorded")
        command.upgrade(config, "head")
        assert checked(conn) == before
    store = Store(pg_engine)
    seed(store)
    refer(store, FOI, CONSTITUTION)
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="CHANGES_REFERENCE_EVENTS=off"):
            command.downgrade(config, "0084")
    assert len(recorded(store)) == 1
