"""Structure rules for Ghana's kinds besides Acts (TXP-03): its instruments (gh-instrument-1), its decrees and
Laws of the military governments (gh-decree-1), and its regulators' guidance (gh-guidance-1), calibrated on the
782 texts of these kinds in collections-2026-12-07-gh-b on 2026-12-08.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text. The comments name the text each
excerpt takes its shape from."""

import pytest
from test_structure_families import resolve, spans_nest
from test_text_publication import build, by_locator, codes, head, para, span

from workbench import publication, structure


def item(text, **extra):
    return para(text, "list_item", **extra)


# --- gh-instrument-1 ----------------------------------------------------------------------------------

# The Credit Reporting Regulations, 2020 (L.I. 2394), as the Bank of Ghana publishes it: the arrangement of
# regulations over two pages with the title at the second page's head, "IN exercise of the power …" alone as
# the preamble, italic group headings, each regulation's heading above it, "3. (1)" and lettered items.
GH_LI = [
    [
        para("L.I. 2394"),
        head("QUOBIT FEZPUVIN REGULATIONS, 2020"),
        head("ARRANGEMENT OF REGULATIONS"),
        para("Regulation"),
        head("Fbelijoqaxy Provisions"),
        item("1. Ubtzone"),
        item("2. Izzovahuel"),
        head("Ftigqaxjs for Data Cumwitkoz"),
        item("3. Ponuxiet and procedures"),
    ],
    [
        head("QUOBIT FEZPUVIN REGULATIONS, 2020"),
        head("Miscellaneous Provisions"),
        item("4. Interpretation"),
    ],
    [
        head("QUOBIT FEZPUVIN REGULATIONS, 2020"),
        para("IN exercise of the power conferred on the Minister responsible for Gubomve by section 60 of the Quobit Fezpuvin Act, 2007 (Act 726) and on the advice of the Bank, these Regulations are made this 10th day of December, 2019."),
        head("Fbelijoqaxy Provisions"),
        head("Ubtzone"),
        item("1. The ubtzone of these Regulations is to"),
        item("(a) set standards for the hozelq of quobit information;"),
        item("(b) provide for rules for quobit fezpuvin activities."),
        head("Izzovahuel"),
        item("2. These Regulations apply to quobit bureaus."),
        head("Ftigqaxjs for Data Cumwitkoz"),
        head("Ponuxiet and procedures"),
        item("3. (1) A data provider shall develop written ponuxiet."),
        item("(2) The ponuxiet referred to in subregulation (1) shall be appropriate."),
    ],
    [
        head("QUOBIT FEZPUVIN REGULATIONS, 2020"),
        head("Miscellaneous Provisions"),
        head("Interpretation"),
        para("4. In these Regulations, unless the context otherwise requires,"),
        para("“Bank” means the Bank of Ghana;"),
        para("Date of Gazette notification: 29th January, 2020.", align="center"),
    ],
]  # fmt: skip


def test_an_instruments_contents_run_over_the_title_at_a_pages_head_and_the_preamble_opens_the_body():
    text, result = build(GH_LI, rules=structure.GH_INSTRUMENT)
    nodes = by_locator(result)
    # Four entries over two pages: the title printed again at the second page's head does not end them.
    assert [n.target for n in result.nodes if n.kind == "contents_entry"] == [
        "sec_1",
        "sec_2",
        "sec_3",
        "sec_4",
    ]
    # "IN exercise of the power …" is the whole preamble: the group heading after it opens the body.
    assert span(text, nodes["preamble"]).startswith("IN exercise of the power")
    assert "Fbelijoqaxy" not in span(text, nodes["preamble"])
    assert [nodes[f"sec_{n}"].heading for n in (1, 2, 3, 4)] == [
        "Ubtzone", "Izzovahuel", "Ponuxiet and procedures", "Interpretation",
    ]  # fmt: skip
    assert [n.locator for n in nodes["sec_1"].children] == ["sec_1__para_a", "sec_1__para_b"]
    assert [n.locator for n in nodes["sec_3"].children] == ["sec_3__subsec_1", "sec_3__subsec_2"]
    assert [n.label for n in nodes["sec_4"].children] == ["Bank"]
    assert span(text, nodes["notice_1"]).startswith("Date of Gazette notification")
    # The title at each page's head in the body is a running head for the reviewer to remove; nothing else.
    assert set(codes(result)) == {"running_head"}
    spans_nest(text, result)


def test_an_instruments_pinpoint_resolves():
    _, result = build(GH_LI, rules=structure.GH_INSTRUMENT)
    assert resolve(result, "reg. 3(2)").locator == "sec_3__subsec_2"


# The newer print of the Ghana National Fire Service (General Administration) Regulations, 2020 (L.I. 2415):
# each regulation's heading prints its number, "Regulation 1—Purpose of Regulations", and the text follows
# without a number of its own.
GH_LI_NEWER = [
    [
        head("UQEFH NATIONAL FIRE SERVICE (GENERAL ADMINISTRATION) REGULATIONS, 2020"),
        para("IN exercise of the power conferred on the Minister responsible for the Interior by section 28 of the Uqefh National Fire Service Act, 1997 (Act 537), these Regulations are made this 3rd day of June, 2020."),
        head("Fbelijoqaxy Provisions"),
        head("Regulation 1—Purpose of Regulations"),
        para("The purpose of these Regulations is to prescribe the"),
        item("(a) administrative structure of the Service; and"),
        item("(b) terms and conditions of service of its employees."),
        head("Regulation 2—Application of Regulations"),
        para("(1) These Regulations apply to an employee of the Service."),
        para("(2) Despite subregulation (1), the Service shall specify the terms in the letter of appointment."),
        para("Section 5 of the Act applies to a Regulation 3 appointment."),
    ],
]  # fmt: skip


def test_a_heading_that_prints_its_regulations_number_opens_that_regulation():
    text, result = build(GH_LI_NEWER, rules=structure.GH_INSTRUMENT)
    nodes = by_locator(result)
    assert [(n.locator, n.heading) for n in result.nodes if n.kind == "section"] == [
        ("sec_1", "Purpose of Regulations"),
        ("sec_2", "Application of Regulations"),
    ]
    assert [n.locator for n in nodes["sec_1"].children] == ["sec_1__para_a", "sec_1__para_b"]
    assert [n.locator for n in nodes["sec_2"].children] == ["sec_2__subsec_1", "sec_2__subsec_2"]
    # A sentence that begins "Section 5 of …" opens nothing.
    assert "Section 5 of the Act" in span(text, nodes["sec_2__subsec_2"])
    assert codes(result) == []
    spans_nest(text, result)


# The High Court (Civil Procedure) Rules, 2004 (C.I. 47): Orders whose rules are numbered from 1 in each.
GH_RULES_OF_COURT = [
    [
        head("ORDER 1—APPLICATION AND INTERPRETATION"),
        head("Application"),
        para("1. (1) These Rules shall apply to all civil proceedings in the High Court."),
        head("Interpretation"),
        para("2. In these Rules, unless the context otherwise requires, a court means the High Court."),
        head("ORDER 2—COMMENCEMENT OF PROCEEDINGS"),
        head("Mode of beginning civil proceedings"),
        para("1. (1) Civil proceedings shall be commenced by the issue of a writ."),
    ],
]  # fmt: skip


def test_the_rules_of_a_rules_of_court_are_numbered_within_each_order():
    text, result = build(GH_RULES_OF_COURT, rules=structure.GH_INSTRUMENT)
    assert [n.locator for n in result.nodes if n.kind in ("part", "section")] == [
        "order_1", "order_1__sec_1", "order_1__sec_2", "order_2", "order_2__sec_1",
    ]  # fmt: skip
    assert not any(code == "repeated_locator" for code in codes(result))
    spans_nest(text, result)


# --- gh-decree-1 -------------------------------------------------------------------------------------

# The Land Title Registration Law, 1986 (P.N.D.C.L. 152), revised edition: an arrangement of sections divided by
# parts numbered in words, and the body's "PART ONE" with its heading on the next line.
GH_DECREE = [
    [
        head("ARRANGEMENT OF SECTIONS"),
        para("SECTION"),
        head("PART ONE"),
        head("Wtyzanjb and Administration"),
        item("1. Establishment of land title registry."),
        item("2. Seals of registry offices."),
        head("PART TWO"),
        head("Dispositions"),
        item("3. Disposition of registered land."),
    ],
    [
        head("PART ONE"),
        head("Wtyzanjb and Administration"),
        head("Establishment of land title registry"),
        para("1. (1) There is hereby established a land title registry with offices at the places that the Minister may determine."),
        head("Seals of registry offices"),
        para("2. Each registry office shall have a seal."),
        head("PART TWO"),
        head("Dispositions"),
        head("Disposition of registered land"),
        para("3. A proprietor may transfer or lease the land."),
    ],
]  # fmt: skip


def test_a_decrees_parts_numbered_in_words_end_its_contents_and_divide_its_body():
    text, result = build(GH_DECREE, rules=structure.GH_DECREE)
    nodes = by_locator(result)
    assert [n.target for n in result.nodes if n.kind == "contents_entry"] == [
        "part_ONE", "sec_1", "sec_2", "part_TWO", "sec_3",
    ]  # fmt: skip
    assert [(n.locator, n.heading) for n in result.nodes if n.kind == "part"] == [
        ("part_ONE", "Wtyzanjb and Administration"),
        ("part_TWO", "Dispositions"),
    ]
    assert nodes["sec_1"].parent is nodes["part_ONE"] and nodes["sec_3"].parent is nodes["part_TWO"]
    assert nodes["sec_1"].heading == "Establishment of land title registry"
    assert codes(result) == []
    spans_nest(text, result)


# --- gh-guidance-1 -----------------------------------------------------------------------------------

# The Guidelines for the Government Securities Market (2020): a cover, the contents printed as a table (the
# reading's units are the table), then decimal paragraphs under numbered headings.
GH_GUIDELINE = [
    [
        head("REPUBLIC OF GHANA"),
        head("GUIDELINES FOR THE GOVERNMENT SECURITIES MARKET"),
        para("2020"),
    ],
    [
        head("Table of Contents"),
        {"kind": "table", "caption": "", "header_rows": 0, "rows": [["1. INTRODUCTION", "4"], ["2. SECURITIES", "5"]]},
        head("ACRONYMS AND ABBREVIATIONS"),
        {"kind": "table", "caption": "", "header_rows": 0, "rows": [["BOG", "Bank of Ghana"]]},
    ],
    [
        head("1. INTRODUCTION"),
        para("1.1. The purpose of these Guidelines is to guide the purchase of Government securities in the domestic market by primary dealers and bond market specialists, and to set out their duties."),
        para("1.2. These Guidelines apply to every primary dealer."),
        head("2. SECURITIES"),
        para("2.1. Government securities constitute direct, unsecured and unconditional obligations of the Government of Ghana and rank equally with its other debts."),
    ],
]  # fmt: skip


def test_a_long_decimal_paragraph_ends_a_guidelines_contents_and_its_numbers_nest():
    text, result = build(GH_GUIDELINE, rules=structure.GH_GUIDANCE)
    nodes = by_locator(result)
    assert "INTRODUCTION" not in span(text, nodes["contents"]).split("ACRONYMS")[-1]
    assert nodes["sec_1.1"].parent is nodes["sec_1"] and nodes["sec_2.1"].parent is nodes["sec_2"]
    assert (nodes["sec_1"].heading, nodes["sec_2"].heading) == ("INTRODUCTION", "SECURITIES")
    spans_nest(text, result)


def test_the_same_guideline_by_the_instruments_rules_loses_its_body_to_the_contents():
    # Why guidance has rules of its own: the instruments' contents end only where the body repeats an entry, and
    # contents printed as a table have none.
    text, result = build(GH_GUIDELINE, rules=structure.GH_INSTRUMENT)
    assert "1.1. The purpose" in span(text, by_locator(result)["contents"])


# The Bank of Ghana's Directive on Licence and Capital Requirements for Development Finance Institutions
# (2021): lettered section headings and paragraphs whose numbers the reading kept as list markers.
# A Bank of Ghana directive (Notice No. BG/GOV/SEC/2021/04, on development finance institutions), as reviewed: its
# divisions lettered "A. Eligibility", "B. Application for Licence", provisions "1)" numbered again under each,
# "(a)" items and, under "(d)", items "i.", "ii." (the machine reading drops the "1)"; the reviewer types it back).
GH_DIRECTIVE = [
    [
        head("BANK OF GHANA"),
        head("NOTICE NO. BG/GOV/SEC/2021/04"),
        head("DIRECTIVE ON LICENCE AND CAPITAL REQUIREMENTS FOR UQOMEJZ INSTITUTIONS"),
        para("This Directive is issued under section 6 of the Uqomejz Institutions Act, 2020 (Act 1032)."),
        head("A. Eligibility"),
        item("1) A person who seeks to carry on a uqomejz business shall be a body corporate."),
        head("B. Application for Licence"),
        item("1) A person shall apply in writing to the Bank of Ghana for a licence."),
        item("2) An application shall be accompanied with the following:"),
        item("the official name of the institution;", marker="(a)"),
        item("where the applicant is a member of a group", marker="(d)"),
        item("i. a complete organisational structure;", level=3),
        item("ii. its affiliates and associates;", level=3),
        item("the particulars of its directors.", marker="(e)"),
    ],
    [
        head("C. Minimum Paid-Up Capital"),
        item("1) A Class 1 licence will require an initial minimum paid-up capital."),
        para("(SGD.)", align="center"),
    ],
]  # fmt: skip


def test_a_directive_is_read_without_error():
    text, result = build(GH_DIRECTIVE, rules=structure.GH_GUIDANCE)
    assert result.errors == []
    spans_nest(text, result)


def test_a_directives_lettered_divisions_qualify_the_provisions_numbered_again_under_each():
    text, result = build(GH_DIRECTIVE, rules=structure.GH_GUIDANCE)
    nodes = by_locator(result)
    assert (nodes["part_B"].label, nodes["part_B"].heading) == ("B.", "Application for Licence")
    assert {"part_A__sec_1", "part_B__sec_1", "part_B__sec_2", "part_C__sec_1"} <= set(nodes)
    assert nodes["part_B__sec_2"].label == "2)"
    assert "the official name" in span(text, nodes["part_B__sec_2__para_a"])
    assert "its affiliates" in span(text, nodes["part_B__sec_2__para_d__subpara_ii"])
    assert codes(result) == []


# The same directive as the machine reads it: the "1)" before each provision dropped. Nothing is found to be a
# provision, and the reviewer is told so.
GH_DIRECTIVE_UNNUMBERED = [
    [
        head("BANK OF GHANA"),
        head("DIRECTIVE ON LICENCE AND CAPITAL REQUIREMENTS FOR UQOMEJZ INSTITUTIONS"),
        para("This Directive is issued under section 6 of the Uqomejz Institutions Act, 2020 (Act 1032)."),
        head("A. Eligibility"),
        item("A person who seeks to carry on a uqomejz business shall be a body corporate."),
        head("B. Application for Licence"),
        item("An application shall be accompanied with the following:"),
        item("the official name of the institution;", marker="(a)"),
        item("its business as registered.", marker="(b)"),
    ],
]  # fmt: skip


def test_a_text_that_numbers_lines_but_yields_no_provision_is_flagged():
    _, result = build(GH_DIRECTIVE_UNNUMBERED, rules=structure.GH_GUIDANCE)
    assert codes(result) == ["no_provisions"]
    assert result.errors == []  # a warning to look at, never a bar to approval


# A Securities and Exchange Commission circular written as a letter: nothing numbered, nothing to flag.
GH_CIRCULAR_LETTER = [
    [
        head("SECURITIES AND EXCHANGE COMMISSION"),
        head("CIRCULAR ON THE FILING OF RETURNS"),
        para("The Commission wishes to remind all market operators that returns are due within thirty days."),
        para("Operators who fail to file will be sanctioned under the Act."),
    ],
]  # fmt: skip


def test_a_letter_that_numbers_nothing_raises_nothing():
    _, result = build(GH_CIRCULAR_LETTER, rules=structure.GH_GUIDANCE)
    assert codes(result) == []


# A guideline numbered by decimals whose lettered headings do not restart its numbers, with a list "1)", "2)"
# inside a provision: the letters stay cross-headings and the list stays in its provision.
GH_GUIDELINE_LETTERED = [
    [
        head("GUIDELINES ON OPHEBLAZ"),
        head("A. Introduction"),
        item("1. These Guidelines apply to every ophebla."),
        head("B. Requirements"),
        item("2. An ophebla shall keep records of"),
        item("1) its customers; and"),
        item("2) its transactions."),
        item("3. Records shall be kept for six years."),
    ],
]  # fmt: skip


def test_lettered_headings_over_numbers_that_run_on_stay_cross_headings():
    text, result = build(GH_GUIDELINE_LETTERED, rules=structure.GH_GUIDANCE)
    nodes = by_locator(result)
    assert {"sec_1", "sec_2", "sec_3"} <= set(nodes)
    assert not any(locator.startswith("part_") for locator in nodes)
    assert "its transactions" in span(text, nodes["sec_2"])


# --- the table of rules -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind, rules",
    [
        *[(kind, "gh-instrument-1") for kind in structure.GH_INSTRUMENT_TYPES],
        ("decree", "gh-decree-1"),
        *[(kind, "gh-guidance-1") for kind in structure.GH_GUIDANCE_TYPES],
        ("act", "gh-act-1"),
    ],
)
def test_each_ghanaian_kind_has_its_rules(kind, rules):
    assert structure.rules_for({"id": f"gh-{kind}-1", "jurisdiction": "gh", "type": kind}) == rules


@pytest.mark.parametrize("kind", ["compilation", "practice_direction", "constitution", "press_release"])
def test_ghanaian_kinds_with_no_texts_to_calibrate_on_still_have_no_rules(kind):
    document = {"id": f"gh-{kind}-1", "jurisdiction": "gh", "type": kind}
    built = publication.build(document, [{"page": 1, "units": [para("1. Words.")]}])
    assert built.rules_id is None and [i.code for i in built.errors] == ["no_structure_rules"]


def test_a_section_printed_after_its_word_and_before_its_heading():
    # Act 947 and some 200 more of Ghana's re-typeset Acts print "Section 1—Application" over "(1) …": read as a
    # heading, they had no sections and an empty Contents.
    text, result = build(
        [
            [
                head("EARMARKED FUNDS CAPPING AND REALIGNMENT ACT, 2017 (ACT 947)"),
                head("ARRANGEMENT OF SECTIONS"),
                para("1. Application", kind="list_item"),
                para("2. Regulations", kind="list_item"),
                para("AN ACT to provide a cap on Earmarked Funds."),
                head("Section 1—Application"),
                para("(1) This Act applies to Earmarked Funds."),
                para("(2) Where a provision is inconsistent with this Act, this Act prevails."),
                para("Section 2—Regulations The Minister may, by legislative instrument, make Regulations."),
                para("Section 61 of Act 815 amended"),
            ]
        ],
        rules=structure.GH_ACT,
    )
    nodes = by_locator(result)
    assert [n.locator for n in result.nodes if n.kind == "section"] == ["sec_1", "sec_2"]
    assert nodes["sec_1"].heading == "Application"
    assert nodes["sec_1__subsec_2"].parent is nodes["sec_1"]
    assert nodes["sec_2"].heading == "Regulations"  # the contents list's, the words run on after it
    assert span(text, nodes["sec_2"]).endswith("Section 61 of Act 815 amended")
    assert [n.target for n in result.nodes if n.kind == "contents_entry"] == ["sec_1", "sec_2"]
    assert "contents_unmatched" not in [i.code for i in result.issues]
