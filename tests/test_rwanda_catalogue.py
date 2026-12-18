"""The Rwanda catalogue: listing pages read politely, files recorded, changes tracked in the ledger."""

from datetime import UTC, datetime

from ingestion import filelist, rwanda
from ingestion.sync import Ledger

BASE = "https://www.example.gov.rw/laws"
ROOT = "/user_upload/Laws/"


def link(path, page=None):
    query = f"tx_filelist_filelist%5Bpath%5D={path.replace('/', '%2F')}"
    if page:
        query += f"&amp;tx_filelist_filelist%5BcurrentPage%5D={page}"
    return f"/laws?{query}&amp;cHash=abc"


def folder_row(path, name):
    return f'<tr><td><a href="{link(path)}"><img/></a></td><td><a href="{link(path)}">{name}</a></td></tr>'


def file_row(name, size="2 MB", modified="Aug 23, 2023", folder=ROOT):
    href = f"/fileadmin{folder}{name}"
    return (
        f'<tr><td><a href="{href}"><img/></a></td><td><a href="{href}">{name}</a></td>'
        f"<td>{size}</td><td>{modified}</td></tr>"
    )


def page(*rows, up=None, pages=()):
    parent = (
        f'<tr><td><a href="{link(up)}">..</a></td><td colspan="3"><a href="{link(up)}">..</a></td></tr>'
        if up
        else ""
    )
    pager = "".join(f'<a href="{href}">{n}</a>' for n, href in pages)
    return f'<table class="table"><tbody>{parent}{"".join(rows)}</tbody></table><nav>{pager}</nav>'


def site(overrides=None):
    sub = ROOT + "4._Criminal/"
    pages = {
        "": page(folder_row(ROOT, "Laws")),
        ROOT: page(folder_row(sub, "4. Criminal"), up="/user_upload/", pages=[(2, link(ROOT, 2))]),
        (ROOT, 2): page(file_row("8.3.8_Law_no_014_2025_of_27_05_2025.pdf"), up="/user_upload/"),
        sub: page(file_row("4.1.1._Offences_Law_n___68_of__2018.pdf", folder=sub), up=ROOT),
    }
    pages.update(overrides or {})
    seen = []

    def fetch(url):
        query = filelist._query(url)
        path = query.get(filelist.PATH_KEY, "")
        number = int(query.get(filelist.PAGE_KEY, "1") or 1)
        seen.append((path, number))
        return pages[(path, number)] if number > 1 else pages[path]

    return fetch, seen


def test_the_crawl_follows_folders_and_pages_under_its_root_and_never_goes_up():
    fetch, seen = site()
    waits = []
    result = filelist.crawl(BASE, ROOT, fetch, delay=4, sleep=waits.append)
    assert result["complete"] and result["pages_read"] == 4
    assert [f["name"] for f in result["files"]] == [
        "8.3.8_Law_no_014_2025_of_27_05_2025.pdf",
        "4.1.1._Offences_Law_n___68_of__2018.pdf",
    ]
    assert result["files"][1]["folder"] == ROOT + "4._Criminal/"
    assert ("/user_upload/", 1) not in seen  # the ".." link is never followed
    assert waits == [4, 4, 4]  # a pause before every request after the first


def test_a_refusal_stops_the_crawl_and_marks_it_incomplete():
    fetch, _ = site()

    def refusing(url):
        if filelist.PAGE_KEY in filelist._query(url):
            raise filelist.Refused("429 at page 2")
        return fetch(url)

    result = filelist.crawl(BASE, ROOT, refusing, sleep=lambda s: None)
    assert result["complete"] is False and result["outcome"].startswith("refused")


def test_the_ledger_records_new_changed_moved_and_no_longer_listed_files(tmp_path):
    ledger = Ledger(tmp_path / "ledger.json")
    first = {
        "complete": True,
        "outcome": "ok",
        "pages_read": 3,
        "files": [
            {
                "url": "u1",
                "name": "a.pdf",
                "size": "2 MB",
                "modified": "Aug 23, 2023",
                "folder": "/in_force/",
            },
            {
                "url": "u2",
                "name": "b.pdf",
                "size": "1 MB",
                "modified": "Aug 23, 2023",
                "folder": "/in_force/",
            },
        ],
    }
    at = datetime(2026, 10, 10, 7, tzinfo=UTC)
    changes = ledger.observe_listing("rlrc-laws", BASE, "weekly", first, "run-1", at=at)
    assert len(changes["added"]) == 2 and ledger.source("rlrc-laws")["next_due"] == "2026-10-17T07:00:00Z"
    second = {
        "complete": True,
        "outcome": "ok",
        "pages_read": 3,
        "files": [
            {
                "url": "u1",
                "name": "a.pdf",
                "size": "3 MB",
                "modified": "Oct 01, 2026",
                "folder": "/in_force/",
            },
            {
                "url": "u3",
                "name": "c.pdf",
                "size": "1 MB",
                "modified": "Oct 01, 2026",
                "folder": "/repealed/",
            },
        ],
    }
    changes = ledger.observe_listing("rlrc-laws", BASE, "weekly", second, "run-2", at=at.replace(day=17))
    assert changes == {
        "added": ["rlrc-laws:u3"],
        "changed": ["rlrc-laws:u1"],
        "moved": [],
        "gone": ["rlrc-laws:u2"],
    }
    assert ledger.data["items"]["rlrc-laws:u2"]["history"][-1]["change"] == "no longer listed"
    assert ledger.source("rlrc-laws")["last_changed_at"] == "2026-10-17T07:00:00Z"
    incomplete = {"complete": False, "outcome": "refused: 429", "pages_read": 1, "files": []}
    changes = ledger.observe_listing("rlrc-laws", BASE, "weekly", incomplete, "run-3", at=at.replace(day=24))
    assert changes["gone"] == []  # an incomplete check never says files have gone
    assert ledger.source("rlrc-laws")["last_check_outcome"] == "refused: 429"
    ledger.save()
    assert Ledger(tmp_path / "ledger.json").source("rlrc-laws")["counts"]["listed"] == 0


def test_file_names_give_the_subject_status_kind_number_and_year():
    folder = "/user_upload/RLRC/Laws_of_Rwanda_v2/Domestic_laws/Laws_in_force/8._Taxation/8.3/"
    parsed = rwanda.parse_rlrc(
        "8.3.8_Law_no_014_2025_of_27_05_2025_amending_law_no_027_2022_of_20_10_2022_Establishing_Taxes_on_Income.pdf",
        folder,
    )
    assert parsed == {
        "subject_code": "8.3.8",
        "status": "in_force",
        "domain": "8 Taxation",
        "kind": "law",
        "number": "014",
        "year": 2025,
        "date": "2025-05-27",
        "parsed": True,
    }
    organic = rwanda.parse_rlrc("1.1.9.3._Senate_functionning__OL_No_001-2026.OL_of_2026.pdf", folder)
    assert organic["kind"] == "organic_law" and organic["number"] == "001-2026.OL"
    old = rwanda.parse_rlrc("4.1.4.__LAW_N0_01-2012-OL__ORGANIC_LAW__INSTITUTING_THE_PENAL_CODE.pdf", folder)
    assert old["kind"] == "organic_law" and old["number"] == "01-2012-OL"
    assert (
        rwanda.parse_rlrc("1.1.1.1._Constitution_of_the_Rep._of_Rwanda_2023.pdf", folder)["kind"]
        == "constitution"
    )


def test_a_constitution_is_named_by_the_printing_that_carries_it_in_every_source():
    def page(furniture=(), lines=()):
        return {
            "furniture": [{"text": text} for text in furniture],
            "columns": [{"lines": [{"text": text} for text in lines]}],
        }

    # RLRC's extract of the Gazette issue of 8 December 2005: its masthead names the issue, with the
    # month in words; its file name says March, in words, which is not read.
    masthead = [
        page(
            lines=[
                "Umwaka wa 44 n° idasanzwe Year 44 n° special",
                "yo kuwa 08 Ukuboza 2005 of 08 December 2005",
            ]
        )
    ]
    printed = rwanda.printed_issue_date(masthead)
    rlrc = rwanda.constitution_date(
        {"parsed": False},
        {"date": "2005-12-08"},
        "1.1.1.21._CONSTITUTION_AMENDMENT_OF_THE_CONSTITUTION-_OG_NO_SP_OF_08_MARCH_2005.pdf",
        printed,
    )
    gazette = rwanda.constitution_date(
        {"date": "2005-12-08"}, {"date": "2005-12-08"}, "Special_of_08.12.2005.pdf"
    )
    assert gazette == rlrc == "2005-12-08"
    # The text "as amended to date" is headed with the Constitution's own date: its running header
    # names the printing.
    header = [page(furniture=["Official Gazette n° Special of 17 June 2010", "1"]) for _ in range(3)]
    assert rwanda.printed_issue_date(header) == "2010-06-17"
    assert (
        rwanda.constitution_date(
            {"special": True, "parsed": False}, {"date": "2003-06-04"}, "x.pdf", "2010-06-17"
        )
        == "2010-06-17"
    )
    assert rwanda.printed_issue_date([page(furniture=["-3- J.O. n° special du 02/12/2003"])]) == "2003-12-02"
    # Nothing printed: the date in RLRC's name, never its leading section number ("1.1.1.22._").
    assert (
        rwanda.constitution_date(
            {"parsed": False},
            {"date": None},
            "1.1.1.22._Amendment_of_13-8-2008_of_the_Constitution_of_the_Republic_of_Rwanda_of_4_June-_OG_N0_SP_OF_13_AUG_2008.pdf",
        )
        == "2008-08-13"
    )
    assert (
        rwanda.constitution_date(
            {"parsed": False},
            {},
            "1.1.1.6._CONSTITUTION_DE_LA_REPUBLIQUE_RWANDAISE_-J.O._O_24BIS_-20.12.1978.pdf",
        )
        == "1978-12-20"
    )
    # Then the date its heading prints, and nothing where nothing is printed.
    assert (
        rwanda.constitution_date({"parsed": False}, {"date": "2003-12-02"}, "1.1.1.1._Constitution.pdf")
        == "2003-12-02"
    )
    assert rwanda.constitution_date({"parsed": False}, {}, "Conv_protection_fn2.pdf") == ""
    assert rwanda.printed_issue_date([page(lines=["IVUGURURA N° 02 RYO KUWA 08/12/2005"])]) is None


def test_gazette_file_names_give_the_issue_number_date_and_kind():
    assert rwanda.parse_gazette("52_bis_of_25.12.2017.pdf") == {
        "date": "2017-12-25",
        "bis": True,
        "number": 52,
        "parsed": True,
    }
    assert rwanda.parse_gazette("Special_of_14.12.2017.pdf")["special"] is True
    later = rwanda.parse_gazette("Igazeti ya Leta n° 52 yo ku wa 29.12.2025_ Amazina + Cooperative.pdf")
    assert later["number"] == 52 and later["date"] == "2025-12-29"
    # The names the archive has used over the years, typing slips included.
    cases = {
        "Official_Gazette_no_42_of_19.10.09.pdf": (42, "2009-10-19"),
        "Official_Gazette_no_13_ter_of_01.07.2006.pdf": (13, "2006-07-01"),
        "24bis_of_11.06.2018.pdf": (24, "2018-06-11"),
        "Official Gazette nº 29 of 21/09/2020": (29, "2020-09-21"),
        "OG_N0_31_of_30-07-2018_co__1_.pdf": (31, "2018-07-30"),
        "29_OG_No_29_bis_of_29-_07-_2019_MINES.pdf": (29, "2019-07-29"),
        "Official_Gazette_N___42_of_28_12_2020_Amazina.pdf": (42, "2020-12-28"),
        "Official_Gazette_no_02_11.01.2021_MINECOFIN___RDB.pdf": (2, "2021-01-11"),
    }
    for name, (number, date) in cases.items():
        parsed = rwanda.parse_gazette(name)
        assert (parsed.get("number"), parsed.get("date"), parsed["parsed"]) == (number, date, True), name
    assert rwanda.parse_gazette("Official_Gazette_no_13_ter_of_01.07.2006.pdf")["ter"] is True
    special = rwanda.parse_gazette("Igazeti ya Leta n° Idasanzwe yo ku wa 18/10/2024_Imbabazi")
    assert special == {"date": "2024-10-18", "special": True, "parsed": True}
    assert rwanda.parse_gazette("Official_Gazette_No_Spcial_of_04.11.2020.pdf")["special"] is True
    # A slip in the date leaves the issue for the reviewer, rather than guessing.
    assert rwanda.parse_gazette("Official_Gazette_N___Special_of_18.022021_Uburezi.pdf")["parsed"] is False


def test_a_listed_file_may_be_a_little_larger_than_shown_but_not_much_more():
    assert rwanda.size_limit({"size": "71 MB"}) == int(71 * 1024**2 * 1.25)
    assert rwanda.size_limit({"size": "436 KB"}) == rwanda.MAX_BYTES
    assert rwanda.size_limit({"size": "900 MB"}) == rwanda.LARGEST_GAZETTE


def test_the_crawler_says_who_it_is_and_adds_a_contact_only_when_set(monkeypatch):
    monkeypatch.delenv("ALVARY_CRAWLER_CONTACT", raising=False)
    assert filelist.user_agent() == "OpenAlvaryBot/0.1 (catalogue of official legal texts)"
    monkeypatch.setenv("ALVARY_CRAWLER_CONTACT", "https://example.org/contact")
    assert filelist.user_agent().endswith("; https://example.org/contact)")
    assert filelist.size_bytes("555 KB") == 568320 and filelist.listed_date("Sep 29, 2026") == "2026-09-29"
    assert filelist.size_bytes("1,004 KB") == 1004 * 1024 and filelist.size_bytes("1,5 MB") == 1572864


def bbox(*columns, width=600.0, lines=12):
    """A page as pdftotext -bbox-layout prints it: one block of words per column, line by line."""
    out = [f'<page width="{width}" height="840">']
    for (x0, x1), text in columns:
        for line in range(lines):
            y = 60 + line * 14
            x = x0
            words = text.split()
            for word in words[line % 3 :] + words[: line % 3]:  # lines differ, as printed text does
                w = 6 * len(word)
                if x + w > x1:
                    break
                out.append(f'<word xMin="{x}" yMin="{y}" xMax="{x + w}" yMax="{y + 10}">{word}</word>')
                x += w + 4
    out.append("</page>")
    return "<doc>" + "".join(out) + "</doc>"


KIN = "Ingingo ya mbere Itegeko rigena ishyirwaho ry ikigo na mu Rwanda cyangwa kandi"
ENG = "Article One This Law determines the establishment of the institution and shall be"
FRA = "Article premier La présente loi porte création de la institution et des règles du"


def test_a_three_language_page_is_split_into_its_columns_and_languages():
    from ingestion import gazette_layout

    page = bbox(((40, 210), KIN), ((225, 395), ENG), ((410, 580), FRA))
    analysed = gazette_layout.analyse(gazette_layout.words(page))
    assert analysed[0]["layout"] == "three_columns"
    assert analysed[0]["languages"] == ["rw", "en", "fr"]
    single = gazette_layout.analyse(gazette_layout.words(bbox(((40, 580), ENG))))
    assert single[0]["layout"] == "single" and single[0]["languages"] == ["en"]
    empty = gazette_layout.analyse(gazette_layout.words('<doc><page width="600" height="840"></page></doc>'))
    assert empty[0]["layout"] == "no_text" and not empty[0]["text_layer"]
    damaged = gazette_layout.words(
        page.replace("</doc>", "")
        + '<page width="0" height="0"><word xMin="1" yMin="1" xMax="9" yMax="9">x</word></page></doc>'
    )
    assert len(damaged) == 2 and damaged[1]["missing"] and not damaged[1]["words"]
    assert damaged[1]["width"] == damaged[0]["width"] and gazette_layout.columns(damaged[1]) == []
    summary = gazette_layout.summary(analysed + single)
    assert summary["layouts"] == {"three_columns": 1, "single": 1}
    assert summary["three_column_language_orders"] == {"rw | en | fr": 1}


def test_fetching_needs_an_approved_selection_of_catalogued_files_on_allowed_hosts(tmp_path, monkeypatch):
    import json

    import pytest

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    unapproved = tmp_path / "selection.json"
    unapproved.write_text(json.dumps({"items": ["x"]}))
    with pytest.raises(ValueError, match="approved_by"):
        rwanda.load_selection(unapproved)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    crawl = {
        "complete": True,
        "outcome": "ok",
        "pages_read": 1,
        "files": [
            {
                "url": "https://elsewhere.example/a.pdf",
                "name": "a.pdf",
                "size": "1 MB",
                "modified": "",
                "folder": "/",
            },
        ],
    }
    ledger.observe_listing("rlrc-laws", BASE, "weekly", crawl, "run-1")
    ledger.save()
    selection = {
        "approved_by": "operator",
        "approved_at": "2026-10-11",
        "purpose": "sample",
        "items": ["rlrc-laws:https://elsewhere.example/a.pdf"],
    }
    with pytest.raises(ValueError, match="not on an allowed host"):
        rwanda.fetch_selection(selection)
    with pytest.raises(ValueError, match="not in the catalogue"):
        rwanda.fetch_selection({**selection, "items": ["rlrc-laws:https://www.rlrc.gov.rw/unknown.pdf"]})


def test_every_kind_read_from_an_rlrc_name_is_a_kind_of_the_common_record():
    from schema.record import FAMILIES

    kinds = {kind for _, listed in FAMILIES.values() for kind in listed}
    assert set(rwanda.KINDS.values()) <= kinds, set(rwanda.KINDS.values()) - kinds


def test_rlrc_names_of_every_era_and_kind_give_their_kind():
    folder = "/user_upload/RLRC/Laws_of_Rwanda_v2/Domestic_laws/Repealed_laws/10._Business/10.4._Insurance/"
    cases = {
        "10.4.1.1._DECRET-LOI_NO_20-75-1975__RELATIF_AUX_ASSURANCES-J.O._NO_13-1.7.1975.pdf": "decree_law",
        "4.1.2._D.L._N0_22-81-1981MODIFIANT_L_ARTICLE_135.pdf": "decree_law",
        "10.16.2.12._O.L._N0_69_173___Regime_postal-BORU_N0_14_31.7.1960.pdf": "ordinance",
        "9.7.12_ORDONNANCE_LEGISLATIVE_N___22383_DU_11_DECEMBRE_1956.pdf": "ordinance",
        "10.4.2.8._Financement_du_fond_de_garantie__AM_no_11-05_de_1975.pdf": "ministerial_order",
        "7.12.1.20._RDF__special_statute_P.O_no_044.01_of_2020.pdf": "presidential_order",
        "10.17.3._Prime_Minister_s_Order_determining_the_Regulatory_authority__n___028-03_of_2024": "prime_ministers_order",
        "7.11.4.1.9._Governing_Public_Inst__AMEND_ORL_No_092012OL_of_2012.pdf": "organic_law",
    }
    for name, kind in cases.items():
        assert rwanda.parse_rlrc(name, folder)["kind"] == kind, name
    treaties = "/user_upload/RLRC/Laws_of_Rwanda_v2/International_Legal_Instruments__ILI_/Multilateral/x/"
    assert rwanda.parse_rlrc("10.12.2._Berne_Convention_for_protection.pdf", treaties)["kind"] == "convention"
    assert (
        rwanda.parse_rlrc("Accord_commercial_entre_la_Republique_Rwandaise.pdf", treaties)["kind"]
        == "agreement"
    )


def test_a_bulk_fetch_records_a_failed_file_goes_on_and_stops_at_a_refusal_or_a_full_disk(
    tmp_path, monkeypatch
):
    import httpx
    import pytest

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    monkeypatch.setattr(rwanda, "RESERVE_BYTES", 0)  # this machine's own free space is not the test
    names = ("good", "notpdf", "refused", "later")
    files = [
        {
            "url": f"https://www.rlrc.gov.rw/fileadmin/{n}.pdf",
            "name": f"{n}.pdf",
            "size": "1 KB",
            "modified": "",
            "folder": "/",
        }
        for n in names
    ]
    ledger = Ledger(tmp_path / "sync-ledger.json")
    ledger.observe_listing(
        "rlrc-laws",
        BASE,
        "weekly",
        {"complete": True, "outcome": "ok", "pages_read": 1, "files": files},
        "run-1",
    )
    ledger.save()
    answers = {
        "good": (200, b"%PDF-1.4 a"),
        "notpdf": (200, b"<html>"),
        "refused": (429, b""),
        "later": (200, b"%PDF-1.4 b"),
    }

    def site(request):
        code, body = answers[request.url.path.rsplit("/", 1)[-1][:-4]]
        return httpx.Response(code, content=body)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(site), **kw))
    items = [f"rlrc-laws:{f['url']}" for f in files]
    selection = {"approved_by": "operator", "approved_at": "2026-10-12", "purpose": "bulk", "items": items}
    with pytest.raises(rwanda.FetchStopped, match="429"):
        rwanda.fetch_selection(selection, delay=0, keep_going=True, log=lambda message: None)
    held = Ledger(tmp_path / "sync-ledger.json").data["items"]
    assert held[items[0]].get("sha256")
    assert held[items[1]]["history"][-1]["change"] == "fetch failed"  # not a PDF: recorded, and on
    assert not held[items[3]].get("sha256")  # never asked for after the refusal
    answers["refused"] = (200, b"%PDF-1.4 c")
    monkeypatch.setattr(rwanda, "RESERVE_BYTES", 10**18)
    with pytest.raises(rwanda.FetchStopped, match="free"):
        rwanda.fetch_selection(selection, delay=0, keep_going=True, log=lambda message: None)
    assert set(rwanda.bulk_selection("operator", "bulk", ["rlrc-laws"])["items"]) == set(items[1:])


def test_rlrc_listing_suggests_legal_status_and_subjects_for_a_gazette_law(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    (tmp_path / "catalogue").mkdir()
    root = "/user_upload/RLRC/Laws_of_Rwanda_v2/Domestic_laws/"
    files = [
        {
            "name": "8.3.4._LAW_N0_28-2012__DIRECT_TAX_ON_INCOME.pdf",
            "folder": root + "Repealed_laws/8._Taxation/8.3._Income_tax/",
            "parsed": {
                "kind": "law",
                "number": "28-2012",
                "year": 2012,
                "status": "repealed",
                "subject_code": "8.3.4",
            },
        },
        {
            "name": "6.6.11._Criminal_Procedure__Law_No_027_of_2019.pdf",
            "folder": root + "Laws_in_force/6._Judicial/6.6._Criminal_procedure/",
            "parsed": {
                "kind": "law",
                "number": "027",
                "year": 2019,
                "status": "in_force",
                "subject_code": "6.6.11",
            },
        },
    ]
    (tmp_path / "catalogue" / "rlrc-laws.json").write_text(
        json.dumps({"checked_at": "2026-10-11T04:49:47Z", "files": files})
    )
    index, checked = rwanda.rlrc_index()
    repealed = rwanda.rlrc_status(index, checked, "law", "28/2012", "2012")
    assert repealed["status.legal"] == "repealed" and repealed["status.as_of"] == "2026-10-11"
    assert repealed["classification.subjects"] == ["Taxation › Income tax"]
    assert "among the repealed laws" in repealed["status.note"]
    assert rwanda.rlrc_status(index, checked, "law", "027/2019", "2019")["status.legal"] == "in_force"
    assert rwanda.rlrc_status(index, checked, "law", "055/2024", "2024") == {}  # not listed: left unknown


def test_a_network_outage_is_waited_out_not_skipped_and_a_long_one_stops_the_run(tmp_path, monkeypatch):
    import shutil

    import httpx
    import pytest

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    monkeypatch.setattr(rwanda, "RESERVE_BYTES", 0)
    url = "https://www.minijust.gov.rw/fileadmin/a.pdf"
    ledger = Ledger(tmp_path / "sync-ledger.json")
    files = [{"url": url, "name": "a.pdf", "size": "1 KB", "modified": "", "folder": "/"}]
    ledger.observe_listing(
        "minijust-gazette",
        BASE,
        "daily",
        {"complete": True, "outcome": "ok", "pages_read": 1, "files": files},
        "run-1",
    )
    ledger.save()
    outage = {"left": 2}

    def site(request):
        if outage["left"]:
            outage["left"] -= 1
            raise httpx.ConnectError("nodename nor servname provided, or not known")
        return httpx.Response(200, content=b"%PDF-1.4 a")

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(site), **kw))
    selection = {
        "approved_by": "operator",
        "approved_at": "2026-10-12",
        "purpose": "bulk",
        "items": [f"minijust-gazette:{url}"],
    }
    waited = []
    results = rwanda.fetch_selection(
        selection, delay=0, keep_going=True, log=lambda m: None, sleep=waited.append
    )
    assert results[0]["fetched"] is True and waited == [30, 60]  # the same file, tried again after waits
    outage["left"] = 100
    shutil.rmtree(tmp_path / "sources")  # the file is gone again: it must be fetched anew
    ledger = Ledger(tmp_path / "sync-ledger.json")
    ledger.data["items"][f"minijust-gazette:{url}"].pop("sha256")
    ledger.save()
    with pytest.raises(rwanda.FetchStopped, match="network"):
        rwanda.fetch_selection(selection, delay=0, keep_going=True, log=lambda m: None, sleep=lambda s: None)


def test_the_survey_sums_files_by_source_and_year_and_prices_the_scanned_pages(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    (tmp_path / "survey").mkdir()
    rows = [
        {
            "source": "minijust-gazette",
            "year": "2017",
            "pages": 253,
            "scanned_pages": 182,
            "text_pages": 253,
            "tables": 1,
            "annex_pages": 170,
            "in_three_languages": 7,
            "instruments": {"presidential_order": 7},
        },
        {
            "source": "minijust-gazette",
            "year": "2024",
            "pages": 394,
            "scanned_pages": 0,
            "text_pages": 394,
            "tables": 0,
            "annex_pages": 0,
            "in_three_languages": 1,
            "instruments": {"law": 1},
        },
        {"source": "rlrc-laws", "year": None, "error": "PdfReadError: broken"},
    ]
    for k, row in enumerate(rows):
        (tmp_path / "survey" / f"{k}.json").write_text(json.dumps(row))
    summary = rwanda.survey_summary(price_per_1000_pages=10.0)
    every = summary["by"]["all"]
    assert (summary["files_surveyed"], summary["errors"]) == (3, 1)
    assert (every["files"], every["pages"], every["scanned_pages"]) == (2, 647, 182)
    assert every["document_ai_cost_usd"] == 1.82 and every["instruments"] == {
        "presidential_order": 7,
        "law": 1,
    }
    assert summary["by"]["minijust-gazette 2017"]["scanned_pages"] == 182


def test_two_fetches_sharing_the_ledger_keep_each_others_records(tmp_path):
    files = [
        {
            "url": f"https://www.rlrc.gov.rw/fileadmin/{n}.pdf",
            "name": f"{n}.pdf",
            "size": "1 KB",
            "modified": "",
            "folder": "/",
        }
        for n in ("a", "b")
    ]
    first = Ledger(tmp_path / "sync-ledger.json")
    first.observe_listing(
        "rlrc-laws",
        BASE,
        "weekly",
        {"complete": True, "outcome": "ok", "pages_read": 1, "files": files},
        "run-1",
    )
    first.save()
    a, b = (f"rlrc-laws:{f['url']}" for f in files)
    one, two = Ledger(tmp_path / "sync-ledger.json"), Ledger(tmp_path / "sync-ledger.json")
    one.fetched(a, "1" * 64, 10)
    two.fetched(b, "2" * 64, 20)
    one.save_items([a])
    two.save_items([b])  # written after the other: it must not undo the first's record
    on_disk = Ledger(tmp_path / "sync-ledger.json").data["items"]
    assert on_disk[a]["sha256"] == "1" * 64 and on_disk[b]["sha256"] == "2" * 64
    assert two.data["items"][a]["sha256"] == "1" * 64  # and each sees what the other wrote


def test_a_word_document_is_taken_as_it_is_and_a_damaged_file_is_not():
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    assert rwanda.file_kind(buffer.getvalue()) == (".docx", rwanda.DOCX)
    assert rwanda.file_kind(b"%PDF-1.7 ...") == (".pdf", "application/pdf")
    assert rwanda.file_kind(b"\x00" * 10 + b"%PDF-1.4") == (".pdf", "application/pdf")  # a little junk before
    assert rwanda.file_kind(b"\x00" * 4096) is None  # damaged at the source
    assert rwanda.file_kind(b'o"\n      ]\n ') is None


def test_a_word_document_is_passed_over_by_prepare_and_the_survey_not_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    item = "rlrc-laws:https://www.rlrc.gov.rw/x/DECRET-LOI.docx"
    ledger.data["items"][item] = {
        "source": "rlrc-laws",
        "url": "https://www.rlrc.gov.rw/x/DECRET-LOI.docx",
        "listed": {"name": "DECRET-LOI.docx"},
        "sha256": "ab" * 32,
        "stored": "gs://bucket/sources/rw/rlrc-laws/" + "ab" * 32 + ".docx",
        "format": "docx",
    }
    ledger.save()

    class NoStore:
        def get(self, name):
            raise AssertionError(f"a Word document is not read as a PDF: {name}")

    said = []
    collection = rwanda.LocalCollection(tmp_path / "collection")
    rwanda.prepare_selection({"items": [item]}, log=said.append, collection=collection, store=NoStore())
    assert said == ["not prepared (a Word document; not yet read by this pipeline): DECRET-LOI.docx"]
    assert rwanda.survey(store=NoStore(), log=said.append)["files_surveyed"] == 0


def test_scanned_pages_are_read_once_per_file_from_the_bucket_within_the_approved_budget(
    tmp_path, monkeypatch
):
    import io
    import json
    from types import SimpleNamespace

    import google.api_core.exceptions
    from pypdf import PdfReader, PdfWriter

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    monkeypatch.setattr(rwanda.ruled_tables, "image_pages", lambda pdf: {2})  # page 2 is a scan
    writer = PdfWriter()
    writer.add_blank_page(600, 840)
    writer.add_blank_page(600, 840)
    two_pages = io.BytesIO()
    writer.write(two_pages)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    (tmp_path / "survey").mkdir()
    files = {"a": ("a1", 1), "b": ("b1", 1), "c": ("c1", 5)}  # sha: (item, scanned pages found)
    for sha, (item, pages) in files.items():
        ledger.data["items"][item] = {
            "source": "rlrc-laws",
            "listed": {"name": item},
            "sha256": sha,
            "stored": "gs://x",
        }
        (tmp_path / "survey" / f"{sha}.json").write_text(json.dumps({"item": item, "scanned_pages": pages}))
    ledger.data["items"]["a2"] = {
        **ledger.data["items"]["a1"],
        "listed": {"name": "a2"},
    }  # the same file twice
    ledger.data["items"]["d1"] = {
        "source": "rlrc-laws",
        "listed": {"name": "d1"},
        "sha256": "d",
        "stored": "gs://x",
    }
    (tmp_path / "survey" / "d.json").write_text(json.dumps({"item": "d1", "scanned_pages": 1}))
    ledger.save()

    class Store:
        put_names = []

        def list(self, prefix):
            return [f"{prefix}d.json"]  # d was read before

        def get(self, name):
            assert name.startswith("sources/rw/rlrc-laws/") and name.endswith(".pdf")
            return two_pages.getvalue()

        def put(self, name, data, content_type, replace=False):
            self.put_names.append(name)

    class Reader:
        def read(self, part):
            return SimpleNamespace(pages=[{"text": "read"} for _ in PdfReader(str(part)).pages])

        def version(self):
            return {"reader": "fake"}

    said = []
    result = rwanda.read_scans(log=said.append, store=Store(), max_pages=3, files_at_once=2, reader=Reader())
    assert result["pages_read"] == 2 and result["left"] == 1 and "budget of 3" in result["stopped"]
    assert sorted(Store.put_names) == ["readings/rw/docai/a.json", "readings/rw/docai/b.json"]
    assert json.loads((tmp_path / "docai" / "a.json").read_text())["pages"] == {"2": {"text": "read"}}

    class Refused(Reader):
        def read(self, part):
            raise google.api_core.exceptions.PermissionDenied("billing is disabled")

    result = rwanda.read_scans(log=said.append, store=Store(), max_pages=100, reader=Refused())
    assert result["pages_read"] == 0 and result["stopped"].startswith("stopped: Document AI refused")


def test_the_cloud_job_reads_its_share_of_the_work_list_without_a_ledger(tmp_path, monkeypatch):
    import io
    import json
    from types import SimpleNamespace

    from pypdf import PdfReader, PdfWriter

    from ingestion import scan_job

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    (tmp_path / "survey").mkdir()
    for item, sha, pages in [("x1", "x", 3), ("y1", "y", 9), ("z1", "z", 5), ("x2", "x", 3)]:
        ledger.data["items"][item] = {
            "source": "rlrc-laws",
            "listed": {"name": item},
            "sha256": sha,
            "stored": "gs://b",
        }
        (tmp_path / "survey" / f"{item}.json").write_text(json.dumps({"item": item, "scanned_pages": pages}))
    ledger.save()
    worklist = rwanda.scan_worklist({"approved_by": "operator", "max_pages": 20, "basis": "test"})
    assert [f["sha256"] for f in worklist["files"]] == ["y", "z", "x"]  # largest first, each file once
    assert worklist["pages"] == 17
    assert [f["sha256"] for f in scan_job.share(worklist["files"], 0, 2)] == ["y", "x"]
    assert [f["sha256"] for f in scan_job.share(worklist["files"], 1, 2)] == ["z"]

    # In the cloud: no ledger, no survey; the work list says what each file is.
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    monkeypatch.setattr(rwanda, "STAGING", cloud)
    monkeypatch.setattr(rwanda.ruled_tables, "image_pages", lambda pdf: {1})
    writer = PdfWriter()
    writer.add_blank_page(600, 840)
    one_page = io.BytesIO()
    writer.write(one_page)
    stored = []

    class Store:
        def list(self, prefix):
            return []

        def get(self, name):
            return one_page.getvalue()

        def put(self, name, data, content_type, replace=False):
            stored.append(name)

    class Reader:
        def read(self, part):
            return SimpleNamespace(pages=[{"words": []} for _ in PdfReader(str(part)).pages], raw={})

        def version(self):
            return {"reader": "fake"}

    result = rwanda.read_scans(
        store=Store(),
        max_pages=20,
        kind="ocr",
        reader=Reader(),
        worklist=scan_job.share(worklist["files"], 1, 2),
    )
    assert result["pages_read"] == 1 and stored == ["readings/rw/ocr/z.json"]


def test_scan_progress_counts_the_work_list_files_each_reader_has_read():
    import json

    worklist = {
        "pages": 12,
        "files": [
            {"sha256": "a", "scanned_pages": 9},
            {"sha256": "b", "scanned_pages": 3},
        ],
    }

    class Store:
        def get(self, name):
            assert name == rwanda.WORKLIST
            return json.dumps(worklist).encode()

        def list(self, prefix):
            return {
                "readings/rw/ocr/": [f"{prefix}a.json", f"{prefix}b.json"],
                "readings/rw/docai/": [f"{prefix}b.json"],
            }[prefix]

    assert rwanda.scan_progress(Store()) == {
        "files": 2,
        "pages": 12,
        "ocr": {"files": 2, "pages": 12},
        "layout": {"files": 1, "pages": 3},
    }


def test_in_a_cloud_job_the_text_layer_is_read_by_pdftotext_in_its_own_container(tmp_path, monkeypatch):
    import subprocess

    from ingestion import gazette_layout

    seen = []

    def run(command, **kwargs):
        seen.append(command)
        kwargs["stdout"].write(
            b"Pages: 2\nPage    1 rot:   0\nPage    2 rot:  90\n"
            if "pdfinfo" in command
            else b'<doc><page width="600" height="840"></page><page width="600" height="840"></page></doc>'
        )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(gazette_layout.subprocess, "run", run)
    monkeypatch.setattr("ingestion.tools.shutil.which", lambda name, path=None: name)
    monkeypatch.setenv("ALVARY_TEXT_LAYER", "direct")
    pages = gazette_layout.text_layer(tmp_path / "issue.pdf")
    assert "pdftotext" in seen[0] and "-bbox-layout" in seen[0] and "docker" not in seen[0]
    assert "pdfinfo" in seen[1]
    assert (pages[0]["width"], pages[1]["width"], pages[1]["height"]) == (600.0, 840.0, 600.0)


def test_a_turned_page_has_the_size_it_is_shown_at_as_its_words_do():
    """pdftotext places a landscape page's words (/Rotate 90 or 270) on the turned page but states its
    size unturned: the size is swapped, so a word's position is a share of the page it is on."""
    from ingestion import gazette_layout

    html = (
        '<doc><page width="595.22" height="842"><word xMin="731" yMin="40" xMax="760" yMax="48">15/04/2007</word>'
        '</page><page width="595.22" height="842"></page></doc>'
    )
    turned = gazette_layout.words(html, gazette_layout.rotations("Page    1 rot:   90\nPage    2 rot:   0"))
    assert (turned[0]["width"], turned[0]["height"]) == (842.0, 595.22)
    assert turned[0]["words"][0]["xmax"] / turned[0]["width"] < 1  # on the page, as Google's OCR places it
    assert (turned[1]["width"], turned[1]["height"]) == (595.22, 842.0)
    assert gazette_layout.rotations("Page   12 rot:  270") == {12: 270}
    assert gazette_layout.words(html)[0]["width"] == 595.22  # no rotations known: as stated


def test_an_issue_prepared_by_an_older_pipeline_is_prepared_again_and_the_manifest_reads_both():
    import json

    from ingestion import rw_gazette

    class Store:
        def __init__(self):
            self.objects = {
                "collections/rw/issues/old.json": json.dumps([{"id": "rw-law-1-2001-en"}]).encode(),
            }

        def exists(self, name):
            return name in self.objects

        def get(self, name):
            return self.objects[name]

        def put(self, name, data, content_type, replace=False):
            self.objects[name] = data

        def list(self, prefix):
            return sorted(n for n in self.objects if n.startswith(prefix))

    store = Store()
    collection = rwanda.BucketCollection(store)
    assert not collection.done("old")  # a bare list: an older pipeline's index
    collection.finish_issue("new", [{"id": "rw-law-2-2002-en"}], {"ocr": False, "docai": False})
    assert collection.done("new")
    store.objects["readings/rw/ocr/new.json"] = b"{}"  # its scans read since: prepared again
    assert not collection.done("new")
    collection.finish_issue("new", [{"id": "rw-law-2-2002-en"}], {"ocr": True, "docai": False})
    assert collection.done("new")
    store.objects["readings/rw/ocr-check/new.json"] = b'{"pages": [{"page": 1}]}'  # its layer checked since
    assert not collection.done("new")
    checked = rwanda.reading_fingerprint("ocr-check", "new", store)
    collection.finish_issue(
        "new", [{"id": "rw-law-2-2002-en"}], {"ocr": True, "docai": False, "ocr-check": checked}
    )
    assert collection.done("new")
    store.objects["readings/rw/ocr-check/new.json"] = (
        b'{"pages": [{"page": 1}, {"page": 2}]}'  # a later batch
    )
    assert not collection.done("new")
    assert json.loads(store.objects["collections/rw/issues/new.json"])["pipeline"] == rw_gazette.PIPELINE
    collection.save_manifest(rwanda.new_manifest())
    manifest = json.loads(store.objects["collections/rw/manifest.json"])
    assert [d["id"] for d in manifest["documents"]] == ["rw-law-1-2001-en", "rw-law-2-2002-en"]


def test_the_prepare_job_takes_its_share_and_the_state_from_the_bucket(tmp_path):
    from ingestion import prepare_job

    assert prepare_job.share(["a", "b", "c", "d", "e"], 1, 2) == ["b", "d"]

    class Store:
        objects = {
            "state/rw/sync-ledger.json": b'{"items": {}}',
            "state/rw/catalogue/rlrc-laws.json": b'{"files": []}',
            "state/rw/catalogue/notes.txt": b"not json",
        }

        def get(self, name):
            return self.objects[name]

        def list(self, prefix):
            return sorted(n for n in self.objects if n.startswith(prefix))

    prepare_job.fetch_state(Store(), tmp_path)
    assert (tmp_path / "sync-ledger.json").exists() and (tmp_path / "catalogue" / "rlrc-laws.json").exists()
    assert not (tmp_path / "catalogue" / "notes.txt").exists()


def test_a_manifest_entry_is_light_and_its_details_go_beside_it():
    document = {
        "id": "rw-law-1-2001-en",
        "title": "Law n° 1/2001",
        "summary": {"pages": 6, "flags": {"high": 1, "medium": 2, "low": 0}},
        "suggested": {"identity.number": "1/2001"},
        "suggested_legal": {"status.legal": {"value": "in_force", "page": None, "evidence": "Listed."}},
        "issue": {"name": "OG n° 1"},
        "alignment": {"aligned": True},
        "also_printed_as": None,
    }
    entry, details = rwanda.split_entry(document)
    assert entry == {
        "id": "rw-law-1-2001-en",
        "title": "Law n° 1/2001",
        "page_count": 6,
        "flag_counts": {"high": 1, "medium": 2, "low": 0},
    }
    assert set(details) == {"suggested", "suggested_legal", "issue", "alignment"}


def test_a_prepare_task_notes_a_file_it_cannot_prepare_and_goes_on(monkeypatch, capsys):
    import json

    from ingestion import prepare_job

    ledger = {"items": {name: {"stored": "gs://b"} for name in ("a", "b", "c")}}

    class Store:
        def get(self, name):
            return json.dumps(ledger).encode()

        def list(self, prefix):
            return []

        def exists(self, name):
            return False

    monkeypatch.setenv("PREPARE_COUNTRY", "rw")
    prepared, saved = [], []
    monkeypatch.setattr(rwanda, "STAGING", rwanda.STAGING)  # the job points it at its own folder
    monkeypatch.setattr(prepare_job.corpus_store, "open_store", Store)
    monkeypatch.setattr(rwanda.BucketCollection, "save_manifest", lambda self, manifest: saved.append(1))

    def prepare(selection, **kwargs):
        [item] = selection["items"]
        assert kwargs["save"] is False
        if item == "b":
            raise ZeroDivisionError("float division by zero")
        prepared.append(item)
        return {"documents": 0, "instruments": [{"work": item}]}

    monkeypatch.setattr(rwanda, "prepare_selection", prepare)
    assert prepare_job.main() == 0
    assert prepared == ["a", "c"] and saved == [1]
    out = capsys.readouterr().out
    assert "failed b: ZeroDivisionError" in out and '"failed": 1' in out


def test_an_order_numbered_again_each_year_takes_its_year_and_one_document_is_kept_per_id():
    assert rwanda.work_id("presidential_order", "002/01", "2022") == "rw-presidential-order-002-01-2022"
    assert rwanda.work_id("law", "055/2024", "2024") == "rw-law-055-2024"  # the year is in the number
    assert rwanda.work_id("law", "1964-02-19", "1964") == "rw-law-1964-02-19"
    rlrc = {
        "id": "rw-law-055-2024-en",
        "url": "https://www.rlrc.gov.rw/x.pdf",
        "source_object": "sources/rw/rlrc-laws/b.pdf",
        "objects": "files/b/",
        "scanned_pages": [],
        "flag_counts": {"high": 0},
    }
    gazette = {
        **rlrc,
        "url": "https://www.minijust.gov.rw/y.pdf",
        "source_object": "sources/rw/minijust-gazette/g.pdf",
        "objects": "files/g/",
        "flag_counts": {"high": 3},
    }
    other = {**rlrc, "id": "rw-law-056-2024-en"}
    [first, second] = rwanda.one_per_id([rlrc, other, gazette])
    assert first["objects"] == "files/g/"  # the Official Gazette's printing is the one reviewed
    assert first["other_sources"] == [
        {"url": rlrc["url"], "source_object": rlrc["source_object"], "objects": "files/b/"}
    ]
    assert second["id"] == "rw-law-056-2024-en" and "other_sources" not in second


def test_each_source_files_documents_are_kept_in_its_own_folder():
    import json

    class Store:
        def __init__(self):
            self.objects = {}

        def put(self, name, data, content_type, replace=False):
            self.objects[name] = data

    store = Store()
    collection = rwanda.BucketCollection(store)
    collection.write("rw-law-1-2001-en", {"pages": []}, {"sha256": "abc"}, None)
    collection.finish_issue("abc", [{"id": "rw-law-1-2001-en", "suggested": {"x": 1}}])
    assert {
        "collections/rw/files/abc/rw-law-1-2001-en.reading.json",
        "collections/rw/files/abc/rw-law-1-2001-en.provenance.json",
        "collections/rw/files/abc/rw-law-1-2001-en.document.json",
    } <= set(store.objects)
    index = json.loads(store.objects["collections/rw/issues/abc.json"])
    assert index["documents"][0]["objects"] == "files/abc/"


def test_a_law_links_to_the_laws_it_repeals_and_amends_and_they_link_back():
    def doc(work, language="en", **more):
        return {
            "id": f"{work}-{language}",
            "work": work,
            "language": language,
            "title": f"Title of {work}",
            **more,
        }

    cites = [
        {
            "kind": "repeals",
            "target": "Law nº 028/2023 of 19/05/2023 on examples",
            "instrument": "law",
            "number": "028/2023",
            "year": "2023",
        },
        {
            "kind": "amends",
            "target": "Law n° 66/2018 of 30/08/2018 regulating labour",
            "instrument": "law",
            "number": "066/2018",
            "year": "2018",
            "note": "Article 44",
        },
        {
            "kind": "repeals",
            "target": "Law n° 08/99 of 18/06/1999 on banks",
            "instrument": "law",
            "number": "08/99",
            "year": "1999",
        },
        {
            "kind": "repeals",
            "target": "Presidential Order n° 046/01 of 29/05/2019",
            "instrument": "presidential_order",
            "number": "046/01",
            "year": "2019",
        },
    ]
    documents = [
        doc("rw-law-001-2025", cites=cites),
        doc("rw-law-001-2025", "fr", cites=cites),
        doc("rw-law-28-2023"),
        doc("rw-law-66-2018", "rw"),
        doc("rw-presidential-order-46-01-2019"),
        doc("rw-law-28-2023", part="annex-1", id="rw-law-28-2023-annex-1-en"),
    ]
    linked = {d["id"]: d.get("relations") for d in rwanda.link_works(documents)}
    assert (
        linked["rw-law-001-2025-en"]
        == linked["rw-law-001-2025-fr"]
        == [
            {
                "kind": "repeals",
                "target": "Law nº 028/2023 of 19/05/2023 on examples",
                "target_id": "rw-law-28-2023",
            },
            {
                "kind": "amends",
                "target": "Law n° 66/2018 of 30/08/2018 regulating labour",
                "target_id": "rw-law-66-2018",
                "note": "Article 44",
            },
            {"kind": "repeals", "target": "Law n° 08/99 of 18/06/1999 on banks"},  # not in the collection
            {
                "kind": "repeals",
                "target": "Presidential Order n° 046/01 of 29/05/2019",
                "target_id": "rw-presidential-order-46-01-2019",
            },
        ]
    )
    assert linked["rw-law-28-2023-en"] == [
        {"kind": "repealed_by", "target": "Title of rw-law-001-2025", "target_id": "rw-law-001-2025"}
    ]
    assert linked["rw-law-66-2018-rw"] == [
        {
            "kind": "amended_by",
            "target": "Title of rw-law-001-2025",
            "target_id": "rw-law-001-2025",
            "note": "Article 44",
        }
    ]
    assert linked["rw-law-28-2023-annex-1-en"] is None  # an annex is not the law
    assert (
        rwanda.work_key("rw-law-53bis-2013") == rwanda.work_key("rw-law-053-bis-2013") == "rw-law-53-bis-2013"
    )


def test_a_works_currency_follows_its_line_of_repeals_and_the_listing_and_its_parent_law():
    def doc(work, year, **more):
        return {
            "id": f"{work}-en",
            "work": work,
            "language": "en",
            "title": f"Title of {work}",
            "year": year,
            **more,
        }

    def cite(kind, number, year, instrument="law"):
        return {
            "kind": kind,
            "target": f"Law n° {number}",
            "instrument": instrument,
            "number": number,
            "year": year,
        }

    repealing = {"words": "Article 9: Law n° 1/2001 is repealed.", "page": 12}
    documents = [
        doc("rw-law-1-2001", 2001, listed="in_force"),
        doc("rw-law-2-2010", 2010, cites=[cite("repeals", "1/2001", "2001") | repealing]),
        doc("rw-law-3-2020", 2020, cites=[cite("repeals", "2/2010", "2010")]),
        doc("rw-law-4-2021", 2021, cites=[cite("amends", "3/2020", "2020")]),
        doc("rw-presidential-order-5-01-2012", 2012, cites=[cite("made_under", "2/2010", "2010")]),
        doc("rw-law-6-2005", 2005, listed="repealed"),
        doc("rw-law-7-2006", 2006),
    ]
    out = {d["work"]: d for d in rwanda.link_works(documents)}
    first = out["rw-law-1-2001"]["currency"]
    assert first["status"] == "repealed" and first["basis"] == "text"
    # With the words of the provision that repeals it, and their page in the repealing law.
    assert first["repealed_by"] == [{"work": "rw-law-2-2010", "title": "Title of rw-law-2-2010", **repealing}]
    assert out["rw-law-2-2010"]["currency"]["repealed_by"] == [
        {"work": "rw-law-3-2020", "title": "Title of rw-law-3-2020"}
    ]  # no words read: none carried
    assert first["latest"] == {"work": "rw-law-3-2020", "title": "Title of rw-law-3-2020"}
    assert first["disagrees"] == "RLRC's listing files it among the laws in force"
    assert "latest" not in out["rw-law-2-2010"]["currency"]  # what repealed it is in force
    assert out["rw-law-3-2020"]["currency"] == {
        "status": "unknown",
        "amended_by": [{"work": "rw-law-4-2021", "title": "Title of rw-law-4-2021"}],
    }
    assert out["rw-law-2-2010"]["enables"] == ["rw-presidential-order-5-01-2012"]
    assert "relations" not in out["rw-law-2-2010"] or all(
        link["kind"] != "enables" for link in out["rw-law-2-2010"]["relations"]
    )  # instruments made under a law are listed apart, not as its links
    order = out["rw-presidential-order-5-01-2012"]
    assert order["relations"] == [
        {"kind": "made_under", "target": "Law n° 2/2010", "target_id": "rw-law-2-2010"}
    ]
    assert order["currency"]["parents_repealed"] == [
        {"work": "rw-law-2-2010", "title": "Title of rw-law-2-2010",
         "repealed_by": [{"work": "rw-law-3-2020", "title": "Title of rw-law-3-2020"}]}
    ]  # fmt: skip
    assert out["rw-law-6-2005"]["currency"] == {"status": "repealed", "basis": "listing"}
    assert out["rw-law-7-2006"]["currency"] == {"status": "unknown"}


def test_a_file_listed_twice_is_prepared_once_under_the_same_entry_every_time():
    def entry(source, url, sha):
        return {"source": source, "url": url, "sha256": sha, "stored": bool(sha)}

    ledger = {
        "rlrc-b": entry("rlrc-laws", "https://www.rlrc.gov.rw/b/LAW_N0_53_2011_OF_23_JAN.pdf", "aaa"),
        "rlrc-a": entry("rlrc-laws", "https://www.rlrc.gov.rw/a/LAW_N0_53_2011__OF23_JAN.pdf", "aaa"),
        "gazette": entry("minijust-gazette", "https://www.minijust.gov.rw/og/x.pdf", "bbb"),
        "rlrc-copy": entry("rlrc-laws", "https://www.rlrc.gov.rw/c/copy.pdf", "bbb"),
        "pending": entry("rlrc-laws", "https://www.rlrc.gov.rw/d/not-yet.pdf", None),
    }
    items = sorted(ledger)
    kept = rwanda.one_per_file(ledger, items)
    assert kept == ["gazette", "pending", "rlrc-a"]  # the Gazette's copy; then the first address
    assert rwanda.one_per_file(ledger, list(reversed(items))) == ["rlrc-a", "pending", "gazette"]


def test_the_cloud_ocr_check_reads_each_files_unchecked_pages_and_merges_them(tmp_path):
    """SCAN_READER=check: the work list holds born-digital issues' unchecked pages (an issue with scan
    readings has its two readings); the job reads only pages not yet checked and merges them into
    the stored reading, keeping the pages read before, and fails a file whose reading it cannot read."""
    import json
    from io import BytesIO

    from pypdf import PdfWriter

    from ingestion.readers import Reading

    def pdf(pages):
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=595, height=842)
        out = BytesIO()
        writer.write(out)
        return out.getvalue()

    class Store:
        def __init__(self, objects):
            self.objects = objects

        def exists(self, name):
            return name in self.objects

        def get(self, name):
            if self.objects[name] is None:
                raise OSError("unreadable")
            return self.objects[name]

        def put(self, name, data, content_type, replace=False):
            self.objects[name] = data

    manifest = {
        "documents": [
            {"id": "a-en", "objects": "files/aaa/", "pages": [1, 3], "source_object": "sources/rw/g/aaa.pdf"},
            {"id": "b-en", "objects": "files/bbb/", "pages": [2, 4], "source_object": "sources/rw/g/bbb.pdf"},
            {"id": "s-en", "objects": "files/sss/", "pages": [1, 9], "source_object": "sources/rw/g/sss.pdf"},
        ]
    }
    store = Store(
        {
            "collections/rw/manifest.json": json.dumps(manifest).encode(),
            "collections/rw/issues/aaa.json": json.dumps(
                {"readings": {"ocr": False, "docai": False}}
            ).encode(),
            "collections/rw/issues/bbb.json": json.dumps({"readings": {}}).encode(),
            "collections/rw/issues/sss.json": json.dumps({"readings": {"ocr": True, "docai": True}}).encode(),
            "readings/rw/ocr-check/aaa.json": json.dumps(
                {"pages": [{"page": 1, "words": ["kept"]}]}
            ).encode(),
            "sources/rw/g/aaa.pdf": pdf(3),
            "sources/rw/g/bbb.pdf": pdf(4),
        }
    )
    worklist = rwanda.check_worklist(store, {"approved_by": "Owner", "max_pages": 10, "basis": "chat"})
    assert [(f["sha256"], f["pages"]) for f in worklist["files"]] == [("bbb", [2, 3, 4]), ("aaa", [2, 3])]
    assert worklist["pages"] == 5

    class Reader:
        def read(self, part):
            from pypdf import PdfReader

            count = len(PdfReader(str(part)).pages)
            return Reading(
                "docai-ocr", {}, [{"page": k, "words": ["new"]} for k in range(1, count + 1)], count, {}
            )

        def version(self):
            return {"processor": "p", "version": "v"}

    result = rwanda.check_layers(store, worklist["files"], 10, log=lambda m: None, reader=Reader())
    assert (result["files"], result["pages"], result["failed"], result["stopped"]) == (2, 5, [], None)
    merged = json.loads(store.objects["readings/rw/ocr-check/aaa.json"])
    assert [(p["page"], p["words"]) for p in merged["pages"]] == [(1, ["kept"]), (2, ["new"]), (3, ["new"])]
    assert merged["profile"] == rwanda.CHECK_PROFILE
    again = rwanda.check_layers(store, worklist["files"], 10, log=lambda m: None, reader=Reader())
    assert again["pages"] == 0  # all checked: a stopped run is run again
    store.objects["readings/rw/ocr-check/bbb.json"] = None  # stored but unreadable: never replaced
    failed = rwanda.check_layers(store, worklist["files"], 10, log=lambda m: None, reader=Reader())
    assert failed["failed"][0]["sha256"] == "bbb" and store.objects["readings/rw/ocr-check/bbb.json"] is None


def test_different_instruments_with_one_number_are_kept_apart_and_one_instrument_twice_stays_one():
    """Two laws printed with one number (here a misprint: 002/2024 dated 2025) came to share a work and
    its ids, and the manifest kept only one. Now the first dated keeps the ids, the other takes its
    date and names the files it is stored under, and both are marked; the same law from the Gazette
    and RLRC stays one work."""

    def doc(objects, title, language="en"):
        return {"id": f"rw-law-002-2024-{language}", "work": "rw-law-002-2024", "objects": objects,
                "title": title, "language": language,
                "versions": {"en": "rw-law-002-2024-en", "fr": "rw-law-002-2024-fr"}}  # fmt: skip

    ratify = doc(
        "files/aaa/",
        "Law n° 002/2024 of 17/01/2024 approving the ratification of the credit facility agreement",
    )
    amend = doc(
        "files/bbb/", "Law n° 002/2024 of 22/01/2025 amending law n° 045/2021 governing the financial centre"
    )
    copy = doc(
        "files/ccc/",
        "Law n° 002/2024 of 17/01/2024 approving the ratification of the credit facility agreement",
    )
    out, renamed = rwanda.separate_instruments([amend, ratify, copy])
    by_objects = {d["objects"]: d for d in out}
    assert by_objects["files/aaa/"]["id"] == by_objects["files/ccc/"]["id"] == "rw-law-002-2024-en"
    second = by_objects["files/bbb/"]
    assert second["id"] == "rw-law-002-2024-2025-01-22-en" and second["work"] == "rw-law-002-2024-2025-01-22"
    assert second["stored_as"] == "rw-law-002-2024-en" and renamed == {second["id"]: "rw-law-002-2024-en"}
    assert second["versions"]["fr"] == "rw-law-002-2024-2025-01-22-fr"
    assert second["shares_number_with"] == ["rw-law-002-2024"]
    assert by_objects["files/aaa/"]["shares_number_with"] == ["rw-law-002-2024-2025-01-22"]
    alone, none = rwanda.separate_instruments([ratify, copy])
    assert none == {} and all("shares_number_with" not in d for d in alone)


def test_a_documents_evidence_is_kept_beside_it_not_in_the_manifest():
    """The manifest is loaded whole by the workbench: the words and page of each suggested value stay in
    the document's own details file (2026-10-30: in the manifest they made it 120 MB, not 45)."""
    from ingestion import rwanda

    entry, details = rwanda.split_entry(
        {
            "id": "rw-law-1-2001-en",
            "suggested": {"identity.title": "X"},
            "suggested_evidence": {"identity.title": {"page": 2}},
        }
    )
    assert "suggested_evidence" not in entry and details["suggested_evidence"] == {
        "identity.title": {"page": 2}
    }


def test_shared_number_instruments_keep_their_ids_when_their_printed_title_replaces_the_files_name():
    """2026-11-01: two ordinances n° 111 from separate files were told apart by the dates in their titles,
    their files' names ("…30.6.1959…"); given their printed titles ("… du 30 juin 1959 …") they were
    renamed by their files' fingerprints. They are dated by the title their listing gave them."""

    def printing(key, listed, printed):
        return {"id": "rw-ordinance-111-fr", "work": "rw-ordinance-111", "objects": f"files/{key}/",
                "title": printed, "heading_title": listed, "language": "fr"}  # fmt: skip

    first = printing(
        "a" * 64, "Ord. n0 111 du 19.06.1959 objets perissables", "Ordonnance n° 111 du 19 juin 1959"
    )
    second = printing("b" * 64, "Ord. n0 111 du 30.6.1959 transports", "Ordonnance n° 111 du 30 juin 1959")
    out, _ = rwanda.separate_instruments([first, second])
    assert sorted(d["id"] for d in out) == ["rw-ordinance-111-1959-06-30-fr", "rw-ordinance-111-fr"]


def test_shared_number_instruments_whose_printed_titles_read_alike_stay_apart():
    """2026-11-01: ordinances n° 441/83 (hotels, 1959), 441/77 (hotels, 1960) and 441/206 (hides) each
    print "rendant exécutoire au Ruanda-Urundi l'ordonnance n° 41/… modifiant l'ordonnance …": compared
    by those titles they were taken for one instrument and two of them dropped from the manifest. Their
    files' titles tell them apart, as before, and keep their ids."""

    def printing(key, listed, printed):
        return {"id": "rw-ordinance-441-fr", "work": "rw-ordinance-441", "objects": f"files/{key}/",
                "title": printed, "heading_title": listed, "language": "fr"}  # fmt: skip

    hotels = printing(
        "a" * 64,
        "Ordonnance n0 441 83 15 mai 1959 exploitation hotels restaurants-pensions familiales n0 10 31.5.1959",
        "Ordonnance n° 441/83 du 15 mai 1959 rendant executoire au Ruanda-Urundi l'ordonnance n° 41/78 du "
        "14 fevrier 1959 modifiant l'ordonnance n° 41/291 du 2 septembre 1955 relative a l'exploitation "
        "des hotels, restaurants, pensions de famille et debits de boissons",
    )
    later = printing(
        "b" * 64,
        "Ordonnance n0 441 77 15 mars 1960 exploitation hotel restautents pension familiale debit boissons",
        "Ordonnance n° 441/77 du 15 mars 1960 rendant executoire au Ruanda-Urundi l'ordonnance n° 41/613 du "
        "10 decembre 1959 modifiant l'ordonnance n° 41/291 du 2 septembre 1955 relative l'exploitation "
        "des hotels, restaurants, pensions de famille et debits de boissons",
    )
    hides = printing(
        "c" * 64,
        "Ordonnance n0 441 206 du 26 octobre 1959-exportation peaux de bovins b.o.r.u. n0 20 30.10.1959",
        "Ordonnance n° 441/206 du 26 octobre 1959 rendant executoire au Ruanda-Urundi l'ordonnance n° 41/416 "
        "du 21 aout 1959 modifiant l'ordonnance n° 119/A.E. du 18 aout 1938 sur l'exportation des peaux",
    )
    out, _ = rwanda.separate_instruments([later, hides, hotels])
    assert sorted(d["id"] for d in out) == [
        "rw-ordinance-441-1959-10-30-fr",
        "rw-ordinance-441-bbbbbb-fr",
        "rw-ordinance-441-fr",
    ]
    assert len(rwanda.one_per_id(out)) == 3


def test_a_gazette_instruments_title_and_contents_begun_on_the_front_page_open_it():
    # Gazette n° 11 of 01/06/2008: Organic Law n° 13/2008's title begins at the foot of the front page
    # (kept out of the instruments' text); the rest of it and its contents on pages 2 to 4 were in no
    # document before 2026-11-18.
    def line(text, page):
        return {"text": text, "page": page}

    def stream(word, contents):
        return [
            line(f"COMPLEMENTING {word} N° 16/2004", 2),
            line(contents, 2),
            line("Article One: Crimes", 2),
            line(f"{word} N° 13/2008 OF 19/05/2008", 5),
            line("Article One: Crimes", 5),
        ]

    def found():
        return [{"versions": {lang: {"start": 3, "end": 5, "pages": [5, 5]} for lang in ("en", "fr")}}]

    streams = {
        "en": stream("ORGANIC LAW", "TABLE OF CONTENTS"),
        "fr": stream("LOI ORGANIQUE", "TABLE DES MATIÈRES"),
    }
    both = found()
    rwanda.contents_before_first(streams, both)
    assert [both[0]["versions"][lang]["pages"] for lang in ("en", "fr")] == [[2, 5], [2, 5]]
    assert both[0]["versions"]["en"]["start"] == 0
    # One language alone reaching back over pages where no other begins keeps its start (-i, 2026-11-18:
    # a Kinyarwanda order whose English and French begin on page 34 reached back to page 3).
    alone = {"en": streams["en"], "fr": [line("LOI ORGANIQUE N° 13/2008", 5)]}
    one = [
        {
            "versions": {
                "en": {"start": 3, "end": 5, "pages": [5, 5]},
                "fr": {"start": 0, "end": 1, "pages": [5, 5]},
            }
        }
    ]
    rwanda.contents_before_first(alone, one)
    assert one[0]["versions"]["en"]["start"] == 3 and one[0]["versions"]["en"]["pages"] == [5, 5]
    # Where another language already begins on that page, it reaches back.
    one[0]["versions"]["fr"]["pages"] = [2, 5]
    rwanda.contents_before_first(alone, one)
    assert one[0]["versions"]["en"]["pages"] == [2, 5]
    # An instrument that prints its own contents keeps its start: what stands before it is another's.
    own = {"en": streams["en"][:3] + [line("LAW N° 1/2008", 5), line("TABLE OF CONTENTS", 5)]}
    kept = [
        {
            "versions": {
                "en": {"start": 3, "end": 5, "pages": [5, 5]},
                "fr": {"start": 0, "end": 1, "pages": [2, 5]},
            }
        }
    ]
    rwanda.contents_before_first(own, kept)
    assert kept[0]["versions"]["en"]["start"] == 3


def test_rlrc_bis_separation_and_collision_disambiguation():
    index = {
        ("law", "6", 2021): [
            {
                "name": "Law 006/2021 on Investment Promotion",
                "folder": "/Laws_in_force/10._Business/10.1._Investment/",
                "parsed": {
                    "kind": "law",
                    "number": "006/2021",
                    "year": 2021,
                    "status": "in_force",
                    "subject_code": "10.1",
                },
            }
        ]
    }
    assert rwanda.rlrc_status(index, "2026-11-23", "law", "006/2021", "2021")["classification.subjects"] == [
        "Business › Investment"
    ]
    # 006bis/2021 must NEVER inherit 006/2021's subject
    assert rwanda.rlrc_status(index, "2026-11-23", "law", "006bis/2021", "2021") == {}

    # Year-less order citation ("011/01") must not match an arbitrary year
    docs = [
        {
            "id": "rw-presidential-order-11-01-2020-en",
            "work": "rw-presidential-order-11-01-2020",
            "language": "en",
            "title": "Presidential Order 011/01 on roads",
        },
        {
            "id": "rw-law-007-2023-en",
            "work": "rw-law-007-2023",
            "language": "en",
            "title": "Law 007/2023",
            "cites": [
                {
                    "kind": "made_under",
                    "target": "Presidential Order n° 011/01",
                    "instrument": "presidential_order",
                    "number": "011/01",
                    "year": "",
                }
            ],
        },
    ]
    linked = {d["id"]: d.get("relations") for d in rwanda.link_works(docs)}
    assert "target_id" not in linked["rw-law-007-2023-en"][0]


def test_an_issue_that_is_one_unnumbered_text_is_prepared_whole_with_its_title_page(tmp_path, monkeypatch):
    """A Gazette issue named in WHOLE_ISSUES opens no instrument: it is one text, its title page of few
    words, told in no language, included; an issue not named there still gives no document."""
    named, other = next(iter(rwanda.WHOLE_ISSUES)), "cd" * 32
    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    for sha in (named, other):
        url = f"https://www.minijust.gov.rw/{sha[:6]}.pdf"
        ledger.data["items"][f"minijust-gazette:{url}"] = {
            "source": "minijust-gazette",
            "url": url,
            "listed": {"name": "29bis_of_16.07.2018.pdf"},
            "sha256": sha,
            "stored": f"gs://bucket/sources/rw/minijust-gazette/{sha}.pdf",
        }
        folder = tmp_path / "sources" / "minijust-gazette"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sha}.pdf").write_bytes(b"%PDF-1.4")
        (folder / f"{sha}.json").write_text('{"retrieved_at": "2026-01-01T00:00:00Z", "bytes": 8}')
    ledger.save()

    def line(text, y):
        return {"text": text, "x0": 70.0, "x1": 500.0, "y0": y, "y1": y + 11}

    def split_page(number, language, texts):
        lines = [line(text, 100.0 + 20 * n) for n, text in enumerate(texts)]
        return {
            "page": number,
            "width": 595.0,
            "height": 842.0,
            "layout": "single",
            "columns": [{"language": language, "x0": 60.0, "x1": 530.0, "lines": lines}],
            "furniture": [],
        }

    body = ["A widget is made by its maker and is kept in the register that the maker keeps for it."] * 4
    pages = lambda *a: [split_page(1, None, ["Widget Guidelines"]), split_page(2, "en", body)]  # noqa: E731
    layer = [{"words": [], "width": 595.0, "height": 842.0} for _ in range(2)]
    monkeypatch.setattr(rwanda.gazette_layout, "text_layer", lambda pdf: layer)
    monkeypatch.setattr(rwanda.ruled_tables, "document_tables", lambda *a: {})
    monkeypatch.setattr(rwanda.ruled_tables, "image_pages", lambda pdf: set())
    monkeypatch.setattr(rwanda.rw_gazette, "split_issue", pages)
    collection = rwanda.LocalCollection(tmp_path / "collection")
    rwanda.prepare_selection(
        {"items": list(ledger.data["items"])}, log=lambda m: None, collection=collection, store=None
    )
    (document,) = collection.manifest()["documents"]
    assert document["id"] == "rw-guideline-public-private-partnership-2018-en"
    assert document["type"] == "guideline" and document["pages"] == [1, 2]


def test_an_audit_names_the_pages_turned_upright_to_be_read(tmp_path, monkeypatch):
    """The audit run (AuditCollection) counts, file by file, the pages printed sideways on a page that is
    not turned, which were turned upright before their columns were measured (gazette_layout.upright)."""
    sha = next(iter(rwanda.WHOLE_ISSUES))
    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    ledger = Ledger(tmp_path / "sync-ledger.json")
    url = "https://www.minijust.gov.rw/turned.pdf"
    ledger.data["items"][f"minijust-gazette:{url}"] = {
        "source": "minijust-gazette",
        "url": url,
        "listed": {"name": "29bis_of_16.07.2018.pdf"},
        "sha256": sha,
        "stored": f"gs://bucket/sources/rw/minijust-gazette/{sha}.pdf",
    }
    folder = tmp_path / "sources" / "minijust-gazette"
    folder.mkdir(parents=True)
    (folder / f"{sha}.pdf").write_bytes(b"%PDF-1.4")
    (folder / f"{sha}.json").write_text('{"retrieved_at": "2026-01-01T00:00:00Z", "bytes": 8}')
    ledger.save()

    def split_page(number, language, texts):
        lines = [
            {"text": t, "x0": 70.0, "x1": 500.0, "y0": 100.0 + 20 * n, "y1": 111.0 + 20 * n}
            for n, t in enumerate(texts)
        ]
        return {
            "page": number,
            "width": 595.0,
            "height": 842.0,
            "layout": "single",
            "columns": [{"language": language, "x0": 60.0, "x1": 530.0, "lines": lines}],
            "furniture": [],
        }

    body = ["A widget is made by its maker and is kept in the register that the maker keeps for it."] * 4
    pages = lambda *a: [split_page(1, None, ["Widget Guidelines"]), split_page(2, "en", body)]  # noqa: E731
    layer = [
        {"words": [], "width": 595.0, "height": 842.0},
        {"words": [], "width": 842.0, "height": 595.0, "upright": 90},
    ]
    monkeypatch.setattr(rwanda.gazette_layout, "text_layer", lambda pdf: layer)
    monkeypatch.setattr(rwanda.ruled_tables, "document_tables", lambda *a: {})
    monkeypatch.setattr(rwanda.ruled_tables, "image_pages", lambda pdf: set())
    monkeypatch.setattr(rwanda.rw_gazette, "split_issue", pages)
    collection = rwanda.AuditCollection()
    rwanda.prepare_selection(
        {"items": list(ledger.data["items"])}, log=lambda m: None, collection=collection, store=None
    )
    (report,) = collection.reports
    assert report["pages_turned"] == [2]


def test_no_page_with_words_leaves_an_issue_unseen(tmp_path, monkeypatch):
    """A law of four pages: page 2 is text four of whose lines end in a figure, which was taken for a table
    holding the whole page, and reached no document; page 3 holds words one under another that the layout
    places in no column (as a page printed sideways was read before gazette_layout.upright)."""
    import json

    from pypdf import PdfWriter
    from test_aligned_tables import LAW_TEXT, lines_of_text

    from ingestion import gazette_layout, rw_gazette

    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    monkeypatch.setattr(rwanda, "rlrc_index", lambda: ({}, None))

    def page(*texts):
        words = []
        for k, text in enumerate(texts):
            x = 60.0
            for token in text.split():
                width = 5.0 * len(token)
                words.append(
                    {"xmin": x, "xmax": x + width, "ymin": 90 + 24 * k, "ymax": 99 + 24 * k, "text": token}
                )
                x += width + 4
        return {"width": 612.0, "height": 800.0, "words": words}

    sideways = [
        {"xmin": x, "xmax": x + 10, "ymin": 100 + 60 * k, "ymax": 150 + 60 * k, "text": token}
        for x, text in (
            (100.0, "Seen and sealed with the Seal"),
            (200.0, "The Minister of Justice"),
            (500, "3"),
        )
        for k, token in enumerate(text.split())
    ]
    pages = [
        page(
            "LAW N° 5/1999 OF 12/03/1999 ON THE PROVINCES OF THE REPUBLIC",
            "Article 1: Purpose of this Law",
            "This Law governs the provinces of the Republic and the councils of the people.",
            "Article 2: The provinces",
        ),
        {"width": 612.0, "height": 800.0, "words": lines_of_text(*LAW_TEXT)},
        {"width": 612.0, "height": 800.0, "words": sideways},
        page("Article 3: Commencement", "This Law shall come into force on the day of its publication."),
    ]
    sha = "cd" * 32
    folder = tmp_path / "sources" / "rlrc-laws"
    folder.mkdir(parents=True)
    writer = PdfWriter()
    for _ in pages:
        writer.add_blank_page(612, 800)
    writer.write(folder / f"{sha}.pdf")
    (folder / f"{sha}.json").write_text(json.dumps({"retrieved_at": "2026-12-17T00:00:00Z", "bytes": 1}))
    monkeypatch.setattr(gazette_layout, "text_layer", lambda pdf: [dict(p) for p in pages])
    item = "rlrc-laws:https://www.rlrc.gov.rw/x/law-5-1999.pdf"
    ledger = Ledger(tmp_path / "sync-ledger.json")
    ledger.data["items"][item] = {
        "source": "rlrc-laws",
        "url": "https://www.rlrc.gov.rw/x/law-5-1999.pdf",
        "listed": {"name": "Law 5/1999.pdf"},
        "sha256": sha,
    }
    ledger.save()

    class Store:
        objects = {}

        def exists(self, name):
            return name in self.objects

        def get(self, name):
            return self.objects[name]

        def get_optional(self, name):
            return self.objects.get(name)

        def put(self, name, data, content_type, replace=False):
            self.objects[name] = data

        def list(self, prefix):
            return sorted(n for n in self.objects if n.startswith(prefix))

    store, said = Store(), []
    collection = rwanda.BucketCollection(store)
    rwanda.prepare_selection({"items": [item]}, log=said.append, collection=collection, store=store)
    index = json.loads(store.objects[f"collections/rw/issues/{sha}.json"])
    assert index["pipeline"] == rw_gazette.PIPELINE
    (document,) = index["documents"]
    reading = json.loads(store.objects[f"collections/rw/files/{sha}/{document['id']}.reading.json"])
    text = {p["page"]: p["text"] for p in reading["pages"]}
    assert "ten provinces covering 4.385 square kilometres" in " ".join(text[2].split())
    assert 3 not in text  # still lost, and said so wherever someone would look
    assert [(p["page"], p["reason"]) for p in index["left_out"]] == [(3, "lost_in_layout")]
    assert "Pages in no document (lost_in_layout): 3" in said
    flags = [(p["page"], f["kind"]) for p in reading["pages"] for f in p["flags"] if f["severity"] == "high"]
    assert flags == [(2, "page_lost")]
    manifest = json.loads(store.objects["collections/rw/manifest.json"])
    assert manifest["left_out"] == {"lost_in_layout": {sha: [3]}}
