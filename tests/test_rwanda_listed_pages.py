"""Reading only the pages a list names in the Rwandan Gazette's files (rwanda.read_listed): they are added
to what is stored, which is never read again or replaced, and no page past the budget is sent."""

import json

import pytest
from test_cloud_read import Reader, Store, pdf

from ingestion import rwanda, scan_job

SOURCE = "sources/rw/rlrc-laws/aaa.pdf"
READING = "readings/rw/docai/aaa.json"


def quiet(message):
    pass


def listed(pages, sha="aaa"):
    return {"sha256": sha, "source": "rlrc-laws", "pages": pages}


def test_listed_pages_join_the_stored_reading_and_nothing_stored_is_replaced():
    old = {
        "sha256": "aaa",
        "reader": "layout",
        "version": {},
        "pages": {"2": {"nodes": ["old"]}},
        "layout": ["x"],
    }
    store = Store({SOURCE: pdf(4), READING: json.dumps(old).encode()})
    result = rwanda.read_listed(store, "layout", [listed([1, 2, 4])], 3, quiet, Reader(), group_size=1)
    assert result == {"pages_read": 2, "pages_sent": 2, "failed": [], "stopped": None}
    kept = json.loads(store.objects[READING])
    assert kept["pages"] == {"2": {"nodes": ["old"]}, "1": {"nodes": ["read"]}, "4": {"nodes": ["read"]}}
    assert kept["layout"] == ["x"] and [r["pages"] for r in kept["runs"]] == [[1], [4]]
    assert rwanda.read_listed(store, "layout", [listed([1, 2, 4])], 3, quiet, Reader())["pages_sent"] == 0


def test_the_budget_stops_before_a_page_is_sent_and_a_bad_file_does_not_stop_the_rest():
    store = Store({SOURCE: pdf(4), SOURCE.replace("aaa", "bbb"): pdf(1)})
    result = rwanda.read_listed(
        store, "ocr", [listed([2], "bbb"), listed([1, 2, 3])], 2, quiet, Reader(), group_size=2
    )
    assert result["pages_read"] == 2 and "budget" in result["stopped"]
    assert [f["sha256"] for f in result["failed"]] == ["bbb"]
    assert sorted(json.loads(store.objects["readings/rw/ocr/aaa.json"])["pages"]) == ["1", "2"]


def test_the_job_reads_a_list_of_pages_only_within_its_approved_budget(monkeypatch):
    work = {"approval": {"max_pages": 2}, "pages": 2, "files": [listed([1, 3])]}
    store = Store({SOURCE: pdf(3), rwanda.WORKLIST: json.dumps(work).encode()})
    monkeypatch.setattr(scan_job.corpus_store, "open_store", lambda: store)
    monkeypatch.setattr(
        "ingestion.readers.DocAIReader", lambda: type("R", (Reader,), {"preflight": lambda s: None})()
    )
    monkeypatch.setenv("SCAN_READER", "layout")
    monkeypatch.setenv("SCAN_COUNTRY", "rw")
    assert scan_job.main() == 0
    assert sorted(json.loads(store.objects[READING])["pages"]) == ["1", "3"]
    store.objects[rwanda.WORKLIST] = json.dumps({**work, "pages": 1}).encode()
    with pytest.raises(SystemExit):
        scan_job.main()
