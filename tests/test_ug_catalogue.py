"""The Ugandan catalogue (ingestion.countries.ug): each wave 1 source's listing read into ledger items from
small invented answers (titles, ids and addresses are made up; no real document text): paging, what is
rejected and why, files refused under robots-disallowed paths and never requested, texts behind a
subscription recorded without a file, kinds and numbers from titles, a host that cannot be reached
stopping its source, and a run read again from its kept answers."""

import json
from dataclasses import replace

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite
from ingestion.countries import ug
from ingestion.countries.ug import readers as r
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
    found = engine.Found(source_id, ug.TYPES)
    ug.READERS[source_id](site, found, {}, log=lambda m: None)
    return found


def by_title(found) -> dict:
    return {i["listed"]["title"]: i for i in found.items.values()}


# --- kinds and numbers from titles -----------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("The Imaginary Levy Act, 2026 (Act No. 8 of 2026)", ("act", "Act No. 8 of 2026", "8", 2026)),
        (
            "Kiosk Regulations, S.I. No. 12 of 2024",
            ("statutory_instrument", "S.I. No. 12 of 2024", "12", 2024),
        ),
        (
            "Kiosk (Fees) Regulations (SI No. 55 of 2012)",
            ("statutory_instrument", "S.I. No. 55 of 2012", "55", 2012),
        ),
        (
            "Kiosk (Amendment) Regulations, S.I N0 73 of 2025",
            ("statutory_instrument", "S.I. No. 73 of 2025", "73", 2025),
        ),
        (
            "Kiosk-Rules-S.I.-No.-22-of-2024-1.pdf",
            ("statutory_instrument", "S.I. No. 22 of 2024", "22", 2024),
        ),
        (
            "Kiosk (Capital) Instrument No. 43 of 2010",
            ("statutory_instrument", "Instrument No. 43 of 2010", "43", 2010),
        ),
        ("Imaginary Stalls Act, No. 5 of 2019", ("act", "Act No. 5 of 2019", "5", 2019)),
        ("Imaginary Stalls Act, 8/2003", ("act", "Act No. 8 of 2003", "8", 2003)),
        ("Act No.14 of 2006 Imaginary Receipts Act", ("act", "Act No. 14 of 2006", "14", 2006)),
        ("Imaginary Rights Act Cap. 222", ("act", "Cap. 222", "222", None)),
        ("Imaginary-Exchange-Act-cap-167", ("act", "Cap. 167", "167", None)),
        ("Imaginary Kiosk Act, 2019", (None, None, None, None)),  # a year, not a number
        (
            "The Kiosk (Licensing) Regulations, SI 84 – 1",
            (None, None, None, None),
        ),  # Cap. 84's first, not an S.I.
    ],
)
def test_numbers_are_printed_in_one_form_with_their_digits_and_year(text, expected):
    assert r.instrument_number(text) == expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("The Kiosk Regulations (SI No. 9 of 2030)", ("statutory_instrument", "S.I. No. 9 of 2030", None)),
        ("Kiosk (Amendment) Rules, 2030", ("rules", None, None)),
        ("Kiosk (Rules and Methods for Stalls) Regulations, 2030", ("regulation", None, None)),
        ("Kiosk (Amendment of Schedule) Instrument, 2030", ("statutory_instrument", None, None)),
        (
            "Guidelines on Kiosks under the Imaginary Act No. 3 of 2030",
            ("guideline", None, "Act No. 3 of 2030"),
        ),
        ("Regulatory Notice on Compliance with Kiosk Regulations", ("regulatory_notice", None, None)),
        ("Revision of the Kiosk Reserve - 15 May Circular", ("circular", None, None)),
        ("The Constitution (Amendment) Act, 2030", ("constitutional_amendment", None, None)),
        ("Kiosk (Adjournments) (Practice) Directions, 2030", ("practice_direction", None, None)),
        ("Framework for Kiosk Sharing 2030", ("guideline", None, None)),
        ("Imaginary Kiosk Bill, 2030", ("bill", None, None)),
    ],
)
def test_kinds_come_from_the_head_of_the_title(title, expected):
    assert r.classify(title) == expected


@pytest.mark.parametrize(
    "title, why",
    [
        ("Draft Kiosk Guidelines 2030 - Public Exposure", "a draft or consultation paper, not a law as made"),
        ("Annual Kiosk Industry Report 2030", "a report, form, list, advert or other publication, not a law"),
        ("Graduate Trainee Job Advert", "a report, form, list, advert or other publication, not a law"),
        (
            "Instruction Notes for the Compilation of the Kiosk Return",
            "a report, form, list, advert or other publication, not a law",
        ),
        (
            "Imaginary Trader Versus Kiosk Authority",
            "a decision in a case, not a law (decisions wait for a privacy policy)",
        ),
        ("Imaginary Kiosk Bill, 2030", "a bill, not a law"),
        ("Kiosk Stall Holders", "the title names no kind of law"),
        ("Standard Kiosk Holdings Limited", "the title names no kind of law"),
        (
            "Implications of the Amendment to the Kiosk Act, Cap 901",
            "a commentary on a law or a form, not a law",
        ),
        ("Form 11 - Complaint Concerning the Kiosk Act", "a commentary on a law or a form, not a law"),
    ],
)
def test_what_is_not_a_law_is_rejected_with_its_reason(title, why):
    assert r.regulator_kind(title)[3] == why


def test_a_made_law_is_kept_though_its_title_names_returns_or_fees():
    assert r.regulator_kind("Kiosk (Returns and Fees) Regulations, 2030")[:2] == ("regulation", None)
    assert r.title_year("Kiosk Regulations, 2023 (S.I. No. 5 of 2024)") == 2023
    assert r.title_year("Kiosk Regulations (S.I. No. 5 of 2024)") == 2024


def test_every_kind_the_catalogue_gives_maps_to_a_record_type():
    assert [k for k in ug.TYPES if kinds.record_kind("ug", k) is None] == []


# --- Parliament's Acts year pages ------------------------------------------------------------------

ACTS_INDEX = """<html><body><div class="view">
<a href="/acts/acts-2030">ACTS 2030</a> <a href="/acts/acts-2029">Acts 2029</a>
<a href="/user/login">Log in</a></div></body></html>"""
ACTS_INDEX_2 = '<html><body><a href="/acts/acts-2001">Acts 2001</a></body></html>'
CMIS_A = "https://cmis.parliament.go.ug/cmis/views/11111111-2222-3333-4444-555555555555%253B1.0"
CMIS_B = "https://cmis.parliament.go.ug/cmis/views/66666666-7777-8888-9999-000000000000%253B1.0"
CMIS_C = "https://cmis.parliament.go.ug/cmis/views/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee%253B1.0"
YEAR_2030 = f"""<html><body><table>
<tr><td><a href="{CMIS_A}">Imaginary Kiosk Act, 2030.pdf</a> (PDF, 155 KB)</td></tr>
<tr><td><a href="{CMIS_B}">Constitution (Amendment) Act, 2030.pdf</a> (PDF, 1 MB)</td></tr>
<tr><td><a href="{CMIS_C}">Report on Kiosks.pdf</a> (PDF, 2 MB)</td></tr>
</table></body></html>"""
YEAR_2029 = f'<html><body><ul><li><a href="{CMIS_A}">Imaginary Kiosk Act, 2030.pdf</a> (PDF, 155 KB)</li></ul></body></html>'


def test_parliament_s_year_pages_give_acts_with_their_printed_sizes():
    site = Site(
        {
            f"{r.PARLIAMENT}/acts": ACTS_INDEX,
            f"{r.PARLIAMENT}/acts?page=1": ACTS_INDEX_2,
            f"{r.PARLIAMENT}/acts/acts-2030": YEAR_2030,
            f"{r.PARLIAMENT}/acts/acts-2029": YEAR_2029,
            f"{r.PARLIAMENT}/acts/acts-2001": "<html><body>Nothing yet</body></html>",
        }
    )
    found = read("parliament-acts", site)
    items = by_title(found)
    act = items["Imaginary Kiosk Act, 2030"]
    assert (
        act["type"] == "act" and act["listed"]["size_as_listed"] == "155 KB" and act["listed"]["year"] == 2030
    )
    assert act.get("also_listed_as")  # listed again on the 2029 page, kept beside the first
    assert items["Constitution (Amendment) Act, 2030"]["type"] == "constitutional_amendment"
    assert [x["reason"] for x in found.rejected] == ["not an Act by its name (no kind named)"]
    assert any("Acts 2001" in n for n in found.notes)
    assert not any("cmis" in u for u in site.asked)  # files are never requested


def test_a_host_whose_certificate_chain_fails_stops_its_source_with_the_reason():
    note = (
        "robots.txt unreachable (https://www.parliament.go.ug/robots.txt: ConnectError: [SSL: "
        "CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate): host left alone"
    )

    class Unverified(Site):
        def get(self, url, **kw):
            raise polite.Disallowed("robots.txt of www.parliament.go.ug disallows /acts")

    site = Unverified({}, robots={"www.parliament.go.ug": polite.Robots(disallow_all=True, note=note)})
    with pytest.raises(
        engine.SourceStopped, match="could not be reached: robots.txt unreachable.*CERTIFICATE"
    ):
        read("parliament-acts", site)


def test_a_real_robots_refusal_of_a_listing_page_is_not_disguised():
    class Refusing(Site):
        def get(self, url, **kw):
            raise polite.Disallowed("robots.txt of www.parliament.go.ug disallows /acts")

    site = Refusing(
        {}, robots={"www.parliament.go.ug": polite.Robots(rules=[(False, "/acts")], note="robots.txt read")}
    )
    with pytest.raises(polite.Disallowed):
        read("parliament-acts", site)


# --- the Bill Tracker ------------------------------------------------------------------------------

TRACKER_HOME = """<html><body><table class="table">
<thead><tr><th>#</th><th>Bill No</th><th>Title</th><th>Bill Type</th><th>Date Tabled</th><th>Committee</th>
<th>Status</th><th>Sponsor</th></tr></thead><tbody>
<tr><td>1</td><td>9/2030</td><td><a href="user_bill_stage.php?billid=901">The Imaginary Kiosk Bill, 2030</a></td>
<td>Government</td><td>15/04/2030</td><td>Committee on Kiosks</td><td>Bill Assented to by President</td>
<td>Minister of Kiosks</td></tr>
<tr><td>2</td><td>3/2030</td><td><a href="user_bill_stage.php?billid=902">The Stalls Bill, 2030</a></td>
<td>Government</td><td>01/02/2030</td><td>Committee on Kiosks</td><td>Third Reading</td><td>Minister</td></tr>
<tr><td>3</td><td>4/2019</td><td><a href="user_bill_stage.php?billid=903">The Old Kiosk Bill, 2019</a></td>
<td>Government</td><td>01/02/2019</td><td>Committee on Kiosks</td><td>Bill Assented to by President</td><td>Minister</td></tr>
<tr><td>4</td><td>5/2030</td><td><a href="user_bill_stage.php?billid=904">The Lanes Bill, 2030</a></td>
<td>Private Member</td><td>02/03/2030</td><td>Committee on Lanes</td><td>Bill Assented to by President</td><td>Hon. Member</td></tr>
</tbody></table></body></html>"""
RECORD_901 = """<html><body><h5>Object of the Bill</h5><p>The object of this Bill is to regulate kiosks.</p>
<div class="row timeline-right" id="first-reading"><div class="timeline-icon"><p><strong>15/04/2030</strong></p></div>
<h3>First Reading/Committee</h3><p>About the first reading.</p></div>
<div class="row timeline-left" id="waiting-assent"><div class="timeline-icon"><p><strong>05/05/2030</strong></p></div>
<h3>Presentation/Waiting Assent</h3></div>
<div class="row timeline-right" id="assented"><div class="timeline-icon"><p><strong></strong></p></div><h3>Assented</h3></div>
<div><a href="uploads/0099The_Imaginary_Kiosk_Bill,2030.pdf">The Imaginary Kiosk Bill, 2030</a></div>
<table><tr><td><a href="attachments/Report of the Committee on the Imaginary Kiosk Bill,2030.pdf">Report.pdf</a></td></tr>
<tr><td><a href="attachments/CFI for The Imaginary Kiosk Bill,2030.pdf">CFI.pdf</a></td></tr>
<tr><td><a href="attachments/The Imaginary Kiosk Act, 2030.pdf">The Imaginary Kiosk Act, 2030.pdf</a></td></tr></table>
</body></html>"""
RECORD_904 = '<html><body><h5>Object of the Bill</h5><p>To regulate lanes.</p><a href="uploads/Lanes_Bill.pdf">Bill</a></body></html>'


def test_the_bill_tracker_opens_recent_assented_bills_and_keeps_only_their_act_files():
    base = "https://bills.parliament.ug/"
    site = Site(
        {
            base: TRACKER_HOME,
            f"{base}user_bill_stage.php?billid=901": RECORD_901,
            f"{base}user_bill_stage.php?billid=904": RECORD_904,
        }
    )
    found = read("bill-tracker", site)
    assert list(found.items) == [
        "https://bills.parliament.ug/attachments/The%20Imaginary%20Kiosk%20Act,%202030.pdf"
    ]
    act = next(iter(found.items.values()))
    assert act["type"] == "act" and act["listed"]["bill_number"] == "9/2030" and act["listed"]["year"] == 2030
    assert act["listed"]["object"] == "The object of this Bill is to regulate kiosks."
    assert {"date": "2030-05-05", "stage": "Presentation/Waiting Assent"} in act["listed"]["stages"]
    assert act["record_url"].endswith("billid=901")
    assert [w["reason"] for w in found.without_file] == ["the record attaches no Act file"]
    assert f"{base}user_bill_stage.php?billid=902" not in site.asked  # not assented
    assert f"{base}user_bill_stage.php?billid=903" not in site.asked  # its Act is on the year pages
    assert found.cursor["left_out"] == {"not assented": 1, "tabled before": 1}


# --- ULRC: the Constitution and the revised edition's metadata -------------------------------------

S3 = "https://ulrc-publications.s3.amazonaws.com"
CONSTITUTIONS = {
    "data": [
        {
            "id": 1,
            "attributes": {
                "constitutionType": "English",
                "publications": {
                    "data": [
                        {
                            "id": 7,
                            "attributes": {
                                "entryDate": "1995-10-08",
                                "publicationName": "ENGLISH Constitution",
                                "publicationFileURL": f"{S3}/IMAGINED+CONSTITUTION.pdf",
                                "publicationDescription": "An updated text. Amended by Act 1 of 2001; and Act 2 of 2002.",
                                "publlicationAccess": "Free",
                            },
                        }
                    ]
                },
            },
        },
        {
            "id": 2,
            "attributes": {
                "constitutionType": "English",
                "constName": "English Constitution",
                "constFileURL": f"{S3}/IMAGINED+CONSTITUTION.pdf",
                "accessType": "For Subscription",
                "publications": {"data": []},
            },
        },
        {
            "id": 3,
            "attributes": {
                "constitutionType": "Translated",
                "constName": "IMAGINARIAN",
                "constFileURL": f"{S3}/IMAGINARIAN.pdf",
                "accessType": "Free",
                "commencement": "2020-09-30",
            },
        },
    ],
    "meta": {"pagination": {"start": 0, "limit": 100, "total": 3}},
}


def test_the_free_constitution_is_kept_and_translations_recorded_without_files():
    found = read("ulrc-constitution", Site({r.CONSTITUTIONS: CONSTITUTIONS}))
    assert list(found.items) == [f"{S3}/IMAGINED+CONSTITUTION.pdf"]
    item = found.items[f"{S3}/IMAGINED+CONSTITUTION.pdf"]
    assert item["type"] == "constitution" and item["listed"]["amended_by"] == [
        "Act 1 of 2001",
        "Act 2 of 2002",
    ]
    assert item["listed"]["access_note"].startswith("listed both as Free and as For Subscription")
    [translation] = found.without_file
    assert translation["reason"] == r.TRANSLATION and translation["language"] == "IMAGINARIAN"


def revised_page(page, pages, total, entries):
    return {
        "data": entries,
        "meta": {"pagination": {"page": page, "pageSize": 100, "pageCount": pages, "total": total}},
    }


def revised(id_, name, cap, law_type="Principal"):
    return {
        "id": id_,
        "attributes": {
            "lawType": law_type,
            "actName": name,
            "cap": cap,
            "actDescription": "An Act to provide for imaginary kiosks.",
            "actURL": f"{S3}/{name.replace(' ', '%20')}.pdf",
            "actTitle": "Kiosks",
            "actTitleNumber": "IX",
            "Commencement": "2030-01-02",
            "accessType": "For Subscription",
        },
    }


def test_the_revised_edition_is_paged_and_recorded_without_files_behind_its_subscription():
    pages = {
        r.REVISED.format(page=1): revised_page(
            1, 2, 4, [revised(1, "Imaginary Kiosk Act", "901"), revised(2, "Topical Titles", None)]
        ),
        r.REVISED.format(page=2): revised_page(
            2,
            2,
            4,
            [
                revised(3, "Compendium of Kiosk Laws", "https://img.example/x.png", "Consolidated"),
                revised(4, "Lanes Act", "77A"),
            ],
        ),
    }
    site = Site(pages)
    found = read("ulrc-revised-edition", site)
    assert not found.items and found.complete
    assert {w["reason"] for w in found.without_file} == {"behind a subscription"}
    kiosk = next(w for w in found.without_file if w["title"] == "Imaginary Kiosk Act")
    assert (
        kiosk["number"] == "Cap. 901" and kiosk["long_title"].startswith("An Act") and kiosk["type"] == "act"
    )
    assert "actURL" not in json.dumps(found.without_file) and S3 not in json.dumps(found.without_file)
    assert next(w for w in found.without_file if w["title"].startswith("Compendium"))["type"] == "compilation"
    assert next(w for w in found.without_file if w["title"] == "Lanes Act")["cap"] == "77A"
    assert [x["reason"] for x in found.rejected] == ["front matter of the revised edition, not a law"]
    assert all(u.startswith(r.ULRC_API) for u in site.asked)  # no file address is ever requested


# --- the Judiciary ---------------------------------------------------------------------------------

J = r.JUDICIARY
JUDICIARY_INDEX = """<html><body>
<a href="/data/dpublications/14/Releases_publications.html">Statutory Instruments, Practice Directions and Rules (3)</a>
<a href="/data/dpublications/5/Releases_publications.html">Judgements and Rulings (25)</a>
<a href="/data/dpublications/29/Releases_publications.html">Circulars (1)</a></body></html>"""
RULES_1 = """<html><body>
<a href="/files/downloads/The Imaginary (Mediation) Rules, 2030.pdf">The Imaginary (Mediation) Rules, 2030</a>
<a href="/files/downloads/Kiosk (Practice) Directions, 2030.pdf">Kiosk (Practice) Directions, 2030</a>
<a href="/data/dpublications/14/page=2">2</a></body></html>"""
RULES_2 = """<html><body>
<a href="/files/publications/Kiosk Rules SI No. 10 of 2030.pdf">Kiosk Rules S.I. No. 10 of 2030</a>
<a href="/data/dpublications/14/Releases_publications.html">1</a></body></html>"""
CIRCULARS = '<html><body><a href="/files/downloads/Circular on Kiosk Hours.pdf">Circular on Kiosk Hours</a></body></html>'


def test_the_judiciary_s_rules_and_circulars_are_paged_and_judgments_left_out():
    site = Site(
        {
            r.JUDICIARY_INDEX: JUDICIARY_INDEX,
            f"{J}/data/dpublications/14/Releases_publications.html": RULES_1,
            f"{J}/data/dpublications/14/page=2": RULES_2,
            f"{J}/data/dpublications/29/Releases_publications.html": CIRCULARS,
        }
    )
    found = read("judiciary", site)
    kinds_ = {i["listed"]["title"]: (i["type"], i["listed"].get("number")) for i in found.items.values()}
    assert kinds_ == {
        "The Imaginary (Mediation) Rules, 2030": ("rules", None),
        "Kiosk (Practice) Directions, 2030": ("practice_direction", None),
        "Kiosk Rules S.I. No. 10 of 2030": ("rules", "S.I. No. 10 of 2030"),
        "Circular on Kiosk Hours": ("circular", None),
    }
    assert not any("/dpublications/5/" in u for u in site.asked)
    assert found.cursor["categories"]["rules"]["pages"] == 2


# --- Bank of Uganda --------------------------------------------------------------------------------


def bou_entry(title, url, size=120.5, name=None, **more):
    return {
        "title": title,
        "file": {"name": name or url.rsplit("/", 1)[-1], "url": url, "size": size, "ext": url[-5:]},
        **more,
    }


BOU_FEED = {
    "data": {
        "actsAndRegulations": {
            "category": [
                {
                    "category": "Acts",
                    "items": [
                        bou_entry("Kiosk-Act-cap-901", "/uploads/Kiosk_Act_cap_901_ab12.pdf", year="2030")
                    ],
                },
                {
                    "category": "Regulations",
                    "items": [
                        bou_entry(
                            "FI_Kiosk",
                            "/uploads/FI_Kiosk_Regulatns2030_cd34.pdf",
                            name="FI_Kiosk_Regulatns2030.pdf",
                        ),
                        bou_entry(
                            "Kiosk Capital Instrument", "/uploads/Kiosk_Instrument_No_4_of_2030_ef56.pdf"
                        ),
                        bou_entry("Intervention_policy", "/uploads/intervention_policy_12.pdf"),
                    ],
                },
            ]
        },
        "supervisoryCirculars": {
            "year": [
                {
                    "year": "2030",
                    "items": [
                        bou_entry(
                            "Revision of the Kiosk Reserve",
                            "/uploads/Kiosk_Reserve_Regulations_2015_aa.pdf",
                            month="Sep",
                        ),
                        bou_entry("Kiosk Funding Plans", "/uploads/Kiosk_Funding_Plans_bb.xlsx"),
                        bou_entry("Kiosk Data Collection Template", "/uploads/Kiosk_Template_cc.docx"),
                    ],
                }
            ]
        },
    }
}


def test_the_bank_s_feed_gives_acts_regulations_and_circulars_and_leaves_out_spreadsheets_and_forms():
    found = read("bou", Site({r.BOU_FEED: BOU_FEED}))
    got = {i["url"].rsplit("/", 1)[-1]: (i["type"], i["listed"].get("number")) for i in found.items.values()}
    assert got == {
        "Kiosk_Act_cap_901_ab12.pdf": ("act", "Cap. 901"),
        "FI_Kiosk_Regulatns2030_cd34.pdf": ("regulation", None),
        "Kiosk_Instrument_No_4_of_2030_ef56.pdf": ("statutory_instrument", "Instrument No. 4 of 2030"),
        "Kiosk_Reserve_Regulations_2015_aa.pdf": ("circular", None),  # its file names the law it is about
    }
    act = found.items["https://bou.or.ug/uploads/Kiosk_Act_cap_901_ab12.pdf"]
    assert act["listed"]["size_bytes"] == 123392 and act["listed"]["category"] == "Acts"
    assert sorted(x["reason"] for x in found.rejected) == [
        "a .xlsx file, not a document",
        "a report, form, list, advert or other publication, not a law",  # the template (a Word file)
        "a report, form, list, advert or other publication, not a law",  # the policy
    ]


# --- the Capital Markets Authority -----------------------------------------------------------------

CMA_DL = f"{r.CMA}/wp-content/plugins/download-attachments/includes/download.php?id="
CMA_REGULATIONS = f"""<html><body><table class="da-attachments-table"><tbody>
<tr class="pdf"><td class="attachment-title"><a class="attachment-link" href="{CMA_DL}AbC_1,," title="The Kiosk (Licensing) Regulations, 2030">The Kiosk (Licensing) Regulations, 2030</a></td><td class="attachment-size">334 KB</td></tr>
<tr class="pdf"><td class="attachment-title"><a class="attachment-link" href="{CMA_DL}DeF_2,," title="The Kiosk (Takeovers) Regulations (SI No. 55 of 2012)">The Kiosk (Takeovers) Regulations (SI No. 55 of 2012)</a></td><td class="attachment-size">1 MB</td></tr>
</tbody></table></body></html>"""


def media(id_, title, name, size=1000, post=1):
    return {
        "id": id_,
        "date": "2030-01-02T00:00:00",
        "title": {"rendered": title},
        "source_url": f"{r.CMA}/wp-content/uploads/2030/01/{name}",
        "media_details": {"filesize": size},
        "post": post,
    }


def cma_media_url(page):
    return f"{r.CMA}/wp-json/wp/v2/media?mime_type=application/pdf&per_page=100&page={page}&_fields={r.CMA_MEDIA_FIELDS}"


def test_cma_pages_its_media_feed_joins_the_regulations_page_and_keeps_only_laws():
    headers = {"x-wp-totalpages": "2", "x-wp-total": "5"}
    site = Site(
        {
            cma_media_url(1): (
                200,
                headers,
                [
                    media(
                        1,
                        "The Kiosk (Licensing) Regulations, 2030",
                        "Kiosk-Licensing-Regulations-2030.pdf",
                        342000,
                    ),
                    media(2, "Graduate Trainee Job Advert", "GT-Advert.pdf"),
                    media(
                        3,
                        "REGULATORY NOTICE No. 4 OF 2030 &#8211; Kiosk Trustees",
                        "REGULATORY-NOTICE-No.-4-OF-2030.pdf",
                    ),
                ],
            ),
            cma_media_url(2): (
                200,
                headers,
                [
                    media(4, "Draft Kiosk Bond Guidelines 2030-Public Exposure", "Draft-Kiosk.pdf"),
                    media(5, "The Kiosk Authority Act, Cap. 901", "The-Kiosk-Authority-Act-Cap.-901.pdf"),
                ],
            ),
            r.CMA_PAGE: CMA_REGULATIONS,
        }
    )
    found = read("cma", site)
    items = by_title(found)
    licensing = items["The Kiosk (Licensing) Regulations, 2030"]
    assert licensing["url"] == f"{CMA_DL}AbC_1,," and licensing["listed"]["size_bytes"] == 342000
    assert licensing["alternate_urls"] == [
        f"{r.CMA}/wp-content/uploads/2030/01/Kiosk-Licensing-Regulations-2030.pdf"
    ]
    assert items["The Kiosk (Takeovers) Regulations (SI No. 55 of 2012)"]["type"] == "statutory_instrument"
    assert items["REGULATORY NOTICE No. 4 OF 2030 – Kiosk Trustees"]["type"] == "regulatory_notice"
    assert items["The Kiosk Authority Act, Cap. 901"]["listed"]["number"] == "Cap. 901"
    assert sorted(x["reason"] for x in found.rejected) == [
        "a draft or consultation paper, not a law as made",
        "a report, form, list, advert or other publication, not a law",
    ]
    assert len(found.items) == 4


# --- regulators' pages of linked files -------------------------------------------------------------

NEMA_LAWS = """<html><body><main>
<a href="https://nema.go.ug/sites/all/themes/nema/docs/Imaginary%20Act,%20No.%205%20of%202030.pdf">Imaginary Environment Act, Cap 901</a>
<a href="http://nema.go.ug/sites/default/files/kiosk_act.pdf">Kiosk Act, 2030</a>
<a href="https://www.nema.go.ug/en/wp-content/uploads/2030/02/LIST-OF-LICENSED-KIOSKS.pdf">List of Kiosk Handlers</a>
<a href="https://elsewhere.example/Kiosk-Act.pdf">Kiosk Act copy</a>
</main></body></html>"""
NEMA_REGULATIONS = """<html><body>
<a href="https://nema.go.ug/sites/all/themes/nema/docs/Lane%20Regulations%20S.I.%20No.%203%20of%202019.pdf">Kiosk (Waste) Regulations S.I. No. 49 of 2020</a>
<a href="https://nema.go.ug/sites/all/themes/nema/docs/noise_regulations.pdf">National Kiosk (Noise) Regulations</a>
<a href="https://nema.go.ug/private/hidden_rules.pdf">Kiosk (Hidden) Rules, 2030</a>
</body></html>"""


def test_a_regulator_s_pages_give_kinds_numbers_and_refuse_disallowed_files_without_asking():
    site = Site(
        {
            SOURCES_PAGE: body
            for SOURCES_PAGE, body in (
                (ug.SOURCES["nema"]["pages"]["laws"], NEMA_LAWS),
                (ug.SOURCES["nema"]["pages"]["regulations"], NEMA_REGULATIONS),
            )
        },
        disallowed=["https://nema.go.ug/private/"],
    )
    found = read("nema", site)
    items = {i["url"].rsplit("/", 1)[-1]: i for i in found.items.values()}
    act = items["Imaginary%20Act,%20No.%205%20of%202030.pdf"]
    assert act["listed"]["title"] == "Imaginary Environment Act, Cap 901"  # a Cap. and an Act No. agree
    assert act["listed"]["number"] == "Cap. 901" and act["type"] == "act"
    assert items["kiosk_act.pdf"]["url"].startswith("https://nema.go.ug/")  # http made https
    lane = items["Lane%20Regulations%20S.I.%20No.%203%20of%202019.pdf"]
    assert lane["listed"]["title"] == "Lane Regulations S.I. No. 3 of 2019"  # the link's words named another
    assert lane["listed"]["link_text"] == "Kiosk (Waste) Regulations S.I. No. 49 of 2020"
    assert lane["type"] == "statutory_instrument" and lane["listed"]["number"] == "S.I. No. 3 of 2019"
    assert items["noise_regulations.pdf"]["type"] == "regulation"
    assert items["hidden_rules.pdf"]["refused"].startswith("robots.txt of nema.go.ug disallows")
    reasons = sorted(x["reason"] for x in found.rejected)
    assert reasons == [
        "a report, form, list, advert or other publication, not a law",
        "off the source's hosts (elsewhere.example)",
    ]
    assert all("/docs/" not in u and "/private/" not in u for u in site.asked)


def test_a_page_s_entries_take_its_own_kind_and_a_file_name_when_the_link_says_little():
    pages = ug.SOURCES["ucc"]["pages"]
    site = Site(
        {
            pages[
                "standards and frameworks"
            ]: '<a href="https://www.ucc.co.ug/wp-content/uploads/2030/01/Kiosk-Act-2030.pdf">The Act</a>'
            '<a href="https://www.ucc.co.ug/wp-content/uploads/2030/01/Kiosk-Plan.pdf">Kiosk Implementation Plan</a>',
            pages[
                "regulations 2019"
            ]: '<a href="https://www.ucc.co.ug/wp-content/uploads/2030/01/Kiosk-Content-2019.pdf">Kiosk Content 2019</a>',
        }
    )
    found = read("ucc", site)
    items = by_title(found)
    assert (
        items["Kiosk Act 2030"]["listed"]["title_from"] == "file name"
        and items["Kiosk Act 2030"]["type"] == "act"
    )
    assert items["Kiosk Content 2019"]["type"] == "regulation"  # the Regulations page's own kind
    assert [x["title"] for x in found.rejected] == ["Kiosk Implementation Plan"]


def test_an_empty_set_of_pages_stops_the_source_rather_than_listing_nothing():
    pages = ug.SOURCES["ppda"]["pages"]
    with pytest.raises(engine.SourceStopped, match="the pages changed"):
        read("ppda", Site({url: "<html><body>Maintenance</body></html>" for url in pages.values()}))


# --- the Personal Data Protection Office -----------------------------------------------------------

PDPO_CATEGORIES = {
    "data": [
        {"id": "c1", "name": "Regulatory Information"},
        {"id": "c2", "name": "Decisions of the Office"},
        {"id": "c3", "name": "Circulars & Public Notices"},
        {"id": "c4", "name": "Press Releases"},
    ]
}
PDPO_FEED = {
    "data": {
        "totalRows": 5,
        "totalPages": 1,
        "rows": [
            {
                "id": "r1",
                "title": "Imaginary Kiosk Act No.9 of 2030",
                "categoryId": "c1",
                "type": "PDF",
                "filename": "file_a1.pdf",
            },
            {
                "id": "r2",
                "title": "Form 3 - Kiosk Undertaking",
                "categoryId": "c1",
                "type": "PDF",
                "filename": "file_a2.pdf",
            },
            {
                "id": "r3",
                "title": "Decision on Complaint No. 1/2030: A vs B",
                "categoryId": "c2",
                "type": "PDF",
                "filename": "file_a3.pdf",
            },
            {
                "id": "r4",
                "title": "Circular to All Kiosks",
                "categoryId": "c3",
                "type": "PDF",
                "filename": "file_a4.pdf",
            },
            {
                "id": "r5",
                "title": "How to register (video)",
                "categoryId": "c1",
                "type": "VIDEO",
                "filename": None,
            },
        ],
    }
}


def test_pdpo_s_laws_are_listed_as_wrapped_files_for_the_fetch_to_unwrap_and_decisions_wait():
    """Owner, 2026-12-08: the office serves its files base64-encoded inside JSON; before that day they were
    noted without a file and never stored (the Data Protection and Privacy Regulations 2021 among them)."""
    site = Site({r.PDPO_CATEGORIES: PDPO_CATEGORIES, r.PDPO_FEED.format(page=1): PDPO_FEED})
    found = read("pdpo", site)
    assert not found.without_file
    got = {
        i["listed"]["title"]: (i["type"], i["listed"].get("number"), i["url"]) for i in found.items.values()
    }
    assert got == {
        "Imaginary Kiosk Act No.9 of 2030": ("act", "Act No. 9 of 2030", r.PDPO_STORAGE + "file_a1.pdf"),
        "Circular to All Kiosks": ("circular", None, r.PDPO_STORAGE + "file_a4.pdf"),
    }
    assert all(i["listed"]["wrapped"] == "base64-json" for i in found.items.values())
    reasons = sorted(x["reason"] for x in found.rejected)
    assert any(x.startswith("a decision on a complaint") for x in reasons) and "not a PDF (VIDEO)" in reasons
    assert "a commentary on a law or a form, not a law" in reasons  # Form 3
    assert all(u.startswith(r.PDPO_API) for u in site.asked)  # the files are listed, never asked for
    assert "docfy.pdpo.labs.govnet.ug" in ug.SOURCES["pdpo"]["file_hosts"]


# --- held sources, wiring and the engine ---------------------------------------------------------


def test_held_sources_are_never_read():
    for source_id in ("uppc-gazette", "era"):
        assert ug.SOURCES[source_id]["held"] and not ug.SOURCES[source_id]["fetch"]
        with pytest.raises(engine.SourceStopped, match="is held"):
            read(source_id, Site({}))


def test_the_country_is_wired_to_every_source():
    assert set(ug.COUNTRY.readers) == set(ug.SOURCES) and ug.COUNTRY.code == "ug"
    for source_id, source in ug.SOURCES.items():
        assert source["wave"] in (1, 2, 3) and source["robots"] and source["terms"], source_id
        assert source["cadence"] in ("weekly", "monthly") and set(source["kinds"]) <= set(ug.TYPES), source_id
    assert "ulii" not in " ".join(ug.SOURCES)  # not official; its robots.txt refuses us
    # wave 3 (banking and fintech, 2026-12-10): kept titles fetched; drops and unsure titles left out
    wave_3 = {s for s, source in ug.SOURCES.items() if source["wave"] == 3}
    assert wave_3 == {"ira", "urbra", "umra", "dpf"} and all(ug.SOURCES[s]["fetch"] for s in wave_3)
    assert ug.COUNTRY.left_out and all(p.exists() for p in ug.COUNTRY.left_out)
    assert not any("fia.go.ug" in h for source in ug.SOURCES.values() for h in source["hosts"])
    assert (
        not ug.SOURCES["ulrc-revised-edition"]["fetch"]
        and not ug.SOURCES["ulrc-revised-edition"]["file_hosts"]
    )


def test_a_catalogue_run_is_kept_and_read_again_without_the_site(tmp_path):
    country = replace(ug.COUNTRY, staging=tmp_path)
    robots = {
        "bou.or.ug": {"rules": [], "crawl_delay": None, "disallow_all": False, "note": "robots.txt read"}
    }
    site = Site({r.BOU_FEED: BOU_FEED}, robots=robots)
    first = engine.catalogue(country, "bou", client=site, log=lambda m: None)
    assert first["outcome"] == "ok" and first["items"] == 4 and first["rejected"] == 3
    again = engine.reparse(country, "bou", log=lambda m: None)
    assert again["items"] == 4 and again["outcome"].startswith("ok (read again")
    kept = json.loads((tmp_path / "catalogue" / "bou.json").read_text())
    assert kept["source"] == "bou" and len(kept["items"]) == 4


# --- wave 3, banking and fintech -------------------------------------------------------------------


def wpdm_categories(base, *slugs):
    return [
        {"id": 40 + n, "name": slug.replace("-", " ").title(), "slug": slug, "count": 2}
        for n, slug in enumerate(slugs)
    ]


def wpdm_feed(base, category_id, page):
    return f"{base}/wp-json/wp/v2/wpdmpro?wpdmcategory={category_id}&per_page=100&page={page}&_fields={r.WPDM_FIELDS}"


def package(base, id_, title, date="2030-01-02T10:00:00"):
    slug = "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")
    return {"id": id_, "date": date, "link": f"{base}/download/{slug}/", "title": {"rendered": title}}


def test_a_download_manager_site_is_read_by_category_paged_and_its_circulars_kept_whole():
    base = "https://ira.go.ug"
    categories = f"{base}/wp-json/wp/v2/wpdmcategory?per_page=100&_fields=id,name,slug,count"
    ids = {
        c["slug"]: c["id"]
        for c in wpdm_categories(base, "laws", "regulations", "regulatory-guidelines", "circulars")
    }
    paged = {"x-wp-totalpages": "2", "x-wp-total": "3"}
    site = Site(
        {
            categories: wpdm_categories(
                base, "laws", "regulations", "regulatory-guidelines", "circulars", "bids-and-tenders"
            ),
            wpdm_feed(base, ids["laws"], 1): [
                package(base, 1, "THE KIOSK ACT CAP 901"),
                package(base, 2, "Amendment of Kiosk Capital"),
            ],
            wpdm_feed(base, ids["regulations"], 1): (
                200,
                paged,
                [package(base, 3, "KIOSK LICENSING, REG 2030")],
            ),
            wpdm_feed(base, ids["regulations"], 2): (
                200,
                paged,
                [
                    package(base, 4, "The Kiosk (Takaful) Regulations, 2030"),
                    package(base, 1, "THE KIOSK ACT CAP 901"),
                ],
            ),
            wpdm_feed(base, ids["regulatory-guidelines"], 1): [
                package(base, 5, "THE KIOSK ADVERTISEMENT GUIDELINE, 2030"),
                package(base, 6, "PERSONAL FIT AND PROPER QUESTIONNAIRE"),
                package(base, 7, "Monthly Claims Reporting Forms for Kiosks"),
            ],
            wpdm_feed(base, ids["circulars"], 1): [
                package(base, 8, "CIRCULAR – COMPLIANCE REQUIREMENTS FOR KIOSKS FY 2030"),
                package(base, 9, "CIRCULAR – DIRECTIVE ON KIOSK PREMIUMS"),
                package(base, 10, "AMENDED_KIOSK_LIEN_FORM."),
                package(base, 11, "Kiosk Risk Assessment tool"),
                package(base, 12, "COMPLIANCE WITH IMAGINARY KIOSK ACT 2030."),
            ],
        }
    )
    found = read("ira", site)
    got = {
        i["listed"]["title"]: (i["type"], i["listed"].get("number"), i["listed"].get("kind_from"))
        for i in found.items.values()
    }
    assert got == {
        "THE KIOSK ACT CAP 901": ("act", "Cap. 901", None),
        "Amendment of Kiosk Capital": ("act", None, "the category (Laws); the title names no kind"),
        "KIOSK LICENSING, REG 2030": (
            "regulation",
            None,
            "the category (Regulations); the title names no kind",
        ),
        "The Kiosk (Takaful) Regulations, 2030": ("regulation", None, None),
        "THE KIOSK ADVERTISEMENT GUIDELINE, 2030": ("guideline", None, None),  # guidance on adverts
        "CIRCULAR – COMPLIANCE REQUIREMENTS FOR KIOSKS FY 2030": (
            "circular",
            None,
            "the category (Circulars), kept whole",
        ),
        "CIRCULAR – DIRECTIVE ON KIOSK PREMIUMS": ("directive", None, None),
        "COMPLIANCE WITH IMAGINARY KIOSK ACT 2030.": (
            "circular",
            None,
            "the category (Circulars): a circular on complying with a law",
        ),
    }
    act = found.items[f"{base}/download/the-kiosk-act-cap-901/?wpdmdl=1"]
    assert act["record_url"] == f"{base}/download/the-kiosk-act-cap-901/" and act["listed"]["package_id"] == 1
    circular = by_title(found)["CIRCULAR – COMPLIANCE REQUIREMENTS FOR KIOSKS FY 2030"]
    assert circular["listed"]["scope_question"].startswith("IRA circulars mix rules and notices")
    assert sorted(x["reason"] for x in found.rejected) == [
        "a report, form, list, advert or other publication, not a law",
        "a report, form, list, advert or other publication, not a law",
        "a report, form, list, advert or other publication, not a law",
        "a statement, journal, guidebook or questionnaire, not a law",
    ]
    assert found.complete and found.cursor["categories"]["regulations"]["packages"] == 3
    assert not any("wpdmdl" in u or "bids" in u for u in site.asked)  # packages listed, never downloaded


def test_a_download_manager_category_that_has_gone_stops_the_source():
    base = "https://urbra.go.ug"
    site = Site(
        {
            f"{base}/wp-json/wp/v2/wpdmcategory?per_page=100&_fields=id,name,slug,count": wpdm_categories(
                base, "news"
            )
        }
    )
    with pytest.raises(engine.SourceStopped, match="no category 'regulations'"):
        read("urbra", site)


def umra_media(id_, title, path, size=None):
    return {
        "id": id_,
        "date": "2030-03-19T10:00:00",
        "title": {"rendered": title},
        "source_url": f"https://umra.go.ug/wp-content/uploads/{path}",
        "media_details": {"filesize": size} if size else {},
    }


def test_umra_s_media_feed_keeps_regulations_guidelines_and_advisories_and_leaves_out_forms():
    url = f"{r.UMRA}/wp-json/wp/v2/media?mime_type=application/pdf&per_page=100&page=1&_fields={r.UMRA_MEDIA_FIELDS}"
    site = Site(
        {
            url: [
                umra_media(
                    1, "THE-TIER-9-KIOSK-SACCO-REGULATIONS-2030", "2030/09/KIOSK-SACCO-REGULATIONS-2030.pdf"
                ),
                umra_media(2, "KIOSK LENDING GUIDE LINES 2030", "2030/03/KIOSK-GUIDE-LINES.pdf", 722020),
                umra_media(3, "CIRCULLAR TO KIOSK LENDERS 2030_0001", "2030/05/CIRCULLAR.pdf"),
                umra_media(4, "UMRA-Advisory-0002-to-Kiosks", "2030/09/UMRA-Advisory-0002.pdf"),
                umra_media(
                    5,
                    "STATEMENT-OF-THE-EXECUTIVE-DIRECTOR-AT-THE-ISSUANCE-OF-KIOSK-GUIDELINES",
                    "2030/10/S.pdf",
                ),
                umra_media(6, "KIOSK-LICENSE-APPLICATION-FORM", "2030/09/FORM.pdf"),
                umra_media(7, "THE-KIOSK-JOURNAL-2030", "2030/08/J.pdf"),
            ]
        }
    )
    found = read("umra", site)
    got = {i["listed"]["title"]: (i["type"], i["listed"].get("year")) for i in found.items.values()}
    assert got == {
        "THE-TIER-9-KIOSK-SACCO-REGULATIONS-2030": ("regulation", 2030),
        "KIOSK LENDING GUIDE LINES 2030": ("guideline", 2030),
        "CIRCULLAR TO KIOSK LENDERS 2030_0001": ("circular", 2030),
        "UMRA-Advisory-0002-to-Kiosks": ("circular", None),
    }
    assert by_title(found)["UMRA-Advisory-0002-to-Kiosks"]["listed"]["kind_from"].startswith("an advisory")
    assert by_title(found)["KIOSK LENDING GUIDE LINES 2030"]["listed"]["size_bytes"] == 722020
    assert sorted(x["reason"] for x in found.rejected) == [
        "a report, form, list, advert or other publication, not a law",
        "a statement, journal, guidebook or questionnaire, not a law",
        "a statement, journal, guidebook or questionnaire, not a law",
    ]
    assert site.asked == [url]


def test_dpf_s_two_files_are_listed_from_the_survey_and_never_requested():
    site = Site({})
    found = read("dpf", site)
    got = {i["listed"]["title"]: (i["type"], i["listed"]["size_bytes"]) for i in found.items.values()}
    assert got == {
        "The Financial Institutions (Protected Deposit) Instrument, 2019": ("statutory_instrument", 28972),
        "SCV Guidelines": ("guideline", 266799),
    }
    assert not any(i.get("refused") for i in found.items.values()) and site.asked == []
