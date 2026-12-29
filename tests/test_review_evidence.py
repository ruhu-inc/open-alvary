"""What a review and an approval rest on (the findings of 2026-12-28 on a29fb669): the original page was
seen, every part of the original is in the text or has a reason, the words are the reviewed words, a saved
correction is offered only at its own line, and an approval covers the original file it was given on."""

import hashlib
import json
from copy import deepcopy

import pytest
from sqlalchemy import delete, select
from test_structure_issues import act as printed
from test_workbench import (
    ACT,
    JPEG,
    MATERIALS,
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
from workbench import content, publication, source_regions, structure_edits, structure_inventory
from workbench.store import source_manifest, warning_look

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
        (["2. Citation.", "3. All permits."], ["expire on 31 May."]),
        ([""], ["2. Citation.", EXPIRY]),
    ],
)
def test_words_left_out_need_a_reason_before_approval(longer, kept, said):
    editor, signer = reviewed(longer, *kept)
    found = left(editor)
    assert [w["message"].split(" (after")[0] for w in found] == [f"Not in the text: “{w}”" for w in said]
    refused = approve(signer)
    assert refused.status_code == 409 and refused.json()["readiness"]["left_out"] == [2] * len(said)
    url = DOCUMENT + "/warnings"
    for body in ({}, {"reason": "because"}, {"reason": None}, {"reason": ["not_law"]}):
        assert editor.post(url, json={"key": found[0]["key"], "looked": True} | body).status_code == 422
    for warning in found:
        assert not signer.get(DOCUMENT).json()["readiness"]["ready"]
        # The list and the counts say what the document's own page says.
        assert not listed(signer)["ready"] and signer.get("/api/overview").json()["totals"]["ready"] == 0
        answer = editor.post(url, json={"key": warning["key"], "looked": True, "reason": "not_law"})
        assert answer.is_success, answer.text
    assert [w["looked"]["why"] for w in left(editor)] == [source_regions.REASONS["not_law"]] * len(said)
    assert listed(signer)["ready"] and signer.get("/api/overview").json()["totals"]["ready"] == 1
    assert approve(signer).is_success


def listed(client):
    act = DOCUMENT.rsplit("/", 1)[1]
    return next(d for d in client.get("/api/documents").json()["documents"] if d["id"] == act)


def asked(was, now, checks=None, kind="paragraph"):
    """What review is asked about one page, read as ``was`` and saved as ``now``."""
    page = {"page": 1, "nodes": [para(words) | {"kind": kind} for words in was], "checks": checks or {}}
    saved = [{"page": 1, "revision": 1, "units": [para(words) for words in now]}]
    found = source_regions.left_out({"pages": [page]}, saved)
    return [i.message.removeprefix(source_regions.SAID).split("”")[0][1:] for i in found]


@pytest.mark.parametrize("was,now,said", [
    ("3. A person shall not sell the goods.", "3. A person shall sell the goods.", ["not"]),
    ("3. A permit shall last 90 days.", "3. A permit shall last days.", ["90"]),
    ("3. Pay a fine of 500 or imprisonment.", "3. Pay a fine of 50 or imprisonment.", ["500"]),
    ("3. A person must pay\nwithin 30\ndays of notice.", "3. A person must pay\ndays of notice.", ["within 30"]),
    ("3. A person must apply\nin writing\nto the Board.", "3. A person must apply\nto the Board.", ["in writing"]),
    ("3. It lasts (a) a year; (b) a month.", "3. It lasts (a) a year; a month.", ["(b)"]),
    ("3. The Act runs. The court must approve every sale. It binds the State. No permit is transferable.",
     "3. The Act runs. It binds the State.", ["The court must approve every sale.", "No permit is transferable."]),
    # Read badly and put right: nothing is lost.
    ("3. The re gu la tions of N A F D A C and P A Y M E N T.", "3. The regulations of NAFDAC and PAYMENT.", []),
    ("3. A re- gistered body, at therate of 12,000 ;", "3. A registered body, at the rate of 12000;", []),
    ("3. The the goods.", "3. The goods.", []),
])  # fmt: skip
def test_every_loss_that_changes_the_law_is_asked_about(was, now, said):
    """R03, KR-H1-02: a lost negative, number, list mark or short line, and each of several losses."""
    assert asked([was], [now]) == said


def test_a_change_another_reading_of_the_page_has_is_a_correction():
    was, now = "3. A fine of 500 naira is payable.", "3. A fine of 50 naira is payable."
    assert asked([was], [now], {"ocr": "Fees\n3. A fine of 50 naira is payable. 4. Rules."}) == []
    assert asked([was], [now], {"ocr": "Fees 50\n3. A fine of 500 naira is payable."}) == ["500"]


def test_words_said_twice_and_left_once_are_lost_and_words_moved_are_not():
    line = "Subject to the approval of the Minister"
    twice = [f"3. {line}, it may act.", f"4. {line}, it may lend."]
    assert asked(twice, [twice[0], "4. it may lend."]) == [f"{line},"]
    assert (
        asked(["3. Head Office The Board sits in Kigali."], ["Head Office", "3. The Board sits in Kigali."])
        == []
    )


def test_running_heads_and_picture_descriptions_are_not_asked_about():
    """KR-H1-03: the machine called the same line furniture on another page. On page 1 it may be the title."""
    head = lambda n, kind: {"kind": kind, "text": f"FEDERAL GAZETTE {n}"}  # noqa: E731
    kinds = ["paragraph", "paragraph", "furniture"]
    pages = [
        {"page": n, "nodes": [head(n, kind), para(f"{n}. Words of law.")]} for n, kind in enumerate(kinds, 1)
    ]
    saved = [{"page": n, "revision": 1, "units": [para(f"{n}. Words of law.")]} for n in (1, 2, 3)]
    assert [i.page for i in source_regions.left_out({"pages": pages}, saved)] == [1]
    assert asked(["The image shows a coat of arms with an eagle.", "1. Fees."], ["1. Fees."]) == []


def test_a_lost_word_is_shown_with_the_words_before_it():
    page = {"page": 1, "nodes": [para("3. A person shall not sell the goods.")]}
    saved = [{"page": 1, "revision": 1, "units": [para("3. A person shall sell the goods.")]}]
    [found] = source_regions.left_out({"pages": [page]}, saved)
    assert found.message == "Not in the text: “not” (after “3. A person shall”)"


def test_one_running_head_is_answered_once_and_lost_words_one_by_one(world, tmp_path):
    """KR-H1-03: the same line on many pages is one question; a word lost from a line is always its own."""
    read = reading()
    first = deepcopy(read["pages"][1])
    read["pages"] = [read["pages"][0]]
    for n in range(2, 6):
        nodes = [node(f"GAZETTE {n}", page=n), node(f"{n}. It shall not run.", page=n)]
        read["pages"].append({**first, "page": n, "nodes": nodes})
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(read))
    editor = signed_in(world, "reviewer@example.org")
    for n in range(2, 6):
        assert save(editor, page=n, units=[para(f"{n}. It shall run.")]).is_success
    heads = [w for w in left(editor) if w["like"]]
    lost = [w for w in left(editor) if not w["like"]]
    assert len(heads) == len(lost) == 4 and len({w["like"] for w in heads}) == 1

    def answer(warning):
        body = {"key": warning["key"], "looked": True, "reason": "not_law", "like": True}
        return editor.post(DOCUMENT + "/warnings", json=body).json()["marked"]

    assert answer(heads[2]) == 4 and answer(lost[0]) == 1
    assert [bool(w["looked"]) for w in left(editor)].count(True) == 5


def signed_source(world, answer):
    """The source manifest an approval's receipt names, as kept."""
    query = select(source_manifest).where(source_manifest.c.digest == answer.json()["receipt"]["source"])
    with world[0].engine.connect() as db:
        return db.execute(query).one().manifest


def test_an_approval_signs_the_reasons_and_they_stand_while_it_does(longer):
    """R20: the reason could be turned round between the comparison and the signature, or cleared after it."""
    editor, signer = reviewed(longer, "2. Citation.")
    [warning] = left(editor)

    def say(reason, looked=True):
        body = {"key": warning["key"], "looked": looked, "reason": reason}
        return editor.post(DOCUMENT + "/warnings", json=body)

    assert say("not_law").is_success
    opened, comparison = shown(signer), signer.get(DOCUMENT).json()["comparison"]
    assert say("not_printed").is_success
    refused = approve(signer, shown=opened, comparison=comparison)
    assert refused.status_code == 409 and "the reasons for what was left out" in refused.json()["message"]
    first = approve(signer)
    assert first.is_success
    [reason] = signed_source(longer, first)["reasons"]
    assert reason["why"] == "not_printed" and EXPIRY in reason["words"]
    assert say("elsewhere").status_code == say(None, looked=False).status_code == 409
    now = signer.get(DOCUMENT).json()
    assert now["approved"] and now["readiness"]["left_out"] == []


def test_a_document_approved_before_the_question_is_not_told_to_revoke(longer):
    """Approved before left-out words were asked about: the approval stands, and the refusal says when to answer."""
    editor, signer = reviewed(longer, "2. Citation.")
    [warning] = left(editor)
    body = {"key": warning["key"], "looked": True, "reason": "not_law"}
    assert editor.post(DOCUMENT + "/warnings", json=body).is_success
    assert approve(signer).is_success
    with longer[0].engine.begin() as db:  # as a database from before the question has it
        db.execute(delete(warning_look))
    now = signer.get(DOCUMENT).json()
    assert now["approved"] and len(now["readiness"]["left_out"]) == 1
    refused = editor.post(DOCUMENT + "/warnings", json=body)
    assert refused.status_code == 409 and "Say why at its next approval" in refused.json()["message"]
    assert "Revoke" not in refused.json()["message"]


@pytest.mark.parametrize("turn", range(1, 7))
def test_the_receipt_names_the_source_that_was_checked(world, monkeypatch, turn):
    """R04: the library answers once with another file, at each point of the signing in turn."""
    _, signer = reviewed(world, "2. Citation.")
    known, seen = world[1].provenance, []

    def one(act_id):
        return {**known(act_id), "sha256": "1" * 64}

    def changing(act_id):
        seen.append(act_id)
        return {**known(act_id), "sha256": ("2" if len(seen) == turn else "1") * 64}

    monkeypatch.setattr(world[1], "provenance", one)
    opened = shown(signer)
    body = {
        "expected_revision": 0, "decision": "approved", "rights_basis": "s.3(b)", "materials": MATERIALS,
        "shown": opened, "comparison": signer.get(DOCUMENT).json()["comparison"],
    }  # fmt: skip
    command = signer.post(DOCUMENT + "/approval/preview", json=body)
    assert command.is_success, command.text
    monkeypatch.setattr(world[1], "provenance", changing)
    answer = signer.post(DOCUMENT + "/approval", json=body | command.json())
    assert answer.status_code in (200, 409)
    if answer.is_success:
        assert signed_source(world, answer)["file_sha256"] == "1" * 64


def test_an_original_that_is_not_the_one_retrieved_cannot_be_approved(world, monkeypatch, tmp_path):
    """KR-AP-01: the PDF replaced and the note of where it came from kept."""
    _, signer = reviewed(world, "2. Citation.")
    known, whole = world[1].provenance, b"%PDF the original"
    recorded = hashlib.sha256(whole).hexdigest()
    monkeypatch.setattr(world[1], "provenance", lambda act_id: {**known(act_id), "sha256": recorded})
    (tmp_path / f"{ACT}.pdf").write_bytes(b"%PDF another file")
    refused = approve(signer)
    assert refused.status_code == 409 and "not the one that was retrieved" in refused.json()["message"]
    (tmp_path / f"{ACT}.pdf").write_bytes(whole)
    assert approve(signer).is_success


@pytest.mark.parametrize("held", [b"incomplete cached image", JPEG[:-2], JPEG[:12], b""])
def test_a_page_image_that_cannot_be_read_is_not_an_original_seen(world, monkeypatch, tmp_path, held):
    """R05: a file in the cache is not a page anyone could look at."""
    monkeypatch.setattr(world[1], "image", content.Library.image.__get__(world[1]))
    monkeypatch.setattr(content.shutil, "which", lambda name: None)  # nothing here can draw it again
    folder = tmp_path / "review-images" / ACT
    folder.mkdir(parents=True)
    (folder / "page-1.jpg").write_bytes(held)
    editor = signed_in(world, "reviewer@example.org")
    refused = save(editor, resolutions={flag_id(): USE})
    assert refused.status_code == 409 and "original page cannot be shown" in refused.json()["message"]
    assert editor.get(DOCUMENT + "/pages/1/image").status_code == 404
    (folder / "page-1.jpg").write_bytes(JPEG)
    assert save(editor, resolutions={flag_id(): USE}).is_success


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
    final[0]["units"] = [para("X")]  # other words are not those words
    assert len(source_regions.left_out(read, final)) == 1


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
    assert any("in another division" in issue.message for issue in found)


def uniform_act(pages):
    from test_structure_uniform_acts import DOCUMENT as OHADA

    return publication.build(OHADA, [{"page": n, "units": units} for n, units in enumerate(pages, start=1)])


def redirected(text, listed, target):
    """The issues once the first entry called ``listed`` opens ``target``; none before."""
    root = text.structure.root
    assert structure_inventory.destinations(text.serialized, root) == []
    assert target in {n.locator for n in root.walk()}, target
    entry = next(n for n in root.walk() if n.kind == "contents_entry" and n.label == listed)
    entry.target = target
    return [i.code for i in structure_inventory.destinations(text.serialized, root)]


@pytest.mark.parametrize(
    "target", ["part_1__book_1", "part_1", "part_2__book_4__title_1", "part_1__book_1__title_3"]
)
@pytest.mark.parametrize("kept", ["whole list", "list cut after it", "list cut, one later entry"])
def test_a_division_opens_its_own_kind_in_its_own_branch(target, kept):
    """R09: the wrong level, and the wrong book where the list ends and its order says nothing."""
    from test_structure_uniform_acts import AUSCGIE

    pages = deepcopy(AUSCGIE)
    if kept != "whole list":
        at = next(i for i, unit in enumerate(pages[0]) if "TITRE 1" in str(unit.get("text")).upper())
        later = [u for u in pages[1] if "SOUS-TITRE" in str(u.get("text")).upper()][:1]
        pages[0:2] = [pages[0][: at + 1], later if kept.endswith("entry") else []]
    assert "contents_wrong" in redirected(uniform_act(pages), "TITRE 1", target)


@pytest.mark.parametrize("target", ["sch_1", "sec_1__subsec_1"])
def test_a_numbered_entry_opens_no_schedule_and_no_subsection(target):
    """R09, KR-H1-01."""
    from test_structure_uganda import NEW_ACT

    law = LAW | {"id": "ug-example", "jurisdiction": "ug"}
    text = publication.build(law, [{"page": n, "units": units} for n, units in enumerate(NEW_ACT, start=1)])
    assert redirected(text, "1.", target) == ["contents_wrong"]


def test_a_numbered_entry_opens_no_part():
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    lines = ["ARRANGEMENT OF SECTIONS", "PART I", "1. Short title", "PART II", "2. Fees"]
    units = final[0]["units"]
    at = [i for i, unit in enumerate(units) if str(unit.get("text")).startswith(("1. This", "2. A fee"))]
    for place, words in ((at[1], "PART II"), (at[0], "PART I")):
        units.insert(place, para(words, "heading"))
    units[:0] = [para(line) for line in lines]
    text = publication.build(LAW, final)
    for part in ("part_I", "part_II"):
        assert redirected(deepcopy(text), "2.", part) == ["contents_wrong"]


def test_a_number_in_the_words_of_the_preamble_is_not_the_entrys():
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    units = final[0]["units"]
    units[:0] = [para(line) for line in ("ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees")]
    at = next(i for i, unit in enumerate(units) if str(unit.get("text")).startswith("1. This"))
    units[3:at] = [para("An Act to provide 2 licenses.")]
    assert redirected(publication.build(LAW, final), "2.", "preamble") == ["contents_wrong"]


def test_a_list_that_writes_1_for_1_0_is_sound():
    """R18: a guideline of this form could not be approved."""
    lines = [
        "ZORBEL GUIDANCE NOTE",
        "CONTENTS",
        "1. Citation .................. 1",
        "2. Scope .................. 2",
    ]
    pages = [
        [para(lines[0], "heading"), para(lines[1], "heading"), *(para(x, "list_item") for x in lines[2:])],
        [para("1.0 Citation", "heading"), para("Words."), para("2.0 Scope", "heading"), para("Words.")],
    ]
    law = {"id": "ug-note", "jurisdiction": "ug", "type": "guideline", "language": "en"}
    text = publication.build(law, [{"page": n, "units": units} for n, units in enumerate(pages, start=1)])
    targets = [n.target for n in text.structure.nodes if n.kind == "contents_entry"]
    assert targets == ["sec_1.0", "sec_2.0"] and not text.errors
    assert redirected(text, "1.", "sec_2.0") == ["contents_wrong"]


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


TWICE = (
    "Effective date\n3. This Act commences on 1 July.\nPayment instructions.\n"
    "Effective date\n3. This Act commences on 1 July.\nOriginal schedule."
)
LONG = "3. This Act commences on 1 July. " + "It applies to every application pending on that day. " * 4


@pytest.mark.parametrize("now,there", [
    (["New.", f"2. Fees.\n{LONG}\n4. Rules."], True),  # the whole line, unchanged
    ([f"2. Fees.\n{LONG.replace('1 July', '2 July')}\n4. Rules."], True),  # and corrected
    (["2. Fees.\n3. The board shall fix fees.\n4. Rules."], False),
])  # fmt: skip
def test_a_correction_saved_before_whole_lines_were_kept_is_still_found(now, there):
    """R10, KR-H1-04: what was kept then ended at 120 characters."""
    place = place_of(built(f"2. Fees.\n{LONG}\n4. Rules."), "3. This")
    old = {key: place[key] for key in ("page", "unit", "byte", "before", "after")}
    text = built(*now)
    wanted = text.serialized.text.encode().index(b"3. T") if there else None
    # As it was then: in the same unit it was saved in, or found whole wherever it moved on its page.
    assert structure_edits._found_again(text, old) == wanted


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
        # R02: the line above is the same at both copies, and the saved copy is the one removed.
        ([TWICE], "3. This Act commences on 1 July.\nOriginal", [TWICE[: TWICE.index("Effective date", 9)]], None),
        ([TWICE], "3. This Act commences on 1 July.\nPayment", [TWICE], "3. This Act commences on 1 July.\nPayment"),
        ([TWICE], "3. This Act commences on 1 July.\nOriginal", [TWICE], "3. This Act commences on 1 July.\nOriginal"),
        # KR-H1-07: two copies, and the saved one corrected.
        (["2. A.\n3. It comences.\n4. B.\n3. It comences.\n5. C."], "3. It comences.\n5",
         ["2. A.\n3. It comences.\n4. B.\n3. It commences.\n5. C."], "3. It commences."),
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
