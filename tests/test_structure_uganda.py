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


# A revised edition's Act from its volume: the volume's running head over its first page, parts in mixed case, a
# section whose heading the reading put after its first words, the sections a schedule serves under the schedules
# heading, a schedule continued over a page, and the cross references and history after the last section.
VOLUME = [
    [
        para("7. The Zorbel Act, Cap. 412."),
        head("THE ZORBEL ACT."),
        para("Arrangement of Sections."),
        item("Part I: Preliminary."),
        item("1. Interpretation."),
        item("Part II: The Board."),
        item("2. The board."),
        item("3. Fees."),
        head("THE ZORBEL ACT."),
        para("An Act to provide for zorbels."),
        head("Part I: Preliminary."),
        head("1. Interpretation."),
        para("In this Act, “zorbel” means a quibble."),
        head("Part II: The Board."),
        para("2. (a) the chairperson;"),
        para("(b) two other members."),
        head("2. The board."),
        head("3. Fees."),
        para("Part II of the Schedule sets the fees."),
        para("History: Act 9/1970; S.I. 12/1971."),
        para("Cross References"),
        para("2. Quibble Act, Cap. 9."),
        head("SCHEDULES"),
        para("Section 3"),
        head("SCHEDULE 1"),
        item("1. Application fee."),
    ],
    [
        para("SCHEDULE—continued"),
        item("2. Licence fee."),
    ],
]


def test_a_revised_edition_from_its_volume():
    text, result = build(VOLUME, rules=structure.UG_ACT)
    nodes = by_locator(result)
    # The volume's running head is a notice, not section 7; the contents are read.
    assert span(text, nodes["notice_1"]).startswith("7. The Zorbel Act")
    assert [n.target for n in kinds(result, "contents_entry")] == [
        "part_I",
        "sec_1",
        "part_II",
        "sec_2",
        "sec_3",
    ]
    assert "contents_unmatched" not in codes(result)
    # "Part II: The Board." is a part; "Part II of the Schedule sets …" is words of section 3.
    assert [n.locator for n in kinds(result, "part")] == ["part_I", "part_II"]
    assert "Part II of the Schedule" in span(text, nodes["sec_3"])
    # "2. The board." after "2. (a) …" is section 2's heading, printed late, not section 2 again.
    assert nodes["sec_2"].heading == "The board."
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    # The history and cross references are notices after the text; "2. Quibble Act" is no section. The schedule
    # after them is the Act's own, its section line held with the schedules heading, and continued over a page.
    notices = [span(text, node) for node in kinds(result, "notice")]
    assert any(n.startswith("History: Act 9/1970") for n in notices)
    assert any(n.startswith("Cross References") and "Quibble Act" in n for n in notices)
    assert [n.locator for n in kinds(result, "schedule")] == ["sch_1"]
    assert "Licence fee" in span(text, nodes["sch_1"])
    assert {"repeated_locator", "outside_schedule"}.isdisjoint(codes(result))
    spans_nest(text, result)


def test_under_the_nigerian_rules_the_volume_reads_as_before():
    # Defaults unchanged: "7. …" opens section 7, mixed-case parts are words, the continued schedule is another.
    _, result = build(VOLUME, rules=structure.NG_FEDERAL_ACT)
    nodes = by_locator(result)
    assert "sec_7" in nodes
    assert not kinds(result, "part")
    assert "repeated_locator" in codes(result)


# An amending Act whose quotations open on the line that introduces them: one closed on that line (straight
# marks), one left open over the lines after it, and one whose closing mark the reading lost before the next.
INLINE = [
    [
        head("THE QUIBBLE (AMENDMENT) ACT, 2026."),
        para("An Act to amend the Quibble Act."),
        head("1. Amendment of section 2 of principal Act"),
        para(
            'Section 2 is amended by inserting in the right order the following— "zorbel" means a quibble;".'
        ),
        head("2. Amendment of section 9 of principal Act"),
        para(
            "Section 9 is amended by inserting immediately after subsection (2) the following— “(3) A zorbel"
        ),
        para("4. shall be kept in a register;"),
        para("(4) The register is public.”"),
        head("3. Amendment of section 11 of principal Act"),
        para("Section 11 is amended—"),
        para("(a) by inserting after paragraph (b) the following— “(c) a quibble court; and"),
        para("(d) a zorbel tribunal;"),
        para("(b) by inserting after paragraph (f) the following— “(g) any other body.”"),
        head("4. Commencement"),
        para("This Act comes into force on publication."),
    ],
]


def test_quotations_that_open_on_the_introducing_line():
    text, result = build(INLINE, rules=structure.UG_ACT)
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3", "sec_4"]
    # Closed on its own line: nothing after it is quoted.
    assert not [n for n in kinds(result, "quotation") if n.locator.startswith("sec_1")]
    # Left open: the lines after it are quoted, "4. shall be kept …" no section 4.
    assert span(text, nodes["sec_2__quot_1"]).startswith("4. shall be kept")
    assert "The register is public" in span(text, nodes["sec_2__quot_1"])
    # The closing mark lost: the next amending line ends the quotation and is the provision's own.
    assert "(d) a zorbel tribunal" in span(text, nodes["sec_3__para_a__quot_1"])
    assert "(b) by inserting" not in span(text, nodes["sec_3__para_a__quot_1"])
    assert "repeated_locator" not in codes(result)
    spans_nest(text, result)


def test_under_the_nigerian_rules_a_quotation_opens_only_after_its_introducing_line():
    _, result = build(INLINE, rules=structure.NG_FEDERAL_ACT)
    assert not kinds(result, "quotation")


def test_the_sections_a_schedule_serves_under_the_schedules_heading_are_not_outside_any_schedule():
    pages = [
        [
            head("THE ZORBEL ACT, 2026."),
            para("An Act to provide for zorbels."),
            head("1. Fees."),
            para("The fees are in the First Schedule."),
            head("SCHEDULES"),
            para("ss. 1, 4(2)"),
            head("FIRST SCHEDULE"),
            item("1. Application fee."),
        ]
    ]
    text, result = build(pages, rules=structure.UG_ACT)
    assert "outside_schedule" not in codes(result)
    assert span(text, by_locator(result)["sch_1"]).startswith("FIRST SCHEDULE")
    _, result = build(pages, rules=structure.NG_FEDERAL_ACT)
    assert "outside_schedule" in codes(result)


# --- Uganda's statutory instruments, regulations and rules (ug-instrument-1), calibrated on the 154 texts of
# these kinds in collections-2026-12-12-new_ug on 2026-12-14 ---------------------------------------------------

# An instrument as the Statutory Instruments Supplement prints it: the supplement's masthead, its number and
# title, the arrangement of regulations (one number restored twice by the reading, "SCHEDULES." over the schedules
# listed), the title printed again in mixed case over "(Under section …)" and "IN EXERCISE of …", the regulations,
# the schedules (a form's blank lines among them), the Minister's name and office, and the cross references.
SI_COVER = [
    para("STATUTORY INSTRUMENTS SUPPLEMENT No. 9 3rd March, 2026."),
    para("STATUTORY INSTRUMENTS SUPPLEMENT to The Uganda Gazette No. 12, Volume CXIX, dated 3rd March, 2026. Printed by UPPC, Entebbe, by Order of the Government."),
    head("S T A T U T O R Y I N S T R U M E N T S"),
    para("2026 No. 14."),
    head("THE ZORBEL FUND (QUIBBLE) REGULATIONS, 2026."),
]  # fmt: skip
SI_ARRANGEMENT = [
    para("Regulation"),
    item("1. Title."),
    item("2. Interpretation."),
    item("3. Fees."),
    item("4. Late fees."),
    item("4. Waiver of late fees."),
    item("5. Revocation."),
    head("SCHEDULES."),
    item("FIRST SCHEDULE—Currency point."),
    item("SECOND SCHEDULE—Form."),
]
SI_BODY = [
    [
        para("STATUTORY INSTRUMENTS"),
        para("2026 No. 14."),
        head("The Zorbel Fund (Quibble) Regulations, 2026."),
        para("(Under section 40 of the Zorbel Fund Act, 2026, Act 3 of 2026)"),
        para("IN EXERCISE of the powers conferred upon the Minister by section 40 of the Zorbel Fund Act, 2026, these Regulations are made this 1st day of March, 2026."),
        head("1. Title."),
        para("These Regulations may be cited as the Zorbel Fund (Quibble) Regulations, 2026."),
        head("2. Interpretation."),
        para("In these Regulations, “board” means the board of the zorbel fund."),
        head("3. Fees."),
        para("(1) The board may charge the fees in the First Schedule."),
        para("(2) A fee is payable on filing."),
        head("4. Late fees."),
        para("A late filing attracts a late fee of one currency point."),
        head("5. Waiver of late fees."),
        para("The board may waive a late fee."),
        head("6. Revocation."),
        para("The Zorbel Fund (Fees) Regulations, 2019 are revoked."),
    ],
    [
        head("SCHEDULES."),
        head("FIRST SCHEDULE"),
        para("Regulation 3"),
        para("CURRENCY POINT"),
        para("A currency point is twenty thousand shillings."),
        head("SECOND SCHEDULE"),
        para("FORM 1"),
        para("Signed by the Registrar of the zorbel fund"),
        para("Dated this ............ day of ............, 20......"),
        para("HON. ZEBULON QUARTZ, Minister of Zorbel Affairs."),
        para("Cross References"),
        para("Zorbel Fund Act, 2026, Act 3 of 2026."),
    ],
]  # fmt: skip
SI_HEADED = [SI_COVER + [head("ARRANGEMENT OF REGULATIONS.")] + SI_ARRANGEMENT, *SI_BODY]
# The same instrument where the reading lost the arrangement's heading.
SI_UNHEADED = [SI_COVER + SI_ARRANGEMENT, *SI_BODY]


def check_instrument(text, result):
    nodes = by_locator(result)
    targets = [n.target for n in kinds(result, "contents_entry")]
    # The number restored twice stays an entry; "SCHEDULES." is no schedule S.
    assert targets == ["sec_1", "sec_2", "sec_3", "sec_4", "sec_4", "sec_5", "sch_1", "sch_2"]
    assert span(text, nodes["preamble"]).startswith("(Under section 40")
    assert "IN EXERCISE of the powers" in span(text, nodes["preamble"])
    assert [n.locator for n in kinds(result, "section")] == [f"sec_{n}" for n in range(1, 7)]
    assert [n.locator for n in kinds(result, "schedule")] == ["sch_1", "sch_2"]
    # A form's "Signed by …" and "Dated this …" are the schedule's; the Minister's line closes the text.
    assert "Dated this" in span(text, nodes["sch_2"])
    notices = [span(text, node) for node in kinds(result, "notice")]
    assert notices[0].startswith("STATUTORY INSTRUMENTS SUPPLEMENT No. 9")
    # The masthead's second line opens with the same words: one notice, not two.
    assert "STATUTORY INSTRUMENTS SUPPLEMENT to The Uganda Gazette" in notices[0] and len(notices) == 3
    assert notices[-2] == "HON. ZEBULON QUARTZ, Minister of Zorbel Affairs."
    assert notices[-1].startswith("Cross References")
    assert not codes(result)
    spans_nest(text, result)


def test_an_instrument_from_the_statutory_instruments_supplement():
    check_instrument(*build(SI_HEADED, rules=structure.UG_INSTRUMENT))


def test_an_arrangement_whose_heading_the_reading_lost_is_still_the_contents():
    text, result = build(SI_UNHEADED, rules=structure.UG_INSTRUMENT)
    check_instrument(text, result)
    assert span(text, by_locator(result)["contents"]).startswith("Regulation")


def test_under_the_nigerian_rules_the_same_instrument_reads_as_before():
    # Defaults unchanged: the repeated number ends the contents, "SCHEDULES." is schedule S, the masthead and the
    # Minister's line are text, and the form's "Signed by …" closes the text.
    text, result = build(SI_HEADED, rules=structure.NG_SUBSIDIARY)
    nodes = by_locator(result)
    assert [n.target for n in kinds(result, "contents_entry")] == ["sec_1", "sec_2", "sec_3", "sec_4"]
    assert "sch_S" in nodes
    assert span(text, kinds(result, "notice")[0]).startswith("Signed by the Registrar")
    # Without its heading, the arrangement is read as the body.
    _, result = build(SI_UNHEADED, rules=structure.NG_SUBSIDIARY)
    assert not kinds(result, "contents_entry")
    assert "repeated_locator" in codes(result)


def test_the_masthead_printed_again_on_a_later_page_is_a_notice_of_its_own():
    _, result = build([SI_COVER[:2], SI_COVER], rules=structure.UG_INSTRUMENT)
    assert [n.locator for n in kinds(result, "notice")] == ["notice_1", "notice_2"]


def test_a_signature_on_two_lines_closes_the_text_as_one_line_does():
    lines = [para("HON. ZEBULON QUARTZ (MP)"), para("Minister of Zorbel Affairs.")]
    text, result = build([SI_AMENDING[0][:-1] + lines], rules=structure.UG_INSTRUMENT)
    (notice,) = kinds(result, "notice")
    assert span(text, notice).split("\n")[0] == "HON. ZEBULON QUARTZ (MP)"
    assert "Minister of Zorbel Affairs." in span(text, notice)
    assert "QUARTZ" not in span(text, kinds(result, "quotation")[0])
    spans_nest(text, result)


def test_a_name_without_an_office_or_a_forms_oath_closes_nothing():
    for lines in (
        [para("ZORBEL QUIBBLE"), para("A currency point is twenty thousand shillings.")],
        [para("BEFORE ME"), para("Commissioner for Oaths")],
        [para("ZORBEL QUIBBLE")],
    ):
        _, result = build([SI_AMENDING[0][:5] + lines], rules=structure.UG_INSTRUMENT)
        assert not kinds(result, "notice")


def test_a_title_printed_once_with_numbered_lines_under_it_opens_no_contents():
    # Only a title printed again after short numbered lines makes them the contents: here the regulations follow
    # the title directly.
    pages = [SI_COVER + SI_BODY[0][3:]]
    text, result = build(pages, rules=structure.UG_INSTRUMENT)
    assert not kinds(result, "contents")
    assert [n.locator for n in kinds(result, "section")] == [f"sec_{n}" for n in range(1, 7)]


# An amending instrument: the schedule it substitutes, quoted from the introducing line.
SI_AMENDING = [
    [
        head("THE ZORBEL FUND (QUIBBLE) (AMENDMENT) REGULATIONS, 2026."),
        para("(Under section 40 of the Zorbel Fund Act, 2026, Act 3 of 2026)"),
        para("IN EXERCISE of the powers conferred upon the Minister by section 40 of the Zorbel Fund Act, 2026, these Regulations are made this 9th day of June, 2026."),
        head("1. Title."),
        para("These Regulations may be cited as the Zorbel Fund (Quibble) (Amendment) Regulations, 2026."),
        head("2. Substitution of First Schedule."),
        para("The Zorbel Fund (Quibble) Regulations, 2026 are amended by substituting for the First Schedule the following—"),
        para("“FIRST SCHEDULE"),
        para("Regulation 3"),
        para("1. A currency point is thirty thousand shillings."),
        para("2. The board may round a fee to the nearest currency point.”"),
        para("HON. ZEBULON QUARTZ, Minister of Zorbel Affairs."),
    ],
]  # fmt: skip


def test_an_amending_instruments_substituted_schedule_is_quoted():
    text, result = build(SI_AMENDING, rules=structure.UG_INSTRUMENT)
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2"]
    assert not kinds(result, "schedule")
    quotation = kinds(result, "quotation")[0]
    assert span(text, quotation).startswith("“FIRST SCHEDULE")
    assert "nearest currency point" in span(text, nodes["sec_2"])
    spans_nest(text, result)


def test_an_instrument_that_prints_regulations_and_has_none_read_is_an_error():
    _, result = build(
        [SI_COVER + [head("ARRANGEMENT OF REGULATIONS.")] + SI_ARRANGEMENT], rules=structure.UG_INSTRUMENT
    )
    assert "provisions_missing" in codes(result)


def test_an_instrument_in_another_language_is_refused_whole():
    _, result = build(SI_HEADED, rules=structure.UG_INSTRUMENT, language="sw")
    assert codes(result) == [structure.NO_RULES]


def test_ugandas_instruments_have_these_rules_and_are_guarded():
    for kind in ("regulation", "statutory_instrument", "rules"):
        assert structure.RULES[("ug", kind)] == structure.UG_INSTRUMENT
    assert structure.UG_INSTRUMENT in structure.GUARDED
    # Nigeria's instruments keep theirs.
    assert structure.RULES[("ng", "regulation")] == structure.NG_SUBSIDIARY


# --- letters that are also roman numerals ----------------------------------------------------------------


def lettered(*lines):
    """Which of "(i)", "(v)" and "(x)" read as roman numerals, by position among the lines."""
    return sorted(structure.roman_items(list(lines)))


def test_a_roman_numeral_after_h_is_told_from_the_letter_i_by_the_items_around_it():
    assert lettered(
        "(h) keep a road, including—", "(i) a side road;", "(ii) a back road;", "(i) sell a road;"
    ) == [1]
    assert lettered("(h) keep a road;", "(i) sell a road;", "(j) lend a road.") == []
    assert lettered("(a) keep—", "(i) a side road;", "(ii) a back road;", "(b) sell.") == [1]
    assert lettered("(h) keep a road, including—", "(i) a side road.") == [1]
    assert lettered("(h) keep a road; and", "(i) sell a road.") == []


def test_a_roman_five_after_u_is_told_from_the_letter_v():
    four = ["(i) one;", "(ii) two;", "(iii) three;", "(iv) four;"]
    assert lettered("(u) the following—", *four, "(v) five;", "(vi) six;") == [1, 5]
    assert lettered("(t) lend;", "(u) sell;", "(v) keep;", "(w) close.") == []


def test_a_list_under_h_is_its_own_under_the_ugandan_rules_and_no_others():
    page = [
        head("THE QUIBBLE ROADS ACT, 2021"),
        para("An Act to provide for quibble roads."),
        para("BE IT ENACTED by Parliament as follows:"),
        head("1. Offences"),
        para("A zorbel shall not—"),
        *[para(f"({letter}) close a road;") for letter in "abcdefg"],
        para("(h) neglect a road, including—"),
        para("(i) a side road; or"),
        para("(ii) a back road;"),
        para("(i) sell a road; or"),
        para("(j) lend a road."),
    ]
    _, result = build([page], rules=structure.UG_ACT)
    nodes = by_locator(result)
    assert {"sec_1__para_h__subpara_i", "sec_1__para_h__subpara_ii", "sec_1__para_i", "sec_1__para_j"} <= set(
        nodes
    )
    assert "repeated_locator" not in codes(result)
    assert not structure.DRAFTING[structure.NG_FEDERAL_ACT].romans_by_neighbours


# Uganda's Constitution (ug-constitution-1), as the Law Reform Commission prints it.
CONSTITUTION = [
    [
        para("FOR QUIBBLES AND MY COUNTRY REPUBLIC OF ZORBELIA"),
        head("THE CONSTITUTION OF"),
        head("THE REPUBLIC OF ZORBELIA"),
        head("PREFACE"),
        para("This is an updated Constitution."),
        head("Summary of Amendments"),
        item("The Constitution (Amendment) Act, 2000, Act 13 of 2000."),
    ],
    [
        head("TABLE OF CONTENTS"),
        {"kind": "table", "rows": [["Chapter One", "37"]]},
        head("Arrangement of Articles."),
        head("CHAPTER ONE—THE CONSTITUTION."),
        item("Sovereignty of the people."),
        item("2. Supremacy of the Constitution."),
    ],
    [
        head("CONSTITUTION OF THE REPUBLIC OF ZORBELIA."),
        para("Commencement: 8 October, 1995."),
        head("The Preamble."),
        para("WE THE PEOPLE OF ZORBELIA adopt this Constitution."),
        head("National Objectives and Directive Principles of State Policy."),
        head("Political objectives."),
        head("II. Democratic principles."),
        item("(i) The State rests on democratic principles."),
        item("(ii) Every zorbel may lead."),
    ],
    [
        head("Chapter One"),
        head("The Constitution."),
        head("1. Sovereignty of the people."),
        para("(1) All power belongs to the people."),
        para("(2) Subject to Chapter Four of this Constitution, they express their will by—"),
        item("(a) elections; and"),
        item("(b) referenda."),
        head("Chapter Two"),
        head("The Republic."),
        head("8A. National interest."),
        para("Zorbelia is governed in the common good."),
        head("SCHEDULES"),
        head("First Schedule."),
        para("Articles 5, 178."),
        head("Districts of Zorbelia."),
        para("Zorville"),
        para("History: Constitution of 1995; Act 13/2000."),
        head("Cross References"),
        para("Constitution of 1967."),
    ],
]


def test_the_constitution_in_its_own_words():
    text, result = build(CONSTITUTION, rules=structure.RULES[("ug", "constitution")])
    spans_nest(text, result)
    nodes = by_locator(result)
    assert [node.locator for node in result.nodes if node.parent is nodes["document"]] == [
        "notice_preface",
        "contents",
        "preamble",
        "part_objectives",
        "chap_one",
        "chap_two",
        "sch_1",
        "notice_1",
    ]
    assert nodes["chap_one"].heading == "The Constitution."
    assert nodes["art_1"].kind == "article" and nodes["art_1"].heading == "Sovereignty of the people."
    assert {"art_1__subsec_2__para_b", "art_8a", "part_objectives__para_II__subpara_ii"} <= set(nodes)
    assert nodes["part_objectives__para_II"].heading == "Democratic principles."
    assert nodes["sch_1"].heading == "Districts of Zorbelia."
    assert span(text, nodes["notice_preface"]).endswith("Act 13 of 2000.")
    assert codes(result) == []


def test_a_constitution_without_articles_cannot_be_approved():
    _, result = build([[head("THE CONSTITUTION"), para("A booklet.")]], rules=structure.UG_CONSTITUTION)
    assert "provisions_missing" in codes(result)


def test_a_constitution_in_another_language_is_refused():
    _, result = build([[head("KATIBA"), para("Sisi …")]], structure.UG_CONSTITUTION, "sw")
    assert codes(result) == ["no_structure_rules"]
