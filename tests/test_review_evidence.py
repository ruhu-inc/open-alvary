"""What a review and an approval rest on (the findings of 2026-12-28 on a29fb669): the original page was
seen, every part of the original is in the text or has a reason, the words are the reviewed words, a saved
correction is offered only at its own line, and an approval covers the original file it was given on."""

import json
from copy import deepcopy

import pytest
from test_structure_issues import act as printed
from test_workbench import (
    ACT,
    approve,
    confirm_details,
    flag_id,
    node,
    reading,
    save,
    shown,
    signed_in,
)
from test_workbench import world as world  # noqa: F401

from ingestion import render
from workbench import publication, source_regions, structure_edits, structure_inventory

DOCUMENT = f"/api/documents/{ACT}"
LAW = {"id": "ng-example", "jurisdiction": "ng", "type": "act", "language": "en"}
USE = {"decision": "use_check", "reader": "mineru"}


def para(text, kind="paragraph"):
    return {"kind": kind, "text": text}


# --- an original page that cannot be shown (C07, W13) ----------------------------------------------------


@pytest.mark.parametrize("fault", [FileNotFoundError("no page"), render.Failed("could not draw page 1")])
def test_a_page_is_not_checked_against_an_original_nobody_could_see(world, monkeypatch, fault):
    def gone(act_id, page):
        raise fault

    reviewer = signed_in(world, "reviewer@example.org")
    monkeypatch.setattr(world[1], "image", gone)
    for refused in (save(reviewer), save(reviewer, status="edited", resolutions={flag_id(): USE})):
        assert refused.status_code == 409 and "original page cannot be shown" in refused.json()["message"]
    assert reviewer.get(DOCUMENT + "/pages/1").json()["history"] == []
    assert save(reviewer, status="attention", resolutions={flag_id(): USE}).is_success  # the words are kept
    monkeypatch.setattr(world[1], "web_page", lambda act_id: True)  # it has no page image to see
    assert save(reviewer, expected=1).is_success


# --- parts of the original left out of the text (C08) ----------------------------------------------------

EXPIRY = "3. All permits expire on 31 May."


@pytest.fixture
def longer(world, tmp_path):
    """The document with one more provision on its second page."""
    read = reading()
    read["pages"][1] = deepcopy(read["pages"][1])
    read["pages"][1]["nodes"].append(node(EXPIRY, page=2))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(read))
    return world


def reviewed(world, *second):
    editor, signer = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    assert save(editor, resolutions={flag_id(): USE}).is_success
    assert save(editor, page=2, units=[para(words) for words in second]).is_success
    assert confirm_details(editor).is_success
    return editor, signer


def left(browser):
    warnings = browser.get(DOCUMENT).json()["text_check"]["warnings"]
    return [w for w in warnings if w["code"] == "left_out"]


@pytest.mark.parametrize(
    "kept,said",
    [
        (["2. Citation."], [EXPIRY]),
        (["2. Citation.", "3. All permits."], ["permits expire on 31 May."]),
        ([""], ["2. Citation.", EXPIRY]),
    ],
)
def test_words_left_out_need_a_reason_before_approval(longer, kept, said):
    editor, signer = reviewed(longer, *kept)
    found = left(editor)
    assert [w["message"] for w in found] == [f"Not in the text: “{words}”" for words in said]
    refused = approve(signer)
    assert refused.status_code == 409 and refused.json()["readiness"]["left_out"] == [2] * len(said)
    url = DOCUMENT + "/warnings"
    for body in ({}, {"reason": "because"}, {"reason": None}, {"reason": ["not_law"]}):
        assert editor.post(url, json={"key": found[0]["key"], "looked": True} | body).status_code == 422
    for warning in found:
        assert not signer.get(DOCUMENT).json()["readiness"]["ready"]
        answer = editor.post(url, json={"key": warning["key"], "looked": True, "reason": "not_law"})
        assert answer.is_success, answer.text
    assert [w["looked"]["why"] for w in left(editor)] == [source_regions.REASONS["not_law"]] * len(said)
    assert approve(signer).is_success


def test_a_word_put_back_needs_no_reason(longer):
    _, signer = reviewed(longer, "2. Citation.", EXPIRY)
    assert left(signer) == [] and approve(signer).is_success


def test_parts_joined_into_one_paragraph_each_keep_their_own_place():
    read = {"pages": [{"page": 1, "nodes": [para("1. First line."), para("Second line."), para("Note")]}]}
    final = [{"page": 1, "revision": 1, "units": [para("1. First line. Second line.") | {"notes": ["Note"]}]}]
    text = publication.build(LAW, final, read)
    raw = text.serialized.text.encode()
    [page] = source_regions.manifest(LAW, read, final, text)["pages"]
    places = [[raw[a:b].decode() for a, b, _ in region["spans"]] for region in page["regions"]]
    assert places == [["1. First line."], ["Second line."], ["Note"]]


def test_a_page_whose_words_the_layout_lost_is_not_a_blank_page():
    """KF-GP-01: main's page_lost flag, and the page saved empty."""
    flag = {
        "kind": "page_lost",
        "primary": "Page 1: 5 printed words",
        "checks": {"ocr": "4. The Board may act."},
    }
    read = {"pages": [{"page": 1, "nodes": [], "flags": [flag]}]}
    final = [{"page": 1, "revision": 1, "units": []}]
    [found] = source_regions.left_out(read, final)
    assert found.message == "Not in the text: “4. The Board may act.”"
    final[0]["units"] = [para("4. The Board may act.")]
    assert source_regions.left_out(read, final) == []


# --- the words are the reviewed words (C09) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "words,written",
    [
        ("1. pay 12", "1. pay 21"),
        ("1. may not go", "1. may go not"),
        ("1. now here", "1. nowhere"),
        ("1. shall pay", "1. shall pa"),
    ],
)
def test_the_same_letters_are_not_the_same_words(words, written):
    final = [{"page": 1, "revision": 1, "units": [para(words)]}]
    text = publication.build(LAW, final)
    assert source_regions.issues(final, text.serialized) == []
    text.serialized.text = text.serialized.text.replace(words, written)
    assert [i.code for i in source_regions.issues(final, text.serialized)] == ["words_not_reconciled"]


@pytest.mark.parametrize(
    "mark,end", [({}, "made"), ({"dehyphenate": True}, "un-"), ({"keep_hyphen": True}, "co-")]
)
def test_a_paragraph_joined_over_a_page_has_the_reviewed_words(mark, end):
    first = {"kind": "paragraph", "marker": "1.", "text": f"It is {end}", "notes": ["Note"]}
    table = {"kind": "table", "caption": "Fees", "rows": [["A", ""], ["", "B  C"]]}
    second = para("done so.") | {"continues_previous": True} | mark
    final = [{"page": 1, "units": [first]}, {"page": 2, "units": [second, table]}]
    text = publication.build(LAW, final)
    assert not text.serialized.errors and source_regions.issues(final, text.serialized) == []


# --- where a contents entry leads (C10, C16, KF-H1-04) ----------------------------------------------------


def test_a_numbered_entry_never_opens_the_preamble_or_the_whole_document():
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees"]
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    final[0]["units"][:0] = [para(line) for line in lines]
    text = publication.build(LAW, final)
    root = text.structure.root
    entry = [n for n in root.walk() if n.kind == "contents_entry"][1]
    assert structure_inventory.destinations(text.serialized, root) == []
    assert {"preamble", "document"} <= {n.locator for n in root.walk()}
    for target in ("preamble", "document"):
        entry.target = target
        [wrong] = structure_inventory.destinations(text.serialized, root)
        assert wrong.code == "contents_wrong", target


def test_the_same_number_in_another_book_is_the_wrong_place():
    from test_structure_uniform_acts import AUSCGIE, DOCUMENT

    final = [{"page": n, "units": units} for n, units in enumerate(AUSCGIE, start=1)]
    text = publication.build(DOCUMENT, final)
    root = text.structure.root
    assert structure_inventory.destinations(text.serialized, root) == []
    entry = next(
        n for n in root.walk() if n.kind == "contents_entry" and n.target == "part_1__book_1__title_1"
    )
    entry.target = "part_2__book_4__title_1"
    found = structure_inventory.destinations(text.serialized, root)
    assert any("out of the order" in issue.message for issue in found)


@pytest.mark.parametrize("number,words,there", [
    ("4", "SOUS-TITRE4 - FONDS", True), ("1", "TITRE1", True), ("4", "R4. Rule", True), ("5", "15. Fees", False),
    ("5", "5A. Fees", False), ("5", "1.5 Fees", False), ("5", "5.1 Fees", False), ("5", "5. Fees", True),
])  # fmt: skip
def test_a_printed_number_may_follow_letters_and_never_figures(number, words, there):
    assert bool(structure_inventory._first_printed(number, words)) is there


# --- a saved correction on corrected words (C03, KF-H1-01, KF-H1-02) --------------------------------------


def built(*lines):
    return publication.build(LAW, [{"page": 1, "revision": 1, "units": [para(line) for line in lines]}])


def place_of(text, words):
    return structure_edits._boundary_evidence(text, text.serialized.text.encode().index(words.encode()))


@pytest.mark.parametrize(
    "then,line,now,at",
    [
        # Gone, and a longer number begins with the same letters.
        (["Section 1\nWords.", "Section 10\nMore."], "Section 1\n", ["Other.", "Section 10\nMore."], None),
        # Another provision took the number.
        (["Intro.\n3. This Act commences on 1 July."], "3. This", ["Intro.\n3. The board shall fix fees."], None),
        # The line itself corrected.
        (["Intro.\n3. This Act comences on 1 July."], "3. This", ["Intro.\n3. This Act commences on 1 July."], "3. This"),
        # Words put before it: found again by its line.
        (["2. Fees.\n3. Rules."], "3. Rules.", ["New.", "2. Fees.\n3. Rules."], "3. Rules."),
        # Printed twice, and one copy removed: only its neighbours say which one is left.
        (["2. A.\nFees\n3. B.\nFees\n4. C."], "Fees\n4. C.", ["2. A.\nFees\n3. B.\n4. C."], None),
        (["2. A.\nFees\n3. B.\nFees\n4. C."], "Fees\n4. C.", ["2. A.\n3. B.\nFees\n4. C."], "Fees\n4. C."),
    ],
)  # fmt: skip
def test_a_correction_is_offered_only_at_its_own_line(then, line, now, at):
    place, text = place_of(built(*then), line), built(*now)
    found = structure_edits._found_again(text, place)
    assert found == (None if at is None else text.serialized.text.encode().index(at.encode()))


# --- what an approval covers (C04, C11, KF-H1-05, KF-H1-06) -----------------------------------------------


def test_an_approval_is_refused_when_the_original_or_its_reading_changed(world, tmp_path, monkeypatch):
    _, signer = reviewed(world, "2. Citation.")
    opened, comparison = shown(signer), signer.get(DOCUMENT).json()["comparison"]
    known = world[1].provenance
    monkeypatch.setattr(world[1], "provenance", lambda act_id: {**known(act_id), "sha256": "9" * 64})
    refused = approve(signer, shown=opened, comparison=comparison)
    assert refused.status_code == 409 and refused.json()["changed"] == ["source_sha256"]
    assert "the original file" in refused.json()["message"]
    now = shown(signer)
    for name in ("structure_sha256", "source_sha256"):  # leaving one out is not having seen it
        assert approve(signer, shown={k: v for k, v in now.items() if k != name}).json()["changed"] == [name]
    assert approve(signer, shown=now).is_success


@pytest.mark.parametrize("value", ["false", "yes", 1, [True], None])
def test_a_verification_check_is_confirmed_by_true_alone(world, value):
    _, signer = reviewed(world, "2. Citation.")
    checks = dict.fromkeys(signer.get(DOCUMENT).json()["materials"], True)
    assert approve(signer, materials=checks | {next(iter(checks)): value}).status_code == 422
    assert approve(signer, materials=list(checks)).status_code == 422
    assert approve(signer, rights_basis=value).status_code == 422 if not isinstance(value, str) else True
    assert signer.get(DOCUMENT).json()["approvals"] == []


def test_a_revocation_says_why_in_words(world):
    _, signer = reviewed(world, "2. Citation.")
    assert approve(signer).is_success
    for note in (None, False, 0, ["why"], "  "):
        body = {"decision": "revoked", "expected_revision": 1, "note": note}
        assert signer.post(DOCUMENT + "/approval/preview", json=body).status_code == 422, note


def test_a_receipt_names_everything_that_was_signed(world):
    _, signer = reviewed(world, "2. Citation.")
    snapshots = {approve(signer).json()["receipt"]["snapshot"]}
    for revision, change in enumerate(({"note": "Seen"}, {"rights_basis": "Another basis"}), 1):
        snapshots.add(approve(signer, expected=revision, **change).json()["receipt"]["snapshot"])
    row = world[0].approvals(ACT)[0]
    assert len(snapshots) == 3 and row["source_manifest"]
