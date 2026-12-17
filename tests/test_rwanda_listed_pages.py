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


def test_a_listed_text_whose_heading_is_not_known_keeps_its_page_before_the_next_text(tmp_path, monkeypatch):
    """An RLRC file named in LISTED_TEXT_ENDS: its listed text (a heading the openings do not know) is its
    first page, and the ordinance whose heading they know follows; both are documents."""
    sha = next(iter(rwanda.LISTED_TEXT_ENDS))
    url = "https://www.rlrc.gov.rw/4.1.11._ORDONNANCE_NO_21_130_DU_05_9_1949_SUR_LES_WIDGETS.pdf"
    monkeypatch.setattr(rwanda, "STAGING", tmp_path)
    ledger = rwanda.Ledger(tmp_path / "sync-ledger.json")
    ledger.data["items"][f"rlrc-laws:{url}"] = {
        "source": "rlrc-laws",
        "url": url,
        "listed": {"name": url.rsplit("/", 1)[-1], "folder": "Domestic_laws/Repealed_laws/4._Criminal"},
        "sha256": sha,
        "stored": "gs://bucket/x.pdf",
    }
    ledger.save()
    folder = tmp_path / "sources" / "rlrc-laws"
    folder.mkdir(parents=True)
    (folder / f"{sha}.pdf").write_bytes(b"%PDF-1.4")
    (folder / f"{sha}.json").write_text('{"retrieved_at": "2026-01-01T00:00:00Z", "bytes": 8}')
    body = "Le fabricant tient le registre des objets et le garde pour les agents de la commune du lieu."
    texts = {
        1: [
            "Ordonnance n\u00b0 21/130 du 5 septembre n\u00ba van 5 1949 sur les objets",
            "Article 1.",
            body,
            body,
        ],
        2: [
            "ORDONNANCE N\u00b0 21/164 DU 16 MAI 1949 SUR LES REGISTRES.",
            "Vu la loi ;",
            "Article 1.",
            body,
            body,
        ],
    }
    split = [
        {
            "page": number,
            "width": 595.0,
            "height": 842.0,
            "layout": "single",
            "columns": [
                {
                    "language": "fr",
                    "x0": 60.0,
                    "x1": 530.0,
                    "lines": [
                        {"text": text, "x0": 70.0, "x1": 500.0, "y0": 100.0 + 20 * n, "y1": 111.0 + 20 * n}
                        for n, text in enumerate(lines)
                    ],
                }
            ],
            "furniture": [],
        }
        for number, lines in texts.items()
    ]
    layer = [{"words": [], "width": 595.0, "height": 842.0} for _ in split]
    monkeypatch.setattr(rwanda.gazette_layout, "text_layer", lambda p: layer)
    monkeypatch.setattr(rwanda.ruled_tables, "document_tables", lambda *a: {})
    monkeypatch.setattr(rwanda.ruled_tables, "image_pages", lambda p: set())
    monkeypatch.setattr(rwanda.rw_gazette, "split_issue", lambda *a: split)
    monkeypatch.setattr(rwanda, "rlrc_index", lambda: ({}, None))
    collection = rwanda.LocalCollection(tmp_path / "collection")
    rwanda.prepare_selection(
        {"items": list(ledger.data["items"])}, log=lambda m: None, collection=collection, store=None
    )
    found = {d["id"]: d["pages"] for d in collection.manifest()["documents"]}
    assert sorted(found.values()) == [[1, 1], [2, 2]] and "rw-ordinance-21-164-1949-fr" in found
