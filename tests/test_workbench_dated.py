"""Dated reviews, mappings and coverage statements in the workbench (M9b; Q04.3, Q04.4): a reviewer
proposes on provisions of approved, public editions, named by what the workbench holds; another account,
an approver stating their role, approves or rejects; an approved item is withdrawn, never edited; two
approved answers for one day are refused; an agent records none; and what exports is every approved and
withdrawn step."""

import json

from sqlalchemy import insert
from test_structure_editing import PATH, ready, sign_correction
from test_workbench import ACT, MATERIALS, confirm_details, flag_id, reading, shown, signed, signed_in
from test_workbench import world as world  # noqa: F401

from operations.dated_held import complete
from workbench.dated import spans, text_held
from workbench.store import now, publication_status

LATER = ACT + "-2025"
URL = f"/api/documents/{ACT}/dated"
ROLE = "Editor, legislation; called to the bar of the made-up jurisdiction"


def units(words):
    return [{"kind": "paragraph", "text": words}]


def edition(world, tmp_path, monkeypatch, doc, first, public=True):
    """One document of the work read, checked, approved and (unless told not) public."""
    store, library = world
    if doc != ACT:
        second = library.listed(ACT) | {"id": doc, "work": ACT}
        library._index[doc] = second
        library._documents = [*library._documents, second]  # a new list: the work index is rebuilt
        library._places[doc] = library._places[ACT]
        (tmp_path / f"{doc}.reading.json").write_text(json.dumps(reading()))
        known = library.provenance
        monkeypatch.setattr(
            library,
            "provenance",
            lambda d: {"sha256": "8" * 64, "url": "https://example.org/" + d, "retrieved_at": "2026-01-01T00:00:00Z"}
            if d == doc
            else known(d),
        )  # fmt: skip
    editor = signed_in(world, "reviewer@example.org")
    pages = f"/api/documents/{doc}/pages"
    body = {"expected_revision": 0, "status": "checked"}
    one = editor.post(f"{pages}/1", json=body | {"units": units(first),
                      "resolutions": {flag_id(): {"decision": "use_check", "reader": "mineru"}}})  # fmt: skip
    assert one.is_success, one.text
    assert editor.post(
        f"{pages}/2", json=body | {"units": units("2. Citation."), "resolutions": {}}
    ).is_success
    if doc == ACT:
        assert confirm_details(editor).is_success
    for warning in (editor.get(f"/api/documents/{doc}").json()["text_check"] or {})["warnings"]:
        if warning["code"] == "left_out":  # a number neither reading has, typed in review
            said = {"key": warning["key"], "looked": True, "reason": "not_printed"}
            assert editor.post(f"/api/documents/{doc}/warnings", json=said).is_success
    signer = signed_in(world, "approver@example.org")
    page = signer.get(f"/api/documents/{doc}").json()
    text = page["text_check"] or {}
    seen = {k: page.get(k) or text.get(k) for k in ("content_sha256", "details_sha256", "text_sha256", "structure_sha256", "source_sha256")}  # fmt: skip
    approved = signed(
        signer,
        doc,
        {"expected_revision": 0, "decision": "approved", "rights_basis": "s.3(b)",
              "materials": MATERIALS, "shown": seen},
    )  # fmt: skip
    assert approved.is_success, approved.text
    if public:
        with store.engine.begin() as db:
            db.execute(insert(publication_status).values(
                document_id=doc, work=ACT, jurisdiction="ng", details="public", text="public", reason="",
                run_id=1, updated_at=now()))  # fmt: skip
    return editor, signer


def two_editions(world, tmp_path, monkeypatch):
    edition(world, tmp_path, monkeypatch, ACT, "1. Accounts prepared under section 199 of this Act.")
    return edition(world, tmp_path, monkeypatch, LATER, "1. Accounts prepared under section 200 of this Act.")


def first_provision(browser, doc):
    answer = browser.get(f"/api/documents/{doc}/dated/provisions")
    assert answer.status_code == 200, answer.text
    return answer.json()["provisions"][0]["locator"]


DAYS = {ACT: "2024-02-01", LATER: "2025-03-01"}


def pin(browser, doc, **values):
    return {"document": doc, "locator": first_provision(browser, doc), "published": DAYS[doc], **values}


def stated(browser, doc=LATER, **values):
    return {
        "component": "section 1", "reference": "Made-up Accounts Act, s. 1", "starts_on": "2025-03-01",
        "end_state": "open", "reviewed_through": "2026-06-30", "authority": "authoritative",
        "programme": "made-up-acts-2026", "review_due": "2099-12-31", "kind": "consolidation",
        "result": "reviewed", "reviewer_role": "Reviewer, legislation",
        "selected": pin(browser, doc), **values,
    }  # fmt: skip


def propose(browser, **values):
    return browser.post(f"{URL}/reviews/proposals", json={"review": stated(browser, **values)})


def decide(browser, kind, key, item, status, expected, **values):
    return browser.post(
        f"{URL}/{kind}", json={key: item, "status": status, "expected_revision": expected, **values}
    )


def test_a_review_rests_only_on_an_approved_public_edition_named_by_what_the_workbench_holds(
    world, tmp_path, monkeypatch
):
    reviewer, _ = edition(
        world, tmp_path, monkeypatch, ACT, "1. Accounts prepared under section 199 of this Act.", public=False
    )
    refused = reviewer.get(f"{URL}/provisions")
    assert refused.status_code == 422 and "not public" in refused.json()["message"]
    store, _ = world
    with store.engine.begin() as db:
        db.execute(insert(publication_status).values(
            document_id=ACT, work=ACT, jurisdiction="ng", details="public", text="public", reason="",
            run_id=1, updated_at=now()))  # fmt: skip
    offered = reviewer.get(f"{URL}/provisions").json()
    assert offered["work"] == ACT and len(offered["content_hash"]) == 64
    one = offered["provisions"][0]
    assert "section 199" in one["words"] and len(one["span_hash"]) == 64
    for values, why in (
        (
            {"selected": {"document": ACT, "locator": "no_such", "published": DAYS[ACT]}},
            "no provision no_such",
        ),
        ({"selected": pin(reviewer, ACT, version="v")}, "name the document"),
        (
            {"selected": {"document": ACT, "locator": one["locator"]}},
            "give the day the edition was published",
        ),
        ({"selected": pin(reviewer, ACT, published="2999-01-01")}, "has not come"),
        ({"result": "settled"}, "result"),
        ({"reviewed_through": "2024-01-01"}, "on or after the start"),
        ({"starts_on": "2024-01-31"}, "before a text it rests on was published (2024-02-01)"),  # KF-DT-03
        ({"ends_on": "2025-06-01"}, "only when, the end is known"),
    ):
        answer = propose(reviewer, **({"doc": ACT} | values))
        assert answer.status_code == 422 and why in answer.json()["message"], answer.text
    extra = reviewer.post(
        f"{URL}/reviews/proposals", json={"review": stated(reviewer, ACT) | {"approved_by": "x"}}
    )
    assert extra.status_code == 422 and "states only" in extra.json()["message"]
    # A look before saving records nothing.
    looked = reviewer.post(
        f"{URL}/reviews/proposals", json={"review": stated(reviewer, ACT), "preview": True}
    )
    assert looked.status_code == 200 and looked.json()["reach"][1]["day"] == "2025-03-01"
    assert reviewer.get(URL).json()["reviews"] == []
    made = propose(reviewer, doc=ACT)
    assert made.status_code == 200 and made.json()["revision"] == 1
    [held] = reviewer.get(URL).json()["reviews"]
    kept = held["review"]["selected"]
    assert held["status"] == "proposed" and kept["content_hash"] == offered["content_hash"]
    assert kept["span_hash"] == one["span_hash"] and kept["published"] == DAYS[ACT]
    assert set(kept) >= {"document", "work", "language", "locator"}
    # Its reach: no answer the day before, the edition's words from its first day to the day reviewed to.
    assert [r["day"] for r in held["reach"]] == ["2025-02-28", "2025-03-01", "2026-06-30", "2026-07-01"]
    assert "before it starts" in held["reach"][0]["answer"] and "only up to" in held["reach"][3]["answer"]


def test_another_account_approves_stating_a_role_and_nobody_approves_their_own(world, tmp_path, monkeypatch):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    review_id = propose(reviewer).json()["dated_review_id"]
    args = ("reviews", "dated_review_id", review_id)
    assert decide(reviewer, *args, "approved", 1, approver_role=ROLE).status_code == 403
    own = propose(approver).json()["dated_review_id"]
    refused = decide(approver, "reviews", "dated_review_id", own, "approved", 1, approver_role=ROLE)
    assert refused.status_code == 409 and "not the one that proposed it" in refused.json()["message"]
    assert decide(approver, *args, "approved", 1).status_code == 422
    assert decide(approver, *args, "rejected", 1).status_code == 422  # why is said
    assert (
        decide(approver, *args, "approved", 0, approver_role=ROLE).status_code == 409
    )  # someone saved since
    assert decide(approver, *args, "withdrawn", 1, comment="x").status_code == 409  # not yet approved
    done = decide(approver, *args, "approved", 1, approver_role=ROLE)
    assert done.status_code == 200 and done.json()["revision"] == 2
    [held] = [r for r in approver.get(URL).json()["reviews"] if r["dated_review_id"] == review_id]
    assert held["status"] == "approved" and held["review"]["approval"]["approver_role"] == ROLE
    assert [h["status"] for h in held["history"]] == ["approved", "proposed"]
    # An approved review is not approved again or rejected: it is withdrawn, with the reason.
    assert decide(approver, *args, "rejected", 2, comment="no").status_code == 409
    assert decide(approver, *args, "withdrawn", 2).status_code == 422
    assert decide(approver, *args, "withdrawn", 2, comment="The edition was misread.").status_code == 200


def test_a_review_proposed_before_the_start_rule_is_not_approved_past_it(world, tmp_path, monkeypatch):
    """KT-AP-05."""
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    with monkeypatch.context() as then:
        then.setattr("workbench.dated.too_early", lambda review: None)
        early = propose(reviewer, doc=ACT, starts_on="2024-01-31").json()["dated_review_id"]
    refused = decide(approver, "reviews", "dated_review_id", early, "approved", 1, approver_role=ROLE)
    assert (
        refused.status_code == 409 and "before a text it rests on was published" in refused.json()["message"]
    )


def test_two_approved_answers_for_one_day_are_refused_unless_one_replaces_the_other(
    world, tmp_path, monkeypatch
):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    first = propose(reviewer).json()["dated_review_id"]
    assert decide(approver, "reviews", "dated_review_id", first, "approved", 1, approver_role=ROLE).is_success
    again = propose(reviewer, starts_on="2026-01-01")
    assert again.status_code == 200 and first in again.json()["conflict"]
    second = again.json()["dated_review_id"]
    refused = decide(approver, "reviews", "dated_review_id", second, "approved", 1, approver_role=ROLE)
    assert refused.status_code == 409 and "Two answers for one day" in refused.json()["message"]
    # Days that do not meet are two reviews; so is one that names the review it replaces.
    apart = propose(reviewer, doc=ACT, starts_on="2024-02-01", ends_on="2025-03-01", end_state="known",
                    kind="original").json()  # fmt: skip
    assert apart["conflict"] is None
    assert decide(approver, "reviews", "dated_review_id", apart["dated_review_id"], "approved", 1,
                  approver_role=ROLE).is_success  # fmt: skip
    replacing = propose(reviewer, starts_on="2025-06-01", supersedes=first).json()
    assert replacing["conflict"] is None
    assert decide(approver, "reviews", "dated_review_id", replacing["dated_review_id"], "approved", 1,
                  approver_role=ROLE).is_success  # fmt: skip
    assert propose(reviewer, supersedes="dtr_00000000-0000-4000-8000-000000000009").status_code == 422


def test_an_edition_changed_since_the_proposal_is_not_approved_on(world, tmp_path, monkeypatch):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    review_id = propose(reviewer).json()["dated_review_id"]
    changed = reviewer.post(f"/api/documents/{LATER}/pages/1", json={
        "expected_revision": 1, "status": "checked", "units": units("1. Accounts prepared otherwise."),
        "resolutions": {flag_id(): {"decision": "use_check", "reader": "mineru"}}})  # fmt: skip
    assert changed.is_success, changed.text
    refused = decide(approver, "reviews", "dated_review_id", review_id, "approved", 1, approver_role=ROLE)
    assert refused.status_code == 422 and "changed since it was approved" in refused.json()["message"]


def test_a_mapping_joins_one_provision_across_two_editions_and_a_review_names_it(
    world, tmp_path, monkeypatch
):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    old, new = (pin(reviewer, d) for d in (ACT, LATER))
    url = f"{URL}/mappings/proposals"
    same = reviewer.post(url, json={"mapping": {"component": "section 1", "from_pin": old, "to_pin": old}})
    assert same.status_code == 422 and "one text" in same.json()["message"]
    back = reviewer.post(url, json={"mapping": {"component": "section 1", "from_pin": new, "to_pin": old}})
    assert back.status_code == 422 and "earlier edition to a later one" in back.json()["message"]
    made = reviewer.post(url, json={"mapping": {"component": "section 1", "from_pin": old, "to_pin": new}})
    assert made.status_code == 200, made.text
    mapping_id = made.json()["mapping_id"]
    # A proposed mapping joins nothing yet; an earlier provision is named only with its mapping.
    early = propose(reviewer, previous=old, mapping=mapping_id)
    assert early.status_code == 422 and "no approved mapping" in early.json()["message"]
    assert propose(reviewer, previous=old).status_code == 422
    assert (
        decide(reviewer, "mappings", "mapping_id", mapping_id, "approved", 1, approver_role=ROLE).status_code
        == 403
    )
    assert decide(
        approver, "mappings", "mapping_id", mapping_id, "approved", 1, approver_role=ROLE
    ).is_success
    joined = propose(reviewer, previous=old, mapping=mapping_id)
    assert joined.status_code == 200, joined.text
    listed = reviewer.get(URL).json()
    assert listed["mappings"][0]["status"] == "approved"
    assert listed["reviews"][0]["review"]["mapping"] == mapping_id
    # A withdrawn mapping never leaves a review standing on it: the review is withdrawn first, and one
    # still waiting is not approved on a mapping that has gone (Q04.4: a changed dependency is not used).
    review_id = joined.json()["dated_review_id"]
    waiting = propose(reviewer, previous=old, mapping=mapping_id).json()["dated_review_id"]
    assert decide(
        approver, "reviews", "dated_review_id", review_id, "approved", 1, approver_role=ROLE
    ).is_success

    def withdraw():
        return decide(
            approver, "mappings", "mapping_id", mapping_id, "withdrawn", 2, comment="Wrong section."
        )

    held = withdraw()
    assert held.status_code == 409 and "withdraw them first (section 1 from" in held.json()["message"]
    assert decide(
        approver, "reviews", "dated_review_id", review_id, "withdrawn", 2, comment="Wrong section."
    ).is_success
    assert withdraw().status_code == 200
    late = decide(approver, "reviews", "dated_review_id", waiting, "approved", 1, approver_role=ROLE)
    assert late.status_code == 409 and "no longer approved" in late.json()["message"]


def test_a_coverage_statement_is_bound_to_the_reviewed_changes_held_and_rests_on_a_public_record(
    world, tmp_path, monkeypatch
):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    said = {"programme": "made-up-acts-2026", "cutoff": "2026-06-30", "review_due": "2099-12-31",
            "evidence": {"document": LATER}}  # fmt: skip
    url = f"{URL}/coverage/proposals"
    for values, why in (
        ({"evidence": {"document": "no-such"}}, "No such document"),
        ({"review_due": "2026-01-01"}, "due on or after"),
        ({"inventory": ["evt_x"]}, "states only"),
    ):
        answer = reviewer.post(url, json={"coverage": said | values})
        assert answer.status_code in (404, 422) and why in answer.json()["message"], answer.text
    made = reviewer.post(url, json={"coverage": said})
    assert made.status_code == 200 and made.json()["inventory"] == []
    coverage_id = made.json()["coverage_id"]
    args = ("coverage", "coverage_id", coverage_id)
    assert decide(approver, *args, "approved", 1, approver_role=ROLE).is_success
    [held] = approver.get(URL).json()["coverage"]
    assert held["status"] == "approved" and not held["stale"] and not held["overdue"]
    assert held["coverage"]["evidence"] == {"document": LATER, "work": ACT}
    # A known gap goes all the way to the file that is staged: it never turns into "complete" on the way.
    gap = {
        "state": "incomplete",
        "since": "1990-01-01",
        "language": "en",
        "exclusions": ["Notices before 1990"],
    }
    refused = reviewer.post(url, json={"coverage": said | {"state": "incomplete"}})
    assert refused.status_code == 422 and "says what was not checked" in refused.json()["message"]
    second = reviewer.post(url, json={"coverage": said | gap}).json()["coverage_id"]
    assert decide(approver, "coverage", "coverage_id", second, "approved", 1, approver_role=ROLE).is_success
    whole, part = complete(None, approver.get("/api/dated/export").json())[1]
    assert (whole.state, whole.exclusions) == ("complete", ())
    assert part.model_dump(mode="json", include=set(gap)) == gap


def test_an_agent_account_records_none_and_the_export_is_every_approved_and_withdrawn_step(
    world, tmp_path, monkeypatch
):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    assert propose(agent).status_code == 403
    review_id = propose(reviewer).json()["dated_review_id"]
    args = ("reviews", "dated_review_id", review_id)
    assert decide(agent, *args, "approved", 1, approver_role=ROLE).status_code == 403
    assert reviewer.get("/api/dated/export").status_code == 403
    assert approver.get("/api/dated/export").json() == {"mappings": [], "reviews": [], "coverage": []}
    assert decide(approver, *args, "approved", 1, approver_role=ROLE).is_success
    assert decide(approver, *args, "withdrawn", 2, comment="Entered for the wrong edition.").is_success
    out = approver.get("/api/dated/export").json()["reviews"]
    assert [(r["id"], r["revision"], r["review_state"]) for r in out] == [
        (review_id, 1, "approved"), (review_id, 2, "withdrawn"),
    ]  # fmt: skip
    assert (
        out[0]["reviewed_by"] == "Rev" and out[0]["approved_by"] == "App" and out[0]["approver_role"] == ROLE
    )
    assert "proposed_by" not in out[0] and out[0]["selected"]["document"] == LATER


def test_the_listing_names_the_works_editions_and_whether_each_can_be_relied_on(world, tmp_path, monkeypatch):
    reviewer, _ = edition(
        world, tmp_path, monkeypatch, ACT, "1. Accounts prepared under section 199 of this Act."
    )
    edition(
        world,
        tmp_path,
        monkeypatch,
        LATER,
        "1. Accounts prepared under section 200 of this Act.",
        public=False,
    )
    listed = {e["document"]: e for e in reviewer.get(URL).json()["editions"]}
    assert listed[ACT]["usable"] and listed[ACT]["record_public"] and listed[ACT]["why"] is None
    assert not listed[LATER]["usable"] and listed[LATER]["why"] == "its text is not public"


def test_the_dated_script_shares_no_top_level_name_with_the_scripts_loaded_beside_it():
    """Classic scripts share one scope: a second `const` of a name stops the whole page from loading."""
    import re
    from pathlib import Path

    from workbench import dated

    static = Path(dated.__file__).parent / "static"
    declared = re.compile(r"^(?:const|let|var|function|async function) ([A-Za-z_$][\w$]*)", re.M)
    loaded = re.findall(r'<script src="/static/([\w.-]+)"', (static / "index.html").read_text())
    assert "dated.js" in loaded
    mine = set(declared.findall((static / "dated.js").read_text()))
    for other in loaded:
        if other != "dated.js":
            assert not mine & set(declared.findall((static / other).read_text())), other


def test_an_edition_has_one_publication_day_in_everything_approved(world, tmp_path, monkeypatch):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    first = propose(reviewer).json()["dated_review_id"]
    other = propose(reviewer, starts_on="2025-04-01", ends_on="2025-05-01", end_state="known", component="section 2",
                    selected=pin(reviewer, LATER, published="2025-04-01"))  # fmt: skip
    assert other.status_code == 200  # nothing is approved yet: either day may be the right one
    assert decide(approver, "reviews", "dated_review_id", first, "approved", 1, approver_role=ROLE).is_success
    refused = decide(approver, "reviews", "dated_review_id", other.json()["dated_review_id"], "approved", 1,
                     approver_role=ROLE)  # fmt: skip
    assert refused.status_code == 409 and "one publication day" in refused.json()["message"]
    again = propose(reviewer, starts_on="2025-04-01", ends_on="2025-05-01", end_state="known", component="section 2",
                    selected=pin(reviewer, LATER, published="2025-04-01"))  # fmt: skip
    assert again.status_code == 422 and f"published on {DAYS[LATER]} ({first})" in again.json()["message"]
    listed = {e["document"]: e for e in reviewer.get(URL).json()["editions"]}
    assert listed[LATER]["published"] == DAYS[LATER] and listed[ACT]["published"] is None


def test_the_queue_is_told_of_approved_reviews_and_statements_overdue_or_due_soon(
    world, tmp_path, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    today = datetime.now(UTC).date()  # the day the workbench goes by, not this computer's
    soon, far = ((today + timedelta(days=n)).isoformat() for n in (10, 400))
    ids = [propose(reviewer, review_due=day, component=name, starts_on=start, ends_on=end, end_state="known")
           .json()["dated_review_id"]
           for day, name, start, end in ((soon, "section 1", "2025-03-01", "2025-06-01"),
                                         (far, "section 2", "2025-03-01", "2025-06-01"))]  # fmt: skip
    assert reviewer.get("/api/dated/due").json() == {"items": []}  # proposed only: nothing is in use
    for review_id in ids:
        assert decide(
            approver, "reviews", "dated_review_id", review_id, "approved", 1, approver_role=ROLE
        ).is_success
    [due] = reviewer.get("/api/dated/due").json()["items"]
    assert (due["what"], due["review_due"], due["overdue"], due["document"]) == (
        "section 1",
        soon,
        False,
        ACT,
    )
    # Its day passes: it is overdue, and the page says it answers nothing.
    store, _ = world
    from sqlalchemy import update

    from workbench.store import dated_review_revision as table

    with store.engine.begin() as db:
        row = db.execute(table.select().where(table.c.dated_review_id == ids[0], table.c.revision == 2)).one()
        db.execute(update(table).where(table.c.id == row.id).values(
            review=row.review | {"review_due": (today - timedelta(days=1)).isoformat()}))  # fmt: skip
    assert reviewer.get("/api/dated/due").json()["items"][0]["overdue"] is True
    [held] = [r for r in reviewer.get(URL).json()["reviews"] if r["dated_review_id"] == ids[0]]
    assert held["overdue"] and "Overdue" in held["reach"][-1]["answer"]


def corrected(world, words, revision):
    """The later edition's first page saved again with these words, and the document approved again."""
    editor, signer = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    body = {"expected_revision": revision, "status": "checked", "units": units(words),
            "resolutions": {flag_id(): {"decision": "use_check", "reader": "mineru"}}}  # fmt: skip
    assert editor.post(f"/api/documents/{LATER}/pages/1", json=body).is_success

    def approve(decision="approved"):
        page = signer.get(f"/api/documents/{LATER}").json()
        text = page["text_check"] or {}
        seen = {k: page.get(k) or text.get(k) for k in ("content_sha256", "details_sha256", "text_sha256", "structure_sha256", "source_sha256")}  # fmt: skip
        done = signed(signer, LATER, {"expected_revision": len(page["approvals"]), "decision": decision,
                      "rights_basis": "s.3(b)", "materials": MATERIALS, "shown": seen, "comment": "Read again."})  # fmt: skip
        assert done.is_success, done.text

    return approve


def test_a_review_comes_back_when_its_provision_is_corrected_and_leaves_when_replaced(
    world, tmp_path, monkeypatch
):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)

    def waiting():
        return [(i["kind"], i["item"], i["why"]) for i in reviewer.get("/api/lapsed").json()["items"]]

    first = propose(reviewer).json()["dated_review_id"]
    args = ("reviews", "dated_review_id")
    assert decide(approver, *args, first, "approved", 1, approver_role=ROLE).is_success
    assert waiting() == []
    approve = corrected(world, "1. Accounts prepared under section 201 of this Act.", 1)
    assert waiting() == []  # readers still have the approved words: nothing has moved yet
    approve()
    [(kind, item, why)] = waiting()
    assert (kind, item) == ("review", first) and "corrected after this was approved" in why
    second = propose(reviewer, supersedes=first).json()["dated_review_id"]
    done = decide(approver, *args, second, "approved", 1, approver_role=ROLE)
    assert done.is_success, done.text
    assert waiting() == []


def test_only_what_was_approved_brings_a_review_back_or_sends_it_away(world, tmp_path, monkeypatch):
    """C05, KF-DT-02: a page saved and not approved is no part of the edition; an edition no longer public
    can hold no review."""
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    first = propose(reviewer).json()["dated_review_id"]
    assert decide(approver, "reviews", "dated_review_id", first, "approved", 1, approver_role=ROLE).is_success

    def waiting():
        return [i["item"] for i in reviewer.get("/api/lapsed").json()["items"]]

    corrected(world, "1. Accounts prepared under section 201 of this Act.", 1)()
    assert waiting() == [first]
    # The old words put back, unsigned: readers still have the corrected ones, so it still waits.
    corrected(world, "1. Accounts prepared under section 200 of this Act.", 2)
    assert waiting() == [first]
    store, _ = world
    with store.engine.begin() as db:
        db.execute(
            publication_status.update()
            .where(publication_status.c.document_id == LATER)
            .values(text="withdrawn")
        )
    [item] = reviewer.get("/api/lapsed").json()["items"]
    assert item["item"] == first and "no longer have the text" in item["why"]


def test_an_approved_correction_of_the_structure_alone_brings_a_review_back(world, monkeypatch):
    """C06: no word of the text changed, and the section the review rests on ends earlier."""
    editor, signer = ready(world, monkeypatch)
    store, library = world
    act = library.act(ACT)

    def words():
        head = store.approvals(ACT)[0]
        return spans(text_held(store, library, act, head))

    before = words()
    data = editor.get(PATH).json()
    at = data["current"]["text"].encode().index(b"3. This Act")
    proposal = {"base": data["base"], "reason": "Printed 3.", "operations": [{"start_section": at}]}
    seen = editor.post(PATH + "/preview", json=proposal).json()
    saved = editor.post(PATH, json=proposal | {k: seen[k] for k in ("command", "comparison")})
    assert saved.is_success, saved.text
    assert words() == before  # saved, and not approved
    assert sign_correction(signer, 1, shown(signer) | {"structure_revision": 1}).is_success
    after = words()
    assert set(after) > set(before) and any(after[k] != before[k] for k in before)


def test_a_coverage_statement_comes_back_when_the_reviewed_changes_are_others(world, tmp_path, monkeypatch):
    reviewer, approver = two_editions(world, tmp_path, monkeypatch)
    said = {
        "programme": "p",
        "cutoff": "2026-06-30",
        "review_due": "2099-12-31",
        "evidence": {"document": LATER},
    }
    made = reviewer.post(f"{URL}/coverage/proposals", json={"coverage": said}).json()["coverage_id"]
    assert decide(approver, "coverage", "coverage_id", made, "approved", 1, approver_role=ROLE).is_success
    assert reviewer.get("/api/lapsed").json()["items"] == []
    monkeypatch.setattr("workbench.dated.reviewed_events", lambda store, work: ["evt_made_up"])
    [item] = reviewer.get("/api/lapsed").json()["items"]
    assert (item["kind"], item["item"]) == ("coverage", made) and "reviewed changes" in item["why"]
