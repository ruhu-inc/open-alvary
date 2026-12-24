"""S1 Q04.2 on the editor side (AR05, D4-01, D4-02, D4-03): "in this text?" is answered per edition.

Two editions of one law can share their words, so an answer is kept for the document the reviewer had
open (workbench.inclusion), beside the event: an answer on one edition never overwrites, borrows from or
resets its twin; a batch copy to another version is only a suggestion; a reviewed event stays as it is
while a later edition gets its own answer, which another account reviews; an edit to the event's legal
content leaves its answers unknown, a spelling fix does not.
"""

import json

import pytest
from test_editorial import SOURCE, batch, listed, reading, save_event
from test_editorial import world as world  # noqa: F401
from test_workbench import ACT, signed_in

from workbench.store import Conflict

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


def test_no_on_the_twin_keeps_yes_on_the_first_edition(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"
    assert answer_on(reviewer, TWIN, saved["event_id"]) == "no"


def test_an_answer_on_one_edition_leaves_its_twin_unknown(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    assert answer_on(reviewer, TWIN, saved["event_id"]) == "unknown"


def test_resetting_the_twin_does_not_erase_the_first_edition(world, monkeypatch):
    with_twin(world, monkeypatch)
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    second = save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    save_on(reviewer, TWIN, "unknown", second["revision"], saved["event_id"])
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"


def test_each_revision_records_the_edition_it_was_saved_on(world, monkeypatch):
    """D4-01: act_id repeats the first document today, so history cannot attribute answers."""
    with_twin(world, monkeypatch)
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    save_on(reviewer, TWIN, "no", saved["revision"], saved["event_id"])
    rows = [r for r in store.legal_event_revisions() if r["event_id"] == saved["event_id"]]
    assert [r["act_id"] for r in sorted(rows, key=lambda r: r["revision"])] == [ACT, TWIN]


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


def test_the_public_header_description_does_not_promise_completeness():
    """D4-03: "Absent when there are none" reads as an all-clear when nobody has checked."""
    from api.openapi_docs import HEADERS

    text = HEADERS["UnappliedChanges"]["description"]
    assert "Absent when there are none" not in text
    # The words are now those API-T-Q04 fixes (S3 M10a step 5); the meaning this test guards is the same.
    assert "Its absence establishes neither complete coverage nor current wording." in text


def inclusion_on(browser, doc, event_id):
    listing = browser.get(f"/api/documents/{doc}/events").json()
    [shown] = [e for e in listing["events"] if e["event_id"] == event_id]
    return shown["inclusion"]


def test_an_answer_left_out_leaves_it_standing(world):
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    body = {"expected_revision": saved["revision"], "status": "proposed", "event_id": saved["event_id"],
            "event": {**EVENT, "change": {**EVENT["change"], "note": "Checked against the Gazette"}}}  # fmt: skip
    assert reviewer.post(f"/api/documents/{ACT}/events", json=body).status_code == 200
    assert answer_on(reviewer, ACT, saved["event_id"]) == "yes"


def test_a_spelling_fix_keeps_the_answer_and_a_new_date_leaves_it_unknown(world):
    """D4-02: an answer holds for the event's legal content as it was answered."""
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    event_id = saved["event_id"]

    def edit(revision, **changes):
        event = {**EVENT, **changes.pop("event", {}), "change": {**EVENT["change"], **changes}}
        body = {"expected_revision": revision, "status": "proposed", "event_id": event_id, "event": event}
        response = reviewer.post(f"/api/documents/{ACT}/events", json=body)
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    revision = edit(saved["revision"], asserting_citation="Finance Act, 2024")
    assert answer_on(reviewer, ACT, event_id) == "yes"
    edit(revision, event={"date_from": "2024-07-01", "precision": "day"})
    shown = inclusion_on(reviewer, ACT, event_id)
    assert shown["answer"] == "unknown" and shown["stale"] and shown["suggested"] == "yes"


def test_a_later_edition_answer_on_a_reviewed_event_is_reviewed_by_another_account(world, monkeypatch):
    with_twin(world, monkeypatch)
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    event = reviewer.get(f"/api/documents/{ACT}/events").json()["events"][0]
    reviewed = save_event(approver, event["event"], "reviewed", saved["revision"], saved["event_id"])
    assert reviewed.status_code == 200, reviewed.text
    assert inclusion_on(reviewer, ACT, saved["event_id"])["status"] == "reviewed"  # reviewed with the event
    save_on(reviewer, TWIN, "no", reviewed.json()["revision"], saved["event_id"])
    assert inclusion_on(reviewer, TWIN, saved["event_id"])["status"] == "proposed"
    body = {"expected_revision": reviewed.json()["revision"], "status": "reviewed",
            "event_id": saved["event_id"], "event": event["event"]}  # fmt: skip
    own = reviewer.post(f"/api/documents/{TWIN}/events", json=body)
    assert own.status_code == 403  # a reviewer cannot review
    self_review = signed_in(world, "second@example.org")
    save_on(self_review, TWIN, "partly", reviewed.json()["revision"], saved["event_id"])
    assert self_review.post(f"/api/documents/{TWIN}/events", json=body).status_code == 409  # its own answer
    save_on(reviewer, TWIN, "no", reviewed.json()["revision"], saved["event_id"])
    done = approver.post(f"/api/documents/{TWIN}/events", json=body)
    assert done.status_code == 200, done.text
    shown = inclusion_on(reviewer, TWIN, saved["event_id"])
    assert shown == {**shown, "answer": "no", "status": "reviewed"}
    rows = [r for r in store.legal_event_revisions() if r["event_id"] == saved["event_id"]]
    assert [r["status"] for r in rows] == ["proposed", "reviewed"]  # the event itself was never edited


def test_an_approver_who_changes_the_answer_while_reviewing_leaves_it_proposed(world):
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    event = {**EVENT, "change": {**EVENT["change"], "in_this_text": "no"}}
    reviewed = save_event(approver, event, "reviewed", saved["revision"], saved["event_id"])
    assert reviewed.status_code == 200, reviewed.text
    shown = inclusion_on(reviewer, ACT, saved["event_id"])
    assert shown["answer"] == "no" and shown["status"] == "proposed"


def test_a_repeated_save_writes_one_answer_and_a_stale_one_is_refused(world):
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    again = save_on(reviewer, ACT, "yes", saved["revision"], saved["event_id"])
    rows = [r for r in store.inclusion_decisions() if r["event_id"] == saved["event_id"]]
    assert len(rows) == 1 and again["revision"] == 2
    approver = signed_in(world, "approver@example.org")
    event = reviewer.get(f"/api/documents/{ACT}/events").json()["events"][0]
    reviewed = save_event(approver, event["event"], "reviewed", again["revision"], saved["event_id"])
    body = {"expected_revision": reviewed.json()["revision"], "status": "proposed", "inclusion_revision": 1,
            "event_id": saved["event_id"], "event": {**EVENT, "change": {**EVENT["change"], "in_this_text": "no"}}}  # fmt: skip
    stale = reviewer.post(f"/api/documents/{ACT}/events", json=body)
    assert stale.status_code == 409 and "revision 2, not 1" in stale.text


def test_an_answer_kept_by_hash_before_is_a_hint_only(world):
    """S1 Q04.2 migration: an answer an event kept by hash names no edition, so it is not an answer."""
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    sha = reviewer.get(f"/api/documents/{ACT}/events").json()["text_sha256"]
    event = {"type": "amended", "affected_work": ACT, "scope": "explicit_nodes", "locators": ["sec_1"],
             "evidence": {"url": SOURCE},
             "change": {"effect": "substituted", "asserting_citation": "Finance Act 2024", "in_texts": {sha: "yes"}}}  # fmt: skip
    store.save_legal_event("evt_00000000-0000-4000-8000-000000000001", 0, "reviewer@example.org", work=ACT,
                           act_id=ACT, affected_work=ACT, event=event, status="proposed", proposed_from=None,
                           comment="")  # fmt: skip
    shown = inclusion_on(reviewer, ACT, "evt_00000000-0000-4000-8000-000000000001")
    assert shown["answer"] == "unknown" and shown["legacy"] == "yes"


def test_the_database_refuses_a_reviewed_batch_copy(world):
    store, _ = world
    values = {"event_id": "evt_x", "document_id": ACT, "work": ACT, "language": "en", "text_sha256": "a" * 64,
              "content_digest": "b" * 64, "answer": "yes", "origin": "batch_copy", "status": "reviewed"}  # fmt: skip
    with pytest.raises(Conflict):
        store.save_inclusion("approver@example.org", values)
    with pytest.raises(Conflict):
        store.save_inclusion("approver@example.org", {**values, "origin": "direct", "answer": "maybe"})


def test_a_stale_tab_cannot_overwrite_an_answer_saved_since(world):
    """AG-S1-01: the editor sends the answer's revision it showed; a save from a tab that showed an older
    one is refused, on an ordinary save as on an answer beside a reviewed event."""
    first = signed_in(world, "reviewer@example.org")
    other = signed_in(world, "second@example.org")
    saved = save_on(first, ACT, "yes", 0)
    shown = inclusion_on(first, ACT, saved["event_id"])["revision"]
    later = save_on(other, ACT, "no", saved["revision"], saved["event_id"])
    body = {"expected_revision": later["revision"], "status": "proposed", "event_id": saved["event_id"],
            "inclusion_revision": shown, "event": {**EVENT, "change": {**EVENT["change"], "in_this_text": "yes"}}}  # fmt: skip
    stale = first.post(f"/api/documents/{ACT}/events", json=body)
    assert stale.status_code == 409 and "revision 2, not 1" in stale.text
    assert answer_on(first, ACT, saved["event_id"]) == "no"


def test_an_agent_cannot_answer_for_an_edition_beside_a_reviewed_event(world, monkeypatch):
    """AG-S1-02: agents propose events while they are proposals; once reviewed, answers are a person's."""
    with_twin(world, monkeypatch)
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    saved = save_on(reviewer, ACT, "yes", 0)
    event = reviewer.get(f"/api/documents/{ACT}/events").json()["events"][0]
    reviewed = save_event(approver, event["event"], "reviewed", saved["revision"], saved["event_id"])
    agent = signed_in(world, "agent@example.org")
    body = {"expected_revision": reviewed.json()["revision"], "status": "proposed", "event_id": saved["event_id"],
            "event": {**EVENT, "change": {**EVENT["change"], "in_this_text": "no"}}}  # fmt: skip
    assert agent.post(f"/api/documents/{TWIN}/events", json=body).status_code == 403
    bad = {**body, "inclusion_revision": "two"}
    assert reviewer.post(f"/api/documents/{TWIN}/events", json=bad).status_code == 422
