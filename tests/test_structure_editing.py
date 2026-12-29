"""Real review claims, correction lifecycle and signing comparisons."""

import pytest
from test_publish import decisions as decisions
from test_workbench import ACT, approve, confirm_details, explain, flag_id, save, shown, signed_in
from test_workbench import world as world

from demo.quality.corrections import BODY
from workbench import claims
from workbench.review import Review

PATH = f"/api/documents/{ACT}/structure"


def ready(world, monkeypatch):
    monkeypatch.setenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS", ACT)
    editor = signed_in(world, "reviewer@example.org")
    assert save(editor, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}}).is_success
    assert save(editor, page=2, units=[{"kind": "paragraph", "text": BODY}]).is_success
    assert confirm_details(editor).is_success
    explain(editor)
    signer = signed_in(world, "approver@example.org")
    assert approve(signer).is_success
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    resp = editor.post("/api/claims/" + ACT, json={"label": "edit-test", "task": "review"})
    assert resp.is_success, resp.text
    claim = resp.json()
    assert editor.get(f"/api/documents/{ACT}").json()["claim"]["task"] == "review"
    editor.headers["X-Claim-Token"] = claim["token"]
    return editor, signer


def sign_correction(browser, expected, hashes):
    from test_workbench import MATERIALS

    url = f"/api/documents/{ACT}/approval"
    body = {
        "decision": "approved",
        "expected_revision": expected,
        "rights_basis": "s.3(b)",
        "materials": MATERIALS,
        "shown": hashes,
        "comparison": browser.get(f"/api/documents/{ACT}").json()["comparison"],
    }
    preview = browser.post(url + "/preview", json=body)
    assert preview.is_success, preview.text
    return browser.post(url, json=body | preview.json())


def test_save_and_reapprove(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    got = editor.get(PATH)
    assert got.is_success, got.text
    data = got.json()
    raw = data["current"]["text"].encode()
    start = raw.index(b"3. This Act")

    def preview(at):
        proposal = {"base": data["base"], "reason": "Outer section", "operations": [{"start_section": at}]}
        return proposal, editor.post(PATH + "/preview", json=proposal)

    assert preview(raw.index(b"3. A permit"))[1].status_code == 422
    proposal, response = preview(start)
    assert response.is_success, response.text
    view = response.json()
    assert view["proposed"]["text"].encode() == raw
    [edge] = view["boundaries"]
    assert edge["page"] == 2 and edge["byte"] == start
    assert edge["after"].startswith("3. This Act") and edge["before"].endswith("\n")
    assert raw[view["proposed"]["nodes"][-1]["start_byte"] :] == b"3. This Act commences on 1 July.\n"

    def command(r):
        return proposal | {k: r[k] for k in ("command", "comparison")}

    race = command(preview(start)[1].json())
    saved = editor.post(PATH, json=command(view))
    assert saved.is_success, saved.text
    assert editor.post(PATH, json=command(view)).json() == {
        "revision": 1,
        "replayed": True,
        "current": {"revision": 1, "approved": False, "approval_revision": 1},
    }
    assert editor.post(PATH, json=race).status_code == 409
    assert editor.post(PATH, json=command(view) | {"reason": "changed"}).status_code == 409
    doc = signer.get(f"/api/documents/{ACT}").json()
    assert not doc["approved"] and doc["structure_revision"] == 1
    comparison = doc["structure_comparison"]
    assert comparison["author"] and comparison["reason"] == proposal["reason"]
    assert comparison["changes"] and comparison["word_changes"] == 0
    # Said by name, with the words to look for on the page: no internal address, no byte number.
    assert comparison["told"] == view["told"]
    shorter, added = comparison["told"]["parts"]
    assert shorter["name"].startswith("Section 2") and shorter["changes"] == ["ends earlier"]
    assert added["name"].startswith("Section 3") and added["changes"] == ["added"] and added["page"] == 2
    assert added["starts"].startswith("3. This Act commences") and "sec_" not in str(
        comparison["told"]["parts"]
    )
    since = signer.get(f"/api/documents/{ACT}/since-approval").json()["comparison"]["structure"]["changes"]
    assert [part["part"].split()[:2] for part in since] == [["Section", "2"], ["Section", "3"]]
    assert comparison == signer.get(f"/api/documents/{ACT}/canonical").json()["correction"]
    assert approve(signer, expected=1).status_code == 409
    hashes = shown(signer) | {
        "structure_revision": 1,
        "structure_sha256": view["proposed"]["structure_sha256"],
    }
    bare = {"decision": "approved", "expected_revision": 1, "shown": hashes}
    refused = signer.post(f"/api/documents/{ACT}/approval", json=bare)  # no command: nothing was checked
    assert refused.status_code == 409 and "Check the decision first" in refused.json()["message"]
    assert sign_correction(signer, 1, hashes).is_success
    assert signer.get(f"/api/documents/{ACT}").json()["approved"]
    assert editor.get(PATH).json()["current"] == view["proposed"]
    del editor.headers["X-Claim-Token"]
    assert editor.post(PATH, json=command(view)).status_code == 403


@pytest.mark.parametrize("task", ["status", "audit"])
def test_other_tasks_cannot_read_or_save_structure(world, monkeypatch, task):
    browser, signer = ready(world, monkeypatch)
    data = browser.get(PATH).json()
    start = data["current"]["text"].encode().index(b"3. This Act")
    body = {"base": data["base"], "reason": "Private correction", "operations": [{"start_section": start}]}
    preview = browser.post(PATH + "/preview", json=body).json()
    assert browser.post(PATH, json=body | {k: preview[k] for k in ("command", "comparison")}).is_success
    assert browser.post(f"/api/claims/{ACT}/release", json={"outcome": "done"}).is_success
    claim = claims.claim_work(world[0], ACT, "reviewer@example.org", "edit-test", task)
    browser.headers["X-Claim-Token"] = claim["token"]
    assert browser.get(PATH).status_code == 403
    assert browser.post(PATH, json={}).status_code == 403
    url = f"/api/documents/{ACT}"
    assert not browser.get(url).json()["structure_comparison"]
    assert "correction" not in browser.get(url + "/canonical").json()
    assert signer.get(url).json()["structure_comparison"]["reason"] == "Private correction"


def test_signature_replay_cannot_undo_revocation(world, monkeypatch):
    from test_workbench import MATERIALS

    _, browser = ready(world, monkeypatch)
    url = f"/api/documents/{ACT}/approval"
    comparison = browser.get(f"/api/documents/{ACT}").json()["comparison"]

    def prepare(payload):
        p = browser.post(url + "/preview", json=payload)
        assert p.is_success, p.text
        return payload | p.json()

    sign = prepare(
        dict(
            decision="approved",
            expected_revision=1,
            shown=shown(browser),
            comparison=comparison,
            materials=MATERIALS,
            rights_basis="s.3(b)",
        )
    )
    first = browser.post(url, json=sign).json()
    assert first["revision"] == 2 and first["receipt"]["decision"] == "approved"
    revoke = prepare(dict(decision="revoked", expected_revision=2, note="Wrong scan"))
    assert browser.post(url, json=revoke).json()["revision"] == 3
    # E6-T2: the receipt is of the signature at 2, and the revocation at 3 is said beside it.
    replay = browser.post(url, json=sign).json()
    assert replay["replayed"] and replay["revision"] == 2 and replay["receipt"] == first["receipt"]
    now = replay["current"]
    assert (now["revision"], now["decision"], now["approved"]) == (3, "revoked", False)
    assert browser.post(url, json=revoke | {"command": None}).status_code == 409
    assert browser.post(url, json=sign | {"note": "changed"}).status_code == 409
    assert browser.post(url, json=revoke).json()["replayed"]
    assert len(world[0].approvals(ACT)) == 3


def test_published_correction_waits_and_reaches_actual_reader(world, store, decisions, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from test_publish import EVIDENCE, TEXT_DECISION

    from api.site import create_site_app
    from operations import publish
    from schema.jurisdictions import registry

    review_store, library = world
    official = "https://placng.org/i/documents/cybercrimes-2024"
    monkeypatch.setattr(
        library,
        "provenance",
        lambda doc: dict(sha256="7" * 64, retrieved_at="2025-02-01T00:00:00Z", url=official),
    )
    reviewer, signer = ready(world, monkeypatch)
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    assert confirm_details(
        signer,
        expected=1,
        **{
            "publication.kind": "gazette",
            "publication.name": "Federal Republic of Nigeria Official Gazette",
            "publication.url": official,
        },
    ).is_success
    assert approve(signer, expected=1).is_success
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)

    def run():
        report = publish.run(review, library, review_store, store, log)
        resp = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{ACT}/text")
        assert resp.is_success and resp.json().get("text"), report
        return resp.json()

    first = run()
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    before = reviewer.get(PATH).json()
    proposal = dict(
        base=before["base"],
        operations=[{"start_section": before["current"]["text"].encode().index(b"3. This Act")}],
        reason="Separate outer clause",
    )
    view = reviewer.post(PATH + "/preview", json=proposal).json()
    saved = reviewer.post(PATH, json=proposal | {k: view[k] for k in ("command", "comparison")})
    assert saved.is_success, saved.text
    assert run() == first
    hashes = shown(signer) | {
        "structure_revision": 1,
        "structure_sha256": view["proposed"]["structure_sha256"],
    }
    assert sign_correction(signer, 2, hashes).is_success
    changed = run()
    assert first["text"]["id"] != changed["text"]["id"]
    assert changed["canonical_text"] == first["canonical_text"]
    assert any(n.get("locator") == "sec_3" for n in changed["nodes"])
    assert run() == changed


@pytest.mark.parametrize("opening", ["‘", "'"])
def test_quoted_section_with_single_marks_is_not_an_outer_boundary(opening):
    from workbench import publication
    from workbench.structure_edits import split

    words = f"2. Insert the following {opening}wording in the Minister’s order\n3. A permit is needed."
    text = publication.build(
        {"jurisdiction": "ng", "type": "act"}, [{"page": 1, "units": [{"kind": "paragraph", "text": words}]}]
    )
    at = text.serialized.text.encode().index(b"3. A")
    with pytest.raises(ValueError, match="quoted wording"):
        split(text, at)


def test_reclaimed_work_requires_a_new_comparison(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    data = editor.get(PATH).json()
    start = data["current"]["text"].encode().index(b"3. This Act")
    body = {"base": data["base"], "reason": "Outer section", "operations": [{"start_section": start}]}
    preview = editor.post(PATH + "/preview", json=body)
    assert preview.is_success
    assert editor.post(f"/api/claims/{ACT}/release", json={"outcome": "done"}).is_success
    del editor.headers["X-Claim-Token"]
    claim = editor.post(f"/api/claims/{ACT}", json={"label": "new-review", "task": "review"})
    assert claim.is_success, claim.text
    editor.headers["X-Claim-Token"] = claim.json()["token"]
    command = body | {key: preview.json()[key] for key in ("command", "comparison")}
    assert editor.post(PATH, json=command).status_code == 409
    assert editor.get(PATH).json()["revision"] == 0


@pytest.mark.parametrize(
    "words,next_label",
    [(["14. Heading", "(1) First.", "(2) Last.\n15. Next."], "15"), (["2. First.\n2A. Second."], "2a")],
)
def test_extended_boundaries_preserve_bytes(words, next_label):
    from workbench import publication
    from workbench.structure_edits import corrected, impact

    base = publication.build(
        {"jurisdiction": "ng", "type": "act"},
        [{"page": 1, "units": [{"kind": "paragraph", "text": v} for v in words]}],
    )
    at = base.serialized.text.encode().index((next_label.upper() + ". ").encode())
    result = corrected(base, [{"start_section": at}])
    assert base.serialized.text == result.serialized.text
    assert result.structure.nodes[-1].locator == "sec_" + next_label
    assert result.structure.nodes[-2].end == at
    assert impact(base, result)["word_changes"] == 0
    if next_label == "2a":
        restored = corrected(result, [{"merge_previous": "sec_2a"}])
        assert restored.structure_sha256 == base.structure_sha256


def test_pilot_blocks_writes_but_saved_comparison_survives(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    view = editor.get(PATH).json()
    start = view["current"]["text"].encode().index(b"3. This Act")
    body = {"base": view["base"], "operations": [{"start_section": start}], "reason": "Separate section"}
    preview = editor.post(PATH + "/preview", json=body).json()
    command = body | {k: preview[k] for k in ("command", "comparison")}
    monkeypatch.delenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS")
    assert editor.post(PATH, json=command).status_code == 403
    monkeypatch.setenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS", ACT)
    assert editor.post(PATH, json=command).is_success
    monkeypatch.delenv("ALVARY_STRUCTURE_EDIT_DOCUMENTS")
    correction = signer.get(f"/api/documents/{ACT}/canonical").json()["correction"]
    assert correction["reason"] == "Separate section" and correction["author"]
    assert "sec_3" in correction["changed_parts"] and correction["changes"]


@pytest.mark.parametrize("margin", [False, True])
def test_details_edit_can_reconfirm_the_saved_boundaries(world, monkeypatch, margin):
    editor, signer = ready(world, monkeypatch)

    def propose(data):
        body = {
            "base": data["base"],
            "operations": [{"start_section": data["current"]["text"].encode().index(b"3. This Act")}],
            "reason": "Check the printed boundary",
        }
        view = editor.post(PATH + "/preview", json=body)
        assert view.is_success, view.text
        return body | {k: view.json()[k] for k in ("command", "comparison")}

    first = propose(editor.get(PATH).json())
    assert editor.post(PATH, json=first).is_success
    if margin:
        units = [{"kind": "paragraph", "text": BODY, "notes": ["Commencement."]}]
        result = save(editor, page=2, expected=1, units=units)
        assert result.is_success, result.text
    else:
        assert confirm_details(editor, expected=1, **{"publication.name": "Gazette"}).is_success
    changed = editor.get(PATH).json()
    assert changed["stale"]
    assert editor.post(PATH, json=propose(changed)).json()["revision"] == 2
    assert not editor.get(PATH).json()["stale"]
    assert not signer.get(f"/api/documents/{ACT}").json()["approved"]
    if margin:
        reopened = signer.get(f"/api/documents/{ACT}/pages/2").json()
        assert reopened["latest"]["units"] == units


def built(*units):
    from workbench.publication import build

    return build(
        {"jurisdiction": "ng", "type": "act"},
        [{"page": p + 1, "units": [{"kind": "paragraph", "text": unit}]} for p, unit in enumerate(units)],
    )


def test_reviewer_can_isolate_a_quotation_without_moving_the_outer_section():
    from workbench.structure_edits import corrected, impact

    base = built(
        "1. Citation.",
        "2. Replace the old provision.",
        "3. Quoted text.",
        "(1) A list.",
        "4. Still quoted.",
        "3. The actual provision.",
    )
    result = corrected(base, [{"scope": "quotation", "first": "sec_3", "last": "sec_4"}])
    by = {n.locator: n for n in result.structure.nodes}
    assert [n.label for n in by.values() if n.kind == "section"] == ["1.", "2.", "3."]
    quote = by["sec_2__quot_1"]
    assert quote.parent is by["sec_2"] and quote.kind == "quotation"
    assert (
        result.serialized.text.encode()[quote.start : quote.end].decode()
        == "3. Quoted text.\n\n(1) A list.\n\n4. Still quoted."
    )
    assert by["sec_3_2"].start > quote.end
    assert result.text_sha256 == base.text_sha256
    diagnostics = {"section_order", "repeated_provision", "repeated_locator"}
    assert diagnostics <= {i.code for i in base.warnings}
    assert diagnostics.isdisjoint(i.code for i in result.warnings)
    partial = corrected(base, [{"scope": "quotation", "first": "sec_4", "last": "sec_4"}])
    assert {"repeated_provision", "repeated_locator"} <= {i.code for i in partial.warnings}
    assert set(impact(base, result)["affected_pages"]) == {2, 3, 4, 5, 6}
    with pytest.raises(ValueError):
        corrected(base, [{"scope": "quotation", "first": "sec_4", "last": "sec_1"}])


def test_move_a_list_item_in_and_out_of_the_previous_provision():
    from workbench.structure_edits import corrected

    before = built("1. Subject.", "(1) First item.", "(2) Second item.", "2. Next.")
    nested = corrected(
        before, [{"move": "sec_1__subsec_2", "parent": "sec_1__subsec_1", "kind": "paragraph"}]
    )
    child = nested.structure.nodes[3]
    assert child.parent.locator == "sec_1__subsec_1" and child.locator == "sec_1__subsec_1__para_2"
    assert child.parent.end == child.end and child.parent.page_end == 3
    restored = corrected(nested, [{"move": child.locator, "parent": "sec_1", "kind": "subsection"}])
    assert restored.structure_sha256 == before.structure_sha256
    for bad in ("sec_1__subsec_2", "sec_2", "sec_1"):
        with pytest.raises(ValueError):
            corrected(before, [{"move": "sec_1", "parent": bad, "kind": "paragraph"}])


def test_character_selection_round_trips_non_bmp_and_combining_letters():
    from workbench.structure_changes import partition
    from workbench.structure_edits import corrected, offset_for_selection

    base = built("2. Français e\u0301 漢字 🗂 section. 3. Outer provision.")
    raw = base.serialized.text
    prefix = raw[: raw.index("3. Outer")]
    point = len(prefix.encode("utf-16-le")) // 2
    assert offset_for_selection(raw, point) == len(prefix.encode())
    with pytest.raises(ValueError, match="Unicode"):
        offset_for_selection(raw, len(raw[: raw.index("🗂")].encode("utf-16-le")) // 2 + 1)
    new = corrected(base, [{"start_character": point}])
    assert partition(new) == [
        (0, len(prefix.encode()), "sec_2"),
        (len(prefix.encode()), len(raw.encode()) - 1, "sec_3"),
        (len(raw.encode()) - 1, len(raw.encode()), "@terminator"),
    ]
    new.structure.nodes[-2].end -= 1
    with pytest.raises(ValueError, match="gap"):
        partition(new)
    new.structure.nodes[-2].end += 2
    with pytest.raises(ValueError, match="two owners"):
        partition(new)


def test_complete_structure_snapshot_detects_drift(world, monkeypatch):
    from workbench.structure_edits import apply_saved

    editor, _ = ready(world, monkeypatch)
    source = editor.get(PATH).json()
    at = source["current"]["text"].encode().index(b"3. This Act")
    intent = {"operations": [{"start_section": at}], "base": source["base"], "reason": "Printed boundary."}
    response = editor.post(PATH + "/preview", json=intent).json()
    assert editor.post(PATH, json=intent | {k: response[k] for k in ("comparison", "command")}).is_success
    storage, library = world
    saved = storage.structures_for([ACT])[ACT]
    proof = saved["evidence"]
    assert proof["prior_revision"] == 0 and proof["result_sha256"] == response["proposed"]["structure_sha256"]
    assert proof["nodes"] == response["proposed"]["nodes"]
    assert proof["source"]["pages"] == [[1, 1], [2, 1]]
    assert proof["source"]["source_sha256"] == "0" * 64
    from schema.jurisdictions import registry

    state = Review(storage, library, registry()).state(library.act(ACT), text=True)
    proof["nodes"][-1]["end_byte"] += 1
    result = apply_saved(
        state["base_structure"], saved, state["content_sha256"], state["details_sha256"], proof["source"]
    )
    assert "stale_structure" in {e.code for e in result.errors}
    assert "stale_structure" not in {e.code for e in state["base_structure"].errors}


def test_a_correction_the_text_outran_is_tried_again_without_counting_itself(world, monkeypatch):
    """Found by hand, 28 Dec 2026: a page corrected after approval made the saved correction out of date, and
    trying the same correction again said "1 problem would block approval": the notice counted itself."""
    editor, _ = ready(world, monkeypatch)
    source = editor.get(PATH).json()
    at = source["current"]["text"].encode().index(b"3. This Act")
    intent = {"operations": [{"start_section": at}], "base": source["base"], "reason": "Printed boundary."}
    first = editor.post(PATH + "/preview", json=intent).json()
    assert editor.post(PATH, json=intent | {k: first[k] for k in ("comparison", "command")}).is_success
    changed = [{"kind": "paragraph", "text": BODY + " And so on."}]
    assert save(editor, page=2, expected=1, units=changed).is_success
    now = editor.get(PATH).json()
    assert now["stale"] and now["reason"] == "Printed boundary."
    again = editor.post(
        PATH + "/preview",
        json={"operations": now["operations"], "base": now["base"], "reason": now["reason"]},
    ).json()
    assert again["errors"] == first["errors"]


def moved_on(editor, page, units, expected):
    """A correction at “3. This Act” is saved, then a page changes. The structure as it is next opened, with
    the words its first change stands at."""
    source = editor.get(PATH).json()
    at = source["current"]["text"].encode().index(b"3. This Act")
    intent = {"operations": [{"start_section": at}], "base": source["base"], "reason": "Printed boundary."}
    view = editor.post(PATH + "/preview", json=intent).json()
    assert editor.post(PATH, json=intent | {k: view[k] for k in ("comparison", "command")}).is_success
    answer = save(editor, page=page, expected=expected, units=units)
    assert answer.is_success, answer.text
    now = editor.get(PATH).json()
    raw = now["current"]["text"].encode()
    return now, [raw[op["start_section"] :].decode() for op in now["operations"]], view


def test_a_saved_correction_follows_its_words_when_an_earlier_page_grows(world, monkeypatch):
    """Found by hand, 28 Dec 2026: a word added on an earlier page moved every later place, and the correction
    \"no longer fitted\" or would have opened a provision somewhere else."""
    editor, _ = ready(world, monkeypatch)
    grown = [{"kind": "paragraph", "text": "1. Accounts prepared under section 199 of this Act, é and more."}]
    now, words, first = moved_on(
        editor, 1, grown, editor.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["revision"]
    )
    assert now["stale"] and now["lost"] == 0
    assert words[0].startswith("3. This Act")
    body = {"operations": now["operations"], "base": now["base"], "reason": now["reason"]}
    again = editor.post(PATH + "/preview", json=body).json()
    assert again["errors"] == first["errors"]
    assert editor.post(PATH, json=body | {k: again[k] for k in ("comparison", "command")}).is_success
    assert not editor.get(PATH).json()["stale"]


def test_a_place_whose_words_are_gone_is_left_out_and_said(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    now, words, _ = moved_on(
        editor, 2, [{"kind": "paragraph", "text": "2. Nothing else is printed here."}], 1
    )
    assert now["stale"] and now["lost"] == 1 and words == []


def test_a_corrected_line_keeps_its_place_and_twins_are_told_apart(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    edited = [{"kind": "paragraph", "text": BODY.replace("3. This Act", "3. This Law")}]
    now, words, _ = moved_on(editor, 2, edited, 1)
    assert now["lost"] == 0 and words[0].startswith("3. This Law")
    # The same line printed twice on the page: the one in the unit it was made in.
    twin = [
        {"kind": "paragraph", "text": BODY},
        {"kind": "paragraph", "text": BODY[BODY.index("3. This Act") :]},
    ]
    assert save(editor, page=2, expected=2, units=twin).is_success
    now = editor.get(PATH).json()
    first = now["current"]["text"].encode().index(b"3. This Act")
    assert [op["start_section"] for op in now["operations"]] == [first]


def test_role_lost_after_request_authentication_blocks_commit(world, monkeypatch):
    from workbench import auth

    editor, _ = ready(world, monkeypatch)
    source = editor.get(PATH).json()
    body = {
        "operations": [{"start_section": source["current"]["text"].encode().index(b"3. This Act")}],
        "base": source["base"],
        "reason": "Printed section.",
    }
    response = editor.post(PATH + "/preview", json=body).json()
    current = auth.current

    def lapse(*args, **kwargs):
        who = current(*args, **kwargs)
        world[0].add_operator(who["email"], "Rev", {"approver"})
        return who

    monkeypatch.setattr(auth, "current", lapse)
    answer = editor.post(PATH, json=body | {k: response[k] for k in ("comparison", "command")})
    assert answer.status_code == 403
    assert not world[0].structures_for([ACT])
    assert len(world[0].approvals(ACT)) == 1


def test_incoming_references_are_rechecked_without_exposing_other_work(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    store, _ = world
    data = editor.get(PATH).json()
    at = data["current"]["text"].encode().index(b"3. This Act")
    proposal = {"base": data["base"], "reason": "Check references", "operations": [{"start_section": at}]}

    def preview():
        response = editor.post(PATH + "/preview", json=proposal)
        assert response.is_success, response.text
        assert "foreign-secret" not in response.text
        return response.json()

    def submit(view):
        return editor.post(PATH, json=proposal | {k: view[k] for k in ("command", "comparison")})

    empty = preview()
    fields = {"work": "foreign-secret", "act_id": "foreign-secret"}
    author = "foreign-secret"
    cite = {"cited_locator": "sec_3", "cited_work": ACT}
    store.save_citation("private", 0, author, **fields, status="confirmed", citation=cite)
    store.save_instruction(
        "draft", 0, author, **fields, status="proposed", target_work=ACT, instruction={"target": "sec_3"}
    )
    store.save_legal_event(
        "effective", 0, author, **fields, status="reviewed", affected_work=ACT, event={"locators": ["sec_3"]}
    )
    assert submit(empty).status_code == 409
    changed = preview()
    assert {r["kind"] for r in changed["incoming"]} == {"citation", "instruction", "legal event"}
    store.save_citation("private", 1, author, **fields, status="confirmed", citation=cite)
    assert submit(changed).status_code == 409
    current = preview()
    assert submit(current).is_success
    doc = signer.get(f"/api/documents/{ACT}").json()
    assert doc["structure_comparison"]["incoming"] == current["incoming"]
    store.save_citation("private", 2, author, **fields, status="withdrawn", citation=cite)
    updated = signer.get(f"/api/documents/{ACT}").json()
    assert doc["comparison"] != updated["comparison"]
    assert len(updated["structure_comparison"]["incoming"]) == 2
