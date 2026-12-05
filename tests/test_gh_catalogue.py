"""The Ghanaian catalogue (ingestion.countries.gh): each wave 1 source's listing read into ledger items
from small invented answers (titles, ids and addresses are made up; no real document text): paging,
what is rejected and why, files refused under robots-disallowed paths and never requested, kinds and
numbers from titles, and a run read again from its kept answers."""

import json
from dataclasses import replace

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite
from ingestion.countries import gh
from ingestion.countries.gh import readers as r

REPO_API = "https://repository.parliament.gh/server/api"
STATUTES = gh.SOURCES["parliament-repository"]["statutes_community"]


class Site:
    """Invented answers by address in place of a polite client. `disallowed` are address prefixes
    robots.txt disallows: asking for one fails the test, as the polite client would refuse it."""

    def __init__(self, pages: dict, disallowed=(), robots=None):
        self.pages, self.disallowed = pages, disallowed
        self.asked: list[str] = []
        self.requests: dict[str, int] = {}
        self.refused_paths: list[str] = []
        self.robots = robots or {}
        self.record = None  # the engine gives a recorder

    def get(self, url, limit=None, head=None, hosts=None, headers=None):
        assert not any(url.startswith(p) for p in self.disallowed), f"asked for a disallowed path: {url}"
        self.asked.append(url)
        answer = self.pages.get(url)
        if answer is None:
            answer = (404, {}, b"")
        status, headers_, body = answer if isinstance(answer, tuple) else (200, {}, answer)
        if not isinstance(body, bytes | str):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        host = url.split("/")[2]
        self.requests[host] = self.requests.get(host, 0) + 1
        got = polite.Answer(url, url, status, headers_, body, [])
        if self.record:
            self.record(got)
        return got

    def permits(self, url):
        return not any(url.startswith(p) for p in self.disallowed)

    def robots_state(self):
        return self.robots

    def close(self):
        pass


def read(source_id: str, site: Site) -> engine.Found:
    found = engine.Found(source_id, gh.TYPES)
    gh.READERS[source_id](site, found, {}, log=lambda m: None)
    return found


# --- kinds and numbers from titles -----------------------------------------------------------------


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Imaginary Levy Act, 2031 (Act 1201)", ("act", "Act 1201", None)),
        ("Harbour Lights Act,1961 Act 77 (Revised)", ("act", "Act 77", None)),
        ("RIVER BOATS ACT 1994(Act470)", ("act", "Act 470", None)),
        ("Tree Planting Act 2019", ("act", None, None)),  # a year, not a number
        ("Kiosk (Licensing) Regulations, 2021  L.I. 2999", ("legislative_instrument", "L.I. 2999", None)),
        ("Kiosk-Licensing-Regulations-2012-L.-I.-2888.pdf", ("legislative_instrument", "L.I. 2888", None)),
        ("Kiosk-Rules-2012L.I.-2777.pdf", ("legislative_instrument", "L.I. 2777", None)),
        (
            "Ballot Boxes (Amendment) Regulations, 2030 ( C. I. 512)",
            ("constitutional_instrument", "C.I. 512", None),
        ),
        ("Curfew (Imaginary Town) Instrument, 2029 E.I. 404", ("executive_instrument", "E.I. 404", None)),
        ("Lagoon Fishing Decree, 1974 (N.R.C.D. 901)", ("decree", "NRCD 901", None)),
        ("Market Stalls Law, 1986 (P.N.D.C.L. 333)", ("decree", "PNDCL 333", None)),
        ("Guidelines on Kiosk Towers under Act 999", ("guideline", None, "Act 999")),
        ("Kiosk Towers Directive 2030", ("directive", None, None)),
        ("Circular to All Kiosk Owners", ("circular", None, None)),
        ("Imaginary Levy (Amendment) Bill, 2031", ("bill", None, None)),
        (
            "Kiosk (Approval of Bill to Amend Art. 9) Regulations, 2030 C.I. 501",
            ("constitutional_instrument", "C.I. 501", None),
        ),
        ("PD ON IMAGINARY HEARINGS", ("practice_direction", None, None)),
        ("THE CONSTITUTION OF AN IMAGINED REPUBLIC 2030", ("constitution", None, None)),
    ],
)
def test_kinds_and_numbers_come_from_titles(title, expected):
    assert r.classify(title) == expected


def test_bank_titles_naming_reports_or_auctions_as_their_subject_are_kept():
    keep = (
        "Notice on Credit Reports by Kiosk Bureaus",
        "Guidelines for Kiosk Exchange Through Spot Auctions",
    )
    assert not any(r.BOG_NOT_LAW.search(t) for t in keep)


def test_a_title_s_year_is_not_its_instrument_number():
    assert r.title_year("Kiosk Regulations, 2011 (L.I. 1994)") == 2011
    assert r.title_year("Stalls Act, 1993 (Act 999)") == 1993 and r.title_year("Stalls Act 2016") == 2016


def test_a_day_first_date_and_an_escaped_address():
    assert r.dmy("05-04-1993") == "1993-04-05" and r.dmy("NaN") is None
    assert r.address("https://e.gh/a/", "f/My File (1).pdf") == "https://e.gh/a/f/My%20File%20(1).pdf"
    assert r.address("https://e.gh/", "x%20y.pdf") == "https://e.gh/x%20y.pdf"
    assert r.address("https://e.gh/", "https://e.gh//wp-content//a.pdf") == "https://e.gh/wp-content/a.pdf"


# --- Parliament repository -------------------------------------------------------------------------


def stream(uuid, name, size, bundle="ORIGINAL", md5="0" * 32, seq=1):
    return {
        "uuid": uuid,
        "name": name,
        "sizeBytes": size,
        "bundleName": bundle,
        "sequenceId": seq,
        "checkSum": {"checkSumAlgorithm": "MD5", "value": md5},
        "_links": {"self": {"href": "x"}},
    }


def item(uuid, handle, title, originals=(), texts=(), alt=None, issued="2030-01-02"):
    meta = {
        "dc.title": [{"value": title}],
        "dc.date.issued": [{"value": issued}],
        "dc.identifier.uri": [{"value": f"https://repository.parliament.gh/handle/{handle}"}],
        "dc.contributor.author": [{"value": "Imaginary, Minister"}],
        "dc.language.iso": [{"value": "en"}],
        "dc.type": [{"value": "Working Paper"}],
    }
    if alt:
        meta["dc.title.alternative"] = [{"value": alt}]

    def bundle(name, streams):
        return {
            "name": name,
            "_embedded": {
                "bitstreams": {
                    "_embedded": {"bitstreams": list(streams)},
                    "page": {"totalElements": len(streams)},
                }
            },
            "_links": {"bitstreams": {"href": f"{REPO_API}/core/bundles/{name}-{uuid}/bitstreams"}},
        }

    bundles = [bundle("TEXT", texts)] if texts else []
    if originals:
        bundles.append(bundle("ORIGINAL", originals))
    return {
        "uuid": uuid,
        "handle": handle,
        "name": title,
        "metadata": meta,
        "inArchive": True,
        "withdrawn": False,
        "lastModified": "2030-01-03T00:00:00Z",
        "_embedded": {"bundles": {"_embedded": {"bundles": bundles}}},
        "_links": {"self": {"href": "x"}},
    }


def browse(scope, page, total_pages, total, items):
    url = (
        f"{REPO_API}/discover/browses/title/items?scope={scope}&size=100&page={page}&embed=bundles/bitstreams"
    )
    body = {
        "_embedded": {"items": items},
        "page": {"number": page, "totalPages": total_pages, "totalElements": total},
    }
    return url, body


def repository_site():
    a1 = "aaaaaaaa-0000-4000-8000-000000000001"
    pages = {
        f"{REPO_API}/core/communities/{STATUTES}/subcommunities?size=100": {
            "_embedded": {
                "subcommunities": [
                    {"uuid": "acts-uuid", "handle": "1/1", "name": "ACTS OF AN IMAGINED REPUBLIC"},
                    {"uuid": "bills-uuid", "handle": "1/2", "name": "BILLS"},
                    {"uuid": "li-uuid", "handle": "1/3", "name": "LEGISLATIVE INSTRUMENTS"},
                ]
            }
        }
    }
    acts_page0 = [
        item(
            "i1",
            "1/10",
            "Imaginary Levy Act, 2031",
            originals=[stream(a1, "Act 1201.pdf", 1000, md5="a" * 32)],
            texts=[stream("t1", "Act 1201.pdf.txt", 30, bundle="TEXT")],
            alt="Act 1201",
        ),
        item(
            "i2",
            "1/11",
            "Harbour Lights Act, 1961 (Act 77)",
            originals=[
                stream("bbbbbbbb-0000-4000-8000-000000000002", "HARBOUR LIGHTS ACT (ACT 77).pdf", 2000),
                stream("bbbbbbbb-0000-4000-8000-000000000003", "ACT 77 Rev. Ed).pdf", 1500, seq=2),
            ],
        ),
        item(
            "i3",
            "1/12",
            "Imaginary Levy (Amendment) Bill, 2031",
            originals=[stream("c" * 8 + "-0000-4000-8000-000000000004", "b.pdf", 5)],
        ),
    ]
    acts_page1 = [
        item(
            "i4",
            "1/13",
            "slot gacor maxwin",
            originals=[stream("d" * 8 + "-0000-4000-8000-000000000005", "s.pdf", 5)],
        ),
        item("i5", "1/14", "Lagoon Fishing Act, 1962 (Act 99)"),  # no file
        item(
            "i7",
            "1/16",
            "Lagoon Boats Act, 1962",
            originals=[stream("ffffffff-0000-4000-8000-000000000007", "ACT 105.pdf", 9)],
        ),
    ]
    li = [
        item(
            "i6",
            "1/15",
            "Kiosk (Licensing) Regulations, 2030 made under Act 1201",
            originals=[stream("eeeeeeee-0000-4000-8000-000000000006", "L.I. 2999.pdf", 700)],
            alt="L.I. 2999",
        )
    ]
    for scope, page, total_pages, total, items in (
        ("acts-uuid", 0, 2, 6, acts_page0),
        ("acts-uuid", 1, 2, 6, acts_page1),
        ("li-uuid", 0, 1, 1, li),
    ):
        url, body = browse(scope, page, total_pages, total, items)
        pages[url] = body
    return Site(pages)


def test_the_repository_gives_an_item_per_original_file_with_its_checksum_paging_its_browse():
    site = repository_site()
    found = read("parliament-repository", site)
    act = found.items[f"{REPO_API}/core/bitstreams/aaaaaaaa-0000-4000-8000-000000000001/content"]
    assert act["type"] == "act" and act["record_url"] == "https://repository.parliament.gh/handle/1/10"
    listed = act["listed"]
    assert listed["number"] == "Act 1201" and listed["year"] == 2031 and listed["size_bytes"] == 1000
    assert listed["file"]["checksum"] == "a" * 32 and listed["file"]["text_layer_bytes"] == 30
    assert listed["type_from"] == "title" and "_links" not in act["listed_raw"]["item"]
    lagoon = found.items[f"{REPO_API}/core/bitstreams/ffffffff-0000-4000-8000-000000000007/content"]
    assert lagoon["listed"]["number"] == "Act 105" and lagoon["listed"]["number_from"] == "file name"
    harbour = [i for i in found.items.values() if i["listed"].get("handle") == "1/11"]
    assert len(harbour) == 2 and {i["listed"]["file"].get("version") for i in harbour} == {
        None,
        "revised edition",
    }
    instrument = found.items[f"{REPO_API}/core/bitstreams/eeeeeeee-0000-4000-8000-000000000006/content"]
    assert instrument["type"] == "legislative_instrument"
    assert instrument["listed"]["number"] == "L.I. 2999" and instrument["listed"]["mentions"] == "Act 1201"
    assert sorted(x["reason"] for x in found.rejected) == [
        "a bill: bills wait for a later wave",
        "spam words in the title",
    ]
    assert [x["reason"] for x in found.without_file] == ["the item has no file"]
    assert not any("bills-uuid" in url for url in site.asked)  # bills are a later wave
    assert any("left out: bills wait" in n for n in found.notes)
    assert found.complete and found.cursor["communities"]["ACTS OF AN IMAGINED REPUBLIC"] == {
        "total": 6,
        "read": 6,
    }


def test_a_repository_listing_short_of_its_total_is_marked_incomplete():
    site = repository_site()
    url, body = browse("li-uuid", 0, 1, 3, body_items := [])  # says 3, gives none
    site.pages[url] = body
    found = read("parliament-repository", site)
    assert body_items == [] and not found.complete
    assert any("says 3 items; 0 were read" in n for n in found.notes)


# --- Parliament website: the Acts table ------------------------------------------------------------

ACTS_TABLE = """<html><body><table>
<tr><th>Title</th><th>Laid by</th><th>Laid on</th><th>Gazetted on</th><th>Date of Assent</th><th></th></tr>
<tr onclick="showPDF('bills/Imaginary Levy Act.pdf','Imaginary Levy Act');"><td> Imaginary Levy Act, 2031</td>
<td>A. MINISTER</td><td>20-02-2031</td><td>31-03-2031</td><td>31-03-2031</td><td></td></tr>
<tr onclick="showPDF('bills/Imaginary Levy Act.pdf','Imaginary Levy Act');"><td> IMAGINARY LEVY ACT (ACT 1201)</td>
<td>NaN</td><td>20-02-2031</td><td>31-03-2031</td><td>31-03-2031</td><td></td></tr>
<tr onclick="showPDF('bills/x.pdf','x');"><td>buy cheap viagra</td><td>PARL</td><td></td><td></td><td></td><td></td></tr>
<tr><td>Harbour Lights Act 1961 (ACT 77)</td><td>PARL</td><td>01-01-1961</td><td></td><td>02-01-1961</td><td></td></tr>
</table></body></html>"""


def test_the_acts_table_gives_dates_and_its_files_are_refused_never_requested():
    site = Site({r.PARLIAMENT_ACTS: ACTS_TABLE}, disallowed=["https://www.parliament.gh/epanel/"])
    found = read("parliament-acts-list", site)
    assert list(found.items) == ["https://www.parliament.gh/epanel/docs/bills/Imaginary%20Levy%20Act.pdf"]
    act = found.items["https://www.parliament.gh/epanel/docs/bills/Imaginary%20Levy%20Act.pdf"]
    assert act["refused"] == r.EPANEL_REFUSED and act["type"] == "act"
    assert act["listed"]["laid_on"] == "2031-02-20" and act["listed"]["assented_on"] == "2031-03-31"
    assert act["listed"]["laid_by"] == "A. MINISTER"
    assert act["also_listed_as"][0]["listed"]["number"] == "Act 1201"  # the same file on two rows
    assert "laid_by" not in act["also_listed_as"][0]["listed"]  # "NaN" is no one
    assert [x["reason"] for x in found.rejected] == ["spam words in the title"]
    assert [x["title"] for x in found.without_file] == ["Harbour Lights Act 1961 (ACT 77)"]
    assert site.asked == [r.PARLIAMENT_ACTS]


def test_a_changed_acts_table_stops_the_source():
    site = Site({r.PARLIAMENT_ACTS: "<table><tr><th>Name</th></tr></table>"})
    with pytest.raises(engine.SourceStopped, match="columns changed"):
        read("parliament-acts-list", site)


# --- Constitution PDF and the Judicial Service -----------------------------------------------------


def test_the_constitution_pdf_is_listed_from_the_survey_and_never_requested():
    site = Site({})
    found = read("osp-constitution", site)
    pdf = found.items["https://osp.gov.gh/media/Resources/Ghana_Constitution.pdf"]
    assert pdf["type"] == "constitution" and "refused" not in pdf and pdf["listed"]["size_bytes"] == 621718
    assert site.asked == []


RULES_PAGE = """<html><head><title>Imaginary Court Rules</title></head><body>
<article class="item-page"><p><a href="/jsfiles/ImaginaryRules.pdf">Click to open the rules</a></p>
<p><a href="https://elsewhere.example/x.pdf">elsewhere</a></p></article></body></html>"""
DIRECTIONS_PAGE = """<html><body><article class="item-page">
<p><a href="/images/practice_directions/PD_ON_IMAGINED_COSTS.pdf">PD ON IMAGINED COSTS</a></p>
<p><a href="/images/practice_directions/AG_ON_IMAGINED_NUMBERS.pdf">AG ON IMAGINED NUMBERS</a></p>
</article></body></html>"""


def test_court_rules_are_kept_and_practice_directions_refused_under_images():
    pages = gh.SOURCES["judicial-service"]["pages"]
    site = Site(
        {pages["rules"]: RULES_PAGE, pages["practice_directions"]: DIRECTIONS_PAGE},
        disallowed=["https://judicial.gov.gh/images/"],
    )
    found = read("judicial-service", site)
    rules = found.items["https://judicial.gov.gh/jsfiles/ImaginaryRules.pdf"]
    assert (
        rules["type"] == "rules"
        and rules["listed"]["title"] == "Imaginary Court Rules"
        and "refused" not in rules
    )
    pd = found.items["https://judicial.gov.gh/images/practice_directions/PD_ON_IMAGINED_COSTS.pdf"]
    ag = found.items["https://judicial.gov.gh/images/practice_directions/AG_ON_IMAGINED_NUMBERS.pdf"]
    assert pd["type"] == "practice_direction" and ag["type"] == "guideline"
    assert pd["refused"] == r.IMAGES_REFUSED and ag["refused"] == r.IMAGES_REFUSED
    assert found.rejected[0]["reason"].startswith("off the source's hosts")
    assert site.asked == [pages["rules"], pages["practice_directions"]]


MENU = (
    """<ul class="sj-flat-menu">"""
    + "".join(
        f'<li><div class="fm-link"><a href="/index.php/{slug}">{label}</a></div></li>'
        for slug, label in [
            ("preamble", "Preamble"),
            ("first-part", "First Part"),
            ("second-part", "Second Part"),
            *[(f"filler-{n}", f"Filler {n}") for n in range(8)],
        ]
    )
    + "</ul>"
)


NAVIGATION = (  # the site's main menu also links the preamble, among many other pages
    '<ul class="main-nav"><li><a href="/index.php/preamble">About Us</a><ul>'
    + "".join(f'<li><a href="/index.php/about/page-{n}">Page {n}</a></li>' for n in range(20))
    + "</ul></li></ul>"
    + '<ul class="subnavi"><li><a href="/index.php/preamble">Constitution</a></li>'
    + "".join(f'<li><a href="/index.php/explore/topic-{n}">Topic {n}</a></li>' for n in range(12))
    + "</ul>"
)


def constitution_page(heading: str, body: str) -> str:
    return (
        f"<html><body>{NAVIGATION}{MENU}<article class='item-page'><h1>AN IMAGINED CONSTITUTION 2030</h1>"
        f"<h3>{heading}</h3><p>{body}</p></article></body></html>"
    )


def test_constitution_pages_are_kept_and_injected_links_rejected_never_kept():
    base = "https://judicial.gov.gh/index.php/"
    spam = (
        '<span style="position: absolute; overflow: hidden; height: 0px;">'
        '<a href="http://shop.example/oem">cheap software oem</a></span>'
    )
    pages = {
        base + "preamble": constitution_page("THE PREAMBLE", "We the imagined people " + spam),
        base + "first-part": constitution_page("CHAPTER 001 THE FIRST PART", "1 (1) An invented article."),
    }
    for n in range(8):
        pages[base + f"filler-{n}"] = constitution_page(f"CHAPTER {n + 3:03d}", "Text.")
    site = Site(pages)  # "second-part" answers 404
    found = read("judicial-constitution", site)
    preamble = found.items[base + "preamble"]
    assert preamble["type"] == "constitution" and preamble["listed"]["injected_links"] == 1
    assert preamble["listed"]["title"] == "AN IMAGINED CONSTITUTION 2030: Preamble"
    assert "oem" not in json.dumps(found.items)  # no spam kept
    assert found.items[base + "first-part"]["listed"]["chapter"] == 1
    reasons = [x["reason"] for x in found.rejected]
    assert reasons.count("a link injected into the Constitution's text (spam): not kept") == 1
    assert "HTTP 404" in reasons and len(found.items) == 10
    assert not any(
        "/about/" in u or "/explore/" in u for u in site.asked
    )  # the main navigation is not followed
    spammed = next(x for x in found.rejected if x.get("link"))
    assert spammed["hidden"] is True and spammed["link"] == "http://shop.example/oem"
    assert any("injected" in n for n in found.notes)


# --- Bank of Ghana ---------------------------------------------------------------------------------


def bog_feed(feed, page, posts, total_pages=1):
    url = f"https://www.bog.gov.gh/wp-json/wp/v2/{feed}?per_page=100&page={page}&_fields={r.BOG_FIELDS}"
    return url, (200, {"x-wp-totalpages": str(total_pages)}, json.dumps(posts))


def post(pid, feed, slug, title, date="2030-05-06T10:00:00"):
    return {
        "id": pid,
        "date": date,
        "slug": slug,
        "link": f"https://www.bog.gov.gh/{feed}/{slug}/",
        "title": {"rendered": title},
    }


def record_page(own: list[str], others: list[str]) -> str:
    def a(href):
        return f'<a href="https://www.bog.gov.gh/wp-content/uploads/2030/01/{href}">Download</a>'

    return (
        "<html><body><div class='jet-button__container'>"
        + "".join(a(h) for h in own)
        + "</div><div class='jet-listing-grid'>"
        + "".join(a(h) for h in others)
        + "</div></body></html>"
    )


def test_the_bank_feeds_are_paged_left_out_by_title_and_each_record_page_read_for_its_own_files():
    pages = dict(
        [
            bog_feed(
                "banking_acts",
                1,
                [post(1, "banking_acts", "imaginary-act", "Imaginary Banking Act, 2030 (Act 1300)")],
            ),
            bog_feed(
                "reg_directives",
                1,
                [
                    post(2, "reg_directives", "kiosk-directive", "Kiosk Lending Directive"),
                    post(
                        3, "reg_directives", "kiosk-draft", "Kiosk Liquidity Directive &#8211; Exposure Draft"
                    ),
                ],
            ),
            bog_feed(
                "notice",
                1,
                [post(4, "notice", "gold", "Gold Coin Pricing &#8211; 1 May 2030")],
                total_pages=2,
            ),
            bog_feed(
                "notice",
                2,
                [
                    post(5, "notice", "notice-no-7", "Notice No.7 &#8211; Unlicensed Kiosk Lenders"),
                    post(
                        6,
                        "notice",
                        "notice-no-8",
                        "Notice No.8 &#8211; National Competitive Tendering &#8211; Chairs",
                    ),
                    post(7, "notice", "fx", "Results of Kiosk Forex Forward Rates Auction No. 0012"),
                    post(8, "notice", "kiosk-annual", "Kiosk Oversight Annual Report 2030"),
                ],
                total_pages=2,
            ),
        ]
    )
    pages["https://www.bog.gov.gh/banking_acts/imaginary-act/"] = record_page(
        ["act-1300.pdf"], ["other-act.pdf"]
    )
    pages["https://www.bog.gov.gh/reg_directives/kiosk-directive/"] = record_page(
        ["kiosk-directive.pdf", "kiosk-schedules.zip"], ["other-directive.pdf"]
    )
    pages["https://www.bog.gov.gh/notice/notice-no-7/"] = record_page(["notice-7.pdf"], [])
    site = Site(pages)
    found = read("bog", site)
    uploads = "https://www.bog.gov.gh/wp-content/uploads/2030/01/"
    assert sorted(found.items) == [
        uploads + "act-1300.pdf",
        uploads + "kiosk-directive.pdf",
        uploads + "notice-7.pdf",
    ]
    act = found.items[uploads + "act-1300.pdf"]
    assert (
        act["type"] == "act"
        and act["listed"]["number"] == "Act 1300"
        and act["listed"]["posted"] == "2030-05-06"
    )
    assert act["record_url"] == "https://www.bog.gov.gh/banking_acts/imaginary-act/"
    assert found.items[uploads + "kiosk-directive.pdf"]["type"] == "directive"
    notice = found.items[uploads + "notice-7.pdf"]
    assert notice["type"] == "notice" and notice["listed"]["notice_number"] == 7
    reasons = sorted(x["reason"] for x in found.rejected)
    assert reasons == [
        "a ZIP file, not a document format the fetch takes",
        "an exposure draft, not a law in force",
        "not a law or regulatory notice (procurement, gold coin price, report, FAQ or form)",
        "not a law or regulatory notice (procurement, gold coin price, report, FAQ or form)",
        "not a law or regulatory notice (procurement, gold coin price, report, FAQ or form)",
        "not a law or regulatory notice (procurement, gold coin price, report, FAQ or form)",
    ]
    # record pages only for the entries kept by their titles
    assert not any(u.endswith(("/gold/", "/kiosk-draft/", "/notice-no-8/")) for u in site.asked)
    assert found.cursor["record_pages_read"] == 3


# --- Securities and Exchange Commission, NCA, Minerals Commission ---------------------------------

SEC_PAGE = """<html><body>
<h2>Directives</h2>
<div class="vc_tta-panel"><div class="vc_tta-panel-title">2030</div><div class="vc_tta-panel-body"><p>
<a href="/wp-content/uploads/Final-Regulatory-Laws/Directives/Kiosk Directive_SEC_DIR_001_02_2030.pdf">Directive To Kiosk Operators</a></p>
<p><a href="/wp-content/uploads/Final-Regulatory-Laws/Directives/Kiosk-Data.xlsx">Kiosk data file</a></p></div></div>
<h2>Guidelines</h2>
<div class="vc_tta-panel"><div class="vc_tta-panel-title">Unclassified</div><div class="vc_tta-panel-body">
<p><a href="/wp-content/uploads/Final-Regulatory-Laws/Guidelines/Kiosk_Guidelines_2030.pdf">Kiosk Guidelines 2030</a></p>
<p><a href="https://elsewhere.example/wp-content/uploads/x.pdf">Elsewhere Guidelines</a></p></div></div>
</body></html>"""
SEC_LAWS = """<html><body><p>
<a href="/wp-content/uploads/Securities-Industry-Laws/Kiosk-Regulations-2030-LI-2999.pdf">Kiosk Regulations 2030 (LI 2999)</a>
<a href="/wp-content/uploads/Securities-Industry-Laws/Kiosk_Act_2030_Act_1300.pdf">Kiosk Act, 2030, Act 1300</a></p></body></html>"""
SEC_CIRCULARS = """<html><body><h2>Circulars</h2><div class="vc_tta-panel"><div class="vc_tta-panel-title">2000 - 2010</div><p>
<a href="/wp-content/uploads/Final-Regulatory-Laws/Circulars/Implementation of Regulation 9 of Kiosk Regulations 2003 LI1999.pdf">
Implementation of Regulation 9 of the Kiosk Regulations 2003 LI1999</a></p></div>
<h2>Codes</h2><p><a href="/wp-content/uploads/Final-Regulatory-Laws/Codes/Kiosk_Code.pdf">Kiosk Governance Code</a></p></body></html>"""


def test_sec_pages_give_kinds_by_section_and_title_and_leave_out_spreadsheets_and_other_hosts():
    pages = gh.SOURCES["sec"]["pages"]
    site = Site(
        {
            pages["laws"]: SEC_LAWS,
            pages["directives and guidelines"]: SEC_PAGE,
            pages["circulars and codes"]: SEC_CIRCULARS,
        }
    )
    found = read("sec", site)
    by_title = {i["listed"]["title"]: i for i in found.items.values()}
    directive = by_title["Directive To Kiosk Operators"]
    assert directive["type"] == "directive" and directive["listed"]["reference"] == "SEC/DIR/001/02/2030"
    assert directive["listed"]["section"] == "Directives" and directive["listed"]["period"] == "2030"
    assert " " not in directive["url"] and "%20" in directive["url"]
    assert by_title["Kiosk Guidelines 2030"]["type"] == "guideline"
    li = by_title["Kiosk Regulations 2030 (LI 2999)"]
    assert li["type"] == "legislative_instrument" and li["listed"]["number"] == "L.I. 2999"
    assert by_title["Kiosk Act, 2030, Act 1300"]["listed"]["number"] == "Act 1300"
    circular = by_title["Implementation of Regulation 9 of the Kiosk Regulations 2003 LI1999"]
    assert circular["type"] == "circular" and "number" not in circular["listed"]
    assert circular["listed"]["mentions"] == "L.I. 1999"  # a reference, not its own number
    assert by_title["Kiosk Governance Code"]["type"] == "code"
    assert sorted(x["reason"] for x in found.rejected) == [
        "a XLSX file, not a document format the fetch takes",
        "off the source's hosts (elsewhere.example)",
    ]


NCA_PAGE = """<html><body>
<div class="vc_tta-panel"><div class="vc_tta-panel-title">Legislations</div><div class="vc_tta-panel-body">
<div class="item"><h4 class="job-name">Kiosk Communications Act, 2030 (Act 1300)</h4>
<div class="job-description">An Act to regulate imagined kiosks.</div>
<div class="job-button"><a href="/wp-content/uploads/2030/09/Kiosk-Act-1300.pdf">Download</a></div></div></div></div>
<div class="vc_tta-panel"><div class="vc_tta-panel-title">Guidelines, Codes &amp; Others</div><div class="vc_tta-panel-body">
<div class="item"><h4 class="job-name">Kiosk Numbering Guidelines</h4>
<div class="job-button"><a href="/wp-content/uploads/2030/09/Kiosk-Numbering.zip">Download</a></div></div>
<div class="item"><h4 class="job-name">National Kiosk Policy</h4>
<div class="job-button"><a href="/wp-content/uploads/2030/09/Kiosk-Policy.pdf">Download</a></div></div>
<div class="item"><h4 class="job-name">Guidelines on Kiosk Towers under Act 1300</h4>
<div class="job-button"><a href="/wp-content/uploads/2030/09/Towers.pdf">Download</a></div></div>
</div></div></body></html>"""


def test_nca_keeps_acts_with_their_long_titles_and_leaves_out_zips_and_policies():
    site = Site({r.NCA_URL: NCA_PAGE})
    found = read("nca", site)
    act = found.items["https://nca.org.gh/wp-content/uploads/2030/09/Kiosk-Act-1300.pdf"]
    assert act["type"] == "act" and act["listed"]["number"] == "Act 1300"
    assert (
        act["listed"]["description"] == "An Act to regulate imagined kiosks."
        and act["listed"]["tab"] == "Legislations"
    )
    towers = found.items["https://nca.org.gh/wp-content/uploads/2030/09/Towers.pdf"]
    assert towers["type"] == "guideline" and towers["listed"]["mentions"] == "Act 1300"
    assert sorted(x["reason"] for x in found.rejected) == [
        "a ZIP file, not a document format the fetch takes",
        "a policy, not a law",
    ]


MINCOM_ACTS = """<html><body><div class="elementor-flip-box">
<div class="elementor-flip-box__layer elementor-flip-box__front"><div class="elementor-flip-box__layer__description">
The Kiosk Commission Act, 2030 (Act 1300)</div></div>
<div class="elementor-flip-box__layer elementor-flip-box__back"><h3>1. ACT 1300</h3>
<a class="elementor-flip-box__button" href="https://www.mincom.gov.gh/wp-content/uploads/2030/03/Kiosk-Commission-Act-2030-Act-1300.pdf">DOWNLOAD</a>
</div></div></body></html>"""
MINCOM_REGS = """<html><body><div class="elementor-column"><h3>Kiosks &amp; Stalls</h3><h4>(General) Regulation</h4>
<p><a href="https://www.mincom.gov.gh/wp-content/uploads/2030/06/Kiosks-General-Regulations-2030-L.I.-2999.pdf">DOWNLOAD &gt;&gt;</a></p>
</div></body></html>"""


def test_minerals_pages_take_numbers_and_years_from_the_file_names_when_the_titles_lack_them():
    pages = gh.SOURCES["mincom"]["pages"]
    found = read("mincom", Site({pages["acts"]: MINCOM_ACTS, pages["regulations"]: MINCOM_REGS}))
    act = found.items[
        "https://www.mincom.gov.gh/wp-content/uploads/2030/03/Kiosk-Commission-Act-2030-Act-1300.pdf"
    ]
    assert act["type"] == "act" and act["listed"]["title"] == "The Kiosk Commission Act, 2030 (Act 1300)"
    reg = found.items[
        "https://www.mincom.gov.gh/wp-content/uploads/2030/06/Kiosks-General-Regulations-2030-L.I.-2999.pdf"
    ]
    assert reg["listed"]["title"] == "Kiosks & Stalls (General) Regulation"
    assert reg["type"] == "legislative_instrument" and reg["listed"]["number"] == "L.I. 2999"
    assert reg["listed"]["year"] == 2030


def test_an_empty_listing_page_stops_the_source_rather_than_listing_nothing():
    with pytest.raises(engine.SourceStopped, match="the page changed"):
        read("nca", Site({r.NCA_URL: "<html><body>Maintenance</body></html>"}))


# --- through the engine: kept answers read again ---------------------------------------------------


def test_a_catalogue_run_is_kept_and_read_again_without_the_site(tmp_path):
    country = replace(gh.COUNTRY, staging=tmp_path)
    robots = {
        "www.parliament.gh": {
            "rules": [[False, "/epanel/"]],
            "crawl_delay": None,
            "disallow_all": False,
            "note": "robots.txt read",
        }
    }
    site = Site(
        {r.PARLIAMENT_ACTS: ACTS_TABLE}, disallowed=["https://www.parliament.gh/epanel/"], robots=robots
    )
    first = engine.catalogue(country, "parliament-acts-list", client=site, log=lambda m: None)
    assert first["outcome"] == "ok" and first["items"] == 1 and first["refused"] == 1
    again = engine.reparse(country, "parliament-acts-list", log=lambda m: None)
    assert again["items"] == 1 and again["refused"] == 1 and again["outcome"].startswith("ok (read again")
    kept = json.loads((tmp_path / "catalogue" / "parliament-acts-list.json").read_text())
    assert kept["items"][0]["refused"] == r.EPANEL_REFUSED and kept["without_file"]


def test_the_country_is_wired_to_every_source():
    assert set(gh.COUNTRY.readers) == set(gh.SOURCES)
    assert gh.COUNTRY.html_sources == {"judicial-constitution"}
    for source in gh.SOURCES.values():
        assert source["wave"] == 1 and source["fetch"] is True and source["robots"] and source["terms"]
        assert source["cadence"] in ("weekly", "monthly") and set(source["kinds"]) <= set(gh.TYPES)
