"""What a review and an approval rest on (the findings of 2026-12-28 on a29fb669): the original page was
seen, every part of the original is in the text or has a reason, the words are the reviewed words, a saved
correction is offered only at its own line, and an approval covers the original file it was given on."""

import hashlib
import json
import os
import re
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
from workbench import content, publication, source_regions, structure, structure_edits, structure_inventory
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


def test_a_replace_leaves_no_page_checked_that_nobody_could_see(world, monkeypatch):
    """V12."""
    reviewer, _ = reviewed(world, "2. Citation.")
    image = world[1].image

    def put(find, words):
        page = reviewer.get(DOCUMENT + "/pages/1").json()["latest"]["revision"]
        body = {"find": find, "replace": words, "pages": {"1": page}}
        return reviewer.post(DOCUMENT + "/replace", json=body).json()

    assert put("prepared", "made")["to_check"] == []
    assert reviewer.get(DOCUMENT + "/pages/1").json()["latest"]["status"] == "checked"

    def gone(act_id, page):
        raise FileNotFoundError("no page")

    monkeypatch.setattr(world[1], "image", gone)
    done = put("made", "not prepared")
    assert done["to_check"] == [1] and [row["page"] for row in done["changed"]] == [1]
    assert reviewer.get(DOCUMENT + "/pages/1").json()["latest"]["status"] == "edited"
    monkeypatch.setattr(world[1], "image", image)
    assert put("not prepared", "prepared")["to_check"] == []  # it waits to be checked already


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


def asked(was, now, checks=None, kind="paragraph", language="en"):
    """What review is asked about one page, read as ``was`` and saved as ``now``."""
    page = {"page": 1, "nodes": [para(words) | {"kind": kind} for words in was], "checks": checks or {}}
    saved = [{"page": 1, "revision": 1, "units": [para(words) for words in now]}]
    found = source_regions.left_out({"pages": [page]}, saved, language)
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
    was, now = "3. A fine is payable to the Rogistry clerks.", "3. A fine is payable to the clerks."
    assert asked([was], [now], {"ocr": f"Fees\n{now} 4. Rules."}) == []
    assert asked([was], [now], {"ocr": f"Fees\n{was}"}) == ["Rogistry"]


@pytest.mark.parametrize("was,now", [
    ("3. It shall not apply to children.", "3. It shall apply to children."),
    ("3. The rate is 12 per cent.", "3. The rate is per cent."),
    ("3. The rate is 12 per cent.", "3. The rate is 1 per cent."),
    ("3. An instrument referred to in subsection (1) must be in writing.",
     "3. An instrument referred to in subsection must be in writing."),
    ("3. The fee is US$ 500.", "3. The fee is US 500."),
])  # fmt: skip
def test_no_other_reading_excuses_a_lost_figure_sign_or_negative(was, now):
    """E06: the only other reading had missed the same word."""
    assert asked([was], [now], {"ocr": now}) and asked([was], [now])


@pytest.mark.parametrize("was,now", [
    ("3. Such limitation shallnot hinder supply.", "3. Such limitation shall hinder supply."),
    ("3. The licence is nottransferable.", "3. The licence is transferable."),
    ("3. The value does notexceed 40% of the price.", "3. The value does exceed 40% of the price."),
    ("3. It shallnotexceed 40% of the price.", "3. It shall exceed 40% of the price."),
    ("3. It isno defence.", "3. It is defence."),
])  # fmt: skip
def test_a_negative_the_scan_joined_to_a_word_is_never_lost_unasked(was, now):
    """B4: the other reading had missed it too, and it was not seen inside the word."""
    assert asked([was], [now]) and asked([was], [now], {"ocr": now})
    parted = re.sub(r"(not|no)(?=\w)|(?<=\w)(?=not?\b)", lambda m: f"{m[0]} ", was)
    assert asked([was], [parted]) == asked([was], [parted], {"ocr": now}) == []


def test_an_answer_about_one_clause_says_nothing_of_another():
    """B2: "not" was taken out of section 3 by a flag's answer and put back; section 4 then lost its own."""
    lines = ["2. Citation.", "3. It shall not apply to children.", "4. The permit shall not be extended."]
    flag = {"severity": "high", "kind": "only_in_primary", "primary": "not", "tokens": [5, 6],
            "checks": {"docai-ocr": ""}, "readers_disagreeing": ["docai-ocr"]}  # fmt: skip
    page = {"page": 1, "nodes": [para(line) for line in lines], "flags": [flag], "checks": {}}
    answer = {content.flag_id(1, flag): {"decision": "use_check", "reader": "docai-ocr"}}

    def left(*without):
        units = [para(x.replace(" not", "") if n in without else x) for n, x in enumerate(lines)]
        saved = {"page": 1, "revision": 1, "units": units, "resolutions": answer}
        return [i.message for i in source_regions.left_out({"pages": [page]}, [saved], "en")]

    assert left() == left(1) == []
    assert len(left(2)) == len(left(1, 2)) == 1 and "4. The permit shall" in left(1, 2)[0]


@pytest.mark.parametrize("before", ["500", "500 naira shall be paid."])
def test_an_answer_about_one_amount_says_nothing_of_the_same_amount_beside_it(before):
    """R4: 50 was taken for the first 500 and put back; the next paragraph's 500 then lost a nought."""
    lines = ["2. Citation.", "3. The fee for an appeal is 500", f"{before} for a certified copy."]
    flag = {"severity": "high", "kind": "changed", "primary": "500", "tokens": [9, 10],
            "checks": {"docai-ocr": "50"}, "readers_disagreeing": ["docai-ocr"]}  # fmt: skip
    page = {"page": 1, "nodes": [para(line) for line in lines], "flags": [flag], "checks": {}}
    answer = {content.flag_id(1, flag): {"decision": "use_check", "reader": "docai-ocr"}}

    def left(*less):
        units = [para(x.replace("500", "50") if n in less else x) for n, x in enumerate(lines)]
        saved = {"page": 1, "revision": 1, "units": units, "resolutions": answer}
        return len(source_regions.left_out({"pages": [page]}, [saved], "en"))

    assert left() == left(1) == 0 and left(2) == left(1, 2) == 1


@pytest.mark.parametrize("read,taken,now,questions", [
    ("500 naira", "50 naira", "50 naira", 0), ("500 naira", "50 naira", "naira", 1), ("500 naira", "50 naira", "", 1),
    ("500 naira", "50 dollars", "50 dollars", 0), ("500 naira", "50 dollars", "dollars", 1),
    ("shall not", "shall only", "shall only", 0), ("shall not", "shall only", "shall", 1),
    ("shall not", "shall", "shall", 0), ("shall not", "", "", 0),
])  # fmt: skip
def test_an_answer_covers_the_words_taken_and_no_other_change(read, taken, now, questions):
    """AG-D2: "50 naira" was taken for "500 naira", and then the figure was deleted."""
    was = f"3. A fine of {read} here."
    flag = {"severity": "high", "kind": "changed", "primary": read, "tokens": [4, 6],
            "checks": {"mineru": taken}, "readers_disagreeing": ["mineru"]}  # fmt: skip
    page = {"page": 1, "nodes": [para(was)], "flags": [flag], "checks": {"mineru": was.replace(read, taken)}}
    answer = {content.flag_id(1, flag): {"decision": "use_check", "reader": "mineru"}}
    units = [para(" ".join(was.replace(read, now).split()))]
    saved = {"page": 1, "revision": 1, "units": units, "resolutions": answer}
    assert len(source_regions.left_out({"pages": [page]}, [saved], "en")) == questions


def test_what_a_person_took_from_another_reading_is_not_asked_again():
    flag = {"severity": "high", "kind": "changed", "primary": "section 198", "tokens": [4, 5],
            "checks": {"mineru": "section 199"}, "readers_disagreeing": ["mineru"]}  # fmt: skip
    was, now = "3. Accounts under section 198 and 198.", "3. Accounts under section 199 and 198."
    page = {"page": 1, "nodes": [para(was)], "flags": [flag], "checks": {"mineru": now}}

    def left(now, **answer):
        said = {content.flag_id(1, flag): answer} if answer else {}
        saved = {"page": 1, "revision": 1, "units": [para(now)], "resolutions": said}
        return len(source_regions.left_out({"pages": [page]}, [saved], "en"))

    took = {"decision": "use_check", "reader": "mineru"}
    assert left(now) == 1 and left(now, **took) == 0
    assert left("3. Accounts under section 19 and 198.", **took) == 1  # not what was taken
    assert left("3. Accounts under section 199 and 199.", **took) == 1  # one answer, one change
    assert left(now, decision="keep") == 1  # E06: kept, and then taken out


@pytest.mark.parametrize("was,now", [
    # E04: a number's brackets.
    ("3. See regulation 2(1) of this Act.", "3. See regulation 21 of this Act."),
    ("3. It applies under section 9(2).", "3. It applies under section 92."),
    ("3. Subject to section 5 (1) (b) of this Act.", "3. Subject to section 51(b) of this Act."),
    ("3. Subject to section 29(1)(b).", "3. Subject to section 291b."),
    # E05: a sign that touches a word, or a figure on one side only.
    ("3. Contribute US$ 500.", "3. Contribute US 500."),
    ("3. The ratio is 1: 10.", "3. The ratio is 1 10."),
    ("3. The ratio is 1 :10.", "3. The ratio is 1 10."),
    ("3. The term is 12- 24 months.", "3. The term is 12 24 months."),
    ("3. Le taux est de ,5 %.", "3. Le taux est de 5 %."),
    ("3. The licence is nottransferable.", "3. The licence is transferable."),
    ("3. The licence is not/transferable.", "3. The licence is transferable."),
    # Kiro's B-2: figures of a list run into one.
    ("3. See sections 5, 6 and 7.", "3. See sections 56 and 7."),
    ("3. See sections 5,6 and 7.", "3. See sections 56 and 7."),
    ("3. See items 10; 11; 12.", "3. See items 101112."),
    # R5: three figures are no thousands, and a space before the comma.
    ("3. See sections 44, 103 of this Act.", "3. See sections 44103 of this Act."),
    ("3. See sections 44,103 of this Act.", "3. See sections 44103 of this Act."),
    ("3. See 99, 100 and 101.", "3. See 99100 and 101."),
    ("3. See sections 5 , 6 and 7.", "3. See sections 56 and 7."),
    ("3. See Articles 5, 48 , 49.", "3. See Articles 5, 4849."),
    ("3. See 131; 132.", "3. See 131132."),
    # However long the list is.
    ("3. See Articles 62, 66, 67, 81, 90, 91, 92, 93, 94,108 and 201.",
     "3. See Articles 62, 66, 67, 81, 90, 91, 92, 93, 94108 and 201."),
    ("3. See sections 24, 32, 40, 41, 42, 43, 44,103 and 104.", "3. See sections 24, 32, 40, 41, 42, 43, 44103 and 104."),
    ("3. See sections 5 (1) (a), 6 (2) (b) and 44,103.", "3. See sections 5 (1) (a), 6 (2) (b) and 44103."),
    ("3. The provisions numbered 12, 14, 44,103 apply.", "3. The provisions numbered 12, 14, 44103 apply."),
])  # fmt: skip
def test_what_says_what_a_figure_is_is_never_lost_unasked(was, now):
    for language in ("en", "fr", None):
        assert asked([was], [now], language=language), language
        assert asked([was], [was.replace("  ", " ")], language=language) == []


@pytest.mark.parametrize("was,now", [
    ("3. Section 5 (1) (b) applies.", "3. Section 5(1)(b) applies."),
    ("3. Pay US$ 500.", "3. Pay US$500."),
    ("3. Pay US$ 500.", "3. Pay US $500."),
    ("3. From 12- 24 months.", "3. From 12 - 24 months."),
    ("3. The ratio is 1: 10.", "3. The ratio is 1:10."),
    ("3. A fine of 12, 000 francs.", "3. A fine of 12,000 francs."),
    ("3. A fine of 12, 000 francs.", "3. A fine of 12000 francs."),
    ("3. A fine of 12,500 francs.", "3. A fine of 12500 francs."),
    ("3. A fee of 12,500, plus tax, is due.", "3. A fee of 12500, plus tax, is due."),
    ("3. Under section 5 a fee of 12,500 is due.", "3. Under section 5 a fee of 12500 is due."),
    ("3. A fine of 1, 000, 000 francs.", "3. A fine of 1000000 francs."),
    ("3. In 2024: members, 5, and (see above) others.", "3. In 2024, members 5 and see above others."),
    ("(l) returns", "(1) returns"),
])  # fmt: skip
def test_the_same_figure_written_otherwise_is_no_loss(was, now):
    assert asked([was], [now]) == []


def test_words_said_twice_and_left_once_are_lost_and_words_moved_are_not():
    line = "Subject to the approval of the Minister"
    twice = [f"3. {line}, it may act.", f"4. {line}, it may lend."]
    assert asked(twice, [twice[0], "4. it may lend."]) == [f"{line},"]
    assert (
        asked(["3. Head Office The Board sits in Kigali."], ["Head Office", "3. The Board sits in Kigali."])
        == []
    )


def test_running_heads_are_one_question_and_picture_descriptions_none():
    """KR-H1-03, LO-02: the machine calling the same line furniture on another page says nothing of this one."""
    head = lambda n, kind: {"kind": kind, "text": "FEDERAL GAZETTE"}  # noqa: E731
    kinds = ["paragraph", "paragraph", "furniture"]
    pages = [
        {"page": n, "nodes": [head(n, kind), para(f"{n}. Words of law.")]} for n, kind in enumerate(kinds, 1)
    ]
    saved = [{"page": n, "revision": 1, "units": [para(f"{n}. Words of law.")]} for n in (1, 2, 3)]
    found = source_regions.left_out({"pages": pages}, saved)
    assert [i.page for i in found] == [1, 2] and len({i.same for i in found}) == 1
    assert asked(["The image shows a coat of arms with an eagle.", "1. Fees."], ["1. Fees."]) == []


@pytest.mark.parametrize("was,now,said", [
    ("3. The permit lasts five years.", "3. The permit lasts years.", ["five"]),
    ("3. A fine of ten units.", "3. A fine of one units.", ["ten"]),
    ("3. Under Part XII it ends.", "3. Under Part XI it ends.", ["XII"]),
    ("3. An unlawful sale is void.", "3. An lawful sale is void.", ["unlawful"]),
    ("3. On non-payment it ends.", "3. On payment it ends.", ["non-payment"]),
    ("3. The Board shall act.", "3. The Board may act.", ["shall"]),
    ("3. A fine and a term.", "3. A fine or a term.", ["and"]),
    ("3. Within any district.", "3. Within district.", ["any"]),
    ("3. It ends immediately on notice.", "3. It ends on notice.", ["immediately"]),
    ("3. They don’t apply.", "3. They apply.", ["don’t"]),
    ("3. Un acte non valable.", "3. Un acte valable.", ["non"]),
    ("3. Under section 4(a)(i) or (a)(i) here.", "3. Under section 4(a)(i) or here.", ["(a)(i)"]),
    ("3. It lasts a) a year b) a month.", "3. It lasts a) a year a month.", ["b)"]),
    ("3. Pay 500 on entry and 50 on exit.", "3. Pay 50 on entry and 500 on exit.", ["500", "50"]),
])  # fmt: skip
def test_no_single_word_of_the_law_is_lost_unasked(was, now, said):
    """KT-LO-01, F05: any word at all, and amounts that changed places."""
    assert asked([was], [now]) == said


@pytest.mark.parametrize("was,now,said", [
    # Joined with a clause that keeps the very word (V04).
    (["3. A driver shall not enter the market.", "4. A visitor shall not enter the market."],
     ["3. A driver shall enter the market.\n4. A visitor shall not enter the market."], ["not"]),
    (["3. A person shall pay 500 naira.", "4. A person shall pay 500 naira."],
     ["3. A person shall pay 50 naira. 4. A person shall pay 500 naira."], ["500"]),
    (["3. A person shall not sell the goods.", "4. A person shall not sell the goods."],
     ["3. A person shall sell the goods. 4. A person shall not sell the goods."], ["not"]),
    (["Party A shall not", "not later than 5 days"], ["Party A shall not", "later than 5 days"], ["not"]),
    (["Certificate of Service", "Service Awards"], ["Certificate of Service", "Awards"], ["Service"]),
    # What a figure is, and a word or an amount said twice (V05, KU-LO-01, KU-LO-02).
    (["3. The limit is .5 milligrams."], ["3. The limit is 5 milligrams."], [".5"]),
    (["3. The threshold is -12 degrees."], ["3. The threshold is 12 degrees."], ["-12"]),
    (["3. The levy is 5% of the value."], ["3. The levy is 5 of the value."], ["5%"]),
    (["3. The levy is 5 % of the value."], ["3. The levy is 5 of the value."], ["%"]),
    (["3. A fine of ₦ 500 is due."], ["3. A fine of 500 is due."], ["₦"]),
    (["3. It takes 5 – 10 days."], ["3. It takes 5 10 days."], ["–"]),
    (["3. Penalty\n500\n500\non second conviction."], ["3. Penalty\n500\non second conviction."], ["500"]),
    (["3. Under regulation 12, 12 months are allowed."], ["3. Under regulation 12, months are allowed."], ["12"]),
    (["3. It shall not, not later than 5 days, end."], ["3. It shall not, later than 5 days, end."], ["not,"]),
    (["3. See the Act, (Act 233) as amended."], ["3. See the (Act 233) as amended."], ["(Act"]),
    (["3. A grant is voidable on notice."], ["3. A grant is void on notice."], ["voidable"]),
    # And the same said otherwise is no loss.
    (["3. A fee of 1,250 naira."], ["3. A fee of 1250 naira."], []),
    (["3. A levy of 5% on ₦500."], ["3. A levy of 5 % on ₦ 500."], []),
    (["(NO. 1) ACT, 2023"], ["(NO.1) ACT, 2023"], []),
    (["3. The the Board — may act."], ["3. The Board may act."], []),
])  # fmt: skip
def test_what_stands_beside_a_loss_does_not_hide_it(was, now, said):
    assert asked(was, now) == said


def test_a_negative_put_beside_a_paragraph_is_not_in_it():
    """V04: the word is on the page still, and says nothing there."""
    page = {"page": 1, "nodes": [para("3. A person shall not sell the goods.")]}
    unit = para("3. A person shall sell the goods.") | {"notes": ["not"]}
    assert source_regions.left_out({"pages": [page]}, [{"page": 1, "revision": 1, "units": [unit]}])


def test_other_readings_that_disagree_do_not_excuse_a_loss():
    """V05: one of two readers lacks the word; the first reading and the other have it."""
    was, now = "3. They shall not pay 100.", "3. They shall pay 100."
    assert asked([was], [now], {"ocr": now, "second": was}) == ["not"]
    assert asked(["3. Cyane cyane mu gihugu."], ["3. Cyane mu gihugu."], {"ocr": "3. Cyane cyane mu gihugu."})
    assert asked([was], [now], {"ocr": now, "second": now}) == ["not"]  # nor do two that lack it (E06)


def test_words_read_at_the_end_of_a_section_belong_in_it():
    """V07: the machine set the subject after the sentence, and beside it as a note. Both readers have it in the
    sentence and in the margin, so one of them does not account for the other."""
    title = "Functions of the Board"
    node = para(f"17. The shall be as provided in this Act. {title}") | {"notes": [title]}
    check = "17. The functions of the Board shall be as provided in this Act.\nFunctions of the Board"
    page = {"page": 1, "nodes": [node], "checks": {"ocr": check}}

    def said(words, *notes):
        unit = para(words) | {"notes": list(notes)}
        return source_regions.left_out({"pages": [page]}, [{"page": 1, "revision": 1, "units": [unit]}])

    whole = "17. The functions of the Board shall be as provided in this Act."
    assert said("17. The shall be as provided in this Act.") and said(
        "17. The shall be as provided in this Act.", title
    )
    assert said(whole, title) == []


def test_a_phrase_the_page_says_twice_is_lost_when_both_are_taken_out():
    """D04: the Electricity Act, section 17. The subject stood after the sentence and beside it. With both gone the
    run compared was the two together, which no reading has side by side, and nothing was asked."""
    title = "Functions of the ISO"
    said = "17. The shall be as provided under section 67 of this Act."
    before = para("16. The ISO shall keep a register of the functions of the ISO staff.")
    node = para(f"{said} {title}") | {"notes": [title.lower()]}
    whole = "17. The functions of the ISO shall be as provided under section 67 of this Act."
    text = f"{before['text']} {whole}"
    checks = {"mineru": f"functions of the ISO {text}", "azure": f"{text} Functions of the ISO"}

    def lost(words, *notes, checks=checks):
        page = {"page": 1, "nodes": [before, node], "checks": checks}
        units = [before, para(words) | {"notes": list(notes)}]
        return source_regions.left_out({"pages": [page]}, [{"page": 1, "revision": 1, "units": units}])

    for name in checks:  # either reading was enough to hide it
        assert lost(said, checks={name: checks[name]}), name
    assert lost(said) and lost(said, title) and lost(whole, title) == []


@pytest.mark.parametrize("was,now,said", [
    # D05: a word joined by a dash, a sign apart from its figure, any currency or sign of arithmetic.
    ("3. The licence is not-transferable.", "3. The licence is transferable.", ["not-transferable."]),
    ("3. An applicant is NOT—eligible for it.", "3. An applicant is eligible for it.", ["NOT—eligible"]),
    ("3. It shall-not lapse.", "3. It shall lapse.", ["shall-not"]),
    ("3. The threshold is − 12 degrees.", "3. The threshold is 12 degrees.", ["−"]),
    ("3. The limit is ≠12 degrees.", "3. The limit is 12 degrees.", ["≠12"]),
    ("3. The limit is ≈ 12 degrees.", "3. The limit is 12 degrees.", ["≈"]),
    ("3. The fee is ₹500 today.", "3. The fee is 500 today.", ["₹500"]),
    ("3. The fee is ₿ 500 today.", "3. The fee is 500 today.", ["₿"]),
    ("3. A fee and / or a fine.", "3. A fee and or a fine.", ["/"]),
    ("3. Smith & Sons.", "3. Smith Sons.", ["&"]),
    # The same said another way is no loss.
    ("3. The licence is not-transferable.", "3. The licence is not transferable.", []),
    ("3. The regis-ter of co-owners.", "3. The register of coowners.", []),
    ("3. It is −12 degrees and ₦ 500.", "3. It is - 12 degrees and ₦500.", []),
    ("3. Smith & Sons.", "3. Smith and Sons.", []),
    ("3. The fee is ~500 | today.", "3. The fee is 500 today.", []),
])  # fmt: skip
def test_a_sign_or_a_joined_word_that_changes_the_law_is_asked_about(was, now, said):
    assert asked([was], [now]) == said


@pytest.mark.parametrize("was,now,english", [
    ("3. Le taux est de 1,250 %.", "3. Le taux est de 1250 %.", False),
    ("3. Le taux est de 0,125 %.", "3. Le taux est de 0125 %.", True),
    ("3. A sum of 12,000,000.", "3. A sum of 12000000.", False),
    ("3. A sum of 12,5000.", "3. A sum of 125000.", True),
    ("3. A sum of 1,250.", "3. A sum of 1,205.", True),
])  # fmt: skip
def test_a_comma_parts_thousands_in_english_only(was, now, english):
    """D05: in a French text it is the decimal point. Where no language is recorded nobody can tell."""
    assert bool(asked([was], [now], language="en")) is english
    assert asked([was], [now], language="fr") and asked([was], [now], language=None)


def test_an_answer_is_given_for_the_very_words_shown():
    """V06: two long paragraphs that part at their last words, and lines whose number goes up by one."""
    long = "This rule applies in each district to any person who applies for a licence. " * 5 + "The fee is "

    def questions(*lines, first=2):
        pages = [{"page": n, "nodes": [para(line), para("3. Law.")]} for n, line in enumerate(lines, first)]
        saved = [{"page": p["page"], "revision": 1, "units": [para("3. Law.")]} for p in pages]
        found = source_regions.left_out({"pages": pages}, saved)
        assert len(found) == len(lines)
        return found

    one, two = questions(long + "100 naira.", long + "900 naira.")
    assert one.same != two.same and "100 naira" in one.message and "900 naira" in two.message
    huge = "word " * 2000
    one, two = questions(huge + "100", huge + "900")
    assert one.message != two.message and one.same != two.same and len(one.message) < 5000
    for lines in (["Maximum penalty 500", "Maximum penalty 501", "Maximum penalty 502"], ["12", "13"],
                  ["12 months", "13 months", "14 months"], ["1 December", "2 December", "3 December"],
                  ["12.", "13.", "14."], ["(12)", "(13)", "(14)"], ["GAZETTE 2", "GAZETTE 3"],
                  # D06: a number that goes up with the pages is still another number.
                  ["Tax payable 500", "Tax payable 501", "Tax payable 502"], ["12", "13", "14"],
                  ["See section 500", "See section 501", "See section 502"], ["1/27", "2/27", "3/27"],
                  ["Expires in 2024", "Expires in 2025", "Expires in 2026"],
                  ["500 persons elected", "501 persons elected", "502 persons elected"]):  # fmt: skip
        assert len({i.same for i in questions(*lines)}) == len(lines), lines
    # A line that is nothing but the number of its own page is one with the others.
    for lines in (["Page 2", "Page 3"], ["- Page 7 of 9 -", "- Page 8 of 9 -"]):
        assert len({i.same for i in questions(*lines)}) == 1, lines
    assert len({i.same for i in questions("1/3", "2 of 3", "3/3", first=1)}) == 1


def test_the_pages_own_number_is_one_question_however_the_line_gives_it():
    """KW-LR-05: a bare number at the foot of 40 pages was 40 questions."""

    def questions(line, pages=40, first=1):
        read = [{"page": n, "nodes": [para(line(n)), para("3. Law.")]} for n in range(first, first + pages)]
        saved = [{"page": p["page"], "revision": 1, "units": [para("3. Law.")]} for p in read]
        found = source_regions.left_out({"pages": read}, saved)
        assert len(found) == pages  # each is still shown, and answered with the others
        return len({issue.same for issue in found})

    for line in (lambda n: f"{n}", lambda n: f"- {n} -", lambda n: f"{n + 311}", lambda n: f"Page {n + 4}",
                 lambda n: f"Act No. 5 of 2024  {n}", lambda n: f"A {n + 120} Gazette 2024",
                 lambda n: f"Gakenke District Land Use Plan 2024-2034 {n}"):  # fmt: skip
        assert questions(line) == 1, line(1)
    for line in (lambda n: f"Tax payable {n + 500}", lambda n: f"Section {n}", lambda n: f"{n}. Repealed.",
                 lambda n: f"₦{n}", lambda n: f"{n}%", lambda n: f"Page {n * 10}%",
                 lambda n: f"{n * 7}", lambda n: f"{n} months"):  # fmt: skip
        assert questions(line) == 40, line(1)


def test_another_reading_counts_only_in_the_same_place():
    """F04: another reader has the words, but in another provision."""
    was = ["3. A fine of 500 naira is payable.", "4. A fee of 50 naira is payable."]
    now = ["3. A fine of 50 naira is payable.", was[1]]
    assert asked(was, now, {"ocr": " ".join(was)}) == ["500"]
    was = ["3. It shall not sell goods.", "4. It shall sell goods."]
    now = ["3. It shall sell goods.", was[1]]
    assert asked(was, now, {"ocr": " ".join(was)}) == ["not"]


def test_a_word_put_into_another_provision_is_lost_from_its_own():
    was = ["3. It shall not sell.", "4. It shall lend."]
    assert asked(was, ["3. It shall sell.", "4. It shall not lend."]) == ["not"]


def test_an_item_number_read_twice_is_no_loss_and_a_note_lifted_out_has_moved():
    """F16."""
    assert asked(["(1) (l) quarterly returns to the Board."], ["(l) quarterly returns to the Board."]) == []
    was = "3. The Board may sue. Powers of the Board"
    page = {"page": 1, "nodes": [para(was)]}
    saved = [
        {
            "page": 1,
            "revision": 1,
            "units": [para("3. The Board may sue.") | {"notes": ["Powers of the Board"]}],
        }
    ]
    assert source_regions.left_out({"pages": [page]}, saved) == []


@pytest.mark.parametrize("one,other,alike", [
    ("GAZETTE 2", "GAZETTE 3", False),
    ("Page 2", "Page 3", True),
    ("5. Repealed.", "6. Repealed.", False),
    ("Section 5", "Section 6", False),
    ("Maximum penalty 2", "Maximum penalty 500", False),
    ("FEDERAL GAZETTE", "Federal Gazette", True),
])  # fmt: skip
def test_only_a_page_number_may_differ_within_one_question(one, other, alike):
    """F06."""
    same = source_regions.running_head
    assert (same(one, 2, 9) == same(other, 3, 9)) is alike


def test_a_lost_page_typed_again_is_compared_in_order():
    """KT-LO-01: half of the words in any order was enough."""
    flag = {"kind": "page_lost", "checks": {"ocr": "4. The Board shall not pay more than 500 naira."}}
    read = {"pages": [{"page": 1, "nodes": [], "flags": [flag]}]}
    typed = lambda words: [{"page": 1, "revision": 1, "units": [para(words)]}]  # noqa: E731
    assert source_regions.left_out(read, typed("4. The Board shall not pay more than 500 naira.")) == []
    found = source_regions.left_out(read, typed("4. The Board shall pay more than 50 naira."))
    assert [i.message.split("”")[0].split("“")[1] for i in found] == ["not", "500"]


def test_a_page_as_it_was_read_is_passed_without_a_closer_look(monkeypatch):
    """F21: a list asks this of every page it counts. One word less, one moved, or a lost page is looked at."""
    looked, closer = [], source_regions._outcomes
    monkeypatch.setattr(source_regions, "_outcomes", lambda *a: looked.append(1) or closer(*a))
    was = ["3. A person shall not sell.", "4. A person may lend."]
    page = {"page": 1, "nodes": [para(words) for words in was]}

    def asks(units, page=page):
        looked.clear()
        found = source_regions.left_out({"pages": [page]}, [{"page": 1, "revision": 1, "units": units}])
        return len(found), len(looked)

    assert asks([para(words) for words in was]) == (0, 0)
    assert asks([para(" ".join(was))]) == (0, 0)  # divided another way
    assert asks([para("3. A person shall sell."), para(was[1])]) == (1, 1)
    assert asks([para(was[1]), para(was[0])]) == (0, 1)
    flag = {"kind": "page_lost", "checks": {"ocr": was[0]}}
    assert asks([], {"page": 1, "nodes": [], "flags": [flag]}) == (1, 1)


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
        nodes = [node("FEDERAL GAZETTE", page=n), node(f"{n}. It shall not run.", page=n)]
        read["pages"].append({**first, "page": n, "nodes": nodes})
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(read))
    editor = signed_in(world, "reviewer@example.org")
    for n in range(2, 6):
        assert save(editor, page=n, units=[para(f"{n}. It shall run.")]).is_success
    heads = [w for w in left(editor) if w["like"]]
    lost = [w for w in left(editor) if not w["like"]]
    assert len(heads) == len(lost) == 4 and len({w["like"] for w in heads}) == 1

    def answer(warning, *also):
        body = {"key": warning["key"], "looked": True, "reason": "not_law", "also": [w["key"] for w in also]}
        return editor.post(DOCUMENT + "/warnings", json=body)

    # Only what the person was shown is answered, and only where it is the same line (F06).
    assert answer(heads[0], lost[0]).status_code == answer(lost[0], lost[1]).status_code == 422
    assert answer(heads[0], {"key": "0" * 64}).status_code == 409
    assert (
        answer(heads[2], heads[0], heads[1]).json()["marked"] == 3 and answer(lost[0]).json()["marked"] == 1
    )
    assert [bool(w["looked"]) for w in left(editor)].count(True) == 4
    assert answer(heads[3]).json()["marked"] == 1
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


def test_words_of_another_languages_column_have_a_true_reason(longer):
    """Eleven documents of 2026-12-30 waited on this: no answer offered was true of them."""
    editor, signer = reviewed(longer, "2. Citation.")
    check = editor.get(DOCUMENT).json()["text_check"]
    assert "another language" in check["left_out_reasons"]["other_language"]
    [warning] = left(editor)
    body = {"key": warning["key"], "looked": True, "reason": "other_language"}
    assert editor.post(DOCUMENT + "/warnings", json=body).is_success
    [answered] = left(editor)
    assert answered["looked"]["why"] == check["left_out_reasons"]["other_language"]
    approved = approve(signer)
    assert approved.is_success, approved.text
    assert [r["why"] for r in signed_source(longer, approved)["reasons"]] == ["other_language"]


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
    """KR-AP-01, F10: the PDF replaced and the note of where it came from kept, by a file of the same size and
    time as well."""
    _, signer = reviewed(world, "2. Citation.")
    known, whole, pdf = world[1].provenance, b"%PDF the original", tmp_path / f"{ACT}.pdf"
    recorded = (
        "sha256:" + hashlib.sha256(whole).hexdigest().upper()
    )  # however the hash is written (AP-NEW-03)
    monkeypatch.setattr(world[1], "provenance", lambda act_id: {**known(act_id), "sha256": recorded})
    pdf.write_bytes(whole)
    at = pdf.stat()
    assert world[1].original_check(ACT, recorded) == "same"
    pdf.write_bytes(b"%PDF one revision")
    os.utime(pdf, ns=(at.st_atime_ns, at.st_mtime_ns))
    refused = approve(signer)
    assert refused.status_code == 409 and f"{ACT}.pdf" in refused.json()["message"]
    pdf.write_bytes(whole)
    assert approve(signer).is_success
    assert world[0].approvals(ACT)[0]["materials"]["original_file"] == "same"


@pytest.mark.parametrize("change", ["gone", "came", "swapped as it is signed"])
def test_the_original_is_what_the_approver_was_told_when_it_is_signed(world, monkeypatch, tmp_path, change):
    """V11, APP-04: there when the page was opened and gone when it was signed, or the other way round; or
    another file put in its place between the check and the record of the approval."""
    _, signer = reviewed(world, "2. Citation.")
    known, whole, pdf = world[1].provenance, b"%PDF the original", tmp_path / f"{ACT}.pdf"
    recorded = hashlib.sha256(whole).hexdigest()
    monkeypatch.setattr(world[1], "provenance", lambda act_id: {**known(act_id), "sha256": recorded})
    if change != "came":
        pdf.write_bytes(whole)
    page = signer.get(DOCUMENT).json()
    assert page["source"]["comparable"] is (change != "came")
    body = {
        "expected_revision": 0, "decision": "approved", "rights_basis": "s.3(b)", "comparison": page["comparison"],
        "materials": dict.fromkeys(page["materials"], True), "shown": shown(signer),
    }  # fmt: skip
    command = signer.post(DOCUMENT + "/approval/preview", json=body)
    assert command.is_success, command.text
    if change == "gone":
        pdf.unlink()
    elif change == "came":
        pdf.write_bytes(whole)
    else:
        record = world[0].record_approval

        def swapped(*args, **kwargs):
            pdf.write_bytes(b"%PDF one revision")
            return record(*args, **kwargs)

        monkeypatch.setattr(world[0], "record_approval", swapped)
    late = signer.post(DOCUMENT + "/approval", json=body | command.json())
    assert late.status_code == 409 and "original file" in late.json()["message"], late.text
    assert world[0].approvals(ACT) == []


@pytest.mark.parametrize("held,recorded,said", [(False, True, "not_held"), (True, False, "no_record")])
def test_an_approval_says_when_the_original_could_not_be_compared(
    world, monkeypatch, tmp_path, held, recorded, said
):
    """AP-NEW-01: most collections are uploaded without their PDFs, so this is told and signed, not refused."""
    _, signer = reviewed(world, "2. Citation.")
    known = {k: v for k, v in world[1].provenance(ACT).items() if k != "sha256"}
    monkeypatch.setattr(world[1], "provenance", lambda _: known | ({"sha256": "1" * 64} if recorded else {}))
    if held:
        (tmp_path / f"{ACT}.pdf").write_bytes(b"%PDF")
    assert signer.get(DOCUMENT).json()["source"]["comparable"] is False
    assert approve(signer).is_success
    assert world[0].approvals(ACT)[0]["materials"]["original_file"] == said


@pytest.mark.parametrize("again", [{"looked": True, "reason": "not_printed"}, {"looked": False}])
def test_a_reason_changed_while_the_approval_is_signed_does_not_contradict_it(longer, monkeypatch, again):
    """F09: the change had passed its check of the approval, and was written after the signature."""
    editor, signer = reviewed(longer, "2. Citation.")
    [warning] = left(editor)
    url = DOCUMENT + "/warnings"
    assert editor.post(url, json={"key": warning["key"], "looked": True, "reason": "not_law"}).is_success
    lock, signed = longer[0].lock_review, []

    def signed_first(db, act_id):
        if not signed:
            signed.append(None)
            signed[0] = approve(signer)
        lock(db, act_id)

    monkeypatch.setattr(longer[0], "lock_review", signed_first)
    late = editor.post(url, json={"key": warning["key"], **again})
    assert signed[0].is_success and late.status_code == 409
    [now] = left(editor)
    assert now["looked"]["why"] == source_regions.REASONS["not_law"]
    assert signed_source(longer, signed[0])["reasons"][0]["why"] == "not_law"


@pytest.mark.parametrize(
    "held",
    [
        b"incomplete cached image",
        JPEG[:-2],
        JPEG[:12],
        b"",
        JPEG[: JPEG.index(b"\xff\xda") + 4]
        + JPEG[-2:],  # the marks of a picture and nothing between them (F07)
        JPEG[: JPEG.index(b"\xff\xda") + 14] + JPEG[-2:],
        # Without its scales or its codes, two browsers of three show nothing (V14).
        JPEG[: JPEG.index(b"\xff\xdb")] + JPEG[JPEG.index(b"\xff\xdd") :],
        JPEG[: JPEG.index(b"\xff\xc4")] + JPEG[JPEG.index(b"\xff\xda") :],
    ],
)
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
    (folder / "page-1.jpg").write_bytes(JPEG + b"\n")  # every browser shows it, whatever follows the end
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
    "target", ["part_1", "part_1__book_1", "part_1__book_1__title_1", "part_2__book_4__title_1"]
)
def test_an_entry_called_section_opens_no_division(target):
    """F15."""
    from test_structure_uniform_acts import AUSCGIE

    assert redirected(uniform_act(AUSCGIE), "Section 1", target) == ["contents_wrong"]


@pytest.mark.parametrize("listed,opened,another", [
    ("PART I", "PART II", True), ("PART II", "PART 2", False), ("FIRST SCHEDULE", "SECOND SCHEDULE", True),
    ("SCHEDULE 1", "FIRST SCHEDULE", False), ("DEUXIEME PARTIE", "PARTIE 2", False), ("PART XIV", "PART XVI", True),
    ("SCHEDULE A", "SCHEDULE B", True), ("SCHEDULE", "SCHEDULE", False), ("PART Il", "PART II", False),
    ("PART I", "CHAPTER II", False), ("A4.", "R4.", True), ("A4.", "A4.", False), ("SOUS-TITRE4", "SOUS-TITRE 4", False),
    ("TITRE 1er", "TITRE PREMIER", False), ("2nd SCHEDULE", "SECOND SCHEDULE", False), ("TITRE 1er", "TITRE DEUXIEME", True),
])  # fmt: skip
def test_a_divisions_number_is_the_same_however_it_is_written(listed, opened, another):
    """KT-RL-01, F15: "PART I" opened Part II, and "A4." opened "R4."."""
    one, two = (structure.Node("part", "x", label=label) for label in (listed, opened))
    assert structure_inventory._another_number(one, two) is another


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


@pytest.mark.parametrize(
    "first,second", [("Forms are printed.", "Rates are set."), ("The form is A.", "It is 7 per cent.")]
)
@pytest.mark.parametrize("extra", [[], ["3. Appeals"]])
def test_an_entry_under_a_schedule_opens_the_schedules_own_item(first, second, extra):
    """V10, KU-ST-05: "1. Forms" opened section 1. Where the list and the schedule do not agree, they open nothing."""
    lines = [
        "ARRANGEMENT OF SECTIONS",
        "1. Short title",
        "2. Fees",
        "FIRST SCHEDULE",
        "1. Forms",
        "2. Rates",
        *extra,
    ]
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    units = final[0]["units"]
    units[:0] = [para(line) for line in lines]
    units += [para("FIRST SCHEDULE", "heading"), para(f"1. {first}"), para(f"2. {second}")]
    text = publication.build(LAW, final)
    targets = [n.target for n in text.structure.nodes if n.kind == "contents_entry"]
    asked = [i.code for i in text.issues if i.code.startswith("contents_")]
    if first.startswith("Forms") or not extra:
        assert targets[3:5] == ["sch_1__para_1", "sch_1__para_2"]
        assert "contents_shared" not in asked and "contents_wrong" not in asked
    else:
        # Not the Act's sections 1 and 2, whose words are others (R1): they open nothing, and it is said.
        assert targets[3:5] == [None] * 2 and asked.count("contents_unmatched") >= 2


SCHEDULES = [
    # as listed, as printed over each schedule, and what the second entry opens
    (("SCHEDULE ONE", "SCHEDULE TWO"), ("FIRST SCHEDULE", "SECOND SCHEDULE"), "SECOND SCHEDULE"),
    (("SCHEDULE A", "SCHEDULE B"), ("FIRST SCHEDULE", "SECOND SCHEDULE"), "SECOND SCHEDULE"),
    (("SCHEDULE I", "SCHEDULE II"), ("SCHEDULE 1", "SCHEDULE 2"), "SCHEDULE 2"),
    (("SCHEDULE A", "SCHEDULE B"), ("SCHEDULE A", "SCHEDULE B"), "SCHEDULE B"),
    (("SCHEDULE ONE", "SCHEDULE TWO"), ("SCHEDULE ONE", "SCHEDULE TWO"), "SCHEDULE TWO"),
    (("FIRST SCHEDULE", "SECOND SCHEDULE"), ("SCHEDULE ONE", "SCHEDULE TWO"), "SCHEDULE TWO"),
    (("SCHEDULE ONE", "SCHEDULE THREE"), ("FIRST SCHEDULE", "SECOND SCHEDULE"), None),
    # B3: a number with a letter, and "No."
    (("SCHEDULE 1", "SCHEDULE 1A"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    (("SCHEDULE 1", "SCHEDULE 2A"), ("SCHEDULE 1", "SCHEDULE 2A"), "SCHEDULE 2A"),
    (("SCHEDULE IA", "SCHEDULE IB"), ("SCHEDULE IA", "SCHEDULE IB"), "SCHEDULE IB"),
    (("SCHEDULE NO. 1", "SCHEDULE NO. 2"), ("SCHEDULE NO. 1", "SCHEDULE NO. 2"), "SCHEDULE NO. 2"),
    (("SCHEDULE 1", "SCHEDULE 1A"), ("SCHEDULE 1", "SCHEDULE 1B"), None),
    # R3: a space before the letter, a title after it, two letters, and a number in brackets.
    (("SCHEDULE 1", "SCHEDULE 1 (A)"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    (("SCHEDULE 1", "SCHEDULE 1 A – Rates"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    (("SCHEDULE 1", "SCHEDULE 1AA"), ("SCHEDULE 1", "SCHEDULE 1AA"), "SCHEDULE 1AA"),
    (("SCHEDULE (I)", "SCHEDULE (II)"), ("SCHEDULE I", "SCHEDULE II"), "SCHEDULE II"),
    # The page an entry gives is no part of its name, and hides none of it.
    (("SCHEDULE 1 ...... 12", "SCHEDULE 1 A ...... 15"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    (("SCHEDULE 1 12", "SCHEDULE 1 A 15"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    (("SCHEDULE I 12", "SCHEDULE I B 15"), ("SCHEDULE I", "SCHEDULE IB"), "SCHEDULE IB"),
    (("SCHEDULE 1 … xii", "SCHEDULE 1 (A) … xv"), ("SCHEDULE 1", "SCHEDULE 1A"), "SCHEDULE 1A"),
    # Whatever stands after the number, two names are not one schedule.
    (("SCHEDULE 1", "SCHEDULE 1ABC"), ("SCHEDULE 1", "SCHEDULE 1ABC"), None),
    # B1: "I" is one, and no letter where the schedules are numbered.
    (("SCHEDULE IX", "SCHEDULE I"), ("SCHEDULE IX", "SCHEDULE X"), None),
]


@pytest.mark.parametrize("listed,over,opens", SCHEDULES)
def test_an_entry_opens_the_schedule_it_names_or_none(listed, over, opens):
    """E12: "Schedule Two" opened the first one, and a reader was told 7 per cent for 12."""
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    units = final[0]["units"]
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees", listed[0], "1. Forms", "2. Rates",
             listed[1], "1. Forms", "2. Rates"]  # fmt: skip
    units[:0] = [para(line) for line in lines]
    units += [para(over[0], "heading"), para("1. The form is A."), para("2. The rate is 7 per cent."),
              para(over[1], "heading"), para("1. Forms conform."), para("2. Rates are 12 per cent.")]  # fmt: skip
    text = publication.build(LAW, final)
    raw = text.serialized.text.encode()
    nodes = {n.locator: n for n in text.structure.nodes}
    entries = {raw[n.start : n.end].decode().strip(): n for n in nodes.values() if n.kind == "contents_entry"}
    first, second = (nodes.get(entries[name].target) for name in listed)
    under = sorted((n for n in nodes.values() if n.kind == "contents_entry"), key=lambda n: n.start)
    for entry, over_it in zip((*under[3:5], *under[6:8]), (first, first, second, second), strict=True):
        if over_it is not None and entry.target in nodes:  # an item of the schedule it is listed under
            assert over_it.start < nodes[entry.target].start < over_it.end
    assert raw[first.start : first.end].decode().startswith(over[0])
    asked = [i.code for i in text.issues if i.code == "contents_unmatched"]
    if opens is None:
        assert second is None and asked
    else:
        said = raw[second.start : second.end].decode()
        assert said.startswith(opens) and "12 per cent" in said and not asked


@pytest.mark.parametrize("first", ["SCHEDULE (I)", "SCHEDULE X", "SCHEDULE I"])
def test_an_item_listed_under_a_schedule_never_opens_a_section_of_the_act(first):
    """R1, R2: Schedule I lost its link, and "2. Rates" under it opened section 2, "A fee is due"."""
    numerals = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX"]
    final = printed("1. This Act is the Example Act.", "2. A fee is due.")
    units = final[0]["units"]
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees"]
    for n in numerals:
        lines += [f"SCHEDULE {n}", "1. Forms", "2. Rates"]
    units[:0] = [para(line) for line in lines]
    for at, n in enumerate(numerals):
        units += [para(f"SCHEDULE {n}" if at else first, "heading"), para("1. The form shall be A."),
                  para(f"2. The rate is {7 + 5 * at} per cent.")]  # fmt: skip
    text = publication.build(LAW, final)
    raw, nodes = text.serialized.text.encode(), {n.locator: n for n in text.structure.nodes}
    entries = sorted((n for n in nodes.values() if n.kind == "contents_entry"), key=lambda n: n.start)
    opens = [
        raw[nodes[e.target].start : nodes[e.target].end].decode() if e.target in nodes else None
        for e in entries
    ]
    assert opens[0].startswith("1. This Act") and opens[1].startswith("2. A fee is due.")
    rates = [f"2. The rate is {7 + 5 * at} per cent." for at in range(9)]
    assert [o and o.strip() for o in opens[4::3]] == ([None] if first == "SCHEDULE X" else rates[:1]) + rates[
        1:
    ]


def test_a_part_listed_under_a_schedule_and_its_items_never_open_the_act():
    final = printed("1. This Act is the Example Act.", "2. A fee is due.")
    units = final[0]["units"]
    units.insert(
        next(i for i, u in enumerate(units) if "1. This" in str(u.get("text"))), para("PART I", "heading")
    )
    lines = ["ARRANGEMENT OF SECTIONS", "PART I", "1. Short title", "2. Fees", "SCHEDULE I", "PART I", "1. Forms",
             "2. Rates", "PART II", "1. Scales"]  # fmt: skip
    units[:0] = [para(line) for line in lines]
    units += [para("SCHEDULE I", "heading"), para("PART I", "heading"), para("1. The form is A."),
              para("2. The rate is 7 per cent."), para("PART II", "heading"), para("1. The scale is B.")]  # fmt: skip
    nodes = {n.locator: n for n in publication.build(LAW, final).structure.nodes}
    entries = sorted((n for n in nodes.values() if n.kind == "contents_entry"), key=lambda n: n.start)
    opened = [nodes.get(e.target) for e in entries]
    schedule = opened[3]
    assert all(opened[:4]) and schedule.kind == "schedule"
    assert all(n is None or schedule.start < n.start < schedule.end for n in opened[4:])


def test_items_listed_under_an_annex_that_is_no_entry_never_open_the_act():
    final = printed("1. This Act is the Example Act.", "2. A fee is due.")
    units = final[0]["units"]
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees", "ANNEX B", "1. Forms", "2. Rates"]
    units[:0] = [para(line) for line in lines]
    units += [para("ANNEX A", "heading"), para("1. The form is A."), para("2. The rate is 7 per cent.")]
    nodes = {n.locator: n for n in publication.build(LAW, final).structure.nodes}
    entries = sorted((n for n in nodes.values() if n.kind == "contents_entry"), key=lambda n: n.start)
    assert [bool(nodes.get(e.target)) for e in entries][:2] == [True, True]
    assert not any(nodes.get(e.target) for e in entries[2:])


@pytest.mark.parametrize("title", [
    ["2. Amendment of the First", "Schedule to the principal Act"], ["2. Amendment of", "Schedule 2"],
    ["2. Amendment of the principal Act,", "Schedule 2 to the Act"],
])  # fmt: skip
def test_a_title_that_goes_on_to_a_line_beginning_schedule_starts_no_schedule(title):
    final = printed(
        "1. This Act is the Example Act.", "2. The First Schedule is amended.", "3. It begins on 1 May."
    )
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", *title, "3. Commencement"]
    final[0]["units"][:0] = [para(line) for line in lines]
    targets = [n.target for n in publication.build(LAW, final).structure.nodes if n.kind == "contents_entry"]
    assert targets[0] == "sec_1" and "sec_2" in targets and targets[-1] == "sec_3"


def test_a_schedule_whose_title_begins_with_a_short_word_keeps_its_link():
    final = printed("1. This Act is the Example Act.")
    units = final[0]["units"]
    units[:0] = [
        para(x) for x in ("ARRANGEMENT OF SECTIONS", "1. Short title", "SCHEDULE", "Schedule—Tax on Imports")
    ]
    units += [para("SCHEDULE", "heading"), para("Seven per cent.")]
    targets = [n.target for n in publication.build(LAW, final).structure.nodes if n.kind == "contents_entry"]
    assert targets[1] and set(targets[1:]) == {targets[1]}


def test_a_schedule_listed_with_its_title_under_its_name_keeps_its_link():
    final = printed("1. This Act is the Example Act.", "2. A fee is payable.")
    units = final[0]["units"]
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Fees", "SCHEDULE", "Schedule—Area of the Port"]
    units[:0] = [para(line) for line in lines]
    units += [para("SCHEDULE", "heading"), para("All the land.")]
    targets = [n.target for n in publication.build(LAW, final).structure.nodes if n.kind == "contents_entry"]
    assert targets[3:] and len(set(targets[3:])) == 1 and targets[3]


@pytest.mark.parametrize("words,said,number", [
    ("SCHEDULE TWO", "two", (2,)), ("Second Schedule", "second", (2,)), ("Schedule 2", "2", (2,)),
    ("2nd SCHEDULE", "2nd", (2,)), ("SCHEDULE NO. 2", "2", (2,)), ("SCHEDULE No 2: Fees", "2", (2,)),
    ("Schedule XIV", "xiv", (14,)), ("Annexure V", "v", (5,)), ("SCHEDULE B", "b", (2,)),
    ("SCHEDULE 1A", "1a", (1, "a")), ("Schedule 1(A)", "1a", (1, "a")), ("SCHEDULE 1-A", "1a", (1, "a")),
    ("SCHEDULE 1 A", "1a", (1, "a")), ("SCHEDULE IA", "ia", (1, "a")), ("SCHEDULE A1", "a1", (1, "1")),
    ("SCHEDULE 1-Forms", "1", (1,)), ("SCHEDULE 1. 1. Forms", "1", (1,)),
    ("SCHEDULE 1 A list of fees", "1", (1,)), ("SCHEDULE 1 (A)", "1a", (1, "a")), ("SCHEDULE 1 A: Fees", "1a", (1, "a")),
    ("SCHEDULE 1AA", "1aa", (1, "aa")), ("SCHEDULE (I)", "i", (1,)), ("SCHEDULE NO. (2)", "2", (2,)),
    ("SCHEDULE 1 (Section 5)", "1", (1,)), ("SCHEDULE I (B)", "ib", (1, "b")),
    ("SCHEDULE", None, None), ("Schedule of fees", None, None), ("SCHEDULE OF FEES", None, None),
])  # fmt: skip
def test_the_number_a_schedule_is_called_by(words, said, number):
    assert structure_inventory._schedule_named(words)[1:] == (said, number)


@pytest.mark.parametrize("listed,over,opens", [
    ("ANNEXURE I", ["ANNEXURE IX"], []), ("ANNEXURE I", ["ANNEXURE IX", "ANNEXURE 1"], [1]),
    ("ANNEXURE I", ["ANNEXURE H", "ANNEXURE I"], [1]), ("ANNEXURE I", ["ANNEXURE A", "ANNEXURE 9"], [1]),
    ("ANNEXURE V", ["ANNEXURE 5", "ANNEXURE 22"], [0]), ("ANNEXURE B", ["ANNEXURE II"], [0]),
])  # fmt: skip
def test_one_letter_is_a_number_or_a_letter_as_the_others_are(listed, over, opens):
    """B1: "Annexure I" opened Annexure IX, the ninth, where the text has no Annexure I."""
    named = [structure_inventory._schedule_named(words) for words in (listed, *over)]
    assert structure_inventory._schedules_called(named[0], named[1:], named) == opens


def test_a_list_in_a_second_language_opens_the_text_in_that_language():
    """KU-ST-05: both lists opened the first language's sections."""
    lines = [
        "ARRANGEMENT OF SECTIONS",
        "1. Short title",
        "2. Fees",
        "3. Appeals",
        "1. Kort titel",
        "2. Gelde",
        "3. Appelle",
    ]
    body = ["1. Short title: the Example Act.", "2. Fees are payable.", "3. Appeals lie to the Board.",
            "1. Kort titel: die Voorbeeldwet.", "2. Gelde is betaalbaar.", "3. Appèlle gaan na die Raad."]  # fmt: skip
    final = printed(*body)
    final[0]["units"][:0] = [para(line) for line in lines]
    text = publication.build(LAW, final)
    raw = text.serialized.text.encode()
    nodes = {n.locator: n for n in text.structure.nodes}
    opens = [
        raw[(n := nodes[e.target]).start : n.end].decode()
        for e in nodes.values()
        if e.kind == "contents_entry"
    ]
    # The last one's title is spelt otherwise, and nothing is listed below it: said, not guessed.
    assert [words.strip() for words in opens[:5]] == body[:5]
    assert [i.code for i in text.issues if i.code.startswith("contents_")] in (
        ["contents_shared"],
        ["contents_wrong"],
    )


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


def start_of(text, words):
    """Where the words stand, or where they stand the second time: (words, 2)."""
    raw = text.serialized.text.encode()
    words, time = words if isinstance(words, tuple) else (words, 1)
    at = raw.index(words.encode())
    return at if time == 1 else raw.index(words.encode(), at + 1)


def place_of(text, words):
    return structure_edits._boundary_evidence(text, start_of(text, words))


TWICE = (
    "Effective date\n3. This Act commences on 1 July.\nPayment instructions.\n"
    "Effective date\n3. This Act commences on 1 July.\nOriginal schedule."
)
SAME = "Effective date\n3. This Act commences on 1 July.\nOriginal schedule.\n"
SECOND = ("3. This Act commences on 1 July.", 2)
FIRST = J1 = "3. This Act commences on 1 July."
J2 = "3. This Act commences on 2 July."
OTHER = "Quoted commencement\n3. This Act commences on 2 July.\nPayment instructions.\n"


def test_a_place_that_does_not_say_which_copy_it_was_is_asked_about_again():
    """V03, V19: kept in an earlier form, it cannot tell copies apart, and is never guessed."""
    for missing in ("twins", "others", "printed", "earlier"):
        place = place_of(built(SAME + SAME), SECOND)
        del place[missing]
        assert structure_edits._found_again(built(SAME), place) is None, missing


QUOTED = (
    "Quotation from the former Act.\nEffective date\n3. This Act commences on 2 July.\nOriginal schedule.\n"
    "The new law.\nEffective date\n3. This Act commences on 1 July.\nOriginal schedule.\nEnd of the Act."
)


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
        # F03: two copies beside the same lines on both sides. Both there: their order tells. One gone: nothing does.
        ([SAME + SAME], SECOND, ["New.", SAME + SAME], SECOND),
        ([SAME + SAME], SECOND, [SAME], None),
        ([SAME + SAME], SECOND, [SAME + SAME[:15] + SAME[48:]], None),
        ([SAME + SAME], SECOND, [SAME + SAME.replace("1 July", "2 July")], "3. This Act commences on 2 July."),
        # V03: the other copy corrected, or a line beside it; and a like line that stood there all along.
        ([SAME + SAME], SECOND, [SAME.replace("1 July", "2 July") + SAME], "3. This Act commences on 1 July."),
        ([SAME + SAME], SECOND, [SAME.replace("Original", "Amended") + SAME], SECOND),
        ([SAME + SAME], SECOND, ["Preamble notes.\n" + SAME + SAME], SECOND),
        ([OTHER + SAME], "3. This Act commences on 1 July.", [OTHER + SAME[:15] + SAME[48:]], None),
        ([OTHER + SAME], "3. This Act commences on 1 July.", [OTHER], None),
        ([OTHER + SAME], "3. This Act commences on 1 July.", ["New.", OTHER + SAME], "3. This Act commences on 1 July."),
        # A line corrected while a line beside it changed too: nothing is left to know it by (D07).
        (["2. Fees.\n3. It comences on notice.\n4. A."], "3. It", ["2. Fee.\n3. It commences on notice.\n4. A."], None),
        (["2. Fees.\n3. It comences on notice.\n4. A."], "3. It", ["2. Fees.\n3. It commences on notice.\n4. A."], "3. It"),
        # D07: the line gone, and one like it corrected or renumbered, or two that say nearly the same changed about.
        ([OTHER + SAME], FIRST, [OTHER.replace("2 July", "3 July")], None),
        ([OTHER + SAME], FIRST, [OTHER.replace("2 July", "1 July")], None),
        ([SAME + SAME], SECOND, [SAME.replace("1 July", "2 July")], None),
        ([SAME + SAME], FIRST, [SAME.replace("1 July", "2 July")], None),
        (["3. The fee is due.\n4. The fee is due."], "3. The", ["3. The fee is due."], None),
        (["4. Fees.\n4. Fees.", J2, J1 + "\nPayment instructions.\n" + J2], J2,
         ["4. Fees.\n4. Fees.", J1 + "\nPayment instructions.\n" + J2, J2], None),
        ([J2 + "\n" + J2 + "\n5. A."], J2, [J1 + "\n" + J2 + "\n" + J2 + "\n5. A."], J2),
        (["Effective date\n" + J2 + "\nPayment."], J2, ["Effective date\n" + J1 + "\n" + J2 + "\nPayment."], J2),
        (["Intro.\n" + J1 + "\nMiddle.\n" + J2 + "\nEnd."], J1, ["Intro.\n" + J2 + "\nMiddle.\n" + J1 + "\nEnd."], None),
        # E07: a former Act quoted, with the same lines round the old date as round the new.
        ([QUOTED], FIRST, [QUOTED.replace("1 July", "4 July").replace("2 July", "1 July")], None),
        ([QUOTED], FIRST, [QUOTED.split("The new law.")[0].replace("2 July", "3 July") + "The new law.\nEnd."], None),
        ([QUOTED], FIRST, [QUOTED.replace("2 July", "3 July")], FIRST),
        ([QUOTED], FIRST, ["New.", QUOTED], FIRST),
        # A place inside a line is found by the whole line.
        (["Intro.\nIt ends. 3. This Act runs.\n4. A."], "3. This", ["New.\nIt ends. 3. This Act runs.\n4. A."], "3. This"),
        (["Intro.\nIt ends. 3. This Act runs.\n4. A."], "3. This", ["Intro.\nIt lasts. 3. This Act runs.\n4. A."], None),
        # KR-H1-07: two copies, and the saved one corrected.
        (["2. A.\n3. It comences.\n4. B.\n3. It comences.\n5. C."], "3. It comences.\n5",
         ["2. A.\n3. It comences.\n4. B.\n3. It commences.\n5. C."], "3. It commences."),
    ],
)  # fmt: skip
def test_a_correction_is_offered_only_at_its_own_line(then, line, now, at):
    place, text = place_of(built(*then), line), built(*now)
    found = structure_edits._found_again(text, place)
    assert found == (None if at is None else start_of(text, at))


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


def test_a_receipt_would_not_be_the_same_with_anything_it_records_changed(world, monkeypatch):
    """KR-AP-03: three decisions have three numbers, so a receipt made from the number alone passed."""
    _, signer = reviewed(world, "2. Citation.")
    body = {
        "expected_revision": 0,
        "decision": "approved",
        "rights_basis": "s.3(b)",
        "materials": MATERIALS,
        "shown": shown(signer),
        "comparison": signer.get(DOCUMENT).json()["comparison"],
    }
    body |= signer.post(DOCUMENT + "/approval/preview", json=body).json()

    def receipt():
        answer = signer.post(DOCUMENT + "/approval", json=body)
        assert answer.is_success, answer.text
        return answer.json()["receipt"]["snapshot"]

    first, [row] = receipt(), world[0].approvals(ACT)
    assert receipt() == first  # the same decision, asked again
    free = {"id", "command_id", "created_at", "revision"}  # the revision is how it is found
    assert {"rights_basis", "materials", "content_sha256", "text_sha256", "note"} <= set(row) - free
    for name in set(row) - free:
        changed = [row | {name: "something else"}]
        monkeypatch.setattr(world[0], "approvals", lambda act_id, rows=changed: rows)
        assert receipt() != first, name
