"""A local Ask catalogue must serve precisely the published versions that were copied."""

from rights.policy import decide, told_rights
from scripts import ask_copy


def test_copy_recovers_version_ids_only_for_public_text_with_the_reviewed_hash(
    cleared, monkeypatch, tmp_path
):
    import json

    source = cleared.sources[0]
    version = cleared.versions[0]
    record = told_rights(cleared.rights[0])
    assert "approved_versions" not in record
    monkeypatch.setattr(ask_copy, "HOME", tmp_path)

    def write(name, payload):
        (tmp_path / f"{source.id}.{name}.json").write_text(json.dumps(payload))

    write("rights", {"record": record, "decision": {"full_text": True}})
    write(
        "text",
        {"text": version.model_dump(mode="json"), "canonical_text": version.canonical_text, "nodes": []},
    )

    def copied():
        return next(ask_copy.batches([source.model_dump(mode="json")], cleared))

    got = copied()
    assert decide(got.rights[0], got.versions[0]).full_text
    assert got.rights[0].approved_versions == [version.id]
    write(
        "rights",
        {"record": record | {"approved_content_hashes": ["0" * 64]}, "decision": {"full_text": True}},
    )
    assert not copied().rights[0].approved_versions
    write("rights", {"record": record, "decision": {"full_text": False}})
    assert not copied().rights[0].approved_versions
