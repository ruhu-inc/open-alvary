"""Reviewed pages to canonical text and legal structure (TXP-02, TXP-03)."""

import hashlib
import re

import pytest

from workbench import publication, serialize, structure


def para(text, kind="paragraph", **extra):
    return {"kind": kind, "text": text, **extra}


def head(text, **extra):
    return para(text, "heading", **extra)


def build(pages, rules=structure.NG_FEDERAL_ACT, language=None):
    pages = [{"page": n, "units": units} for n, units in enumerate(pages, start=1)]
    text = serialize.serialize(pages)
    return text, structure.derive(text, pages, rules, language)


def by_locator(result):
    return {node.locator: node for node in result.nodes}


def span(text, node):
    return text.text.encode()[node.start : node.end].decode()


def codes(*results):
    return [issue.code for result in results for issue in result.issues]


# --- serialization -----------------------------------------------------------------------------------


def test_leaves_numbers_notes_and_separators():
    text, _ = build(
        [
            [
                head("  EXAMPLE ACT, 2023 "),
                para("Notwithstanding  any law,\tthis applies.", marker="1.", notes=["Application"]),
                para("Café rules", marks=[{"type": "bold", "start": 0, "end": 4}], align="justify", level=1),
            ]
        ]
    )
    assert text.text == (
        "EXAMPLE ACT, 2023\n\nApplication\n\n1. Notwithstanding  any law,\tthis applies.\n\nCafé rules\n"
    )
    assert [leaf.role for leaf in text.leaves] == ["text", "note", "text", "text"]
    assert text.content_hash == hashlib.sha256(text.text.encode()).hexdigest()
    assert text.profile_id == "oa-text-1/workbench-units-1"


def test_formatting_alignment_and_level_are_not_in_the_bytes():
    plain, _ = build([[para("1. Words.")]])
    styled, _ = build([[para("1. Words.", marks=[{"type": "italic", "start": 3, "end": 8}], align="center")]])
    leveled, _ = build([[para("1. Words.", level=0)]])
    assert plain.content_hash == styled.content_hash == leveled.content_hash


def test_empty_units_are_left_out_and_reported():
    text, _ = build([[para("1. One."), head(""), para("   "), para("2. Two.")]])
    assert text.text == "1. One.\n\n2. Two.\n"
    assert codes(text) == ["empty_unit", "empty_unit"]
    assert not text.errors


def test_an_empty_document_has_no_bytes():
    text, _ = build([[head("")]])
    assert text.text == ""


def test_table_block_and_merged_cells():
    table = {
        "kind": "table",
        "caption": "Rates",
        "header_rows": 1,
        "rows": [["Band", "Rate", "stray"], ["A", "5%", ""]],
        "spans": [[0, 1, 1, 2]],
    }
    text, _ = build([[table]])
    assert text.text == "Rates\n\nBand\tRate\t\nA\t5%\t\n"
    # Its words would go missing, so it stops approval; saving such a table is refused (validate_units).
    assert [issue.code for issue in text.errors] == ["covered_cell_text"]


def test_a_marked_cell_is_an_empty_field_under_workbench_units_2():
    table = {"kind": "table", "caption": "", "header_rows": 1, "rows": [["Band", "Rate"], ["A", ""]]}
    plain, _ = build([[table]])
    marked, _ = build([[{**table, "cell_states": {"1,1": "illegible"}}]])
    # No placeholder in the bytes (OA-text-1): the mark goes with the leaf, and the profile says so.
    assert marked.text == plain.text == "Band\tRate\nA\t\n"
    assert (plain.profile_id, marked.profile_id) == (serialize.PROFILE_ID, "oa-text-1/workbench-units-2")
    assert marked.leaves[0].cell_states == {"1,1": "illegible"} and not plain.leaves[0].cell_states
    worded, _ = build([[{**table, "cell_states": {"1,0": "unsupported"}}]])
    assert worded.text == "Band\tRate\n\t\n"
    assert [(i.code, i.message) for i in worded.errors] == [
        (
            "cell_state_with_words",
            "Row 2, column 1 is marked unsupported but has words: clear the words or the mark",
        )
    ]


def test_reviewed_join_across_a_page_break():
    text, result = build(
        [
            [para("5. The Committee shall establish rules for", marker=None)],
            [para("applicants and banks.", continues_previous=True)],
        ]
    )
    assert text.text == "5. The Committee shall establish rules for applicants and banks.\n"
    leaf = text.leaves[0]
    assert (leaf.page, leaf.last_page, leaf.joined) == (1, 2, [(2, 0)])
    assert by_locator(result)["sec_5"].page_end == 2


def test_reviewed_join_across_page_with_capital_digit_or_accented_start():
    cap, _ = build(
        [
            [para("The sitting is chaired by the")],
            [para("Speaker of the Chamber of Deputies.", continues_previous=True)],
        ]
    )
    assert cap.text == "The sitting is chaired by the Speaker of the Chamber of Deputies.\n"
    assert cap.errors == []

    digit, _ = build(
        [
            [para("Conformément aux dispositions de l'article")],
            [para("18 de la présente loi organique.", continues_previous=True)],
        ]
    )
    assert digit.text == "Conformément aux dispositions de l'article 18 de la présente loi organique.\n"
    assert digit.errors == []

    accented, _ = build(
        [
            [para("Le candidat qui ne répond pas")],
            [para("à ces conditions est écarté.", continues_previous=True)],
        ]
    )
    assert accented.text == "Le candidat qui ne répond pas à ces conditions est écarté.\n"
    assert accented.errors == []


def test_dehyphenated_join_and_join_errors():
    text, _ = build(
        [[para("1. The licen-")], [para("see shall pay.", continues_previous=True, dehyphenate=True)]]
    )
    assert text.text == "1. The licensee shall pay.\n"
    bad, _ = build(
        [
            [para("1. Ends here.")],
            [para("no hyphen", continues_previous=True, dehyphenate=True)],
            [para("(2) numbered", marker="(2)", continues_previous=True)],
        ]
    )
    assert [issue.code for issue in bad.errors] == ["join", "join"]
    assert "no hyphen" in bad.text  # a refused join stays a separate leaf


def test_a_join_on_the_same_page_is_refused():
    text, _ = build([[para("1. One"), para("two", continues_previous=True)]])
    assert [issue.code for issue in text.errors] == ["join"]


def test_keep_hyphen_join_and_validation_errors():
    from workbench import content

    text, _ = build(
        [
            [para("Itegeko-")],
            [para("Nshinga rya Repubulika.", continues_previous=True, keep_hyphen=True)],
        ]
    )
    assert text.text == "Itegeko-Nshinga rya Repubulika.\n"
    assert text.errors == []

    # Without a hyphen on the previous page, keep_hyphen is a join error.
    no_hyphen, _ = build(
        [
            [para("Itegeko")],
            [para("Nshinga", continues_previous=True, keep_hyphen=True)],
        ]
    )
    assert [(i.code, i.message) for i in no_hyphen.errors] == [
        ("join", "Marked to keep a hyphen, but the previous page does not end in one")
    ]

    # Both dehyphenate and keep_hyphen together are refused by serializer and unit validator.
    both, _ = build(
        [
            [para("Itegeko-")],
            [para("Nshinga", continues_previous=True, dehyphenate=True, keep_hyphen=True)],
        ]
    )
    assert [i.code for i in both.errors] == ["join"]

    with pytest.raises(ValueError, match="both remove and keep"):
        content.validate_units([para("Nshinga", continues_previous=True, dehyphenate=True, keep_hyphen=True)])

    with pytest.raises(ValueError, match="keep_hyphen applies only"):
        content.validate_units([para("Nshinga", keep_hyphen=True)])

    valid = content.validate_units([para("Nshinga", continues_previous=True, keep_hyphen=True)])
    assert valid[0]["continues_previous"] is True and valid[0]["keep_hyphen"] is True
    assert "dehyphenate" not in valid[0]


# --- Nigerian federal Acts -----------------------------------------------------------------------------


ACT = [
    [
        head("EXAMPLE ACT, 2023"),
        head("EXPLANATORY MEMORANDUM"),
        para("This Act sets up a fund."),
    ],
    [
        head("EXAMPLE ACT, 2023"),
        para("Arrangement of Sections", align="center"),
        para("Section:"),
        para("PART I — PRELIMINARY"),
        para("Objectives", kind="list_item", marker="1."),
        para("Establishment", kind="list_item", marker="2."),
        para("Interpretation", kind="list_item", marker="3."),
        para("Citation", kind="list_item", marker="4."),
    ],
    [
        para("A Bill", align="center"),
        para("For"),
        para("An Act to establish the Fund; and for related matters."),
        para("ENACTED by the National Assembly of the Federal Republic of Nigeria —"),
        para("PART I — PRELIMINARY"),
        para("1. The objectives of this Act are to —", notes=["Objectives", "Cap. C23, LFN 2004"]),
        para("(a) provide a framework;", kind="list_item"),
        para("(h) do the eighth thing;", kind="list_item"),
        para("(i) do the ninth thing; and", kind="list_item"),
        para("(j) do the tenth thing.", kind="list_item"),
        para("2. (1) There is established a Fund.", notes=["Establishment"]),
        para("(2) The Fund shall —"),
        para("(a) hold money for", kind="list_item"),
        para("(i) students, and", kind="list_item"),
        para("(ii) schools;", kind="list_item"),
        para("(b) at level three", kind="list_item", level=3),
        para("and pay it out.", level=1),
        para("Provided that nothing here applies to banks."),
    ],
    [
        para("3. In this Act —", notes=["Interpretation"]),
        para("“Fund” means the Fund established by section 2;"),
        para("“zones” for the time being means —"),
        para("(a) North Central; and", kind="list_item"),
        para("(b) South West;", kind="list_item"),
        para("4. This Act may be cited as the Example Act, 2023.", notes=["Citation"]),
        head("SCHEDULES"),
        para("First Schedule      Section 2(1)", align="center"),
        head("PART I"),
        head("SUCCESSOR COMPANIES"),
        para("Transmission Company", kind="list_item", marker="1."),
        head("PART II"),
        head("PLANTS"),
        para("Calabar Power Station", kind="list_item", marker="1."),
        head("Second Schedule      Section 3"),
        head("SUPPLEMENTARY PROVISIONS"),
        head("Proceedings"),
        para("1. (1) The Council shall meet."),
        para("(2) The quorum is five."),
        head("Committees"),
        para("(3) The Council may appoint committees."),
    ],
    [
        para("I, CERTIFY, IN ACCORDANCE WITH SECTION 2 (1) OF THE ACTS AUTHENTICATION ACT."),
        {
            "kind": "table",
            "caption": "",
            "header_rows": 1,
            "rows": [["SHORT TITLE", "SUMMARY"], ["Example", "A fund"]],
        },
        para("I certify that this Bill has been carefully compared.", notes=["I ASSENT."]),
    ],
]


def test_front_matter_contents_and_preamble():
    text, result = build(ACT)
    nodes = by_locator(result)
    assert result.root.heading == "EXAMPLE ACT, 2023"
    assert nodes["notice_1"].heading == "EXPLANATORY MEMORANDUM"
    entries = [n for n in result.nodes if n.kind == "contents_entry"]
    assert [(n.label, n.target) for n in entries] == [
        ("PART I", "part_I"),
        ("1.", "sec_1"),
        ("2.", "sec_2"),
        ("3.", "sec_3"),
        ("4.", "sec_4"),
    ]
    assert span(text, nodes["preamble"]).startswith("A Bill\n\nFor\n\nAn Act to establish")
    assert span(text, nodes["preamble"]).endswith("Federal Republic of Nigeria —")
    assert nodes["sec_1"].parent is nodes["part_I"]


def test_sections_margin_notes_and_numbering():
    text, result = build(ACT)
    nodes = by_locator(result)
    section = nodes["sec_1"]
    assert (section.label, section.heading) == ("1.", "Objectives")
    assert span(text, section).startswith("Objectives\n\nCap. C23, LFN 2004\n\n1. The objectives")
    assert [n.locator for n in section.children] == [
        "sec_1__para_a",
        "sec_1__para_h",
        "sec_1__para_i",
        "sec_1__para_j",
    ]
    # (i) after (h) is a letter; under (a) of subsection (2) it is a roman sub-paragraph.
    assert nodes["sec_2__subsec_2__para_a__subpara_i"].kind == "subparagraph"
    assert nodes["sec_2__subsec_2__para_a__subpara_ii"].kind == "subparagraph"
    # "2. (1) …": the section starts at its number, the subsection at "(1)".
    assert span(text, nodes["sec_2__subsec_1"]).startswith("(1) There is established")
    assert span(text, nodes["sec_2"]).startswith("Establishment\n\n2. (1) There")
    # The reviewer's level decides: "(b)" at level 3 is a sub-paragraph.
    assert nodes["sec_2__subsec_2__para_a__subpara_b"].kind == "subparagraph"
    # Unnumbered words at level 1 close the paragraphs and belong to subsection (2); a proviso
    # without a level stays in the innermost provision.
    assert span(text, nodes["sec_2__subsec_2"]).endswith("Provided that nothing here applies to banks.")
    assert "and pay it out." not in span(text, nodes["sec_2__subsec_2__para_a"])


def test_definitions():
    _, result = build(ACT)
    nodes = by_locator(result)
    assert nodes["sec_3__def_fund"].label == "Fund"
    assert [n.locator for n in nodes["sec_3__def_zones"].children] == [
        "sec_3__def_zones__para_a",
        "sec_3__def_zones__para_b",
    ]


def test_schedules_parts_and_headings_inside_provisions():
    text, result = build(ACT)
    nodes = by_locator(result)
    assert nodes["sch_1"].label == "First Schedule"
    assert nodes["sch_1__part_I"].heading == "SUCCESSOR COMPANIES"
    assert "sch_1__part_I__para_1" in nodes and "sch_1__part_II__para_1" in nodes  # no collision
    assert nodes["sch_2"].heading == "SUPPLEMENTARY PROVISIONS"
    assert nodes["sch_2__para_1__subpara_3"].parent is nodes["sch_2__para_1"]
    assert "Committees" in span(text, nodes["sch_2__para_1"])


def test_certificates_after_the_schedules_are_notices():
    _, result = build(ACT)
    nodes = by_locator(result)
    assert nodes["notice_2"].parent is result.root
    assert nodes["notice_2__table_1"].kind == "table"
    assert nodes["notice_3"].page_start == 5
    assert not any(n.kind == "schedule" and n.page_start == 5 for n in result.nodes)


def with_table(page: int, at: int, table: dict, replace: bool = True) -> list[list[dict]]:
    pages = [list(units) for units in ACT]
    pages[page - 1][at : at + replace] = [table]
    return pages


CERTIFICATE = {
    "kind": "table",
    "caption": "",
    "header_rows": 1,
    "rows": [["SHORT TITLE", "SUMMARY"], ["Example", ""]],
}


def test_a_marked_cell_in_a_notice_table_is_a_warning_and_on_the_node():
    plain_text, plain = build(with_table(5, 1, CERTIFICATE))
    text, result = build(with_table(5, 1, {**CERTIFICATE, "cell_states": {"1,1": "unsupported"}}))
    table = by_locator(result)["notice_2__table_1"]
    assert table.cell_states == {"1,1": "unsupported"}
    warnings = [i for i in result.issues if i.level == "warning"]
    assert not result.errors and [i.code for i in warnings] == ["running_head", "cell_state"]
    assert warnings[1].message.startswith("Row 2, column 2 is marked unsupported, in a table that is not")
    # The same bytes, but the mark is structure: the approval binds it and it is a new version.
    assert text.text == plain_text.text and result.structure_hash != plain.structure_hash
    [canonical] = [n for n in result.canonical() if n["locator"] == "notice_2__table_1"]
    assert canonical["cell_states"] == {"1,1": "unsupported"}
    assert not any("cell_states" in n for n in plain.canonical())


def test_a_marked_cell_in_an_operative_table_blocks_approval():
    marked = {**CERTIFICATE, "cell_states": {"1,1": "illegible", "0,0": "illegible"}}
    _, result = build(with_table(4, 11, marked, replace=False))  # in the First Schedule's Part I
    [error] = result.errors
    assert error.code == "incomplete_table" and (error.page, error.unit) == (4, 11)
    assert error.message == (
        "Row 1, column 1 is marked illegible (and 1 more cell): an operative or schedule table must be "
        "complete before the text is approved"
    )
    table = next(n for n in result.nodes if n.kind == "table" and n.cell_states)
    assert table.parent.locator.startswith("sch_1__part_I")
    assert table.cell_states == {"0,0": "illegible", "1,1": "illegible"}


def test_a_marked_cell_without_a_table_node_blocks_approval():
    # rw-law-1 holds a table in the article it is printed in, so a mark has no node to be kept on.
    marked = {**CERTIFICATE, "cell_states": {"1,1": "illegible"}}
    _, result = build([[*RWANDA[0], marked]], structure.RW_LAW, "en")
    assert [i.code for i in result.errors] == ["incomplete_table"]
    assert not any(n.cell_states for n in result.nodes)


def test_every_leaf_held_once_and_spans_nest():
    text, result = build(ACT)
    raw = text.text.encode()
    held = sorted(i for node in result.nodes for i in node.leaves)
    assert held == list(range(len(text.leaves)))
    for node in result.nodes:
        raw[node.start : node.end].decode()
        if node.parent:
            assert node.parent.start <= node.start <= node.end <= node.parent.end
    assert codes(text, result) == ["running_head"]


COVER = [
    para("NCC NIGERIAN COMMUNICATIONS COMMISSION"),
    head("DETERMINATION OF USSD PRICING"),
    head("(AMENDED)"),
    head("Issued by"),
    head("On this 24th Day of July, 2020"),
]
OPENING = [
    head("DETERMINATION OF USSD PRICING"),
    para("1. A USSD session is 20 seconds.", "list_item"),
]


def test_a_cover_title_the_next_page_opens_with_is_not_a_running_head():
    """Pilot, 2026-12-09: an NCC determination's cover prints its title, and page 2 opens with it."""
    _, result = build([COVER, OPENING])
    assert "running_head" not in codes(result)
    # Back on a third page, the title is a running head again, on page 2 as on page 3.
    _, result = build([COVER, OPENING, [head("DETERMINATION OF USSD PRICING"), para("2. It costs N6.63.")]])
    assert [i.page for i in result.issues if i.code == "running_head"] == [2, 3]
    # A first page with a sentence on it is not a cover: its title on page 2 is still flagged.
    _, result = build([[*COVER, para("This determination sets the price.")], OPENING])
    assert [i.page for i in result.issues if i.code == "running_head"] == [2]


def test_a_part_heading_listed_in_the_contents_is_not_a_running_head():
    # The NDPA's PART headings repeat their contents lines; only a later copy at a page's top is one.
    pages = [
        [
            {"kind": "heading", "text": "EXAMPLE ACT, 2023"},
            {"kind": "heading", "text": "ARRANGEMENT OF SECTIONS"},
            {"kind": "heading", "text": "PART I — PRELIMINARY"},  # read as a heading, as in the NDPA
            {"kind": "list_item", "text": "1. Short title."},
            {"kind": "list_item", "text": "2. Application."},
        ],
        [
            {
                "kind": "paragraph",
                "text": "ENACTED by the National Assembly of the Federal Republic of Nigeria —",
            },
            {"kind": "heading", "text": "PART I — PRELIMINARY"},
            {"kind": "paragraph", "text": "1. This Act may be cited as the Example Act, 2023."},
        ],
        [
            {"kind": "heading", "text": "PART I — PRELIMINARY"},
            {"kind": "paragraph", "text": "2. It applies everywhere."},
        ],
    ]
    _, result = build(pages)
    running = [i for i in result.issues if i.code == "running_head"]
    assert [(i.page, i.message.split("”")[0]) for i in running] == [(3, "“PART I — PRELIMINARY")]
    assert "repeats the heading on page 2" in running[0].message


def test_structure_hash_follows_structure_not_formatting():
    _, base = build(ACT)
    restyled = [
        [{**unit, "align": "center"} if unit.get("kind") != "table" else unit for unit in page]
        for page in ACT
    ]
    _, styled = build(restyled)
    assert base.structure_hash == styled.structure_hash
    moved = [list(page) for page in ACT]
    moved[2][13] = para("(i) students, and", kind="list_item", level=2)
    _, releveled = build(moved)
    assert base.structure_hash != releveled.structure_hash


# The Gazette prints a section of several subsections as "1.—(1)", the dash straight after the period
# (ng-isa-2025: 225 of 358 sections were read into the section before them).
DASHED_ACT = [
    [
        head("ARRANGEMENT OF SECTIONS"),
        para("1. Establishment of the Commission.", kind="list_item"),
        para("2. Head office.", kind="list_item"),
        para("3. Functions of the Commission.", kind="list_item"),
        para("AN ACT TO ESTABLISH THE COMMISSION"),
        para("1.—(1) There is established the Commission.", notes=["Establishment of the Commission"]),
        para("(2) The Commission shall be a body corporate."),
        para("2. The head office of the Commission shall be in Abuja.", notes=["Head office"]),
        para("3.—(1) The Commission shall regulate the market.", notes=["Functions of the Commission"]),
        para("(2) The Commission shall also —"),
        para("(a) register exchanges; and", kind="list_item"),
        para("(b) keep a register.", kind="list_item"),
    ]
]


@pytest.mark.parametrize("in_marker", [False, True])
def test_sections_printed_with_a_dash_open_their_own_section(in_marker):
    pages = DASHED_ACT
    if in_marker:  # the number restored as the unit's marker: "1.—(1)" and the words
        pages = [
            [
                {**u, "marker": u["text"][:6], "text": u["text"][7:]}
                if u["text"][:2] in ("1.", "3.") and "—" in u["text"][:4]
                else u
                for u in page
            ]
            for page in DASHED_ACT
        ]
    text, result = build(pages)
    nodes = by_locator(result)
    assert {"sec_1", "sec_2", "sec_3"} <= set(nodes)
    assert nodes["sec_1"].kind == nodes["sec_3"].kind == "section"
    # Each subsection is its own section's, not a repeat under the section before it.
    assert span(text, nodes["sec_1__subsec_2"]).startswith("(2) The Commission shall be a body corporate")
    assert span(text, nodes["sec_3__subsec_1"]).startswith("(1) The Commission shall regulate")
    assert "sec_3__subsec_2__para_b" in nodes
    assert not [n for n in nodes if re.search(r"_\d+[A-Z]*_\d+(?:__|$)", n)]  # no "sec_1_2"
    # The contents list resolves: every entry has its provision.
    assert "contents_unmatched" not in codes(result)
    assert "repeated_locator" not in codes(result)
    assert not result.errors


def test_a_dash_after_any_section_number():
    for printed in ("12.—(1)", "12.–(1)", "12.-(1)", "12.- (1)", "60B.—(1)"):
        found = structure.SECTION.match(f"{printed} Words.")
        assert found and found.group(2) == "(1)", printed
    assert structure.SECTION.match("12.5 per cent") is None


def test_warnings_for_the_reviewer():
    _, result = build(
        [
            [
                head("Arrangement of Sections"),
                para("Objectives", kind="list_item", marker="1."),
                para("Missing", kind="list_item", marker="9."),
                para("A Bill"),
                para("1. First.", notes=["Objectives"]),
                para("(a) one;", kind="list_item"),
                para("(a) again;", kind="list_item"),
                para("223. Misplaced number.", marker="(1)"),
                para("3. Third."),
                para("2. Out of order."),
            ]
        ]
    )
    assert codes(result) == [
        "repeated_locator",
        "two_numbers",
        "section_order",
        "contents_unmatched",
    ]


# --- Rwandan laws ------------------------------------------------------------------------------------


RWANDA = [
    [
        head("TABLE OF CONTENTS"),
        para("Article One: Purpose of this Law"),
        head("TITLE ONE: GENERAL PROVISIONS"),
        head("CHAPTER ONE: PURPOSE AND DEFINITIONS"),
        head("Article One: Purpose of this Law"),
        para("This Law determines the organisation of the Fund."),
        head("Article 2: Definitions"),
        para("In this Law, the following terms mean:"),
        head("TITLE II: THE FUND"),
        head("CHAPTER ONE: ESTABLISHMENT"),
        head("Section One: Organs"),
        head("Article 3: Organs of the Fund"),
        para("The organs of the Fund are the Board and the Management."),
    ]
]


def test_rwandan_titles_chapters_divisions_and_articles():
    text, result = build(RWANDA, rules=structure.RW_LAW, language="en")
    nodes = by_locator(result)
    assert nodes["contents"].children == []
    assert span(text, nodes["contents"]) == "TABLE OF CONTENTS\n\nArticle One: Purpose of this Law"
    assert nodes["art_1"].parent is nodes["title_one__chap_one"]
    assert nodes["art_1"].heading == "Purpose of this Law"
    assert nodes["title_ii__chap_one"].kind == "chapter"  # chapters restart in each title
    assert nodes["title_ii__chap_one__dvs_one"].kind == "division"
    assert nodes["art_3"].parent is nodes["title_ii__chap_one__dvs_one"]
    assert span(text, nodes["art_2"]).endswith("the following terms mean:")
    assert not result.issues


# --- Contents that misread the text (the 2026-12-10 audit of every public text) ------------------------


def test_a_chapter_of_the_laws_of_the_federation_is_a_line_of_the_title():
    # Supreme Court Act: "CHAPTER 424" opened the body, so the arrangement of sections was read as sections and
    # the real sections 25-33 were published as sec_25_2 ….
    text, result = build(
        [
            [
                head("SUPREME COURT ACT"),
                para("CHAPTER 424"),
                para("LAWS OF THE FEDERATION OF NIGERIA 1990"),
                para("Arrangement of sections"),
                para("1. Short title.", kind="list_item"),
                para("2. Interpretation.", kind="list_item"),
                para("An Act to amend and consolidate the law relating to the Supreme Court."),
                para("1. This Act may be cited as the Supreme Court Act."),
                para("2. In this Act, unless the context otherwise requires, words have their meaning."),
            ]
        ]
    )
    nodes = by_locator(result)
    assert "chap_424" not in nodes
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2"]
    assert span(text, nodes["sec_1"]).startswith("1. This Act may be cited")
    assert [n.target for n in result.nodes if n.kind == "contents_entry"] == ["sec_1", "sec_2"]
    assert not codes(result)


def test_the_title_printed_again_after_the_contents_ends_them():
    # The Supreme Court Act's reading in the workbench prints "CHAPTER 424" and the Laws of the Federation line
    # again after its arrangement of sections: there the contents end, and section 1 is the body's.
    text, result = build(
        [
            [
                head("SUPREME COURT ACT"),
                head("Arrangement of sections"),
                para("1. Short title.", kind="list_item"),
                para("2. Interpretation.", kind="list_item"),
                head("SUPREME COURT ACT"),
                head("CHAPTER 424"),
                head("LAWS OF THE FEDERATION OF NIGERIA 1990"),
                para("An Act to amend and consolidate the law relating to the Supreme Court."),
                para("1. This Act may be cited as the Supreme Court Act."),
                para("2. In this Act, unless the context otherwise requires, words have their meaning."),
            ]
        ]
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2"]
    assert span(text, nodes["sec_1"]).startswith("1. This Act may be cited")
    assert "chap_424" not in nodes
    assert not codes(result)


def test_an_arrangement_of_sections_misspelt_as_printed():
    _, result = build(
        [
            [
                head("CUSTOMS AND EXCISE MANAGEMENT (AMENDMENT) ACT, 2003"),
                head("ARRANGMENT OF SECTIONS"),
                para("1. Amendment of Cap. 84.", kind="list_item"),
                para("2. Citation.", kind="list_item"),
                para("AN ACT TO AMEND THE CUSTOMS AND EXCISE MANAGEMENT ACT."),
                para("1. The Customs and Excise Management Act is amended as set out in this Act."),
                para("2. This Act may be cited as the Customs and Excise Management (Amendment) Act, 2003."),
            ]
        ]
    )
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2"]
    assert not codes(result)


AMENDING_LAW = [
    [
        head("EASTERN REGIONAL MARKETING BOARD (AMENDMENT) LAW, 1954"),
        para("BE IT ENACTED by the Legislature of the Eastern Region as follows:—"),
        para(
            "1. This Law may be cited as the Eastern Regional Marketing Board (Amendment) Law, 1954.",
            notes=["Citation."],
        ),
        para(
            "2. For section 1 of the Eastern Regional Marketing Board Law, 1954, there shall be substituted the "
            "following section:-",
            notes=["Section 1 of Law No. E.R. 5 of 1954 replaced."],
        ),
        para('"Citation and date of commencement.'),
        para(
            "1. This Law may be cited as the Eastern Regional Marketing Board Law, 1954, and shall be deemed to "
            'have come into operation on October the first, 1954."'
        ),
        para("3. Section 12 of the principal Law shall be repealed and replaced by the following :-"),
        para("12. (1) The Governor may appoint any person to be a Justice of the Peace."),
        para('(2) Every administrative officer shall ex-officio be a justice of the peace."'),
        para("4. The principal Law is amended by the deletion of section 50 thereof."),
        para("5. The functions of the Board are as follows:—"),
        para("(a) to buy produce; and", kind="list_item"),
        para("(b) to sell it.", kind="list_item"),
    ]
]


def test_a_section_an_amending_law_quotes_is_its_words_not_its_own_section():
    text, result = build(AMENDING_LAW)
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == [
        "sec_1",
        "sec_2",
        "sec_3",
        "sec_4",
        "sec_5",
    ]
    assert span(text, nodes["sec_2__quot_1"]).startswith('"Citation and date of commencement.')
    assert span(text, nodes["sec_2__quot_1"]).endswith('October the first, 1954."')
    # Quoted without an opening mark: to the closing one.
    assert span(text, nodes["sec_3__quot_1"]).startswith("12. (1) The Governor")
    assert "sec_12" not in nodes
    # A list after "as follows:—" is the provision's own paragraphs, never a quotation.
    assert {"sec_5__para_a", "sec_5__para_b"} <= set(nodes)
    assert not [n for n in result.nodes if n.locator.startswith("sec_5__quot")]
    assert not codes(result)


def test_a_quotation_with_no_closing_mark_ends_at_the_amending_laws_next_section():
    # Nigeria Security and Civil Defence Corps (Amendment) Act, 2007: the quoted subsections were never closed,
    # and its sections 2-4 were read into the quotation.
    text, result = build(
        [
            [
                para("AN ACT TO AMEND THE NIGERIA SECURITY AND CIVIL DEFENCE CORPS ACT."),
                para(
                    '1. Section 3 of the Principal Act is amended by substituting for a new subsections "3 (1) and (3)"-'
                ),
                para("(1) The Corps shall-"),
                para("(a) assist in the maintenance of peace and order;"),
                para("2. Section 4 is amended in sub-section (1) by deleting paragraph (b)."),
                para(
                    "3. This Act may be cited as the Nigeria Security and Civil Defence Corps (Amendment) Act, 2007."
                ),
            ]
        ]
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2", "sec_3"]
    assert span(text, nodes["sec_1__quot_1"]).endswith("(a) assist in the maintenance of peace and order;")


def test_a_quoted_schedule_keeps_its_own_numbering_to_its_closing_mark():
    # Customs and Excise Management (Amendment) Act, 2003: the substituted schedule's paragraph 3 is followed
    # by its paragraph "4.—(1)", which is also the number the Act's next section would have.
    text, result = build(
        [
            [
                head("CUSTOMS AND EXCISE MANAGEMENT (AMENDMENT) ACT, 2003"),
                para("AN ACT TO AMEND THE CUSTOMS AND EXCISE MANAGEMENT ACT."),
                para("1. The Principal Act is amended as set out in this Act."),
                para("2. Section 57 is amended."),
                para("3. Substitute for the First Schedule to the Principal Act a new First Schedule.—"),
                para("FIRST SCHEDULE"),
                para("1. The customs value of goods shall be the transaction value."),
                para('2. "Commercial level" means the step at which goods are sold.'),
                para("3. Where the value cannot be determined, it is the value of identical goods."),
                para(
                    "4.—(1) Where the customs value cannot be determined under paragraph 3, it is the deduced value."
                ),
                para('(2) This paragraph applies to every import."'),
                para("4. This Act may be cited as the Customs and Excise Management (Amendment) Act, 2003."),
            ]
        ]
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2", "sec_3", "sec_4"]
    assert span(text, nodes["sec_3__quot_1"]).endswith('This paragraph applies to every import."')
    assert span(text, nodes["sec_4"]).startswith("4. This Act may be cited")
    assert not codes(result)


def test_a_rwandan_contents_set_as_headings_is_still_the_contents():
    # rw-law-037-2026: its three contents lines were set as headings, read as its articles, and the articles
    # published as art_1_2 ….
    text, result = build(
        [
            [
                head("LAW Nº 037/2026 OF 02/09/2026 APPROVING THE RATIFICATION OF THE GRANT AGREEMENT"),
                head("TABLE OF CONTENTS"),
                head("Article One: Approval for ratification"),
                head("Article 2: Language provision"),
                head("Article 3: Entry into force"),
                para("LAW Nº 037/2026 OF 02/09/2026 APPROVING THE RATIFICATION OF THE GRANT AGREEMENT"),
                para("ADOPTS:"),
                head("Article One: Approval for ratification"),
                para("The Grant Agreement is approved for ratification."),
                head("Article 2: Language provision"),
                para("This Law was drafted in English."),
                head("Article 3: Entry into force"),
                para("This Law comes into force on the date of its publication."),
            ]
        ],
        rules=structure.RW_LAW,
        language="en",
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "article"] == ["art_1", "art_2", "art_3"]
    assert span(text, nodes["art_1"]).startswith("Article One: Approval for ratification\n\nThe Grant")
    assert "Article 3: Entry into force" in span(text, nodes["contents"])
    assert not codes(result)


def test_an_agreement_annexed_to_a_ratification_law_numbers_its_own_articles():
    # rw-law-076-2024: the loan agreement's articles were published as the law's art_1_2 ….
    _, result = build(
        [
            [
                head("Article One: Approval for ratification"),
                para("The Loan Agreement is approved for ratification."),
                head("Article 2: Entry into force"),
                para("This Law comes into force on the date of its publication."),
                para("LOAN AGREEMENT"),
                para("The parties hereby agree as follows:"),
                head("Article 1"),
                para("GENERAL CONDITIONS; DEFINITIONS"),
                head("Article 2"),
                para("THE LOAN"),
            ]
        ],
        rules=structure.RW_LAW,
        language="en",
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "article"] == [
        "art_1",
        "art_2",
        "annex_1__art_1",
        "annex_1__art_2",
    ]
    assert nodes["annex_1"].kind == "annex" and nodes["annex_1"].heading == "LOAN AGREEMENT"
    assert not codes(result)


def test_an_article_number_alone_on_a_line_opens_the_article():
    # Organic Law 1/1985 prints "ART. 2." over each article's words; its reading left them as paragraphs, so
    # 41 of its 42 articles were missing.
    _, result = build(
        [
            [
                head("CHAPITRE I : DISPOSITIONS GENERALES."),
                head("ARTICLE PREMIER."),
                para("La présente loi organise l'Education Nationale."),
                para("ART. 2."),
                para("L'Education Nationale a pour but de contribuer à développer le sens moral."),
                para("Selon l'article 2, elle comprend l'Education formelle."),
            ]
        ],
        rules=structure.RW_LAW,
        language="fr",
    )
    assert [n.locator for n in result.nodes if n.kind == "article"] == ["art_1", "art_2"]
    assert not codes(result)


def test_a_contents_line_printed_over_two_lines_is_not_an_article():
    _, result = build(
        [
            [
                head("TABLE OF CONTENTS"),
                para("Article 8: Support staff"),
                para("Article 9:"),
                para("Administration of the Commercial Courts"),
                head("Article 8: Support staff"),
                para("The Courts have support staff."),
                head("Article 9: Administration of the Commercial Courts"),
                para("The President administers them."),
            ]
        ],
        rules=structure.RW_LAW,
        language="en",
    )
    assert [n.locator for n in result.nodes if n.kind == "article"] == ["art_8", "art_9"]
    assert not codes(result)


def test_contents_the_text_does_not_match_block_approval():
    listed = [para(f"{n}. Heading {n}.", kind="list_item") for n in range(1, 11)]
    body = [para(f"{n}. Words of section {n}.") for n in range(1, 8)]
    # A number in a column of its own, as a table's row prints it, is none these rules read.
    body += [para(f"{n}\t(1) Words of a section whose number is printed in a column.") for n in range(8, 11)]
    _, result = build([[head("ARRANGEMENT OF SECTIONS"), *listed, para("AN ACT TO PROVIDE"), *body]])
    assert [i.code for i in result.errors] == ["contents_mostly_unmatched"]
    assert result.errors[0].message.startswith("3 of the 10 contents entries have no provision")
    # Two of ten is left to the reviewer, as a warning each.
    body = [para(f"{n}. Words of section {n}.") for n in range(1, 9)]
    _, result = build([[head("ARRANGEMENT OF SECTIONS"), *listed, para("AN ACT TO PROVIDE"), *body]])
    assert not result.errors
    assert codes(result).count("contents_unmatched") == 2


def test_a_section_numbered_twice_is_the_first_warning():
    _, result = build(
        [
            [
                para("AN ACT TO PROVIDE"),
                para("1. First."),
                para("2. Second."),
                para("3. Third."),
                para("3. In this Act -"),
            ]
        ]
    )
    assert not result.errors
    repeated = [i for i in result.issues if i.code == "repeated_provision"]
    assert [i.level for i in repeated] == ["warning"]
    assert "sec_3 is numbered again (published as sec_3_2)" in repeated[0].message
    # Numbers that restart in a schedule are the schedule's own.
    _, result = build(
        [
            [
                para("AN ACT TO PROVIDE"),
                para("1. First."),
                para("2. Second."),
                head("FIRST SCHEDULE"),
                para("1. One."),
            ]
        ]
    )
    assert not result.errors


def test_rules_not_calibrated_keep_warnings_and_read_no_quotations():
    # Ghana's 1,275 readings, 2026-12-10: the guard would have blocked 604, and quotations swallowed the rest of
    # a decimal-numbered guideline. Both stay with the rules they were calibrated on until Ghana's are studied.
    _, result = build(
        [[para("AN ACT TO PROVIDE"), para("1. First."), para("2. Second."), para("2. Second again.")]],
        rules=structure.GH_ACT,
    )
    assert not result.errors and "repeated_locator" in codes(result)
    _, result = build(
        [
            [
                para("AN ACT TO PROVIDE"),
                para("1. Section 3 is amended by substituting the following section:-"),
                para("3. The Board may make rules."),
                para("2. This Act may be cited as the Example Act."),
            ]
        ],
        rules=structure.GH_ACT,
    )
    assert not [n for n in result.nodes if n.kind == "quotation"]


def test_rules_follow_the_jurisdiction_and_type():
    assert structure.rules_for({"id": "rw-law-2024-1", "type": "law"}) == structure.RW_LAW
    assert structure.rules_for({"id": "rw-po-2024-1", "type": "presidential_order"}) == structure.RW_LAW
    assert structure.rules_for({"id": "ng-electricity-act-2023", "type": "act"}) == structure.NG_FEDERAL_ACT


class _Details:
    """A store that answers latest_details with one record."""

    def __init__(self, record):
        self.record = record

    def latest_details(self, key):
        return self.record


def test_the_kind_a_reviewer_confirms_chooses_the_structure_rules():
    """Findings 2026-11-16, item 27: a document filed under a type with no rules is built by the rules of
    the kind its confirmed details name, and one reclassified by the rules of its new kind; a draft or no
    record leaves the collection's type in charge. A confirmed kind with no rules has none (S7.1): it is
    never read by the rules of the kind it was filed as."""
    filed = {"id": "ng-x-1", "jurisdiction": "ng", "type": "other"}
    assert structure.rules_for(filed) is None

    def given(document, kind, status="confirmed"):
        record = {"status": status, "details": {"identity.type": kind}}
        return publication.as_confirmed(document, _Details(record))

    assert structure.rules_key(given(filed, "act")) == ("ng", "act")
    assert structure.rules_for(given(filed, "act"))
    assert structure.rules_key(given(filed, "statutory_instrument")) == ("ng", "instrument")
    assert structure.rules_key(given(filed, "regulations")) == ("ng", "regulation")
    assert structure.rules_key(given(filed, "by_law")) == ("ng", "bye_laws")
    assert given(filed, "act", status="draft") is filed
    assert publication.as_confirmed(filed, _Details(None)) is filed
    act = {"id": "ng-act-1", "jurisdiction": "ng", "type": "act"}
    assert structure.rules_key(given(act, "order")) == ("ng", "order")
    bill = given(act, "bill")  # no rules for bills, and an Act's are not a bill's
    assert structure.rules_key(bill) == ("ng", "bill") and structure.rules_for(bill) is None
    built = publication.build(bill, [{"page": 1, "units": [{"kind": "paragraph", "text": "1. Title."}]}])
    [error] = built.errors
    assert error.code == structure.NO_RULES
    assert error.message.startswith("No rules for this confirmed type: bill in ng.")
    rwanda = {"id": "rw-x-1", "jurisdiction": "rw", "type": "law"}
    assert structure.rules_key(given(rwanda, "regulations")) == ("rw", "regulations")  # its own name


def test_section_numbers_printed_without_their_period():
    # The Investments and Securities Act, 2007 prints every section so ("1 (1) …", "2 The …", "38 (1). No …"), and the
    # Nigeria Tax Act, 2025, the Constitution and the Child's Rights Act a few ("148—(1) …", "102 A House …"). A figure
    # opening a line of words is no section: "2007 ACT NO. 29" before the body, "25 per cent", a table's "4\tHead".
    text, result = build(
        [
            [
                head("THE INVESTMENTS AND SECURITIES ACT, 2007"),
                head("Arrangement of sections"),
                para("1. Establishment of the Commission.", kind="list_item"),
                para("2. Head office.", kind="list_item"),
                para("3. Composition of the Board.", kind="list_item"),
                para("4. Duties of the Board.", kind="list_item"),
                head("2007 ACT NO. 29"),
                para("An Act to Repeal the Investments and Securities Act 1999."),
                para("ENACTED by the National Assembly of the Federal Republic of Nigeria-"),
                head("PART I: ESTABLISHMENT OF THE COMMISSION"),
                para("1 (1) There is established a body known as the Securities and Exchange Commission."),
                para("(2) The Commission shall be a body corporate with perpetual succession."),
                para("2 The Commission shall have its head office in the Federal Capital Territory."),
                para("25 per cent of its funds shall be kept in a reserve."),
                para("3—(1) There shall be for the Commission a Board which shall consist of-"),
                para("(a) a part-time Chairman;", kind="list_item"),
                para("4 (1). The Board shall be responsible for the administration of the Commission."),
                para("12 The Board may make rules."),
            ]
        ]
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2", "sec_3", "sec_4"]
    assert "sec_1__subsec_1" in nodes and "sec_1__subsec_2" in nodes
    assert "sec_3__subsec_1__para_a" in nodes and "sec_4__subsec_1" in nodes
    assert span(text, nodes["sec_2"]).endswith("kept in a reserve.")  # no section 25
    assert span(text, nodes["sec_4"]).endswith("may make rules.")  # 12 is too far after 4 to be the next
    assert not [i for i in result.issues if i.code.startswith("contents")]


def test_a_bare_number_is_no_section_in_other_families():
    # Calibrated on Nigeria's federal Acts only: a colonial law's "2 The …" stays words.
    _, result = build(
        [
            [
                para("1. This Ordinance may be cited as the Roads Ordinance."),
                para("2 The Governor may make rules."),
            ]
        ],
        rules=structure.NG_COLONIAL,
    )
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1"]


def test_we_the_people_opens_the_constitutions_preamble():
    # The Constitution's contents end at its preamble, "We the People …", whose enacting words close its next
    # paragraph: CHAPTER I after it is the body's, not a line of the contents.
    _, result = build(
        [
            [
                head("CONSTITUTION OF THE FEDERAL REPUBLIC OF NIGERIA"),
                head("ARRANGEMENT OF SECTIONS"),
                head("CHAPTER I"),
                head("GENERAL PROVISIONS"),
                para("1. Supremacy of constitution.", kind="list_item"),
                para("2. The Federal Republic of Nigeria.", kind="list_item"),
                para("We the People of the Federal Republic of Nigeria :"),
                para(
                    "HAVING firmly and solemnly resolved : TO LIVE in unity and harmony : DO HEREBY MAKE, ENACT AND "
                    "GIVE TO OURSELVES the following Constitution :"
                ),
                head("CHAPTER I"),
                head("GENERAL PROVISIONS"),
                para("1. This Constitution is supreme."),
                para("2. Nigeria is one indivisible and indissoluble sovereign State."),
            ]
        ]
    )
    nodes = by_locator(result)
    assert {"preamble", "chap_I", "sec_1", "sec_2"} <= set(nodes)
    assert nodes["sec_1"].start > nodes["chap_I"].start > nodes["preamble"].start
    assert not [i for i in result.issues if i.code.startswith("contents")]


def test_an_indented_next_section_is_read_within_the_last_with_a_warning():
    # The reviewer's level decides (an amending law prints a quoted section indented), but a listed next section
    # set at level 1 by mistake is named, so that its indent can be removed (the Child's Rights Act's 122 and 153).
    _, result = build(
        [
            [
                head("Arrangement of sections"),
                para("121. Fostering.", kind="list_item"),
                para("122. Disqualification.", kind="list_item"),
                para("An Act to provide for the rights of the child."),
                para("121. A child may be fostered."),
                para("122.—(1) A person shall not foster a child privately if disqualified.", level=1),
            ]
        ]
    )
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_121"]
    indented = [i for i in result.issues if i.code == "section_indented"]
    assert [i.level for i in indented] == ["warning"]
    assert "section 121:" in indented[0].message
