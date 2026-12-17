"""Structure rules for South Africa's notices and its Constitution (za-instrument-1, za-constitution-1), calibrated on
531 notices and the Constitution's two English copies on 2026-12-16.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text."""

import pytest
from test_structure_families import spans_nest
from test_text_publication import build, by_locator, head, para

from workbench import structure

MINISTER = (
    "I, Ada Zorbel, Minister of Quibbles, acting under section 7 of the Quibbles Act, 2032 (Act No. 12 of 2032), hereby "
    "make the regulations in the Schedule."
)
FRONT = [
    head("DEPARTMENT OF QUIBBLES"),
    para("NO. R. 4133 1 December 2032"),
    head("QUIBBLES ACT, 2032"),
    head("REGULATIONS RELATING TO ZORBELS"),
]


def item(text, **extra):
    return para(text, "list_item", **extra)


def table(*rows):
    return {"kind": "table", "rows": [list(row) for row in rows]}


def kinds(result, kind):
    return [node for node in result.nodes if node.kind == kind]


def codes(result, level):
    return sorted(issue.code for issue in result.issues if issue.level == level)


def read(*pages, kind="regulation", language="en"):
    text, result = build(list(pages), structure.RULES[("za", kind)], language)
    spans_nest(text, result)  # every line held once, whatever the shape
    return result


def test_notices_and_the_constitution_have_their_rules():
    assert structure.RULES[("za", "regulation")] == structure.RULES[("za", "rules")] == "za-instrument-1"
    assert structure.RULES[("za", "constitution")] == "za-constitution-1"


def test_a_notice_with_its_schedule_of_regulations_and_an_annexure():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("ADA ZORBEL MINISTER OF QUIBBLES"),
            head("SCHEDULE"),
            head("Definitions"),
            para("1. In these Regulations, “zorbel” means a keeper of quibbles."),
            head("Duties of zorbels"),
            para("2. (1) A zorbel must—"),
            item("(a) keep every quibble; and"),
            item("(b) list every quibble."),
            item("(2) The list is kept for five years."),
        ],
        [head("ANNEXURE A"), head("FORM OF THE LIST"), table(["Quibble", "Date"])],
    )
    locators = by_locator(result)
    assert locators["sec_1"].heading == "Definitions"
    assert "sec_2__subsec_1__para_b" in locators and "sec_2__subsec_2" in locators
    assert locators["sch_A"].heading == "FORM OF THE LIST"
    assert [node.kind for node in result.nodes].count(
        "schedule"
    ) == 1  # the SCHEDULE is the body, no schedule
    assert codes(result, "error") == codes(result, "warning") == []


def test_the_cover_notices_own_numbers_are_front_matter():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            para("1. Interested persons may send comments to the Department within thirty days."),
            para("2. Comments received late are not considered."),
            head("SCHEDULE"),
            head("Definitions"),
            para("1. In these Regulations, a word has the meaning the Act gives it."),
            head("Short title"),
            para("2. These Regulations are called the Zorbel Regulations, 2032."),
        ]
    )
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_2"]
    assert codes(result, "warning") == []


def test_an_index_before_the_regulations_is_the_contents():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("SCHEDULE"),
            head("CLASSIFICATION OF REGULATIONS"),
            head("CHAPTER I"),
            head("ZORBELS"),
            item("1. Definitions"),
            item("2. Duties of zorbels"),
            head("CHAPTER II"),
            head("QUIBBLES"),
            item("3. Lists"),
            head("CHAPTER I"),
            head("ZORBELS"),
            head("Definitions"),
            para("1. In these Regulations, a word has the meaning the Act gives it."),
            head("Duties of zorbels"),
            para("2. A zorbel keeps every quibble."),
            head("CHAPTER II"),
            head("QUIBBLES"),
            head("Lists"),
            para("3. A list names every quibble."),
        ]
    )
    assert [node.locator for node in kinds(result, "chapter")] == ["chap_I", "chap_II"]
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert codes(result, "warning") == []


def test_an_amending_notice_quotes_the_regulations_it_replaces():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("SCHEDULE"),
            head("Amendment of regulation 4 of the Regulations"),
            para("1. Regulation 4 of the Regulations is hereby amended by the substitution for subregulation (1) of the "
                 "following subregulation:"),
            para("“4. (1) A zorbel keeps three quibbles.”."),
            head("Substitution of regulation 9"),
            para("2. The following regulation is hereby substituted for regulation 9 of the Regulations:"),
            head("“Lists of quibbles"),
            para("9. (1) A list names every quibble."),
            item("(2) It is kept for five years.”."),
            head("Short title"),
            para("3. These Regulations are called the Zorbel Amendment Regulations, 2032."),
        ]
    )  # fmt: skip
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert [node.locator for node in kinds(result, "quotation")] == ["sec_1__quot_1", "sec_2__quot_1"]
    assert codes(result, "warning") == []


def test_the_next_amendments_heading_ends_a_quotation_whose_mark_was_lost():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            para("1. The following regulation is hereby inserted after regulation 8 of the Regulations:"),
            para("“8A. A zorbel keeps three quibbles."),
            item("(2) It lists them."),
            head("Amendment of regulation 9 of the Regulations"),
            para("2. Regulation 9 of the Regulations is hereby repealed."),
        ]
    )
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_2"]


@pytest.mark.parametrize(
    "words",
    [
        "2. The panel must consider, in addition to regulation 3, the following:",
        "2. A notice must contain the following information:",
        "2. A person designated under the Zorbels Act, 1997, as amended, may enforce the following laws:",
    ],
)
def test_words_that_introduce_a_list_quote_nothing(words):
    result = read(
        [
            *FRONT,
            para(MINISTER),
            para("1. These Regulations apply to every zorbel."),
            para(words),
            item("(a) the quibbles; and"),
            item("(b) the lists."),
            para("3. These Regulations are called the Zorbel Regulations, 2032."),
        ]
    )
    assert kinds(result, "quotation") == []
    assert "sec_2__para_b" in by_locator(result)


def test_a_councils_agreement_numbers_its_clauses():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("CLAUSE 1 - SCOPE OF APPLICATION"),
            item("(1) This Agreement binds every zorbel."),
            head("CLAUSE 2 - PERIOD OF OPERATION"),
            para("It ends on 30 June 2035."),
        ]
    )
    assert [(node.locator, node.heading) for node in kinds(result, "section")] == [
        ("sec_1", "SCOPE OF APPLICATION"),
        ("sec_2", "PERIOD OF OPERATION"),
    ]


def test_numbers_printed_without_full_stops_open_sections_after_contents_without_numbers():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("Table of Contents"),
            item("Definitions"),
            item("Purpose of the Regulations"),
            head("1 Definitions"),
            para("In these Regulations, a word has the meaning the Act gives it."),
            head("2 Purpose of the Regulations"),
            para("These Regulations protect quibbles."),
        ]
    )
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_2"]


def test_numbers_under_their_headings_are_regulations_though_the_forms_number_theirs_in_headings():
    result = read(
        [
            *FRONT,
            para(MINISTER),
            head("Definitions"),
            item("1. In these Regulations, a word has the meaning the Act gives it."),
            head("Records"),
            para("3.(1) A record lists every quibble."),
            para("(2) It is kept for five years."),
            head("Fees"),
            item("5. A zorbel pays the fee the Minister sets."),
            head("Forms"),
            item("6. A form is completed in ink."),
            head("Schedule 1"),
            head("FORMS"),
            head("1. Particulars of the zorbel"),
            head("2. Particulars of the quibble"),
            head("3. Declaration"),
            head("4. Signature"),
        ]
    )
    assert [node.locator for node in kinds(result, "section")] == ["sec_1", "sec_3", "sec_5", "sec_6"]
    assert "sec_3__subsec_2" in by_locator(result)


def test_a_tariff_notice_is_one_document():
    result = read(
        [
            head("ZORBEL REVENUE SERVICE"),
            para("NO. R. 7579 12 June 2032"),
            para("In terms of section 57 of the Quibbles Act, 1964, Part 3 of Schedule No. 2 to the said Act is hereby "
                 "amended to the extent set out in the Schedule hereto."),
            table(["Item", "Description"], ["260.03", "Quibbles"]),
        ]
    )  # fmt: skip
    assert kinds(result, "section") == [] and len(kinds(result, "table")) == 1
    assert codes(result, "error") == codes(result, "warning") == []


@pytest.mark.parametrize("kind", ["regulation", "constitution"])
def test_an_edition_in_another_language_is_refused(kind):
    text, result = build(
        [[head("BYLAE"), para("1. In hierdie Regulasies …")]], structure.RULES[("za", kind)], "af"
    )
    assert codes(result, "error") == ["no_structure_rules"]


def test_the_constitution_with_its_preamble_chapters_and_lettered_schedules():
    result = read(
        [
            head("CONSTITUTION OF THE REPUBLIC OF ZORBELIA"),
            head("ACT"),
            para("To introduce a new Constitution for the Republic of Zorbelia."),
            head("CONTENTS"),
            table(["Chapter 1", "Founding Provisions"]),
        ],
        [
            head("PREAMBLE"),
            para("We, the people of Zorbelia, adopt this Constitution."),
            head("CHAPTER 1"),
            head("FOUNDING PROVISIONS"),
            para("1. Republic of Zorbelia.—Zorbelia is one sovereign state founded on—"),
            item("(a) dignity; and"),
            item("(b) the rule of law."),
            para("2. Supremacy of Constitution.—This Constitution is the supreme law."),
            head("SCHEDULE 1"),
            head("NATIONAL FLAG"),
            para("The flag is blue."),
            head("SCHEDULE 1A"),
            head("AREAS OF PROVINCES"),
            para("Each province keeps its area."),
            head("SCHEDULE 6"),
            head("TRANSITIONAL ARRANGEMENTS"),
            para("1. Old laws continue."),
            head("ANNEXURE A"),
            head("AMENDMENTS TO THE PREVIOUS CONSTITUTION"),
            para("1. The replacement of item 1."),
        ],
        kind="constitution",
    )
    locators = by_locator(result)
    assert locators["preamble"].kind == "preamble" and "preamble_2" not in locators
    assert locators["chap_1"].heading == "FOUNDING PROVISIONS"
    assert "sec_1__para_b" in locators and "sec_2" in locators
    assert [node.locator for node in kinds(result, "schedule")] == ["sch_1", "sch_1A", "sch_6", "sch_A"]
    assert codes(result, "error") == codes(result, "warning") == []


def test_a_constitution_without_provisions_cannot_be_approved():
    result = read(
        [head("CONSTITUTION OF ZORBELIA"), para("A booklet about the Constitution.")], kind="constitution"
    )
    assert "provisions_missing" in codes(result, "error")


# --- za-act-1: contents and quoted sections ------------------------------------------------------------


def act(*pages):
    return read(*pages, kind="act")


LONG_TITLE = [
    head("ACT"),
    para("To regulate the keeping of quibbles; and to provide for matters connected therewith."),
]
WORDS = "1. In this Act, unless the context indicates otherwise, “zorbel” means a keeper of quibbles."


@pytest.mark.parametrize(
    "name", ["ARRANGEMENT OF ACT", "CONTENT OF ACT", "TABLE OF CONTENTS", "INDEX", "CONTENTS"]
)
def test_an_acts_contents_go_by_several_names(name):
    result = act(
        [
            *LONG_TITLE,
            head(name),
            item("1. Definitions"),
            item("2. Duties of zorbels"),
            item("3. Short title"),
            head("SCHEDULE 1"),
            item("1. Definitions"),
            item("2. Transitional zorbels"),
            head("Definitions"),
            para(WORDS),
            head("Duties of zorbels"),
            para("2. A zorbel must keep every quibble."),
            head("Short title"),
            para("3. This Act is called the Quibbles Act, 2032."),
        ]
    )
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert by_locator(result)["sec_1"].heading == "Definitions"
    assert not kinds(result, "schedule")  # the one the contents list, with its own "1.", is an entry


def test_every_chapter_listed_may_have_its_own_part_1():
    contents = [head("CHAPTER 1"), head("Part 1"), item("1. Definitions"), head("CHAPTER 2"), head("Part 1")]
    result = act(
        [*LONG_TITLE, head("TABLE OF CONTENTS"), *contents, item("2. Duties of zorbels")],
        [
            head("CHAPTER 1"),
            head("Part 1"),
            para(WORDS),
            head("CHAPTER 2"),
            head("Part 1"),
            para("2. A zorbel must keep every quibble."),
        ],
    )
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2"]
    assert [n.locator for n in kinds(result, "chapter")] == ["chap_1", "chap_2"]


def test_a_consolidated_act_prints_a_sections_number_in_its_heading():
    result = act(
        [
            *LONG_TITLE,
            head("CHAPTER I"),
            head("1. Purpose of this Act"),
            para("The purpose of this Act is to advance the keeping of quibbles."),
            head("2. Duties of zorbels"),
            para("(1) A zorbel must keep every quibble."),
            para("(2) The list is kept for five years."),
        ]
    )
    locators = by_locator(result)
    assert locators["sec_1"].heading == "Purpose of this Act"
    assert "sec_2__subsec_2" in locators


def test_an_amending_act_quotes_the_sections_it_inserts():
    result = act(
        [
            *LONG_TITLE,
            head("Insertion of sections 4A and 4B in Act 12 of 2032"),
            para("1. The following sections are hereby inserted in the Quibbles Act, 2032, after section 4:"),
            head("“Register of zorbels"),
            para("4A. (1) The Minister must keep a register of zorbels."),
            para("4B. A zorbel may inspect the register.”."),
            head("Amendment of section 7 of Act 12 of 2032"),
            para("2. Section 7 of the Quibbles Act, 2032, is hereby amended—"),
            item("(a) by the substitution for subsection (1) of the following subsection: “(1) A zorbel may"),
            para("keep seven quibbles"),  # its closing mark was lost
            item("(b) by the deletion of subsection (2)."),
            head("Short title"),
            para("3. This Act is called the Quibbles Amendment Act, 2033."),
        ]
    )
    locators = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]  # no sec_4A
    assert len(kinds(result, "quotation")) == 2 and "sec_2__para_b" in locators


def test_the_acts_own_next_section_ends_a_quotation_whose_mark_was_lost():
    result = act(
        [
            *LONG_TITLE,
            para("1. The following section is hereby substituted for section 3 of the principal Act:"),
            para("“3. A zorbel must keep every quibble."),
            para("3. Section 4 of the principal Act is hereby repealed."),  # its section 2 was not read
            para("4. This Act shall be called the Quibbles Amendment Act, 2033."),
        ]
    )
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_3", "sec_4"]
