"""Official texts with no PDF: web pages and a Word file as readings (ingestion.web_files), Nigeria's as
documents (ingestion.ng_web), Ghana's Word file (ingestion.countries.gh.documents), and the language a
page is in (ingestion.page_language). Every text here is invented."""

import io
import json
import zipfile

import pytest

from ingestion import ng_web, nicn, page_language, web_files
from ingestion.countries.gh import documents as gh
from tests.test_one_file_documents import AFRIKAANS, ENGLISH, MemoryStore, page

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def words_of(reading):
    kinds = ("table", "furniture")
    return [node.get("text") for p in reading["pages"] for node in p["nodes"] if node["kind"] not in kinds]


def docx(body, head=""):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("word/document.xml", f"{head}<w:document {W}><w:body>{body}</w:body></w:document>")
    return raw.getvalue()


def test_a_page_is_read_from_the_part_that_holds_the_text_and_every_page_says_it_was_read_once():
    raw = (
        "<html><body><nav>Menu</nav><main><h1>Circular on Widgets Published: June 25, 2025</h1>"
        "<p>All makers shall <b>register</b> their widgets.</p>"
        "<p>Download File pdf • 81.2 KB</p></main></body></html>"
    ).encode()
    reading = web_files.read(raw, ".html", "sec", "a" * 64)
    text = " ".join(words_of(reading))
    assert "All makers shall register their widgets." in text and "Circular on Widgets" in text
    assert "Menu" not in text and "81.2 KB" not in text and "Published" not in text
    assert reading["primary"]["reader"] == "official-web-page"
    assert all(any(f["kind"] == "one_reading" for f in p["flags"]) for p in reading["pages"])
    with pytest.raises(web_files.NotReadable):
        web_files.read(raw, ".html", "another-source", "a" * 64)
    with pytest.raises(web_files.NotReadable):  # the site changed: said, never read as empty
        web_files.read(b"<html><body><p>Words</p></body></html>", ".html", "sec", "a" * 64)


def test_a_word_file_is_read_from_its_paragraphs_and_tables():
    body = (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t>WIDGET ACT</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>1. A widget is a thing.</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Fee</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    )
    reading = web_files.read(docx(body), ".docx", "any", "b" * 64)
    assert words_of(reading)[:2] == ["WIDGET ACT", "A widget is a thing."]  # its number kept as its label
    assert '"1."' in json.dumps(reading) and "Fee" in json.dumps(reading)
    assert reading["primary"]["reader"] == "official-word-file"


def test_a_word_file_whose_words_would_be_lost_or_that_declares_entities_is_refused():
    numbered = (
        '<w:p><w:pPr><w:numPr><w:numId w:val="3"/></w:numPr></w:pPr><w:r><w:t>A widget.</w:t></w:r></w:p>'
    )
    with pytest.raises(web_files.NotReadable, match="numbers"):
        web_files.read(docx(numbered), ".docx", "any", "b" * 64)
    with pytest.raises(web_files.NotReadable, match="entities"):
        web_files.read(docx("<w:p/>", "<!DOCTYPE w [<!ENTITY a 'b'>]>"), ".docx", "any", "b" * 64)


def test_nigeria_s_named_pages_are_documents_under_their_title_and_day_and_no_other_page_is():
    sha = next(s for s, kind in ng_web.FILES.items() if kind == "circular")
    store = MemoryStore()
    raw = b"<html><body><main><h1>Circular on Widgets</h1><p>Register them.</p></main></body></html>"
    items = {}
    for each in (sha, "7" * 64):
        store.objects[f"sources/ng/sec/{each}.html"] = raw
        items[each] = {
            "source": "sec",
            "type": "circular",
            "sha256": each,
            "url": "https://example.org/circular",
            "stored": f"gs://b/sources/ng/sec/{each}.html",
            "listed": {"title": "Circular on  Widgets", "date": "2025-06-25"},
        }
    collection = nicn.BucketCollection(store, prefix="x/ng/", pipeline=ng_web.PIPELINE)
    assert ng_web.prepare(store, items, list(items), collection) == {
        "prepared": 1,
        "documents": 1,
        "skipped_done": 0,
        "failed": 0,
    }
    assert ng_web.prepare(store, items, list(items), collection)["skipped_done"] == 1
    (entry,) = json.loads(store.objects[f"x/ng/issues/{sha}.json"])["documents"]
    assert entry["id"] == "ng-circular-circular-on-widgets-2025-06-25"
    assert entry["media_type"] == "text/html" and entry["title"] == "Circular on Widgets"
    details = json.loads(store.objects[f"x/ng/files/{sha}/{entry['id']}.document.json"])["suggested"]
    assert details["event:published.date"] == "2025-06-25"
    assert details["issued_by"] == "Securities and Exchange Commission, Nigeria"


def test_the_list_of_pages_holds_fingerprints_and_kinds_the_schema_knows():
    from schema.kinds import record_kind

    for sha, kind in ng_web.FILES.items():
        assert len(sha) == 64 and record_kind("ng", kind), kind


def test_ghana_s_word_file_is_an_act_like_any_other():
    (sha,) = gh.WORD_FILES
    store = MemoryStore()
    items = {}
    for each in (sha, "6" * 64):  # another Word file is not read
        store.objects[f"sources/gh/parliament-repository/{each}.docx"] = docx(
            "<w:p><w:r><w:t>1. A widget is a thing.</w:t></w:r></w:p>"
        )
        items[each] = {
            "source": "parliament-repository",
            "type": "act",
            "format": "docx",
            "sha256": each,
            "stored": f"gs://b/sources/gh/parliament-repository/{each}.docx",
            "listed": {"title": "Widget Act, 2003 (Act 9)", "number": "Act 9", "year": 2003},
        }
    collection = gh.BucketCollection(store, "x/gh/")
    assert gh.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1
    assert gh.prepare_pdfs(store, items, list(items), collection)["skipped_done"] == 1
    collection.save_manifest(log=lambda m: None)
    (document,) = json.loads(store.objects["x/gh/manifest.json"])["documents"]
    assert document["id"] == "gh-act-9-2003" and document["media_type"] == web_files.DOCX


def test_each_page_is_told_by_its_words_and_a_page_of_few_stays_with_the_text_around_it():
    pages = [page(1, ENGLISH), page(2, "R 100.00"), page(3, ENGLISH), page(4, AFRIKAANS), page(5, AFRIKAANS)]
    found = page_language.find(pages, "en")
    assert found.pages == {1: "en", 2: "en", 3: "en", 4: "af", 5: "af"} and not found.mixed


def test_an_english_page_that_names_an_act_in_afrikaans_is_not_in_two_languages():
    found = page_language.find([page(1, ENGLISH + " WET OP GOEDERE, 1976 ")], "en")
    assert found.pages == {1: "en"} and not found.mixed


def test_both_languages_run_into_one_paragraph_are_still_seen():
    assert page_language.find([page(1, ENGLISH * 3 + " " + AFRIKAANS * 3)], "en").mixed == [1]
