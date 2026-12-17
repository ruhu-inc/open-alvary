"""Structure rules for Tanzania's regulations (tz-instrument-1), calibrated on 15 texts on 2026-12-16.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text."""

from test_structure_families import spans_nest
from test_text_publication import build, by_locator, codes, head, para, span

from workbench import structure


def item(text, **extra):
    return para(text, "list_item", **extra)


def kinds(result, kind):
    return [node for node in result.nodes if node.kind == kind]


# The Gazette's supplement, the powers above the arrangement and over the body, margin notes left in the words,
# sections lost between, the schedule, and the place, date and signer.
COVER = [
    para("Supplement No. 7 3rd June, 2032"),
    head("SUBSIDIARY LEGISLATION"),
    head("THE ZORBEL ACT"),
    para("(CAP. 999)"),
    head("REGULATIONS"),
    para("(Made under section 29)"),
    head("THE ZORBEL REGULATIONS, 2032"),
]
LIST = [
    head("PART I"),
    head("PRELIMINARY PROVISIONS"),
    item("1. Citation."),
    item("2. Interpretation."),
    head("PART II"),
    head("RECORDS"),
    item("8. Keeping records."),
    head("SCHEDULE"),
]
BODY = [
    para("GN No. 777(Contd)"),
    para("(Made under section 29)"),
    head("THE ZORBEL REGULATIONS, 2032"),
    head("PART I"),
    head("PRELIMINARY PROVISIONS"),
    para("Citation 1. These Regulations may be cited as the Zorbel Regulations, 2032."),
    para("Interpretation 2. In these Regulations, “zorbel” means a quibble."),
    head("PART II"),
    head("RECORDS"),
    para("Keeping records 8.-(1) An operator shall keep records of every zorbel."),
    item("(2) The records are kept for ten years."),
    head("SCHEDULE"),
    para("(Made under regulation 8)"),
    para("Form of record"),
    para("Dodoma, 2nd June, 2032 QUILLON MARPLE, Minister for Zorbels"),
]


def check(result):
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_8"]
    assert [n.target for n in kinds(result, "contents_entry")] == [
        "part_I",
        "sec_1",
        "sec_2",
        "part_II",
        "sec_8",
        "sch_1",
    ]
    assert [n.page_start for n in kinds(result, "preamble")] == [2]
    assert nodes["sec_8"].parent.locator == "part_II" and nodes["sec_8"].heading == "Keeping records"
    assert nodes["sec_8__subsec_2"].label == "(2)"
    assert len(kinds(result, "schedule")) == 1 and len(kinds(result, "notice")) == 1
    assert not {i.code for i in result.issues if i.level == "error"}
    return nodes


def test_the_powers_printed_twice_leave_the_arrangement_before_the_body():
    text, result = build(
        [[*COVER, head("ARRANGEMENT OF REGULATIONS"), *LIST], BODY], rules=structure.TZ_INSTRUMENT
    )
    nodes = check(result)
    assert span(text, nodes["notice_1"]).startswith("Dodoma, 2nd June")
    assert "margin_note_in_words" in codes(result)  # a reviewer moves each note beside its regulation
    spans_nest(text, result)


def test_an_arrangement_with_no_heading_is_still_the_contents():
    _, result = build([[*COVER, para("Regulation Title"), *LIST], BODY], rules=structure.TZ_INSTRUMENT)
    check(result)


def test_an_amendments_margin_notes_carry_numbers_of_their_own():
    _, result = build(
        [
            [
                *COVER,
                para(
                    "Citation GN. No. 777 of 2030 1. These Regulations may be cited as the Zorbel Regulations, 2032."
                ),
                para(
                    "Amendment of regulation 10 2. The principal Regulations are amended in regulation 10, by-"
                ),
                item("(a) deleting the word “zorbel”; and"),
                item("(b) deleting paragraph (c)."),
                para("Amendment of regulation 15 4. Regulation 15 is revoked."),
            ]
        ],
        rules=structure.TZ_INSTRUMENT,
    )
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_4"]
    assert nodes["sec_2"].heading == "Amendment of regulation 10"
    assert nodes["sec_2__para_b"].parent.locator == "sec_2"


def test_regulations_with_no_regulation_found_are_an_error():
    _, result = build([[*COVER, para("These words have no number.")]], rules=structure.TZ_INSTRUMENT)
    assert "provisions_missing" in codes(result)
