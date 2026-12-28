"""Evidence is reviewed separately from the saved tree or a public withdrawal."""

import pytest
from test_structure_editing import PATH, ready, sign_correction
from test_workbench import ACT, approve, save, shown
from test_workbench import world as world

from workbench import publication
from workbench import structure_inventory as inventory

REQUEST = {"kind": "mixed_language", "first": 1, "last": 2}
DOC = f"/api/documents/{ACT}"


def preview(client, action=REQUEST, reason="Separate the parallel columns on the original."):
    payload = {"base": client.get(PATH).json()["base"], "followup": action, "reason": reason}
    reply = client.post(PATH + "/preview", json=payload)
    assert reply.is_success, reply.text
    data = reply.json()
    return payload | {"command": data["command"], "comparison": data["comparison"]}


def test_scan_includes_cells_notes_and_missing_headings_independently():
    final = [
        {
            "page": 1,
            "units": [
                {
                    "kind": "paragraph",
                    "marker": "1.",
                    "text": "Café.\n“2. Insert.\n3. Another.”\n2. End.",
                    "notes": ["4. Margin"],
                },
                {"kind": "table", "caption": "SCHEDULE A", "rows": [["5. Item", "(a) Alpha"]]},
                {"kind": "heading", "text": "ARTICLE 6"},
            ],
        }
    ]
    markers = inventory.scan(final)
    assert [m["label"] for m in markers] == [
        "4.",
        "1.",
        "2.",
        "3.",
        "2.",
        "SCHEDULE A",
        "5.",
        "(a)",
        "ARTICLE 6",
    ]
    assert [i for i, m in enumerate(markers) if m["quoted"]] == [2, 3]
    text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
    result = inventory.compare(markers, text)
    assert result[6]["detail"] == [0, 0] and result[6]["byte"] is None
    assert result[7]["detail"] == [0, 1] and result[7]["byte"] is None
    for m in result:
        if m["byte"] is not None:
            assert text.serialized.text.encode()[m["byte"] :].decode().startswith(m["label"])


def test_proposed_owner_changes_without_reenumerating(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    before = editor.get(PATH).json()
    markers = before["markers"]
    marker = next(m for m in markers if m["snippet"].startswith("3. This Act"))
    assert marker["status"] == "inside passage" and marker["owner"] == "sec_2"
    assert next(m for m in markers if m["snippet"].startswith("3. A permit"))["quoted"]
    response = editor.post(
        PATH + "/preview",
        json={
            "base": before["base"],
            "reason": "Printed section",
            "operations": [{"start_section": marker["byte"]}],
        },
    )
    new = response.json()["markers"]
    assert [m["byte"] for m in markers] == [m["byte"] for m in new]
    assert new[markers.index(marker)] == marker | {"status": "at boundary", "owner": "sec_3"}
    assert editor.get(PATH).json()["markers"] == markers


def test_preparation_cannot_change_approval_or_tree_but_blocks_new_signature(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    doc = editor.get(DOC).json()
    body = preview(editor)
    other = preview(editor, REQUEST | {"kind": "mixed_instrument"})
    assert editor.post(PATH, json=body | {"reason": "different"}).status_code == 409
    assert editor.post(PATH, json=body | {"operations": []}).status_code == 422
    assert editor.post(PATH, json=body).json() == {"followup_revision": 1, "replayed": False, "open_tasks": 1}
    assert editor.post(PATH, json=body).json()["replayed"]
    assert editor.post(PATH, json=other).status_code == 409
    after = signer.get(DOC).json()
    assert after["approved"] and after["approvals"] == doc["approvals"]
    assert after["text_check"] == doc["text_check"] and after["structure_tasks"] == 1
    queue = editor.get("/api/queue?kind=structure").json()
    assert queue["total"] == 1 and queue["tasks"][0]["id"] == ACT and "columns" not in str(queue)
    assert approve(signer, 1).status_code == 409
    p = {
        "base": editor.get(PATH).json()["base"],
        "reason": "checked",
        "followup": {"kind": "resolve", "revision": 1},
    }
    assert editor.post(PATH + "/preview", json=p).status_code == 403
    assert editor.post(f"/api/claims/{ACT}/release", json={"outcome": "done"}).is_success
    claim = signer.post("/api/claims/" + ACT, json={"label": "second", "task": "review"})
    signer.headers["X-Claim-Token"] = claim.json()["token"]
    assert signer.get(PATH).json()["followups"][0]["pages"] == [1, 2]
    close = preview(signer, p["followup"], "Checked the columns against both originals.")
    assert signer.post(PATH, json=close).json()["open_tasks"] == 0
    assert not any(r["open"] for r in signer.get(PATH).json()["followups"])
    assert signer.get("/api/queue?kind=structure").json()["total"] == 0
    assert sign_correction(signer, 1, shown(signer)).is_success


def test_marker_decision_never_waives_a_task_or_prevents_revocation(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    for kind in ("check_marker", "keep_marker"):
        receipt = preview(editor, {"kind": kind, "indexes": [0]}, "Check this printed list.")
        assert editor.post(PATH, json=receipt).json()["open_tasks"] == 1
    assert editor.get(PATH).json()["followups"][0]["markers"] == editor.get(PATH).json()["markers"][:1]
    monkeypatch.delenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS")
    assert approve(signer, 1).status_code == 409
    assert approve(signer, 1, decision="revoked").is_success


@pytest.mark.parametrize(
    "action",
    [
        REQUEST | {"first": False},
        REQUEST | {"last": 100000000000},
        REQUEST | {"last": 0},
        {"kind": "check_marker", "indexes": [-1]},
        {"kind": "check_marker", "indexes": [0, 1]},
        {"kind": "keep_marker", "indexes": []},
        {"kind": "keep_marker", "indexes": [0, 0]},
        {"kind": "keep_marker", "indexes": [True]},
        {"kind": "resolve", "revision": 0},
        None,
    ],
)
def test_bad_tasks_fail_closed(world, monkeypatch, action):
    editor, _ = ready(world, monkeypatch)
    body = {"base": editor.get(PATH).json()["base"], "followup": action, "reason": "Bad example"}
    assert editor.post(PATH + "/preview", json=body).status_code in (409, 422)
    assert not editor.get(PATH).json()["followups"]


def test_a_refused_structure_request_names_what_moved(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    old = {"base": editor.get(PATH).json()["base"], "followup": REQUEST, "reason": "Two columns."}
    first = preview(editor)
    assert editor.post(PATH, json=first).is_success
    refused = editor.post(PATH + "/preview", json=old)
    assert refused.status_code == 409 and refused.json()["changed"] == ["tasks"]
    assert refused.json()["message"] == "This document changed after you opened it: the review tasks."
    refused = editor.post(PATH + "/reading", json={"base": "x", "operations": []})
    assert refused.status_code == 409 and len(refused.json()["changed"]) == 7


def test_a_recorded_reason_stands_through_saves_elsewhere_and_ends_when_its_words_change(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    data = editor.get(PATH).json()
    issue = next(i for i in data["issues"] if i["markers"] and "keep_inside" in i["choices"])
    assert issue["page"] == 2
    keep = {"kind": "keep_marker", "indexes": issue["markers"]}
    assert editor.post(PATH, json=preview(editor, keep, "A list inside the section.")).is_success

    def asked():
        return issue["id"] in {i["id"] for i in editor.get(PATH).json()["issues"]}

    assert not asked()
    units = editor.get(f"{DOC}/pages/2").json()["latest"]["units"]
    first = editor.get(f"{DOC}/pages/1").json()["latest"]
    longer = [*first["units"], {"kind": "paragraph", "text": "Printed by the Government Printer."}]
    assert save(editor, expected=first["revision"], units=longer, resolutions=first["resolutions"]).is_success
    assert not asked()  # another page was saved
    assert save(editor, page=2, expected=1, units=units).is_success
    assert not asked()  # its own page was saved with the same words
    units[0]["text"] = (
        units[0]["text"].replace("licence", "permit").replace("permit", "licence", 1) + " Words."
    )
    assert save(editor, page=2, expected=2, units=units).is_success
    found = editor.get(PATH).json()["issues"]
    assert (2, issue["label"]) in {(i["page"], i["label"]) for i in found}
