import base64
import hashlib
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text, update

from workbench import auth, content, details, kept_summaries, queue, record_view
from workbench import store as review_store
from workbench.app import STATIC, create_app
from workbench.store import Store, connect, session

ACT = "ng-cybercrimes-amendment-act-2024"
FLAG = {
    "severity": "high",
    "kind": "differs",
    "primary": "198",
    "checks": {"mineru": "199", "azure": "199"},
    "tokens": [5, 6],  # "1." is the first token, so "198" is the sixth.
    "readers_disagreeing": ["azure", "mineru"],
}


JPEG = bytes.fromhex(  # one dot, whole: a browser draws it
    "ffd8ffc00011080001000103012200021101031101ffc4001f00000105010101010101000000000000000001020304050607"
    "08090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a10823"
    "42b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a6364"
    "65666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2"
    "c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f010003010101010101"
    "0101010000000000000102030405060708090a0bffc400b51100020102040403040705040400010277000102031104052131"
    "061241510761711322328108144291a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738393a43"
    "4445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2"
    "a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7"
    "f8f9faffdb004300020202020202030202030503030305060505050506080606060606080a0808080808080a0a0a0a0a0a0a"
    "0a0c0c0c0c0c0c0e0e0e0e0e0f0f0f0f0f0f0f0f0f0fffdb00430102020204040407040407100b090b101010101010101010"
    "1010101010101010101010101010101010101010101010101010101010101010101010101010101010ffdd00040001ffda00"
    "0c03010002110311003f00fdaca28a2b4333ffd9"
)


def node(text, kind="paragraph", **extra):
    return {"kind": kind, "level": kind, "text": text, "page": 1, **extra}


def reading():
    page_one = {
        "page": 1,
        "nodes": [node("1. Accounts prepared under section 198 of this Act.", notes=["Accounts"])],
        "text": "1. Accounts prepared under section 198 of this Act.\nAccounts",
        "tables": [],
        "furniture": [],
        "flags": [FLAG],
        "checks": {"mineru": "1. Accounts prepared under section 199 of this Act.", "azure": "same"},
    }
    page_two = {
        **page_one,
        "page": 2,
        "nodes": [node("2. Citation.", page=2)],
        "flags": [],
        "text": "2. Citation.",
    }
    return {
        "input_sha256": "0" * 64,
        "primary": {
            "reader": "docai",
            "version": {"version": "pretrained-layout-parser-v1.6-pro-2025-12-01"},
        },
        "checks": {"mineru": {}, "azure": {}},
        "summary": {
            "pages": 2,
            "flags": {"high": 1, "medium": 0, "low": 0},
            "restored_markers": 0,
            "missing_checks": [],
        },
        "pages": [page_one, page_two],
    }


@pytest.fixture
def world(tmp_path, monkeypatch):
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    library = content.Library(tmp_path)
    image = tmp_path / "page.jpg"
    image.write_bytes(JPEG)
    monkeypatch.setattr(library, "image", lambda act_id, page: image)
    return store, library


def client(world, oidc=None, dev=True, host="127.0.0.1", scheme="http"):
    store, library = world
    return TestClient(create_app(store, library, oidc, dev_login=dev), base_url=f"{scheme}://{host}")


def signed_in(world, email):
    browser = client(world)
    assert browser.post("/auth/dev", json={"email": email}).status_code == 200
    browser.headers["X-CSRF-Token"] = browser.get("/api/me").json()["csrf"]
    return browser


def save(browser, page=1, expected=0, units=None, status="checked", resolutions=None):
    units = units or [
        {
            "kind": "paragraph",
            "text": "1. Accounts prepared under section 199 of this Act.",
            "notes": ["Accounts"],
        }
    ]
    return browser.post(
        f"/api/documents/{ACT}/pages/{page}",
        json={
            "expected_revision": expected,
            "units": units,
            "status": status,
            "resolutions": resolutions or {},
        },
    )


def flag_id():
    return content.flag_id(1, FLAG)


# --- access ------------------------------------------------------------------------------------------


def test_everything_needs_a_signed_in_operator_and_sends_strict_headers(world):
    browser = client(world, dev=False)
    me = browser.get("/api/me")
    assert me.status_code == 401 and me.json() == {"signed_in": False, "oidc": False, "dev_login": False}
    for path in (
        "/api/documents",
        f"/api/documents/{ACT}",
        f"/api/documents/{ACT}/pages/1",
        f"/api/documents/{ACT}/pages/1/image",
        f"/api/documents/{ACT}/export",
        f"/api/documents/{ACT}/public-preview",
    ):
        assert browser.get(path).status_code == 401
    page = browser.get("/")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"


def test_trial_sign_in_is_off_by_default_and_answers_only_on_loopback(world):
    assert (
        client(world, dev=False).post("/auth/dev", json={"email": "reviewer@example.org"}).status_code == 404
    )
    assert (
        client(world, host="review.example.org")
        .post("/auth/dev", json={"email": "reviewer@example.org"})
        .status_code
        == 404
    )
    assert client(world).post("/auth/dev", json={"email": "stranger@example.org"}).status_code == 403


def test_writes_need_the_csrf_token_and_the_right_role(world):
    reviewer = signed_in(world, "reviewer@example.org")
    del reviewer.headers["X-CSRF-Token"]
    assert save(reviewer).status_code == 403
    reviewer = signed_in(world, "reviewer@example.org")
    assert save(reviewer).status_code == 200
    refused = reviewer.post(
        f"/api/documents/{ACT}/approval", json={"expected_revision": 0, "decision": "approved"}
    )
    assert refused.status_code == 403 and "approver" in refused.json()["message"]


def test_a_deactivated_operator_and_a_signed_out_session_lose_access(world):
    store, _ = world
    browser = signed_in(world, "reviewer@example.org")
    store.deactivate("reviewer@example.org")
    assert browser.get("/api/documents").status_code == 401
    other = signed_in(world, "approver@example.org")
    assert other.post("/auth/logout").status_code == 200
    assert other.get("/api/documents").status_code == 401


def test_an_idle_session_expires(world):
    store, _ = world
    browser = signed_in(world, "reviewer@example.org")
    with store.engine.begin() as db:
        db.execute(update(session).values(last_seen=store_now_minus(hours=2)))
    assert browser.get("/api/documents").status_code == 401


def store_now_minus(hours):
    from datetime import timedelta

    from workbench.store import now

    return now() - timedelta(hours=hours)


# --- review ------------------------------------------------------------------------------------------


def test_page_detail_offers_units_flags_and_image(world):
    browser = signed_in(world, "reviewer@example.org")
    page = browser.get(f"/api/documents/{ACT}/pages/1").json()
    assert page["machine_units"] == [
        {
            "kind": "paragraph",
            "text": "1. Accounts prepared under section 198 of this Act.",
            "notes": ["Accounts"],
        }
    ]
    assert page["flags"][0]["id"] == flag_id() and page["latest"] is None
    assert browser.get(f"/api/documents/{ACT}/pages/1/image").headers["content-type"] == "image/jpeg"
    assert browser.get(f"/api/documents/{ACT}/pages/9").status_code == 404
    assert browser.get("/api/documents/ng-unknown/pages/1").status_code == 404


def test_a_document_says_where_to_check_it_against_its_source(world, tmp_path):
    browser = signed_in(world, "reviewer@example.org")
    (tmp_path / f"{ACT}.provenance.json").write_text(
        json.dumps({"url": "https://www.example.gov.ng/act.pdf"})
    )
    source = browser.get(f"/api/documents/{ACT}").json()["source"]
    assert source == {
        "official_url": "https://www.example.gov.ng/act.pdf",
        "original_pdf": False,
        "comparable": False,
    }
    (tmp_path / f"{ACT}.pdf").write_bytes(b"%PDF-1.4\n")
    assert browser.get(f"/api/documents/{ACT}").json()["source"]["original_pdf"] is True
    assert browser.get(f"/api/documents/{ACT}/original.pdf").content == b"%PDF-1.4\n"


def test_a_page_the_renderer_could_not_draw_is_a_bad_gateway_with_its_reason(world, monkeypatch):
    from ingestion import render

    def failed(act_id, page):
        raise render.Failed("The page renderer answered 422: pdftoppm could not draw page 1")

    monkeypatch.setattr(world[1], "image", failed)
    answer = signed_in(world, "reviewer@example.org").get(f"/api/documents/{ACT}/pages/1/image")
    assert answer.status_code == 502 and "could not draw page 1" in answer.json()["message"]


def test_a_deployed_collection_shows_its_prepared_page_images_without_the_pdf(tmp_path, monkeypatch):
    # The workbench upload carries readings and page images, never PDFs (deployment/gcp/workbench.sh).
    monkeypatch.delenv("ALVARY_REVIEW_COLLECTIONS", raising=False)
    monkeypatch.setenv("ALVARY_RENDER", "direct")
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    folder = tmp_path / "review-images" / ACT
    folder.mkdir(parents=True)
    (folder / "page-1.jpg").write_bytes(JPEG)
    library = content.Library(tmp_path)
    # The deployed workbench mounts the collection read-only: its images are served, never touched.
    monkeypatch.setattr(
        content.os, "utime", lambda path: (_ for _ in ()).throw(OSError(30, "Read-only file system"))
    )
    assert library.image(ACT, 1).read_bytes() == JPEG
    with pytest.raises(FileNotFoundError):
        library.image(ACT, 2)  # neither a prepared image nor a PDF to render one from


def test_saving_is_versioned_and_a_stale_save_conflicts(world):
    first = signed_in(world, "reviewer@example.org")
    second = signed_in(world, "approver@example.org")
    assert save(first).json() == {"revision": 1}
    conflict = save(second, expected=0)
    assert conflict.status_code == 409
    assert save(second, expected=1, status="attention").json() == {"revision": 2}
    history = first.get(f"/api/documents/{ACT}/pages/1").json()["history"]
    assert [(h["revision"], h["author"]) for h in history] == [
        (2, "approver@example.org"),
        (1, "reviewer@example.org"),
    ]


def test_unit_shapes_and_flag_resolutions_are_validated(world):
    browser = signed_in(world, "reviewer@example.org")
    assert save(browser, units=[{"kind": "script", "text": "x"}]).status_code == 422
    assert save(browser, units=[{"kind": "paragraph", "text": "x" * 9000}]).status_code == 422
    assert save(browser, resolutions={"nope": {"decision": "keep"}}).status_code == 422
    assert save(browser, resolutions={flag_id(): {"decision": "approve-anyway"}}).status_code == 422
    table = [{"kind": "table", "caption": "Schedule", "header_rows": 1, "rows": [["A", "B"], ["1", "2"]]}]
    assert save(browser, units=table).status_code == 200


def test_a_page_read_again_can_be_saved_and_its_decisions_about_flags_now_gone_go_with_them(world, tmp_path):
    """Review of 2026-11-16: after a re-read changed a flag (and so its id), the browser sent the last
    revision's decision back with the next save and every save was refused: no page reviewed before a
    re-read could be saved, by a reviewer or the owner."""
    browser = signed_in(world, "reviewer@example.org")
    old = flag_id()
    assert save(browser, resolutions={old: {"decision": "use_check", "reader": "azure"}}).status_code == 200
    changed = reading()
    again = {**FLAG, "primary": "189"}  # the same place read differently: another flag, another id
    changed["pages"][0]["flags"] = [again]
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(changed))
    new = content.flag_id(1, again)
    assert new != old
    page = browser.get(f"/api/documents/{ACT}/pages/1").json()
    assert page["latest"]["stale"] and page["latest"]["resolutions"] == {}  # the old decision is not offered
    assert [f["id"] for f in page["flags"]] == [new]
    # What a browser holding the page from before the re-read (or a draft it kept) sends: both decisions.
    both = {old: {"decision": "use_check", "reader": "azure"}, new: {"decision": "keep"}}
    assert save(browser, expected=1, resolutions=both).json() == {"revision": 2}
    assert browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["resolutions"] == {
        new: {"decision": "keep", "reader": "", "note": ""}
    }
    stream = browser.get(f"/api/documents/{ACT}/stream").json()["pages"][0]
    assert set(stream["resolutions"]) == {new}
    # A decision about a flag the page never had is still refused.
    assert save(browser, expected=2, resolutions={"nope": {"decision": "keep"}}).status_code == 422


# --- approval ----------------------------------------------------------------------------------------

MATERIALS = dict.fromkeys(content.MATERIALS, True)


def test_a_judgment_is_verified_in_its_own_words_under_the_same_keys():
    worded = content.materials_for({"type": "ruling"})
    assert set(worded) == set(content.MATERIALS) and "suit number" in worded["identity_citation"]
    assert content.materials_for({"type": "law"}) is content.MATERIALS


def shown(browser) -> dict:
    """The hashes the document's page displays, which an approval sends back."""
    page = browser.get(f"/api/documents/{ACT}").json()
    text = page["text_check"] or {}
    names = ("content_sha256", "details_sha256", "text_sha256", "structure_sha256", "source_sha256")
    return {k: page.get(k) or text.get(k) for k in names}


def signed(browser, act, body):
    """A decision as the page sends it: checked first, then recorded with the command that check gives.
    The answer is the refusal, where the check refuses it."""
    url = f"/api/documents/{act}"
    if body.get("decision") == "revoked":
        body = {"note": "Withdrawn in a test", **body}
    elif "comparison" not in body:
        body = {**body, "comparison": browser.get(url).json()["comparison"]}
    checked = browser.post(url + "/approval/preview", json=body)
    return browser.post(url + "/approval", json=body | checked.json()) if checked.is_success else checked


def approve(browser, expected=0, **overrides):
    body = {
        "expected_revision": expected,
        "decision": "approved",
        "rights_basis": "s.3(b)",
        "materials": MATERIALS,
        "shown": shown(browser),
        **overrides,
    }
    return signed(browser, ACT, body)


def explain(browser, act=ACT):
    """Say of everything review took out that it is no part of the law, as each needs before approval."""
    for warning in browser.get(f"/api/documents/{act}").json()["text_check"]["warnings"]:
        if warning["code"] == "left_out" and not warning["looked"]:
            body = {"key": warning["key"], "looked": True, "reason": "not_law"}
            assert browser.post(f"/api/documents/{act}/warnings", json=body).is_success


def confirm_details(browser, expected=0, **changes):
    """Confirm the suggested details, accounting for every one the test document does not state."""
    current = browser.get(f"/api/documents/{ACT}/details").json()
    given = {"text.form": "certified_copy", **current["record"]["details"], **changes}
    absent = {key: "unknown" for key in current["missing"] if key not in given}
    absent.update({k: v for k, v in current["record"]["absent"].items() if k not in given})
    body = {"expected_revision": expected, "status": "confirmed", "details": given, "absent": absent}
    return browser.post(f"/api/documents/{ACT}/details", json=body)


def test_approval_waits_for_every_page_and_high_flag_and_binds_the_content(world):
    approver = signed_in(world, "approver@example.org")
    refused = approve(approver)
    assert refused.status_code == 409 and refused.json()["readiness"]["unchecked_pages"] == [1, 2]
    assert refused.json()["readiness"]["details"]["confirmed"] is False
    save(approver)  # page 1 checked, but its high flag is not resolved
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    assert approve(approver).json()["readiness"]["open_high_flags"] == [{"page": 1, "id": flag_id()}]
    save(approver, expected=1, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    assert approve(approver).status_code == 409  # the pages are done; the details are not confirmed
    assert confirm_details(approver).json() == {"revision": 1}
    assert approve(approver, materials={**MATERIALS, "dates": False}).status_code == 422
    assert approve(approver, rights_basis=" ").status_code == 422
    assert approve(approver).json()["revision"] == 1
    exported = approver.get(f"/api/documents/{ACT}/export").json()
    assert exported["approved"] and exported["pages"][0]["units"][0]["text"].endswith(
        "section 199 of this Act."
    )
    assert "[Margin note: Accounts]" in approver.get(f"/api/documents/{ACT}/text").text
    save(
        approver,
        expected=2,
        units=[{"kind": "paragraph", "text": "1. Accounts prepared under section 199 of this Act!"}],
        resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}},
    )
    assert (
        approver.get(f"/api/documents/{ACT}/export").json()["approved"] is False
    )  # an edit after approval voids it
    listed = approver.get("/api/documents").json()["documents"][0]
    assert listed["approval"] == "out_of_date" and listed["status"] == "Approval out of date"
    # The home page counts it as ready for approval, and the list of those holds it.
    assert approver.get("/api/overview").json()["totals"]["ready"] == 1
    for status in ("Ready for approval", "Approval out of date"):
        assert approver.get("/api/documents", params={"status": status}).json()["total"] == 1
    assert approver.get("/api/documents", params={"status": "Approved"}).json()["total"] == 0
    actions = [e["action"] for e in approver.get(f"/api/audit?act={ACT}").json()]
    assert "act_approved" in actions and actions.count("page_saved") == 4 and "details_saved" in actions


def test_an_approver_is_told_what_changed_even_when_the_change_makes_the_document_unready(world):
    """Not only "Not ready for approval", which says nothing of a document that was ready when opened."""
    approver, reviewer = signed_in(world, "approver@example.org"), signed_in(world, "reviewer@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    opened = shown(approver)
    save(reviewer, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Cited."}], status="attention")
    refused = approve(approver, shown=opened)
    assert refused.status_code == 409 and "changed after you opened it" in refused.json()["message"]
    assert approve(approver).json()["message"] == "Not ready for approval"  # opened as it is now


def test_an_approval_covers_what_the_approver_was_shown_not_what_is_stored_when_pressed(world):
    """Consolidated findings item 3: a page saved after the approver opened the document is refused."""
    approver = signed_in(world, "approver@example.org")
    reviewer = signed_in(world, "reviewer@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    opened = shown(approver)
    save(reviewer, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Citation, changed."}])
    refused = approve(approver, shown=opened)
    assert refused.status_code == 409 and refused.json()["changed"] == [
        "content_sha256",
        "structure_sha256",
        "text_sha256",
    ]
    assert "changed after you opened it" in refused.json()["message"]
    assert approve(approver, shown={}).status_code == 409
    assert approver.get(f"/api/documents/{ACT}").json()["approvals"] == []
    assert approve(approver).json()["revision"] == 1  # looked at again: what is shown now
    revoked = {"expected_revision": 1, "decision": "revoked", "rights_basis": "", "materials": {}}
    unexplained = signed(approver, ACT, revoked | {"note": " "})
    assert unexplained.status_code == 422 and "why" in unexplained.json()["message"]
    assert signed(approver, ACT, revoked).json()["revision"] == 2
    [last, _] = approver.get(f"/api/documents/{ACT}").json()["approvals"]
    assert last["note"] == "Withdrawn in a test"


def test_confirmed_details_that_do_not_make_a_record_hold_approval_and_say_why(world, monkeypatch):
    """Findings 2026-11-16, item 28: the publishing run skips a document whose record does not build, so
    the workbench no longer approves one (it said "public at the next run" and nothing went out)."""
    from workbench import record_view

    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    builds = record_view.to_record

    def refuses(*args, **kwargs):
        raise ValueError("expressions: no version in this document's language")

    monkeypatch.setattr(record_view, "to_record", refuses)
    refused = approve(approver)
    assert refused.status_code == 409
    details = refused.json()["readiness"]["details"]
    assert details["confirmed"] and "no version in this document's language" in details["record_problem"]
    monkeypatch.setattr(record_view, "to_record", builds)
    assert approve(approver).json()["revision"] == 1


def test_approval_covers_the_details_and_changing_them_voids_it(world):
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    assert approve(approver).json()["revision"] == 1
    detail = approver.get(f"/api/documents/{ACT}").json()
    assert detail["approved"] and detail["approvals"][0]["details_sha256"] == detail["details_sha256"]
    xml = approver.get(f"/api/documents/{ACT}/akn").text
    assert f'detailsSha256="{detail["details_sha256"]}"' in xml and 'standard="document-record-1"' in xml
    assert '<FRBRthis value="/akn/ng/act/' in xml
    assert (
        confirm_details(approver, expected=1, **{"status.note": "Checked against the gazette"}).status_code
        == 200
    )
    assert approver.get(f"/api/documents/{ACT}/export").json()["approved"] is False


def test_details_are_validated_and_confirming_needs_every_detail_accounted_for(world):
    reviewer = signed_in(world, "reviewer@example.org")
    current = reviewer.get(f"/api/documents/{ACT}/details").json()
    assert (
        current["record"]["status"] == "suggested" and current["standard"]["standard"] == "document-record-1"
    )
    given = current["record"]["details"]
    assert given["identity.family"] == "legislation" and given["identity.type"] == "act"
    keys = {f["key"] for f in current["standard"]["fields"]}
    # Nigeria's procedure gives the steps: passed by each House, certified, assented, published, commenced.
    assert {
        "step:passed:senate.date",
        "step:passed:house.date",
        "step:assented.date",
        "step:assented.person",
    } <= keys
    assert current["standard"]["kinds"]["judgment"][0] == "judgment"
    act = {"identity.family": "legislation", "identity.type": "act"}

    def post(**body):
        return reviewer.post(f"/api/documents/{ACT}/details", json={"expected_revision": 0, **body})

    assert post(status="confirmed", details={**act, "identity.title": "x"}).json()["missing"]
    assert post(status="draft", details={**act, "step:assented.date": "2023-02-30"}).status_code == 422
    assert post(status="draft", details={**act, "status.legal": "maybe"}).status_code == 422
    assert post(status="draft", details={**act, "nonsense": "x"}).status_code == 422
    assert (
        post(
            status="draft", details={**act, "identity.family": "legislation", "identity.type": "judgment"}
        ).status_code
        == 422
    )
    gap = post(status="draft", details={**act, "identity.year": "2023"}, absent={"identity.year": "unknown"})
    assert gap.status_code == 422
    bad_link = {**act, "relations": [{"kind": "inspires", "target": "Another Act"}]}
    assert post(status="draft", details=bad_link).status_code == 422
    # A refused link is named by its row and by the form's own boxes, never by the record's list of kinds.
    held = {"kind": "amends", "target": "Advertising Practitioners Act, 1988"}
    in_the_id_box = {
        "kind": "repealed_by",
        "target": "",
        "target_id": "Advertising Regulatory Council Act, 2022",
    }
    refused = post(status="draft", details={**act, "relations": [held, in_the_id_box]})
    assert refused.status_code == 422
    assert refused.json()["message"] == (
        'Related documents, row 2 ("Repealed by"): the title box is empty, and "Advertising Regulatory'
        ' Council Act, 2022" is in the catalogue id box. Move it to the title box: the catalogue id box'
        " takes only the other document's id and may be left empty."
    )
    empty = post(status="draft", details={**act, "relations": [held, {"kind": "amends", "note": "s. 4"}]})
    assert empty.json()["message"] == (
        'Related documents, row 2 ("Amends"): the title box is empty. Type the other document\'s title or'
        " citation, or remove the row."
    )
    unknown = post(status="draft", details=bad_link).json()["message"]
    assert unknown == "Related documents, row 1: choose how the two documents are related from the row's list"
    assert "repealed_by" not in refused.json()["message"] + empty.json()["message"] + unknown
    rows = {**act, "expressions": [{"language": "en", "authority": "sometimes"}]}
    assert post(status="draft", details=rows).status_code == 422
    assert post(status="draft", details={**act, "identity.title": "Act, 2015"}).json() == {"revision": 1}
    assert post(status="draft", details={**act, "identity.title": "Act, 2015"}).status_code == 409  # stale
    assert reviewer.get(f"/api/documents/{ACT}/details").json()["record"]["status"] == "draft"


def test_the_details_record_each_versions_authority_and_the_language_rule_with_evidence(world):
    from schema.jurisdictions import registry
    from workbench.review import Review

    reviewer = signed_in(world, "reviewer@example.org")
    fields = {f["key"]: f for f in reviewer.get(f"/api/documents/{ACT}/details").json()["standard"]["fields"]}
    assert fields["language_rule.rule"]["accountable"] and not fields["language_rule.rule"]["required"]
    words = "This Act is made in English."
    expressions = [
        {"language": "en", "authority": "authoritative", "authority_page": "1", "authority_words": words,
         "this_text": "yes"},
        {"language": "fr", "this_text": "no"},  # nothing states it
    ]  # fmt: skip
    rule = {"language_rule.rule": "Where a translation differs, the English text prevails."}
    refused = confirm_details(reviewer, expressions=expressions, **rule)
    assert refused.status_code == 422 and "where the language rule is stated" in refused.json()["message"]
    rule |= {"language_rule.prevails": "en", "language_rule.evidence.page": "1"}
    assert confirm_details(reviewer, expressions=expressions, **rule).json() == {"revision": 1}
    store, library = world
    review, act = Review(store, library, registry()), library.act(ACT)
    record = review.built(act, review.state(act)["view"])
    english, french = record.expressions
    assert (english.authority, english.authority_evidence.page, english.authority_evidence.quote) == (
        "authoritative",
        1,
        words,
    )
    assert french.authority is None  # published as unknown
    assert record.language_rule.prevails == "en" and record.language_rule.evidence.page == 1


def test_a_judgment_gets_the_case_fields_and_a_record_that_validates(world):
    reviewer = signed_in(world, "reviewer@example.org")
    judgment = {"identity.family": "judgment", "identity.type": "judgment"}
    saved = reviewer.post(
        f"/api/documents/{ACT}/details", json={"expected_revision": 0, "status": "draft", "details": judgment}
    )
    assert saved.json() == {"revision": 1}
    fields = {f["key"] for f in reviewer.get(f"/api/documents/{ACT}/details").json()["standard"]["fields"]}
    assert {"profile.court.name", "profile.parties", "profile.bench", "event:decided.date"} <= fields
    assert "step:passed:senate.date" not in fields  # Nigeria's law-making steps are for Acts


def test_a_document_says_its_family_and_kind_as_its_details_have_them(world):
    """Status and changes follows the record's family and kind (a judgment, a gazette issue, a compilation or a
    press release has no status of its own to record), not the catalogue's type."""
    reviewer = signed_in(world, "reviewer@example.org")
    before = reviewer.get(f"/api/documents/{ACT}").json()
    assert before["family"] == "legislation"
    reviewer.post(
        f"/api/documents/{ACT}/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": {"identity.family": "official_document", "identity.type": "press_release"},
        },
    )
    after = reviewer.get(f"/api/documents/{ACT}").json()
    assert (after["family"], after["document_type"]) == ("official_document", "press_release")


def test_details_are_suggested_from_the_gazette_the_certificate_and_the_assent():
    page = {
        "page": 1,
        "text": "Extraordinary Federal Republic of Nigeria Official Gazette No. 56 Lagos - 27th March, 2023 "
        "Vol. 110 Government Notice No. 24",
        "tables": [[["Act No.", "Short Title", "Page"], ["8", "Copyright Act, 2022 .. ..", "A179-243"]]],
        "furniture": ["Printed and Published by The Federal Government Printer, Lagos, Nigeria"],
        "nodes": [
            {"kind": "heading", "text": "EXPLANATORY MEMORANDUM"},
            {"kind": "paragraph", "text": "This Act."},
        ],
    }
    body = {
        "page": 2,
        "text": "An Act to repeal the Copyright Act, Cap C28, Laws of the Federation of Nigeria, 2004 and enact "
        "the Copyright Act 2022; and for related matters. [17th Day of March, 2023] Commencement "
        "ENACTED by the National Assembly of the Federal Republic of Nigeria — "
        "This Act may be cited as the Copyright Act, 2022.",
        "tables": [],
        "nodes": [],
    }
    end = {
        "page": 3,
        "text": "Date Passed by the Senate Date Passed by the House of Representatives 6th April, 2022. "
        "27th July, 2022. I certify that this Bill ... Acts Authentication Act Cap. A2, 2004. I ASSENT LS "
        "OJO O. A., fnia, fcia Clerk to the National Assembly 13th Day of February, 2023. "
        "MUHAMMADU BUHARI, GCFR President of the Federal Republic of Nigeria 17th Day of March, 2023.",
        "tables": [],
        "nodes": [],
    }
    found = details.suggest({"pages": [page, body, end]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    value = {key: s.get("value") for key, s in found.items()}
    assert value["gazette_number"] == "56" and value["gazette_date"] == "2023-03-27"
    assert value["gazette_volume"] == "110" and value["gazette_issue"] == "extraordinary"
    assert value["number"] == "8" and value["gazette_pages"] == "A179-243"
    assert value["official_publisher"] == "Federal Government Printer, Lagos"
    assert value["citation"] == "Copyright Act, No. 8, 2022" and value["text_form"] == "gazette_supplement"
    assert value["commencement_date"] == "2023-03-17" and value["summary"] == "This Act."
    assert value["passed_senate"] == "2022-04-06" and value["passed_house"] == "2022-07-27"
    assert value["authenticated_on"] == "2023-02-13"
    assert value["authenticated_by"] == "Ojo O. A., fnia, fcia, Clerk to the National Assembly"
    assert value["assent_date"] == "2023-03-17"
    assert value["assented_by"] == "Muhammadu Buhari, GCFR, President of the Federal Republic of Nigeria"
    assert value["relations"] == [
        {"kind": "repeals", "target": "Copyright Act, Cap C28, Laws of the Federation of Nigeria, 2004"}
    ]
    assert found["gazette_number"]["page"] == 1 and found["assent_date"]["page"] == 3
    assert details.initial(found)[0]["gazette_issue"] == "extraordinary"  # printed: in the first draft


@pytest.mark.parametrize("word", ["Commence-ment", "Commence- ment", "Commence ment", "COMMENCE-MENT"])
def test_a_commencement_date_is_found_where_the_margin_word_is_broken_over_two_lines(word):
    """Review runs of 2026-11-16 (Fifth Alteration Acts Nos. 6 and 9): the margin is narrow, the word is
    printed "Commence-" over "ment", and the reading keeps the break. The date beside it was then not
    found, the form offered "not stated in this copy" for a date the page prints, and an Act with no
    Schedule to the Bill was offered a long title ending in the date and the margin word."""
    body = {
        "page": 1,
        "text": "An Act to alter the Constitution of the Federal Republic of Nigeria, 1999 ; and for related "
        f"matters. [3rd day of March, 2023] {word} ENACTED BY THE National Assembly of the Federal "
        "Republic of Nigeria— 1. This Act may be cited as the Constitution (Alteration) Act, 2023.",
        "tables": [],
        "nodes": [],
    }
    found = details.suggest({"pages": [body]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    assert found["commencement_date"]["value"] == "2023-03-03" and found["commencement_date"]["page"] == 1
    assert found["long_title"]["value"].endswith("; and for related matters.")
    blank = {**body, "text": body["text"].replace("3rd day of March, 2023", " ")}
    if word[1].islower():  # a date left blank is recognised as before, with the word broken too
        left = details.suggest({"pages": [blank]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
        assert left["commencement_date"]["evidence"].startswith("The commencement date is left blank")


SCHEDULE_TITLES = [
    "Short Title of the Bill",
    "Long Title of the Bill",
    "Summary of the Contents of the Bill",
    "Date Passed by the Senate",
    "Date Passed by the House of Representatives",
]
SCHEDULE_VALUES = [
    "Constitution of The Federal Republic of Nigeria, 1999 (Fifth Alteration, No. 3) Bill, 2023.",
    "An Act to alter the Constitution of the Federal Republic of Nigeria, 1999 to change the names of "
    "Egbado North and Egbado South Local Government Areas ; and for related matters.",
    "This Bill alters the Constitution of the Federal Republic of Nigeria, 1999.",
    "24th January, 2023.",
    "25th January, 2023.",
]
SCHEDULE_NUMBERS = ["(1)", "(2)", "(3)", "(4)", "(5)"]


@pytest.mark.parametrize(
    "rows",
    [
        [SCHEDULE_NUMBERS, SCHEDULE_TITLES, SCHEDULE_VALUES],  # as the Fifth Alteration (No. 3) Act was read
        [SCHEDULE_TITLES, SCHEDULE_NUMBERS, SCHEDULE_VALUES],
        [
            [f"{n} {t}" for n, t in zip(SCHEDULE_NUMBERS, SCHEDULE_TITLES, strict=True)],
            SCHEDULE_VALUES,
        ],  # one row, as before
        [[t.upper() for t in SCHEDULE_TITLES], SCHEDULE_VALUES],
    ],
)
def test_the_schedule_is_read_when_its_column_numbers_are_a_row_of_their_own(rows):
    """Review run of 2026-11-17 (Fifth Alteration (No. 3) Act, page 6): the table's head was read as two
    rows, "(1) … (5)" above the column titles. The titles were looked for in the first row only and the
    values in the second, so the Bill's title and the dates each House passed it were not offered, and
    the long title was taken from the Act's first page."""
    body = {
        "page": 5,
        "text": "AN ACT TO ALTER THE CONSTITUTION ; AND FOR RELATED MATTERS. [3rd day of March, 2023] "
        "Commencement ENACTED by the National Assembly of the Federal Republic of Nigeria—",
        "tables": [],
        "nodes": [],
    }
    end = {"page": 6, "text": "SCHEDULE TO THE BILL", "tables": [rows], "nodes": []}
    found = details.suggest({"pages": [body, end]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    assert found["passed_senate"]["value"] == "2023-01-24" and found["passed_house"]["value"] == "2023-01-25"
    assert found["passed_senate"]["page"] == 6
    assert found["bill_title"]["value"] == SCHEDULE_VALUES[0].rstrip(".")
    assert found["long_title"]["value"] == SCHEDULE_VALUES[1] and found["long_title"]["page"] == 6


def test_a_table_with_no_values_under_its_titles_offers_no_schedule_details():
    end = {"page": 2, "text": "SCHEDULE", "tables": [[SCHEDULE_NUMBERS, SCHEDULE_TITLES]], "nodes": []}
    found = details.suggest({"pages": [end]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    assert "passed_senate" not in found and "bill_title" not in found


def test_the_passage_dates_are_found_before_a_certificate_printed_with_a_comma():
    """The same Act prints "I, certify that this Bill…": with no table read, the two dates before the
    certificate are the Houses' dates."""
    end = {
        "page": 3,
        "text": "Date Passed by the Senate Date Passed by the House of Representatives 24th January, 2023. "
        "25th January, 2023. I, certify that this Bill has been carefully compared by me",
        "tables": [],
        "nodes": [],
    }
    found = details.suggest({"pages": [end]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    assert found["passed_senate"]["value"] == "2023-01-24" and found["passed_house"]["value"] == "2023-01-25"


def test_an_issue_inferred_to_be_ordinary_is_suggested_not_filled_in():
    """An ordinary gazette does not print "Ordinary": inferred from the absence of "Extraordinary", it is
    suggested beside its field and left out of the first draft, which keeps what the front page prints."""
    front = {
        "page": 1,
        "text": "Federal Republic of Nigeria Official Gazette No. 12 Lagos - 4th May, 2023 Vol. 110",
        "tables": [],
        "furniture": [],
        "nodes": [],
    }
    found = details.suggest({"pages": [front]}, {"id": "x", "type": "act"}, {"jurisdiction": "ng"})
    assert found["gazette_issue"] == {
        "value": "ordinary",
        "page": 1,
        "evidence": "The gazette front page does not print the word Extraordinary",
        "inferred": True,
    }
    values, _ = record_view.first_draft(*record_view.from_legacy(*details.initial(found)))
    assert "publication.issue" not in values and values["publication.number"] == "12"
    assert record_view.suggestions_view(found)["publication.issue"]["value"] == "ordinary"


def test_a_certified_bill_marks_the_gazette_details_as_not_in_this_copy():
    body = {
        "page": 1,
        "text": "An Act to amend the X Act, No. 1, 2015; and for related matters. "
        "[ ] Commencement ENACTED by the National Assembly of the Federal Republic of Nigeria —",
        "tables": [],
        "nodes": [],
    }
    end = {
        "page": 2,
        "text": "I certify that this Bill ... Acts Authentication Act Cap. A2, 2004. "
        "SANI MAGAJI TAMBAWAL, fcna Clerk to the National Assembly 27th Day of February, 2024",
        "tables": [],
        "nodes": [],
    }
    found = details.suggest(
        {"pages": [body, end]}, {"id": "x", "type": "act", "title": "X (Amendment) Act, 2024"}, {}
    )
    assert found["text_form"]["value"] == "authenticated_bill"
    assert (
        found["gazette_number"]["absent"] == "not_in_source" and found["number"]["absent"] == "not_in_source"
    )
    assert found["commencement_date"]["absent"] == "not_in_source"
    assert found["assent_date"]["absent"] == "not_in_source"
    assert found["authenticated_by"]["value"] == "Sani Magaji Tambawal, fcna, Clerk to the National Assembly"
    assert found["relations"]["value"] == [{"kind": "amends", "target": "X Act, No. 1, 2015"}]


# --- OpenID Connect ----------------------------------------------------------------------------------

ISSUER = "https://accounts.example.org"


def id_token(**claims):
    payload = {
        "iss": ISSUER,
        "aud": "client-1",
        "exp": time.time() + 300,
        "email": "reviewer@example.org",
        "email_verified": True,
        **claims,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"eyJhbGciOiJSUzI1NiJ9.{encoded}.signature"


def provider(claims_for_nonce):
    def handle(request: httpx.Request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200, json={"authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token"}
            )
        form = parse_qs(request.content.decode())
        assert (
            form["code_verifier"][0] and form["redirect_uri"][0] == "https://review.example.org/auth/callback"
        )
        return httpx.Response(200, json={"id_token": claims_for_nonce()})

    return httpx.Client(transport=httpx.MockTransport(handle))


def oidc_flow(world, **claims):
    store, _ = world
    holder = {}
    config = auth.OIDCConfig(ISSUER, "client-1", "secret", "https://review.example.org")
    oidc = auth.OIDC(config, provider(lambda: id_token(nonce=claims.pop("nonce", holder["nonce"]), **claims)))
    browser = client(world, oidc=oidc, dev=False, host="review.example.org", scheme="https")
    location = browser.get("/auth/login", follow_redirects=False).headers["location"]
    query = parse_qs(urlsplit(location).query)
    assert query["code_challenge_method"] == ["S256"] and query["redirect_uri"] == [
        "https://review.example.org/auth/callback"
    ]
    with store.engine.connect() as db:
        from sqlalchemy import select

        from workbench.store import auth_flow

        holder["nonce"] = db.execute(select(auth_flow.c.nonce)).scalar()
    return browser, query["state"][0]


def test_oidc_sign_in_admits_a_verified_operator_once(world):
    browser, state = oidc_flow(world)
    signed = browser.get(f"/auth/callback?state={state}&code=abc")
    assert signed.status_code == 200 and "Signed in" in signed.text
    cookie = signed.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" in cookie
    again = browser.get(f"/auth/callback?state={state}&code=abc", follow_redirects=False)  # one use only
    assert again.status_code == 303 and again.headers["location"].startswith("/?signin=")


def test_a_sign_in_must_finish_in_the_browser_that_started_it(world):
    browser, state = oidc_flow(world)
    store, library = world
    elsewhere = TestClient(browser.app, base_url="https://review.example.org")  # no flow cookie
    response = elsewhere.get(f"/auth/callback?state={state}&code=abc", follow_redirects=False)
    assert response.headers["location"] == "/?signin=other_browser"
    assert "oa_review_session" not in response.headers.get("set-cookie", "")
    browser.cookies.set("oa_review_flow", "another-flow", domain="review.example.org", path="/auth")
    refused = browser.get(f"/auth/callback?state={state}&code=abc", follow_redirects=False)
    assert refused.headers["location"] == "/?signin=other_browser"
    assert "oa_review_session" not in browser.cookies


@pytest.mark.parametrize(
    ("claims", "reason"),
    [
        ({"aud": "someone-else"}, "failed"),
        ({"iss": "https://evil.example.org"}, "failed"),
        ({"nonce": "replayed"}, "expired"),
        ({"exp": time.time() - 10}, "expired"),
        ({"email_verified": False}, "unverified"),
        ({"email": "stranger@example.org"}, "not_operator"),
    ],
)
def test_oidc_sign_in_rejects_bad_claims_and_strangers_back_on_the_sign_in_page(world, claims, reason):
    # Refused sign-ins go back to the sign-in page with a reason from a fixed list, never free text.
    browser, state = oidc_flow(world, **claims)
    response = browser.get(f"/auth/callback?state={state}&code=abc", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/?signin={reason}"
    assert "oa_review_session" not in response.headers.get("set-cookie", "")


# --- document surface support and Akoma Ntoso --------------------------------------------------------


def test_unit_levels_are_kept_and_bounded(world):
    browser = signed_in(world, "reviewer@example.org")
    assert save(browser, units=[{"kind": "paragraph", "text": "(a) any law", "level": 2}]).status_code == 200
    assert browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"][0]["level"] == 2
    for bad in (4, -1, "2", True):
        assert (
            save(browser, expected=1, units=[{"kind": "paragraph", "text": "x", "level": bad}]).status_code
            == 422
        )


def test_page_regions_come_from_the_positional_readers_output(world):
    store, library = world
    folder = library.staging / "readings" / ACT
    folder.mkdir(parents=True)
    analyze = {
        "pages": [{"pageNumber": 1, "width": 8.5, "height": 11}],
        "paragraphs": [
            {
                "content": "1. Accounts prepared",
                "boundingRegions": [{"pageNumber": 1, "polygon": [1, 2, 7.5, 2, 7.5, 3.1, 1, 3.1]}],
            }
        ],
    }
    (folder / "azure.json").write_text(json.dumps({"raw": {"analyze": analyze}}))
    analyze["pages"][0]["lines"] = [{"content": "1. Accounts", "polygon": [1, 2, 7.5, 2, 7.5, 3.1, 1, 3.1]}]
    (folder / "azure.json").write_text(json.dumps({"raw": {"analyze": analyze}}))
    browser = signed_in(world, "reviewer@example.org")
    # The lines alone, for the structure screen; none recorded for page 2 is an empty list, never a guess.
    [line] = browser.get(f"/api/documents/{ACT}/pages/1/lines").json()["lines"]
    assert (
        line["text"] == "1. Accounts"
        and line == browser.get(f"/api/documents/{ACT}/pages/1").json()["lines"][0]
    )
    assert browser.get(f"/api/documents/{ACT}/pages/2/lines").json() == {"lines": []}
    assert client(world).get(f"/api/documents/{ACT}/pages/1/lines").status_code == 401
    region = browser.get(f"/api/documents/{ACT}/pages/1").json()["regions"][0]
    assert region["text"] == "1. Accounts prepared"
    assert [round(v, 3) for v in region["box"]] == [
        round(1 / 8.5, 3),
        round(2 / 11, 3),
        round(7.5 / 8.5, 3),
        round(3.1 / 11, 3),
    ]


def test_akoma_ntoso_export_is_well_formed_and_structured(world):
    import xml.etree.ElementTree as ET

    from workbench import akn

    browser = signed_in(world, "reviewer@example.org")
    units = [
        {"kind": "heading", "text": "TEST ACT"},
        {"kind": "paragraph", "text": "ENACTED by the National Assembly —"},
        {"kind": "heading", "text": "PART I — PRELIMINARY"},
        {"kind": "paragraph", "text": "80. (1) The Commission —", "notes": ["Promotion of renewables"]},
        {"kind": "list_item", "marker": "(a)", "text": "shall promote; and"},
        {"kind": "paragraph", "text": "(2) In granting licences."},
    ]
    save(browser, units=units)
    response = browser.get(f"/api/documents/{ACT}/akn")
    assert response.headers["content-type"].startswith("application/akn+xml")
    root = ET.fromstring(response.content)
    ns = {"a": akn.NS}
    assert root.find("a:act/a:preamble/a:formula", ns).get("name") == "enactingText"
    section = root.find("a:act/a:body/a:part/a:section", ns)
    assert section.get("eId") == "sec_80" and section.find("a:heading", ns).text == "Promotion of renewables"
    subsections = section.findall("a:subsection", ns)
    assert [s.get("eId") for s in subsections] == ["sec_80__subsec_1", "sec_80__subsec_2"]
    assert subsections[0].find("a:paragraph", ns).get("eId") == "sec_80__subsec_1__para_a"
    assert root.find("a:act/a:meta/a:identification/a:FRBRWork/a:FRBRcountry", ns).get("value") == "ng"


# --- Act-wide tools ------------------------------------------------------------------------------


def test_search_and_replace_across_pages_writes_attributed_revisions(world):
    browser = signed_in(world, "reviewer@example.org")
    found = browser.get(f"/api/documents/{ACT}/search", params={"q": "section"}).json()
    assert [(h["page"], h["match"]) for h in found["hits"]] == [(1, "section")]
    assert (
        browser.get(f"/api/documents/{ACT}/search", params={"q": "Sect", "case": True}).json()["hits"] == []
    )
    assert (
        browser.get(f"/api/documents/{ACT}/search", params={"q": "sect", "word": True}).json()["hits"] == []
    )
    assert browser.get(f"/api/documents/{ACT}/search", params={"q": ""}).status_code == 422
    result = browser.post(
        f"/api/documents/{ACT}/replace",
        json={
            "find": "198",
            "replace": "199",
            "word": True,
            "pages": {str(p): r for p, r in found["revisions"].items()},
        },
    ).json()
    assert result == {
        "changed": [{"page": 1, "revision": 1, "replacements": 1}],
        "conflicts": [],
        "to_check": [],
    }
    page = browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]
    assert page["units"][0]["text"].endswith("section 199 of this Act.") and page["status"] == "edited"
    assert (
        page["author"] == "reviewer@example.org"
        and "Replaced '198' with '199'"
        in browser.get(f"/api/documents/{ACT}/pages/1").json()["history"][0]["comment"]
    )
    stale = browser.post(
        f"/api/documents/{ACT}/replace", json={"find": "Act", "replace": "ACT", "pages": {"1": 0}}
    ).json()
    assert stale["conflicts"] == [1]  # the preview was older than the page


def test_replacing_across_the_act_keeps_formatting_on_the_same_words():
    units = [
        {
            "kind": "paragraph",
            "text": "The Tax is due; the tax rate is 3%.",
            "marks": [
                {"type": "bold", "start": 4, "end": 7},  # the match itself
                {"type": "italic", "start": 16, "end": 28},  # "the tax rate", a match inside
                {"type": "superscript", "start": 32, "end": 33},  # "3", after both matches
            ],
        },
        {"kind": "paragraph", "text": "Untouched", "marks": [{"type": "bold", "start": 0, "end": 9}]},
    ]
    replaced, count = content.replace_in(units, "tax", "levy", False, True)
    assert count == 2
    assert replaced[0]["text"] == "The levy is due; the levy rate is 3%."
    marked = {m["type"]: replaced[0]["text"][m["start"] : m["end"]] for m in replaced[0]["marks"]}
    assert marked == {"bold": "levy", "italic": "the levy rate", "superscript": "3"}
    assert replaced[1] == units[1] and units[0]["text"].startswith("The Tax")  # a copy; the rest as it was
    removed, _ = content.replace_in(units, "Tax", "", True, True)
    assert removed[0]["text"] == "The  is due; the tax rate is 3%." and all(
        m["type"] != "bold" for m in removed[0]["marks"]
    )
    assert content.validate_units(removed) == removed


def test_the_stream_returns_final_content_for_continuous_reading(world):
    browser = signed_in(world, "reviewer@example.org")
    stream = browser.get(f"/api/documents/{ACT}/stream", params={"start": 1, "count": 5}).json()
    assert stream["total"] == 2 and [p["page"] for p in stream["pages"]] == [1, 2]
    assert stream["pages"][0]["open_high"] == 1 and stream["pages"][0]["units"][0]["notes"] == ["Accounts"]


def test_documents_other_than_legislation_export_as_akn_documents():
    import xml.etree.ElementTree as ET

    from workbench import akn

    judgment = {
        "id": "ng-judgment-2024-1",
        "title": "A v B",
        "year": 2024,
        "type": "judgment",
        "jurisdiction": "ng",
    }
    pages = [
        {
            "page": 1,
            "units": [
                {"kind": "heading", "text": "JUDGMENT"},
                {"kind": "paragraph", "text": "1. The appeal is allowed."},
            ],
        }
    ]
    root = ET.fromstring(akn.build(judgment, pages, "0" * 64))
    ns = {"a": akn.NS}
    doc = root.find("a:doc", ns)
    assert doc.get("name") == "judgment"
    assert (
        doc.find("a:meta/a:identification/a:FRBRWork/a:FRBRuri", ns).get("value")
        == "/akn/ng/doc/2024/judgment-2024-1"
    )
    assert [p.text for p in doc.findall("a:mainBody/a:p", ns)] == ["1. The appeal is allowed."]


def test_overview_summarises_documents_and_where_to_continue(world):
    browser = signed_in(world, "reviewer@example.org")
    first = browser.get("/api/overview").json()
    assert first["totals"] == {
        "documents": 1,
        "pages": 2,
        "checked": 0,
        "open_high": 1,
        "approved": 0,
        "ready": 0,
    }
    assert first["types"] == ["act"] and first["resume"] is None
    listed = browser.get("/api/documents").json()
    assert listed["total"] == 1 and listed["documents"][0]["status"] == "Not started"
    save(browser)  # page 1 checked
    after = browser.get("/api/overview").json()
    assert after["resume"]["page"] == 2 and after["resume"]["id"] == ACT
    assert after["activity"][0]["action"] == "page_saved"
    row = browser.get("/api/documents").json()["documents"][0]
    assert row["checked"] == 1 and row["status"] == "In review"


def test_a_new_copy_builds_its_summaries_before_taking_visitors(world, monkeypatch, capsys):
    # Off unless set: a copy starts as before.
    with client(world):
        pass
    assert "Summaries" not in capsys.readouterr().out
    monkeypatch.setenv("ALVARY_REVIEW_WARM_SECONDS", "30")
    with client(world) as browser:
        assert "Summaries ready: 1 documents" in capsys.readouterr().out
        assert browser.post("/auth/dev", json={"email": "reviewer@example.org"}).status_code == 200
        assert browser.get("/api/overview").json()["totals"]["documents"] == 1


def the_lists(browser):
    tasks = [{**t, "age_days": None} for t in browser.get("/api/queue").json()["tasks"]]
    listed = browser.get("/api/documents").json()["documents"]
    return json.loads(re.sub(r'"checked_at": "[^"]+"', '"checked_at": ""', json.dumps([listed, tasks])))


def test_the_next_copy_reads_the_summaries_kept_and_opens_no_document(world, monkeypatch):
    store, library = world
    first = signed_in(world, "reviewer@example.org")
    save(first)
    shown = the_lists(first)
    assert shown[0][0]["checked"] == 1 and store.kept_summaries(kept_summaries.SHAPE)
    second = signed_in(world, "reviewer@example.org")
    with monkeypatch.context() as closed:
        closed.setattr(library, "reading", lambda act_id: pytest.fail("a document was opened"))
        assert the_lists(second) == shown
    # A page saved since: made again.
    save(second, page=2)
    third = signed_in(world, "reviewer@example.org")
    assert the_lists(third)[0][0]["checked"] == 2


@pytest.mark.parametrize("change", ["setting", "reading", "status"])
def test_a_kept_summary_is_not_used_when_what_it_was_made_from_changed(world, monkeypatch, change):
    store, library = world
    save(signed_in(world, "reviewer@example.org"))
    the_lists(signed_in(world, "reviewer@example.org"))
    if change == "setting":
        monkeypatch.setenv("ALVARY_REVIEW_STATUS_GATE", "on")
    elif change == "reading":
        path = library.staging_for(ACT) / f"{ACT}.reading.json"
        path.write_text(path.read_text() + "\n")
    else:  # saved on another language version: the work's status is this one's too
        monkeypatch.setattr(store, "status_stamps", lambda: {library.listed(ACT).get("work") or ACT: 1})
    opened, real = [], library.reading
    monkeypatch.setattr(library, "reading", lambda act_id: opened.append(act_id) or real(act_id))
    the_lists(signed_in(world, "reviewer@example.org"))
    assert ACT in opened


def test_after_a_release_the_lists_show_the_summaries_kept_while_they_are_made_again(
    world, monkeypatch, capsys
):
    store, library = world
    save(signed_in(world, "reviewer@example.org"))
    the_lists(signed_in(world, "reviewer@example.org"))
    (row,) = store.kept_summaries(kept_summaries.SHAPE).values()
    monkeypatch.setattr(kept_summaries, "code", lambda: "f" * 64)  # the new release
    monkeypatch.setenv("ALVARY_REVIEW_WARM_SECONDS", "30")
    with client(world) as browser:
        out = capsys.readouterr().out
        assert "Summaries ready: 1 documents" in out
        assert "Summaries made again after a release: 1 documents" in out
        assert browser.post("/auth/dev", json={"email": "reviewer@example.org"}).status_code == 200
        assert browser.get("/api/documents").json()["documents"][0]["checked"] == 1
    (again,) = store.kept_summaries(kept_summaries.SHAPE).values()
    assert again[1] == "f" * 64 and again[0] == row[0]
    # One of another shape is never read.
    assert store.kept_summaries(kept_summaries.SHAPE + 1) == {}


def approved_and_listed(world):
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    assert approve(approver).json()["revision"] == 1
    [country] = approver.get("/api/publishing").json()["countries"]
    assert [d["id"] for d in country["documents"]] == [ACT]
    return country


def test_the_publishing_page_opens_no_document_whose_summary_is_kept(world, monkeypatch):
    store, library = world
    shown = approved_and_listed(world)
    second = signed_in(world, "approver@example.org")
    with monkeypatch.context() as closed:
        for name in ("reading", "act"):
            closed.setattr(library, name, lambda act_id: pytest.fail("a document was opened"))
        assert second.get("/api/publishing").json()["countries"] == [shown]
    # Changed since its approval: made again, and no longer shown as it was.
    save(second, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Citation and start."}])
    assert second.get("/api/publishing").json()["countries"][0]["documents"] == []


def test_the_publishing_page_makes_a_summary_an_earlier_release_kept_without_its_place(world, monkeypatch):
    store, library = world
    shown = approved_and_listed(world)
    with store.engine.begin() as db:
        body = json.loads(db.execute(text("SELECT body FROM kept_summary")).scalar_one())
        assert body.pop("place")
        db.execute(text("UPDATE kept_summary SET body = :body"), {"body": json.dumps(body)})
    later = signed_in(world, "approver@example.org")
    assert later.get("/api/publishing").json()["countries"] == [shown]
    assert next(iter(store.kept_summaries(kept_summaries.SHAPE).values()))[2]["place"]
    with monkeypatch.context() as closed:
        closed.setattr(library, "reading", lambda act_id: pytest.fail("opened a second time"))
        assert later.get("/api/publishing").json()["countries"] == [shown]


def test_an_earlier_releases_summary_does_not_stand_when_it_cannot_be_made_again(world, monkeypatch, capsys):
    store, library = world
    save(signed_in(world, "reviewer@example.org"))
    the_lists(signed_in(world, "reviewer@example.org"))
    with store.engine.begin() as db:
        db.execute(
            text("UPDATE kept_summary SET code = 'old', body = replace(body, 'In review', 'Approved')")
        )
    monkeypatch.setenv("ALVARY_REVIEW_WARM_SECONDS", "30")
    real = library.reading
    monkeypatch.setattr(library, "reading", lambda act_id: (_ for _ in ()).throw(RuntimeError("store away")))
    with client(world) as browser:
        assert "Summaries not built at start (RuntimeError: store away)" in capsys.readouterr().out
        monkeypatch.setattr(library, "reading", real)
        assert browser.post("/auth/dev", json={"email": "reviewer@example.org"}).status_code == 200
        assert browser.get("/api/documents").json()["documents"][0]["status"] == "In review"


def test_the_lists_are_made_when_summaries_can_be_neither_read_nor_kept(world, monkeypatch):
    store, _ = world
    save(signed_in(world, "reviewer@example.org"))
    for name in ("kept_summaries", "keep_summaries"):
        monkeypatch.setattr(store, name, lambda *_: (_ for _ in ()).throw(RuntimeError("no table")))
    assert the_lists(signed_in(world, "reviewer@example.org"))[0][0]["checked"] == 1


def test_a_failed_warm_up_never_stops_a_copy_from_starting(world, monkeypatch, capsys):
    store, library = world
    monkeypatch.setenv("ALVARY_REVIEW_WARM_SECONDS", "30")
    monkeypatch.setattr(
        store, "activity_stamps", lambda: (_ for _ in ()).throw(RuntimeError("database away"))
    )
    with client(world) as browser:
        assert "Summaries not built at start (RuntimeError: database away)" in capsys.readouterr().out
        assert browser.get("/api/me").status_code in (200, 401)


def test_unit_alignment_is_kept_and_validated(world):
    browser = signed_in(world, "reviewer@example.org")
    heading = [{"kind": "heading", "text": "PART I — PRELIMINARY PROVISIONS", "align": "left"}]
    assert save(browser, units=heading).status_code == 200
    assert browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"][0]["align"] == "left"
    justified = [
        {"kind": "paragraph", "marker": "3.", "text": "(1) The Federal Government", "align": "justify"}
    ]
    assert save(browser, expected=1, units=justified).status_code == 200
    assert browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"][0]["align"] == "justify"
    assert (
        save(browser, expected=2, units=[{"kind": "heading", "text": "x", "align": "middle"}]).status_code
        == 422
    )


def test_character_formatting_is_validated_and_exported_as_akn_inline(world):
    import xml.etree.ElementTree as ET

    from workbench import akn

    browser = signed_in(world, "reviewer@example.org")
    unit = {
        "kind": "paragraph",
        "marker": "(a)",
        "text": "the 1st Schedule applies",
        "marks": [{"type": "superscript", "start": 5, "end": 7}, {"type": "italic", "start": 8, "end": 16}],
    }
    assert save(browser, units=[unit]).status_code == 200
    stored = browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"][0]
    assert stored["marks"] == unit["marks"]
    assert (
        save(
            browser, expected=1, units=[{**unit, "marks": [{"type": "bold", "start": 0, "end": 99}]}]
        ).status_code
        == 422
    )
    assert (
        save(
            browser, expected=1, units=[{**unit, "marks": [{"type": "font-size", "start": 0, "end": 2}]}]
        ).status_code
        == 422
    )
    p = akn.unit_paragraph(unit)
    ns = {"a": akn.NS}
    assert "".join(p.itertext()) == "(a) the 1st Schedule applies"
    assert p.find("a:sup", ns).text == "st" and p.find("a:i", ns).text == "Schedule"
    ET.tostring(p)  # well formed


def test_the_public_preview_shows_the_latest_saved_pages_as_readers_would(world):
    browser = signed_in(world, "reviewer@example.org")
    unit = {
        "kind": "paragraph",
        "marker": "1.",
        "marker_source": ["azure"],
        "text": "Accounts prepared under section 199 of this Act.",
        "marks": [{"type": "bold", "start": 0, "end": 8}],
        "notes": ["Accounts"],
        "align": "justify",
    }
    assert save(browser, units=[unit]).status_code == 200
    preview = browser.get(f"/api/documents/{ACT}/public-preview").json()
    source = preview["source"]
    assert source["id"] == ACT and source["document_type"] == "act" and source["jurisdiction_id"] == "ng"
    # Rights and currentness are not asserted by the preview: the public defaults show.
    assert source["rights_status"] == "RIGHTS_UNDER_REVIEW" and source["legal_status"] == "unknown"
    first, second = preview["pages"]
    assert first["checked"] and not second["checked"]
    assert first["blocks"] == [{key: value for key, value in unit.items() if key != "marker_source"}]
    assert second["blocks"] == [{"kind": "paragraph", "text": "2. Citation."}]
    assert {k: preview["status"][k] for k in ("approved", "pages", "checked_pages")} == {
        "approved": False,
        "pages": 2,
        "checked_pages": 1,
    }
    assert (
        preview["details"]["status"] == "suggested"
        and preview["details"]["details"]["identity.family"] == "legislation"
    )
    assert preview["review"]["reviewers"] == ["Rev"] and preview["review"]["approval"] is None
    assert preview["review"]["readers"]["primary"] == "Google Document AI Layout Parser"
    assert [d["format"] for d in preview["downloads"]] == ["TXT", "XML", "PDF"]
    page = browser.get(f"/preview/{ACT}")
    assert page.status_code == 200 and "/static/public-preview/preview.js" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]


def rwanda_collection(folder, monkeypatch):
    """A second collection beside the first: one Rwandan law in two of its language versions, each
    a reading taken from the gazette's text layer, with its boxes and a flag for comparison."""
    from ingestion import rw_gazette as RG

    folder.mkdir()
    lines = {
        "en": [{"text": "Article One: Purpose", "x0": 300, "y0": 70, "x1": 420, "y1": 80, "page": 3}],
        "fr": [{"text": "Article premier : Objet", "x0": 530, "y0": 70, "x1": 660, "y1": 80, "page": 3}],
    }
    documents = []
    for language, printed in lines.items():
        nodes = RG.structure([{**line, "text": "We, EXAMPLE Name,"} for line in printed] + printed, language)
        nodes[-1].setdefault("flags", []).append({"severity": "low", "kind": "heading_form", "primary": "x"})
        reading = RG.reading(
            nodes, {3: ["Official Gazette n° 11 of 16/03/2026"]}, "0" * 64, {}, {3: (842.0, 595.0)}
        )
        doc_id = f"rw-law-009-2026-{language}"
        (folder / f"{doc_id}.reading.json").write_text(json.dumps(reading))
        documents.append(
            {
                "id": doc_id,
                "type": "law",
                "title": "Law n° 009/2026 of 12/03/2026 governing examples",
                "year": 2026,
                "jurisdiction": "rw",
                "language": language,
                "work": "rw-law-009-2026",
                "suggested": {
                    "identity.family": "legislation",
                    "identity.type": "law",
                    "identity.number.value": "009/2026",
                    "step:promulgated.person": "EXAMPLE Name, President of the Republic",
                    "expressions": [{"language": "rw"}, {"language": "en"}, {"language": "fr"}],
                },
            }
        )
    (folder / "manifest.json").write_text(
        json.dumps({"collection": "rw-test", "jurisdiction": "rw", "documents": documents})
    )
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(folder))


def test_a_second_collection_reviews_each_language_version_and_shares_the_laws_details(tmp_path, monkeypatch):
    rwanda_collection(tmp_path / "rw", monkeypatch)
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    world = (store, content.Library(tmp_path))
    reviewer = signed_in(world, "reviewer@example.org")
    ids = [d["id"] for d in reviewer.get("/api/documents?limit=200").json()["documents"]]
    assert ACT in ids and {"rw-law-009-2026-en", "rw-law-009-2026-fr"} <= set(ids)
    page = reviewer.get("/api/documents/rw-law-009-2026-fr/pages/3").json()
    assert page["regions"][0]["box"][0] > 0.6  # the French column, on the right of the page
    assert "Article premier : Objet" in [line["text"] for line in page["lines"]]
    assert page["flags"][0]["compare"] is True
    details = reviewer.get("/api/documents/rw-law-009-2026-en/details").json()
    fields = {f["key"] for f in details["standard"]["fields"]}
    assert "step:sealed.person" in fields  # Rwanda's procedure, not Nigeria's
    values = details["record"]["details"]
    assert values["step:promulgated.person"] == "EXAMPLE Name, President of the Republic"
    assert [row["this_text"] for row in values["expressions"]] == ["no", "yes", "no"]
    saved = reviewer.post(
        "/api/documents/rw-law-009-2026-en/details",
        json={"expected_revision": 0, "status": "draft", "details": {**values, "identity.year": "2026"}},
    )
    assert saved.json() == {"revision": 1}
    french = reviewer.get("/api/documents/rw-law-009-2026-fr/details").json()
    assert french["history"][0]["revision"] == 1  # one record for the law, whichever version is open
    assert [row["this_text"] for row in french["record"]["details"]["expressions"]] == ["no", "no", "yes"]


def _rwanda_constitution_world(tmp_path, monkeypatch, *, kind="constitution", extra_suggested=None):
    folder = tmp_path / "rw"
    rwanda_collection(folder, monkeypatch)
    manifest = json.loads((folder / "manifest.json").read_text())
    base_suggested = {
        "identity.family": "constitution",
        "identity.type": kind,
        "identity.title": "The Constitution of the Republic of Rwanda",
        "identity.full_title": "The Constitution of the Republic of Rwanda of 2003 revised in 2015 and 2023",
        "identity.year": "2023",
        "publication.name": "Official Gazette of the Republic of Rwanda",
        "publication.number": "Special",
        "publication.date": "2023-08-04",
        "step:adopted:deputies.date": "2023-07-05",
        "step:promulgated.date": "2023-08-04",
        "step:promulgated.person": "KAGAME Paul",
        "step:countersigned.person": "Dr NGIRENTE Edouard",
        "step:sealed.person": "Dr UGIRASHEBUJA Emmanuel",
        "step:published.date": "2023-08-04",
        "made_up.field": "extra reader fact",
        "expressions": [
            {"language": "rw", "title": "Itegeko Nshinga rya Repubulika y'u Rwanda"},
            {"language": "en", "title": "The Constitution of the Republic of Rwanda"},
            {"language": "fr", "title": "Constitution de la République du Rwanda"},
        ],
        **(extra_suggested or {}),
    }
    evidence = {
        "step:promulgated.date": {
            "value": "2023-08-04",
            "page": 149,
            "evidence": "Kigali, on 04/08/2023",
        }
    }
    docs = []
    for doc in manifest["documents"]:
        lang = doc["language"]
        new_id = f"rw-constitution-2023-08-04-{lang}"
        (folder / f"{doc['id']}.reading.json").rename(folder / f"{new_id}.reading.json")
        docs.append(
            {
                **doc,
                "id": new_id,
                "type": kind,
                "title": "The Constitution of the Republic of Rwanda",
                "year": 2023,
                "work": "rw-constitution-2023-08-04",
                "versions": {"en": "rw-constitution-2023-08-04-en", "fr": "rw-constitution-2023-08-04-fr"},
                "suggested": base_suggested,
                "suggested_evidence": evidence,
            }
        )
    manifest["documents"] = docs
    (folder / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    return store, content.Library(tmp_path)


def test_rwandan_constitution_details_filter_left_out_steps_save_and_confirm(tmp_path, monkeypatch):
    world = _rwanda_constitution_world(tmp_path, monkeypatch, kind="constitution")
    reviewer = signed_in(world, "reviewer@example.org")
    act_id = "rw-constitution-2023-08-04-en"

    got = reviewer.get(f"/api/documents/{act_id}/details").json()
    field_keys = {f["key"] for f in got["standard"]["fields"]}
    details = got["record"]["details"]
    absent = got["record"]["absent"]
    assert set(details) <= field_keys
    assert set(absent) <= field_keys
    assert details["publication.date"] == "2023-08-04"
    assert len(got["notices"]) == 1
    notice = got["notices"][0]
    assert "Adopted by the Chamber of Deputies 2023-07-05" in notice
    assert "Promulgated by the President of the Republic 2023-08-04 (KAGAME Paul), p. 149" in notice
    assert "Countersigned by the Prime Minister (Dr NGIRENTE Edouard)" in notice
    assert "Seen and sealed with the Seal of the Republic (Dr UGIRASHEBUJA Emmanuel)" in notice
    assert "Published in the Official Gazette 2023-08-04" in notice
    assert "Made up field: extra reader fact" in notice
    assert "They are not saved with these details." in notice

    # Change one visible field and POST what was returned: saves as revision 1.
    edited = {**details, "publication.volume": "Year 62"}
    saved = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={"expected_revision": 0, "status": "draft", "details": edited, "absent": absent},
    )
    assert saved.status_code == 200
    assert saved.json() == {"revision": 1}

    reloaded = reviewer.get(f"/api/documents/{act_id}/details").json()
    assert reloaded["record"]["details"]["publication.volume"] == "Year 62"
    assert reloaded["record"]["details"]["publication.date"] == "2023-08-04"
    assert reloaded["notices"] == []

    # The same record confirms once every detail is given or accounted for.
    confirm_details = {
        **reloaded["record"]["details"],
        "text.form": "gazette_publication",
        "event:adopted.date": "2023-07-05",
        "event:commenced.date": "2023-08-04",
    }
    confirm_absent = {
        **reloaded["record"]["absent"],
        **{key: "not_in_source" for key in reloaded["missing"] if key not in confirm_details},
    }
    confirmed = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={
            "expected_revision": 1,
            "status": "confirmed",
            "details": confirm_details,
            "absent": confirm_absent,
        },
    )
    assert confirmed.status_code == 200, confirmed.json()
    assert confirmed.json() == {"revision": 2}
    final = reviewer.get(f"/api/documents/{act_id}/details").json()
    assert final["record"]["status"] == "confirmed"
    assert final["missing"] == []


def test_rwandan_constitutional_amendment_keeps_signing_steps_across_siblings(tmp_path, monkeypatch):
    world = _rwanda_constitution_world(tmp_path, monkeypatch, kind="constitutional_amendment")
    reviewer = signed_in(world, "reviewer@example.org")
    en_id = "rw-constitution-2023-08-04-en"
    fr_id = "rw-constitution-2023-08-04-fr"

    got = reviewer.get(f"/api/documents/{en_id}/details").json()
    field_keys = {f["key"] for f in got["standard"]["fields"]}
    details = got["record"]["details"]
    assert set(details) <= field_keys
    for key in (
        "step:adopted:deputies.date",
        "step:promulgated.date",
        "step:promulgated.person",
        "step:countersigned.person",
        "step:sealed.person",
        "step:published.date",
    ):
        assert key in details
    assert "made_up.field" not in details
    assert any("Made up field: extra reader fact" in n for n in got["notices"])

    saved = reviewer.post(
        f"/api/documents/{en_id}/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": details,
            "absent": got["record"]["absent"],
        },
    )
    assert saved.status_code == 200
    assert saved.json() == {"revision": 1}

    sibling = reviewer.get(f"/api/documents/{fr_id}/details").json()
    assert sibling["record"]["details"]["step:promulgated.date"] == "2023-08-04"
    assert sibling["record"]["details"]["step:promulgated.person"] == "KAGAME Paul"
    assert sibling["record"]["details"]["step:countersigned.person"] == "Dr NGIRENTE Edouard"
    assert sibling["record"]["details"]["step:sealed.person"] == "Dr UGIRASHEBUJA Emmanuel"
    assert sibling["record"]["details"]["step:adopted:deputies.date"] == "2023-07-05"


def test_saved_record_with_unknown_keys_is_filtered_named_and_resaveable(tmp_path, monkeypatch):
    store, library = _rwanda_constitution_world(tmp_path, monkeypatch, kind="constitution")
    reviewer = signed_in((store, library), "reviewer@example.org")
    act_id = "rw-constitution-2023-08-04-en"

    # Simulate a previously saved revision that holds keys the form no longer has.
    store.save_details(
        "rw-constitution-2023-08-04",
        0,
        "reviewer@example.org",
        details={
            "identity.family": "constitution",
            "identity.type": "constitution",
            "identity.title": "The Constitution of the Republic of Rwanda",
            "publication.date": "2023-08-04",
            "step:promulgated.date": "2023-08-04",
            "step:promulgated.person": "KAGAME Paul",
            "stale.key": "old value",
        },
        absent={"step:countersigned.date": "not_in_source"},
        status="draft",
        comment="legacy revision",
    )

    got = reviewer.get(f"/api/documents/{act_id}/details").json()
    field_keys = {f["key"] for f in got["standard"]["fields"]}
    assert set(got["record"]["details"]) <= field_keys
    assert set(got["record"]["absent"]) <= field_keys
    assert len(got["notices"]) == 1
    assert "Promulgated by the President of the Republic 2023-08-04 (KAGAME Paul)" in got["notices"][0]
    assert "Stale key: old value" in got["notices"][0]

    saved = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={
            "expected_revision": 1,
            "status": "draft",
            "details": got["record"]["details"],
            "absent": got["record"]["absent"],
        },
    )
    assert saved.status_code == 200
    assert saved.json() == {"revision": 2}
    reloaded = reviewer.get(f"/api/documents/{act_id}/details").json()
    assert reloaded["notices"] == []
    # History keeps the earlier revision intact.
    assert len(store.detail_history("rw-constitution-2023-08-04")) == 2

    # Unchanged: a POST naming an unknown key is still refused strictly.
    refused = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={
            "expected_revision": 2,
            "status": "draft",
            "details": {**reloaded["record"]["details"], "step:promulgated.date": "2023-08-04"},
            "absent": reloaded["record"]["absent"],
        },
    )
    assert refused.status_code == 422
    assert "unknown details: step:promulgated.date" in refused.json()["message"]


def test_details_fields_endpoint_and_kind_change_both_directions(tmp_path, monkeypatch):
    world = _rwanda_constitution_world(tmp_path, monkeypatch, kind="constitution")
    reviewer = signed_in(world, "reviewer@example.org")
    act_id = "rw-constitution-2023-08-04-en"

    # Unauthenticated caller is refused.
    anon = TestClient(create_app(*world, dev_login=True), base_url="http://127.0.0.1")
    assert (
        anon.get(f"/api/documents/{act_id}/details/fields?family=constitution&kind=constitution").status_code
        == 401
    )

    # Returns the form schema for the requested pair at the document's place, read-only.
    amendment = reviewer.get(
        f"/api/documents/{act_id}/details/fields?family=constitution&kind=constitutional_amendment"
    )
    assert amendment.status_code == 200
    amendment_keys = {f["key"] for f in amendment.json()["fields"]}
    assert "step:promulgated.date" in amendment_keys
    assert "step:sealed.person" in amendment_keys
    assert "event:adopted.date" not in amendment_keys

    constitution = reviewer.get(
        f"/api/documents/{act_id}/details/fields?family=constitution&kind=constitution"
    )
    assert constitution.status_code == 200
    constitution_keys = {f["key"] for f in constitution.json()["fields"]}
    assert "event:adopted.date" in constitution_keys
    assert "step:promulgated.date" not in constitution_keys

    # Mismatched family and kind is refused with the same 422 the save uses.
    bad = reviewer.get(f"/api/documents/{act_id}/details/fields?family=constitution&kind=law")
    assert bad.status_code == 422
    assert "family" in bad.json()["message"].lower()

    # Switching constitution -> constitutional_amendment and back saves cleanly when sending only new kind's keys.
    initial = reviewer.get(f"/api/documents/{act_id}/details").json()
    to_amendment = {
        k: v
        for k, v in {
            **initial["record"]["details"],
            "identity.family": "constitution",
            "identity.type": "constitutional_amendment",
            "step:promulgated.date": "2023-08-04",
        }.items()
        if k in amendment_keys
    }
    r1 = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={"expected_revision": 0, "status": "draft", "details": to_amendment, "absent": {}},
    )
    assert r1.status_code == 200 and r1.json() == {"revision": 1}

    after1 = reviewer.get(f"/api/documents/{act_id}/details").json()
    assert after1["record"]["details"]["identity.type"] == "constitutional_amendment"
    assert after1["record"]["details"]["step:promulgated.date"] == "2023-08-04"

    to_constitution = {
        k: v
        for k, v in {
            **after1["record"]["details"],
            "identity.family": "constitution",
            "identity.type": "constitution",
            "event:adopted.date": "2023-07-05",
        }.items()
        if k in constitution_keys
    }
    r2 = reviewer.post(
        f"/api/documents/{act_id}/details",
        json={"expected_revision": 1, "status": "draft", "details": to_constitution, "absent": {}},
    )
    assert r2.status_code == 200 and r2.json() == {"revision": 2}
    after2 = reviewer.get(f"/api/documents/{act_id}/details").json()
    assert after2["record"]["details"]["identity.type"] == "constitution"
    assert after2["record"]["details"]["event:adopted.date"] == "2023-07-05"
    assert "step:promulgated.date" not in after2["record"]["details"]


def test_a_rwandan_laws_authority_is_suggested_with_its_words_and_stays_blank_until_the_reviewer_uses_it(
    tmp_path, monkeypatch
):
    """Owner decision 2026-10-21: machines may suggest legal facts, never pre-fill them. The gazette reader
    suggests what each language version is worth as law, with the sentence that says so and its page; the
    field stays empty until the reviewer presses "Use suggestion", and a record confirmed without it
    publishes the authority as unknown."""
    from test_rw_gazette import read_law

    from operations import publish
    from schema.jurisdictions import registry
    from workbench.review import Review

    values, legal, inferred, _ = read_law()
    folder = tmp_path / "rw"
    rwanda_collection(folder, monkeypatch)
    manifest = json.loads((folder / "manifest.json").read_text())
    for document in manifest["documents"]:
        document |= {"suggested": values, "suggested_legal": legal, "suggested_inferred": inferred}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    library = content.Library(tmp_path)
    reviewer = signed_in((store, library), "reviewer@example.org")
    shown = reviewer.get("/api/documents/rw-law-009-2026-en/details").json()
    draft = shown["record"]["details"]
    # The details as printed are filled in; the legal facts are not.
    assert draft["identity.number.printed"] == "Law n° 009/2026" and draft["publication.date"] == "2026-03-16"
    assert [{k for k in row if k.startswith("authority")} for row in draft["expressions"]] == [set()] * 3
    assert "step:commenced.date" not in draft and "profile.commencement" not in draft
    assert "step:commenced.date" in shown["missing"]  # to give or account for, not taken from the reader
    # Beside the empty fields, what the editor shows: each suggestion with its words and page.
    adopted = "This Law was drafted in English, considered and adopted in Ikinyarwanda."
    authorities = shown["suggestions"]["expressions"]["authority"]
    assert authorities["en"] == {"value": "official_translation", "page": 2, "evidence": adopted}
    assert authorities["rw"]["value"] == "authoritative"
    # What the reader inferred rather than read where it is printed for its step is suggested the same way:
    # the one date above the signatures for the countersignature and the seal, and the Senate's absence
    # from a preamble naming only the Chamber of Deputies.
    assert draft["step:promulgated.date"] == "2026-03-12"  # printed for the President's signature
    kigali = {"value": "2026-03-12", "page": 2, "evidence": "Kigali, 12/03/2026"}
    for step in ("step:countersigned.date", "step:sealed.date"):
        assert step not in draft and step in shown["missing"] and shown["suggestions"][step] == kigali
    assert "step:adopted:senate.date" not in shown["record"]["absent"]
    assert shown["suggestions"]["step:adopted:senate.date"] == {
        "absent": "not_applicable",
        "page": 2,
        "evidence": "The Chamber of Deputies, in its sitting of 20 February 2026;",
    }
    assert shown["suggestions"]["step:commenced.date"] == {
        "value": "2026-03-16",
        "page": 2,
        "evidence": "This Law comes into force on the date of its publication.",
    }
    columns = next(f for f in shown["standard"]["fields"] if f["key"] == "expressions")["columns"]
    assert "authority" in {c["key"] for c in columns}  # the column the suggestion belongs to

    act = library.act("rw-law-009-2026-en")
    review = Review(store, library, registry())

    def confirm(details: dict, expected: int):
        current = reviewer.get("/api/documents/rw-law-009-2026-en/details").json()
        given = {**details, "step:commenced.date": "2026-03-16"}
        absent = {**current["record"]["absent"], **dict.fromkeys(current["missing"], "unknown")}
        absent = {key: reason for key, reason in absent.items() if key not in given}
        body = {"expected_revision": expected, "status": "confirmed", "details": given, "absent": absent}
        assert reviewer.post("/api/documents/rw-law-009-2026-en/details", json=body).json() == {
            "revision": expected + 1
        }
        return review.built(act, review.state(act)["view"])

    # Confirmed without pressing "Use suggestion": every authority unknown, none published.
    record = confirm(draft, 0)
    assert [e.authority for e in record.expressions] == [None, None, None]
    assert publish.editions(record) == []
    # Pressing it (what the button does to the row): the authority, with its page and words as evidence.
    evidence = {"authority_page": "2", "authority_words": adopted}
    used = [
        {**row, "authority": authorities[row["language"]]["value"], **evidence}
        for row in draft["expressions"]
    ]
    record = confirm({**draft, "expressions": used}, 1)
    english = next(e for e in record.expressions if e.language == "en")
    assert (english.authority, english.authority_evidence.page, english.authority_evidence.quote) == (
        "official_translation",
        2,
        adopted,
    )
    assert {e.language: e.authority for e in publish.editions(record)} == {
        "rw": "authoritative",
        "en": "official_translation",
        "fr": "official_translation",
    }


def test_a_nigerian_first_draft_leaves_the_legal_facts_to_the_reviewer(world):
    """The Nigerian reader's suggestions fill in the first draft, but not its legal facts: what the text is
    worth as law, when it commences, the laws it affects. Those stay beside their fields."""
    reviewer = signed_in(world, "reviewer@example.org")
    shown = reviewer.get(f"/api/documents/{ACT}/details").json()
    draft, absent = shown["record"]["details"], shown["record"]["absent"]
    assert [{k: v for k, v in row.items() if k != "title"} for row in draft["expressions"]] == [
        {"language": "en", "direction": "ltr", "this_text": "yes"}
    ]  # its authority unknown; its title the one it was prepared with
    assert draft["status.legal"] == "unknown"  # not yet checked, which states nothing
    # The reader found no commencement date; it suggests "not stated in this copy" but does not say so for you.
    assert "step:commenced.date" not in draft and "step:commenced.date" not in absent
    assert shown["suggestions"]["step:commenced.date"]["absent"] == "not_in_source"
    assert "step:commenced.date" in shown["missing"]


def test_the_public_preview_of_a_language_version_lists_the_others(tmp_path, monkeypatch):
    rwanda_collection(tmp_path / "rw", monkeypatch)
    manifest = json.loads((tmp_path / "rw" / "manifest.json").read_text())
    for document in manifest["documents"]:
        document["versions"] = {
            "en": "rw-law-009-2026-en",
            "fr": "rw-law-009-2026-fr",
            "rw": "rw-law-009-2026-rw",
        }
    (tmp_path / "rw" / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    reviewer = signed_in((store, content.Library(tmp_path)), "reviewer@example.org")
    preview = reviewer.get("/api/documents/rw-law-009-2026-fr/public-preview").json()
    assert preview["source"]["language"] == "fr"
    # The Kinyarwanda version is not in this collection: only versions that exist are offered.
    assert [(v["language"], v["id"]) for v in preview["versions"]] == [
        ("en", "rw-law-009-2026-en"),
        ("fr", "rw-law-009-2026-fr"),
    ]
    languages = reviewer.get("/api/documents/rw-law-009-2026-fr/languages").json()
    assert languages["languages"] == ["en", "fr"], languages
    assert languages["missing"] == {"en": [], "fr": []} and languages["unread"] == []
    row = languages["rows"][0]
    assert row["complete"] and row["versions"]["fr"]["marker"].startswith("Article premier")


def test_review_time_is_measured_per_page_leaving_breaks_out():
    from datetime import UTC, datetime, timedelta

    from workbench.timing import timings

    start = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
    saves = [(0, 1), (4, 2), (10, 3), (70, 4), (73, 5)]  # minutes after nine, page; a break before page 4
    rows = [
        {
            "act_id": "rw-law-009-2026-en",
            "page": page,
            "status": "checked",
            "author": "a@example.org",
            "created_at": start + timedelta(minutes=minutes),
        }
        for minutes, page in saves
    ]
    measured = timings(rows, gap_minutes=20)
    assert (
        measured["pages_timed"] == 3
    )  # pages 2, 3 and 5; the first page and the one after the break are not timed
    assert measured["minutes_per_page"]["median"] == 4.0
    assert measured["documents"]["rw-law-009-2026-en"] == {"pages_timed": 3, "minutes": 13.0}


def test_a_table_with_merged_cells_lines_up_and_keeps_its_merges():
    cells = [
        [
            {"text": "Annual income", "row_span": 1, "col_span": 2},
            {"text": "Tax rate", "row_span": 2, "col_span": 1},
        ],
        [{"text": "From", "row_span": 1, "col_span": 1}, {"text": "To", "row_span": 1, "col_span": 1}],
        [{"text": "0"}, {"text": "360,000"}, {"text": "0%"}],
    ]
    rows, spans = content.table_grid(cells)
    assert rows == [["Annual income", "", "Tax rate"], ["From", "To", ""], ["0", "360,000", "0%"]]
    assert spans == [[0, 0, 1, 2], [0, 2, 2, 1]]
    unit = {"kind": "table", "header_rows": 2, "rows": rows, "spans": spans}
    assert content.validate_units([unit])[0]["spans"] == spans
    with pytest.raises(ValueError):
        content.validate_units([{**unit, "spans": [[1, 2, 3, 1]]}])  # runs past the last row


def test_a_page_that_would_lose_words_is_refused_never_cut(world):
    from workbench import serialize

    # Review of 2026-12-17, finding 4.1: a long caption or number was cut short, and words under a merged
    # cell were left out of the text, each without the reviewer being told.
    browser = signed_in(world, "reviewer@example.org")
    table = {"kind": "table", "caption": "c" * 2000, "header_rows": 0, "rows": [["a", ""], ["b", "c"]]}
    numbered = {"kind": "paragraph", "text": "Words", "marker": "9" * 40}
    spanned = {**table, "spans": [[0, 0, 1, 2]]}
    assert content.validate_units([spanned, numbered]) == [spanned, numbered]
    for blank in (" \t", "\n", "\u00a0", "\u202f"):  # no words, as the editor has it
        emptied = {**spanned, "rows": [["a", blank], ["b", "c"]]}
        assert content.validate_units([emptied]) == [emptied]
        built = serialize.serialize([{"page": 1, "units": [emptied]}])
        assert not built.errors and "a\t\nb\tc" in built.text
    before = browser.get(f"/api/documents/{ACT}/pages/1").json()
    for unit, why in (
        ({**table, "caption": "c" * 2001}, "at most 2,000 characters.*move all of it"),
        ({**numbered, "marker": "9" * 41}, "at most 40 characters"),
        ({**table, "spans": [[0, 0, 2, 1]]}, "row 2, column 1 of a table is covered"),
        ({**table, "rows": [["a", "b"], ["c"]], "spans": [[0, 0, 2, 2]]}, "row 1, column 2"),
    ):
        with pytest.raises(ValueError, match=why):
            content.validate_units([unit])
        refused = save(browser, units=[unit], status="edited")
        assert refused.status_code == 422 and re.search(why, refused.json()["message"])
    assert browser.get(f"/api/documents/{ACT}/pages/1").json() == before  # nothing was saved


def test_a_merged_cell_is_exported_once_with_its_rowspan_and_colspan():
    from workbench import akn

    unit = {
        "kind": "table",
        "header_rows": 2,
        "rows": [
            ["Annual Taxable Income", "", "Tax Rate"],
            ["From", "To", ""],
            ["0", "360,000", "0%"],
            ["360,001", "1,200,000", "20%"],
        ],
        "spans": [[0, 0, 1, 2], [0, 2, 2, 1]],
        "cell_marks": {"0,2": [{"type": "bold", "start": 0, "end": 8}]},
    }
    ns = {"a": akn.NS}
    rows = akn.table(unit).findall("a:tr", ns)
    cells = [row.findall("*") for row in rows]
    # The covered positions (0,1) and (1,2) are not written; each merged cell is written once.
    assert [[("".join(c.itertext()), c.get("rowspan"), c.get("colspan")) for c in row] for row in cells] == [
        [("Annual Taxable Income", None, "2"), ("Tax Rate", "2", None)],
        [("From", None, None), ("To", None, None)],
        [("0", None, None), ("360,000", None, None), ("0%", None, None)],
        [("360,001", None, None), ("1,200,000", None, None), ("20%", None, None)],
    ]
    assert [c.tag for row in cells for c in row] == [akn.q("th")] * 4 + [akn.q("td")] * 6
    assert cells[0][1].find("a:p/a:b", ns).text == "Tax Rate"  # a merged cell keeps its formatting


def test_a_heading_keeps_the_rank_its_reading_gives_it():
    page = {
        "page": 3,
        "nodes": [
            node("LAW N° 020/2023 ON TAX PROCEDURES", kind="heading", level="heading-1"),
            node("CHAPTER ONE: GENERAL PROVISIONS", kind="heading", level="heading-2"),
            node("Purpose of this Law", kind="heading", level="heading-3"),
            node("Definitions", kind="heading", level="subheading"),
            node("PART I", kind="heading"),  # a reading that does not rank its headings
            node("Words.", level="heading-3"),  # a rank on a paragraph is ignored
        ],
    }
    units = content.units_from(page)
    assert [u.get("rank") for u in units] == [1, 2, 3, None, None, None]
    assert content.validate_units(units) == units
    assert content.public_pages([{"page": 3, "units": units}], {})[0]["blocks"][1] == {
        "kind": "heading",
        "rank": 2,
        "text": "CHAPTER ONE: GENERAL PROVISIONS",
    }


def test_only_a_heading_has_a_rank_and_only_1_to_6():
    heading = {"kind": "heading", "text": "Purpose of this Law"}
    assert content.validate_units([{**heading, "rank": 6}]) == [{**heading, "rank": 6}]
    assert content.validate_units([{**heading, "rank": None}]) == [heading]  # unranked, as saved before
    for rank in (0, 7, True, 2.0, "2"):
        with pytest.raises(ValueError):
            content.validate_units([{**heading, "rank": rank}])
    for unit in (
        {"kind": "paragraph", "text": "Words"},
        {"kind": "list_item", "text": "Words"},
        {"kind": "table", "header_rows": 0, "rows": [["a"]]},
    ):
        with pytest.raises(ValueError):
            content.validate_units([{**unit, "rank": 1}])


def test_formatting_in_table_cells_and_captions_is_kept_moved_and_exported(world):
    import xml.etree.ElementTree as ET

    from workbench import akn, serialize

    browser = signed_in(world, "reviewer@example.org")
    table = {
        "kind": "table",
        "caption": "Table 1: Plot sizes",
        "caption_marks": [{"type": "italic", "start": 0, "end": 7}],
        "header_rows": 1,
        "rows": [["Zone", "Area (m2)"], ["R1", "450 1"], ["Total", ""]],
        "spans": [[2, 0, 1, 2]],
        "cell_marks": {
            "0,1": [{"type": "bold", "start": 0, "end": 4}, {"type": "superscript", "start": 7, "end": 8}],
            "1,1": [{"type": "superscript", "start": 4, "end": 5}],
        },
    }
    assert save(browser, units=[table]).status_code == 200
    assert browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"] == [table]
    block = browser.get(f"/api/documents/{ACT}/public-preview").json()["pages"][0]["blocks"][0]
    assert block["cell_marks"] == table["cell_marks"] and block["caption_marks"] == table["caption_marks"]

    bold = [{"type": "bold", "start": 0, "end": 1}]
    for wrong in (
        {"cell_marks": {"0,2": bold}},  # no such cell
        {"cell_marks": {"00,1": bold}},  # not how a cell is named
        {"cell_marks": {"2,1": bold}},  # covered by the merged "Total"
        {"cell_marks": {"1,0": [{"type": "bold", "start": 0, "end": 3}]}},  # past the words
        {"cell_marks": {"1,0": [{"type": "font-size", "start": 0, "end": 1}]}},
        {"cell_marks": [["1,0", bold]]},
        {"caption_marks": [{"type": "bold", "start": 0, "end": 99}]},
    ):
        with pytest.raises(ValueError):
            content.validate_units([{**table, **wrong}])
    emptied = content.validate_units([{**table, "cell_marks": {"0,0": []}, "caption_marks": []}])[0]
    assert "cell_marks" not in emptied and "caption_marks" not in emptied
    # Formatting is not in the published text (TXP-02 rule 5).
    plain = {k: v for k, v in table.items() if k not in ("cell_marks", "caption_marks")}
    assert (
        serialize.serialize([{"page": 1, "units": [table]}]).text
        == serialize.serialize([{"page": 1, "units": [plain]}]).text
    )

    (moved,), count = content.replace_in([table], "Area", "Floor area", False, True)
    assert count == 1 and moved["rows"][0][1] == "Floor area (m2)"
    cell = moved["rows"][0][1]
    assert [(m["type"], cell[m["start"] : m["end"]]) for m in moved["cell_marks"]["0,1"]] == [
        ("bold", "Floor area"),
        ("superscript", "2"),
    ]
    (moved,), count = content.replace_in([table], "1", "", False, True)  # the footnote marker goes
    assert count == 2 and moved["caption"] == "Table : Plot sizes" and moved["rows"][1] == ["R1", "450 "]
    assert "1,1" not in moved["cell_marks"] and moved["caption_marks"] == [
        {"type": "italic", "start": 0, "end": 6}
    ]
    assert content.validate_units([moved]) == [moved]

    element = akn.table(table)
    ns = {"a": akn.NS}
    caption = element.find("a:caption", ns)
    assert "".join(caption.itertext()) == "Table 1: Plot sizes" and caption.find("a:i", ns).text == "Table 1"
    header = element.findall("a:tr", ns)[0].findall("a:th", ns)[1].find("a:p", ns)
    assert "".join(header.itertext()) == "Area (m2)"
    assert header.find("a:b", ns).text == "Area" and header.find("a:sup", ns).text == "2"
    assert element.findall("a:tr", ns)[1].findall("a:td", ns)[1].find("a:p/a:sup", ns).text == "1"
    ET.tostring(element)  # well formed


def test_a_collection_in_the_corpus_bucket_is_read_from_it_and_cached(tmp_path, monkeypatch):
    from ingestion import rw_gazette as RG

    lines = [
        {"text": "We, EXAMPLE Name,", "x0": 300, "y0": 60, "x1": 420, "y1": 70, "page": 3},
        {"text": "Article One: Purpose", "x0": 300, "y0": 90, "x1": 420, "y1": 100, "page": 3},
    ]
    reading_json = RG.reading(RG.structure(lines, "en"), {}, "0" * 64, {}, {3: (842.0, 595.0)})
    document = {
        "id": "rw-law-009-2026-en",
        "type": "law",
        "title": "Law n° 009/2026",
        "jurisdiction": "rw",
        "language": "en",
        "work": "rw-law-009-2026",
        "source_object": "sources/rw/minijust-gazette/abc.pdf",
        "objects": "files/abc/",  # the source file's own folder
    }
    objects = {
        "collections/rw/manifest.json": json.dumps({"collection": "rw", "documents": [document]}).encode(),
        "collections/rw/files/abc/rw-law-009-2026-en.reading.json": json.dumps(reading_json).encode(),
        "collections/rw/files/abc/rw-law-009-2026-en.provenance.json": b'{"url": "https://www.minijust.gov.rw/x.pdf"}',
        # What only the document's own page needs, beside it rather than in the manifest.
        "collections/rw/files/abc/rw-law-009-2026-en.document.json": json.dumps(
            {"suggested": {"identity.number": "009/2026"}, "issue": {"name": "OG n° 1"}}
        ).encode(),
        "sources/rw/minijust-gazette/abc.pdf": b"%PDF-1.4 the issue",
    }
    asked = []

    class Bucket:
        def get(self, name):
            asked.append(name)
            return objects[name]

        def exists(self, name):
            return name in objects

    monkeypatch.setattr(content, "_STORES", {"test-bucket": Bucket()})
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "gs://test-bucket/collections/rw/")
    monkeypatch.setenv("ALVARY_REVIEW_CACHE", str(tmp_path / "cache"))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    library = content.Library(tmp_path)
    assert "rw-law-009-2026-en" in [d["id"] for d in library.documents()]
    assert library.reading("rw-law-009-2026-en")["pages"][0]["page"] == 3
    assert library.original("rw-law-009-2026-en").read_bytes() == b"%PDF-1.4 the issue"
    assert library.provenance("rw-law-009-2026-en")["url"].endswith("x.pdf")
    library.reading("rw-law-009-2026-en")
    assert (
        asked.count("collections/rw/files/abc/rw-law-009-2026-en.reading.json") == 1
    )  # cached after the first time
    # The list carries no details; the document opened carries them, fetched once.
    assert "suggested" not in library.documents()[-1]
    assert library.act("rw-law-009-2026-en")["suggested"] == {"identity.number": "009/2026"}
    library.act("rw-law-009-2026-en")
    assert asked.count("collections/rw/files/abc/rw-law-009-2026-en.document.json") == 1


def test_a_collection_in_an_azure_blob_container_is_read_from_it_and_cached(tmp_path, monkeypatch):
    from blob_support import BlobService

    from ingestion import corpus_store
    from ingestion import rw_gazette as RG

    lines = [{"text": "Article One: Purpose", "x0": 300, "y0": 90, "x1": 420, "y1": 100, "page": 3}]
    reading_json = RG.reading(RG.structure(lines, "en"), {}, "0" * 64, {}, {3: (842.0, 595.0)})
    document = {
        "id": "rw-law-009-2026-en",
        "type": "law",
        "title": "Law n° 009/2026",
        "jurisdiction": "rw",
        "language": "en",
        "work": "rw-law-009-2026",
        "source_object": "sources/rw/minijust-gazette/abc.pdf",
        "objects": "files/abc/",
    }
    service = BlobService()
    held = service.store("corpus")
    manifest = json.dumps({"collection": "rw", "documents": [document]}).encode()
    held.put("collections/rw/manifest.json", manifest, "application/json")
    held.put(
        "collections/rw/files/abc/rw-law-009-2026-en.reading.json",
        json.dumps(reading_json).encode(),
        "application/json",
    )
    held.put("sources/rw/minijust-gazette/abc.pdf", b"%PDF-1.4 the issue", "application/pdf")
    opened = []

    def open_store(address):
        opened.append(address)
        return service.store("corpus")

    monkeypatch.setattr(content, "_STORES", {})
    monkeypatch.setattr(corpus_store, "open_store", open_store)
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "az://oatest/corpus/collections/rw/")
    monkeypatch.setenv("ALVARY_REVIEW_CACHE", str(tmp_path / "cache"))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    library = content.Library(tmp_path)
    assert "rw-law-009-2026-en" in [d["id"] for d in library.documents()]
    assert library.reading("rw-law-009-2026-en")["pages"][0]["page"] == 3
    assert library.original("rw-law-009-2026-en").read_bytes() == b"%PDF-1.4 the issue"
    assert library.act("rw-law-009-2026-en")["work"] == "rw-law-009-2026"  # it has no details beside it
    assert opened == ["az://oatest/corpus"]  # one store for the container
    cached = tmp_path / "cache" / "az" / "oatest" / "corpus" / "collections" / "rw"
    assert (cached / "sources" / "abc.pdf").is_file()
    assert (cached / "files" / "abc" / "rw-law-009-2026-en.reading.json").is_file()
    service.requests.clear()
    library.reading("rw-law-009-2026-en")
    library.original("rw-law-009-2026-en")
    assert service.requests == []  # read from the cache after the first time


def test_a_scanned_document_says_it_was_read_by_ocr_and_checked_by_a_second_reading():
    from workbench import content as wb_content

    def named(checks, pages):
        reading = {
            "primary": {"reader": "text-layer"},
            "checks": checks,
            "pages": [{"page": n} for n in pages],
        }
        return wb_content.reader_names(reading)

    scan = named(
        {"alignment": {}, "scans_read_by_ocr": [9, 10, 30], "scans_read_by_docai": [9, 10, 30]}, [9, 10]
    )
    assert scan["primary"] == "Google's OCR of the scanned pages"
    assert "is a scan" in scan["notes"][0] and "read a second time" in scan["notes"][-1]
    born_digital = named({"alignment": {"aligned": True}, "scans_read_by_ocr": [30]}, [9, 10])
    assert born_digital["primary"] == "the PDF's own text" and len(born_digital["notes"]) == 2


def test_a_text_taken_from_an_official_web_page_or_word_file_names_it():
    from workbench import content as wb_content

    def primary(reader):
        return wb_content.reader_names({"primary": {"reader": reader}, "pages": [{"page": 1}]})["primary"]

    assert primary("official-web-page") == "the official web page itself, its text exactly as published"
    assert primary("official-word-file") == "the official Word file's own text, exactly as published"


def test_the_document_list_is_searched_filtered_and_paged_on_the_server(tmp_path, monkeypatch):
    """A corpus collection lists tens of thousands of documents: an untouched one is summarised from
    its manifest entry alone (no reading opened), and the list comes a page at a time."""
    documents = [
        {
            "id": f"rw-law-{n:03d}-2026-{lang}",
            "type": "law",
            "title": f"Law n° {n:03d}/2026 on {'water' if n % 2 else 'roads'}",
            "language": lang,
            "work": f"rw-law-{n:03d}-2026",
            "page_count": 4,
            "flag_counts": {"high": n % 3, "medium": 0, "low": 0},
        }
        for n in range(1, 31)
        for lang in ("en", "fr")
    ]
    folder = tmp_path / "rw"
    folder.mkdir()
    (folder / "manifest.json").write_text(
        json.dumps({"collection": "rw", "jurisdiction": "rw", "documents": documents})
    )
    for d in documents:  # the readings exist, but the list must not open them
        (folder / f"{d['id']}.reading.json").write_text("not read by the list")
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(folder))
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    reviewer = signed_in((store, content.Library(tmp_path)), "reviewer@example.org")
    page = reviewer.get("/api/documents?language=fr&q=water&sort=title&limit=5").json()
    assert page["total"] == 15 and len(page["documents"]) == 5
    assert page["documents"][0]["id"] == "rw-law-001-2026-fr" and page["documents"][0]["pages"] == 4
    assert page["documents"][0]["status"] == "Not started"
    rest = reviewer.get("/api/documents?language=fr&q=water&sort=title&limit=5&offset=10").json()
    assert [d["id"] for d in rest["documents"]][-1] == "rw-law-029-2026-fr"
    overview = reviewer.get("/api/overview").json()
    assert overview["totals"]["documents"] == 61 and overview["languages"] == ["en", "fr"]


def test_a_deployed_workbench_renders_pages_itself_once_per_source_and_keeps_its_cache_bounded(
    tmp_path, monkeypatch
):
    import os
    import subprocess
    from pathlib import Path

    documents = [
        {
            "id": f"rw-law-009-2026-{lang}",
            "type": "law",
            "title": "Law",
            "work": "rw-law-009-2026",
            "source_object": "sources/rw/minijust-gazette/abc.pdf",
            "page_count": 1,
        }
        for lang in ("en", "fr")
    ]
    objects = {
        "collections/rw/manifest.json": json.dumps({"collection": "rw", "documents": documents}).encode(),
        "sources/rw/minijust-gazette/abc.pdf": b"%PDF-1.4 the issue",
    }
    asked, ran = [], []

    class Bucket:
        def get(self, name):
            asked.append(name)
            return objects[name]

        def exists(self, name):
            return name in objects

    def pdftoppm(command, **kwargs):
        ran.append(command)
        Path(command[-1] + ".jpg").write_bytes(JPEG)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(content, "_STORES", {"test-bucket": Bucket()})
    monkeypatch.setattr(content.subprocess, "run", pdftoppm)
    monkeypatch.setattr("ingestion.tools.shutil.which", lambda name, path=None: name)
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "gs://test-bucket/collections/rw/")
    monkeypatch.setenv("ALVARY_REVIEW_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("ALVARY_RENDER", "direct")
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    library = content.Library(tmp_path)
    english = library.image("rw-law-009-2026-en", 3)
    french = library.image("rw-law-009-2026-fr", 3)
    assert english == french and english.read_bytes() == JPEG
    assert len(ran) == 1 and "pdftoppm" in ran[0] and "docker" not in ran[0]
    assert asked.count("sources/rw/minijust-gazette/abc.pdf") == 1  # one copy of the issue for both
    # A cache past its budget drops what was used least recently.
    old = tmp_path / "cache" / "old.bin"
    old.write_bytes(b"x" * 1_500_000)
    os.utime(old, (1, 1))
    monkeypatch.setenv("ALVARY_REVIEW_CACHE_MB", "1")
    content.trim_cache()
    assert not old.exists() and english.exists()


def test_flags_at_one_place_with_no_words_of_their_own_each_have_their_own_id():
    flags = [
        {
            "severity": "high",
            "kind": "not_aligned",
            "primary": "",
            "tokens": [0, 0],
            "checks": {"French": f"Article {n}"},
        }
        for n in (26, 27, 28)
    ] + [{"severity": "medium", "kind": "reading_differs", "primary": "x", "tokens": [3, 4], "checks": {}}]
    ids = [f["id"] for f in content.page_flags({"page": 14, "flags": flags})]
    assert len(set(ids)) == 4
    # A flag that was already distinct keeps the id it had (decisions recorded on it stay valid).
    assert ids[3] == content.flag_id(14, flags[3])


def test_reading_a_whole_document_counts_its_pages_from_one_whatever_their_printed_numbers(
    tmp_path, monkeypatch
):
    rwanda_collection(tmp_path / "rw", monkeypatch)
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    reviewer = signed_in((store, content.Library(tmp_path)), "reviewer@example.org")
    first = reviewer.get("/api/documents/rw-law-009-2026-fr/stream?start=1&count=6").json()
    assert [p["page"] for p in first["pages"]] == [3] and first["total"] == 1  # printed as page 3


def test_a_document_says_where_it_stands_and_opens_the_laws_that_repealed_or_were_made_under_it(
    tmp_path, monkeypatch
):
    folder = tmp_path / "rw"
    rwanda_collection(folder, monkeypatch)
    manifest = json.loads((folder / "manifest.json").read_text())
    later = {"work": "rw-law-010-2027", "title": "Law n° 010/2027 of 01/02/2027 governing examples"}
    order = {"work": "rw-presidential-order-001-01-2026", "title": "Presidential Order n° 001/01 of 2026"}
    for work in (later, order):
        (folder / f"{work['work']}-en.reading.json").write_text(
            (folder / "rw-law-009-2026-en.reading.json").read_text()
        )
        manifest["documents"].append(
            {"id": f"{work['work']}-en", "type": "law", "title": work["title"], "year": 2027, "jurisdiction": "rw",
             "language": "en", "work": work["work"]}
        )  # fmt: skip
    for document in manifest["documents"][:2]:
        document["relations"] = [
            {"kind": "repealed_by", "target": later["title"], "target_id": later["work"]}
        ]
        document["currency"] = {"status": "repealed", "basis": "text", "repealed_by": [later], "latest": order,
                                "disagrees": "RLRC's listing files it among the laws in force"}  # fmt: skip
        document["enables"] = [order["work"]]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    reviewer = signed_in((store, content.Library(tmp_path)), "reviewer@example.org")
    standing = reviewer.get("/api/documents/rw-law-009-2026-fr").json()["standing"]
    assert standing["status"] == "repealed" and standing["disagrees"].startswith("RLRC")
    assert standing["repealed_by"] == [
        {"title": later["title"], "id": "rw-law-010-2027-en"}
    ]  # no French text
    assert standing["enables"] == {
        "total": 1,
        "shown": [{"id": f"{order['work']}-en", "title": order["title"]}],
    }
    details = reviewer.get("/api/documents/rw-law-009-2026-en/details").json()
    # Suggested as repealed, never filled in: its status is not yet checked, its links not yet given.
    assert details["record"]["details"]["status.legal"] == "unknown"
    assert "relations" not in details["record"]["details"]
    assert details["suggestions"]["status.legal"]["value"] == "repealed"
    assert details["suggestions"]["status.legal"]["evidence"].startswith(f"Repealed by {later['title']}")
    assert details["related"] == {later["work"]: "rw-law-010-2027-en"}
    # The later law that repealed it is a lead on Status and changes, not a Details suggestion.
    assert "relations" not in details["suggestions"]
    leads = reviewer.get("/api/documents/rw-law-009-2026-en/status").json()["leads"]
    assert leads["relations"]["value"][0]["kind"] == "repealed_by"
    assert leads["status"]["value"] == "repealed"
    assert reviewer.get("/api/documents/rw-law-010-2027-en").json()["standing"] is None  # not linked yet
    assert standing["listing"] == "RLRC's listing"  # the listing Rwanda's collection is prepared with, named
    # The last law of its line is "the law in force now" only where the listing files it in force: here it
    # files nothing of it (of Rwanda's such laws, most), so it is the latest the collection holds.
    last = {"title": order["title"], "id": f"{order['work']}-en"}
    assert standing["latest"] == last | {"in_force": False}
    assert (
        "the latest in its line that the collection holds is"
        in details["suggestions"]["status.note"]["value"]
    )
    manifest["documents"][-1]["currency"] = {"status": "in_force", "basis": "listing"}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    filed = signed_in((store, content.Library(tmp_path)), "reviewer@example.org")
    assert filed.get("/api/documents/rw-law-009-2026-fr").json()["standing"]["latest"] == last | {
        "in_force": True
    }
    note = filed.get("/api/documents/rw-law-009-2026-en/details").json()["suggestions"]["status.note"][
        "value"
    ]
    assert f"the law in force now is {order['title']}." in note


def test_a_nigerian_law_says_where_it_stands_and_names_no_listing_for_it_has_none(tmp_path, monkeypatch):
    """Nigeria publishes no listing of its laws in force: a law is repealed where a later text of the
    collection says so, with that provision's words and page, and otherwise not yet known; the panel and
    the suggestion name no listing, and the status is suggested, never filled in."""
    from ingestion import ng_cited

    folder = tmp_path / "ng-laws"
    folder.mkdir()
    provision = {"words": "24. The Example Markets Act, 2004 is repealed.", "page": 2}

    def law(doc_id, title, **more):
        return {"id": doc_id, "type": "act", "title": title, "jurisdiction": "ng", "language": "en",
                "url": "https://example.org/a.pdf", **more}  # fmt: skip

    cite = {
        "kind": "repeals",
        "target": "Example Markets Act, 2004",
        "title": "Example Markets Act",
        "year": 2004,
    }
    earlier = cite | {"target": "Example Markets Act, 1999", "year": 1999}
    amending = cite | {
        "kind": "amends",
        "target": "Sample Fund Act, 2019",
        "title": "Sample Fund Act",
        "year": 2019,
    }
    documents = ng_cited.link_works(
        [
            law("ng-act-1-1999", "Example Markets Act, 1999"),
            law("ng-act-4-2004", "Example Markets Act, 2004", cites=[earlier]),
            law("ng-act-9-2011", "Example Markets Act, 2011", cites=[cite | provision]),
            law("ng-act-2-2019", "Sample Fund Act, 2019"),
            law("ng-act-3-2020", "Sample Fund (Amendment) Act, 2020", cites=[amending]),
            # A Gazette's copy: its text is as published.
            law("ng-act-5-2019", "Sample Levy Act, 2019", issue={"name": "Official Gazette", "number": "12"}),
            law(
                "ng-act-6-2020",
                "Sample Levy (Amendment) Act, 2020",
                cites=[amending | {"target": "Sample Levy Act, 2019", "title": "Sample Levy Act"}],
            ),  # fmt: skip
        ]
    )
    long_title = (
        "An Act to repeal the Example Markets Act, 2004 and to amend the Sample Levy Act, 2001; and for related "
        "matters. ENACTED by the National Assembly of the Federal Republic of Nigeria—"
    )
    for document in documents:
        read = reading()
        if document["id"] == "ng-act-9-2011":
            read["pages"][0] |= {"text": long_title, "nodes": [node(long_title)]}
        (folder / f"{document['id']}.reading.json").write_text(json.dumps(read))
    (folder / "manifest.json").write_text(
        json.dumps({"collection": "ng", "jurisdiction": "ng", "documents": documents})
    )
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(folder))
    (tmp_path / "first").mkdir()
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    reviewer = signed_in((store, content.Library(tmp_path / "first")), "reviewer@example.org")
    # Among documents nobody has opened, the queue takes the repealed law after those not known to be.
    assert [d["id"] for d in sorted(documents, key=queue.importance)][-1] == "ng-act-4-2004"
    later = {"title": "Example Markets Act, 2011", "id": "ng-act-9-2011"}  # one text, under its own id
    standing = reviewer.get("/api/documents/ng-act-4-2004").json()["standing"]
    assert standing == {
        "status": "repealed",
        "basis": "text",
        "listing": None,
        "repealed_by": [later | provision],
    }
    details = reviewer.get("/api/documents/ng-act-4-2004/details").json()
    # Suggested with the words of the provision that repeals it and where they are printed; never filled in.
    assert details["record"]["details"]["status.legal"] == "unknown"
    assert (
        "relations" not in details["record"]["details"] and "status.note" not in details["record"]["details"]
    )
    assert details["suggestions"]["status.legal"] == {
        "value": "repealed",
        "page": None,
        "evidence": provision["words"],
        "source": {"work": "ng-act-9-2011", "title": "Example Markets Act, 2011", "page": 2},
    }
    assert details["suggestions"]["status.note"]["value"] == (
        "Repealed by Example Markets Act, 2011, as its text says (p. 2)."
    )
    # What the law itself says stays a Details suggestion; the later law that repealed it is a lead on
    # Status and changes (status-and-changes plan, part 2).
    assert details["suggestions"]["relations"]["value"] == [
        {"kind": "repeals", "target": "Example Markets Act, 1999", "target_id": "ng-act-1-1999"},
    ]
    leads = reviewer.get("/api/documents/ng-act-4-2004/status").json()["leads"]
    assert leads["relations"]["value"] == [
        {"kind": "repealed_by", "target": "Example Markets Act, 2011", "target_id": "ng-act-9-2011"},
    ]
    # What its long title names is kept, with its page, and what the collection's texts say is added to
    # it: each link once, the long title's own (a law the collection lacks) not lost.
    merged = reviewer.get("/api/documents/ng-act-9-2011/details").json()["suggestions"]["relations"]
    assert merged == {
        "value": [
            {"kind": "repeals", "target": "Example Markets Act, 2004", "target_id": "ng-act-4-2004"},
            {"kind": "amends", "target": "Sample Levy Act, 2001"},
        ],
        "page": 1,
        "evidence": "Long title; and the laws this text repeals or amends, and the later ones that repeal or amend it",
    }
    assert details["related"] == {
        "ng-act-9-2011": "ng-act-9-2011",  # the page of the later law opens from it
        "ng-act-1-1999": "ng-act-1-1999",
    }
    assert "status.as_of" not in details["suggestions"]  # the date is the reviewer's own check's
    # A law no later text repeals: not yet known, and said to be so for want of a listing.
    other = reviewer.get("/api/documents/ng-act-3-2020").json()["standing"]
    assert other == {"status": "unknown", "listing": None}
    unknown = reviewer.get("/api/documents/ng-act-3-2020/details").json()
    assert unknown["suggestions"]["status.legal"] == {
        "value": "unknown",
        "page": None,
        "evidence": record_view.NO_LISTING,
    }
    assert unknown["record"]["details"]["status.legal"] == "unknown"
    shown = json.dumps([standing, other, details["suggestions"], unknown["suggestions"]])
    assert "RLRC" not in shown and "listing files" not in shown
    # A law repealed in turn: the last of its line is the latest the collection holds, never "in force".
    first = reviewer.get("/api/documents/ng-act-1-1999").json()["standing"]
    assert first["repealed_by"] == [{"title": "Example Markets Act, 2004", "id": "ng-act-4-2004"}]
    assert first["latest"] == later | {"in_force": False}
    said = reviewer.get("/api/documents/ng-act-1-1999/details").json()["suggestions"]["status.note"]["value"]
    assert said == (
        "Repealed by Example Markets Act, 2004, as its text says. That law was repealed in turn; the latest in "
        "its line that the collection holds is Example Markets Act, 2011."
    )
    # An amended law's text is said to be as published only where it is a Gazette's.
    amended = reviewer.get("/api/documents/ng-act-2-2019").json()["standing"]
    assert amended["amended_by"] == [{"title": "Sample Fund (Amendment) Act, 2020", "id": "ng-act-3-2020"}]
    assert amended["as_published"] is False
    assert reviewer.get("/api/documents/ng-act-5-2019").json()["standing"]["as_published"] is True
    # The repealing law is not itself in force by this: nothing is, without a listing.
    assert reviewer.get("/api/documents/ng-act-9-2011").json()["standing"]["status"] == "unknown"
    # The panel's words for a country without a listing name none (the page is drawn from standing.listing).
    panel = (STATIC / "app.js").read_text().split("function standingPanel")[1].split("\nfunction ")[0]
    assert "RLRC" not in panel and "no official listing of the laws in force" in panel
    # It says no more than was read: a repeal is what a later text says, to be confirmed; none "was found to"
    # repeal it; "in force now" and "as published" only where the data say so.
    assert "A later text says it is" in panel and "not yet confirmed" in panel
    assert "was found to repeal it" in panel and "collection repeals it" not in panel
    assert "standing.latest.in_force ?" in panel and "standing.as_published ?" in panel
    assert "was found to repeal it" in record_view.NO_LISTING


# --- the text publishing will write (TXP-01) ----------------------------------------------------------


def test_the_document_shows_its_text_and_structure_and_the_approval_binds_them(world):
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    check = approver.get(f"/api/documents/{ACT}").json()["text_check"]
    assert check["profile"] == "oa-text-1/workbench-units-1" and check["rules"] == "ng-federal-act-1"
    assert check["counts"] == {"section": 2} and check["errors"] == []
    published = approver.get(f"/api/documents/{ACT}/canonical").json()
    assert (
        published["text"]
        == "Accounts\n\n1. Accounts prepared under section 199 of this Act.\n\n2. Citation.\n"
    )
    sections = [n for n in published["nodes"] if n["kind"] == "section"]
    assert [(n["locator"], n["heading"]) for n in sections] == [("sec_1", "Accounts"), ("sec_2", "")]
    confirm_details(approver)
    assert approve(approver).json()["revision"] == 1
    record = approver.get(f"/api/documents/{ACT}").json()["approvals"][0]
    assert record["text_sha256"] == published["text_sha256"] == check["text_sha256"]
    assert record["structure_sha256"] == published["structure_sha256"]
    assert (record["serialization_profile"], record["structure_rules"]) == (check["profile"], check["rules"])
    # What became of every region of the original is kept with the decision, once however often it is made.
    from sqlalchemy import select

    from workbench.store import source_manifest

    store, source = world[0], approver.get(f"/api/documents/{ACT}/source").json()
    row = store.approvals(ACT)[0]
    assert row["source_manifest"] == source["digest"] and source["pages"] == 2
    with store.engine.connect() as db:
        (kept,) = db.execute(select(source_manifest)).mappings().all()
    assert kept["digest"] == source["digest"] and kept["act_id"] == ACT
    assert kept["manifest"]["text_sha256"] == row["text_sha256"]


def test_a_refused_page_break_join_blocks_approval(world):
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    joined = [{"kind": "paragraph", "text": "2. Citation.", "continues_previous": True}]
    assert save(approver, page=2, units=joined).status_code == 200  # numbered: the join is refused
    confirm_details(approver)
    refused = approve(approver)
    assert refused.status_code == 409 and refused.json()["readiness"]["text"]["errors"] == 1
    errors = approver.get(f"/api/documents/{ACT}").json()["text_check"]["errors"]
    assert [(e["code"], e["page"]) for e in errors] == [("join", 2)]
    save(approver, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Citation."}])
    assert approve(approver).json()["revision"] == 1


FINES = {
    "kind": "table",
    "caption": "",
    "header_rows": 1,
    "rows": [["Offence", "Fine"], ["Hacking", ""]],
    "cell_states": {"1,1": "illegible"},
}


def test_marked_table_cells_are_validated_and_shown(world):
    from workbench import akn

    assert content.validate_units([FINES]) == [FINES]
    assert "cell_states" not in content.validate_units([{**FINES, "cell_states": {}}])[0]
    for wrong in (
        {"cell_states": {"1,2": "illegible"}},  # no such cell
        {"cell_states": {"01,1": "illegible"}},  # not how a cell is named
        {"cell_states": {"1,1": "blank"}},  # not a state
        {"cell_states": [["1,1", "illegible"]]},
        {"spans": [[1, 0, 1, 2]]},  # covered by the merged "Hacking"
    ):
        with pytest.raises(ValueError):
            content.validate_units([{**FINES, **wrong}])
    reviewer = signed_in(world, "reviewer@example.org")
    assert save(reviewer, units=[FINES]).status_code == 200
    assert reviewer.get(f"/api/documents/{ACT}/pages/1").json()["latest"]["units"] == [FINES]
    block = reviewer.get(f"/api/documents/{ACT}/public-preview").json()["pages"][0]["blocks"][0]
    assert block["cell_states"] == FINES["cell_states"]
    assert "Offence\tFine\nHacking\t[illegible]\n" in reviewer.get(f"/api/documents/{ACT}/text").text
    cell = akn.table(FINES).findall(f"{{{akn.NS}}}tr")[1].findall(f"{{{akn.NS}}}td")[1]
    assert (cell.get("class"), cell.get("title"), "".join(cell.itertext())) == (
        "illegible",
        "Illegible in the original",
        "",
    )


def test_a_marked_cell_in_an_operative_table_blocks_approval_until_it_is_filled(world):
    approver = signed_in(world, "approver@example.org")
    units = [{"kind": "paragraph", "text": "2. Fines."}, FINES]
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    assert save(approver, page=2, units=units).status_code == 200
    check = approver.get(f"/api/documents/{ACT}").json()["text_check"]
    assert check["profile"] == "oa-text-1/workbench-units-2"
    assert [(e["code"], e["page"]) for e in check["errors"]] == [("incomplete_table", 2)]
    confirm_details(approver)
    refused = approve(approver)
    assert refused.status_code == 409 and refused.json()["readiness"]["text"]["errors"] == 1
    # Read from a better copy: the fine is filled in and the mark cleared.
    filled = {k: v for k, v in FINES.items() if k != "cell_states"} | {
        "rows": [["Offence", "Fine"], ["Hacking", "N5m"]]
    }
    save(approver, page=2, expected=1, units=[units[0], filled])
    assert (
        approver.get(f"/api/documents/{ACT}").json()["text_check"]["profile"] == "oa-text-1/workbench-units-1"
    )
    explain(approver)
    assert approve(approver).json()["revision"] == 1


def test_a_page_says_how_the_page_before_it_ends(world):
    reviewer = signed_in(world, "reviewer@example.org")
    assert reviewer.get(f"/api/documents/{ACT}/pages/1").json()["previous_end"] is None
    before = reviewer.get(f"/api/documents/{ACT}/pages/2").json()["previous_end"]
    assert before == {
        "page": 1,
        "text": "1. Accounts prepared under section 198 of this Act.",
        "hyphen": False,
        "ends_sentence": True,
        "ends_clause": False,
    }
    save(reviewer, units=[{"kind": "paragraph", "text": "1. Accounts prepared under sec-"}])
    before = reviewer.get(f"/api/documents/{ACT}/pages/2").json()["previous_end"]
    assert before["hyphen"] and not before["ends_sentence"] and not before["ends_clause"]
    for revision, end in enumerate((";", ":", "—", ";”"), 1):
        units = [{"kind": "paragraph", "text": f"1. Accounts prepared under an agreement{end}"}]
        save(reviewer, expected=revision, units=units)
        before = reviewer.get(f"/api/documents/{ACT}/pages/2").json()["previous_end"]
        assert before["ends_sentence"] and before["ends_clause"], end


def test_a_paragraph_can_be_joined_across_a_page_with_no_words(tmp_path, monkeypatch):
    """Review run of 2026-11-17 (a Supreme Court judgment): a paragraph ran from one page to the next but
    one, with a page between that held only the court's seal. The page after was told nothing of how the
    text before it ended, so the join was never offered, though the published text would have made it."""
    read = reading()
    one, two = read["pages"]
    one = {**one, "nodes": [node("The appeal was heard and the court then")], "flags": [], "text": "x"}
    seal = {**two, "nodes": [node("SUPREME COURT SEAL", page=2)], "text": "SUPREME COURT SEAL"}
    three = {**two, "page": 3, "nodes": [node("dismissed it with costs.", page=3)], "text": "x"}
    read["pages"] = [one, seal, three]
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(read))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    library = content.Library(tmp_path)
    monkeypatch.setattr(library, "image", lambda act_id, page: tmp_path)
    reviewer = signed_in((store, library), "reviewer@example.org")
    ends = lambda: reviewer.get(f"/api/documents/{ACT}/pages/3").json()["previous_end"]  # noqa: E731
    assert ends()["page"] == 2 and ends()["text"] == "SUPREME COURT SEAL"  # as read: the seal's letters
    save(reviewer, page=2, units=[{"kind": "paragraph", "text": ""}])  # the reviewer removes them
    assert ends() == {
        "page": 1,
        "text": "The appeal was heard and the court then",
        "hyphen": False,
        "ends_sentence": False,
        "ends_clause": False,
    }
    joined = [{"kind": "paragraph", "text": "dismissed it with costs.", "continues_previous": True}]
    assert save(reviewer, page=3, units=joined).status_code == 200
    check = reviewer.get(f"/api/documents/{ACT}").json()["text_check"]
    assert not [issue for issue in check["errors"] if issue["code"] == "join"]
    # A table ends the paragraph before it: the published text refuses a join across one, so none is offered.
    table = {"kind": "table", "caption": "", "header_rows": 0, "rows": [["Party", "Counsel"]]}
    save(reviewer, page=2, expected=1, units=[table])
    assert ends() is None
    save(reviewer, page=2, expected=2, units=[{"kind": "paragraph", "text": "Before"}, table])
    assert ends() is None


def test_join_marks_are_validated_and_words_doubled_in_editing_are_reported(world):
    reviewer = signed_in(world, "reviewer@example.org")
    hyphen_only = [{"kind": "paragraph", "text": "x", "dehyphenate": True}]
    assert save(reviewer, page=2, units=hyphen_only).status_code == 422
    not_boolean = [{"kind": "paragraph", "text": "x", "continues_previous": "yes"}]
    assert save(reviewer, page=2, units=not_boolean).status_code == 422
    save(reviewer, units=[{"kind": "paragraph", "text": "1. Accounts prepared prepared under section 199."}])
    warnings = reviewer.get(f"/api/documents/{ACT}").json()["text_check"]["warnings"]
    assert [(w["code"], w["page"]) for w in warnings] == [("doubled_word", 1), ("left_out", 1)]


def test_the_first_collection_can_live_in_the_store_and_is_mirrored_whole(tmp_path, monkeypatch):
    from blob_support import BlobService

    from ingestion import corpus_store

    service = BlobService()
    held = service.store("corpus")
    held.put(f"collections/ng/{ACT}.reading.json", json.dumps(reading()).encode(), "application/json")
    held.put(f"collections/ng/review-images/{ACT}/page-1.jpg", b"jpeg bytes", "image/jpeg")
    monkeypatch.setattr(content, "_STORES", {})
    monkeypatch.setattr(corpus_store, "open_store", lambda address: service.store("corpus"))
    monkeypatch.setenv("ALVARY_REVIEW_STAGING", "az://oatest/corpus/collections/ng/")
    monkeypatch.setenv("ALVARY_REVIEW_CACHE", str(tmp_path / "cache"))
    library = content.Library()
    assert (library.staging / f"{ACT}.reading.json").is_file()
    assert (library.staging / "review-images" / ACT / "page-1.jpg").read_bytes() == b"jpeg bytes"
    assert ACT in [d["id"] for d in library.documents()]
    # The next start fetches the readings again (they may have been re-read), not the images.
    service.requests.clear()
    content.Library()
    fetched = [r.url.path for r in service.requests if r.method == "GET" and "comp=list" not in str(r.url)]
    assert fetched == [f"/corpus/collections/ng/{ACT}.reading.json"]
    # Trimming the cache takes what other collections fetched, never the first collection.
    other = tmp_path / "cache" / "az" / "oatest" / "corpus" / "big.pdf"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"x" * 2 * 1024 * 1024)
    monkeypatch.setenv("ALVARY_REVIEW_CACHE_MB", "1")
    content.trim_cache()
    assert not other.exists()
    assert (library.staging / "review-images" / ACT / "page-1.jpg").is_file()


def test_a_versions_title_is_given_in_the_details_and_heads_the_document(world):
    """2026-11-01: a title the reader took from a file's name ("0 1") headed the document and could not
    be put right. Each version's title is shown in the details, as prepared, and the one given there
    heads its document and lists it."""
    reviewer = signed_in(world, "reviewer@example.org")
    current = reviewer.get(f"/api/documents/{ACT}/details").json()
    prepared = reviewer.get(f"/api/documents/{ACT}").json()["act"]["title"]
    (row,) = [r for r in current["record"]["details"]["expressions"] if r["language"] == "en"]
    assert row["title"] == prepared  # shown as the document was prepared with it
    titled = [{**row, "title": "The Data Protection Act, 2023"}]
    assert confirm_details(reviewer, expressions=titled).json() == {"revision": 1}
    assert reviewer.get(f"/api/documents/{ACT}").json()["act"]["title"] == "The Data Protection Act, 2023"
    listed = reviewer.get("/api/documents", params={"q": ACT}).json()
    rows = listed.get("documents") or listed.get("items") or listed.get("rows") or []
    assert [d["title"] for d in rows if d["id"] == ACT] == ["The Data Protection Act, 2023"]


def a_judgment(tmp_path, monkeypatch):
    """A made-up judgment, its pages checked and its details not yet looked at."""
    import hashlib

    from test_nicn import page, record

    from ingestion import nicn

    folder = tmp_path / "ng"
    collection = nicn.FolderCollection(folder)
    sha = hashlib.sha256(page("word")).hexdigest()
    items = {"nicn-judgments:9001": record(9001, sha=sha, suit="NICN/LA/123/2020", date="2026-01-08")}
    found = lambda item: (page("word"), {"url": item["url"], "retrieved_at": "2026-10-23T00:28:42Z",  # noqa: E731
                                         "listed": item["listed"]})  # fmt: skip
    nicn.prepare_items(items, list(items), found, collection)
    collection.save_manifest()
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(folder))
    (tmp_path / "first").mkdir()
    store = Store(connect(f"sqlite:///{tmp_path / 'w.db'}"))
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    library = content.Library(tmp_path / "first")
    browser = TestClient(create_app(store, library, None, dev_login=True), base_url="http://127.0.0.1")
    assert browser.post("/auth/dev", json={"email": "approver@example.org"}).status_code == 200
    browser.headers["X-CSRF-Token"] = browser.get("/api/me").json()["csrf"]
    act = "ng-nicn-la-123-2020-2026-01-08"
    for number in range(1, len(library.reading(act)["pages"]) + 1):
        latest = browser.get(f"/api/documents/{act}/pages/{number}").json()
        units = (latest.get("latest") or {}).get("units") or latest["machine_units"]
        body = {"expected_revision": 0, "units": units, "status": "checked", "resolutions": {}, "comment": ""}
        assert browser.post(f"/api/documents/{act}/pages/{number}", json=body).status_code == 200
    return store, library, browser, act


@pytest.mark.parametrize("how", ["taken out", "written over"])
def test_a_name_the_machine_read_is_known_though_nobody_ever_saved_it(tmp_path, monkeypatch, how):
    """F02, LK-NEW-03: withheld at the first confirmation, no saved Details ever gave the name."""
    store, library, browser, act = a_judgment(tmp_path, monkeypatch)
    current = browser.get(f"/api/documents/{act}/details").json()
    read = current["record"]["details"]["profile.parties"]
    name = read[0]["name"]
    given = {"text.form": "court_copy", **current["record"]["details"]}
    given |= {"identity.title": f"{name.upper()} -VS- EXAMPLE SERVICES LIMITED"}
    absent = {k: "unknown" for k in current["missing"] if not given.get(k)}
    absent |= {k: v for k, v in current["record"]["absent"].items() if k not in given}
    if how == "taken out":
        del given["profile.parties"]
        absent["profile.parties"] = "withheld"
    else:
        given["profile.parties"] = [read[0] | {"name": "[Withheld]", "anonymised": "yes"}, *read[1:]]
        given |= {"profile.anonymisation": "partial", "profile.anonymisation_reason": "child"}
    body = {"expected_revision": 0, "status": "confirmed", "details": given, "absent": absent}
    kept = browser.post(f"/api/documents/{act}/details", json=body)
    assert kept.status_code == 200, kept.text
    shown = browser.get(f"/api/documents/{act}").json()["withheld_wording"]
    assert name.upper() not in shown["title"] and "[Withheld]" in shown["title"]


def test_a_judgment_with_names_withheld_is_approved_on_the_wording_it_will_be_published_with(
    tmp_path, monkeypatch
):
    """Consolidated findings item 32: the approver sees the title, citation and summary as the catalogue
    will show them and confirms them; the approval records that wording, which publishing checks."""
    from operations import publish

    store, library, browser, act = a_judgment(tmp_path, monkeypatch)
    current = browser.get(f"/api/documents/{act}/details").json()
    given = {
        "text.form": "court_copy",
        **current["record"]["details"],
        "identity.title": "AMINA BELLO -VS- EXAMPLE SERVICES LIMITED",
        "profile.parties": [
            {"name": "Amina Bello", "role": "claimant", "anonymised": "yes"},
            {"name": "Example Services Limited", "role": "defendant", "anonymised": "no"},
        ],
        "profile.anonymisation": "partial",
        "profile.anonymisation_reason": "child",
    }
    absent = {key: "unknown" for key in current["missing"] if not given.get(key)}
    absent.update({k: v for k, v in current["record"]["absent"].items() if k not in given})
    confirmed = browser.post(
        f"/api/documents/{act}/details",
        json={"expected_revision": 0, "status": "confirmed", "details": given, "absent": absent},
    )
    assert confirmed.status_code == 200, confirmed.text
    page_now = browser.get(f"/api/documents/{act}").json()
    shown = page_now["withheld_wording"]
    assert shown["title"] == "[Withheld] -VS- EXAMPLE SERVICES LIMITED" and shown["names_left"] is False
    assert "withheld_wording" in page_now["materials"]
    checks = dict.fromkeys(page_now["materials"], True)
    hashes = {
        "content_sha256": page_now["content_sha256"],
        "details_sha256": page_now["details_sha256"],
        "source_sha256": page_now["source_sha256"],
        **{k: page_now["text_check"][k] for k in ("text_sha256", "structure_sha256")},
    }
    body = {"expected_revision": 0, "decision": "approved", "rights_basis": "s.3(b)", "shown": hashes}
    body["cleared"] = [item["id"] for item in shown["asked"]]
    unconfirmed = {k: v for k, v in checks.items() if k != "withheld_wording"}
    assert signed(browser, act, body | {"materials": unconfirmed}).status_code == 422
    approved = signed(browser, act, body | {"materials": checks})
    assert approved.status_code == 200, approved.text
    [head] = browser.get(f"/api/documents/{act}").json()["approvals"]
    assert head["materials"]["withheld_wording"] == shown["hash"]
    work_record = built_record(store, library, act)
    assert shown["hash"] == publish.wording_hash(library.act(act).get("work") or act, work_record)
    # The name taken out of the list, or replaced, and left in the title: it is masked all the same (R01).
    for revision, parties in enumerate(
        ([], [{"name": "[Withheld]", "role": "claimant", "anonymised": "yes"}]), 1
    ):
        given["profile.parties"] = [*parties, given["profile.parties"][-1]] if parties else []
        gone = dict(absent) if parties else absent | {"profile.parties": "withheld"}
        body = {"expected_revision": revision, "status": "confirmed", "details": given, "absent": gone}
        kept = browser.post(f"/api/documents/{act}/details", json=body)
        assert kept.status_code == 200, kept.text
        shown = browser.get(f"/api/documents/{act}").json()["withheld_wording"]
        assert "BELLO" not in shown["title"] and "[Withheld] -VS- " in shown["title"]
        given["profile.parties"] = [
            {"name": "Example Services Limited", "role": "defendant", "anonymised": "no"}
        ]


def test_an_approver_signs_the_wording_they_saw_and_clears_what_only_a_person_can(tmp_path, monkeypatch):
    """V01, V02, V13: a name the details never gave stops the approval until a person answers for it, and a
    wording another reviewer changed meanwhile is another wording."""
    store, library, approver, act = a_judgment(tmp_path, monkeypatch)
    store.add_operator("other@example.org", "Other", {"reviewer"})
    other = TestClient(approver.app, base_url="http://127.0.0.1")
    assert other.post("/auth/dev", json={"email": "other@example.org"}).status_code == 200
    other.headers["X-CSRF-Token"] = other.get("/api/me").json()["csrf"]
    current = approver.get(f"/api/documents/{act}/details").json()
    parties = [
        {"name": "[Withheld]", "role": "claimant", "anonymised": "yes"},
        {"name": "Example Services Limited", "role": "defendant", "anonymised": "no"},
    ]
    given = {
        "text.form": "court_copy", **current["record"]["details"], "profile.parties": parties,
        "identity.title": "Example Services Limited v (1) Amina Bello",
        "profile.anonymisation": "partial", "profile.anonymisation_reason": "child",
    }  # fmt: skip
    absent = {key: "unknown" for key in current["missing"] if not given.get(key)}
    absent |= {k: v for k, v in current["record"]["absent"].items() if k not in given}

    def details(browser, revision, **changed):
        body = {
            "expected_revision": revision,
            "status": "confirmed",
            "details": given | changed,
            "absent": absent,
        }
        kept = browser.post(f"/api/documents/{act}/details", json=body)
        assert kept.status_code == 200, kept.text

    def decision(**more):
        page = approver.get(f"/api/documents/{act}").json()
        seen = {k: page[k] for k in ("content_sha256", "details_sha256", "source_sha256")}
        seen |= {k: page["text_check"][k] for k in ("text_sha256", "structure_sha256")}
        return page["withheld_wording"], {
            "expected_revision": 0, "decision": "approved", "rights_basis": "s.3(b)", "shown": seen,
            "materials": dict.fromkeys(page["materials"], True), "comparison": page["comparison"], **more,
        }  # fmt: skip

    details(approver, 0)
    shown, body = decision()
    asked = [item["id"] for item in shown["asked"]]
    assert [item["kind"] for item in shown["asked"]] == ["title", "link"]
    for answer in ([], asked[:1], "all", None):
        refused = signed(approver, act, body | {"cleared": answer})
        assert refused.status_code == 409 and "official link" in refused.json()["message"], answer
    # Two saves by somebody else leave the same details, and another wording: the name is known now.
    body["cleared"] = asked
    command = approver.post(f"/api/documents/{act}/approval/preview", json=body)
    assert command.status_code == 200, command.text
    details(other, 1, **{"profile.parties": [parties[0] | {"name": "Amina Bello"}, parties[1]]})
    details(other, 2)
    late = approver.post(f"/api/documents/{act}/approval", json=body | command.json())
    assert late.status_code == 409 and "wording" in late.json()["message"]
    assert store.approvals(act) == []
    shown, body = decision()
    assert shown["title"] == "Example Services Limited v (1) [Withheld]"
    body["cleared"] = [item["id"] for item in shown["asked"]]
    assert signed(approver, act, body).status_code == 200
    kept = store.approvals(act)[0]["materials"]
    assert kept["withheld_wording"] == shown["hash"] and kept.get("withheld_cleared", []) == body["cleared"]


def built_record(store, library, act_id):
    from schema.jurisdictions import registry
    from workbench.review import Review

    review = Review(store, library, registry())
    act = library.act(act_id)
    return review.built(act, review.state(act)["view"])


def test_a_replace_keeps_a_page_read_again_unchecked_and_is_held_to_a_page_saves_limits(world, tmp_path):
    """Consolidated findings item 23: a replace marked a page whose reading had changed as checked again,
    and skipped the size limits a page save enforces."""
    browser = signed_in(world, "reviewer@example.org")
    assert save(browser).status_code == 200  # page 1 checked against today's reading
    store, library = world
    changed = reading()
    changed["pages"][0]["nodes"].append(node("A word the machine reads now."))  # the reading changed
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(changed))
    assert browser.get(f"/api/documents/{ACT}").json()["pages"][0]["stale"]
    revisions = browser.get(f"/api/documents/{ACT}/search", params={"q": "Accounts"}).json()["revisions"]
    done = browser.post(
        f"/api/documents/{ACT}/replace", json={"find": "Accounts", "replace": "Account", "pages": revisions}
    )
    assert done.status_code == 200 and done.json()["changed"]
    latest = browser.get(f"/api/documents/{ACT}/pages/1").json()["latest"]
    assert latest["status"] == "edited"  # read again since it was checked: still to look at
    long = [{"kind": "paragraph", "text": "x " * 4000}]
    assert save(browser, page=2, units=long).status_code == 200
    revisions = browser.get(f"/api/documents/{ACT}/search", params={"q": "x"}).json()["revisions"]
    grown = browser.post(
        f"/api/documents/{ACT}/replace", json={"find": "x", "replace": "xyz", "pages": revisions}
    )
    assert grown.status_code == 422 and "page 2" in grown.json()["message"]


def test_two_writes_of_one_cached_file_never_cut_each_other_short(tmp_path):
    """Consolidated findings item 25: two requests for one uncached file wrote to one temporary name."""
    import threading

    path = tmp_path / "issue.pdf"
    bodies = [bytes([n]) * 2_000_000 for n in range(8)]
    threads = [threading.Thread(target=content.write_whole, args=(path, body)) for body in bodies]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert path.read_bytes() in bodies  # one whole write, never a mixture or a part
    assert [p.name for p in tmp_path.iterdir()] == ["issue.pdf"]  # no temporary file left behind


def test_details_accepts_long_urls_titles_and_citations():
    from schema.jurisdictions import registry
    from workbench import record_view

    specs = record_view.fields("legislation", "law", registry().get("rw"))
    long_url = "https://www.minijust.gov.rw/index.php?eID=dumpFile&t=f&f=" + ("a" * 310) + ".pdf"
    long_title = "Law n° 057/2021 of 18/09/2021 approving the ratification of the financing agreement " + (
        "x" * 380
    )
    long_citation = "Official Gazette n° Special of 20/09/2021 — " + ("y" * 380)
    clean, absent = record_view.validate(
        {
            "identity.family": "legislation",
            "identity.type": "law",
            "identity.title": long_title,
            "identity.citation": long_citation,
            "publication.url": long_url,
        },
        {},
        specs,
    )
    assert clean["publication.url"] == long_url
    assert clean["identity.title"] == long_title
    assert clean["identity.citation"] == long_citation
    assert absent == {}


def test_official_ng_url_allowlist_and_mirror_suggestion():
    assert details.is_official_ng_url("https://sec.gov.ng/isa-2025.pdf")
    assert details.is_official_ng_url("https://www.nafdac.gov.ng/out/2025/circular.pdf")
    assert details.is_official_ng_url("https://scnwebsites3.s3.af-south-1.amazonaws.com/2024/case.pdf")
    assert not details.is_official_ng_url("https://placng.org/i/wp-content/uploads/2024/05/act.pdf")
    assert not details.is_official_ng_url("https://evil.s3.af-south-1.amazonaws.com/2024/case.pdf")
    assert not details.is_official_ng_url("https://attacker.amazonaws.com/act.pdf")
    assert not details.is_official_ng_url("http://sec.gov.ng/isa-2025.pdf")

    sample_reading = {
        "pages": [{"page": 1, "text": "Investments and Securities Act, 2025", "furniture": [], "nodes": []}]
    }
    # Mirror manifest never auto-drafts official_source_url, even if the URL host looks official.
    mirrored = details.suggest(
        sample_reading,
        {"id": "ng-act-2-2025", "type": "act", "url": "https://sec.gov.ng/isa-2025.pdf"},
        {"jurisdiction": "ng", "retrieval_mirror": "https://placng.org/"},
    )
    assert mirrored["official_source_url"]["absent"] == "unknown"
    # Non-allowlisted host without retrieval_mirror stays absent.
    non_official = details.suggest(
        sample_reading,
        {"id": "ng-act-2-2025", "type": "act", "url": "https://placng.org/i/act.pdf"},
        {"jurisdiction": "ng"},
    )
    assert non_official["official_source_url"]["absent"] == "unknown"
    # Direct official host without retrieval_mirror auto-drafts official_source_url.
    direct = details.suggest(
        sample_reading,
        {"id": "ng-act-2-2025", "type": "act", "url": "https://sec.gov.ng/isa-2025.pdf"},
        {"jurisdiction": "ng"},
    )
    assert direct["official_source_url"]["value"] == "https://sec.gov.ng/isa-2025.pdf"


def test_option_a_blocks_publication_url_without_publication_name(world):
    from schema.jurisdictions import registry

    specs = record_view.fields("legislation", "act", registry().get("ng"))
    with pytest.raises(ValueError, match="name the publication"):
        record_view.validate(
            {
                "identity.family": "legislation",
                "identity.type": "act",
                "publication.url": "https://nass.gov.ng/act.pdf",
            },
            {"publication.name": "not_in_source"},
            specs,
        )

    reviewer = signed_in(world, "reviewer@example.org")
    # Partial draft with publication.url and no publication.name stays allowed.
    draft = reviewer.post(
        f"/api/documents/{ACT}/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": {
                "identity.family": "legislation",
                "identity.type": "act",
                "publication.url": "https://nass.gov.ng/documents/download/cybercrimes-2024.pdf",
            },
            "absent": {},
        },
    )
    assert draft.status_code == 200
    # Confirming with publication.url and no publication.name is rejected (HTTP 422).
    confirmed = reviewer.post(
        f"/api/documents/{ACT}/details",
        json={
            "expected_revision": 1,
            "status": "confirmed",
            "details": {
                "identity.family": "legislation",
                "identity.type": "act",
                "publication.url": "https://nass.gov.ng/documents/download/cybercrimes-2024.pdf",
            },
            "absent": {},
        },
    )
    assert confirmed.status_code == 422 and "name the publication" in confirmed.json()["message"]


def test_approved_document_without_official_link_is_blocked_everywhere(world, monkeypatch):
    from workbench import publishing

    monkeypatch.setattr(publishing, "decisions", lambda _: {"catalogue": {}, "text": {"types": ["act"]}})
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    assert approve(approver).json()["revision"] == 1
    document = approver.get(f"/api/documents/{ACT}").json()
    assert document["approved"] and document["publication_url_missing"]
    assert document["publication_problem"] in document["publication"]["words"]
    assert document["publication"]["state"] == "blocked"
    assert "next run" not in str(document["publication"])
    [listed] = approver.get("/api/documents").json()["documents"]
    assert listed["approval"] == "approved" and listed["publication"] == "blocked"
    [country] = approver.get("/api/publishing").json()["countries"]
    [overview] = country["documents"]
    assert all(overview[key] == value for key, value in document["publication"].items())


def test_document_response_flags_mirror_source_and_missing_publication_url(world):
    reviewer = signed_in(world, "reviewer@example.org")
    initial = reviewer.get(f"/api/documents/{ACT}").json()
    assert initial["source"]["is_mirror"] is True
    assert "placng.org" in initial["source"]["mirror"]
    assert initial["publication_url_missing"] is True

    saved = reviewer.post(
        f"/api/documents/{ACT}/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": {
                "identity.family": "legislation",
                "identity.type": "act",
                "publication.name": "Federal Republic of Nigeria Official Gazette",
                "publication.url": "https://nass.gov.ng/documents/download/cybercrimes-2024.pdf",
            },
            "absent": {},
        },
    )
    assert saved.status_code == 200
    after = reviewer.get(f"/api/documents/{ACT}").json()
    assert after["publication_url_missing"] is False
    assert after["publication_problem"] is None


def test_moved_margin_note_survives_correction_reload_and_public_preview(world):
    browser = signed_in(world, "reviewer@example.org")
    first = {"kind": "paragraph", "text": "Opening words."}
    second = {"kind": "paragraph", "text": "The rules apply."}
    note = {"notes": ["Application."]}
    assert save(browser, units=[first | note, second]).status_code == 200
    corrected = [first, second | note | {"text": "The regulations apply."}]
    assert save(browser, expected=1, units=corrected).status_code == 200
    assert save(browser, expected=1, units=[first | note, second]).status_code == 409
    for _ in range(2):
        preview = browser.get(f"/api/documents/{ACT}/public-preview").json()
        assert preview["pages"][0]["blocks"] == corrected


def test_restore_retires_review_access_even_after_operator_returns(world, monkeypatch):
    store, _ = world
    email = "reviewer@example.org"
    old = signed_in(world, email)
    store.add_passkey(
        email, dict(credential_id="lost", public_key="public", algorithm=-7, sign_count=0), "key"
    )
    store.issue_enrolment(email)
    from workbench import admin

    monkeypatch.setattr(admin.settings, "load", lambda: None)
    monkeypatch.setattr(admin, "engine_from_environment", lambda: store.engine)
    args = ["restrict-restored-copy", "--incident", "exercise", "--offline-database"]
    with pytest.raises(SystemExit):
        admin.main([*args, "different"])
    assert store.operator(email) and store.passkeys(email)
    assert admin.main([*args, store.engine.url.database]) == 0
    assert store.operator(email) is None
    assert not store.passkeys(email)
    store.reactivate(email)
    assert old.get(f"/api/documents/{ACT}").status_code == 401
    assert signed_in(world, email).get(f"/api/documents/{ACT}").is_success


def test_a_change_to_the_publishers_rights_raises_their_version():
    """An older copy knows by PUBLISHER_RIGHTS that a newer one gave them. Changed a list? Raise the version
    in workbench/store.py by one, and put both here."""
    lists = "|".join([*review_store.PUBLISHER_READS, "", *review_store.PUBLISHER_WRITES])
    assert (review_store.PUBLISHER_RIGHTS, hashlib.sha256(lists.encode()).hexdigest()[:12]) == (
        1,
        "9ff681c9e82a",
    )
