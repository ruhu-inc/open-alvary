"""Structure rules for the guidance of four countries' regulators (ug-guidance-1, za-guidance-1, tz-guidance-1,
rw-guidance-1), calibrated on 335 guidelines, directives, circulars and notices on 2026-12-16.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text."""

import pytest
from test_structure_families import spans_nest
from test_text_publication import build, by_locator, codes, head, para, span

from workbench import structure

WORDS = (
    "Every zorbel operator shall keep the records this guideline asks for, in the form the Authority prescribes, for "
    "at least seven years from the day on which the quibble to which they relate was closed or transferred."
)


def item(text, **extra):
    return para(text, "list_item", **extra)


def table(*rows):
    return {"kind": "table", "rows": [list(row) for row in rows]}


def kinds(result, kind):
    return [node for node in result.nodes if node.kind == kind]


def test_each_countrys_guidance_has_its_own_rules_and_guard():
    for country, kind, rules in (
        ("ug", "guideline", "ug-guidance-1"), ("ug", "regulatory_notice", "ug-guidance-1"),
        ("za", "circular", "za-guidance-1"), ("tz", "rules", "tz-guidance-1"), ("rw", "guideline", "rw-guidance-1"),
    ):  # fmt: skip
        assert structure.rules_for({"id": "x", "jurisdiction": country, "type": kind}) == rules
        assert rules in structure.GUARDED


# The sections' numbers are in their headings; the lists inside them are numbered "1." too.
LISTS = [
    [
        head("ZORBEL RISK GUIDELINES"),
        head("1. Introduction"),
        para("These guidelines concern zorbels."),
        head("2. Monitoring"),
        para("The Authority looks at:"),
        item("1. qualitative information;"),
        item("2. quantitative information; and"),
        item("3. incidents."),
        head("Sources of information"),
        item("1. Public sources."),
        item("2. Reports:"),
        item("a) monthly;"),
        item("b) yearly."),
        item("3. Visits."),
        head("3. Conclusion"),
        para("These guidelines apply at once."),
    ]
]


def test_a_numbered_list_inside_a_section_is_never_the_sections_again():
    text, result = build(LISTS, rules=structure.UG_GUIDANCE)
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert span(text, nodes["sec_2__subsec_3"]).startswith("3. incidents")
    # A second list, after a heading with no number, stays in the section, numbered apart and with no warning.
    assert span(text, nodes["sec_2__subsec_1_2"]).startswith("1. Public sources")
    assert nodes["sec_2__subsec_2_2__para_a"].parent.locator == "sec_2__subsec_2_2"
    assert not result.issues
    spans_nest(text, result)


def test_under_ghanas_rules_the_same_lists_are_unchanged():
    _, result = build(LISTS, rules=structure.GH_GUIDANCE)
    assert "repeated_locator" in codes(result)


def test_a_numbered_heading_under_a_decimal_is_an_item_where_the_decimals_go_on():
    _, result = build(
        [
            [
                head("SEA GUIDELINES"),
                head("1.0 Background"),
                para("Words."),
                head("1.1 Approaches"),
                head("1. Proactive models"),
                para("Words."),
                head("2. Reactive models"),
                para("Words."),
                head("1.2 Policy"),
                para("Words."),
                head("2.0 Screening"),
                para("Words."),
            ]
        ],
        rules=structure.UG_GUIDANCE,
    )
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1.0", "sec_1.1", "sec_1.2", "sec_2.0"]
    assert nodes["sec_1.1__subsec_2"].heading == "Reactive models"


def test_sections_numbered_in_plain_lines_keep_their_lists():
    _, result = build(
        [
            [
                head("ZORBEL CIRCULAR"),
                item("1. This circular applies to every operator."),
                item("2. An operator shall send:"),
                item("1. its accounts;"),
                item("2. its returns;"),
                item("3. its fees."),
                item("3. This circular takes effect at once."),
            ]
        ],
        rules=structure.ZA_GUIDANCE,
    )
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert [n.locator for n in kinds(result, "subsection")] == [f"sec_2__subsec_{n}" for n in (1, 2, 3)]


# A covering letter with numbered paragraphs of its own, then the arrangement, whose first number the reading
# lost, then the guidelines.
LETTER = [
    [
        head("RE: THE ZORBEL GUIDELINES"),
        item("1. The above subject matter refers."),
        item("2. Find attached the guidelines."),
    ],
    [
        head("THE ZORBEL GUIDELINES, 2026"),
        head("ARRANGEMENT OF GUIDELINES"),
        head("PART I - PRELIMINARY"),
        item("Citation"),
        item("2. Application"),
        head("PART II - DUTIES"),
        item("3. Records"),
    ],
    [
        head("THE ZORBEL GUIDELINES, 2026"),
        head("PART I – PRELIMINARY"),
        head("1. CITATION"),
        para("These guidelines may be cited as the Zorbel Guidelines, on the ........................ 2026."),
        head("2. APPLICATION"),
        para("They apply to zorbels."),
        head("PART II: DUTIES"),
        head("3. RECORDS"),
        item("(1) Keep records."),
    ],
]


def test_a_covering_letter_is_front_matter_and_the_arrangement_ends_where_its_part_is_printed_again():
    text, result = build(LETTER, rules=structure.UG_GUIDANCE)
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert [n.target for n in kinds(result, "contents_entry")] == ["part_I", "sec_2", "part_II", "sec_3"]
    assert nodes["sec_3"].parent.locator == "part_II" and nodes["sec_1"].page_start == 3
    assert not {"contents_unmatched", "repeated_locator", "section_order"} & set(codes(result))
    spans_nest(text, result)


def test_contents_with_no_heading_end_where_the_title_is_printed_again():
    pages = [
        [
            head("THE ZORBEL GUIDELINES, 2003"),
            head("PART I – PRELIMINARY."),
            item("1. Title."),
            item("2. Application."),
            head("PART II – DUTIES."),
            item("3. Records."),
            head("The Zorbel Guidelines, 2003"),
            para("(Issued under the Zorbel Act)"),
            head("PART I – PRELIMINARY."),
            item("1. These Guidelines shall be cited as the Zorbel Guidelines."),
            item("2. These Guidelines apply to zorbels."),
            head("PART II – DUTIES."),
            item("3. " + WORDS),
        ]
    ]
    _, result = build(pages, rules=structure.UG_GUIDANCE)
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2", "sec_3"]
    assert len(kinds(result, "contents_entry")) == 5
    assert not {"contents_unmatched", "repeated_locator"} & set(codes(result))


@pytest.mark.parametrize(
    "contents",
    [
        table(("1. Introduction", "1"), ("2. Records", "2")),
        para("1. General introduction 1 2. Records of the operator 2 " + "3. Duties of the operator 3 " * 8),
    ],
)
def test_contents_read_as_a_table_or_one_paragraph_end_at_the_first_numbered_heading(contents):
    _, result = build(
        [
            [head("ZORBEL GUIDELINE"), head("TABLE OF CONTENTS"), contents],
            [head("ACRONYMS"), para("ZA: Zorbel Authority")],
            [head("1. INTRODUCTION"), para("Short."), head("2. RECORDS"), para(WORDS)],
        ],
        rules=structure.RW_GUIDANCE,
    )
    assert [n.locator for n in kinds(result, "section")] == ["sec_1", "sec_2"]
    assert "provisions_missing" not in codes(result)


def test_contents_that_list_another_form_of_the_number_point_to_the_provision():
    _, result = build(
        [
            [
                head("ZORBEL GUIDANCE NOTE"),
                head("CONTENTS"),
                item("PART I: PRELIMINARY .................. 1"),
                item("1. Citation .................. 1"),
                item("2. Scope .................. 2"),
            ],
            [
                head("PART 1: PRELIMINARY"),
                head("1.0 Citation"),
                para("Words."),
                head("2.0 Scope"),
                para("Words."),
            ],
        ],
        rules=structure.UG_GUIDANCE,
    )
    assert [n.target for n in kinds(result, "contents_entry")] == ["part_1", "sec_1.0", "sec_2.0"]
    assert not codes(result)


def test_sections_numbered_in_roman_numerals_hold_their_capital_letters():
    _, result = build(
        [
            [
                head("CONSOLIDATED ZORBEL GUIDELINES"),
                *(
                    head(f"{n}. {words}")
                    for n, words in (("I", "GLOSSARY"), ("II", "OBJECTIVES"), ("III", "RATIONALE"))
                ),
                para("Words."),
                head("IV. TRANSPARENCY"),
                head("A. Charter"),
                item("16- The Board shall adopt a charter."),
                head("B. Composition"),
                item("17- The Board shall have five members:"),
                item("a. two independent;"),
                item("b. three others."),
                item("18- The Board shall meet monthly."),
            ]
        ],
        rules=structure.UG_GUIDANCE,
    )
    nodes = by_locator(result)
    assert [n.locator for n in kinds(result, "section")] == ["sec_i", "sec_ii", "sec_iii", "sec_iv"]
    assert nodes["sec_iv__para_b"].heading == "Composition"
    assert nodes["sec_iv__para_b__subpara_17__para_b"].label == "b."
    assert nodes["sec_iv__para_b__subpara_18"].parent.locator == "sec_iv__para_b"


def test_guidance_printed_in_articles_is_read_as_articles():
    pages = [
        [
            head("GUIDELINES Nº 52/2026 ON ZORBELS"),
            head("CHAPTER ONE: GENERAL PROVISIONS"),
            head("Article One: Purpose of these Guidelines"),
            para("These Guidelines concern zorbels, as Article 5 of the Law provides."),
            head("Article 2: Interpretation"),
            item("(a) zorbel: a quibble;"),
        ]
    ]
    _, result = build(pages, rules=structure.RW_GUIDANCE)
    assert [n.locator for n in kinds(result, "article")] == ["art_1", "art_2"]
    assert result.rules_id == "rw-guidance-1"
    # A reference at the start of a line is no article.
    pages = [
        [
            head("ZORBEL GUIDELINE"),
            head("1. Scope"),
            para("Article 5 of the Law applies."),
            para("Article 6 too."),
        ]
    ]
    _, result = build(pages, rules=structure.RW_GUIDANCE)
    assert not kinds(result, "article") and kinds(result, "section")


def test_a_letter_is_one_document_but_numbers_with_no_section_are_an_error():
    _, result = build(
        [[head("RE: ZORBELS"), para("Kindly note the new account."), para("Yours")]],
        rules=structure.UG_GUIDANCE,
    )
    assert [n.kind for n in result.nodes] == ["document"] and not result.issues
    # Contents that never end hold the whole text: refused, not published without sections.
    _, result = build(
        [[head("CONTENTS"), *(item(f"{n}. Matter {n}") for n in range(1, 6))]], rules=structure.ZA_GUIDANCE
    )
    assert "provisions_missing" in codes(result)


def test_guidance_is_read_in_english_only():
    _, result = build(LISTS, rules=structure.TZ_GUIDANCE, language="sw")
    assert codes(result) == [structure.NO_RULES]


def test_a_second_subsection_after_the_firsts_items_is_beside_the_first():
    _, result = build(
        [
            [
                head("ZORBEL GUIDELINES, 2032"),
                para("1. (1) A zorbel keeps—"),
                item("(a) quibbles; and"),
                item("(b) lists."),
                item("(2) The lists are in ink."),
                para("2.(1) " + WORDS),
            ]
        ],
        structure.UG_GUIDANCE,
    )
    assert {"sec_1__subsec_1__para_b", "sec_1__subsec_2", "sec_2__subsec_1"} <= set(by_locator(result))
