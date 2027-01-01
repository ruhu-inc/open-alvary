"""Legal-status plan, Phase 2B (sections 4.1 and 9.7): reviewed events and changes go from the workbench to
the corpus every publishing run. A change is a row of corpus.legal_change; an event other than an insertion
is a legal event too; one that no longer fits the text is held back and reported, never stopping the run;
a held work publishes none and loses what it had; workbench ids are published under their aliases."""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_v1_text import WORK, publish_act

from api.store import Store
from changes.record import namespace
from operations import legal_changes

pytestmark = pytest.mark.postgres
WHEN = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
UNITS = [
    {"kind": "heading", "text": "EXAMPLE ACT, 2023"},
    {"kind": "paragraph", "text": "1. (1) The Fund shall lend to students.", "notes": ["Loans"]},
    {"kind": "paragraph", "text": "(2) A loan is repaid from salary."},
    {"kind": "paragraph", "text": "2. The levy is payable monthly.", "notes": ["Levy"]},
]  # fmt: skip
SHA = "a" * 64


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def head(effect, *, work=WORK, locators=("sec_2",), **change):
    event = {
        "type": "repealed" if effect == "repealed" else "amended",
        "affected_work": work,
        "asserting_work": None,
        "scope": "explicit_nodes" if locators else "whole",
        "locators": list(locators),
        "date_from": "2024-03-01",
        "precision": "day",
        "evidence": {"url": "https://www.nass.gov.ng/finance-act-2024.pdf", "locator": None, "quote": None},
        "change": {"effect": effect, "asserting_citation": "Finance Act 2024", "asserting_provision": "s. 3",
                   "in_texts": {SHA: "no"}, **change},
    }  # fmt: skip
    return f"evt_{uuid.uuid4()}", {
        "event_id": None, "revision": 1, "status": "reviewed", "author": "approver@example.org",
        "created_at": WHEN, "event": event,
    }  # fmt: skip


def rows(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", "legal_change")
        return {r.event_id: r for r in conn.execute(text(f"SELECT * FROM {table}"))}


def legal_events(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", "legal_event")
        return {r.event_id: r for r in conn.execute(text(f"SELECT * FROM {table}"))}


def publish(store, heads, held=(), aliases=None, dry_run=False, answers=None):
    """Publish, with each event's answers by version as the caller works them out (operations.publish,
    workbench.inclusion): here, what each test's change names in ``in_texts``."""
    if answers is None:
        answers = {i: dict((h["event"].get("change") or {}).get("in_texts") or {}) for i, h in heads.items()}
    return legal_changes.publish(
        store.engine,
        heads,
        {"approver@example.org": "An Approver"},
        aliases or {},
        set(held),
        dry_run=dry_run,
        answers=answers,
    )


def test_an_answer_kept_in_the_event_is_not_published_and_a_hash_answer_already_public_is_replaced(store):
    """S1 Q04.2: answers come from the per-edition decisions only; one left in an event (by hash, as
    saved before) is never published, and a row published with one is rewritten without it."""
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    legacy = head("substituted")
    publish(store, dict([legacy]))  # as published before: by hash
    assert rows(store)[legacy[0]].in_texts == {SHA: "no"}
    moved = publish(store, dict([legacy]), answers={}, dry_run=True)
    assert moved["changes"]["updated"] == 1 and rows(store)[legacy[0]].in_texts == {SHA: "no"}
    publish(store, dict([legacy]), answers={})
    assert rows(store)[legacy[0]].in_texts == {}


def test_changes_and_events_are_published_and_kept_in_step(store):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    substituted = head("substituted")
    inserted = head("inserted", locators=(), inserted=["s. 2A"], insert_after="sec_2")
    heads = dict([substituted, inserted])
    assert publish(store, heads, dry_run=True)["changes"]["added"] == 2
    assert rows(store) == {} and legal_events(store) == {}  # a dry run writes nothing
    report = publish(store, heads)
    assert report["changes"] == {"added": 2, "updated": 0, "unchanged": 0, "removed": 0}
    assert (
        report["events"]["added"] == 1
    )  # the insertion is not a legal event: its provision is not in the text
    row = rows(store)[substituted[0]]
    assert row.effect == "substituted" and list(row.locators) == ["sec_2"] and row.in_texts == {SHA: "no"}
    assert row.reviewed_by == "An Approver" and row.amending_citation == "Finance Act 2024"
    assert row.amending_work is None  # the amending law is named by its citation only
    assert set(legal_events(store)) == {substituted[0]}
    again = publish(store, heads)
    assert again["changes"]["unchanged"] == 2 and again["events"]["unchanged"] == 1
    # Another text's answer is an update; an event no longer reviewed leaves the corpus.
    substituted[1]["event"]["change"]["in_texts"] = {SHA: "no", "b" * 64: "yes"}
    moved = publish(store, dict([substituted]))
    assert moved["changes"]["updated"] == 1 and moved["changes"]["removed"] == 1
    assert rows(store)[substituted[0]].in_texts == {SHA: "no", "b" * 64: "yes"}


def test_amending_words_are_published_corrected_and_taken_away_with_the_reviewed_change(store):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    event_id, reviewed = head("substituted", amending_words="The levy is payable yearly.")
    publish(store, {event_id: reviewed})
    assert rows(store)[event_id].amending_words == "The levy is payable yearly."
    assert publish(store, {event_id: reviewed})["changes"]["unchanged"] == 1
    reviewed["event"]["change"]["amending_words"] = None
    assert publish(store, {event_id: reviewed})["changes"]["updated"] == 1
    assert rows(store)[event_id].amending_words is None


def test_a_change_that_no_longer_fits_is_held_back_and_the_run_goes_on(store):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    gone = head("substituted", locators=("sec_9",))
    fine = head("words_amended", locators=("sec_1__subsec_1",))
    report = publish(store, dict([gone, fine]))
    assert [q["event_id"] for q in report["quarantined"]] == [gone[0]]
    assert "sec_9" in report["quarantined"][0]["reason"]
    assert set(rows(store)) == {fine[0]}


def test_events_that_replace_each_other_are_held_back_and_the_run_goes_on(store):
    """KR-RS-01: one circle stopped every country's legal changes."""
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    heads = dict([head("words_amended", locators=("sec_1__subsec_1",)) for _ in range(3)])
    one, two, sound = heads
    heads[one]["event"]["supersedes"], heads[two]["event"]["supersedes"] = two, one
    report = publish(store, heads)
    assert {q["event_id"] for q in report["quarantined"]} == {one, two}
    assert set(rows(store)) == {sound}


def test_a_held_work_publishes_no_changes_and_loses_those_it_had(store):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    change = head("substituted")
    publish(store, dict([change]))
    assert set(rows(store)) == {change[0]}
    report = publish(store, dict([change]), held={WORK})
    assert report["held"] == 1 and rows(store) == {}


def test_workbench_ids_are_published_under_their_aliases_and_unknown_works_wait(store):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    aliased = head("substituted", work="wb-example-act")
    waiting = head("substituted", work="ng-not-public")
    report = publish(store, dict([aliased, waiting]), aliases={"wb-example-act": WORK})
    assert rows(store)[aliased[0]].affected_work == WORK and report["waiting"] == 1


def test_publishing_runs_on_when_the_events_cannot_be_read(store, capsys):
    from operations.publish import publish_legal_changes

    class Store:
        def legal_event_revisions(self):
            raise PermissionError("permission denied for table legal_event_revision")

    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    change = head("substituted")
    publish(store, dict([change]))
    assert publish_legal_changes(Store(), store, []) == {"not_read": "PermissionError"}
    assert "Legal events not read" in capsys.readouterr().out
    assert set(rows(store)) == {change[0]}  # an error is never "no rows": what is published stays


def test_a_change_is_announced_with_its_amending_law_even_one_not_public(store, tmp_path):
    """4.4: the change log names the amending law by its citation, and a change by a law the catalogue
    does not hold publicly is announced (without a link to it), never dropped."""
    from fastapi.testclient import TestClient

    from api.v1 import create_v1_app

    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    cited = head("substituted")
    unheld = head("words_amended", locators=("sec_1__subsec_1",))
    unheld[1]["event"]["asserting_work"] = "ng-finance-act-2024-not-public"
    publish(store, dict([cited, unheld]))
    with store.engine.connect() as conn:
        log = namespace(conn).qualified(conn, "changes", "change_event")
        summaries = list(conn.scalars(text(
            f"SELECT payload->>'summary' FROM {log} WHERE event_type = 'legal_effect_recorded' ORDER BY event_id"
        )))  # fmt: skip
    assert len(summaries) == 2 and all("by Finance Act 2024, s. 3" in s for s in summaries)
    assert any("(s. 2): amended by Finance Act 2024, s. 3." in s for s in summaries)
    feed = TestClient(create_v1_app(store, tmp_path, lambda: [])).get("/changes")
    told = [e for e in feed.json()["events"] if e["event_type"] == "legal_effect_recorded"]
    assert len(told) == 2 and all("by" not in (e.get("legal_effect") or {}) for e in told)


def test_a_run_publishes_each_reviewed_edition_answer_for_the_versions_that_edition_served(store):
    """S1 Q04.2, the unprotected run: answers by version id, from the documents' publication evidence."""
    from operations.publish import publish_legal_changes
    from workbench.inclusion import legal_digest

    _, version, _ = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    key, item = head("substituted")
    item["event_id"] = key

    class Review:
        def legal_event_revisions(self):
            return [item]

        def inclusion_decisions(self, event_ids=None):
            return [{"event_id": key, "document_id": "doc-a", "revision": 1, "work": WORK, "answer": "no",
                     "text_sha256": version.content_hash, "content_digest": legal_digest(item["event"]),
                     "origin": "direct", "status": "reviewed"}]  # fmt: skip

        def names(self, emails):
            return {}

        def law_link_revisions(self):
            return []

    served = {"doc-a": {"publication_evidence": {"versions": {version.id: {}}}},
              "doc-b": {"publication_evidence": {"versions": {}}}}  # fmt: skip
    assert publish_legal_changes(Review(), store, [], statuses=served, dry_run=True)["changes"]["added"] == 1
    assert rows(store) == {}  # a dry run counts and writes nothing
    report = publish_legal_changes(Review(), store, [], statuses=served)
    assert report["changes"]["added"] == 1
    assert rows(store)[key].in_texts == {version.id: "no"}
    again = publish_legal_changes(Review(), store, [], statuses=served)
    assert again["changes"] == {"added": 0, "updated": 0, "unchanged": 1, "removed": 0}  # nothing new written
    publish_legal_changes(Review(), store, [], statuses={"doc-b": served["doc-b"]})
    assert rows(store)[key].in_texts == {}  # its document no longer serves that version
