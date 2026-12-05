"""The equivalence harness (ingestion.equivalence; design 4.1): two prepared folders compared object by
object without downloading them, the pages of differing readings named, inputs pinned, review states
compared."""

import json

from ingestion import equivalence


def _folder(root, reading_text="1. Short title."):
    (root / "files" / "abc").mkdir(parents=True)
    reading = {"pages": [{"page": 1, "nodes": [{"kind": "paragraph", "text": reading_text}], "flags": []},
                         {"page": 2, "nodes": [{"kind": "paragraph", "text": "2. Same."}], "flags": []}]}  # fmt: skip
    (root / "files" / "abc" / "rw-law-1-en.reading.json").write_text(json.dumps(reading))
    (root / "manifest.json").write_text(json.dumps({"documents": [{"id": "rw-law-1-en"}]}))
    return str(root)


def test_two_folders_alike_are_the_same_and_a_changed_reading_names_its_page(tmp_path):
    a = _folder(tmp_path / "a")
    b = _folder(tmp_path / "b")
    c = _folder(tmp_path / "c", reading_text="1. Another title.")
    assert equivalence.compare_digests(equivalence.digest(a), equivalence.digest(b))["same"]
    found = equivalence.compare_digests(equivalence.digest(a), equivalence.digest(c), pages=True)
    assert not found["same"]
    assert found["objects_differing"] == ["files/abc/rw-law-1-en.reading.json"]
    assert found["pages_differing"] == {"files/abc/rw-law-1-en.reading.json": [1]}
    assert equivalence.main(["compare", a, c]) == 1 and equivalence.main(["compare", a, b]) == 0


def test_an_id_gone_from_the_manifest_is_named(tmp_path):
    a = _folder(tmp_path / "a")
    b = _folder(tmp_path / "b")
    (tmp_path / "b" / "manifest.json").write_text(json.dumps({"documents": [{"id": "rw-law-1-2007-en"}]}))
    found = equivalence.compare_digests(equivalence.digest(a), equivalence.digest(b))
    assert found["ids_only_in_a"] == ["rw-law-1-en"] and found["ids_only_in_b"] == ["rw-law-1-2007-en"]


def test_pinned_inputs_report_what_changed_since():
    class Store:
        def __init__(self):
            self.md5 = {"state/rw/sync-ledger.json": "x", "readings/rw/ocr/a.json": "y"}

        def describe(self, prefix):
            return {k: {"md5": v} for k, v in self.md5.items() if k.startswith(prefix)}

    store = Store()
    pinned = equivalence.pin("rw", store)
    assert equivalence.verify_pin(pinned, store)["unchanged"]
    store.md5["readings/rw/ocr/a.json"] = "z"  # a reading grew in place
    store.md5["readings/rw/ocr/b.json"] = "w"
    found = equivalence.verify_pin(pinned, store)
    assert found["changed"] == {
        "readings/rw/": {
            "added": ["readings/rw/ocr/b.json"],
            "removed": [],
            "changed": ["readings/rw/ocr/a.json"],
        }
    }


def test_review_states_compare_field_by_field():
    before = {"kind": equivalence.STATE, "documents": {"a": {"approved": True, "text_sha256": "1"}}}
    same = json.loads(json.dumps(before))
    after = {"kind": equivalence.STATE, "documents": {"a": {"approved": False, "text_sha256": "2"}, "b": {}}}
    assert equivalence.compare_states(before, same)["same"]
    found = equivalence.compare_states(before, after)
    assert found["differing"] == {"a": ["approved", "text_sha256"]} and found["only_in_b"] == ["b"]


def test_review_state_records_each_checked_pages_fingerprint_and_the_text_publishing_builds(tmp_path):
    from test_workbench import ACT, reading

    from schema.jurisdictions import registry
    from workbench import content
    from workbench.store import Store, connect

    folder = tmp_path / "c"
    folder.mkdir()
    pages = reading()
    (folder / f"{ACT}.reading.json").write_text(json.dumps(pages))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    first = pages["pages"][0]
    store.save_page(ACT, first["page"], 0, "rev@example.org", reading_sha256=content.reading_sha256(first),
                    units=[], status="checked", resolutions={}, comment="")  # fmt: skip
    state = equivalence.review_state(store, content.Library(folder), registry())
    document = state["documents"][ACT]
    assert document["pages"] == {str(first["page"]): content.reading_sha256(first)}
    assert document["approved"] is False and len(document["text_sha256"]) == 64
    again = equivalence.review_state(store, content.Library(folder), registry())
    assert equivalence.compare_states(state, again)["same"]
