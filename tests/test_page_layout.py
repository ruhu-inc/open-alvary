"""Machine readings laid out by the Ugandan rules before anyone reviews them (workbench/page_layout.py): definitions
in units of their own, roman numerals at their level, headings ranked and placed as reviewers set them.

The excerpts are invented: each keeps the shape of a real text with its words replaced. Add only invented text."""

import copy
import time

import pytest

from workbench import content, page_layout, publication, structure

ACT = {"id": "ug-act-quibble", "jurisdiction": "ug", "document_type": "act", "language": "en"}
RULES = {**ACT, "id": "ug-regulation-quibble", "document_type": "regulation"}


def node(text, kind="paragraph", **extra):
    return {"kind": kind, "text": text, **extra}


def reading(*pages):
    return {
        "pages": [
            {"page": number, "nodes": list(nodes), "flags": [], "checks": {}}
            for number, nodes in enumerate(pages, 1)
        ]
    }


def units(document, *pages):
    laid = content.lay_out(document, reading(*pages))
    return [unit for page in laid["pages"] for unit in content.units_from(page)]


def words(document, *pages):
    return [unit["text"] for unit in units(document, *pages)]


def heading(text, level=1):
    return node(text, "heading", level=f"heading-{level}")


TITLE = heading("THE QUIBBLE ROADS ACT, 2021")
PURPOSE = node("An Act to provide for quibble roads and for related matters.")
ENACTED = node("BE IT ENACTED by Parliament as follows:")


def test_definitions_run_into_one_paragraph_become_units_of_their_own():
    run = (
        "(1) In this Act, unless the context otherwise requires— “road” means a quibble road; “voters' register” "
        "means the register of zorbels; “zorbel” means a keeper of roads."
    )
    found = words(ACT, [TITLE, PURPOSE, ENACTED, heading("1. Interpretation"), node(run)])
    assert found[-4:] == [
        "(1) In this Act, unless the context otherwise requires—",
        "“road” means a quibble road;",
        "“voters' register” means the register of zorbels;",
        "“zorbel” means a keeper of roads.",
    ]


def test_each_definition_is_then_found_by_the_structure():
    run = "In this Act— “road” means a quibble road; “voters' register” means a list; “voters' roll” means a roll."
    laid = content.lay_out(ACT, reading([TITLE, PURPOSE, ENACTED, heading("1. Interpretation"), node(run)]))
    built = publication.build(ACT, content.final_pages(laid, {}), laid)
    labels = [found.label for found in built.structure.nodes if found.kind == "definition"]
    assert labels == ["road", "voters' register", "voters' roll"]
    assert not [issue for issue in built.issues if issue.code == "repeated_locator"]


@pytest.mark.parametrize(
    "text",
    [
        "In this section, “holder” means a person who holds a quibble licence.",  # one sentence, after a comma
        "A licence marked; “void” stamps are not accepted.",  # quoted words, no definition
        "(a) by inserting the following definitions— ““copy” means a copy; “work” means a work;”;",  # an amendment
    ],
)
def test_a_paragraph_that_is_one_paragraph_stays_whole(text):
    assert words(ACT, [TITLE, PURPOSE, ENACTED, heading("1. Interpretation"), node(text)])[-1] == text


def test_a_split_unit_keeps_its_number_with_the_first_piece_and_its_marks_on_their_words():
    text = "In this Act— “road” means a road; “zorbel” means a keeper."
    start = text.index("zorbel")
    unit = {"kind": "list_item", "marker": "(1)", "text": text}
    unit["marks"] = [{"start": start, "end": start + 6, "type": "bold"}]
    first, road, zorbel = page_layout.apart([unit])
    assert (first["marker"], first["text"]) == ("(1)", "In this Act—")
    assert "marks" not in first and "marker" not in road
    (mark,) = zorbel["marks"]
    assert zorbel["text"][mark["start"] : mark["end"]] == "zorbel" and mark["type"] == "bold"


def test_a_unit_with_margin_notes_stays_whole_so_its_flags_stay_on_their_words():
    unit = {"kind": "paragraph", "text": "In this Act— “road” means a road;", "notes": ["Interpretation."]}
    assert page_layout.apart([unit]) == [unit]


def test_a_single_letter_roman_numeral_is_set_at_the_sub_paragraphs_level():
    items = [
        "(h) fail to keep a road, including—",
        "(i) a side road;",
        "(ii) a back road; or",
        "(i) sell a road;",
    ]
    page = [TITLE, PURPOSE, ENACTED, heading("1. Offences"), node("A zorbel shall not—")]
    page += [node(f"({letter}) close a road;") for letter in "abcdefg"]
    *_, letter_h, roman_i, roman_ii, letter_i, letter_j = units(
        ACT, [*page, *(node(t) for t in [*items, "(j) lend a road."])]
    )
    assert roman_i["level"] == page_layout.ROMAN_LEVEL
    assert all("level" not in unit for unit in (letter_h, roman_ii, letter_i, letter_j))


def test_headings_are_ranked_and_placed_by_what_they_head_whatever_the_reading_ranked_them():
    found = units(
        RULES,
        [
            heading("The Quibble Roads Regulations, 2021", 2),
            node("IN EXERCISE of the powers conferred upon the Minister, these Regulations are made."),
            heading("PART I—PRELIMINARY", 1),
            heading("1. Title", 2),
            node("These Regulations may be cited as the Quibble Roads Regulations, 2021."),
            heading("2. Application", 1),
            node("These Regulations apply to quibble roads."),
            heading("PART II—ROADS", 4),
            heading("Keeping of roads", 1),
            heading("3. Keepers", 3),
            node("A zorbel keeps a road."),
        ],
    )
    ranks = {u["text"]: (u.get("rank"), u.get("align")) for u in found if u["kind"] == "heading"}
    assert ranks == {
        "The Quibble Roads Regulations, 2021": (1, None),
        "PART I—PRELIMINARY": (2, None),
        "1. Title": (3, "left"),
        "2. Application": (3, "left"),
        "PART II—ROADS": (2, None),
        "Keeping of roads": (3, None),
        "3. Keepers": (3, "left"),
    }


def test_the_title_printed_again_after_the_contents_is_the_title_again():
    cover = [heading("THE QUIBBLE ROADS REGULATIONS, 2021."), heading("ARRANGEMENT OF REGULATIONS", 3)]
    again = [
        heading("The Quibble Roads Regulations, 2021", 3),
        node("IN EXERCISE of the powers conferred upon the Minister, these Regulations are made."),
        heading("1. Title"),
        node("These Regulations may be cited as the Quibble Roads Regulations, 2021."),
    ]
    found = units(RULES, [*cover, node("1. Title")], again)
    assert [u["rank"] for u in found if "Quibble Roads" in u["text"].title() and "rank" in u] == [1, 1]


def test_the_reading_itself_is_left_as_it_was_made():
    run = node("In this Act— “road” means a road; “zorbel” means a keeper.")
    made = reading([TITLE, PURPOSE, ENACTED, heading("1. Interpretation", 2), run])
    before = copy.deepcopy(made)
    laid = content.lay_out(ACT, made)
    assert made == before
    page = laid["pages"][0]
    assert content.reading_sha256(page) == content.reading_sha256(before["pages"][0])
    content.units_from(page)[0]["text"] = "edited"  # a caller's copy
    assert content.units_from(page)[0]["text"] == TITLE["text"]


def test_a_reviewed_page_is_shown_as_it_was_saved():
    run = node("In this Act— “road” means a road; “zorbel” means a keeper.")
    laid = content.lay_out(ACT, reading([TITLE, PURPOSE, ENACTED], [heading("1. Interpretation"), run]))
    saved = [{"kind": "paragraph", "text": run["text"]}]
    final = content.final_pages(laid, {2: {"units": saved, "revision": 1}})
    assert final[1]["units"] == saved


@pytest.mark.parametrize("jurisdiction", ["ng", "gh", "ke", "rw"])
def test_other_jurisdictions_readings_are_not_laid_out(jurisdiction):
    made = reading([TITLE, node("In this Act— “road” means a road; “zorbel” means a keeper.")])
    document = {**ACT, "jurisdiction": jurisdiction}
    assert structure.rules_for(document) not in page_layout.FAMILIES
    assert content.lay_out(document, made) is made


# --- a heading's number put in front of the item before it ---------------------------------------------


def claims_page(marker="9. (3)", below="9. Compensatory claims", flags=()):
    page = {"page": 1, "checks": {}, "flags": list(flags)}
    page["nodes"] = [
        node("A zorbel shall furnish a claim", "list_item", marker="(2)"),
        node("A claim shall contain a name.", "list_item", marker=marker, marker_source=["docai-ocr"]),
        heading(below),
        node("The Authority may ask for more."),
    ]
    return {"pages": [page]}


def high(start, end, words):
    return {
        "severity": "high",
        "kind": "only_in_primary",
        "primary": words,
        "checks": {"docai-ocr": ""},
        "tokens": [start, end],
        "readers_disagreeing": ["docai-ocr"],
    }


def test_a_number_the_next_heading_prints_is_not_repeated_on_the_item_before_it():
    laid = content.lay_out(RULES, claims_page())
    assert content.units_from(laid["pages"][0])[1]["marker"] == "(3)"


@pytest.mark.parametrize(
    "marker, below",
    [
        ("8. (3)", "9. Compensatory claims"),  # not the number the heading prints
        ("9. (3)", "Compensatory claims"),  # no heading prints it: "9. (3)" may be printed so
        ("(3)", "9. Compensatory claims"),
        ("8. 9.", "9. Compensatory claims"),  # two entries of a list of sections, another fault
    ],
)
def test_any_other_number_stays_as_it_was_read(marker, below):
    laid = content.lay_out(RULES, claims_page(marker, below))
    assert content.units_from(laid["pages"][0])[1]["marker"] == marker


def test_a_flag_after_the_number_left_out_stays_on_its_words_and_keeps_its_id():
    # "(2) A zorbel shall furnish a claim 9. (3) A claim shall contain a name. 9. Compensatory …"
    read = claims_page(flags=[high(15, 16, "9.")])
    laid = content.lay_out(RULES, read)
    (before,), (after,) = (content.page_flags(r["pages"][0]) for r in (read, laid))
    words = " ".join(
        f"{unit.get('marker') or ''} {unit['text']}" for unit in content.units_from(laid["pages"][0])
    ).split()
    assert words[slice(*after["tokens"])] == ["9."]
    assert after["id"] == before["id"] and after["severity"] == "high"
    assert content.reading_sha256(read["pages"][0]) == content.reading_sha256(laid["pages"][0])


def test_a_number_a_flag_is_about_stays_for_the_reviewer():
    laid = content.lay_out(RULES, claims_page(flags=[high(7, 8, "9.")]))
    assert content.units_from(laid["pages"][0])[1]["marker"] == "9. (3)"


# --- other lines run together --------------------------------------------------------------------------


def test_the_powers_an_instrument_is_made_under_stand_apart_from_its_enabling_words():
    under = "(Under section 9(1) of the Quibble Act, Cap. 999)"
    enabling = "IN EXERCISE of the powers conferred upon the Minister, these Regulations are made."
    title = heading("The Quibble Regulations, 2021")
    *_, first, second = units(RULES, [title, node(f"{under} {enabling}")])
    assert (first["text"], first["align"]) == (under, "center")
    assert second["text"] == enabling and "align" not in second


@pytest.mark.parametrize(
    "before, name, office",
    [
        ("A person shall keep a road.", "HON. ADA ZORBEL (MP),", "Minister of Quibble Roads."),
        ("", "B. ZORBEL-QUIBBLE", "Deputy Governor, Quibble Bank"),
        ("The Quibble Act, Act 99 of 2099", "ADA BO ZORBEL,", "Chairperson, Quibble Authority."),
    ],
)
def test_the_signers_name_and_office_are_two_lines_at_the_right(before, name, office):
    found = units(
        RULES,
        [
            heading("The Quibble Regulations, 2021"),
            heading("1. Roads"),
            node(f"{before} {name} {office}".strip()),
        ],
    )
    assert [(unit["text"], unit["align"]) for unit in found[-2:]] == [(name, "right"), (office, "right")]
    assert not before or found[-3]["text"] == before


def test_a_long_line_of_capitals_is_searched_for_a_signature_only_at_its_end():
    began = time.perf_counter()
    for text in ("HON. " * 4000, "ZORBEL " * 4000 + "Minister", "A.B " * 4000):
        page_layout.paragraphs_in(text)
    assert time.perf_counter() - began < 2  # 30 seconds when the whole line was searched


@pytest.mark.parametrize(
    "text",
    [
        "SWORN at Quibble BEFORE ME Commissioner for Oaths",
        "The ZORBEL QUIBBLE Minister shall keep the register.",
        "QUIBBLE FORM Minister of Roads",
        "The Commission may, in exercise of its powers, keep a road.",
    ],
)
def test_words_that_are_no_signature_or_enabling_words_stay_whole(text):
    assert page_layout.paragraphs_in(text) == {}
