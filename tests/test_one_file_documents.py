"""One-document files as review documents once the cloud has read them (ingestion.countries.one_file):
South Africa, Uganda, Tanzania's banking regulators, OHADA and Rwanda's regulators.

The readings and listings are synthetic, in the Layout Parser's page shape and the catalogues' listed
fields. No official text is quoted.
"""

import json

from ingestion import prepare_job, registry
from ingestion.countries import one_file as of


class MemoryStore:
    def __init__(self):
        self.objects = {}

    def exists(self, name):
        return name in self.objects

    def get(self, name):
        return self.objects[name]

    def put(self, name, data, content_type, replace=False):
        self.objects[name] = data

    def list(self, prefix):
        return sorted(n for n in self.objects if n.startswith(prefix))


def page(number, text):
    node = {"kind": "paragraph", "text": text, "page": number, "level": "paragraph"}
    return {"page": number, "nodes": [node], "text": text, "tables": [], "furniture": []}


def docai(sha, pages):
    return {"sha256": sha, "reader": "docai", "version": {}, "pages": [page(n, f"words {n}") for n in pages]}


def ocr(pages):
    return {"version": {}, "pages": [{"page": n, "text": f"words {n}"} for n in pages]}


def record(sha, listed, country="za", source="parliament-acts", kind="act"):
    return {
        "source": source,
        "type": kind,
        "sha256": sha,
        "url": f"https://example.org/{sha[:6]}.pdf",
        "listing_url": "https://example.org/list",
        "stored": f"gs://b/sources/{country}/{source}/{sha}.pdf",
        "listed": listed,
    }


def ident(name, listed, **kw):
    rules = of.COLLECTIONS[name]
    rec = record("0" * 64, listed, **kw)
    return of.document_id(rules, rec, of.title_of(listed, {}, of.language_of(rules, listed)))


def test_ids_come_from_the_official_number_and_year_else_the_title():
    assert ident("za", {"title": "Widget Act", "act_number": "56", "year": 1991}) == "za-act-56-1991"
    notice = {"title": "Widget Regulations", "notice_kind": "GN", "notice_number": "R123", "year": 2021}
    assert ident("za", notice, source="govza-notices", kind="regulation") == "za-regulation-gn-r123-2021"
    assert (
        ident("ug", {"title": "The Widget Act, 2009", "year": 2009}, country="ug") == "ug-act-widget-act-2009"
    )
    si = {"title": "Widget Regulations", "number": "S.I. No. 43", "year": 2004}
    assert ident("ug", si, country="ug", source="cma", kind="statutory_instrument") == (
        "ug-statutory-instrument-si-43-2004"
    )
    gn = {"title": "Widget Regulations, 2023", "number": "GN No. 853E of 2023", "year": 2023}
    assert ident("tz", gn, country="tz", source="fiu", kind="regulation") == "tz-regulation-gn-853e-2023"


def test_a_regional_body_s_instruments_take_its_own_code_and_a_regulator_s_number_comes_from_its_title():
    listed = {"title": "Instruction n°005-05-2015 du 8 mai 2015", "number": "005-05-2015", "language": "fr"}
    rules = of.COLLECTIONS["ohada"]
    rec = record("1" * 64, listed, country="ohada", source="bceao", kind="instructions")
    ((document, _),) = of.documents(rules, docai("1" * 64, [1]), rec)
    assert document["id"] == "aa-uemoa-bceao-instructions-005-05-2015"
    assert document["jurisdiction"] == "aa-uemoa" and document["language"] == "fr"
    # Rwanda's regulators: ids under the regulator's name, never a Gazette id.
    bnr = {"title": "Directive N°2000/2020-00016 [613] on widgets", "year": 2020}
    assert ident("rw-regulators", bnr, country="rw", source="bnr", kind="directive") == (
        "rw-bnr-directive-2000-2020-00016"
    )


def test_a_version_in_another_language_than_the_collection_s_says_so_in_its_id():
    listed = {"title": "Constitution, 1996 (Afrikaans)", "year": 1996, "language": "af"}
    assert (
        ident("za", listed, source="dojcd-constitution", kind="constitution")
        == "za-constitution-1996-afrikaans-af"
    )


def test_files_are_prepared_once_read_and_again_when_the_ocr_arrives():
    store = MemoryStore()
    sha = "a" * 64
    items = {"r:1": record(sha, {"title": "Widget Act", "act_number": "5", "year": 2020})}
    collection = of.BucketCollection(store, of.COLLECTIONS["za"], "collections-x/za/")
    assert of.prepare_pdfs(store, items, list(items), collection)["waiting"] == 1
    store.objects[f"readings/za/docai/{sha}.json"] = json.dumps(docai(sha, [1, 2])).encode()
    first = of.prepare_pdfs(store, items, list(items), collection)
    assert (first["prepared"], first["documents"]) == (1, 1)
    assert of.prepare_pdfs(store, items, list(items), collection)["skipped_done"] == 1
    store.objects[f"readings/za/ocr/{sha}.json"] = json.dumps(ocr([1, 2])).encode()
    assert of.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1
    folder = f"collections-x/za/files/{sha}/"
    provenance = json.loads(store.objects[f"{folder}za-act-5-2020.provenance.json"])
    assert provenance["source_object"] == f"sources/za/parliament-acts/{sha}.pdf"
    details = json.loads(store.objects[f"{folder}za-act-5-2020.document.json"])
    assert details["suggested"]["publication.publisher"] == "Parliament of the Republic of South Africa"
    assert collection.save_manifest(log=lambda m: None) == {"documents": 1, "held": 0}
    manifest = json.loads(store.objects["collections-x/za/manifest.json"])
    assert manifest["collection"] == "za" and manifest["jurisdiction"] == "za"


def test_rwanda_s_regulators_are_read_from_rwanda_s_store_and_kept_under_their_own_collection():
    store = MemoryStore()
    sha = "d" * 64
    items = {
        "r:1": record(
            sha, {"title": "Guidelines No 001/2022 on widgets"}, country="rw", source="fic", kind="guideline"
        )
    }
    store.objects[f"readings/rw/docai/{sha}.json"] = json.dumps(docai(sha, [1])).encode()
    collection = of.BucketCollection(store, of.COLLECTIONS["rw-regulators"], "collections-x/rw-regulators/")
    assert of.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/rw-regulators/manifest.json"])
    assert manifest["collection"] == "rw-regulators" and manifest["jurisdiction"] == "rw"
    assert [d["id"] for d in manifest["documents"]] == ["rw-fic-guideline-001-2022"]


def test_a_whole_issue_and_a_file_read_in_part_are_held_with_their_reasons():
    store = MemoryStore()
    issue, part = "b" * 64, "c" * 64
    items = {
        "r:1": record(
            issue, {"title": "Journal Officiel N° 10"}, country="ohada", source="ohada-jo", kind="gazette"
        ),
        "r:2": record(
            part,
            {"title": "Règlement N°002-25", "number": "002-25", "year": 2025},
            country="ohada",
            source="cima",
            kind="regulation",
        ),
    }
    store.objects[f"readings/ohada/docai/{issue}.json"] = json.dumps(docai(issue, [1])).encode()
    store.objects[f"readings/ohada/docai/{part}.json"] = json.dumps(docai(part, [1])).encode()
    store.objects[f"readings/ohada/ocr/{part}.json"] = json.dumps(ocr([1, 2])).encode()
    collection = of.BucketCollection(store, of.COLLECTIONS["ohada"], "collections-x/ohada/")
    counts = of.prepare_pdfs(store, items, list(items), collection)
    assert (counts["held"], counts["prepared"]) == (1, 1)  # the page the Layout Parser lacks, from the OCR
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/ohada/manifest.json"])
    (held,) = manifest["held"]
    assert held["reason"] == of.WHOLE_ISSUE
    (document,) = manifest["documents"]
    assert document["id"] == "aa-cima-regulation-002-25-2025" and document["jurisdiction"] == "aa-cima"


def test_two_different_files_that_come_to_one_id_are_both_kept():
    store = MemoryStore()
    one, two = "e" * 64, "f" * 64
    listed = {"title": "Widget Act", "act_number": "7", "year": 2008}
    items = {"r:1": record(one, listed, source="govza-acts"), "r:2": record(two, listed)}
    for sha in (one, two):
        store.objects[f"readings/za/docai/{sha}.json"] = json.dumps(docai(sha, [1])).encode()
    collection = of.BucketCollection(store, of.COLLECTIONS["za"], "collections-x/za/")
    of.prepare_pdfs(store, items, list(items), collection)
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/za/manifest.json"])
    assert [d["id"] for d in manifest["documents"]] == ["za-act-7-2008", "za-act-7-2008-ffffffff"]


def test_every_one_file_collection_may_be_prepared_and_only_into_its_own_branch():
    for name in of.COLLECTIONS:
        assert registry.require(name, "prepare") == name
    assert prepare_job.one_file_collections() == frozenset(of.COLLECTIONS)
