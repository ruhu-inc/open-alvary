"""The Tanzanian catalogue (ingestion.countries.tz): each source's listing read into ledger items from
small invented answers (titles, ids and addresses are made up; no real document text): the e-Library's
DSpace items and files (sizes, checksums, one item per checksum), paged e-GA pages and their side lists,
tables with tabs, TCRA's cards, PDPC's law pages and FCC's feed; kinds and numbers from English and
Kiswahili titles; injected spam and SQL rows dropped unread; Zanzibar's laws listed without a file; held
sources never read; and a run read again from its kept answers."""

import json
from dataclasses import replace

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite, registry
from ingestion.countries import tz
from ingestion.countries.tz import readers as r
from schema import kinds


class Site:
    """Invented answers by address in place of a polite client. `disallowed` are address prefixes
    robots.txt disallows: asking for one fails the test, as the polite client would refuse it."""

    def __init__(self, pages: dict, disallowed=(), robots=None):
        self.pages, self.disallowed = pages, disallowed
        self.asked: list[str] = []
        self.requests: dict[str, int] = {}
        self.refused_paths: list[str] = []
        self.robots = robots or {}
        self.record = None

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


def read(source_id: str, site) -> engine.Found:
    found = engine.Found(source_id, tz.TYPES)
    tz.READERS[source_id](site, found, {}, log=lambda m: None)
    return found


def by_title(found) -> dict:
    return {i["listed"]["title"]: i for i in found.items.values()}


# --- what a title says -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("THE KIOSK (AMENDMENT) REGULATIONS, 2030, GOVERNMENT NOTICE NO. 132", ("132", None)),
        ("GN NO. 67 OF 2030.pdf", ("67", 2030)),
        ("GN158B-THE KIOSK (RELIEF) REGULATIONS, 2030", ("158B", None)),
        ("G.N. NO. 96 OF 2005", ("96", 2005)),
        ("Tangazo la Serikali (GN) Na. 91 la tarehe 03 Aprili, 2030.pdf", ("91", None)),
        ("KANUNI ZA VIBANDA, TANGAZO LA SERIKALI NA. 385 LA 2030", ("385", 2030)),
        ("THE KIOSK (EXEMPTION) GN: NO. 300 OF 2030", ("300", 2030)),
        ("THE DESIGN 5 ACT", (None, None)),
    ],
)
def test_government_notice_numbers_in_english_and_kiswahili(text, expected):
    assert r.gn_number(text) == expected


def test_act_numbers_chapters_and_editions():
    assert r.act_number("THE KIOSK (NO. 2) ACT, NO. 7 OF 2030.") == ("7", 2030)
    assert r.act_number("Sheria ya Vibanda, Nam. 9 ya 2030") == ("9", 2030)
    assert r.act_number("GOVERNMENT NOTICE NO. 22 OF 2030") == (None, None)  # a notice's number
    assert r.act_number("GAZETI LA SERIKALI, TOLEO NA. 52, 2030") == (None, None)
    assert r.cap_of("THE KIOSK ACT, CHAPTER 24 R.E. 2023") == "24"
    assert r.cap_of("SHERIA YA VIBANDA, SURA YA 127 (R.E. 2023 A.S. 2025)") == "127"
    assert r.version_of("THE KIOSK ACT, CHAPTER 197 (R.E 2023 A.S. 2025)") == "R.E. 2023 A.S. 2025"
    assert r.version_of("The Kiosk Act R.e 2022") == r.version_of("The Kiosk Act R:e 2022") == "R.E. 2022"
    assert r.version_of("CHAPTER 1 - THE KIOSK ACT.doc FINAL REVISED 2020.pdf") == "revised 2020"
    assert r.version_of("THE KIOSK ACT, REVISED EDITION, 2023") == "R.E. 2023"
    assert r.version_of("THE PROCEDURE 2023 RULES") is None
    assert r.title_year("THE KIOSK ACT, CHAPTER 24 R.E. 2023") is None  # the edition's year is not its own
    assert r.title_year("THE KIOSK ACT, ACT NO. 7 OF 2030.") == 2030
    assert r.title_year("THE KIOSK RULES 2003, G.N. NO. 96 OF 2005") == 2003


@pytest.mark.parametrize(
    "text, expected",
    [
        ("04 December, 2030", "2030-12-04"),
        ("Government Gazzete 13 Novemba, 2030", "2030-11-13"),
        ("Posted On 09th Nov 2030", "2030-11-09"),
        ("2 nd Apr, 2030", "2030-04-02"),
        ("30-09-2030", "2030-09-30"),
        ("2030-07-01", "2030-07-01"),
        ("CHAPTER 24 THE 2023", None),
        ("31-02-2030", None),
    ],
)
def test_dates_in_english_kiswahili_and_digits(text, expected):
    assert r.find_date(text)[0] == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("THE KIOSK (AMENDMENT) REGULATIONS, 2030", ("regulation", None)),
        ("Kanuni za Vibanda za Mwaka 2030", ("regulation", None)),
        ("Sheria ya Vibanda, 2030", ("act", None)),
        ("KATIBA YA JAMHURI YA VIBANDA", ("constitution", None)),
        ("Gazeti la Serikali", ("gazette", None)),
        ("Government Gazzete 13 November, 2030", ("gazette", None)),
        ("HATI YA UHAMISHO WA KIBANDA", ("notice", None)),
        ("Mwongozo wa Uwasilishaji wa Sheria za Vibanda", ("guideline", None)),
        ("Circular - Publication of Guidance Note on Kiosks", ("circular", None)),
        ("Rules governing the Kiosk Facility", ("rules", None)),
        ("Guidelines on Reporting of Kiosk Risks and Opportunities", ("guideline", None)),
        ("MAJINA YA VIBANDA - KANUNI ZA WAMILIKI", ("regulation", None)),
        ("THE KIOSK (EXEMPTION) ORDER, 2030, GN NO. 9", ("order", None)),
        ("THE DISTRICT KIOSK CODE OF CONDUCT, 2030", ("guideline", None)),
        ("GOVERNMENT NOTICE NO. 50 KIOSK OFFICE", ("notice", None)),
        (
            "Muswada wa Sheria ya Vibanda",
            (None, "a bill, not a law (bills wait for the owner's scope decision)"),
        ),
        ("Draft Kiosk Regulations 2030", (None, "a draft or consultation paper, not a law as made")),
        ("Annual Kiosk Report 2030", (None, "a report, form, list, advert or other publication, not a law")),
        (
            "Mkakati wa Kitaifa wa Vibanda",
            (None, "a report, form, list, advert or other publication, not a law"),
        ),
        (
            "Harare Protocol on Kiosks",
            (None, "a regional treaty or protocol, not Tanzanian law: left for the owner's decision"),
        ),
        ("THE KIOSK (FORMS) (AMENDMENT) RULES, 2030", ("rules", None)),
        ("THE KIOSK PROCEDURE CODE, CHAPTER 33", ("act", None)),
        ("THE KIOSK ACT, (CAP. 80) GN: NO. 9 OF 2030", ("notice", None)),  # the Act is its parent
        ("MAREKEBISHO YA SHERIA NDOGO ZA VIBANDA, TANGAZO LA SERIKALI Na. 24", ("by_law", None)),
        ("THE REGULATION OF KIOSK TENURE ACT, CHAPTER 267", ("act", None)),
        (
            "TAARIFA YA UTEKELEZAJI WA SHERIA YA VIBANDA",
            (None, "a report, form, list, advert or other publication, not a law"),
        ),
        ("Kiosk Stall Holders", (None, "the title names no kind of law")),
    ],
)
def test_kinds_from_english_and_kiswahili_titles(title, expected):
    assert r.kind_of(title) == expected


def test_a_government_notice_listed_under_its_parent_act_takes_its_own_kind_and_names_the_act():
    title = "THE KIOSK ACT, (CAP. 80) GN: NO. 9 OF 2030"
    assert r.kind_of(title, "THE KIOSK (STALLS) REGULATIONS, 2030") == ("regulation", None)
    assert r.parent_act(title) == "THE KIOSK ACT, (CAP. 80)"
    assert r.parent_act("THE KIOSK (STALLS) REGULATIONS, 2030, GOVERNMENT NOTICE NO. 132") is None


def test_a_title_naming_no_kind_takes_its_other_name_or_its_listing_s():
    assert (
        r.kind_of("GOVERNMENT NOTICE NO. 50 KIOSK OFFICE", "KIOSK OFFICE (ESTABLISHMENT) ORDER, 2030")[0]
        == "order"
    )
    assert r.kind_of("Taxation of Kiosk Income", None, "guideline") == ("guideline", None)
    assert r.kind_of("The Kiosk Code of Conduct, 2030 GN 177")[0] == "notice"  # made as a Government Notice


def test_injected_rows_are_recognised():
    assert r.injected("account union all select null,'x'||(1*2)||'y',null from dual--")
    assert r.injected('"))) and extractvalue(1,concat(0x7e,((select 1)),0x7e))-- -')
    assert r.injected("slot gacor maxwin")
    assert r.injected("anything", "https://x.go.tz/search/?q=anything")
    assert not r.injected("THE KIOSK (AMENDMENT) REGULATIONS, 2030")


def test_every_kind_the_catalogue_gives_maps_to_a_record_type():
    assert [k for k in tz.TYPES if kinds.record_kind("tz", k) is None] == []
    assert kinds.record_kind("tz", "notice") == ("subsidiary_legislation", "government_notice", "gn")


# --- the e-Library (DSpace) ----------------------------------------------------------------------

OSG_API = r.OSG_API


def bitstream(uuid, name, size, md5):
    return {
        "uuid": uuid,
        "name": name,
        "sizeBytes": size,
        "checkSum": {"value": md5, "checkSumAlgorithm": "MD5"},
    }


def bundle(name, streams):
    return {
        "name": name,
        "_embedded": {
            "bitstreams": {"_embedded": {"bitstreams": streams}, "page": {"totalElements": len(streams)}}
        },
    }


def dspace_item(handle, metadata, originals, texts=()):
    return {
        "uuid": f"item-{handle}",
        "handle": f"123456789/{handle}",
        "name": metadata["dc.title"],
        "inArchive": True,
        "withdrawn": False,
        "metadata": {
            k: [{"value": v} for v in (vs if isinstance(vs, list) else [vs])] for k, vs in metadata.items()
        },
        "_embedded": {
            "bundles": {
                "_embedded": {"bundles": [bundle("ORIGINAL", originals), bundle("TEXT", list(texts))]}
            }
        },
    }


U = "00000000-0000-0000-0000-0000000000{:02d}"


def osg_page(scope, items, total=None, page=0, pages=1):
    url = f"{OSG_API}/discover/browses/title/items?scope={scope}&size={r.OSG_PAGE}&page={page}&embed=bundles/bitstreams"
    return url, {
        "page": {
            "totalElements": total if total is not None else len(items),
            "totalPages": pages,
            "number": page,
        },
        "_embedded": {"items": items},
    }


def test_the_e_library_gives_a_file_per_item_with_its_size_checksum_and_text_layer():
    scope = next(iter(tz.SOURCES["osg-principal"]["scopes"]))
    items = [
        dspace_item(
            1,
            {
                "dc.title": "THE KIOSK ACT, CHAPTER 24 R.E. 2023",
                "dc.title.alternative": "THE KIOSK ACT",
                "dc.identifier.citation": "CHAPTER 24",
                "dc.description.abstract": "An Act to provide for kiosks.",
                "dc.date.issued": "2025-07-01",
                "dc.publisher": "GOVERNMENT PRINTER DODOMA",
                "dc.language.iso": "en",
                "dc.subject": "CHAPTER 24",
            },
            [bitstream(U.format(1), "CAP. 24 KIOSK ACT, R.E 2023", 640000, "aa" * 16)],
            [bitstream(U.format(2), "CAP. 24 KIOSK ACT, R.E 2023.txt", 61000, "bb" * 16)],
        ),
        dspace_item(  # its file is another chapter's: kept, with the mismatch noted
            2,
            {"dc.title": "THE STALL ACT, CHAPTER 36", "dc.date.issued": "2025-07-01"},
            [bitstream(U.format(3), "CAP. 35 HOLIDAYS ACT, R.E 2023.pdf", 300000, "cc" * 16)],
        ),
        dspace_item(
            3,
            {"dc.title": "SHERIA YA VIBANDA, CHAPTER 239 (R.E 2023 A.S. 2025)"},
            [bitstream(U.format(4), "CHAPTER 239.pdf", 400000, "dd" * 16)],
        ),
        dspace_item(4, {"dc.title": "slot gacor maxwin"}, [bitstream(U.format(5), "x.pdf", 1, "ee" * 16)]),
        dspace_item(
            5, {"dc.title": "THE KIOSK BILL, 2030"}, [bitstream(U.format(6), "bill.pdf", 1, "ff" * 16)]
        ),
        dspace_item(
            6,
            {"dc.title": "THE ZANZIBAR KIOSK ACT, CHAPTER 9"},
            [bitstream(U.format(7), "z.pdf", 1, "11" * 16)],
        ),
        dspace_item(7, {"dc.title": "THE EMPTY ACT, CHAPTER 8"}, []),
        dspace_item(
            8, {"dc.title": ""}, [bitstream(U.format(8), "CAP. 9 THE STOOL ACT, R.E 2023.pdf", 5, "99" * 16)]
        ),
    ]
    url, answer = osg_page(scope, items)
    found = read("osg-principal", Site({url: answer}))
    got = by_title(found)
    assert set(got) == {
        "THE KIOSK ACT, CHAPTER 24 R.E. 2023",
        "THE STALL ACT, CHAPTER 36",
        "SHERIA YA VIBANDA, CHAPTER 239 (R.E 2023 A.S. 2025)",
        "CAP. 9 THE STOOL ACT, R.E 2023",
    }
    assert (
        got["CAP. 9 THE STOOL ACT, R.E 2023"]["listed"]["title_from"] == "file name (the item has no title)"
    )
    kiosk = got["THE KIOSK ACT, CHAPTER 24 R.E. 2023"]
    assert kiosk["url"] == f"{OSG_API}/core/bitstreams/{U.format(1)}/content"
    assert kiosk["record_url"] == "https://elibrary.osg.go.tz/handle/123456789/1"
    listed = kiosk["listed"]
    assert (listed["number"], listed["cap"], listed["version"], listed["size_bytes"]) == (
        "Cap. 24",
        "24",
        "R.E. 2023",
        640000,
    )
    assert listed["file"]["checksum"] == "aa" * 16 and listed["file"]["text_layer_bytes"] == 61000
    assert listed["long_title" if "long_title" in listed else "abstract"] == "An Act to provide for kiosks."
    assert (listed["language_as_listed"], listed["publisher"], "year" not in listed) == (
        "en",
        "GOVERNMENT PRINTER DODOMA",
        True,
    )
    assert got["THE STALL ACT, CHAPTER 36"]["listed"]["file_mismatch"].startswith(
        "the file's name names Cap. 35"
    )
    assert got["SHERIA YA VIBANDA, CHAPTER 239 (R.E 2023 A.S. 2025)"]["listed"]["title_language"] == "sw"
    assert [w["reason"] for w in found.without_file] == [r.ZANZIBAR_LAW, "the item has no file"]
    assert [x["reason"] for x in found.rejected] == [
        "a bill, not a law (bills wait for the owner's scope decision)"
    ]
    assert not any("gacor" in json.dumps(x) for x in [*found.rejected, *found.without_file])
    assert found.notes == ["1 items with injected spam titles dropped unread"]


def test_two_files_with_one_checksum_are_one_item_listed_twice_and_pages_are_followed():
    source = tz.SOURCES["osg-constitution"]
    urt, znz = list(source["scopes"])
    english = bitstream(U.format(10), "Katiba English Version.pdf", 519000, "12" * 16)
    first_url, first = osg_page(
        urt,
        [dspace_item(253, {"dc.title": "The Constitution of the Kiosk Republic Of 1977"}, [english])],
        total=2,
        pages=2,
    )
    second_url, second = osg_page(
        urt,
        [
            dspace_item(
                254,
                {"dc.title": "Katiba ya Jamhuri ya Vibanda ya Mwaka 1977", "dc.language.iso": "other"},
                [
                    {**english, "uuid": U.format(11)},
                    bitstream(U.format(12), "KATIBA (1).pdf", 350000, "34" * 16),
                ],
            )
        ],
        total=2,
        page=1,
        pages=2,
    )
    zurl, zanswer = osg_page(
        znz,
        [
            dspace_item(
                88, {"dc.title": "Katiba ya Zanzibar 1984"}, [bitstream(U.format(13), "k.pdf", 1, "56" * 16)]
            )
        ],
    )
    found = read("osg-constitution", Site({first_url: first, second_url: second, zurl: zanswer}))
    assert len(found.items) == 2 and all(i["type"] == "constitution" for i in found.items.values())
    shared = found.items[f"{OSG_API}/core/bitstreams/{U.format(10)}/content"]
    assert shared["alternate_urls"] == [f"{OSG_API}/core/bitstreams/{U.format(11)}/content"]
    assert shared["also_listed_as"][0]["listed"]["title"] == "Katiba ya Jamhuri ya Vibanda ya Mwaka 1977"
    assert [w["reason"] for w in found.without_file] == [r.ZANZIBAR_LAW]
    assert found.complete


def test_government_notices_take_their_kind_from_their_words_and_their_number_from_title_or_file():
    scope = next(iter(tz.SOURCES["osg-subsidiary"]["scopes"]))
    items = [
        dspace_item(
            20,
            {
                "dc.title": "THE KIOSK (AMENDMENT) REGULATIONS, 2030, GOVERNMENT NOTICE NO. 132",
                "dc.date.issued": "2030-02-21",
            },
            [bitstream(U.format(20), "GN NO. 132 OF 2030.pdf", 516000, "21" * 16)],
        ),
        dspace_item(
            21,
            {
                "dc.title": "HATI YA UHAMISHO WA KIBANDA",
                "dc.subject": "TANGAZO LA SERIKALI Na. 110",
                "dc.date.issued": "2030-02-14",
            },
            [bitstream(U.format(21), "GN NO. 110 OF 2030.pdf", 210000, "22" * 16)],
        ),
    ]
    url, answer = osg_page(scope, items)
    got = by_title(read("osg-subsidiary", Site({url: answer})))
    regs = got["THE KIOSK (AMENDMENT) REGULATIONS, 2030, GOVERNMENT NOTICE NO. 132"]
    assert (regs["type"], regs["listed"]["number"], regs["listed"]["year"], regs["listed"]["version"]) == (
        "regulation",
        "GN No. 132 of 2030",
        2030,
        "as made",
    )
    deed = got["HATI YA UHAMISHO WA KIBANDA"]
    assert (deed["type"], deed["listed"]["number"], deed["listed"]["title_language"]) == (
        "notice",
        "GN No. 110 of 2030",
        "sw",
    )


def test_an_e_library_that_lists_nothing_stops_its_source():
    scope = next(iter(tz.SOURCES["osg-gazette"]["scopes"]))
    url, answer = osg_page(scope, [], total=0, pages=0)
    with pytest.raises(engine.SourceStopped, match="lists nothing"):
        read("osg-gazette", Site({url: answer}))


# --- pages of linked files (e-GA CMS) ------------------------------------------------------------

OCPD = "https://www.ocpd.go.tz"


def ega_card(href, title, posted):
    return f'<div class="col-12"><a href="{href}"><h6 class="text-md"><i></i></h6><div><h6 class="card-text">{title}</h6><div class="small">{posted}</div></div></a></div>'


def ega_page(cards, pages=(), side=""):
    links = "".join(f'<a href="?page={n}">{n}</a>' for n in pages)
    return f'<html><body><div class="page-content">{"".join(cards)}<div class="pagination">{links}</div></div><div class="pressside">{side}</div><footer><a href="/uploads/documents/en-1-Charter.pdf">Client Service Charter</a></footer></body></html>'


def test_e_ga_pages_are_followed_and_their_titles_dates_and_numbers_read():
    gz = f"{OCPD}/publications/government-gazette"
    supp = f"{OCPD}/publications/annual-supplement-of-2025"
    pages = {
        gz: ega_page(
            [
                ega_card(
                    "/uploads/documents/sw-1-Gazeti 4 Disemba,2030.pdf",
                    "Gazeti la Serikali",
                    "04 December, 2030",
                )
            ],
            pages=(2, 3),
            side='<a href="/uploads/documents/en-9-Prices.pdf">Kiosk Prices for December</a>'
            '<a href="/uploads/documents/en-8-GN 290.pdf">The Kiosk (Code of Conduct) Rules, 2030</a>',
        ),
        f"{gz}?page=2": ega_page(
            [
                ega_card(
                    "/uploads/documents/sw-2-Gazeti 27 Novemba.pdf", "Gazeti la Serikali", "27 Novemba, 2030"
                )
            ],
            pages=(1, 3),
        ),
        f"{gz}?page=3": ega_page([], pages=(1, 2)),
        supp: ega_page(
            [
                ega_card(
                    "/uploads/documents/sw-3-CHAPTER 239- SHERIA YA VIBANDA.pdf",
                    "Sheria ya Vibanda",
                    "01 September, 2030",
                ),
                ega_card(
                    "/uploads/documents/sw-4-ZANZIBAR KIOSK.pdf",
                    "Sheria ya Vibanda Zanzibar",
                    "01 September, 2030",
                ),
                ega_card("/uploads/documents/sw-5-x.pdf", "slot gacor", "01 September, 2030"),
            ]
        ),
        f"{OCPD}/publications/act": ega_page(
            [ega_card("/uploads/documents/sw-6-Draft.pdf", "Draft Kiosk Act", "01 May, 2030")]
        ),
        f"{OCPD}/publications/regulations": ega_page([]),
    }
    site = Site(pages)
    found = read("ocpd", site)
    got = {i["url"].rsplit("/", 1)[-1]: i for i in found.items.values()}
    assert set(got) == {
        "sw-1-Gazeti%204%20Disemba,2030.pdf",
        "sw-2-Gazeti%2027%20Novemba.pdf",
        "en-8-GN%20290.pdf",
        "sw-3-CHAPTER%20239-%20SHERIA%20YA%20VIBANDA.pdf",
    }
    gazette = got["sw-1-Gazeti%204%20Disemba,2030.pdf"]["listed"]
    assert (gazette["title"], gazette["date_posted"], gazette["issue_date"], gazette["year"]) == (
        "Gazeti la Serikali",
        "2030-12-04",
        "2030-12-04",
        2030,
    )
    assert got["sw-2-Gazeti%2027%20Novemba.pdf"]["listed"]["date_posted"] == "2030-11-27"
    chapter = got["sw-3-CHAPTER%20239-%20SHERIA%20YA%20VIBANDA.pdf"]
    assert (
        chapter["type"],
        chapter["listed"]["number"],
        chapter["listed"]["cap_from"],
        chapter["listed"]["version"],
    ) == (
        "act",
        "Cap. 239",
        "file name",
        "R.E. 2023 A.S. 2025",
    )
    rules = got["en-8-GN%20290.pdf"]  # a law in the side list is kept; prices and charters are not
    assert (rules["type"], rules["listed"]["number"]) == ("rules", "GN No. 290 of 2030")
    assert [w["reason"] for w in found.without_file] == [r.ZANZIBAR_LAW]
    assert [x["reason"] for x in found.rejected] == ["a draft or consultation paper, not a law as made"]
    assert "1 injected rows (spam or SQL text) dropped unread" in found.notes
    assert sum(1 for u in site.asked if u.startswith(gz)) == 3  # page 1 is not asked for again


def test_tables_with_tabs_take_each_tab_s_kind_and_leave_out_its_reports():
    sup = "https://www.bot.go.tz/BankSupervision/Regulations"
    page = """<html><body><nav><a href="/KioskAct2030.pdf">Sheria ya Vibanda, 2030</a>
    <a href="/Charter.pdf">Mkataba wa Huduma kwa Wateja</a></nav>
    <div class="tab-pane" id="nav-Circulars"><table><tr><td>1.</td><td>13 Apr 2030</td>
    <td><a href="/Publications/Acts, Regulations, Circulars, Guidelines/Circulars/en/1.pdf">Kiosk Reserves March 2030</a></td></tr></table></div>
    <div class="tab-pane" id="nav-AnnualReports"><table><tr><td>
    <a href="/Publications/Annual/2.pdf">Kiosk Supervision Annual Report</a></td></tr></table></div>
    </body></html>"""
    pages = {
        sup: page,
        **{
            p["url"]: "<html><body><table></table></body></html>"
            for n, p in tz.SOURCES["bot"]["pages"].items()
            if n != "bank supervision"
        },
    }
    found = read("bot", Site(pages))
    got = by_title(found)
    assert set(got) == {"Sheria ya Vibanda, 2030", "Kiosk Reserves March 2030"}
    circular = got["Kiosk Reserves March 2030"]
    assert (circular["type"], circular["listed"]["date_posted"], circular["listed"]["tab"]) == (
        "circular",
        "2030-04-13",
        "nav-Circulars",
    )
    assert (
        circular["url"]
        == "https://www.bot.go.tz/Publications/Acts,%20Regulations,%20Circulars,%20Guidelines/Circulars/en/1.pdf"
    )
    assert got["Sheria ya Vibanda, 2030"]["type"] == "act"  # a law in the menu is kept


def test_a_file_robots_txt_disallows_is_listed_as_refused_and_never_asked_for():
    url = "https://www.tra.go.tz/resource-center/8"
    table = '<table><tr><td><a href="https://www.tra.go.tz/cp/acts/Kiosk_Act.pdf">THE KIOSK ACT</a></td></tr></table>'
    pages = {url: f"<html><body>{table}</body></html>"}
    pages |= {
        p["url"]: "<html><body><table></table></body></html>"
        for p in tz.SOURCES["tra"]["pages"].values()
        if p["url"] != url
    }
    site = Site(pages, disallowed=("https://www.tra.go.tz/cp/",))
    item = next(iter(read("tra", site).items.values()))
    assert item["refused"].startswith("robots.txt of www.tra.go.tz disallows")


def test_an_empty_set_of_pages_stops_the_source_rather_than_listing_nothing():
    pages = {p["url"]: ega_page([]) for p in tz.SOURCES["pura"]["pages"].values()}
    with pytest.raises(engine.SourceStopped, match="no page lists a document"):
        read("pura", Site(pages))


# --- TCRA, PDPC, FCC -------------------------------------------------------------------------------


def tcra_card(slug, title, file):
    return (
        f'<div data-testid="document-card"><span>2 <sup>nd</sup> Apr, 2030</span>'
        f'<h3><a data-testid="document-card-title" href="/laws-and-guidelines/regulations/{slug}">{title}</a></h3>'
        f'<a download="{file}" href="https://www.tcra.go.tz/tovuti/2030/mamlaka-website/documents/regulations/{slug}.pdf">Download</a></div>'
    )


def test_tcra_cards_are_paged_as_the_page_says_and_give_record_pages_and_gn_numbers():
    base = "https://www.tcra.go.tz/laws-and-guidelines/regulations"
    # a devalue array: the pagination object holds the indices of its values (2 pages, 3 documents)
    data = [{"pagination": 1}, {"page": 2, "pageSize": 3, "pageCount": 4, "total": 5}, 1, 12, 2, 3]
    nuxt = f'<script type="application/json" id="__NUXT_DATA__">{json.dumps(data)}</script>'
    pages = {
        base: f"<html><body>{tcra_card('a', 'THE KIOSK REGULATIONS, 2030', 'en-1-Kiosk Regulations 2030 GN No.133.pdf')}{tcra_card('b', 'THE STALL RULES, 2030', 'b.pdf')}{nuxt}</body></html>",
        f"{base}?page=2": f"<html><body>{tcra_card('c', 'Draft Kiosk Code 2030', 'c.pdf')}{nuxt}</body></html>",
    }
    pages |= {
        p["url"]: "<html><body></body></html>"
        for n, p in tz.SOURCES["tcra"]["pages"].items()
        if n != "regulations"
    }
    found = read("tcra", Site(pages))
    got = by_title(found)
    assert set(got) == {"THE KIOSK REGULATIONS, 2030", "THE STALL RULES, 2030"}
    kiosk = got["THE KIOSK REGULATIONS, 2030"]
    assert kiosk["record_url"] == f"{base}/a" and kiosk["listed"]["number"] == "GN No. 133 of 2030"
    assert kiosk["listed"]["date_posted"] == "2030-04-02" and got["THE STALL RULES, 2030"]["type"] == "rules"
    assert [x["reason"] for x in found.rejected] == ["a draft or consultation paper, not a law as made"]
    assert found.cursor["pages"]["regulations"] == {"pages": 2, "cards": 3, "total": 3}


def test_pdpc_opens_each_law_s_page_for_its_pdf_and_drops_injected_search_links_unread():
    listing = tz.SOURCES["pdpc"]["url"]
    page = """<html><body><a href="/the-personal-data-protection-act-2022/">THE KIOSK DATA ACT, 2030</a>
    <a href="/publications/kiosk-regulations-2030/">THE KIOSK DATA REGULATIONS, 2030</a>
    <a href="/search/?q=account union all select null--">account union all select null--</a>
    <a href="/publications/">PUBLICATIONS</a></body></html>"""
    act_page = '<html><body><a href="/documents/3/KIOSK_ACT_2030.pdf">Download PDF</a></body></html>'
    regs_page = '<html><body><a href="https://elsewhere.example/x.pdf">Download</a></body></html>'
    site = Site(
        {
            listing: page,
            "https://pdpc.go.tz/the-personal-data-protection-act-2022/": act_page,
            "https://pdpc.go.tz/publications/kiosk-regulations-2030/": regs_page,
        }
    )
    found = read("pdpc", site)
    (item,) = found.items.values()
    assert item["url"] == "https://pdpc.go.tz/documents/3/KIOSK_ACT_2030.pdf" and item["type"] == "act"
    assert item["record_url"] == "https://pdpc.go.tz/the-personal-data-protection-act-2022/"
    assert [w["reason"] for w in found.without_file] == ["the law's page links no PDF"]
    assert found.notes == ["1 injected search links (SQL text) dropped unread"]
    assert not any("/search/" in u for u in site.asked)


def test_fcc_s_feed_gives_titles_long_titles_and_sizes():
    feed = tz.SOURCES["fcc"]["url"]
    entry = {
        "title": {"en": "THE KIOSK COMPETITION ACT", "sw": "SHERIA YA USHINDANI WA VIBANDA"},
        "description": {"en": "An Act to promote competition among kiosks."},
        "attachment": {
            "originalname": "Kiosk Act.pdf",
            "size": 991000,
            "url": "https://www.fcc.go.tz/attachments/attachment-1-2Kiosk Act.pdf",
        },
        "status": "Published",
        "published": True,
        "frameworkId": "abc",
        "datePublished": "2030-04-23T12:52:31Z",
    }
    unnamed = {
        **entry,
        "title": {"en": "The Written Kiosk Laws, 2005"},
        "attachment": {
            **entry["attachment"],
            "originalname": "Kiosk Laws Act, 2005.pdf",
            "url": "https://www.fcc.go.tz/attachments/attachment-3-4",
        },
    }
    found = read("fcc", Site({feed: {"frameworks": [entry, unnamed, {**entry, "status": "draft"}]}}))
    got = by_title(found)
    act = got["THE KIOSK COMPETITION ACT"]
    assert act["url"] == "https://www.fcc.go.tz/attachments/attachment-1-2Kiosk%20Act.pdf"
    assert (act["listed"]["size_bytes"], act["listed"]["long_title"], act["listed"]["title_sw"]) == (
        991000,
        "An Act to promote competition among kiosks.",
        "SHERIA YA USHINDANI WA VIBANDA",
    )
    assert got["The Written Kiosk Laws, 2005"]["type"] == "act"  # its file's name says Act
    assert [x["reason"] for x in found.rejected] == ["not published"]


# --- held sources, wiring and the engine ---------------------------------------------------------


def test_held_sources_are_never_read():
    held = [s for s, m in tz.SOURCES.items() if m.get("held")]
    assert set(held) == {
        "osg-judgments",
        "osg-bills",
        "judiciary-emaktaba",
        "parliament-polis",
        "mining-commission",
        "ocpd-online-laws",
    }
    for source_id in held:
        assert not tz.SOURCES[source_id]["fetch"] and tz.SOURCES[source_id]["wave"] is None
        with pytest.raises(engine.SourceStopped, match="is held"):
            read(source_id, Site({}))


def test_the_country_is_wired_to_every_source_and_enabled_to_read_and_prepare():
    assert set(tz.COUNTRY.readers) == set(tz.SOURCES) and tz.COUNTRY.code == "tz"
    for source_id, source in tz.SOURCES.items():
        assert source["robots"] and source["terms"], source_id
        assert source["cadence"] in ("weekly", "monthly") and set(source["kinds"]) <= set(tz.TYPES), source_id
        if source_id == "fiu":  # wave 3 (owner, 2026-12-10): kept titles fetched, the rest left out
            assert source["wave"] == 3 and source["fetch"] is True
        elif not source.get("held"):
            assert source["wave"] in (1, 2) and source["fetch"], source_id
    assert "tanzlii" not in json.dumps(list(tz.SOURCES)).lower()  # not official; its robots.txt refuses us
    # 2026-12-10, "Approve all six": read for its kept banking files only (the work list holds no others);
    # 2026-12-12: those files prepared for review, and only those (ingestion.countries.one_file).
    assert registry.COUNTRIES["tz"] == frozenset({"catalogue", "fetch", "survey", "read", "prepare"})
    from ingestion.countries import one_file

    assert one_file.COLLECTIONS["tz"].sources == frozenset({"bot", "fiu"})


def test_a_catalogue_run_is_kept_and_read_again_without_the_site(tmp_path):
    country = replace(tz.COUNTRY, staging=tmp_path)
    feed = tz.SOURCES["fcc"]["url"]
    entry = {
        "title": {"en": "THE KIOSK COMPETITION ACT"},
        "attachment": {
            "originalname": "Kiosk Act.pdf",
            "size": 10,
            "url": "https://www.fcc.go.tz/attachments/attachment-1-2",
        },
        "status": "published",
    }
    robots = {
        "www.fcc.go.tz": {"rules": [], "crawl_delay": None, "disallow_all": False, "note": "robots.txt read"}
    }
    first = engine.catalogue(
        country, "fcc", client=Site({feed: {"frameworks": [entry]}}, robots=robots), log=lambda m: None
    )
    assert first["outcome"] == "ok" and first["items"] == 1 and first["stated_bytes"] == 10
    again = engine.reparse(country, "fcc", log=lambda m: None)
    assert again["items"] == 1 and again["outcome"].startswith("ok (read again")
    kept = json.loads((tmp_path / "catalogue" / "fcc.json").read_text())
    assert kept["source"] == "fcc" and len(kept["items"]) == 1


def test_the_bank_s_english_lists_are_read_and_its_frameworks_page_keeps_only_its_rules():
    """Owner, 2026-12-08: the English lists name files the Swahili ones do not (the Fintech Regulatory
    Sandbox Regulations 2024 among them); the frameworks page mixes rules with policy frameworks, project
    plans and teaching guides, which are left out by title."""
    pages = {
        p["url"]: "<html><body><table></table></body></html>" for p in tz.SOURCES["bot"]["pages"].values()
    }
    pages["https://www.bot.go.tz/Publications/Filter/38?lang=en"] = """<html><body><table><tr><td>
    <a href="/Publications/Acts, Regulations, Circulars, Guidelines/Regulations/en/1.pdf">FINTECH REGULATORY SANDBOX REGULATIONS 2030</a>
    </td></tr></table></body></html>"""
    pages["https://www.bot.go.tz/DFDI/Frameworks?lang=en"] = """<html><body><table>
    <tr><td><a href="/Publications/Acts, Regulations, Circulars, Guidelines/Guidelines/en/2.pdf">Guidelines on Fees and Charges for Kiosks 2030</a></td></tr>
    <tr><td><a href="/Publications/Acts, Regulations, Circulars, Guidelines/Guidelines/en/3.pdf">Guidelines for Handling Financial Consumer Complaints, 2030</a></td></tr>
    <tr><td><a href="/Publications/Acts, Regulations, Circulars, Guidelines/Framework/en/4.pdf">NATIONAL FINANCIAL INCLUSION FRAMEWORK (2030-2035)</a></td></tr>
    <tr><td><a href="/Publications/Acts, Regulations, Circulars, Guidelines/Guidelines/en/5.pdf">GUIDE FOR FINANCIAL EDUCATORS (2030)</a></td></tr>
    </table></body></html>"""
    found = read("bot", Site(pages))
    got = by_title(found)
    assert set(got) == {
        "FINTECH REGULATORY SANDBOX REGULATIONS 2030",
        "Guidelines on Fees and Charges for Kiosks 2030",
        "Guidelines for Handling Financial Consumer Complaints, 2030",
    }
    assert got["FINTECH REGULATORY SANDBOX REGULATIONS 2030"]["type"] == "regulation"
    assert sorted(x["title"] for x in found.rejected) == [
        "GUIDE FOR FINANCIAL EDUCATORS (2030)",
        "NATIONAL FINANCIAL INCLUSION FRAMEWORK (2030-2035)",
    ]


def test_fiu_reads_each_page_s_own_list_leaves_out_the_repeated_panel_and_notes_zanzibar_laws():
    """Owner, 2026-12-10: the FIU's pages each carry the same side panel of all its folders (MoUs,
    conventions, reports), which is left out; Zanzibar's AMLPOCA and its regulations are noted only."""
    panel = """<div class="documents-area"><ul class="document-group" id="child8283"><li>
    <a href="https://www.fiu.go.tz/uploads/documents/en-9-MoU Kiosk.pdf"><div>08 Feb, 2030</div>
    <div class="heading-text">MoU FIU TZ & FIU Kiosk</div></a></li></ul></div>"""

    def page(*rows):
        items = "".join(
            f'<li class="list-group-item"><a href="https://www.fiu.go.tz/uploads/documents/{f}">'
            f'<div class="font-12">{d}</div><div class="heading-text">{t}</div></a></li>'
            for f, t, d in rows
        )
        return f'<html><body><div class="row"><ul class="list-group mt-3">{items}</ul></div>{panel}</body></html>'

    pages = {p["url"]: page() for p in tz.SOURCES["fiu"]["pages"].values()}
    pages["https://www.fiu.go.tz/publications/amla-and-amlpoca-act"] = page(
        ("en-1-The Kiosk Laundering Act.pdf", "The Kiosk Laundering Act, Cap. 999 RE 2030", "05 Aug, 2030"),
        (
            "en-2-AMLPOCA 2029.pdf",
            "Anti-Money Laundering and Proceeds of Crime Act, No.10 of 2029",
            "20 Jan, 2030",
        ),
    )
    pages["https://www.fiu.go.tz/publications/aml-cft-cpf-regulations"] = page(
        (
            "en-3-Kiosk Regulations, June 2030 (GN 397).pdf",
            "Kiosk Regulations, June 2030 (GN 397)",
            "03 Jun, 2030",
        ),
        (
            "en-4-Znz-Kiosk-Act-No-12-2030.pdf",
            "Miscellaneous Amendment - Act - No - 12 - 2030",
            "25 Oct, 2030",
        ),
    )
    pages["https://www.fiu.go.tz/publications/compliance-guidelines-notes"] = page(
        ("en-5-Kiosk Guideline 2030.pdf", "Kiosk Risk Assessment Guideline 2030", "28 Sep, 2030"),
        ("en-6-Kiosk Report Format.pdf", "Kiosk Risk Assessment Report Format 2030", "28 Sep, 2030"),
    )
    found = read("fiu", Site(pages))
    got = by_title(found)
    assert {t: (i["type"], i["listed"]["date_posted"]) for t, i in got.items()} == {
        "The Kiosk Laundering Act, Cap. 999 RE 2030": ("act", "2030-08-05"),
        "Kiosk Regulations, June 2030 (GN 397)": ("regulation", "2030-06-03"),
        "Kiosk Risk Assessment Guideline 2030": ("guideline", "2030-09-28"),
    }
    assert got["Kiosk Regulations, June 2030 (GN 397)"]["listed"]["number"] == "GN No. 397 of 2030"
    assert sorted(w["title"] for w in found.without_file) == [
        "Anti-Money Laundering and Proceeds of Crime Act, No.10 of 2029",
        "Miscellaneous Amendment - Act - No - 12 - 2030",  # Zanzibar's by its file name
    ]
    assert {w["reason"] for w in found.without_file} == {r.ZANZIBAR_LAW}
    assert [x["title"] for x in found.rejected] == ["Kiosk Risk Assessment Report Format 2030"]
    assert not any("MoU" in i["url"] for i in found.items.values())  # the repeated panel is left out
