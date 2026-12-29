"""Warnings a person has looked at (workbench.looks): marked in a person's name, shown again when asked or
when the words they are about change, and no part of the text, its approval or its routing."""

import json

import pytest
from test_editorial import reading
from test_workbench import ACT, save, signed_in

from workbench import content
from workbench.store import Store, connect

DOUBLED = [{"kind": "paragraph", "text": "1. Accounts prepared prepared under section 199."}]


@pytest.fixture
def world(tmp_path, monkeypatch):
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"approver"})
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    store.add_operator("admin@example.org", "Adm", {"admin"})
    library = content.Library(tmp_path)
    monkeypatch.setattr(library, "image", lambda act_id, page: tmp_path)
    return store, library


def document(browser):
    return browser.get(f"/api/documents/{ACT}").json()


def doubled(browser):
    return [w for w in document(browser)["text_check"]["warnings"] if w["code"] == "doubled_word"]


def mark(browser, key, looked=True):
    return browser.post(f"/api/documents/{ACT}/warnings", json={"key": key, "looked": looked})


def test_a_warning_is_marked_in_a_persons_name_and_shown_again_when_asked(world):
    reviewer = signed_in(world, "reviewer@example.org")
    save(reviewer, units=DOUBLED)
    [warning] = doubled(reviewer)
    assert warning["looked"] is None
    assert mark(reviewer, warning["key"]).json() == {"key": warning["key"], "looked": True, "marked": 1}
    [seen] = doubled(reviewer)
    assert seen["looked"]["by"] == "Rev" and seen["key"] == warning["key"]
    assert [e["action"] for e in world[0].events(ACT)][0] == "warning_looked_at"
    assert mark(reviewer, warning["key"], False).status_code == 200
    assert doubled(reviewer)[0]["looked"] is None


def test_a_warning_is_said_without_the_addresses_in_its_message(world):
    reviewer = signed_in(world, "reviewer@example.org")
    lines = ["1. This Act is the Example Act.", "2. The Board shall—", "(a) meet;", "(a) report."]
    save(reviewer, units=[{"kind": "paragraph", "text": line} for line in lines])
    [warning] = [w for w in document(reviewer)["text_check"]["warnings"] if w["code"] == "repeated_locator"]
    assert "__para_a" in warning["message"]  # its key is still made from the rules' own message
    assert warning["words"] == "section 2(a) occurs more than once. Is the number misread?"


def test_a_mark_changes_neither_the_text_nor_what_holds_approval_back(world):
    reviewer = signed_in(world, "reviewer@example.org")
    save(reviewer, units=DOUBLED)
    before = document(reviewer)
    mark(reviewer, doubled(reviewer)[0]["key"])
    after = document(reviewer)
    for part in ("content_sha256", "details_sha256", "readiness", "approved", "pages"):
        assert after[part] == before[part], part
    assert after["text_check"]["text_sha256"] == before["text_check"]["text_sha256"]
    assert after["text_check"]["structure_sha256"] == before["text_check"]["structure_sha256"]


def test_a_warning_comes_back_when_its_words_change_and_stays_away_when_others_do(world):
    reviewer = signed_in(world, "reviewer@example.org")
    save(reviewer, units=DOUBLED)
    key = doubled(reviewer)[0]["key"]
    mark(reviewer, key)
    # A new paragraph above it: the same warning on the same words.
    save(reviewer, expected=1, units=[{"kind": "paragraph", "text": "Preamble"}, *DOUBLED])
    assert doubled(reviewer)[0]["looked"]
    changed = [{"kind": "paragraph", "text": "1. Accounts prepared prepared under section 200."}]
    save(reviewer, expected=2, units=changed)
    [warning] = doubled(reviewer)
    assert warning["looked"] is None and warning["key"] != key
    gone = mark(reviewer, key)
    assert gone.status_code == 409 and "Reload the document" in gone.json()["message"]


def test_the_same_warning_twice_on_the_same_words_is_two_warnings(world):
    reviewer = signed_in(world, "reviewer@example.org")
    save(reviewer, units=[*DOUBLED, *DOUBLED])
    first, second = doubled(reviewer)
    assert first["key"] != second["key"]
    mark(reviewer, first["key"])
    assert [bool(w["looked"]) for w in doubled(reviewer)] == [True, False]


def test_who_may_mark_and_what(world, monkeypatch):
    reviewer = signed_in(world, "reviewer@example.org")
    save(reviewer, units=DOUBLED)
    key = doubled(reviewer)[0]["key"]
    assert mark(signed_in(world, "admin@example.org"), key).status_code == 403
    assert mark(reviewer, "no such warning").status_code == 409
    assert mark(reviewer, key, "yes").status_code == 422
    assert (
        reviewer.post("/api/documents/nothing/warnings", json={"key": key, "looked": True}).status_code == 404
    )
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    assert (
        mark(signed_in(world, "agent@example.org"), key).status_code == 409
    )  # an agent claims the work first
    assert mark(signed_in(world, "approver@example.org"), key).status_code == 200  # in the approval pass
