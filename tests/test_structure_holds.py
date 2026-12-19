"""A structural contradiction removes the assertion, never the approved words."""

import json

import pytest
from fastapi.testclient import TestClient
from test_v1_text import UNITS, WORK, publish_act, withdraw
from test_workbench import ACT, approve, confirm_details, flag_id, save, signed_in
from test_workbench import world as world

from api.site import create_site_app
from api.v1 import create_v1_app
from exports.release import write_release
from exports.verify import release_available
from rights import structure_holds as holds
from rights.policy import public_corpus
from workbench.structure_edits import corrected


def record(version, keys):
    holds.record(keys, command="save", document=WORK, version=version.id, actor="reviewer", reason="source")


@pytest.fixture
def policy(tmp_path, monkeypatch):
    path = tmp_path / "local-holds.json"
    path.write_text("[]")
    monkeypatch.setenv(holds.SETTING, str(path))
    return path


def test_relink_does_not_publish_draft_or_rewrite_existing_text(policy, store, tmp_path):
    units = [
        UNITS[0],
        {"kind": "paragraph", "text": "Arrangement of Sections"},
        {"kind": "list_item", "marker": "1.", "text": "Loans"},
        *UNITS[1:],
    ]
    prior = []

    def capture(text):
        prior.append(text)
        return text

    _, version, nodes = publish_act(store, units, correction=capture)
    entry = next(n for n in nodes.values() if n.kind == "contents_entry")
    assert entry.target_node_id == nodes["sec_1"].id
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    url = f"/versions/{version.id}/structure"
    raw = store.load()
    write_release(raw, tmp_path, "2026-10-05", "ng")
    original = tmp_path / "2026-10-05/ng/corpus"
    assert release_available(original, store)
    before = client.get(url)
    assert entry.target_node_id in before.text
    draft = corrected(prior[0], [{"unlink_entry": entry.locator}])
    with pytest.raises(ValueError, match="linked printed"):
        corrected(prior[0], [{"unlink_entry": "sec_1"}])
    keys = holds.pending(WORK, "en", prior[0], draft, version.id)
    assert len(keys) == 1
    record(version, holds.pending(WORK, "fr", prior[0], draft, version.id))
    assert client.get(url).json() == before.json()
    record(version, keys)
    record(version, keys)
    assert len(json.loads(policy.read_text())) == 2
    other = version.model_copy(update={"id": "ver_another"})
    assert not holds.applies(holds.snapshot(), other)
    other_nodes = [n.model_copy(update={"version_id": other.id}) for n in nodes.values()]
    assert holds.project(holds.snapshot(), [other], other_nodes) == other_nodes
    page = client.get(url, headers={"If-None-Match": before.headers.get("etag", "none")})
    assert page.status_code == 200
    assert next(n for n in page.json()["items"] if n["id"] == entry.id)["target_node_id"] is None
    assert next(n for n in public_corpus(raw).structure if n.id == entry.id).target_node_id is None
    assert next(n for n in store.load().structure if n.id == entry.id).target_node_id == entry.target_node_id
    assert client.get(f"/versions/{version.id}/text").content == version.canonical_text.encode()
    assert not release_available(original, store)
    write_release(raw, tmp_path, "2026-10-06", "ng")
    assert release_available(tmp_path / "2026-10-06/ng/corpus", store)


def test_quote_is_denied_before_approval_but_other_links_and_words_remain(policy, store, tmp_path):
    prior = []

    def capture(text):
        prior.append(text)
        return text

    units = [
        {"kind": "paragraph", "text": s}
        for s in (
            "1. Citation.",
            "2. Replace the old provision.",
            "3. Quoted text.",
            "(1) A list.",
            "4. Still quoted.",
            "5. Application.",
        )
    ]
    _, version, nodes = publish_act(store, units, correction=capture)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    reader = TestClient(create_site_app(store, tmp_path))
    bad = nodes["sec_3"].id
    good = nodes["sec_5"].id
    assert client.get(f"/anchors/{bad}").is_success
    draft = corrected(prior[0], [{"scope": "quotation", "first": "sec_3", "last": "sec_4"}])
    record(version, holds.pending(WORK, "en", prior[0], draft, version.id))
    assert client.get(f"/anchors/{bad}").status_code == 503
    from test_mcp import rpc

    from api.main import create_app

    answer = rpc(
        TestClient(create_app(store, tmp_path)),
        "tools/call",
        {"name": "get_anchor", "arguments": {"anchor_id": bad}},
    )
    assert answer.status_code == 503 and bad not in answer.text and "Quoted text" not in answer.text
    assert "result" not in answer.json()
    assert client.get(f"/anchors/{good}").is_success
    result = reader.get(f"/sources/{WORK}/text").json()
    assert result["canonical_text"] == version.canonical_text
    assert good in str(result["nodes"]) and bad not in str(result["nodes"])
    assert "sec_2__quot" not in str(result)
    assert all(not n.locator.startswith("sec_3") for n in public_corpus(store.load()).structure)
    saved_policy = policy.read_bytes()
    policy.write_text("damaged")
    assert client.get(f"/anchors/{good}").status_code == 503
    assert reader.get(f"/sources/{WORK}/text").json()["canonical_text"] == version.canonical_text
    policy.write_bytes(saved_policy)
    withdraw(store)
    gone = client.get(f"/anchors/{bad}")
    unknown = client.get("/anchors/anc_no-such-anchor")
    assert gone.status_code == unknown.status_code == 404
    assert gone.json()["detail"] == unknown.json()["detail"]


def test_inflight_structure_cannot_escape_after_a_denial(policy, store, tmp_path, monkeypatch):
    from api.catalogue import LegacyCatalogue

    _, version, nodes = publish_act(store, UNITS)
    get_structure = LegacyCatalogue.structure

    def race(*args, **kwargs):
        page = get_structure(*args, **kwargs)
        policy.write_text("invalid")
        return page

    monkeypatch.setattr(LegacyCatalogue, "structure", race)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    response = client.get(f"/versions/{version.id}/structure")
    assert response.status_code == 503 and nodes["sec_1"].id not in response.text


def test_saving_an_explicit_quotation_records_denials_only_after_valid_preview(world, monkeypatch, policy):
    monkeypatch.setenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS", ACT)
    editor = signed_in(world, "reviewer@example.org")
    assert save(editor, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}}).is_success
    units = [
        {"kind": "paragraph", "text": s}
        for s in ("2. Replace the old provision.", "3. Quoted text.", "4. Still quoted.", "5. Application.")
    ]
    assert save(editor, page=2, units=units).is_success
    assert confirm_details(editor).is_success
    assert approve(signed_in(world, "approver@example.org")).is_success
    from datetime import UTC, datetime

    from workbench.store import publication_status

    proof = {"revision": 1, "language": "en"}
    with world[0].engine.begin() as db:
        db.execute(
            publication_status.insert().values(
                document_id=ACT,
                work=ACT,
                jurisdiction="ng",
                details="public",
                text="public",
                reason="",
                run_id=1,
                updated_at=datetime.now(UTC),
                publication_evidence={"versions": {"ver_1": proof, "ver_2": proof}},
            )
        )
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    claim = editor.post("/api/claims/" + ACT, json={"label": "hold-test", "task": "review"}).json()
    editor.headers["X-Claim-Token"] = claim["token"]
    path = f"/api/documents/{ACT}/structure"
    body = {
        "base": editor.get(path).json()["base"],
        "reason": "These are the words inserted in the earlier law",
        "operations": [{"scope": "quotation", "first": "sec_3", "last": "sec_4"}],
    }
    assert editor.post(path + "/preview", json=body).status_code == 409
    with world[0].engine.begin() as db:
        db.execute(publication_status.update().values(publication_evidence={"versions": {"ver_1": proof}}))
    preview = editor.post(path + "/preview", json=body)
    assert preview.is_success, preview.text
    result = preview.json()
    assert result["structural_denials"] == 2 and result["denial_enabled"]
    command = body | {k: result[k] for k in ("command", "comparison")}
    assert editor.post(path, json=command | {"comparison": "changed"}).status_code == 409
    assert not holds.snapshot()
    policy.write_text("bad")
    assert editor.post(path, json=command).status_code == 503
    policy.write_text("[]")
    assert editor.post(path, json=command).is_success
    assert len(holds.snapshot()) == 2 and ACT not in policy.read_text()
    assert editor.post(path, json=command).is_success
    assert len(holds.snapshot()) == 2
    url = path + "/holds"
    first = editor.get(url).json()["items"][0]
    assert first["version"] == "ver_1"
    ask = {"action": "request", "event": first["id"], "reason": "Checked printed page"}
    assert editor.post(url, json=ask).is_success
    assert editor.post(url, json=ask).status_code == 409
    assert len(holds.snapshot()) == 2
    pending = next(i for i in editor.get(url).json()["items"] if i["action"] == "request")
    confirm = dict(action="reinstate", event=pending["id"], reason="Verified against original")
    assert editor.post(url, json=confirm).status_code == 403
    second = signed_in(world, "approver@example.org")
    assert second.post(url, json=confirm).is_success
    assert second.post(url, json=confirm).status_code == 409
    assert len(holds.snapshot()) == 1


def test_buffered_response_rechecked_at_service_boundary(policy):
    from starlette.responses import PlainTextResponse

    from api.structure_guard import StructureGuard

    async def endpoint(scope, receive, send):
        await PlainTextResponse("obsolete target")(scope, receive, send)

    async def buffer(scope, receive, send):
        messages = []

        async def keep(message):
            messages.append(message)

        await StructureGuard(endpoint)(scope, receive, keep)
        policy.write_text("invalid")
        for message in messages:
            await send(message)

    response = TestClient(StructureGuard(buffer, transport=True)).get("/")
    assert response.status_code == 503 and "obsolete" not in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "temporarily_unavailable"
    assert response.json()["request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize("profile", ["classic", "2026"])
@pytest.mark.parametrize("change", ["deny", "expired"])
def test_last_tool_check_after_encoding(store, tmp_path, monkeypatch, policy, profile, change):
    import time
    from types import SimpleNamespace

    from test_mcp import rpc, rpc26

    from api import mcp
    from api.main import create_app

    publish_act(store, UNITS)
    client = TestClient(create_app(store, tmp_path))
    now = time.monotonic()
    monkeypatch.setattr(mcp, "time", SimpleNamespace(monotonic=lambda: now))
    original = mcp._result

    def race(*args):
        nonlocal now
        result = original(*args)
        if change == "deny":
            policy.write_text("invalid")
        else:
            now += 11
        return result

    monkeypatch.setattr(mcp, "_result", race)
    call = rpc if profile == "classic" else rpc26
    response = call(client, "tools/call", {"name": "get_coverage", "arguments": {}}, id_="request-a")
    assert response.status_code == 503, response.text[:200]
    payload = response.json()
    assert "result" not in payload and payload["id"] == "request-a"
    assert payload["error"]["data"]["code"] == "temporarily_unavailable"
    assert payload["error"]["data"]["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"
