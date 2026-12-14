"""Structure rules for Uganda's Acts and constitutional amendments (ug-act-1), calibrated on the 426 texts of these
kinds in collections-2026-12-12-new_ug on 2026-12-14.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text. The comments name the shape each
excerpt takes."""

from test_structure_families import spans_nest
from test_text_publication import build, by_locator, codes, head, para, span

from workbench import structure


def item(text, **extra):
    return para(text, "list_item", **extra)


def kinds(result, kind):
    return [node for node in result.nodes if node.kind == kind]


# A revised edition's Act: its chapter in the revised laws above its title, the arrangement of sections, then
# the sections with their margin notes.
REVISED = [
    [
        head("CHAPTER 350"),
        head("THE QUIBBLE ROADS ACT."),
        head("Arrangement of Sections."),
        item("1. Interpretation."),
        item("2. Application for a quibble road."),
        item("3. Fees."),
        head("CHAPTER 350"),
        head("THE QUIBBLE ROADS ACT."),
        para("An Act to provide for quibble roads to private land."),
        head("1. Interpretation."),
        para("In this Act, “road” means a quibble road."),
        head("2. Application for a quibble road."),
        para("(1) An owner may apply to the zorbel for a quibble road."),
        para("(2) The application shall be in writing."),
        head("3. Fees."),
        para("The zorbel may charge fees."),
    ],
]


def test_a_revised_editions_chapter_above_the_title_is_a_line_of_the_title_never_a_chapter():
    text, result = build(REVISED, rules=structure.UG_ACT)
    nodes = by_locator(result)
    assert not kinds(result, "chapter")
    assert [n.target for n in kinds(result, "contents_entry")] == ["sec_1", "sec_2", "sec_3"]
    assert {"sec_1", "sec_2", "sec_3", "sec_2__subsec_1", "sec_2__subsec_2"} <= set(nodes)
    assert span(text, nodes["preamble"]).startswith("An Act to provide")
    assert "contents_unmatched" not in codes(result)
    spans_nest(text, result)


def test_under_the_nigerian_rules_the_same_chapter_line_is_not_read_as_the_title():
    # Defaults unchanged: only "LAWS OF THE FEDERATION" after a chapter line makes it the title's.
    _, result = build(REVISED, rules=structure.NG_FEDERAL_ACT)
    assert kinds(result, "chapter")


# A new Act as the Uganda Gazette's supplement prints it: the Parliamentary Library's stamp on the cover, the
# President's assent, a contents entry long enough to read as a section's words, no long title before the first
# section, a schedule headed by the section that serves it, and the printer's certificate at the end.
NEW_ACT = [
    [
        para("PARLIAMENTARY LIBRARY P. O. BOX 7178, KAMPALA ★ 03 OCT 2026 ★ ACC. No:........ CALL No"),
        head("THE ZORBEL FUND ACT, 2026."),
    ],
    [
        para("FOR GOD AND MY COUNTRY THE REPUBLIC OF UGANDA I SIGNIFY my assent to the bill. President Date of assent: 25/9/2026"),
    ],
    [
        head("THE ZORBEL FUND ACT, 2026."),
        head("ARRANGEMENT OF SECTIONS."),
        item("1. Short title."),
        item("2. Tenure of office of members of the board of the zorbel fund, their removal, their resignation and the filling of any vacancy among them, as the board decides at its first meeting."),
        item("3. Fees."),
        head("Schedule"),
        item("Schedule—Currency point."),
        item("1. (1) This Act may be cited as the Zorbel Fund Act, 2026."),
        item("(2) It comes into force on publication."),
        item("2. A member holds office for three years."),
        item("3. The board may charge fees set out in the Schedule."),
    ],
    [
        para("Schedule. s. 3."),
        para("Currency point"),
        para("A currency point is equivalent to twenty thousand shillings."),
        para("This printed impression has been carefully compared by me with the bill which was passed by Parliament."),
    ],
]  # fmt: skip


def test_a_new_acts_cover_assent_contents_schedule_and_certificate():
    text, result = build(NEW_ACT, rules=structure.UG_ACT)
    nodes = by_locator(result)
    notices = [span(text, node) for node in kinds(result, "notice")]
    assert any(n.startswith("PARLIAMENTARY LIBRARY") for n in notices)
    assert any("I SIGNIFY my assent" in n for n in notices)
    assert any(n.startswith("This printed impression") for n in notices)
    # The long entry stays in the contents; "1. (1) This Act may be cited …" ends them.
    targets = [n.target for n in kinds(result, "contents_entry")]
    assert [t for t in targets if t.startswith("sec_")] == ["sec_1", "sec_2", "sec_3"]
    assert targets[-1] == "sch_1"
    assert span(text, nodes["sec_1__subsec_1"]).startswith("(1) This Act may be cited")
    # "Schedule. s. 3.", a plain paragraph, opens the schedule.
    assert span(text, nodes["sch_1"]).startswith("Schedule. s. 3.")
    assert "Currency point" in span(text, nodes["sch_1"])
    assert "contents_unmatched" not in codes(result)
    spans_nest(text, result)


def test_under_the_nigerian_rules_the_long_entry_ends_the_contents():
    # Defaults unchanged: a numbered contents line of over 150 characters is read as the section's words.
    _, result = build(NEW_ACT, rules=structure.NG_FEDERAL_ACT)
    assert [n.target for n in kinds(result, "contents_entry")] == ["sec_1"]


# An amending Act of one section, which prints no number: its heading under the long title, then the words it
# substitutes, a section of the amended Act quoted.
LONE = [
    [
        head("THE QUIBBLE (AMENDMENT) ACT, 2026."),
        para("An Act to amend the Quibble Act to change the zorbel court."),
        para("BE IT ENACTED by Parliament as follows:"),
        head("Amendment of Quibble Act, Cap. 13"),
        para("The Quibble Act is amended by substituting for section 9 the following—"),
        para("“9. Zorbel court."),
        para("The zorbel court shall hear quibble appeals.”"),
        para("This printed impression has been carefully compared by me with the bill which was passed by Parliament."),
    ],
]  # fmt: skip


def test_an_amending_act_of_one_unnumbered_section_is_that_section():
    text, result = build(LONE, rules=structure.UG_ACT)
    nodes = by_locator(result)
    assert nodes["sec_1"].heading == "Amendment of Quibble Act, Cap. 13"
    assert "The zorbel court shall hear" in span(text, nodes["sec_1"])
    assert [n.locator for n in kinds(result, "section")] == ["sec_1"]
    assert "provisions_missing" not in codes(result)


def test_under_the_nigerian_rules_an_act_without_sections_has_none_and_no_error():
    _, result = build(LONE, rules=structure.NG_FEDERAL_ACT)
    assert not kinds(result, "section")
    assert "provisions_missing" not in codes(result)


def test_a_text_that_prints_sections_and_has_none_read_is_an_error():
    # The page that printed the sections was lost: only the cover and the assent are read.
    _, result = build(NEW_ACT[:2], rules=structure.UG_ACT)
    assert "provisions_missing" in codes(result)
    assert next(i for i in result.issues if i.code == "provisions_missing").level == "error"


def test_a_text_in_another_language_is_refused_whole():
    text, result = build(REVISED, rules=structure.UG_ACT, language="sw")
    assert codes(result) == [structure.NO_RULES]
    assert not kinds(result, "section")
    for language in ("en", None):
        _, result = build(REVISED, rules=structure.UG_ACT, language=language)
        assert structure.NO_RULES not in codes(result)


def test_ugandas_acts_and_constitutional_amendments_have_these_rules_and_are_guarded():
    assert structure.RULES[("ug", "act")] == structure.UG_ACT
    assert structure.RULES[("ug", "constitutional_amendment")] == structure.UG_ACT
    assert structure.UG_ACT in structure.GUARDED
