"""Scoped findings in the workbench (EDT-07): a reviewer proposes a finding on a confirmed citation of
a judgment, in the citing paragraph's own words; another account, with a legal qualification, approves
or rejects it; an approved finding is marked contested or withdrawn, never edited; and what exports is
the findings file operations.treatments stages, each step a revision."""

from test_citations import ACT, CITED, CITING
from test_workbench_citations import proposed as proposed  # noqa: F401
from test_workbench_citations import signed_in
from test_workbench_citations import world as world  # noqa: F401

from operations.treatments import AssertionFile

ADVOCATE = "Barrister and Solicitor of the Supreme Court of Nigeria"
P = "prp_00000000-0000-4000-8000-000000000001"
URL = f"/api/documents/{CITING}/findings"


def cited(world, proposed):
    """The judgment's two citations confirmed: of an Act and of a judgment. Their IDs by cited work."""
    approver = signed_in(world, "approver@example.org")
    approver.post(f"/api/documents/{CITING}/citations/proposals", json=proposed)
    ids = {}
    for item in approver.get(f"/api/documents/{CITING}/citations").json()["citations"]:
        body = {"citation_id": item["citation_id"], "expected_revision": 1, "status": "confirmed",
                "reviewer_role": "owner"}  # fmt: skip
        assert approver.post(f"/api/documents/{CITING}/citations", json=body).status_code == 200
        ids[item["citation"]["cited_work"]] = item["citation_id"]
    return ids


def stated(citation, **values):
    return {
        "citation": citation, "family": "treatment", "opinion": "majority", "proposition": P,
        "proposition_revision": 1, "treatment": "overrules", "direction": "negative",
        "issue": "whether the earlier decision stands", "assessed_on": "2026-06-01", "locator": "para_3",
        "quote": "That decision is overruled.", "reasons": "The paragraph says so in terms.", **values,
    }  # fmt: skip


def propose(browser, citation, **values):
    return browser.post(f"{URL}/proposals", json={"finding": stated(citation, **values)})


def decide(browser, finding_id, status, expected, **values):
    body = {"finding_id": finding_id, "status": status, "expected_revision": expected, **values}
    return browser.post(URL, json=body)


def exported(browser):
    answer = browser.get(f"{URL}/export")
    assert answer.status_code == 200, answer.text
    return AssertionFile.model_validate(answer.json()).assertions


def test_a_finding_is_proposed_only_on_a_confirmed_citation_of_a_judgment_in_the_paragraphs_words(
    world, proposed
):
    ids = cited(world, proposed)
    reviewer = signed_in(world, "reviewer@example.org")
    shown = reviewer.get(URL).json()
    assert [c["citation_id"] for c in shown["citations"]] == [ids[CITED]] and shown["findings"] == []
    for citation, why in ((ids[ACT], "confirmed citation of a judgment"), ("cit_x", "confirmed citation")):
        refused = propose(reviewer, citation)
        assert refused.status_code == 422 and why in refused.json()["message"]
    assert (
        "not this paragraph's words" in propose(reviewer, ids[CITED], quote="Never said.").json()["message"]
    )
    assert "No paragraph para_9" in propose(reviewer, ids[CITED], locator="para_9").json()["message"]
    # The model's own rules are the catalogue's: an overruling is the majority's; a treatment names its
    # proposition; an order is no view of the law; nothing else may be stated.
    for values, why in (
        ({"opinion": "dissent"}, "majority"),
        ({"proposition": None}, "names the proposition"),
        ({"outcome": "reversed", "order_scope": "costs"}, "names the proposition"),
        ({"forum": "ng-fhc"}, "jurisdiction"),
    ):
        refused = propose(reviewer, ids[CITED], **values)
        assert refused.status_code == 422 and why in refused.json()["message"], refused.text
    extra = reviewer.post(f"{URL}/proposals", json={"finding": stated(ids[CITED]) | {"approval": {}}})
    assert extra.status_code == 422
    made = propose(reviewer, ids[CITED])
    assert made.status_code == 200 and made.json()["revision"] == 1
    [held] = reviewer.get(URL).json()["findings"]
    assert held["status"] == "proposed" and held["finding"]["proposed_by"] == "reviewer@example.org"
    assert exported(reviewer) == ()  # a proposal is not exported
    # The citation withdrawn: no new finding is proposed on it.
    approver = signed_in(world, "approver@example.org")
    gone = {"citation_id": ids[CITED], "expected_revision": 2, "status": "withdrawn"}
    assert approver.post(f"/api/documents/{CITING}/citations", json=gone).status_code == 200
    assert propose(reviewer, ids[CITED]).status_code == 422 and reviewer.get(URL).json()["citations"] == []


def test_another_account_with_a_qualification_approves_and_nobody_approves_their_own(world, proposed):
    ids = cited(world, proposed)
    advocate = signed_in(world, "advocate@example.org")
    approver = signed_in(world, "approver@example.org")
    reviewer = signed_in(world, "reviewer@example.org")
    fid = propose(advocate, ids[CITED]).json()["finding_id"]
    own = decide(advocate, fid, "approved", 1, approver_qualification=ADVOCATE)
    assert own.status_code == 409 and "Another account" in own.json()["message"]
    assert decide(advocate, fid, "rejected", 1).status_code == 409  # nor rejects their own
    assert decide(reviewer, fid, "approved", 1, approver_qualification=ADVOCATE).status_code == 403
    assert decide(approver, fid, "approved", 1, approver_qualification="  ").status_code == 422
    assert decide(approver, fid, "approved", 2, approver_qualification=ADVOCATE).status_code == 409  # stale
    assert decide(approver, "tas_x", "approved", 1).status_code == 422
    assert decide(approver, fid, "contested", 1, comment="No.").status_code == 409  # not yet approved
    assert decide(approver, fid, "approved", 1, approver_qualification=ADVOCATE).json()["revision"] == 2
    assert decide(approver, fid, "approved", 2, approver_qualification=ADVOCATE).status_code == 409
    [one] = exported(reviewer)
    assert (one.id, one.revision, one.review_state) == (fid, 1, "approved")
    assert (one.proposed_by, one.approved_by, one.approver_qualification) == (
        "Test Advocate",
        "App",
        ADVOCATE,
    )
    assert (one.citation, one.proposition, one.treatment, one.locator) == (
        ids[CITED],
        P,
        "overrules",
        "para_3",
    )

    # A proposal rejected leaves nothing to stage.
    other = propose(advocate, ids[CITED], opinion="concurrence", treatment="follows", direction="positive")
    assert decide(approver, other.json()["finding_id"], "rejected", 1).status_code == 200
    assert [a.id for a in exported(reviewer)] == [fid]


def test_an_approved_finding_is_contested_or_withdrawn_never_edited_and_each_step_is_exported(
    world, proposed
):
    ids = cited(world, proposed)
    advocate = signed_in(world, "advocate@example.org")
    approver = signed_in(world, "approver@example.org")
    fid = propose(advocate, ids[CITED]).json()["finding_id"]
    decide(approver, fid, "approved", 1, approver_qualification=ADVOCATE)
    # A second conclusion on the same scope is a disagreement: it is not approved beside the first.
    rival = propose(approver, ids[CITED], treatment="distinguishes", direction="neutral").json()["finding_id"]
    clash = decide(advocate, rival, "approved", 1, approver_qualification=ADVOCATE)
    assert clash.status_code == 409 and "same opinion, proposition" in clash.json()["message"]
    # Another scope (a dissent) is another fact, and stands beside it.
    dissent = propose(approver, ids[CITED], opinion="dissent", treatment="doubts").json()["finding_id"]
    assert decide(advocate, dissent, "approved", 1, approver_qualification=ADVOCATE).status_code == 200

    assert decide(approver, fid, "contested", 2).status_code == 422  # say why
    assert (
        decide(approver, fid, "contested", 2, comment="The rival reading is arguable.").json()["revision"]
        == 3
    )
    assert decide(advocate, rival, "approved", 1, approver_qualification=ADVOCATE).status_code == 200
    assert decide(advocate, rival, "contested", 2, comment="Disputed with the first.").status_code == 200
    assert decide(approver, fid, "approved", 3, approver_qualification=ADVOCATE).status_code == 409
    assert decide(approver, fid, "withdrawn", 3, comment="Superseded.").json()["revision"] == 4
    assert decide(approver, fid, "withdrawn", 4, comment="Again.").status_code == 409

    steps = [(a.id, a.revision, a.review_state) for a in exported(approver)]
    assert steps == [
        (fid, 1, "approved"), (fid, 2, "contested"), (fid, 3, "withdrawn"),
        (rival, 1, "approved"), (rival, 2, "contested"),
        (dissent, 1, "approved"),
    ]  # fmt: skip
    first, second, third = exported(approver)[:3]
    same = {"id", "revision", "review_state"}
    assert first.model_dump(exclude=same) == second.model_dump(exclude=same) == third.model_dump(exclude=same)
    [held] = [f for f in approver.get(URL).json()["findings"] if f["finding_id"] == fid]
    assert [h["status"] for h in held["history"]] == ["withdrawn", "contested", "approved", "proposed"]


def test_an_agent_account_records_no_finding(world, proposed):
    ids = cited(world, proposed)
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    refused = propose(agent, ids[CITED])
    assert refused.status_code == 403 and "Agent accounts" in refused.json()["message"]
    assert decide(agent, "tas_00000000-0000-4000-8000-000000000001", "approved", 1).status_code == 403


def test_a_paragraph_under_a_dissenting_heading_is_not_recorded_as_another_opinion(
    world, proposed, monkeypatch
):
    """KW-S4-01: the court's overruling cannot rest on a paragraph the text heads as a dissent."""
    from workbench import citations, findings

    assert citations.said_otherwise("DISSENTING JUDGMENT DELIVERED BY JANE ROE, JSC", "majority") == "dissent"
    assert citations.said_otherwise("Dissent of Roe JSC", "unknown") == "dissent"
    assert citations.said_otherwise("DISSENTING JUDGMENT", "dissent") is None
    assert citations.said_otherwise("CONCURRING JUDGMENT OF ROE, JSC", "majority") == "concurrence"
    assert citations.said_otherwise("Concurrence", "concurrence") is None
    # A heading that names neither says nothing: the reviewer's own reading stands.
    for heading in ("LEAD JUDGMENT DELIVERED BY JOHN DOE, JSC", "", "JUDGMENT"):
        for opinion in ("majority", "dissent", "concurrence", "plurality", "unknown"):
            assert citations.said_otherwise(heading, opinion) is None
    # In the workbench: the same paragraph, headed as a dissent in the text.
    ids = cited(world, proposed)
    reviewer = signed_in(world, "reviewer@example.org")
    read = findings.paragraphs
    monkeypatch.setattr(
        findings,
        "paragraphs",
        lambda text: {k: v | {"opinion": "DISSENTING JUDGMENT OF ROE, JSC"} for k, v in read(text).items()},
    )
    refused = propose(reviewer, ids[CITED])
    assert (
        refused.status_code == 422
        and "heads this paragraph's opinion as a dissent" in refused.json()["message"]
    )
    assert propose(reviewer, ids[CITED], opinion="dissent", treatment="doubts").status_code == 200


def test_the_listing_offers_the_cited_judgments_approved_propositions(world, proposed, monkeypatch):
    """KW-UI-02: the form chooses a proposition of the cited judgment; its ID and revision are not typed.
    Only the latest revision of each, and only while it is approved."""
    reviewer = signed_in(world, "reviewer@example.org")
    cited(world, proposed)
    other = "prp_00000000-0000-4000-8000-000000000002"

    def revisions(work=None):
        said = {
            "locator": "para_4",
            "opinion": "majority",
            "issue": "the first issue",
            "quote": "Made-up words.",
        }
        rows = [
            {"proposition_id": P, "revision": 1, "status": "proposed", "proposition": said},
            {"proposition_id": P, "revision": 2, "status": "approved", "proposition": said},
            {"proposition_id": other, "revision": 1, "status": "approved", "proposition": said},
            {"proposition_id": other, "revision": 2, "status": "withdrawn", "proposition": said},
        ]
        return rows if work == CITED else []

    monkeypatch.setattr(world[0], "proposition_revisions", revisions)
    listed = reviewer.get(URL).json()
    assert listed["propositions"][CITED] == [
        {"id": P, "revision": 2, "locator": "para_4", "opinion": "majority", "issue": "the first issue",
         "quote": "Made-up words."}
    ]  # fmt: skip
    assert all(found == [] for work, found in listed["propositions"].items() if work != CITED)
