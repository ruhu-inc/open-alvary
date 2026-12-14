"""The whole-corpus structure check (workbench.structure_check; G3 and G4 of the structure-rules plan of
2026-12-14): every document built as publishing builds it, and two runs compared before a rules release.
The reading is test_workbench's invented one; no official text is used."""

import json

import pytest
from test_workbench import ACT, reading

from workbench import admin, content, publication, structure_check
from workbench.store import Store, connect


def world(tmp_path, held=False):
    folder = tmp_path / "collections"
    folder.mkdir()
    (folder / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    library = content.Library(folder)
    if held:  # as a collection marks a text that cannot be published as it stands
        own = library.act
        library.act = lambda act_id: {**own(act_id), "text_held": {"note": "held for the test"}}
    return store, library


def rows(store, library, shard=(0, 1)):
    return list(structure_check.run(store, library, shard))


def approve(store, library):
    """Confirmed Details and an approval bound to what publishing builds now."""
    store.save_details(
        ACT, 0, "rev@example.org", details={"identity.type": "act"}, absent={}, status="confirmed"
    )
    record = store.latest_details(ACT)
    final = content.final_pages(library.reading(ACT), store.latest_pages(ACT))
    built = publication.build(publication.as_confirmed(library.act(ACT), store), final)
    store.record_approval(
        ACT,
        0,
        "approver@example.org",
        decision="approved",
        content_sha256=content.content_sha256(final),
        details_sha256=content.details_sha256(record, None),
        text_sha256=built.text_sha256,
        structure_sha256=built.structure_sha256,
        serialization_profile=built.profile_id,
        structure_rules=built.rules_id,
        rights_basis="TEST-1",
        materials={},
    )


def test_each_document_is_built_as_publishing_builds_it(tmp_path):
    store, library = world(tmp_path)
    [found] = rows(store, library)
    final = content.final_pages(library.reading(ACT), {})
    built = publication.build(publication.as_confirmed(library.act(ACT), store), final, library.reading(ACT))
    assert found["id"] == ACT and found["jurisdiction"] == "ng"
    assert found["filed_type"] == found["built_type"] == "act"
    assert (found["rules"], found["profile"]) == (built.rules_id, built.profile_id)
    assert (found["text_sha256"], found["structure_sha256"]) == (built.text_sha256, built.structure_sha256)
    assert found["issues"] == sorted(
        ([i.level, i.code, i.page, i.unit] for i in built.issues), key=structure_check.issue_order
    )
    assert found["approved"] is False and "publishes" not in found


def test_an_approval_that_covers_the_text_publishes_and_one_whose_text_changed_does_not(tmp_path):
    store, library = world(tmp_path)
    approve(store, library)
    [found] = rows(store, library)
    assert found["approved"] is True and found["publishes"] == "ok"
    # The approval binds the text and structure built then: another binding is not covered.
    head = dict(store.approvals(ACT)[0])
    for key in ("id", "act_id", "revision", "author", "created_at"):
        head.pop(key, None)
    store.record_approval(ACT, 1, "approver@example.org", **{**head, "structure_rules": "another-rules-1"})
    [again] = rows(store, library)
    assert again["approved"] is True and again["publishes"] == "not_covered"


def test_a_held_text_is_never_counted_as_publishing(tmp_path):
    store, library = world(tmp_path, held=True)
    approve(store, library)
    [found] = rows(store, library)
    assert found["publishes"] == "held"


def test_the_shards_cover_every_document_once():
    ids = [f"zz-act-{n}" for n in range(200)]
    parts = [{i for i in ids if structure_check.shard_of(i, 7) == k} for k in range(7)]
    assert sorted(i for part in parts for i in part) == sorted(ids)
    assert all(parts)
    assert structure_check.shard_from("2/7") == (2, 7)
    with pytest.raises(ValueError):
        structure_check.shard_from("7/7")


def test_a_run_is_written_once_and_read_back_from_its_parts(tmp_path):
    out = tmp_path / "before"
    first = [{"id": "zz-a", "rules": "x"}]
    second = [{"id": "zz-b", "rules": "y"}]
    structure_check.write(first, str(out), (0, 2))
    structure_check.write(second, str(out), (1, 2))
    assert set(structure_check.load(str(out))) == {"zz-a", "zz-b"}
    with pytest.raises(FileExistsError):
        structure_check.write(first, str(out), (0, 2))
    structure_check.write(first, str(tmp_path / "twice" / ""), (0, 2))
    structure_check.write(first, str(tmp_path / "twice" / ""), (1, 2))
    with pytest.raises(ValueError, match="appears twice"):
        structure_check.load(str(tmp_path / "twice"))


def doc(act_id, rules="ng-federal-act-1", structure="s1", publishes="ok", issues=()):
    return {
        "id": act_id,
        "jurisdiction": "zz",
        "rules": rules,
        "profile": "oa-text-1",
        "text_sha256": "t",
        "structure_sha256": structure,
        "issues": [list(i) for i in issues],
        "approved": publishes is not None,
        **({"publishes": publishes} if publishes else {}),
    }


def test_the_same_corpus_twice_passes():
    before = {"a": doc("a"), "b": doc("b", rules=None, publishes=None)}
    found = structure_check.compare(before, json.loads(json.dumps(before)))
    assert found["passes"] and found["summary"]["unexpected"] == 0


def test_a_change_to_a_document_of_the_live_rules_stops_the_release():
    before = {"a": doc("a", issues=[("warning", "repeated_provision", 3, 1)])}
    after = {"a": doc("a", issues=[("warning", "repeated_provision", 3, 1), ("warning", "x", None, None)])}
    found = structure_check.compare(before, after, new_rules=["zz-act-1"])
    assert not found["passes"]
    [entry] = found["unexpected"]
    assert entry["fields"] == ["issues"] and entry["issues_new"] == [("warning", "x", None, None)]


def test_the_documents_a_new_rules_id_reads_may_change():
    before = {"a": doc("a", rules=None, publishes=None), "b": doc("b")}
    after = {"a": doc("a", rules="zz-act-1", structure="s2", publishes=None), "b": doc("b")}
    found = structure_check.compare(before, after, new_rules=["zz-act-1"])
    assert found["passes"] and [e["id"] for e in found["expected"]] == ["a"]


def test_an_approval_that_stops_publishing_stops_the_release_unless_listed_out_of_date():
    before = {"a": doc("a", rules="zz-act-1")}
    after = {"a": doc("a", rules="zz-act-1", structure="s2", publishes="not_covered")}
    stopped = structure_check.compare(before, after, new_rules=["zz-act-1"])
    assert not stopped["passes"] and stopped["lapses"] == [
        {"id": "a", "after": "not_covered", "listed": False}
    ]
    allowed = structure_check.compare(before, after, new_rules=["zz-act-1"], out_of_date={"a"})
    assert allowed["passes"]


def test_a_new_key_lists_the_approved_documents_of_its_type_and_alias():
    rows_ = {
        "a": {"id": "a", "jurisdiction": "ug", "approved": True, "confirmed_type": "statutory_instrument"},
        "b": {"id": "b", "jurisdiction": "ug", "approved": False, "confirmed_type": "instrument"},
        "c": {"id": "c", "jurisdiction": "tz", "approved": True, "confirmed_type": "instrument"},
        "d": {"id": "d", "jurisdiction": "ug", "approved": True, "confirmed_type": "act"},
    }
    found = structure_check.switches(rows_, [("ug", "instrument")])
    assert found == [{"key": "ug/instrument", "id": "a", "confirmed_type": "statutory_instrument"}]


def test_compare_from_the_command_line_needs_no_database(tmp_path, capsys):
    before, after = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
    before.write_text(json.dumps(doc("a")) + "\n")
    after.write_text(json.dumps(doc("a", structure="s2")) + "\n")
    assert admin.main(["structure-check", "compare", str(before), str(before)]) == 0
    assert admin.main(["structure-check", "compare", str(before), str(after)]) == 1
    printed = capsys.readouterr().out.splitlines()
    assert json.loads(printed[-1]) == {
        "unexpected": {
            "id": "a",
            "fields": ["structure_sha256"],
            "rules": ["ng-federal-act-1", "ng-federal-act-1"],
        }
    }


def test_run_from_the_command_line_writes_one_row_a_document(tmp_path, monkeypatch, capsys):
    store, library = world(tmp_path)
    approve(store, library)
    monkeypatch.setenv("ALVARY_REVIEW_DATABASE_URL", f"sqlite:///{tmp_path / 'workbench.db'}")
    monkeypatch.setattr(content, "Library", lambda: library)
    out = tmp_path / "run.jsonl"
    assert admin.main(["structure-check", "run", "--out", str(out), "--shard", "0/1"]) == 0
    said = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (said["rows"], said["approved"], said["publishes_ok"]) == (1, 1, 1)
    assert [r["id"] for r in structure_check.load(str(out)).values()] == [ACT]
    assert admin.main(["structure-check", "run", "--out", str(out), "--shard", "0/1"]) == 1  # never replaced
