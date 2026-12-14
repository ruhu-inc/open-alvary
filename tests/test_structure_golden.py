"""The local golden check (workbench.structure_golden; G2 of the structure-rules plan of 2026-12-14): a fixed
corpus chosen from a whole-corpus run, built from fixed inputs, with no database and no network. Every text
here is invented."""

import json

from test_calibrate import act as sample_act
from test_workbench import ACT, reading

from workbench import admin, structure_check, structure_golden


def baseline(rules_id, count):
    """A whole-corpus run's rows for one rules id: document n has n sections."""
    return {
        f"zz-{rules_id}-{n:04d}": {
            "id": f"zz-{rules_id}-{n:04d}",
            "rules": rules_id,
            "counts": {"section": n},
        }
        for n in range(count)
    }


def test_a_small_rules_id_is_taken_whole_and_a_large_one_by_its_strata():
    rows = {**baseline("small-1", 501), **baseline("large-1", 2000)}
    for n in range(0, 2000, 7):  # some print schedules
        rows[f"zz-large-1-{n:04d}"]["counts"]["schedule"] = 1
    chosen = structure_golden.select(rows)
    assert len(chosen["small-1"]) == 501
    large = chosen["large-1"]
    assert len(large) == len(set(large)) == 500
    assert all(f"zz-large-1-{n:04d}" in large for n in range(1900, 2000))  # the 100 longest
    assert structure_golden.select(rows) == chosen  # the seed is fixed


def test_a_corpus_is_built_from_its_fixed_inputs_the_same_each_time(tmp_path):
    corpus = tmp_path / "golden"
    (corpus / "readings").mkdir(parents=True)
    (corpus / "readings" / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    sample_act(tmp_path / "ke", ["1", "2", "3"])
    (corpus / "samples" / "ke").mkdir(parents=True)
    (corpus / "samples" / "ke" / "invented").mkdir()
    for name in ("layout.json", "ocr.json"):
        (corpus / "samples" / "ke" / "invented" / name).write_text((tmp_path / "ke" / name).read_text())
    document = {"id": ACT, "jurisdiction": "ng", "document_type": "act"}
    entries = [
        {"id": ACT, "set": "live:ng-federal-act-1", "document": document},
        {
            "id": "sample:ke/invented",
            "set": "sample",
            "sample": "ke/invented",
            "rules": "ke-act-1",
            "language": "en",
        },
    ]
    (corpus / "corpus.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    first = list(structure_golden.build(corpus))
    assert [r["id"] for r in first] == [ACT, "sample:ke/invented"]
    assert [r["rules"] for r in first] == ["ng-federal-act-1", "ke-act-1"]
    assert first[1]["counts"]["section"] == 3 and not any("failed" in r for r in first)
    assert list(structure_golden.build(corpus)) == first
    before, after = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
    assert admin.main(["structure-check", "golden", str(corpus), "--out", str(before)]) == 0
    assert admin.main(["structure-check", "golden", str(corpus), "--out", str(after)]) == 0
    assert admin.main(["structure-check", "compare", str(before), str(after)]) == 0
    assert structure_check.load(str(before))[ACT]["structure_sha256"] == first[0]["structure_sha256"]


def test_a_fetch_cut_short_goes_on_where_it_stopped(tmp_path):
    class Library:
        def __init__(self):
            self.read = []

        def act(self, act_id):
            return {"id": act_id, "jurisdiction": "zz"}

        def reading(self, act_id):
            self.read.append(act_id)
            return {"pages": [{"number": 1, "text": f"Invented text of {act_id}."}]}

    rows = baseline("small-1", 3)
    to = tmp_path / "golden"
    (to / "readings").mkdir(parents=True)
    kept = to / "readings" / "zz-small-1-0001.reading.json"
    kept.write_text(json.dumps({"pages": []}))
    library = Library()
    counts = structure_golden.fetch(
        rows, to, library=library, rwanda=tmp_path / "none", samples=tmp_path / "none"
    )
    assert counts == {"live:small-1": 3}
    assert sorted(library.read) == ["zz-small-1-0000", "zz-small-1-0002"]  # the kept one is not read again
    assert json.loads(kept.read_text()) == {"pages": []}
    assert not list((to / "readings").glob("*.partial"))
