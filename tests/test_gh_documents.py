"""Ghana's stored PDFs as review documents once the cloud has read them (ingestion.countries.gh.documents).

The readings and listings are synthetic, in the Layout Parser's page shape and the Ghana catalogue's
listed fields. No Ghanaian text is quoted.
"""

import json

from ingestion.countries.gh import documents as gh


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


def record(sha, listed, source="parliament-repository", kind="act"):
    return {
        "source": source,
        "type": kind,
        "sha256": sha,
        "url": f"https://example.gh/{sha[:6]}.pdf",
        "listing_url": "https://example.gh/list",
        "stored": f"gs://b/sources/gh/{source}/{sha}.pdf",
        "listed": listed,
    }


def test_ids_come_from_the_official_number_and_year():
    act = record("a" * 64, {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020})
    li = record("b" * 64, {"title": "Widget Regulations", "number": "L.I. 2415", "date_issued": "2021"})
    law = record(
        "c" * 64, {"title": "Kiosk Law", "number": "PNDCL 138", "file": {"version": "revised edition"}}
    )
    ci = record("d" * 64, {"title": "Ballot Instrument", "number": "C. I. 126", "year": 2020})
    other = record(
        "e" * 64, {"title": "LICENCE MANUAL FOR WIDGETS", "uploaded": "2023-01-12"}, "energycom", "guideline"
    )
    assert gh.document_id(act, "Widget Act, 2020") == "gh-act-1038-2020"
    assert gh.document_id(li, "Widget Regulations") == "gh-li-2415-2021"
    assert gh.document_id(law, "Kiosk Law") == "gh-pndcl-138-rev"  # a revised edition is its own text
    assert gh.document_id(ci, "Ballot Instrument") == "gh-ci-126-2020"
    title = gh.title_of(other["listed"], {"pages": []})
    assert title == "Licence Manual for Widgets"  # an all-capitals listing title in title case
    assert gh.document_id(other, title) == "gh-guideline-licence-manual-for-widgets"


def test_details_are_suggested_from_the_listing_in_the_records_keys():
    act = record(
        "a" * 64,
        {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020, "publisher": "Parliament of Ghana"},
    )
    ((document, _),) = gh.documents({"pages": [page(1, "x"), page(2, "y")]}, act)
    values = document["suggested"]
    assert (values["identity.family"], values["identity.type"]) == ("legislation", "act")
    assert values["identity.number.value"] == "Act 1038" and values["identity.year"] == "2020"
    assert values["publication.publisher"] == "Parliament of Ghana"
    assert document["pages"] == [1, 2] and document["jurisdiction"] == "gh"
    assert document["suggested_evidence"]["identity.title"]["evidence"].startswith("The catalogue's listing")
    notice = record("f" * 64, {"title": "A Notice"}, "bog", "notice")
    ((document, _),) = gh.documents({"pages": [page(1, "x")]}, notice)
    assert document["suggested"]["identity.type"] == "regulatory_notice"  # Ghana's word (schema.kinds)


def test_files_are_prepared_once_read_and_again_when_the_ocr_arrives():
    store = MemoryStore()
    sha = "a" * 64
    items = {"r:1": record(sha, {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020})}
    collection = gh.BucketCollection(store, "collections-x/gh/")
    assert gh.prepare_pdfs(store, items, list(items), collection)["waiting"] == 1
    store.objects[f"readings/gh/docai/{sha}.json"] = json.dumps(docai(sha, [1, 2])).encode()
    first = gh.prepare_pdfs(store, items, list(items), collection)
    assert (first["prepared"], first["documents"]) == (1, 1)
    assert gh.prepare_pdfs(store, items, list(items), collection)["skipped_done"] == 1
    store.objects[f"readings/gh/ocr/{sha}.json"] = json.dumps(ocr([1, 2])).encode()
    assert (
        gh.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1
    )  # read again with its check
    folder = f"collections-x/gh/files/{sha}/"
    assert {
        f"{folder}gh-act-1038-2020{s}" for s in (".reading.json", ".provenance.json", ".document.json")
    } <= set(store.objects)
    provenance = json.loads(store.objects[f"{folder}gh-act-1038-2020.provenance.json"])
    assert provenance["source_object"] == f"sources/gh/parliament-repository/{sha}.pdf"
    gh_summary = collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/gh/manifest.json"])
    assert gh_summary == {"documents": 1, "held": 0} and manifest["jurisdiction"] == "gh"
    (entry,) = manifest["documents"]
    assert (
        entry["id"] == "gh-act-1038-2020" and entry["objects"] == f"files/{sha}/" and "suggested" not in entry
    )


def word(text, x0, y0, x1, y1):
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "confidence": 0.9}


def ocr_words(number, lines):
    """An OCR page as the scan reader stores it: words with boxes, one line per (y, texts)."""
    words = []
    for y, texts in lines:
        for k, text in enumerate(texts):
            words.append(word(text, 0.1 + 0.1 * k, y, 0.18 + 0.1 * k, y + 0.02))
    return {"page": number, "width": 595, "height": 842, "words": words}


def test_a_compilation_is_held_and_a_file_read_in_part_takes_its_other_pages_from_the_ocr_read_once():
    # Owner 2026-12-07, "Yes, fill from OCR": the Layout Parser failed on some pages of four files.
    store = MemoryStore()
    part, volume = "b" * 64, "c" * 64
    items = {
        "r:1": record(part, {"title": "Long Act", "number": "Act 5", "year": 1960}),
        "bog:1": record(volume, {"title": "Banking Laws"}, "bog", "compilation"),
    }
    store.objects[f"readings/gh/docai/{part}.json"] = json.dumps(docai(part, [1])).encode()
    checked = {"page": 1, "text": "words 1"}
    lines = [(0.10, ["alpha", "beta"]), (0.125, ["gamma"]), (0.20, ["(1)", "delta"]), (0.225, ["(2)", "eps"])]
    store.objects[f"readings/gh/ocr/{part}.json"] = json.dumps(
        {
            "version": {},
            "pages": [checked, ocr_words(2, lines), {"page": 3, "width": 595, "height": 842, "words": []}],
        }
    ).encode()
    store.objects[f"readings/gh/docai/{volume}.json"] = json.dumps(docai(volume, [1])).encode()
    collection = gh.BucketCollection(store, "collections-x/gh/")
    counts = gh.prepare_pdfs(store, items, list(items), collection)
    assert (counts["held"], counts["prepared"]) == (1, 1)
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/gh/manifest.json"])
    reasons = {h["id"]: h["reason"] for h in manifest["held"]}
    assert (
        list(reasons) == ["gh-compilation-banking-laws"]
        and "compilation" in reasons["gh-compilation-banking-laws"]
    )
    (entry,) = manifest["documents"]
    assert entry["id"] == "gh-act-5-1960"
    reading = json.loads(store.objects[f"collections-x/gh/files/{part}/gh-act-5-1960.reading.json"])
    pages = {p["page"]: p for p in reading["pages"]}
    assert sorted(pages) == [1, 2, 3] and reading["summary"]["ocr_only_pages"] == [2, 3]
    # The page the Layout Parser read keeps its check; the OCR's pages are read once and say so.
    assert pages[1].get("read_by") is None and all(f["kind"] != "one_reading" for f in pages[1]["flags"])
    for number in (2, 3):
        assert [f["kind"] for f in pages[number]["flags"]] == ["one_reading"] and pages[number][
            "checks"
        ] == {}
    # Lines run together into paragraphs; a gap, or a line opening with a number, starts the next one.
    assert [n["text"] for n in pages[2]["nodes"]] == ["alpha beta gamma", "(1) delta", "(2) eps"]
    assert pages[3]["nodes"] == []
    index = json.loads(store.objects[f"collections-x/gh/issues/{part}.json"])
    assert index["readings"]["ocr_only_pages"] == [2, 3]


def test_only_pages_the_layout_parser_lacks_are_filled_and_without_an_ocr_nothing_is():
    part = "d" * 64
    assert gh.fill_from_ocr(docai(part, [1, 2]), None) == (docai(part, [1, 2]), [])
    assert gh.fill_from_ocr(docai(part, [1, 2]), ocr([1, 2])) == (docai(part, [1, 2]), [])
    filled, pages = gh.fill_from_ocr(docai(part, [1, 3]), ocr([1, 2, 3]))
    assert pages == [2] and [p["page"] for p in filled["pages"]] == [1, 2, 3]
    assert filled["pages"][1]["nodes"] == [
        {"kind": "paragraph", "level": "paragraph", "text": "words 2", "page": 2}
    ]


def test_two_different_files_that_come_to_one_id_are_both_kept():
    store = MemoryStore()
    one, two = "1" * 64, "2" * 64
    items = {
        "r:1": record(one, {"title": "Widget Act", "number": "Act 7", "year": 1999}),
        "sec:1": record(two, {"title": "Widget Act", "number": "Act 7", "year": 1999}, "sec"),
    }
    for sha in (one, two):
        store.objects[f"readings/gh/docai/{sha}.json"] = json.dumps(docai(sha, [1])).encode()
    collection = gh.BucketCollection(store, "collections-x/gh/")
    gh.prepare_pdfs(store, items, list(items), collection)
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/gh/manifest.json"])
    ids = [d["id"] for d in manifest["documents"]]
    assert ids == ["gh-act-7-1999", f"gh-act-7-1999-{two[:8]}"]
    kept = manifest["documents"][1]
    assert kept["kept_apart_from"] == "gh-act-7-1999"
    assert f"collections-x/gh/files/{two}/gh-act-7-1999-{two[:8]}.reading.json" in store.objects


def test_a_page_the_layout_parser_read_as_empty_is_named_and_flagged_on_its_document():
    """Page 2's words are in the OCR and not in the Layout Parser's reading: before 2026-12-18 the document
    showed an empty page and nothing said a page's words were missing but the OCR comparison."""
    store = MemoryStore()
    sha = "d" * 64
    items = {"r:1": record(sha, {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020})}
    read = docai(sha, [1, 2, 3])
    read["pages"][1] = {"page": 2, "nodes": [], "text": "", "tables": [], "furniture": []}
    store.objects[f"readings/gh/docai/{sha}.json"] = json.dumps(read).encode()
    checked = ocr([1, 2, 3])
    checked["pages"][1]["text"] = "Schedule the fees payable for each widget licence"
    store.objects[f"readings/gh/ocr/{sha}.json"] = json.dumps(checked).encode()
    collection = gh.BucketCollection(store, "collections-x/gh/")
    log = []
    assert gh.prepare_pdfs(store, items, list(items), collection, log=log.append)["pages_left_out"] == 1
    reading = json.loads(store.objects[f"collections-x/gh/files/{sha}/gh-act-1038-2020.reading.json"])
    assert "page_lost" in [f["kind"] for f in reading["pages"][1]["flags"]]
    assert log == ["Widget Act, 2020: pages in no document (lost_in_layout): 2"]
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/gh/manifest.json"])
    assert manifest["left_out"] == {"lost_in_layout": {sha: [2]}}


def test_a_file_whose_every_page_reached_its_document_reports_nothing():
    store = MemoryStore()
    sha = "e" * 64
    items = {"r:1": record(sha, {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020})}
    store.objects[f"readings/gh/docai/{sha}.json"] = json.dumps(docai(sha, [1, 2])).encode()
    store.objects[f"readings/gh/ocr/{sha}.json"] = json.dumps(ocr([1, 2])).encode()
    collection = gh.BucketCollection(store, "collections-x/gh/")
    assert "pages_left_out" not in gh.prepare_pdfs(store, items, list(items), collection)
    assert "left_out" not in json.loads(store.objects[f"collections-x/gh/issues/{sha}.json"])
    collection.save_manifest(log=lambda m: None)
    assert "left_out" not in json.loads(store.objects["collections-x/gh/manifest.json"])
