"""Section numbers printed with a hyphen or a colon (LISTED_SECTION), in ng-federal-act-1 alone. Invented text."""

import pytest

from workbench import serialize, structure

WORDS = " the Commission shall act as this Act provides."
ALL = ("Citation", "Powers", "Fees", "Staff")


def read(
    lines, contents=ALL, rules=structure.NG_FEDERAL_ACT, first="1. This Act may be cited as the Test Act."
):
    units = [{"kind": "heading", "text": "TEST ACT 2001", "rank": 1}]
    if contents:
        units.append({"kind": "heading", "text": "ARRANGEMENT OF SECTIONS", "rank": 2})
        units += [{"kind": "list_item", "marker": f"{n}.", "text": c} for n, c in enumerate(contents, 1)]
    units.append(
        {"kind": "paragraph", "text": "ENACTED by the National Assembly of the Federal Republic of Nigeria—"}
    )
    if first:
        units.append({"kind": "paragraph", "text": first})
    units += [line if isinstance(line, dict) else {"kind": "paragraph", "text": line} for line in lines]
    pages = [{"page": 1, "units": units}]
    found = structure.derive(serialize.serialize(pages), pages, rules, "en")
    sections = [n.locator for n in found.nodes if n.kind == "section"]
    return sections, [i.code for i in found.issues if i.level == "error"]


@pytest.mark.parametrize(
    "opening",
    [
        "2-(1) The",
        "2--(1) The",
        "2 - (1) The",
        "2 – (1) The",
        "2 - The",
        "2: (1) The",
        "2.: The",
        "2-(1). The",
    ],
)
def test_a_number_printed_with_a_hyphen_or_colon_opens_the_section_the_contents_list(opening):
    assert read([opening + WORDS]) == (["sec_1", "sec_2"], [])


@pytest.mark.parametrize(
    "opening", ["2-Month notice", "2-15 members", "2 - 15 members", "2 - members", "2:A", "1 - (1) The"]
)
def test_a_range_a_compound_or_a_number_already_open_opens_nothing(opening):
    assert read([opening + WORDS])[0] == ["sec_1"]


def test_an_indented_an_unlisted_or_a_contentless_number_opens_nothing():
    assert read([{"kind": "paragraph", "level": 1, "text": "2 - (1) The" + WORDS}])[0] == ["sec_1"]
    assert read(["5 - (1) The" + WORDS])[0] == ["sec_1"]
    assert read(["2 - (1) The" + WORDS], contents=()) == (["sec_1"], [])


def test_a_schedule_and_a_quotation_keep_their_numbers():
    schedule = {"kind": "heading", "text": "FIRST SCHEDULE", "rank": 2}
    assert read(["2. The" + WORDS, schedule, "3 - (1) The" + WORDS])[0] == ["sec_1", "sec_2"]
    amends = "2. The Principal Act is amended by inserting after section 2 the following new section—"
    assert read([amends, "3 - (1) The Board" + WORDS, "3. The Act" + WORDS])[0] == ["sec_1", "sec_2", "sec_3"]


def numbered(numbers, words=WORDS):
    return [f"{number} The{words}" for number in numbers]


def listing(*numbers):
    return [{"kind": "list_item", "text": f"{number}. Matter"} for number in numbers]


def structured(contents, lines, rules=structure.NG_FEDERAL_ACT):
    """An Act with no part heading, whose contents are given as units."""
    enacted = "ENACTED by the National Assembly of the Federal Republic of Nigeria—"
    units = [
        {"kind": "heading", "text": "TEST ACT 2001", "rank": 1},
        {"kind": "heading", "text": "ARRANGEMENT OF SECTIONS", "rank": 2},
        *contents,
        {"kind": "paragraph", "text": enacted},
        *(line if isinstance(line, dict) else {"kind": "paragraph", "text": line} for line in lines),
    ]
    pages = [{"page": 1, "units": units}]
    return structure.derive(serialize.serialize(pages), pages, rules, "en")


def body(contents, lines):
    found = structured(contents, lines)
    sections = [n.locator for n in found.nodes if n.kind == "section"]
    return sections, {i.code for i in found.issues if i.level == "error"}


def test_section_1_so_printed_opens_the_body_of_an_act_without_parts():
    assert body(listing(1, 2), numbered(["1 - (1)", "2 - (1)"])) == (["sec_1", "sec_2"], set())
    assert body(listing(1, 2), numbered(["1 - (1)", "2."])) == (["sec_1", "sec_2"], set())


def test_lettered_sections_open_in_their_order_and_never_backwards():
    contents = listing(1, 2, "2A", "2B", 3)
    opened = ["sec_1", "sec_2", "sec_2a", "sec_2b", "sec_3"]
    assert body(contents, numbered(["1.", "2.", "2A-(1)", "2B - (1)", "3."])) == (opened, set())
    assert body(listing(1, 2, "2A"), numbered(["1.", "2A.", "2-(1)"]))[1] == {"section_out_of_place"}


def test_swapped_pages_are_an_error_even_where_the_earlier_page_opens_with_a_full_stop():
    printed = [f"{n}." for n in range(1, 5)] + ["5 - (1)", "8 - (1)", "9 - (1)", "6.", "7.", "10 - (1)"]
    assert "section_out_of_place" in body(listing(*range(1, 11)), numbered(printed))[1]


def test_a_note_ahead_of_its_number_is_no_error_where_the_section_opens_later():
    lines = ["1. The" + WORDS, "4: Note that the Minister" + WORDS, *numbered(["2.", "3.", "4."])]
    assert body(listing(1, 2, 3, 4), lines) == (["sec_1", "sec_2", "sec_3", "sec_4"], set())


def test_a_number_opened_twice_is_an_error():
    lines = [
        "1. The" + WORDS,
        "2. Section 3 of the Principal Act now reads as follows—",
        *numbered(["3 - (1)", "3."]),
    ]
    assert body(listing(1, 2, 3), lines)[1] == {"section_numbered_again"}


def test_a_section_lost_in_an_unclosed_quotation_is_an_error():
    amends = "2. The Principal Act is amended by inserting after section 7 the following new section—"
    lines = ["1. The" + WORDS, amends, "“8. The Board" + WORDS, *numbered(["3-(1)", "4."])]
    assert "section_out_of_place" in body(listing(1, 2, 3, 4), lines)[1]


def test_a_contents_line_without_its_full_stop_lists_its_section_and_makes_no_entry():
    contents = [*listing(1), {"kind": "list_item", "text": "2 Repeal, etc."}, *listing(3)]
    assert body(contents, numbered(["1.", "2: (1)", "3: (1)"])) == (["sec_1", "sec_2", "sec_3"], set())


def heading(text):
    return {"kind": "heading", "text": text, "rank": 3}


SCHEDULED = [
    *listing(1, 2, 3),
    {"kind": "list_item", "text": "FIRST SCHEDULE"},
    {"kind": "list_item", "text": "4. Quorum"},
]


@pytest.mark.parametrize("quoted", ["3 - (1)", "3."])
def test_an_unmarked_quotation_and_the_real_section_never_merge(quoted):
    amends = "2. Section 3 of the Principal Act now reads as follows—"
    lines = ["1. The" + WORDS, amends, *numbered([quoted, "3 - (1)", "4 - (1)"])]
    assert body(listing(1, 2, 3, 4), lines)[1] == {"section_numbered_again"}


@pytest.mark.parametrize("notes", [[], ["Powers."], ["Powers.", "Cap. 5."]])
@pytest.mark.parametrize(
    "printed", ["2—(1)", "2 —(1)", "2 — (1)", "2- (1)", "2 - (1)", "2-(1)", "2.", "2. (1)"]
)
def test_a_sections_own_first_line_is_no_second_number(printed, notes):
    first = {"kind": "paragraph", "text": f"{printed} The" + WORDS, **({"notes": notes} if notes else {})}
    lines = [*numbered(["1."]), first, *numbered(["3."])]
    assert body(listing(1, 2, 3), lines) == (["sec_1", "sec_2", "sec_3"], set())
    twice = [*numbered(["1."]), first, *numbered(["2 - (1)", "3."])]
    assert body(listing(1, 2, 3), twice)[1] == {"section_numbered_again"}


def test_a_numbered_recital_before_section_1_is_an_error():
    lines = ["1 - Whereas the Assembly desires to regulate affairs;", *numbered(["1 - (1)", "2 - (1)"])]
    assert body(listing(1, 2), lines)[1] == {"section_numbered_again"}


def test_a_heading_never_opens_the_body_nor_is_a_lost_section():
    recital = [heading("1 - PRELIMINARY RECITAL"), "Whereas the Assembly desires to act;"]
    found = structured(listing(1, 2), [*recital, *numbered(["1.", "2."])])
    preamble = next(n for n in found.nodes if n.kind == "preamble")
    assert len(preamble.leaves) == 3
    lines = [*numbered(["1.", "2.", "3."]), heading("4 - MISCELLANEOUS")]
    assert body(SCHEDULED, lines) == (["sec_1", "sec_2", "sec_3"], set())


def test_numbers_listed_under_a_schedule_and_dates_list_no_section():
    lines = [*numbered(["1.", "2.", "3."]), "4 - (1) The quorum" + WORDS]
    assert body(SCHEDULED, lines) == (["sec_1", "sec_2", "sec_3"], set())
    dated = [*listing(1, 2), {"kind": "list_item", "text": "15 March 2004 commencement date"}]
    lines = [*numbered(["1.", "2."]), "15: March 2004 is the appointed day."]
    assert body(dated, lines) == (["sec_1", "sec_2"], set())


def test_no_other_rules_read_them():
    on = {rules for rules, drafting in structure.DRAFTING.items() if drafting.listed_numbers}
    assert on == {structure.NG_FEDERAL_ACT}
    assert read(["2 - (1) The" + WORDS], rules=structure.NG_FEDERAL_ACT_2)[0] == ["sec_1"]
