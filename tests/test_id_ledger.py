"""The id ledger (ingestion.id_ledger; design 5.1, Phase 1): an id keeps the text it was recorded for,
whatever a later reader or a newly fetched file would make of it."""

import json

import pytest

from ingestion import id_ledger

A = "a" * 64
B = "b" * 64


def doc(doc_id, sha, language="en", pages=(1, 5), **more):
    return {
        "id": doc_id,
        "language": language,
        "pages": list(pages) if pages else [],
        "source_object": f"sources/rw/minijust-gazette/{sha}.pdf",
        "objects": f"files/{sha}/",
        **more,
    }


def ledger_of(*docs):
    return {"documents": {d["id"]: id_ledger.binding(d) for d in docs}}


def test_a_text_takes_back_its_id_and_the_holder_of_that_id_moves_aside():
    """2026-12-05: a fixed reader gave French Order 075/01's text the id 076/01."""
    live_075 = doc("rw-po-075-fr", A, "fr", (71, 75))
    ledger = ledger_of(live_075, doc("rw-po-076-fr", A, "fr", (112, 116)))
    final = [doc("rw-po-076-fr", A, "fr", (71, 75))]  # 075's text, numbered 076 by the new reader
    found = id_ledger.plan(ledger, final)
    assert [(r["from"], r["to"]) for r in found["renames"]] == [("rw-po-076-fr", "rw-po-075-fr")]
    assert found["held"] == ["rw-po-076-fr"]  # 076's own text is not in this preparation


def test_a_different_text_holding_a_ledger_id_moves_aside_under_its_files_fingerprint():
    ledger = ledger_of(doc("rw-law-1-en", A))
    final = [doc("rw-law-1-en", B), doc("rw-law-1-x", A)]  # another file's text took the id
    found = id_ledger.plan(ledger, final)
    moves = {r["from"]: r["to"] for r in found["renames"]}
    assert moves["rw-law-1-x"] == "rw-law-1-en"
    assert moves["rw-law-1-en"] == f"rw-law-1-{B[:8]}-en"  # aside, its language kept last
    assert found["held"] == []


def test_the_same_text_whose_span_changed_keeps_its_id_and_the_change_is_reported():
    """The annex closing-page fix moved a law's last page: same file, language and first page."""
    ledger = ledger_of(doc("rw-law-1-fr", A, "fr", (7, 39)))
    found = id_ledger.plan(ledger, [doc("rw-law-1-fr", A, "fr", (7, 11))])
    assert found["renames"] == [] and found["held"] == []
    shifted = id_ledger.plan(ledger, [doc("rw-law-1-fr", A, "fr", (8, 11))])  # first page moved too
    assert shifted["renames"] == []
    assert shifted["span_changes"] == [{"id": "rw-law-1-fr", "ledger_pages": [7, 39], "pages": [8, 11]}]


def test_the_ledgers_copy_is_kept_where_the_rules_chose_another_file():
    ledger = ledger_of(doc("rw-law-2-en", A))
    rlrc_copy, gazette_copy = doc("rw-law-2-en", B), doc("rw-law-2-en", A)
    found = id_ledger.plan(ledger, [rlrc_copy], pool=[rlrc_copy, gazette_copy])
    (kept,) = found["documents"]
    assert id_ledger.sha_of(kept) == A and kept["other_sources"][0]["objects"] == f"files/{B}/"


class Store:
    def __init__(self, objects=None, refuse=False):
        self.objects = dict(objects or {})
        self.refuse = refuse

    def exists(self, name):
        return name in self.objects

    def get(self, name):
        return self.objects[name]

    def put(self, name, data, content_type, replace=False):
        self.objects[name] = data
        return True

    def get_versioned(self, name):
        return (self.objects[name], "1") if name in self.objects else (None, None)

    def put_if(self, name, data, content_type, version):
        if self.refuse:
            return False
        self.objects[name] = data
        return True


def test_apply_swaps_two_names_in_one_folder_without_losing_either_file():
    ledger = ledger_of(doc("rw-law-1-en", A, pages=(1, 5)), doc("rw-law-2-en", A, pages=(6, 9)))
    p = "collections-x/rw/"
    store = Store(
        {
            id_ledger.name_for("rw"): json.dumps(ledger).encode(),
            f"{p}files/{A}/rw-law-1-en.reading.json": b"text of pages 6-9",
            f"{p}files/{A}/rw-law-2-en.reading.json": b"text of pages 1-5",
        }
    )
    final = [
        doc("rw-law-1-en", A, pages=(6, 9), work="rw-law-1"),
        doc("rw-law-2-en", A, pages=(1, 5), work="rw-law-2"),
    ]
    out = id_ledger.apply(store, "rw", p, final, final, log=lambda m: None)
    assert {d["id"]: d["pages"] for d in out} == {"rw-law-1-en": [1, 5], "rw-law-2-en": [6, 9]}
    assert store.objects[f"{p}files/{A}/rw-law-1-en.reading.json"] == b"text of pages 1-5"
    assert store.objects[f"{p}files/{A}/rw-law-2-en.reading.json"] == b"text of pages 6-9"
    assert all(d["id_ledger"]["why"] for d in out)


def test_without_a_ledger_nothing_changes_and_record_is_a_compare_and_swap():
    final = [doc("rw-law-1-en", A)]
    assert id_ledger.apply(Store(), "rw", "c/rw/", final, final, log=lambda m: None) is final
    store = Store()
    found = id_ledger.record(store, "rw", {"documents": final}, by="owner")
    assert found["added"] == 1 and found["conflicts"] == []
    other = {"documents": [doc("rw-law-1-en", B)]}  # another text under a recorded id
    assert len(id_ledger.record(store, "rw", other, by="owner")["conflicts"]) == 1
    accepted = id_ledger.record(store, "rw", other, by="owner", accept=("rw-law-1-en",))
    assert accepted["updated"] == 1
    assert json.loads(store.objects[id_ledger.name_for("rw")])["documents"]["rw-law-1-en"]["sha"] == B
    with pytest.raises(RuntimeError, match="written by someone else"):
        id_ledger.record(Store(store.objects, refuse=True), "rw", other, by="owner")


def test_a_ledger_text_split_in_two_renames_neither_half_and_is_reported():
    """2026-12-06 proof run: live merged French Orders 109/01 and 110/01 into one text, 110 on pages
    48-79. The fixed reader split it: 109 on 48-52, 110 on 75-79. The half starting on page 48 matched
    the ledger's 110 by its first page, the other kept 110 by its pages, and 110 appeared twice."""
    ledger = ledger_of(doc("rw-po-110-fr", A, "fr", (48, 79)))
    final = [doc("rw-po-109-fr", A, "fr", (48, 52)), doc("rw-po-110-fr", A, "fr", (75, 79))]
    found = id_ledger.plan(ledger, final)
    assert found["renames"] == []
    assert found["held"] == []
    assert found["splits"] == [
        {
            "id": "rw-po-110-fr",
            "ledger_pages": [48, 79],
            "here": [{"id": "rw-po-109-fr", "pages": [48, 52]}, {"id": "rw-po-110-fr", "pages": [75, 79]}],
        }
    ]
    assert sorted(d["id"] for d in found["documents"]) == ["rw-po-109-fr", "rw-po-110-fr"]


def test_apply_refuses_a_plan_that_would_give_one_id_to_two_texts(monkeypatch):
    class Store:
        objects = {id_ledger.name_for("rw"): json.dumps(ledger_of(doc("rw-law-1-en", A))).encode()}

        def exists(self, name):
            return name in self.objects

        def get(self, name):
            return self.objects[name]

        def put(self, *a, **k):
            return True

    final = [doc("rw-law-1-en", A), doc("rw-law-2-en", B)]
    monkeypatch.setattr(
        id_ledger,
        "plan",
        lambda ledger, docs, pool=None: {
            "documents": docs,
            "replaced": [],
            "held": [],
            "span_changes": [],
            "splits": [],
            "renames": [{"from": "rw-law-2-en", "to": "rw-law-1-en", "why": "test", "objects": None}],
        },
    )
    with pytest.raises(RuntimeError, match="rw-law-1-en"):
        id_ledger.apply(Store(), "rw", "collections-x/rw/", final, log=lambda m: None)
