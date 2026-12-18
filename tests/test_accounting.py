"""Where every printed line of a source went (ingestion.accounting; owner, 2026-10-29): what reaches a
document, what is set apart as furniture, and what reaches nothing, with the reason, so that losses
are measured before they are fixed."""

from ingestion import accounting, nicn


def line(text, **more):
    return {"text": text, **more}


def column(language, *texts):
    return {"language": language, "x0": 0, "x1": 100, "lines": [line(t) for t in texts]}


def page(number, columns, furniture=()):
    return {"page": number, "columns": columns, "furniture": [line(t) for t in furniture]}


# A treaty from the RLRC: a cover page whose title lines span the page (one column of three languages,
# so no language), then the treaty in three columns.
COVER = page(
    1,
    [
        column(
            None,
            "TREATY OF THE AFRICAN MEDICINES AGENCY (AMA)",
            "Adopted in Addis Ababa, on 12th June 2019",
            "Ratified by the Presidential Order n° 119/01 of 6th November 2019",
        )
    ],
)
BODY = page(
    2,
    [
        column("rw", "IRANGASHINGIRO", "Twebwe, Ibihugu bigize Umuryango"),
        column("en", "PREAMBLE", "We, Member States of the African Union,"),
        column("fr", "PRÉAMBULE", "Nous, États membres de l'Union africaine,"),
    ],
    furniture=["2"],
)


def versions(end=2):
    return {lang: {"title": "Treaty", "start": 0, "end": end, "pages": [2, 2]} for lang in ("rw", "en", "fr")}


def test_a_cover_page_with_no_language_is_counted_as_reaching_no_document():
    found = [{"number": "x", "kind": "agreement", "versions": versions(), "title_from_listing": True}]
    report = accounting.rwanda_issue([COVER, BODY], {}, found, set(), page_count=2)
    assert report["lines"] == {"unplaced": 3, "furniture": 1, "document": 6}
    assert report["pages_unplaced"] == [1] and report["first_page_unplaced"]
    cover = report["unplaced"]["no_language"]
    assert cover["lines"] == 3 and cover["pages"] == [1]
    assert cover["samples"][0] == {"page": 1, "text": "TREATY OF THE AFRICAN MEDICINES AGENCY (AMA)"}
    assert report["first_document_page"] == 2 and report["title_from_listing"]


def test_lines_outside_every_instrument_say_where_they_were():
    # The English version starts at its second line; French has no version; Kinyarwanda is whole.
    found = [
        {
            "number": "x",
            "kind": "law",
            "versions": {
                "rw": {"start": 0, "end": 2, "pages": [2, 2]},
                "en": {"start": 1, "end": 2, "pages": [2, 2]},
            },
        }
    ]
    report = accounting.rwanda_issue([BODY], {}, found, set(), page_count=1)
    assert report["unplaced"]["before_first_instrument"]["lines"] == 1
    assert report["unplaced"]["language_without_version"]["lines"] == 2
    nothing = accounting.rwanda_issue([BODY], {}, [], set(), page_count=1)
    assert nothing["unplaced"]["no_instrument_found"]["lines"] == 6 and nothing["pages_unplaced"] == [2]


def test_an_annex_counts_only_when_its_instrument_was_found():
    annex = page(3, [column("en", "ANNEX TO LAW N° 1", "Table of fees")])
    found = [{"number": "1", "kind": "law", "versions": versions()}]
    kept = accounting.rwanda_issue([BODY, annex], {3: 1}, found, {1}, page_count=2)
    assert kept["lines"]["annex"] == 2 and not kept["unplaced"]
    lost = accounting.rwanda_issue([BODY, annex], {3: 1}, found, set(), page_count=2)
    assert lost["unplaced"]["annex_without_instrument"]["lines"] == 2


def test_a_table_counts_its_cells_words():
    table = {
        "text": "",
        "table": {"header_rows": [[{"text": "Fee"}]], "body_rows": [[{"text": "Ten francs"}]]},
    }
    assert accounting.count(table) == 3


def node(text, kind="paragraph"):
    return {"kind": kind, "text": text}


def pdf_page(number, *nodes):
    return {"page": number, "nodes": list(nodes)}


def test_a_gazette_front_page_in_no_act_is_counted_and_a_page_losing_words_too():
    front = pdf_page(
        1, node("Extraordinary", "furniture"), node("Federal Republic of Nigeria Official Gazette")
    )
    act = pdf_page(2, node("EXAMPLE ACT, 2024"), node("ENACTED by the National Assembly"))
    reading = {"summary": {"pages": 2}, "pages": [front, act]}
    shorter = pdf_page(2, node("EXAMPLE ACT, 2024"))
    report = accounting.ng_pdf(reading, [{"pages": [shorter]}], ocr_check_error="KeyError: 'text'")
    assert report["unplaced"]["front_page"]["words"] == 6 and report["first_page_unplaced"]
    assert report["unplaced"]["dropped_within_page"]["words"] == 5
    assert report["lines"]["furniture"] == 1 and report["ocr_check_error"] == "KeyError: 'text'"
    alone = accounting.ng_pdf(reading, [])
    assert alone["unplaced"]["no_instrument_found"]["words"] == 14


JUDGMENT = (
    "IN THE NATIONAL INDUSTRIAL COURT OF NIGERIA "
    + "The claimant was employed by the defendant and claims his salary for the months unpaid. " * 6
)


def court_page(column_html):
    return (
        "<html><head><title>Portal</title></head><body><nav>Home About</nav>"
        f'<div class="light-background"><div class="col-12">{column_html}</div></div></body></html>'
    ).encode()


def test_a_court_page_accounts_for_its_words_and_finds_words_a_reader_drops():
    whole = accounting.nicn_page(
        court_page(f"<p>{JUDGMENT}</p>"), nicn.read(court_page(f"<p>{JUDGMENT}</p>"))
    )
    assert not whole["unplaced"] and whole["words"]["document"] == whole["words_in_column"]
    assert whole["portal_words_outside_column"] == 2  # the portal's menu, outside the judgment
    # Words inside Word's smart tags ("HOLDEN AT <st1:place>LAGOS</st1:place>").
    tagged = court_page(f"<p>{JUDGMENT}</p><p>HOLDEN AT <st1:place>LAGOS</st1:place> DIVISION</p>")
    report = accounting.nicn_page(tagged, nicn.read(tagged))
    missing = report["unplaced"]["inside_judgment_column"]
    assert missing["words"] == 1 and missing["samples"][0]["text"].endswith("holden at [lagos] division")


def test_many_files_sum_to_one_summary():
    found = [{"number": "x", "kind": "agreement", "versions": versions()}]
    one = {
        "name": "a.pdf",
        "source": "rlrc-laws",
        **accounting.rwanda_issue([COVER, BODY], {}, found, set(), 2),
    }
    two = {
        "name": "b.pdf",
        "source": "minijust-gazette",
        **accounting.rwanda_issue([BODY], {}, found, set(), 1),
    }
    summary = accounting.summarise([one, two])
    assert summary["files"] == 2 and summary["files_with_unplaced"] == 1
    assert summary["files_whose_first_page_is_unplaced"] == 1
    assert summary["reasons"]["no_language"]["files"] == 1
    assert summary["by_source"]["rlrc-laws"]["first_page_unplaced"] == 1
    assert summary["worst"][0]["file"] == "a.pdf"


def test_a_gazette_notice_is_counted_as_a_notice_not_a_loss():
    notice = page(3, [column("rw", "ICYEMEZO CYO GUHINDURA AMAZINA", "Uwitwa X")])
    found = [{"number": "x", "kind": "law", "versions": versions()}]
    notices = [{"kind": "name_change", "language": "rw", "start": 2, "end": 4}]
    report = accounting.rwanda_issue([BODY, notice], {}, found, set(), page_count=2, notices=notices)
    assert report["lines"]["notice"] == 2 and "after_last_instrument" not in report["unplaced"]


def test_a_page_whose_words_no_column_holds_is_lost_and_a_blank_or_running_header_page_is_not():
    printed = [
        {"words": [{"text": t} for t in text.split()]}
        for text in ("Art. 54. Le Président est élu", "", "JO n° 5 12", "Law", "558 558 A .")
    ]
    split = [page(1, []), page(2, []), page(3, [column("fr")], furniture=["JO n° 5", "12"]), BODY]
    split = [*split[:3], {**BODY, "page": 4}, page(5, [])]  # page 5: its own number and a speck
    assert accounting.lost_pages(printed, split) == {1: 6}


def test_a_lost_page_is_counted_with_the_pages_that_are_in_no_document():
    lost = page(3, [])
    found = [{"number": "x", "kind": "agreement", "versions": versions()}]
    report = accounting.rwanda_issue([COVER, BODY, lost], {}, found, set(), page_count=3, lost={3: 212})
    assert report["unplaced"]["lost_in_layout"]["pages"] == [3]
    assert report["pages_unplaced"] == [1, 3] and report["pages_without_words"] == []
    assert [(p["page"], p["reason"]) for p in report["pages_left_out"]] == [
        (1, "no_language"),
        (3, "lost_in_layout"),
    ]
    assert report["pages_left_out"][1]["words"] == 212
    assert report["pages_left_out"][0]["text"].startswith("TREATY OF THE AFRICAN")
    # A page a document holds in part is not one left out.
    half = [{"number": "x", "kind": "law", "versions": {"en": {"start": 1, "end": 2, "pages": [2, 2]}}}]
    assert accounting.rwanda_issue([BODY], {}, half, set(), page_count=1)["pages_left_out"] == []


def test_a_language_an_annex_was_not_written_in_is_not_counted_as_placed():
    annex = page(3, [column("en", "SALARY STRUCTURE", "Director General 1,613,167")])
    found = [{"number": "1", "kind": "law", "versions": versions()}]
    report = accounting.rwanda_issue(
        [BODY, annex], {3: 1}, found, {1}, page_count=2, annex_languages={1: {"rw", "fr"}}
    )
    assert [(p["page"], p["reason"]) for p in report["pages_left_out"]] == [(3, "language_without_version")]
    whole = accounting.rwanda_issue(
        [BODY, annex], {3: 1}, found, {1}, page_count=2, annex_languages={1: {"en"}}
    )
    assert whole["pages_left_out"] == [] and whole["lines"]["annex"] == 2


# --- files the Layout Parser read (accounting.cloud_file) ---------------------------------------------


def cloud_page(number, text, check=None, furniture=()):
    """A reconciled page: the Layout Parser's text, the OCR's that checks it, running headers apart."""
    return {
        "page": number,
        "nodes": [{"kind": "paragraph", "text": text, "page": number}] if text else [],
        "text": text,
        "tables": [],
        "furniture": list(furniture),
        "flags": [],
        "checks": {"docai-ocr": text if check is None else check},
    }


def test_a_page_in_no_document_says_where_it_was_and_a_held_or_wordless_page_is_not_reported():
    reading = {
        "pages": [
            cloud_page(1, "Official Bulletin special edition"),  # before the first document
            cloud_page(2, "Article 1 widgets are regulated"),
            cloud_page(3, "Table of contents of the issue"),  # between two documents
            cloud_page(4, "Article 1 gadgets are regulated"),
            cloud_page(5, "Printed by the national press"),  # after the last
            cloud_page(6, "", check="12"),  # its number alone: no words to lose
            cloud_page(7, "Notices of appointment"),  # held with its reason
        ]
    }
    parts = [{"pages": [reading["pages"][1]]}, {"pages": [reading["pages"][3]]}]
    account = accounting.cloud_file(reading, parts, held={7})
    assert [(p["page"], p["reason"]) for p in account["pages_left_out"]] == [
        (1, "before_first_instrument"),
        (3, "between_instruments"),
        (5, "after_last_instrument"),
    ]
    assert account["pages_left_out"][0]["words"] == 4
    assert account["pages_left_out"][0]["text"] == "Official Bulletin special edition"
    assert account["lost"] == {}
    assert [p["reason"] for p in accounting.cloud_file(reading, [], held={7})["pages_left_out"]] == [
        "no_instrument_found"
    ] * 5


def test_a_page_the_layout_parser_read_as_empty_is_lost_and_flagged_but_a_running_header_page_is_not():
    """The Layout Parser gave page 2 no words where the OCR read a whole article: the page is in its
    document's range but none of its words reach the document."""
    lost_page = cloud_page(2, "", check="Article 2 the widget levy is five per cent of sales")
    header_page = cloud_page(3, "", check="OFFICIAL GAZETTE 3", furniture=["OFFICIAL GAZETTE 3"])
    part = {
        "pages": [cloud_page(1, "Article 1 widgets are regulated"), lost_page, header_page],
        "summary": {"pages": 3, "flags": {"high": 0, "medium": 0, "low": 0}},
    }
    account = accounting.cloud_file({"pages": part["pages"]}, [part])
    assert [(p["page"], p["reason"], p["words"]) for p in account["pages_left_out"]] == [
        (2, "lost_in_layout", 11)
    ]
    assert account["lost"] == {2: 11}
    accounting.flag_lost_cloud_pages(part, account["lost"])
    (flag,) = part["pages"][1]["flags"]
    assert (flag["severity"], flag["kind"]) == ("high", "page_lost")
    assert flag["primary"] == "Page 2: 11 printed words are in no document"
    assert flag["checks"]["docai-ocr"].startswith("Article 2")
    assert part["summary"]["flags"] == {"high": 1, "medium": 0, "low": 0}
    assert not part["pages"][2]["flags"]


def test_the_manifest_names_each_left_out_page_by_reason_and_file():
    indexes = [
        ("c/ohada/issues/aaa.json", {"left_out": [{"page": 1, "reason": "before_first_instrument"}]}),
        ("c/ohada/issues/bbb.json", {"left_out": [{"page": 4, "reason": "lost_in_layout"}]}),
        ("c/ohada/issues/ccc.json", {"documents": []}),
    ]
    assert accounting.manifest_left_out(indexes) == {
        "before_first_instrument": {"aaa": [1]},
        "lost_in_layout": {"bbb": [4]},
    }
    assert accounting.held_pages([{"pages": [2, 4]}, {"pages_held": [9]}, {"pages": None}]) == {2, 3, 4, 9}


def test_a_page_read_in_a_later_group_of_fifty_is_placed_by_its_nodes_whatever_page_they_name():
    """ingestion.cloud_read reads a large file 50 pages at a time, and the nodes of page 51 name page 1:
    the page's "text" is empty, but the workbench makes its units of its nodes, so its words are placed."""
    page = cloud_page(51, "", check="Article 90 the register is public")
    page["nodes"] = [{"kind": "paragraph", "text": "Article 90 the register is public", "page": 1}]
    account = accounting.cloud_file({"pages": [page]}, [{"pages": [page]}])
    assert account == {"pages_left_out": [], "lost": {}}
