"""South Africa's listing readers (ingestion.countries.za), each against small synthetic answers:
gov.za's Acts list (paging, slots, language pairs, record pages, rejections, record pages not read
again for an unchanged row), its notices list (types, drafts, stopping by date), its Constitution
pages, DOJ&CD's eleven-language Constitution page, Parliament's Acts feed, the Reserve Bank's lists,
the FIC's document feed and About page and the NCR's pages. All titles and numbers are invented."""

import json

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite
from ingestion.countries import za
from ingestion.countries.za import govza, justice, languages, parliament, regulators, sarb

GOV = "https://www.gov.za"


class Site:
    """A fake client: each address answers its page (or 404); every request is counted and, when the
    engine attaches a recorder, kept for replay."""

    record = None

    def __init__(self, pages: dict):
        self.pages = pages
        self.requests: dict[str, int] = {}
        self.asked: list[str] = []

    def robots_state(self):
        return {}

    def get(self, url, **kwargs):
        self.asked.append(url)
        host = url.split("/")[2]
        self.requests[host] = self.requests.get(host, 0) + 1
        body = self.pages.get(url)
        status = 200 if body is not None else 404
        kind = "application/json" if isinstance(body, dict) else "text/html; charset=UTF-8"
        content = json.dumps(body).encode() if isinstance(body, dict) else (body or "").encode()
        answer = polite.Answer(url, url, status, {"content-type": kind}, content, [])
        if self.record:
            self.record(answer)
        return answer


def found(source: str) -> engine.Found:
    return engine.Found(source, za.TYPES)


@pytest.fixture(autouse=True)
def no_ledger(monkeypatch):
    monkeypatch.setattr(govza, "known_pages", lambda source_id: {})


# --- gov.za pages, built as the site builds them --------------------------------------------------------


def slot(text: str = "") -> str:
    return f'<div class="gazetteheader"><div class="gazette-result">{text}</div></div>'


def row(title, href, *slots, date="2024-03-01", comment_by=None) -> str:
    comment = slot(f'- Comment by <time datetime="{comment_by}T12:00:00Z">x</time>') if comment_by else slot()
    return (
        f'<tr><td class="views-field views-field-title"><div class="gazettetitle"><a href="{href}">{title}</a>'
        f"</div>{''.join(slot(s) for s in slots)}{comment}</td>"
        f'<td class="views-field views-field-field-gcisdoc-document-date"><time datetime="{date}T12:00:00Z">'
        f"{date}</time></td></tr>"
    )


def listing(*rows_html, last=0) -> str:
    pager = "".join(f'<a href="?page={n}">{n}</a>' for n in range(last + 1))
    return f"<html><body><table><tr><th>Document</th></tr>{''.join(rows_html)}</table>{pager}</body></html>"


def record(files, number=None, body="") -> str:
    table = "".join(
        f'<tr><td><span class="file"><a href="{href}">{href.rsplit("/", 1)[-1]}</a></span></td><td>{size}</td></tr>'
        for href, size in files
    )
    number_html = f'<div class="field field--name-field-gcisdoc-act-number">{number}</div>' if number else ""
    return (
        f"<html><body>{number_html}"
        f'<div class="field field--name-body">{body}</div>'
        f'<div class="field field--name-field-gcisdoc-files"><table><tr><th>Attachment</th><th>Size</th></tr>'
        f"{table}</table></div></body></html>"
    )


# --- languages ---------------------------------------------------------------------------------------


def test_the_language_pair_is_read_from_the_end_of_the_title():
    pair = languages.language_pair("Widget Control Amendment Act 4 of 2025 (English/ IsiXhosa)")
    assert pair == {
        "languages": ["en", "xh"],
        "language_names": ["English", "isiXhosa"],
        "language_pair_as_listed": "English/ IsiXhosa",
    }
    assert languages.language_pair("Old Ferries Act 9 of 1950 (Afrikaans and English) [repealed]")[
        "languages"
    ] == [
        "af",
        "en",
    ]
    assert languages.language_pair("Lamp Act 2 of 2024 (English / Sesotho sa Leboa)")["languages"] == [
        "en",
        "nso",
    ]
    assert languages.language_pair("Notice of Gadgets (Pty) Ltd") == {}  # not a language
    odd = languages.language_pair("Bell Act 1 of 2024 (English / Klingon)")
    assert odd["languages"] == ["en"] and odd["languages_unrecognised"] == ["Klingon"]
    assert languages.without_pair("Old Ferries Act 9 of 1950 (Afrikaans and English) [repealed]") == (
        "Old Ferries Act 9 of 1950"
    )


# --- gov.za Acts ----------------------------------------------------------------------------------------

ACT_A = f"{GOV}/documents/acts/widget-control-amendment-act-4-2025"
ACT_B = f"{GOV}/documents/acts/lamp-act-2-2024"
ACT_C = f"{GOV}/documents/old-ferries-act"
ACT_D = f"{GOV}/documents/acts/missing-record"
FILE_A = f"{GOV}/sites/default/files/gcis_document/202603/50001-widget-act4-2025.pdf"
FILE_B = f"{GOV}/sites/default/files/gcis_document/202402/50002-lamp-act.pdf"
FILE_C = f"{GOV}/sites/default/files/gcis_document/201409/act9of1950.pdf"


def acts_site() -> dict:
    return {
        f"{GOV}/documents/acts?page=0": listing(
            row(
                "Widget Control Amendment Act 4 of 2025 (English/ IsiXhosa)",
                "/documents/acts/widget-control-amendment-act-4-2025",
                "Act 4 of 2025",
                "G 50001",
                "<h2>Government Notice</h2>GoN 6001",
                "",
                "| File Size: 200.5 KB",
                date="2026-03-02",
            ),
            row(
                "Lamp Act 2 of 2024 (English / Sepedi)",
                "/documents/acts/lamp-act-2-2024",
                "",
                "G 50002",
                "<h2>Government Notice</h2>GoN 6002",
                "",
                "| File Size: 1.5 MB",
            ),
            last=1,
        ),
        f"{GOV}/documents/acts?page=1": listing(
            row(
                "Old Ferries Act 9 of 1950 [repealed]",
                "/documents/old-ferries-act",
                "Act 9 of 1950",
                "G 3001",
                "<h2>Government Notice</h2>GoN 77",
                "",
                "| File Size: 13.92 MB",
                date="1950-06-01",
            ),
            row("Gone Act 1 of 1960", "/documents/acts/missing-record", "Act 1 of 1960", date="1960-01-01"),
            row("x", "/documents/acts/no-title"),
            last=1,
        ),
        ACT_A: record(
            [(FILE_A, "200.5 KB")], "4 of 2025", "<p>The Widget Act intends:</p><ul><li>to amend.</li></ul>"
        ),
        ACT_B: record([(FILE_B, "1.5 MB")], "2 of 2024"),
        ACT_C: record(
            [(FILE_C, "13.92 MB")],
            "9 of 1950",
            "<p>The Old Ferries Act intends:</p><ul><li>to regulate ferries.</li></ul>"
            "<h3>Commencement</h3><p>1 May 1951 (Gazette 3100 of 21 April 1951)</p>"
            '<h3>Amendments</h3><p>A consolidation at <a href="https://www.saflii.org/za/legis/x/">here</a></p>'
            '<ul><li><a href="https://www.gov.za/documents/boats-act">Amended by Boats Act 3 of 1970</a></li>'
            "<li>Repealed by Water Transport Act 8 of 1990</li></ul>",
        ),
    }


def test_the_acts_list_is_read_page_by_page_with_each_rows_record_page():
    site = Site(acts_site())
    f = found("govza-acts")
    govza.read_acts(site, f, {}, log=lambda m: None)
    assert sorted(f.items) == sorted([FILE_A, FILE_B, FILE_C])
    a = f.items[FILE_A]
    assert a["type"] == "act" and a["record_url"] == ACT_A
    assert a["listing_url"] == f"{GOV}/documents/acts?page=0"
    listed = a["listed"]
    assert (listed["act_number"], listed["year"], listed["citation"]) == ("4", 2025, "Act 4 of 2025")
    assert (listed["gazette_number"], listed["notice_kind"], listed["notice_number"]) == (
        "50001",
        "GoN",
        "6001",
    )
    assert listed["document_date"] == "2026-03-02"
    assert (
        listed["languages"] == ["en", "xh"]
        and listed["short_title"] == "Widget Control Amendment Act 4 of 2025"
    )
    assert listed["size_bytes"] == round(200.5 * 1024) and listed["file"]["size_as_listed"] == "200.5 KB"
    assert listed["record_page"]["summary"].startswith("The Widget Act intends")
    b = f.items[FILE_B]["listed"]  # no number slot: the title gives it
    assert (b["act_number"], b["year"], b["languages"]) == ("2", 2024, ["en", "nso"])
    c = f.items[FILE_C]["listed"]
    assert c["repealed_as_listed"] is True and "languages" not in c
    page = c["record_page"]
    assert page["commencement"] == "1951-05-01" and page["commencement_gazette"] == "3100"
    assert page["amended_by"] == [
        {"title": "Boats Act 3 of 1970", "record_page": "https://www.gov.za/documents/boats-act"}
    ]
    assert page["repealed_by"] == [{"title": "Water Transport Act 8 of 1990", "record_page": None}]
    assert page["consolidation_elsewhere"] == "https://www.saflii.org/za/legis/x/"
    reasons = sorted(r["reason"] for r in f.rejected)
    assert reasons == ["no title", "record page HTTP 404"]
    assert f.cursor == {"pages_read": 2, "last_page": 1, "rows": 5}
    assert site.asked.count(ACT_A) == 1 and f"{GOV}/documents/acts/no-title" not in site.asked


def test_a_record_page_is_not_read_again_for_an_unchanged_row(tmp_path, monkeypatch):
    country = engine.Country("za", tmp_path, {"govza-acts": za.SOURCES["govza-acts"]}, za.READERS, za.TYPES)
    monkeypatch.setattr(
        govza, "known_pages", lambda source_id: govza.record_pages_in(country.ledger(), source_id)
    )
    pages = acts_site()
    first = engine.catalogue(country, "govza-acts", client=Site(pages), log=lambda m: None)
    assert first["items"] == 3
    pages[f"{GOV}/documents/acts?page=0"] = pages[f"{GOV}/documents/acts?page=0"].replace(
        "200.5 KB", "201 KB"
    )
    site = Site(pages)
    second = engine.catalogue(country, "govza-acts", client=site, log=lambda m: None)
    assert second["items"] == 3
    assert ACT_A in site.asked  # its row changed (a new size): read again
    assert ACT_B not in site.asked and ACT_C not in site.asked  # unchanged: taken from the ledger
    ledger = json.loads((tmp_path / "sync-ledger.json").read_text())
    kept = ledger["items"][f"govza-acts:{FILE_C}"]["listed"]
    assert kept["record_page"]["commencement"] == "1951-05-01"
    assert [h["change"] for h in ledger["items"][f"govza-acts:{FILE_C}"]["history"]] == ["new"]
    # and the run is read again from its own kept answers, knowing what it knew then
    again = engine.reparse(country, "govza-acts", log=lambda m: None)
    assert again["items"] == 3 and again["outcome"].startswith("ok")


# --- gov.za notices -----------------------------------------------------------------------------------


def notice(title, slug, *slots, date, comment_by=None):
    return row(title, f"/documents/notices/{slug}", *slots, date=date, comment_by=comment_by)


def notices_site() -> dict:
    gon = "<h2>Government Notice</h2>GoN {}".format
    return {
        f"{GOV}/documents/notices?page=0": listing(
            notice(
                "Widget Act: Amendment of the Widget levy",
                "levy",
                "G 60001",
                "RG 12001",
                gon(9001),
                date="2026-11-30",
            ),
            notice(
                "Lamp Act: Regulations on lamp safety", "lamps", "G 60002", "", gon(9002), date="2026-11-29"
            ),
            notice(
                "Ferries Act: Ferry Tribunal Rules 2026",
                "rules",
                "G 60003",
                "RG 12002",
                gon(9003),
                date="2026-11-28",
            ),
            notice(
                "Salaries Act: Determination of salaries of office bearers",
                "salaries",
                "G 60004",
                "",
                "<h2>Proclamation</h2>P 55",
                date="2026-11-27",
            ),
            notice(
                "Bells Act: Appointment of board members",
                "board",
                "G 60005",
                "",
                gon(9005),
                date="2026-11-26",
            ),
            notice(
                "Lamp Act: Draft regulations on lamp colours",
                "draft",
                "G 60006",
                "",
                gon(9006),
                date="2026-11-25",
            ),
            notice(
                "Bells Act: Bell tariffs",
                "tariffs",
                "G 60007",
                "",
                gon(9007),
                date="2026-11-24",
                comment_by="2027-01-01",
            ),
            last=3,
        ),
        f"{GOV}/documents/notices?page=1": listing(
            notice(
                "Widget Act: Widget Regulations, 2020",
                "w2020",
                "G 43001",
                "RG 11001",
                gon(100),
                date="2020-01-03",
            ),
            notice(
                "Lamp Act: Lamp Regulations, 2019",
                "l2019",
                "G 42001",
                "RG 10900",
                gon(101),
                date="2019-12-20",
            ),
            last=3,
        ),
        f"{GOV}/documents/notices?page=2": listing(
            notice(
                "Ferries Act: Ferry Regulations", "f2019", "G 42000", "RG 10899", gon(99), date="2019-11-01"
            ),
            last=3,
        ),
        f"{GOV}/documents/notices/levy": record(
            [(f"{GOV}/sites/default/files/gcis_document/202611/60001rg12001gon9001.pdf", "900 KB")]
        ),
        f"{GOV}/documents/notices/lamps": record(
            [(f"{GOV}/sites/default/files/gcis_document/202611/60002gon9002.pdf", "50 KB")]
        ),
        f"{GOV}/documents/notices/rules": record(
            [(f"{GOV}/sites/default/files/gcis_document/202611/60003rg12002gon9003.pdf", "1.1 MB")],
            body="<p>The Government Gazette is published on the Government Printing Works' website.</p>",
        ),
        f"{GOV}/documents/notices/w2020": record(
            [(f"{GOV}/sites/default/files/gcis_document/202001/43001.pdf", "20 KB")]
        ),
    }


def test_notices_are_typed_and_read_from_the_newest_until_a_page_wholly_before_2020():
    site = Site(notices_site())
    f = found("govza-notices")
    govza.read_notices(site, f, {}, log=lambda m: None)
    by_title = {i["listed"]["title"]: i for i in f.items.values() if i["listed"]["typed_by"] != "seed"}
    seeds = {i["url"]: i["type"] for i in f.items.values() if i["listed"]["typed_by"] == "seed"}
    assert seeds == {s["url"]: s["type"] for s in govza.NOTICE_SEEDS}  # base texts before 2020 (2026-12-08)
    assert f.cursor["seeds"] == 2 and not any(u in site.asked for u in seeds)  # listed, never asked for
    assert sorted((i["type"], i["listed"]["typed_by"]) for i in by_title.values()) == [
        ("regulation", "Regulation Gazette number"),
        ("regulation", "title"),
        ("regulation", "title"),
        ("rules", "title"),
    ]
    levy = by_title["Widget Act: Amendment of the Widget levy"]["listed"]
    assert (levy["gazette_number"], levy["rg_number"], levy["notice_number"]) == ("60001", "12001", "9001")
    assert (
        levy["parent_act"] == "Widget Act" and levy["in_regulation_gazette"] is True and levy["year"] == 2026
    )
    assert (
        "record_page" not in by_title["Ferries Act: Ferry Tribunal Rules 2026"]["listed"]
    )  # boilerplate only
    assert sorted((n["type"], n["title"]) for n in f.without_file) == [
        ("notice", "Bells Act: Appointment of board members"),
        ("proclamation", "Salaries Act: Determination of salaries of office bearers"),
    ]
    assert f.without_file[0]["reason"].startswith("outside wave 1")
    reasons = {r["title"]: r["reason"] for r in f.rejected}
    assert reasons["Lamp Act: Draft regulations on lamp colours"] == "draft"
    assert reasons["Bells Act: Bell tariffs"] == "for comment"
    assert reasons["Lamp Act: Lamp Regulations, 2019"].startswith("dated before 2020-01-01")
    assert (
        f"{GOV}/documents/notices?page=2" in site.asked
        and f"{GOV}/documents/notices?page=3" not in site.asked
    )
    assert (
        f"{GOV}/documents/notices/l2019" not in site.asked
        and f"{GOV}/documents/notices/board" not in site.asked
    )
    assert f.complete is False and any("older pages were left" in n for n in f.notes)
    assert f.cursor["stopped_by_date"] is True and f.cursor["pages_read"] == 2


def test_notice_types():
    def kind(title, **row):
        return govza.notice_type({"title": title, **row})

    assert kind("Act: Proposed amendments to the rules") == (None, "draft")
    assert kind("Act: Invitation for public comments on fees") == (None, "for comment")
    assert kind("Act: Commencement of the Act", notice_kind="P") == (
        "proclamation",
        "notice kind (Proclamation)",
    )
    assert kind("Skolewet, 1996: Regulasies oor skole")[0] == "regulation"
    assert kind("Act: Exchange rules")[0] == "rules"
    assert kind("Act: Fees", rg_number="12000") == ("regulation", "Regulation Gazette number")
    assert kind("Act: Appointment of members", notice_kind="GoN") == ("notice", "notice kind")


# --- gov.za Constitution ----------------------------------------------------------------------------


def test_the_constitution_page_and_its_amendments_list():
    printable = "/sites/default/files/images/c-1996.pdf"
    previous = f"{GOV}/documents/constitution/constitution-act-50-1990"
    amend = f"{GOV}/sites/default/files/gcis_document/201409/c-amend-1.pdf"
    pages = {
        govza.CONSTITUTION: (
            '<html><div class="field field--name-body"><p>The Constitution, 1996, took effect in 1997.</p>'
            f'<a href="{printable}">Printable version of Constitution</a>'
            '<a href="/documents/constitution/constitution-act-50-1990">1990 Old Constitution</a>'
            '<a href="https://www.example.org.zasite/text.htm">Constitution in all official languages</a>'
            '<a href="https://www.justice.gov.za/">Department of Justice and Constitutional Development</a>'
            "</div></html>"
        ),
        previous: record(
            [(f"{GOV}/sites/default/files/gcis_document/201409/a50-1990.pdf", "3 MB")], "50 of 1990"
        ),
        f"{govza.AMENDMENTS}?page=0": listing(
            row(
                "Constitution Twentieth Amendment Act 2 of 2025 (English / Setswana)",
                amend,
                "",
                "G 51000",
                "<h2>Government Notice</h2>GoN 5000",
                "",
                "| File Size: 99 KB",
            ),
            last=1,
        ),
        f"{govza.AMENDMENTS}?page=1": listing(
            row("Widget Act: A merger of two companies", f"{GOV}/sites/default/files/gcis_document/x.pdf"),
            last=1,
        ),
    }
    site = Site(pages)
    f = found("govza-constitution")
    govza.read_constitution(site, f, {}, log=lambda m: None)
    assert f.items[f"{GOV}{printable}"]["type"] == "constitution"
    old = f.items[f"{GOV}/sites/default/files/gcis_document/201409/a50-1990.pdf"]
    assert old["listed"]["previous_constitution"] is True and old["listed"]["citation"] == "Act 50 of 1990"
    a = f.items[amend]
    assert a["type"] == "constitutional_amendment" and "record_url" not in a  # the row links its file
    assert (a["listed"]["citation"], a["listed"]["languages"]) == ("Act 2 of 2025", ["en", "tn"])
    assert a["listed"]["file"]["size_bytes"] == 99 * 1024
    reasons = sorted(r["reason"] for r in f.rejected)
    assert reasons == [
        "not a constitutional amendment (misfiled on the amendments list)",
        "off the source's hosts (or a malformed address)",
    ]
    assert amend not in site.asked  # files are never requested


# --- DOJ&CD Constitution ----------------------------------------------------------------------------


def test_the_constitution_in_each_official_language():
    pages = {
        justice.INDEX_PAGE: "<html><p>Signed on 1 Dec 1996. <br/>Date of Promulgation: 9 Dec, 1996. "
        "Date of Commencement: 3 Feb, 1997.</p></html>",
        justice.PDF_PAGE: (
            '<html><a href="docs/2026/Const-Eng.pdf">English</a><a href="docs/2026/Const-isiZulu.pdf">isiZulu</a>'
            '<a href="docs/2026/Const-Tshivenda.pdf">Tshivenda</a>'
            '<a href="Const-web-eng-01.pdf">Chapter 1</a><a href="Const-web-eng-02.pdf">Chapter 2</a>'
            "<p>Latest amendment: Constitution Ninth Amendment Act of 2020. Text as Monday, 4 May, 2026</p></html>"
        ),
    }
    f = found("dojcd-constitution")
    justice.read_constitution(Site(pages), f, {}, log=lambda m: None)
    by_language = {i["listed"]["language"]: i for i in f.items.values()}
    assert sorted(by_language) == ["en", "ve", "zu"]
    en = by_language["en"]
    assert en["listed"]["commencement"] == "1997-02-03" and en["listed"]["signed"] == "1996-12-01"
    assert en["listed"]["text_as_at"] == "2026-05-04"
    assert en["listed"]["latest_amendment_as_listed"] == "Constitution Ninth Amendment Act of 2020"
    assert en["alternate_urls"] == [
        "https://www.justice.gov.za/constitution/Const-web-eng-01.pdf",
        "https://www.justice.gov.za/constitution/Const-web-eng-02.pdf",
    ]
    assert "alternate_urls" not in by_language["zu"]
    assert by_language["ve"]["listed"]["title"].endswith("(Tshivenda)")


# --- Parliament -------------------------------------------------------------------------------------


def parliament_row(id_, name, number, year, location, language="English"):
    return {
        "id": id_,
        "name": name,
        "number": number,
        "year": year,
        "type": "ACTS",
        "language": language,
        "date": "2024-02-01",
        "file_location": location,
        "details": f'<a href="/storage/app/media{location}" target="_blank">{language}</a><BR>',
    }


def test_parliaments_feed_in_one_request_with_its_faults_recorded():
    feed = {
        "records": [
            parliament_row(
                1, "Widget Act", "Act 4 of 2024", "2024", "/Acts/2024/Act_4_of_2024_Widget_Act.pdf"
            ),
            parliament_row(
                2, "Lamp Act", "Act 2003 of 2003", "2003", "/Acts/2003/Act_47_of_2003_Lamp_Act.pdf"
            ),
            parliament_row(3, "Bell Act", "Act 39 of ", "", "/Acts/2014/Act_39_of_2014_Bell_Act.pdf"),
            parliament_row(
                4, "Ferry Act", "Act 8 of 2026", "2026", "/Acts/2026/Act_8_of 2026_Ferry_act.pdf", "Afrikaans"
            ),
            parliament_row(
                5, "Widget Act", "Act 4 of 2024", "2024", "/Acts/2024/Act_4_of_2024_Widget_Act.pdf"
            ),
        ],
        "totalRecordCount": 6,
    }
    site = Site({parliament.FEED: feed})
    f = found("parliament-acts")
    parliament.read_acts(site, f, {}, log=lambda m: None)
    assert sum(site.requests.values()) == 1 and len(f.items) == 4
    base = "https://www.parliament.gov.za/storage/app/media/Acts"
    lamp = f.items[f"{base}/2003/Act_47_of_2003_Lamp_Act.pdf"]["listed"]
    assert lamp["citation"] == "Act 47 of 2003" and "repeats the year" in lamp["feed_faults"][0]
    bell = f.items[f"{base}/2014/Act_39_of_2014_Bell_Act.pdf"]["listed"]
    assert bell["citation"] == "Act 39 of 2014" and "no year" in bell["feed_faults"][0]
    ferry = f.items[f"{base}/2026/Act_8_of%202026_Ferry_act.pdf"]
    assert ferry["listed"]["language"] == "af" and "alternate_urls" not in ferry
    widget = f.items[f"{base}/2024/Act_4_of_2024_Widget_Act.pdf"]
    assert widget["listed"]["size"].startswith("unknown") and "size_bytes" not in widget["listed"]
    assert widget["type"] == "act" and "also_listed_as" in widget  # the feed lists it twice
    assert f.complete is False and "the feed says 6 rows; 5 came" in f.notes


# --- the country -------------------------------------------------------------------------------------


def test_every_source_has_its_reader_and_the_survey_details():
    assert set(za.SOURCES) == set(za.READERS)
    for source_id, source in za.SOURCES.items():
        assert set(source["kinds"]) <= set(za.TYPES), source_id
        if (
            source_id == "sarb"
        ):  # wave 2 (owner, 2026-12-08): catalogued; fetching waits for the rights review
            assert source["wave"] == 2 and source["fetch"] is False and "written consent" in source["terms"]
            continue
        if source_id in ("fic", "ncr"):  # wave 3 (owner, 2026-12-10): kept titles fetched, the rest left out
            assert source["wave"] == 3 and source["fetch"] is True, source_id
            assert source["robots"] and source["terms"] and source["cadence"] == "monthly", source_id
            continue
        assert source["wave"] == 1 and source["fetch"] is True, source_id
        assert source["robots"] and "non-commercial" in source["terms"], source_id
        assert source["cadence"] == ("monthly" if "constitution" in source_id else "weekly"), source_id
        assert set(source["kinds"]) <= set(za.TYPES), source_id
    assert za.COUNTRY.code == "za"


def test_record_pages_are_read_up_to_the_runs_share_newest_first():
    site = Site(acts_site())
    f = found("govza-acts")
    state: dict = {}
    govza.read_acts(site, f, state, log=lambda m: None, budget=2)
    assert sorted(f.items) == sorted([FILE_A, FILE_B])  # the two newest rows
    assert ACT_C not in site.asked and state["record_pages_per_run"] == 2
    later = {n["title"]: n["reason"] for n in f.without_file}
    assert later["Old Ferries Act 9 of 1950 [repealed]"].startswith("record page not yet read: 2 a run")
    assert f.complete is False and any("not read this run" in n for n in f.notes)


def test_a_run_may_read_only_the_record_pages_of_documents_before_a_year():
    """Owner, 2026-12-06: the Acts before 1994 (wave 2) are read ahead of the newer rows."""
    site = Site(acts_site())
    f = found("govza-acts")
    state: dict = {"record_pages_before": 1994}
    govza.read_acts(site, f, state, log=lambda m: None, budget=5)
    assert ACT_C in site.asked and FILE_A not in f.items and FILE_B not in f.items
    later = {n["title"]: n["reason"] for n in f.without_file}
    assert all(r == "record page not read: this run reads only documents before 1994" for r in later.values())
    assert "Old Ferries Act 9 of 1950 [repealed]" not in later
    assert f.complete is False


class Failing(Site):
    """A site that stops answering (twice-failed requests) at one address."""

    def __init__(self, pages, failing):
        super().__init__(pages)
        self.failing = failing

    def get(self, url, **kwargs):
        if url == self.failing:
            self.asked.append(url)
            raise polite.Unreachable(f"{url}: HTTP 502")
        return super().get(url, **kwargs)


def test_a_stop_among_record_pages_keeps_the_listing_and_is_raised():
    site = Failing(acts_site(), ACT_B)
    f = found("govza-acts")
    with pytest.raises(polite.Unreachable):
        govza.read_acts(site, f, {}, log=lambda m: None)
    assert list(f.items) == [FILE_A]
    reasons = {n["title"]: n["reason"] for n in f.without_file}
    assert reasons["Lamp Act 2 of 2024 (English / Sepedi)"].startswith(
        "record page not read: the source stopped"
    )
    assert (
        "Old Ferries Act 9 of 1950 [repealed]" in reasons and ACT_C not in site.asked
    )  # no request after it
    lamp = next(n for n in f.without_file if n["title"].startswith("Lamp"))  # its row details kept
    assert lamp["languages"] == ["en", "nso"] and lamp["gazette_number"] == "50002"


def test_a_stop_in_the_listing_keeps_the_rows_read_before_it(tmp_path):
    site = Failing(acts_site(), f"{GOV}/documents/acts?page=1")
    country = engine.Country("za", tmp_path, {"govza-acts": za.SOURCES["govza-acts"]}, za.READERS, za.TYPES)
    summary = engine.catalogue(country, "govza-acts", client=site, log=lambda m: None)
    assert summary["outcome"].startswith("stopped: no answer") and summary["complete"] is False
    assert summary["items"] == 0 and summary["without_file"] == 2  # page 0's rows, no record page read
    assert ACT_A not in site.asked


def test_record_pages_may_sit_at_the_root_of_the_site_but_not_on_its_files_or_search():
    from ingestion.catalogue_engine import on_path

    assert on_path(f"{GOV}/documents/acts/lamp-act-2-2024", govza.HOSTS, govza.RECORD_PATH) is None
    assert on_path(f"{GOV}/lamp-amendment-act-38of2014", govza.HOSTS, govza.RECORD_PATH) is None
    assert on_path(f"{GOV}/search/lamps", govza.HOSTS, govza.RECORD_PATH)
    assert on_path(f"{GOV}/sites/default/files/x.pdf", govza.HOSTS, govza.RECORD_PATH)


# --- the Reserve Bank and its Prudential Authority ----------------------------------------------------


def sarb_site(lists: dict, pages: dict) -> Site:
    """Each of sarb.LISTS answers its records (none unless given); detail pages answer their HTML."""
    answers = {}
    for tag, _, _ in sarb.LISTS:
        docs = lists.get(tag, [])
        answers[sarb.search_url(tag, 0)] = {"solrDocumentList": docs, "total": len(docs)}
    return Site({**answers, **pages})


def sarb_doc(title: str, path: str, date: str = "Oct 12, 2030, 1:15:00 PM") -> dict:
    return {
        "title": title,
        "url": f"/en/home/publications/publication-detail-pages/{path}",
        "publishDate": date,
    }


def test_the_reserve_bank_s_lists_give_each_record_s_own_files_and_leave_out_data_and_drafts():
    detail = "https://www.resbank.co.za/en/home/publications/publication-detail-pages/"
    directive = sarb_doc("Directive 5 of 2030 - Imaginary withdrawals", "pa/banks-directives/2030/D5")
    circular = sarb_doc(
        "Exchange Control Circular No. 3-2030", "circulars/exchange-control-circulars/2030/c3"
    )
    standard = sarb_doc("Joint Standard on Imaginary Margins", "pa/fsr/margins")
    lists = {
        "prudential-authority/pa-deposit-takers/banks-directives": [
            directive,
            sarb_doc("Draft Directive on Imaginary Things", "pa/banks-directives/2030/draft"),
        ],
        "circulars/exchange-control-circulars": [circular],
        "prudential-authority/pa-financial-sector-regulation": [
            standard,
            sarb_doc("Imaginary Memorandum of Understanding", "pa/fsr/mou"),
            sarb_doc("A paper with no instrument named", "pa/fsr/paper"),
        ],
        "prudential-authority/pa-insurers": [sarb_doc("Risk Free Rates - December 2030", "pa/ins/rfr")],
    }
    pdf = "/content/dam/sarb/publications/pa/banks-directives/2030/Directive%205%20of%202030.pdf"
    pages = {
        detail + "pa/banks-directives/2030/D5": f'<a href="{pdf}">Download</a><a href="/en/home/other">x</a>',
        detail
        + "circulars/exchange-control-circulars/2030/c3": '<a href="/content/dam/sarb/ec/c3.pdf">c</a>',
        detail + "pa/fsr/margins": "<p>no file here</p>",
    }
    f = found("sarb")
    sarb.read_sarb(sarb_site(lists, pages), f, {})
    items = {i["url"]: i for i in f.items.values()}
    assert set(items) == {
        "https://www.resbank.co.za" + pdf,
        "https://www.resbank.co.za/content/dam/sarb/ec/c3.pdf",
    }
    first = items["https://www.resbank.co.za" + pdf]
    assert (first["type"], first["listed"]["instrument"], first["listed"]["posted"]) == (
        "directive",
        "directive",
        "2030-10-12",
    )
    assert first["record_url"] == detail + "pa/banks-directives/2030/D5"
    assert items["https://www.resbank.co.za/content/dam/sarb/ec/c3.pdf"]["type"] == "circular"
    assert [(w["type"], w["reason"]) for w in f.without_file] == [
        ("regulation", "the detail page links no PDF or Word file")
    ]
    reasons = sorted(r["reason"].split(" (")[0].split(":")[0] for r in f.rejected)
    assert reasons == [
        "a draft or consultation, not an instrument in force",
        "a list of mixed publications",
        "not a legal instrument",
        "not a legal instrument",
    ]


def test_a_tag_the_reserve_bank_s_search_does_not_know_stops_the_source():
    site = sarb_site({}, {})
    first = sarb.LISTS[0][0]
    site.pages[sarb.search_url(first, 0)] = {"solrDocumentList": [], "total": 6789}
    with pytest.raises(engine.SourceStopped):
        sarb.read_sarb(site, found("sarb"), {})


def test_every_sarb_kind_maps_to_a_record_type():
    from schema import kinds

    assert [k for k in za.TYPES if kinds.record_kind("za", k) is None] == []


# --- the Financial Intelligence Centre and the National Credit Regulator (wave 3) ------------------------

FIC = regulators.FIC


def fic_doc(n: int, title: str, file: str, date: str = "2030-03-31T15:44:35", size: str = "227 KB") -> dict:
    return {
        "id": n,
        "date": date,
        "modified": date,
        "link": f"{FIC}/document/doc-{n}/",
        "title": {"rendered": title},
        "doc_categories": [98],
        "download_url": f"{FIC}/wp-content/uploads/2030/03/{file}" if file else "",
        "file_size": size,
        "filename": file,
    }


def fic_site(feeds: dict, about: str = "<html><body></body></html>") -> Site:
    pages = {regulators.fic_feed(c, 1): json.dumps(feeds.get(c, [])) for c, *_ in regulators.FIC_CATEGORIES}
    pages[regulators.FIC_ABOUT] = about
    return Site(pages)


def test_the_fic_feed_gives_each_list_s_files_and_leaves_out_drafts():
    feeds = {
        98: [
            fic_doc(1, "Directive 12 &#8211; On imaginary returns", "Directive-12-Imaginary.pdf"),
            fic_doc(2, "Draft Directive 13 &#8211; On imaginary returns", "Draft-Directive-13.pdf"),
            fic_doc(
                3, "Directive 4 of 2016 – New kiosk system", "Directive 4 of 2016 – Kiosk.pdf", size="1 MB"
            ),
        ],
        99: [fic_doc(4, "Revised Guidance Note 7A &#8211; Imaginary aspects", "GN-7A.pdf")],
        97: [
            fic_doc(5, "PCC 61 – Imaginary travel rule", "PCC-61.pdf"),
            fic_doc(6, "PCC &#8211; PCC 101 kiosk conditions final draft for consultation", "PCC101.pdf"),
            {
                **fic_doc(7, "PCC 62 – A file elsewhere", ""),
                "download_url": "https://example.org/wp-content/uploads/x.pdf",
            },
        ],
    }
    about = """<html><body><nav class="menu"><a href="/wp-content/uploads/2030/10/Menu-Act.pdf">Menu Act</a></nav>
    <div><a href="/wp-content/uploads/2030/10/Kiosk-Centre-Act-2030.pdf">Click here to read the Kiosk Act</a>
    <a href="/wp-content/uploads/2030/10/Kiosk-Centre-Act-2030.pdf">Kiosk Centre Act, 2030 (Act 9 of 2030)</a>
    <p><a href="/wp-content/uploads/2030/10/Kiosk-Control-Regulations.pdf">Kiosk Control Regulations</a></p>
    <a href="/wp-content/uploads/2030/10/Annual-Report.pdf">Annual Report 2030</a></div></body></html>"""
    f = found("fic")
    regulators.read_fic(fic_site(feeds, about), f, {}, log=lambda m: None)
    got = {i["listed"]["title"]: i for i in f.items.values()}
    assert set(got) == {
        "Directive 12 – On imaginary returns",
        "Directive 4 of 2016 – New kiosk system",
        "Revised Guidance Note 7A – Imaginary aspects",
        "PCC 61 – Imaginary travel rule",
        "Kiosk Centre Act, 2030 (Act 9 of 2030)",
        "Kiosk Control Regulations",
    }
    first = got["Directive 12 – On imaginary returns"]
    assert (first["type"], first["listed"]["number"], first["listed"]["posted"]) == (
        "directive",
        "Directive 12",
        "2030-03-31",
    )
    assert first["listed"]["size_bytes"] == 227 * 1024 and first["record_url"] == f"{FIC}/document/doc-1/"
    older = got["Directive 4 of 2016 – New kiosk system"]
    assert older["listed"]["year"] == 2016 and older["url"].endswith(
        "Directive%204%20of%202016%20%E2%80%93%20Kiosk.pdf"
    )
    assert got["Revised Guidance Note 7A – Imaginary aspects"]["listed"]["number"] == "Guidance Note 7A"
    assert got["PCC 61 – Imaginary travel rule"]["listed"]["instrument"] == "public compliance communication"
    assert (
        got["Kiosk Centre Act, 2030 (Act 9 of 2030)"]["type"],
        got["Kiosk Control Regulations"]["type"],
    ) == (
        "act",
        "regulation",
    )
    reasons = sorted(r["reason"].split(" (")[0] for r in f.rejected)
    assert reasons == [
        "a draft or consultation, not an instrument in force",
        "a draft or consultation, not an instrument in force",
        "off the source's hosts",
        "on the About page but names no Act or regulations",
    ]


def test_the_fic_feed_is_paged_until_a_short_page():
    full = [fic_doc(n, f"PCC {n} – Imaginary", f"PCC-{n}.pdf") for n in range(regulators.PER_PAGE)]
    site = fic_site({97: full})
    site.pages[regulators.fic_feed(97, 2)] = json.dumps([fic_doc(500, "PCC 500 – The last", "PCC-500.pdf")])
    f = found("fic")
    regulators.read_fic(site, f, {}, log=lambda m: None)
    assert len(f.items) == regulators.PER_PAGE + 1 and regulators.fic_feed(97, 3) not in site.asked


def test_an_fic_feed_that_answers_no_list_stops_the_source():
    site = fic_site({})
    site.pages[regulators.fic_feed(98, 1)] = {"code": "rest_no_route"}
    with pytest.raises(engine.SourceStopped):
        regulators.read_fic(site, found("fic"), {}, log=lambda m: None)


NCR = regulators.NCR


def ncr_site(**pages: str) -> Site:
    empty = '<html><body><section class="entry-content"></section></body></html>'
    return Site({url: pages.get(name.replace(" ", "_"), empty) for name, url, _ in regulators.NCR_PAGES})


def test_the_ncr_pages_give_the_act_regulations_guidelines_and_circulars():
    act = """<html><body><nav><a href="/documents/menu.pdf">Menu</a></nav><section class="entry-content">
    <p><a href="/documents/pages/download_act/Kiosk_Credit_Act_No._9_of_2030.pdf">click here to download the act</a></p>
    <p><a href="/documents/pages/download_act/Kiosk Rules.pdf" title="Kiosk Credit Rules No-1 of 2030.pdf">click here to download the act</a></p>
    <p><a href="/documents/pages/download_act/Kiosk Credit Amendment Act 2031.pdf">click here to download the Kiosk Credit Amendment Act 2031</a></p>
    <ul><li><a href="/documents/pages/Acts/Final Kiosk Insurance Regulations.pdf">Final Kiosk Insurance Regulation</a></li>
    <li><a href="/index.php/other-page">Another page</a></li></ul></section></body></html>"""
    guidelines = """<html><body><section class="entry-content"><table><tbody>
    <tr><td><a href="/documents/Guidelines/Kiosk Guideline June 2030.pdf" title="KIOSK ACCESS">Guideline on: Kiosk access for imaginary consumers</a></td></tr>
    <tr><td><a href="/documents/Proposed kiosk guidelines.pdf">Proposed guidelines for kiosk incomes - for public comment</a></td></tr>
    <tr><td><a href="/phocadownload/3_GUIDELINE 1 2030 KIOSK FORMS.pdf">Guidelines for kiosk keepers on the submission of forms 41 and 42</a></td></tr>
    </tbody></table></section></body></html>"""
    circulars = """<html><body><section class="entry-content"><table><tbody>
    <tr><td>November 2030</td><td><a href="/documents/Circulars/2030/Circular 06 of 2030.pdf">Circular 06 of 2030 - Kiosk complaints procedure</a></td></tr>
    <tr><td>August 2030</td><td><a href="/documents/Circulars/2030/Circular 04.pdf">Circular 04 of 2030 - Call for comments</a>
    <a href="/documents/Circulars/2030/Annexure A.pdf">Annexure A - Kiosk Code of Conduct</a></td></tr>
    <tr><td>August 2029</td><td><a href="/documents/Circulars/Lapsed Report.xlsx">Updated Lapsed Report</a></td></tr>
    <tr><td>February 2028</td><td><a href="/documents/Circulars/Circular no 01 of 2028.pdf">Circular no 01 of 2028 -new kiosk fees</a></td></tr>
    </tbody></table></section></body></html>"""
    legislation = """<html><body><section class="entry-content">
    <p><a href="/documents/NCR PAIA MANUAL 2030.pdf">Click here to download the PAIA Manual</a></p>
    <p><a href="/documents/Circulars/ANNEXURE 1 - Form 2.pdf">Click here to download Request Form</a></p>
    <ul><li><a href="/documents/Review of Kiosk Fees Regulations.pdf">Review of Kiosk Fees Regulations</a></li></ul>
    </section></body></html>"""
    site = ncr_site(the_act=act, guidelines=guidelines, circulars=circulars, legislation=legislation)
    f = found("ncr")
    regulators.read_ncr(site, f, {}, log=lambda m: None)
    got = {i["listed"]["title"]: i for i in f.items.values()}
    assert {t: i["type"] for t, i in got.items()} == {
        "Kiosk Credit Act No. 9 of 2030": "act",
        "Kiosk Credit Amendment Act 2031": "act",
        "Kiosk Credit Rules No-1 of 2030": "regulation",  # its title attribute, without ".pdf"
        "Final Kiosk Insurance Regulation": "regulation",
        "Guideline on: Kiosk access for imaginary consumers": "guideline",
        "Guidelines for kiosk keepers on the submission of forms 41 and 42": "guideline",
        "Circular 06 of 2030 - Kiosk complaints procedure": "circular",
        "Circular no 01 of 2028 -new kiosk fees": "circular",
        "Review of Kiosk Fees Regulations": "regulation",
    }
    act_item = got["Kiosk Credit Act No. 9 of 2030"]
    assert act_item["listed"]["title_from"] == "file name" and act_item["url"] == (
        f"{NCR}/documents/pages/download_act/Kiosk_Credit_Act_No._9_of_2030.pdf"
    )
    circular = got["Circular 06 of 2030 - Kiosk complaints procedure"]
    assert (circular["listed"]["posted"], circular["listed"]["number"]) == ("2030-11", "Circular 6 of 2030")
    assert circular["url"] == f"{NCR}/documents/Circulars/2030/Circular%2006%20of%202030.pdf"
    assert got["Circular no 01 of 2028 -new kiosk fees"]["listed"]["number"] == "Circular 1 of 2028"
    reasons = sorted((r["reason"].split(",")[0], r["title"]) for r in f.rejected)
    assert reasons == [
        ("a draft", "Annexure A - Kiosk Code of Conduct"),
        ("a draft", "Circular 04 of 2030 - Call for comments"),
        ("a draft", "Proposed guidelines for kiosk incomes - for public comment"),
        ("a manual or form", "ANNEXURE 1 - Form 2"),  # "click here to download Request Form": its file's name
        ("a manual or form", "NCR PAIA MANUAL 2030"),
        ("not a PDF or Word file", "Updated Lapsed Report"),
    ]
    assert f"{NCR}/documents/menu.pdf" not in {i["url"] for i in f.items.values()}


def test_ncr_pages_that_list_nothing_stop_the_source():
    with pytest.raises(engine.SourceStopped):
        regulators.read_ncr(ncr_site(), found("ncr"), {}, log=lambda m: None)


def test_an_fic_run_is_kept_and_read_again_without_the_site(tmp_path):
    country = engine.Country("za", tmp_path, {"fic": za.SOURCES["fic"]}, za.READERS, za.TYPES)
    site = fic_site({98: [fic_doc(1, "Directive 12 – On imaginary returns", "D12.pdf")]})
    first = engine.catalogue(country, "fic", client=site, log=lambda m: None)
    assert first["outcome"] == "ok" and first["items"] == 1 and first["stated_bytes"] == 227 * 1024
    again = engine.reparse(country, "fic", log=lambda m: None)
    assert again["items"] == 1 and again["outcome"].startswith("ok (read again")
