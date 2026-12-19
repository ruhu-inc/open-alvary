"""Opt-in approval ordering with a real workbench and two invented source files."""

import json

import pytest
import test_workbench as forms
from test_publish import both_decisions as both_decisions
from test_publish import decisions as decisions
from test_workbench import ACT, confirm_details, flag_id, reading, save, shown, signed_in
from test_workbench import world as world


def sibling(world, tmp_path, monkeypatch):
    _, library = world
    other = ACT + "-second"
    doc = library.listed(ACT)
    second = doc | {"id": other, "work": ACT}
    library._index[other] = second
    library._documents.append(second)
    library._places[other] = library._places[ACT]
    (tmp_path / f"{other}.reading.json").write_text(json.dumps(reading()))
    sources = {ACT: "7" * 64, other: "8" * 64}
    monkeypatch.setattr(
        library,
        "provenance",
        lambda d: {
            "sha256": sources[d],
            "url": "https://example.org/" + d,
            "retrieved_at": "2026-01-01T00:00:00Z",
        },
    )
    return other, sources


def prepare(world, tmp_path, monkeypatch):
    store, _ = world
    other, sources = sibling(world, tmp_path, monkeypatch)
    monkeypatch.setenv("ALVARY_READING_CHOICE_WORKS", ACT)
    editor = signed_in(world, "reviewer@example.org")
    signer = signed_in(world, "approver@example.org")
    path = "/api/documents/"

    def preview(name, n, **values):
        url = path + name
        monkeypatch.setattr(forms, "ACT", name)
        page = signer.get(url).json()
        body = {
            "shown": shown(signer),
            "decision": "approved",
            "expected_revision": n,
            "materials": forms.MATERIALS,
            "rights_basis": "s.3(b)",
            "comparison": page["comparison"],
            **values,
        }
        response = signer.post(url + "/approval/preview", json=body)
        return response, body | response.json()

    def sign(name, n, **values):
        previewed, body = preview(name, n, **values)
        assert previewed.is_success, previewed.text
        result = signer.post(path + name + "/approval", json=body)
        assert result.is_success, result.text
        assert signer.post(path + name + "/approval", json=body).json()["replayed"]
        return store.approvals(name)[0]

    for i, name in enumerate((ACT, other)):
        monkeypatch.setattr(forms, "ACT", name)
        assert save(editor, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}}).is_success
        assert save(editor, page=2, units=[{"kind": "paragraph", "text": f"2. Citation {i}."}]).is_success
        if not i:
            assert confirm_details(
                editor,
                **{
                    "publication.kind": "gazette",
                    "publication.name": "Example Gazette",
                    "publication.url": "https://example.org/act",
                },
            ).is_success
    return sign, preview, editor, signer, other, sources


def test_stale_sibling_preview_and_ordinary_signature(world, tmp_path, monkeypatch):
    sign, preview, editor, signer, other, sources = prepare(world, tmp_path, monkeypatch)
    path = "/api/documents/"
    assert signer.get(path + ACT).json()["reading_choice"]["others"] == []
    one = sign(ACT, 0)
    assert preview(other, 0)[0].status_code == 422
    two = sign(other, 0, independent_reading=True, reading_reason="Separate source")
    assert two["reading_choice"]["independent"]
    assert signer.get(path + ACT).json()["reading_choice"]["ordinary"] == other
    assert preview(ACT, 1, open_reading=True)[0].status_code == 422
    explicit = {"open_reading": True, "reading_reason": "Checked both originals"}
    _, stale = preview(ACT, 1, **explicit)
    sign(other, 1)
    assert signer.post(path + ACT + "/approval", json=stale).status_code == 409
    sign(ACT, 1)
    panel = signer.get(path + ACT).json()["reading_choice"]
    assert panel["ordinary"] == other and panel["rank"] == one["id"]
    preferred = sign(ACT, 2, **explicit)
    assert preferred["reading_choice"]["proposed"] == ACT
    assert signer.get(path + other).json()["reading_choice"]["ordinary"] == ACT
    with monkeypatch.context() as off:
        off.delenv("ALVARY_READING_CHOICE_WORKS")
        assert preview(ACT, 3)[0].status_code == 409
    sources[ACT] = "9" * 64
    assert not signer.get(path + ACT).json()["approved"]
    sources[other] = ""
    assert signer.get(path + ACT).json()["reading_choice"]["unavailable"]
    assert signer.post(
        path + ACT + "/approval", json={"decision": "revoked", "expected_revision": 3}
    ).is_success


def test_damaged_order_refuses_activation_after_applying_a_revocation(store, tmp_path, both_decisions):
    import pytest
    from test_publish import Collection

    from operations.publish import Refused

    c = Collection(tmp_path)
    c.add("a", "rw-first")
    c.add("b", "rw-second")
    c.run(store)
    c.docs["a"].update(approved=False, decision="revoked")
    state = c.state

    def broken(act, text=False):
        now = state(act, text)
        if act["id"] == "b":
            now["head"]["reading_choice"] = {"reading": "missing-order", "open": False}
            now["approvals"] = [now["head"]]
        return now

    c.state = broken
    with pytest.raises(Refused, match="preference history"):
        c.run(store)
    visible = {r.source_id for r in store.load().rights if r.approved_content_hashes}
    assert "rw-first" not in visible and "rw-second" in visible


def test_legacy_projection_and_annex_cannot_become_a_main():
    from datetime import UTC, date, datetime
    from types import SimpleNamespace

    import pytest

    from api.catalogue import SourceUnavailable, legacy_preference
    from api.reader import choice_key, choice_scope, reader_text

    day = date(2026, 1, 1)

    def version(key, role, start):
        return SimpleNamespace(
            id=key,
            content_hash=key,
            raw_hash=key,
            prior_version_id=None,
            language="en",
            component_role=role,
            component_key="annex" if role else None,
            effective_from=start,
            effective_until=None,
            retrieved_at=datetime(2025, 1, 1, tzinfo=UTC),
            content_verified_at=None,
        )

    a = version("a", None, day)
    b = version("b", None, date(2027, 1, 1))
    annex = version("x", "annex", date(2027, 2, 1))
    preferences = {choice_scope(a): [choice_key(b.id), choice_key(a.id)]}
    for values in ([a, b, annex], [annex, b, a]):
        assert reader_text(values, preferences=preferences)[0] == b
        assert legacy_preference(values, None, day) == ("a", "in_force_today")
        with pytest.raises(SourceUnavailable):
            legacy_preference(values, preferences, day)
    assert legacy_preference([a, annex], preferences, day) == ("a", "in_force_today")
    with pytest.raises(SourceUnavailable):
        legacy_preference([annex], preferences, day)
    assert reader_text([annex], preferences=preferences)[0] is None
    assert reader_text([annex], version_id="x", preferences=preferences)[0] == annex
    assert reader_text([annex], preferences=preferences, component=True)[0] == annex
    b.effective_from = None
    assert legacy_preference([a, b], preferences, day) == (None, "dates_unknown")


def test_private_lineage_cannot_be_rewritten_by_a_later_approval():
    from types import SimpleNamespace

    from api.store import Conflict
    from operations.activation import _check_derivations, check_new_derivations

    nodes = {
        k: SimpleNamespace(
            source_id="ng", language="en", component_role=None, component_key=None, prior_version_id=None
        )
        for k in "abc"
    }
    _check_derivations(nodes, {"c": ["a", "b"]})
    nodes["a"].prior_version_id = "c"
    with pytest.raises(Conflict, match="Cyclic"):
        _check_derivations(nodes, {"c": ["a", "b"]})
    nodes["a"].prior_version_id = None
    nodes["a"].language = "fr"
    with pytest.raises(Conflict, match="unrelated"):
        _check_derivations(nodes, {"c": ["a", "b"]})
    proposal = {"key": {"groups": {"scope": {"eligible": [{"version": "c", "parents": ["a", "b"]}]}}}}
    with pytest.raises(Conflict, match="issued"):
        check_new_derivations({}, proposal, nodes)
    with pytest.raises(Conflict, match="prior activation"):
        check_new_derivations({}, proposal, {"a": nodes["a"]})


def test_lineage_restrictions_never_grant_permissions_or_reuse_a_prior_snapshot(tmp_path, monkeypatch):
    from rights.lineage import restrictions

    policy = tmp_path / "restrictions.json"
    monkeypatch.setenv("ALVARY_LINEAGE_RESTRICTIONS_FILE", str(policy))
    assert restrictions().closed
    for invalid in [
        "{}",
        "[]",
        "null",
        "broken",
        '{"deny_reference":[],"deny_reference":[],"deny_comparison":[]}',
        '{"deny_reference":[" "],"deny_comparison":true}',
    ]:
        policy.write_text(invalid)
        assert not restrictions().reference("one") and not restrictions().comparison("two")
    policy.write_text(json.dumps({"deny_reference": ["one"], "deny_comparison": ["two"]}))
    assert not restrictions().reference("one") and not restrictions().comparison("one")
    assert restrictions().reference("two") and not restrictions().comparison("two")
    policy.unlink()
    assert not restrictions().reference("two")
