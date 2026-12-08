"""Rwanda's regulators on the shared engine (ingestion.countries.rw): the National Bank of Rwanda's JSON
lists. All titles and numbers are invented."""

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


def test_the_regulators_have_their_own_staging_and_rwanda_is_catalogued_only():
    assert set(rw.SOURCES) == set(rw.READERS)
    assert rw.COUNTRY.code == "rw" and rw.COUNTRY.staging != Path("private-staging/rw")
    assert registry.COUNTRIES["rw"] >= {"catalogue"} and "fetch" not in registry.COUNTRIES["rw"]
    assert [k for k in rw.TYPES if kinds.record_kind("rw", k) is None] == []
    assert set(rw.SOURCES["bnr"]["kinds"]) <= set(rw.TYPES)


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
