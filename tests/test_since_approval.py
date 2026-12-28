"""E4: what the approver is told changed since the last approval, each kind apart."""

import pytest
from sqlalchemy import update
from test_structure_editing import ACT, PATH, ready
from test_workbench import save, signed_in
from test_workbench import world as world  # noqa: F401

from workbench import since_approval
from workbench.store import work_claim

URL = f"/api/documents/{ACT}/since-approval"
QUIET = ("structure", "details", "links")


def compared(browser):
    answer = browser.get(URL)
    assert answer.is_success, answer.text
    return answer.json()["comparison"]


def body(browser, page=2):
    return browser.get(f"/api/documents/{ACT}/pages/{page}").json()["latest"]["units"][0]["text"]


def test_a_document_never_approved_has_nothing_to_compare(world):
    assert compared(signed_in(world, "approver@example.org")) is None


def test_an_edited_word_is_a_change_to_the_text_and_to_the_part_it_is_in(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    before = compared(signer)
    assert before["exact"] == {"text": True, "structure": True, "details": True}
    assert [before[k]["total"] for k in ("text", *QUIET)] == [0, 0, 0, 0]
    words = body(editor)
    edited = words.replace("3. This Act", "3. This Amending Act")
    assert edited != words
    assert save(editor, page=2, expected=1, units=[{"kind": "paragraph", "text": edited}]).is_success
    now = compared(signer)
    assert now["exact"]["text"] and now["approved"]["revision"] == 1
    assert now["text"]["total"] == 1 and now["text"]["changes"][0]["page"] == 2
    assert "Amending" in now["text"]["changes"][0]["after"]
    assert "Amending" not in now["text"]["changes"][0]["before"]
    # Only the part with the word: the bytes of what follows moved, which changes nothing in the law.
    assert all(
        part["change"] == "changed" and part["what"] == ["words"] for part in now["structure"]["changes"]
    )
    assert now["details"]["total"] == 0


def test_a_page_put_back_as_it_was_before_the_approved_correction_is_named(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    machine = editor.get(f"/api/documents/{ACT}/pages/2").json()["machine_units"]
    assert save(editor, page=2, expected=1, units=machine).is_success
    assert compared(signer)["text"]["returned"] == [{"page": 2, "revision": 0}]


def test_a_structure_correction_changes_no_word(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    data = editor.get(PATH).json()
    at = data["current"]["text"].encode().index(b"3. This Act")
    proposal = {"base": data["base"], "reason": "Printed 3.", "operations": [{"start_section": at}]}
    seen = editor.post(PATH + "/preview", json=proposal)
    assert seen.is_success, seen.text
    saved = editor.post(PATH, json=proposal | {k: seen.json()[k] for k in ("command", "comparison")})
    assert saved.is_success, saved.text
    now = compared(signer)
    assert now["text"]["total"] == 0 and now["structure"]["total"] >= 1
    assert now["structure"]["kinds"].get("added") == 1


def test_a_reading_that_cannot_be_built_again_is_never_called_exact(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    store = world[0]
    rows = store.approvals(ACT)
    monkeypatch.setattr(store, "approvals", lambda _: [{**row, "text_sha256": "0" * 64} for row in rows])
    assert compared(signer)["exact"] == {"text": False, "structure": True, "details": True}


def test_an_auditor_is_not_shown_the_comparison(world, monkeypatch):
    """E3-T1: an audit is of the page as it stands, told nothing of what was approved or corrected."""
    editor, _ = ready(world, monkeypatch)
    assert editor.get(URL).status_code == 200
    with world[0].engine.begin() as db:
        db.execute(update(work_claim).values(task="audit"))
    refused = editor.get(URL)
    assert refused.status_code == 403 and "comparison" not in refused.json()
    assert editor.get(f"/api/documents/{ACT}").json()["can_compare"] is False


@pytest.mark.parametrize(
    "value, words",
    [(None, ""), (True, "yes"), ([{"name": "A", "on": ""}, {"name": "B"}], "name: A; name: B"), (3, "3")],
)
def test_a_details_value_is_told_in_words(value, words):
    assert since_approval.said(value) == words


def test_a_name_withheld_since_the_approval_is_said_to_the_approver(world, monkeypatch):
    """C18: the words "how names are given" changed say nothing of what readers will lose."""
    editor, signer = ready(world, monkeypatch)
    record = editor.get(f"/api/documents/{ACT}/details").json()["record"]
    assert compared(signer)["details"].get("withholding") is None
    key = next(iter(record["absent"]))
    absent = record["absent"] | {key: "withheld"}
    body = {"expected_revision": record["revision"], "status": "confirmed"}
    saved = editor.post(
        f"/api/documents/{ACT}/details", json=body | {"details": record["details"], "absent": absent}
    )
    assert saved.is_success, saved.text
    now = compared(signer)["details"]
    assert now["withholding"] == "withheld" and now["total"] == 1
    assert now["changes"][0]["field"].endswith("(why it is not given)")
