"""Structure rules for Nigeria's Constitution and decrees (ng-constitution-1, ng-decree-1), tried on the two official
printings of the Constitution and on one decree on 2026-12-29.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text."""

import pytest
from test_structure_families import spans_nest
from test_text_publication import build, by_locator, codes, head, para, span

from workbench import publication, structure, structure_changes

CONSTITUTION = [
    [
        head("CONSTITUTION"),
        head("OF THE FEDERAL REPUBLIC OF ZORBELIA"),
        para("AN ACT TO PROMULGATE THE CONSTITUTION OF THE FEDERAL REPUBLIC OF ZORBELIA 1999 ;"),
        para("1. Promulgation of the Constitution."),
        para("(1) There shall be for Zorbelia a Constitution as set out in the Schedule."),
        head("SCHEDULE"),
        head("ARRANGEMENT OF SECTIONS"),
        head("CHAPTER I"),
        head("Part I—The Republic"),
        para("1. Supremacy."),
        para("2. The Republic."),
        head("CHAPTER II"),
        head("Part I—Assembly"),
        para("3. The Assembly."),
        para("4. Quibbles."),
        head("SCHEDULES"),
        para("First Schedule— Part I—Zorvilles."),
    ],
    [
        para(
            "We the People of the Federal Republic of Zorbelia : HAVING resolved, hereby give ourselves this :"
        ),
        head("CHAPTER I"),
        head("GENERAL PROVISIONS"),
        head("PART I"),
        head("THE REPUBLIC"),
        para("1.—(1) This Constitution is supreme."),
        para("(2) Zorbelia shall not be governed otherwise."),
        para("2.—(1) Zorbelia is one."),
        para("First Schedule."),
        para("(2) It has the Zorvilles named in the First Schedule."),
        head("CHAPTER II"),
        head("THE LEGISLATURE"),
        head("Part I"),
        head("ASSEMBLY"),
        para("3. There shall be an Assembly."),
        para("1. Cap. 377 LZN."),
        para("Quibbles 4.—(1) The Assembly settles quibbles."),
        para("(2) It sits daily."),
        head("SCHEDULES"),
        head("FIRST SCHEDULE—Section 2"),
        head("PART I"),
        head("ZORVILLES"),
        para("Fifth Schedule. Every Zorville has a mayor."),
        head("SECOND SCHEDULE"),
        para("Section 4"),
        head("OATHS"),
        para("I do solemnly swear."),
    ],
    [
        para("Extraordinary"),
        head("CONSTITUTION OF THE FEDERAL REPUBLIC OF ZORBELIA (FIRST ALTERATION) ACT, 2010"),
        para("1. Section 3 is altered."),
    ],
]


def constitution(pages=CONSTITUTION):
    return build(pages, rules=structure.RULES[("ng", "constitution")])


def test_the_constitutions_sections_are_its_own():
    text, result = constitution()
    spans_nest(text, result)
    nodes = by_locator(result)
    assert [node.label for node in result.nodes if node.kind == "section"] == ["1.", "2.", "3.", "4."]
    assert span(text, nodes["sec_1"]).startswith("1.—(1) This Constitution is supreme.")
    assert (
        nodes["notice_1"].kind == "notice"
    )  # the promulgating Act, whose section 1 is not cited as section 1
    assert "There shall be for Zorbelia" in span(text, nodes["notice_1"])
    assert nodes["preamble"].kind == "preamble"
    assert nodes["chap_II"].heading == "THE LEGISLATURE"


def test_parts_restart_in_each_chapter_and_part_may_be_in_small_letters():
    _, result = constitution()
    nodes = by_locator(result)
    assert nodes["chap_I__part_I"].heading == "THE REPUBLIC"
    assert nodes["chap_II__part_I"].heading == "ASSEMBLY"
    assert nodes["sec_3"].parent is nodes["chap_II__part_I"]


def test_a_schedule_named_beside_a_section_opens_no_schedule():
    text, result = constitution()
    nodes = by_locator(result)
    assert [node.locator for node in result.nodes if node.kind == "schedule"] == ["sch_1", "sch_2"]
    assert "First Schedule." in span(text, nodes["sec_2"]) and "sec_2__subsec_2" in nodes
    assert "Every Zorville has a mayor" in span(text, nodes["sch_1__part_I"])
    assert nodes["sch_2"].heading == "OATHS"  # not "Section 4", the section it serves


def test_a_margin_citation_is_not_a_second_section():
    text, result = constitution()
    assert "sec_1_2" not in by_locator(result)
    assert "Cap. 377 LZN." in span(text, by_locator(result)["sec_3"])
    issue = next(i for i in result.issues if i.code == "number_not_read")
    assert issue.level == "warning" and "is it a margin note?" in issue.message


def test_a_section_after_a_misread_number_is_still_a_section():
    page = [
        *CONSTITUTION[1][:9],
        para("30. A misread number."),
        *CONSTITUTION[1][10:14],
        para("3. There is one."),
    ]
    _, result = constitution([[*page, para("4. There are quibbles.")]])
    assert {"sec_3", "sec_4"} <= set(by_locator(result))


@pytest.mark.parametrize("numbers", [[1, 3, 3, 4], [1, 2, 2, 4], [1, 2, 3, 3, 5]])
def test_a_section_whose_neighbour_was_misread_as_its_number_stays_a_section(numbers):
    """F18: one digit misread folded the real section into the one before it."""
    clauses = [
        para(f"{n}. Real clause {letter} must apply.") for n, letter in zip(numbers, "ABCDE", strict=False)
    ]
    text, result = constitution(
        [[para("We the people of the Federal Republic of Zorbelia."), head("CHAPTER I"), *clauses]]
    )
    sections = [span(text, node) for node in result.nodes if node.kind == "section"]
    assert len(sections) == len(numbers) and all(words.count("clause") == 1 for words in sections)
    assert {"repeated_locator", "sections_missing"} <= set(codes(result))


@pytest.mark.parametrize("numbers,opened", [([1, 2, 3, 2, 5], 5), ([1, 2, 3, 4, 2, 6], 6)])
def test_a_section_read_with_a_lower_number_is_not_a_margin_note(numbers, opened):
    """V09."""
    clauses = [
        para(f"{n}. Real clause {letter} must apply.") for n, letter in zip(numbers, "ABCDEF", strict=False)
    ]
    start = [para("We the people of the Federal Republic of Zorbelia."), head("CHAPTER I")]
    _, result = constitution([[*start, *clauses]])
    assert sum(node.kind == "section" for node in result.nodes) == opened
    assert "number_not_read" not in codes(result)


def test_a_sentence_that_closes_a_section_is_not_the_next_ones_title():
    """KU-ST-01."""
    page = [*CONSTITUTION[1][:9], para("It is final."), para("5. There are Zorvilles.")]
    text, result = constitution([CONSTITUTION[0], page])
    nodes = by_locator(result)
    assert nodes["sec_5"].heading == "" and "It is final." in span(text, nodes["sec_2"])
    page[-2] = para("Zorvilles.")  # a title, which the arrangement does not have
    _, result = constitution([CONSTITUTION[0], page])
    assert by_locator(result)["sec_5"].heading == "Zorvilles." and "title_assumed" in codes(result)


@pytest.mark.parametrize("listed,words", [
    ("Money bills : how passed.", "1.—(1) This is supreme. Money bills: how passed."),
    ("Existing offices, courts and authorities.", "1.—(1) This is supreme Existing offices , courts and authorities ."),
])  # fmt: skip
def test_a_title_run_in_is_named_however_its_stops_were_read(listed, words):
    """V08."""
    contents = [para(f"2. {listed}") if u["text"].startswith("2. The Rep") else u for u in CONSTITUTION[0]]
    page = [para(words) if "supreme" in u["text"] else u for u in CONSTITUTION[1]]
    page = [u for u in page if not u["text"].startswith("(2) Zorbelia shall")]
    _, result = constitution([contents, page])
    assert codes(result).count("title_run_on") == 1


def test_a_title_printed_over_a_section_is_that_sections():
    """F17: "Social Objectives." closed section 16, and section 17 had no heading."""
    pages = [
        CONSTITUTION[0],
        [
            *CONSTITUTION[1][:7],
            para("The Republic."),  # as the arrangement has it
            para("2.—(1) Zorbelia is one."),
            para("(2) It is whole. The republic."),
            head("CHAPTER II"),
            para("The Assembly."),
            para("3. There shall be an Assembly."),
            para("Quarrels."),  # not what the arrangement calls section 4
            para("4. The Assembly settles quibbles."),
            para("Zorvilles and mayors."),  # the arrangement has no section 5
            para("5. There are Zorvilles."),
            para("as the case may be."),
            para("6. There are mayors."),
        ],
    ]
    text, result = constitution(pages)
    spans_nest(text, result)
    nodes = by_locator(result)
    headings = {n: nodes[f"sec_{n}"].heading for n in range(1, 7)}
    assert headings == {
        1: "",
        2: "The Republic.",
        3: "The Assembly.",
        4: "",
        5: "Zorvilles and mayors.",
        6: "",
    }
    assert span(text, nodes["sec_2"]).startswith("The Republic.\n") and "Quarrels." in span(
        text, nodes["sec_3"]
    )
    assert span(text, nodes["sec_5"]).rstrip().endswith("as the case may be.")


def test_a_title_run_into_the_words_before_it_is_named():
    page = [
        u if "supreme" not in u["text"] else para("1.—(1) This is supreme. The Republic.")
        for u in CONSTITUTION[1]
    ]
    page = [u for u in page if not u["text"].startswith("(2) Zorbelia shall")]
    _, result = constitution([CONSTITUTION[0], page])
    [issue] = [i for i in result.issues if i.code == "title_run_on"]
    assert "“The Republic” is the title of section 2" in issue.message
    assert "title_run_on" not in codes(constitution()[1])


def test_a_margin_note_before_the_number_is_the_sections_heading():
    _, result = constitution()
    assert by_locator(result)["sec_4"].heading == "Quibbles"
    assert "margin_note_in_words" in codes(result)


def test_an_alteration_act_printed_after_the_schedules_is_held_apart_with_a_warning():
    text, result = constitution()
    last = next(node for node in reversed(result.nodes) if node.kind == "notice")
    assert "Section 3 is altered." in span(text, last)
    assert codes(result).count("appended_instrument") == 1


def test_a_missing_section_is_named():
    pages = [CONSTITUTION[0], [unit for unit in CONSTITUTION[1] if not unit["text"].startswith("3. There")]]
    _, result = constitution(pages)
    issue = next(i for i in result.issues if i.code == "sections_missing")
    assert issue.message.startswith("Section 3 is not found before section 4")


def test_a_missing_section_opened_by_a_correction_is_missing_no_more():
    joined = [
        {**unit, "text": f"{unit['text']} 3. There shall be an Assembly."}
        if "named in the" in unit["text"]
        else unit
        for unit in CONSTITUTION[1]
        if not unit["text"].startswith("3. There")
    ]
    serialized, result = constitution([CONSTITUTION[0], joined])
    text = publication.Text(serialized, result, list(result.issues))
    assert "sections_missing" in [i.code for i in text.issues]
    structure_changes.refresh(text)
    assert "sections_missing" in [i.code for i in text.issues]  # still missing: still said
    words = b"3. There shall be an Assembly."
    structure_changes.start_provision(text, serialized.text.encode().rindex(words))
    structure_changes.refresh(text)
    assert "sections_missing" not in [i.code for i in text.issues]


def test_a_constitution_without_its_sections_cannot_be_approved():
    _, result = constitution([[head("CONSTITUTION"), para("A booklet about it.")]])
    assert ("error", "provisions_missing") in [(i.level, i.code) for i in result.issues]


DECREE = [
    [
        head("Arrangement of Sections"),
        head("Part I"),
        head("Zorbels"),
        para("1. Establishment."),
        para("2. Fees."),
        para("3. Citation."),
        head("Zorbel Commission Decree"),
        para("10th January, 1997 The Federal Military Government hereby decrees as follows:-"),
        head("Part I"),
        head("Zorbels"),
        para("1. (1) There is hereby established a Zorbel Commission."),
        para("(2) The Commission may sue and be sued."),
        para("Part I of this section applies."),
        para("2. The Commission may charge fees."),
        para("3. This Decree may be cited as the Zorbel Commission Decree."),
    ]
]


def test_a_decrees_enacting_words_end_its_arrangement():
    text, result = build(DECREE, rules=structure.RULES[("ng", "decree")])
    spans_nest(text, result)
    nodes = by_locator(result)
    assert {"part_I", "sec_1", "sec_1__subsec_2", "sec_2", "sec_3"} <= set(nodes)
    assert nodes["sec_1"].parent is nodes["part_I"] and nodes["part_I"].heading == "Zorbels"
    assert nodes["preamble"].kind == "preamble"
    assert [node.kind for node in result.nodes].count(
        "part"
    ) == 1  # "Part I of this section applies." is words
    assert codes(result) == []


def test_the_act_rules_lose_a_decrees_first_section():
    """Why decrees have rules of their own; ng-federal-act-1 itself may not change (its approvals stand)."""
    _, result = build(DECREE, rules=structure.NG_FEDERAL_ACT)
    assert "sec_1" not in by_locator(result)


class Details:
    def __init__(self, kind):
        self.record = {"status": "confirmed", "details": {"identity.type": kind}}

    def latest_details(self, _work):
        return self.record


@pytest.mark.parametrize(
    "jurisdiction, kind, rules",
    [
        ("ng", "constitution", "ng-constitution-1"),
        ("ng", "decree", "ng-decree-1"),
        ("ng", "constitutional_amendment", "ng-federal-act-1"),
        ("gh", "constitution", None),
        ("ke", "constitution", None),
    ],
)
def test_the_type_a_reviewer_confirms_picks_the_rules(jurisdiction, kind, rules):
    """Ghana's and Kenya's constitutions have none until they are tried on a real one."""
    filed = {"id": "x", "document_type": "act", "jurisdiction": jurisdiction, "language": "en"}
    assert structure.rules_for(publication.as_confirmed(filed, Details(kind))) == rules
