"""Rwanda's regulators on the shared engine (ingestion.countries.rw): the National Bank of Rwanda's JSON
lists (titles and numbers invented), and the Capital Market Authority's and the Financial Intelligence
Centre's listing pages (trimmed copies of the pages read on 2026-12-10, in tests/fixtures/rw)."""

import json
import sys
from pathlib import Path

from ingestion import catalogue_engine as engine
from ingestion import registry
from ingestion.countries import rw
from ingestion.countries.rw import readers as r
from schema import kinds

sys.path.insert(0, str(Path(__file__).parent))
from test_za_catalogue import Site  # noqa: E402


def test_the_regulators_have_their_own_staging():
    assert set(rw.SOURCES) == set(rw.READERS)
    assert rw.COUNTRY.code == "rw" and rw.COUNTRY.staging != Path("private-staging/rw")
    # Owner, 2026-12-10, "Yes, fetch Rwanda here": the kept titles, from the operator's machine
    assert registry.COUNTRIES["rw"] >= {"catalogue", "fetch"}
    assert [k for k in rw.TYPES if kinds.record_kind("rw", k) is None] == []
    for source in rw.SOURCES.values():
        assert set(source["kinds"]) <= set(rw.TYPES)
        assert {"name", "publisher", "url", "robots", "terms", "hosts", "file_hosts", "cadence"} <= set(
            source
        )


def test_only_the_owners_kept_titles_are_fetched():
    # Owner, 2026-12-10: "Approve the keep lists for fetching"; drops and unsure titles are left out.
    assert rw.SOURCES["cma"]["fetch"] is True and rw.SOURCES["fic"]["fetch"] is True
    assert rw.COUNTRY.left_out and all(p.exists() for p in rw.COUNTRY.left_out)


def entry(name, file, type_="regulations", **more):
    return {"id": 1, "name": name, "file": file, "type": type_, "date_last_modified": "2030-06-11", **more}


def test_the_national_bank_s_lists_give_one_item_a_file_with_its_kind_and_leave_out_reports():
    lists = {name: [] for name in rw.SOURCES["bnr"]["lists"]}
    shared = entry("Regulation No 44/2030 of 02/06/2030 on imaginary auditors", "/documents/Reg_44_2030.pdf")
    lists["banking_laws"] = [
        shared,
        entry("Law nº 23/2030 of 25/05/2030 regulating imaginary assets", "/documents/Law_23.pdf", "laws"),
        entry(
            "Amabwiriza yihariye n° 42/2030 areba abakora ibikorwa", "/documents/Amabwiriza.pdf", "directives"
        ),
        entry("Imaginary Banks Framework", "/documents/Framework.pdf", "guidelines"),
        entry("DGF REGULATION N° 93/2030 OF 07/11/2030 - REPEALED", "/documents/DGF_2030.pdf"),
        entry("The 2030 National Risk Assessment On Imaginary Risks", "/documents/NRA.pdf", "directives"),
        entry("Digest of the imaginary regulation", "/documents/x72apbjy.txt"),
    ]
    lists["accredlaw"] = [{**shared, "type": "laws"}]
    pages = {f"https://www.bnr.rw/{name}": json.dumps(entries) for name, entries in lists.items()}
    site = Site({})
    site.pages = {k: v for k, v in pages.items()}
    f = engine.Found("bnr", rw.TYPES)
    r.read_bnr(site, f, {})
    by_file = {i["listed"]["file_name"]: i for i in f.items.values()}
    assert {k: v["type"] for k, v in by_file.items()} == {
        "Reg_44_2030.pdf": "regulation",
        "Law_23.pdf": "law",
        "Amabwiriza.pdf": "directive",
        "Framework.pdf": "guideline",
        "DGF_2030.pdf": "regulation",
    }
    assert by_file["Reg_44_2030.pdf"]["also_listed_as"][0]["listed"]["list"] == "accredlaw"  # one item
    assert by_file["DGF_2030.pdf"]["listed"]["status_as_listed"] == "repealed"
    assert by_file["Law_23.pdf"]["listed"]["sector"] == "Banking"
    assert len(f.rejected) == 2


FIXTURES = Path(__file__).parent / "fixtures" / "rw"
CMA = "https://www.cma.rw/regulatory-framework/"
CMA_REGULATIONS_2 = (
    CMA + "regulations?tx_news_pi1%5Bcontroller%5D=News&tx_news_pi1%5BcurrentPage%5D=2"
    "&cHash=cf0d7d3c0077278a24715ea3ad9250fb"
)
CMA_REGULATIONS_3 = (
    CMA + "regulations?tx_news_pi1%5Bcontroller%5D=News&tx_news_pi1%5BcurrentPage%5D=3"
    "&cHash=704d4c4d0a5054a2ac134a9bc9695b19"
)
EMPTY_LIST = '<html><body><section class="documents-section"><div class="documents-list"></div></section></body></html>'


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def cma_site() -> Site:
    pages = {CMA + name: EMPTY_LIST for name in rw.SOURCES["cma"]["lists"]}
    pages |= {
        CMA + "regulations": fixture("cma-regulations-1.html"),
        CMA_REGULATIONS_2: fixture("cma-regulations-2.html"),
        CMA_REGULATIONS_3: fixture("cma-regulations-3.html"),
        CMA + "orders": fixture("cma-orders.html"),
        CMA + "eac-directives": fixture("cma-eac-directives.html"),
    }
    site = Site({})
    site.pages = pages
    return site


def test_the_capital_market_authority_s_lists_follow_next_and_leave_out_the_eac_directives():
    site = cma_site()
    f = engine.Found("cma", rw.TYPES)
    r.read_cma(site, f, {})
    by_file = {i["listed"]["file_name"]: i for i in f.items.values()}
    assert {k: v["type"] for k, v in by_file.items()} == {
        "dmmgs_code_of_conduct_28_october_2026.pdf": "guideline",  # a code of conduct in the regulations list
        "og_n___special_of_02.10.2026__capital_market_corporate_governance_regulations.pdf": "regulation",
        "capital_market_regulation_on_fees.pdf": "regulation",
        "capital_market_takeover_regulation.pdf": "regulation",  # page 2, by its Next link
        "regulation_on_issuance_of_debt_securities.pdf": "regulation",  # page 3
        "ministerial_order_determining_inspection_and_investigations.pdf": "ministerial_order",
    }
    code = by_file["dmmgs_code_of_conduct_28_october_2026.pdf"]["listed"]
    assert code["date_as_listed"] == "2026-10-30"  # the cards put the month first: 10/30/2026
    assert code["size_bytes"] == 328 * 1024 and code["list"] == "regulations"
    assert [x["reason"] for x in f.rejected] == [
        "an East African Community directive (regional): waits for the owner's decision"
    ]
    assert f.cursor == {
        "lists": {
            "laws": 0,
            "orders": 1,
            "regulations": 5,
            "guidelines": 0,
            "directives": 0,
            "eac-directives": 1,
        }
    }
    assert all(not u.split("?")[0].endswith(".pdf") for u in site.asked)  # listing pages only


def test_a_capital_market_authority_page_without_its_list_stops_the_source():
    site = cma_site()
    site.pages[CMA + "laws"] = "<html><body><p>Maintenance</p></body></html>"
    try:
        r.read_cma(site, engine.Found("cma", rw.TYPES), {})
    except engine.SourceStopped as stop:
        assert "no document list" in str(stop)
    else:
        raise AssertionError("a page without its list must stop the source")


def test_month_first_dates():
    assert r.month_first("01/21/2026") == "2026-01-21"
    assert r.month_first(" 10/05/2026 ") == "2026-10-05"
    assert r.month_first("30/10/2026") is None


FIC = "https://www.fic.gov.rw/publications"
FIC_PAGES = {
    FIC: "fic-publications.html",
    FIC + "?tx_filelist_filelist%5Baction%5D=list&tx_filelist_filelist%5Bcontroller%5D=File"
    "&tx_filelist_filelist%5Bpath%5D=%2Fuser_upload%2FFIC%2FPublications%2FGuidelines%2F"
    "&cHash=115a70b23b956ab16caf750f36cc052d": "fic-guidelines.html",
    FIC + "?tx_filelist_filelist%5Baction%5D=list&tx_filelist_filelist%5Bcontroller%5D=File"
    "&tx_filelist_filelist%5Bpath%5D=%2Fuser_upload%2FFIC%2FPublications%2FRegulations_and_Directives%2F"
    "&cHash=6b7170ea0ef6fa8070bb0937669db0e9": "fic-regulations-1.html",
    FIC + "?tx_filelist_filelist%5Bcontroller%5D=File&tx_filelist_filelist%5BcurrentPage%5D=2"
    "&tx_filelist_filelist%5Bpath%5D=%2Fuser_upload%2FFIC%2FPublications%2FRegulations_and_Directives%2F"
    "&cHash=08a83543485ad6ad6cb740b0e656b6ab": "fic-regulations-2.html",
}


def test_the_fic_reads_only_its_guidelines_and_regulations_folders():
    site = Site({})
    site.pages = {url: fixture(name) for url, name in FIC_PAGES.items()}
    f = engine.Found("fic", rw.TYPES)
    r.read_fic(site, f, {})
    assert site.asked == list(FIC_PAGES)  # not Laws, Orders, Reports, nor a file
    by_title = {i["listed"]["title"]: i for i in f.items.values()}
    assert {k: v["type"] for k, v in by_title.items()} == {
        "Guidance on the implementation of the without delay principle for targeted financial sanctions TFSs "
        "January 2026": "guideline",
        "FIC Guideline on Record Keeping January 2026": "guideline",
        "Regulations no 001-FIC-2026 of 22-06-2026 of FIC determining faults and sanctions": "regulation",
        "Customer Due Diligence for legal person and legal arrangement": "guideline",
        "FIC Directive No 001/FIU/2015": "directive",  # kept without a file extension
        "FIU DIRECTIVE No 001 as on 6-02-2018": "directive",
        "FIU Directive on cross border cash declaration 2017": "directive",
    }
    regulation = by_title["Regulations no 001-FIC-2026 of 22-06-2026 of FIC determining faults and sanctions"]
    assert regulation["listed"]["modified"] == "2026-06-22" and regulation["listed"]["year"] == 2026
    assert f.rejected == [] and f.cursor == {"folders": {"Guidelines": 2, "Regulations_and_Directives": 5}}


def test_the_fic_stops_when_a_folder_it_reads_is_no_longer_listed():
    site = Site({})
    site.pages = {FIC: fixture("fic-publications.html").replace("Guidelines%2F", "Guides%2F")}
    try:
        r.read_fic(site, engine.Found("fic", rw.TYPES), {})
    except engine.SourceStopped as stop:
        assert "Guidelines" in str(stop)
    else:
        raise AssertionError("a missing folder must stop the source, not empty it")
