"""One-document files as review documents once the cloud has read them (ingestion.countries.one_file):
South Africa, Uganda, Tanzania's banking regulators, OHADA and Rwanda's regulators.

The readings and listings are synthetic, in the Layout Parser's page shape and the catalogues' listed
fields. No official text is quoted.
"""

import json

import pytest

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


# --- an issue cut into its instruments ---------------------------------------------------------------


def cut_store(monkeypatch, sha, cut, pages):
    monkeypatch.setattr(of, "cuts", lambda country: {sha: cut} if country == "ohada" else {})
    store = MemoryStore()
    store.objects[f"readings/ohada/docai/{sha}.json"] = json.dumps(docai(sha, pages)).encode()
    store.objects[f"readings/ohada/ocr/{sha}.json"] = json.dumps(ocr(pages)).encode()
    listed = {"title": "Journal Officiel N° 10", "language": "fr"}
    items = {"r:1": record(sha, listed, country="ohada", source="ohada-jo", kind="gazette")}
    return store, items, of.BucketCollection(store, of.COLLECTIONS["ohada"], "collections-x/ohada/")


def test_an_issue_on_the_cut_list_gives_its_instruments_and_holds_the_rest(monkeypatch):
    sha = "b" * 64
    cut = {
        "documents": [
            {
                "pages": [2, 3],
                "type": "regulation",
                "title": "Règlement des widgets",
                "id_words": "002 cm",
                "year": 2009,
            },
            {
                "pages": [4, 4],
                "type": "order",
                "title": "Décision des widgets",
                "id_words": "3",
                "year": 2009,
            },
        ],
        "rest": "the issue's contents and notices of appointment",
    }
    store, items, collection = cut_store(monkeypatch, sha, cut, [1, 2, 3, 4, 5])
    counts = of.prepare_pdfs(store, items, list(items), collection)
    assert (counts["prepared"], counts["documents"], counts["failed"]) == (1, 2, 0)
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/ohada/manifest.json"])
    found = {d["id"]: d for d in manifest["documents"]}
    assert {i: d["pages"] for i, d in found.items()} == {
        "aa-ohada-regulation-002-cm-2009": [2, 3],
        "aa-ohada-order-3-2009": [4, 4],
    }
    regulation = found["aa-ohada-regulation-002-cm-2009"]
    # Its number is left to the reviewer: the cut's words make the id, and are no official number.
    assert regulation["listed_title"] == "Journal Officiel N° 10" and "number" not in regulation
    folder = f"collections-x/ohada/files/{sha}/aa-ohada-regulation-002-cm-2009"
    reading = json.loads(store.objects[f"{folder}.reading.json"])
    assert [p["page"] for p in reading["pages"]] == [2, 3]
    details = json.loads(store.objects[f"{folder}.document.json"])
    assert "identity.number.value" not in details["suggested"]
    assert details["suggested"]["publication.kind"] == "journal_officiel"
    assert details["suggested_evidence"]["identity.title"]["page"] == 2
    (held,) = manifest["held"]
    assert held["reason"] == cut["rest"]


def test_the_rest_an_issue_s_cuts_leave_is_held_with_its_pages_and_no_page_is_left_unseen(monkeypatch):
    sha = "b" * 64
    one = {"pages": [2, 3], "type": "regulation", "title": "Règlement", "id_words": "1", "year": 2009}
    store, items, collection = cut_store(
        monkeypatch, sha, {"documents": [one], "rest": "notices"}, [1, 2, 3, 4]
    )
    of.prepare_pdfs(store, items, list(items), collection)
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/ohada/manifest.json"])
    (held,) = manifest["held"]
    assert (held["reason"], held["pages_held"]) == ("notices", [1, 4])
    assert "left_out" not in manifest


def test_an_issue_cut_without_a_rest_names_every_other_page_with_words(monkeypatch):
    """OHADA's 2016 special edition in English is cut into its eleven instruments with no rest: its
    cover, contents and printer's page were in no document, no held entry and no report."""
    sha = "b" * 64
    one = {"pages": [2, 3], "type": "regulation", "title": "Règlement", "id_words": "1", "year": 2009}
    log = []
    store, items, collection = cut_store(monkeypatch, sha, {"documents": [one]}, [1, 2, 3, 4, 5])
    counts = of.prepare_pdfs(store, items, list(items), collection, log=log.append)
    assert (counts["documents"], counts["pages_left_out"]) == (1, 3)
    index = json.loads(store.objects[f"collections-x/ohada/issues/{sha}.json"])
    assert [(p["page"], p["reason"], p["words"], p["text"]) for p in index["left_out"]] == [
        (1, "before_first_instrument", 2, "words 1"),
        (4, "after_last_instrument", 2, "words 4"),
        (5, "after_last_instrument", 2, "words 5"),
    ]
    collection.save_manifest(log=lambda m: None)
    manifest = json.loads(store.objects["collections-x/ohada/manifest.json"])
    assert manifest["left_out"] == {
        "before_first_instrument": {sha: [1]},
        "after_last_instrument": {sha: [4, 5]},
    }
    assert "Journal Officiel N° 10: pages in no document (after_last_instrument): 4, 5" in log


def test_a_page_the_layout_parser_read_as_empty_is_flagged_on_its_document():
    sha = "c" * 64
    store = MemoryStore()
    read = docai(sha, [1, 2, 3])
    read["pages"][1] = {"page": 2, "nodes": [], "text": "", "tables": [], "furniture": []}
    store.objects[f"readings/za/docai/{sha}.json"] = json.dumps(read).encode()
    checked = ocr([1, 2, 3])
    checked["pages"][1]["text"] = "Schedule the fees payable for each licence"
    store.objects[f"readings/za/ocr/{sha}.json"] = json.dumps(checked).encode()
    items = {"r:1": record(sha, {"title": "Widgets Act", "act_number": "5", "year": "2020"})}
    collection = of.BucketCollection(store, of.COLLECTIONS["za"], "collections-x/za/")
    assert of.prepare_pdfs(store, items, list(items), collection)["pages_left_out"] == 1
    reading = json.loads(store.objects[f"collections-x/za/files/{sha}/za-act-5-2020.reading.json"])
    assert [f["kind"] for f in reading["pages"][1]["flags"]] == ["missing_from_primary", "page_lost"]
    assert reading["summary"]["flags"]["high"] >= 1
    index = json.loads(store.objects[f"collections-x/za/issues/{sha}.json"])
    assert [(p["page"], p["reason"]) for p in index["left_out"]] == [(2, "lost_in_layout")]


def test_an_issue_the_list_leaves_whole_is_held_for_the_list_s_reason(monkeypatch):
    sha = "b" * 64
    store, items, collection = cut_store(monkeypatch, sha, {"documents": [], "rest": "minutes only"}, [1])
    assert of.prepare_pdfs(store, items, list(items), collection)["held"] == 1
    collection.save_manifest(log=lambda m: None)
    (held,) = json.loads(store.objects["collections-x/ohada/manifest.json"])["held"]
    assert held["reason"] == "minutes only"


def test_two_cuts_of_one_issue_never_come_to_one_id_and_a_cut_never_names_a_page_it_lacks(monkeypatch):
    sha = "b" * 64
    one = {"pages": [1, 1], "type": "regulation", "title": "Règlement", "id_words": "1", "year": 2009}
    for documents in ([one, {**one, "pages": [2, 2]}], [{**one, "pages": [2, 9]}]):
        store, items, collection = cut_store(monkeypatch, sha, {"documents": documents}, [1, 2])
        counts = of.prepare_pdfs(store, items, list(items), collection, log=lambda m: None)
        assert (counts["failed"], counts["prepared"]) == (1, 0)
        assert not store.list("collections-x/ohada/files/")


def test_the_cut_list_names_whole_pages_in_order_each_instrument_once():
    listed = of.cuts("ohada")
    assert listed and not of.cuts("ug")
    for sha, cut in listed.items():
        assert len(sha) == 64 and (cut["documents"] or cut["rest"])
        at = 0
        for one in cut["documents"]:
            first, last = one["pages"]
            assert at < first <= last, (sha, one["title"])
            at = last
            assert one["title"] and one["type"]


# --- a notice printed in two languages ---------------------------------------------------------------

ENGLISH = (
    "The Minister of Widgets hereby makes the regulations in the schedule, and every person who makes or "
    "sells widgets must keep a register of the widgets which that person has made, and must show the "
    "register to the inspector when the inspector asks for it. No person may sell a widget without a licence."
)
AFRIKAANS = (
    "Die Minister van Goed maak hierby die regulasies in die bylae, en elke persoon wat goedere maak of "
    "verkoop moet 'n register hou van die goedere wat daardie persoon gemaak het, en moet die register aan "
    "die inspekteur toon wanneer die inspekteur daarvoor vra. Niemand mag sonder 'n lisensie verkoop nie."
)


def notice_store(sha, texts):
    store = MemoryStore()
    reading = {"sha256": sha, "reader": "docai", "version": {}, "pages": [page(n, t) for n, t in texts]}
    store.objects[f"readings/za/docai/{sha}.json"] = json.dumps(reading).encode()
    listed = {
        "title": "Widget Act: Regulations (English/ Afrikaans)",
        "notice_kind": "GN",
        "notice_number": "12",
        "year": 2021,
    }
    items = {"r:1": record(sha, listed, source="govza-notices", kind="regulation")}
    collection = of.BucketCollection(store, of.COLLECTIONS["za"], "collections-x/za/")
    of.prepare_pdfs(store, items, list(items), collection)
    collection.save_manifest(log=lambda m: None)
    return store, json.loads(store.objects["collections-x/za/manifest.json"])["documents"]


def test_a_notice_in_two_languages_is_two_versions_of_one_work_the_english_keeping_the_id():
    sha = "a" * 64
    store, found = notice_store(sha, [(1, ENGLISH * 2), (2, ENGLISH * 2), (3, AFRIKAANS * 2)])
    english, afrikaans = found
    assert (english["id"], english["language"], english["pages"]) == (
        "za-regulation-gn-12-2021",
        "en",
        [1, 2],
    )
    assert (afrikaans["id"], afrikaans["language"], afrikaans["pages"]) == (
        "za-regulation-gn-12-2021-af",
        "af",
        [3, 3],
    )
    assert english["title"] == "Widget Act: Regulations"
    assert afrikaans["title"] == "Widget Act: Regulations (Afrikaans)"
    assert english["work"] == afrikaans["work"] == english["id"]
    assert english["versions"] == afrikaans["versions"] == {"en": english["id"], "af": afrikaans["id"]}
    folder = f"collections-x/za/files/{sha}/za-regulation-gn-12-2021-af"
    reading = json.loads(store.objects[f"{folder}.reading.json"])
    assert [p["page"] for p in reading["pages"]] == [3]
    told = json.loads(store.objects[f"{folder}.document.json"])["suggested"]["expressions"]
    assert [(e["language"], e["this_text"]) for e in told] == [("en", "no"), ("af", "yes")]


def test_a_notice_with_both_languages_on_a_page_stays_whole_and_names_the_page():
    _, (document,) = notice_store("a" * 64, [(1, ENGLISH * 3 + " " + AFRIKAANS * 3)])
    assert document["id"] == "za-regulation-gn-12-2021" and document["two_language_pages"] == [1]
    assert "versions" not in document


def test_a_notice_in_english_alone_is_one_document_as_before():
    _, (document,) = notice_store("a" * 64, [(1, ENGLISH * 2), (2, ENGLISH * 2)])
    assert document["language"] == "en" and "versions" not in document and "work" not in document


@pytest.mark.parametrize(
    "listed, plain",
    [
        ("Widget Act: Rules (English / isiZulu)", "Widget Act: Rules"),
        ("Widget Act: Rules [English/ Afrikaans]", "Widget Act: Rules"),
        ("Widget Act: Rules (No. 4) English/Afrikaans)", "Widget Act: Rules (No. 4)"),
        ("Widget Act: Rules: English/Afrikaans", "Widget Act: Rules"),
        (
            "Widget Act: English Language Rules (KwaZulu-Natal)",
            "Widget Act: English Language Rules (KwaZulu-Natal)",
        ),
    ],
)
def test_a_part_s_title_drops_the_languages_the_listing_gives_the_file(listed, plain):
    assert of.TITLE_LANGUAGES.sub("", listed) == plain


# --- files with no Layout Parser reading -------------------------------------------------------------


def test_a_file_the_layout_parser_refuses_whole_is_read_from_the_ocr_where_it_is_named():
    (sha,) = of.OCR_ONLY
    other = "9" * 64
    store = MemoryStore()
    for each in (sha, other):
        store.objects[f"readings/ug/ocr/{each}.json"] = json.dumps(ocr([1, 2])).encode()
    items = {
        f"r:{n}": record(each, {"title": f"Widget {n} Regulations"}, country="ug", source="nema")
        for n, each in enumerate((sha, other))
    }
    collection = of.BucketCollection(store, of.COLLECTIONS["ug"], "collections-x/ug/")
    counts = of.prepare_pdfs(store, items, list(items), collection)
    assert (counts["prepared"], counts["waiting"]) == (1, 1)
    (name,) = [n for n in store.list(f"collections-x/ug/files/{sha}/") if n.endswith(".reading.json")]
    reading = json.loads(store.objects[name])
    assert reading["primary"]["reader"] == "docai-ocr" and reading["summary"]["ocr_only_pages"] == [1, 2]
    assert all(p["flags"][0]["kind"] == "one_reading" for p in reading["pages"])


def test_a_text_published_as_a_web_page_is_read_from_the_page_and_says_what_it_is():
    sha = sorted(of.WEB_FILES)[0]
    store = MemoryStore()
    stored = f"sources/ohada/ohada-treaties/{sha}.html"
    store.objects[stored] = (
        "<html><body><nav>Menu</nav><div class='elementor-widget-theme-post-content'>"
        "<p><strong>Article 1</strong></p><p>Le Traité des widgets.</p></div></body></html>"
    ).encode()
    item = {
        **record(sha, {"title": "Traité des widgets", "language": "fr"}, "ohada", "ohada-treaties", "treaty"),
        "stored": f"gs://b/{stored}",
    }
    news = {**item, "sha256": "8" * 64, "stored": f"gs://b/sources/ohada/ohada-treaties/{'8' * 64}.html"}
    items = {"r:1": item, "r:2": news}
    collection = of.BucketCollection(store, of.COLLECTIONS["ohada"], "collections-x/ohada/")
    assert of.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1
    collection.save_manifest(log=lambda m: None)
    (document,) = json.loads(store.objects["collections-x/ohada/manifest.json"])["documents"]
    assert document["media_type"] == "text/html" and document["language"] == "fr"
    (name,) = [n for n in store.list("collections-x/ohada/files/") if n.endswith(".reading.json")]
    text = json.dumps(json.loads(store.objects[name]), ensure_ascii=False)
    assert "Le Traité des widgets." in text and "Menu" not in text


# --- preparing only named files ----------------------------------------------------------------------


def test_only_the_files_a_list_names_are_prepared_and_an_unknown_one_is_refused(monkeypatch):
    store = MemoryStore()
    items = {"a": {"sha256": "1"}, "b": {"sha256": "2"}}
    assert prepare_job.only_files(store, items, ["a", "b"]) == ["a", "b"]
    monkeypatch.setenv("PREPARE_FILES", "work/za/new.json")
    store.objects["work/za/new.json"] = b'["2"]'
    assert prepare_job.only_files(store, items, ["a", "b"]) == ["b"]
    store.objects["work/za/new.json"] = b'["2", "3"]'
    with pytest.raises(SystemExit):
        prepare_job.only_files(store, items, ["a", "b"])
