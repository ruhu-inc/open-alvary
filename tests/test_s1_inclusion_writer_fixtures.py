"""S1 prerequisite fixtures on the editor side (Q04.2, AR05, D4-01, D4-02, D4-03). Not product code.

The catalogue already contains the read side: an answer keyed by a hash two versions share is
read as unknown for both (see test_postgres_s1_inclusion_fixtures.py). These tests state what the
S1 writer must do instead of losing the answer. Each is strict-xfail on the current code, so it
fails loudly once S1 lands and its marker must be removed. S1 may change how an answer is stored;
it must not change the outcome each test asserts.
"""

import json

import pytest
from test_editorial import SOURCE, batch, listed, reading, save_event
from test_editorial import world as world  # noqa: F401
from test_workbench import ACT, signed_in

S1 = pytest.mark.xfail(strict=True, reason="S1 Q04.2 writer not implemented (AR05, D4-01/02/03)")
TWIN = f"{ACT}-edition-2"
EVENT = {"type": "amended", "scope": "explicit_nodes", "locators": ["sec_1"],
         "evidence": {"url": SOURCE},
         "change": {"effect": "substituted", "asserting_citation": "Finance Act 2024"}}  # fmt: skip


def with_twin(world, monkeypatch, twin=TWIN, words=None, **listing):
    """A second edition of the same work in the same staging folder: byte-identical words unless
    `words` is given, listed beside the first as the manifest would list it."""
    _, library = world
    (library.staging / f"{twin}.reading.json").write_text(json.dumps(words or reading()))
    monkeypatch.setitem(library._index, twin, {**library._index[ACT], "id": twin, "work": ACT, **listing})
    monkeypatch.setitem(library._places, twin, library._places[ACT])
    return twin


def save_on(browser, doc, answer, expected, event_id=None):
    event = {**EVENT, "change": {**EVENT["change"], "in_this_text": answer}}
    body = {"expected_revision": expected, "status": "proposed", "event": event}
    if event_id:
        body["event_id"] = event_id
    response = browser.post(f"/api/documents/{doc}/events", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def answer_on(browser, doc, event_id):
    """What the editor shows as "in this text?" for one edition."""
    listing = browser.get(f"/api/documents/{doc}/events").json()
    [shown] = [e for e in listing["events"] if e["event_id"] == event_id]
    return (shown["event"]["change"].get("in_texts") or {}).get(listing["text_sha256"], "unknown")


def test_fixture_control_the_twin_really_shares_the_hash_and_the_work(world, monkeypatch):
    """Positive control for the fixture: two editions of one work, same hash, one shared event list."""
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    a, b = (reviewer.get(f"/api/documents/{d}/events").json() for d in (ACT, TWIN))
    assert a["text_sha256"] == b["text_sha256"] and a["work"] == b["work"] == ACT
    assert [e["event_id"] for e in b["events"]] == [saved["event_id"]]


@S1
def test_no_on_the_twin_keeps_yes_on_the_first_edition(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"
    assert answer_on(reviewer, TWIN, saved["event_id"]) == "no"


@S1
def test_an_answer_on_one_edition_leaves_its_twin_unknown(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    assert answer_on(reviewer, TWIN, saved["event_id"]) == "unknown"


@S1
def test_resetting_the_twin_does_not_erase_the_first_edition(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    second = save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    save_on(reviewer, TWIN, "unknown", second["revision"], saved["event_id"])
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"


@S1
def test_each_revision_records_the_edition_it_was_saved_on(world, monkeypatch):
    """D4-01: act_id repeats the first document today, so history cannot attribute answers."""
    with_twin(world, monkeypatch)
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    rows = [r for r in store.legal_event_revisions() if r["event_id"] == saved["event_id"]]
    assert [r["act_id"] for r in sorted(rows, key=lambda r: r["revision"])] == [ACT, TWIN]


@S1
def test_a_batch_answer_for_other_versions_is_not_a_decision_for_them(world, monkeypatch):
    """D4-01: a copy to versions the reviewer did not open needs its own confirmation."""
    _, library = world
    versions = {"en": ACT, "fr": f"{ACT}-fr"}
    other = reading()
    other["pages"][0]["nodes"][0]["text"] = "1. L'article 3 de la loi principale est modifié."
    french = with_twin(world, monkeypatch, versions["fr"], other, language="fr", versions=versions)
    monkeypatch.setitem(library._index, ACT, {**library._index[ACT], "versions": versions})
    reviewer = signed_in(world, "reviewer@example.org")
    made = batch(reviewer, [{"effect": "repealed", "whole": True}], in_this_text_all_versions=True)
    assert made.status_code == 200, made.text
    [event] = listed(reviewer)["events"]
    assert answer_on(reviewer, ACT, event["event_id"]) == "no"
    assert answer_on(reviewer, french, event["event_id"]) == "unknown"


@S1
def test_inclusion_for_a_later_edition_is_recorded_without_rewriting_the_reviewed_event(world, monkeypatch):
    """AR05/D4-02: a reviewed event is immutable, yet a later edition still needs its own answer.

    S1 may route this save elsewhere (an inclusion record beside the event); it must keep the
    outcome: the twin gets its answer, the reviewed event and the first edition's answer stand."""
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    event = reviewer.get(f"/api/documents/{ACT}/events").json()["events"][0]
    reviewed = save_event(approver, event["event"], "reviewed", saved["revision"], saved["event_id"])
    assert reviewed.status_code == 200, reviewed.text
    save_on(reviewer, TWIN, "no", reviewed.json()["revision"], saved["event_id"])
    [shown] = reviewer.get(f"/api/documents/{ACT}/events").json()["events"]
    assert shown["status"] == "reviewed"
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"
    assert answer_on(reviewer, TWIN, saved["event_id"]) == "no"


@S1
def test_the_public_header_description_does_not_promise_completeness():
    """D4-03: "Absent when there are none" reads as an all-clear when nobody has checked."""
    from api.openapi_docs import HEADERS

    text = HEADERS["UnappliedChanges"]["description"]
    assert "Absent when there are none" not in text
    assert "does not show that" in text and "complete" in text
