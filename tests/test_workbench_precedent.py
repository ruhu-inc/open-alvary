"""Propositions and court assessments in the workbench (EDT-06): a reviewer proposes what a passage of
a judgment decides, in the paragraph's own words; another account, with a legal qualification, approves
or rejects it; an approved one is withdrawn, never edited. An assessment of an approved proposition in a
court rests on reviewed register entries as they are when it is proposed, and is not approved once they
have changed. What exports is the precedent file operations.precedent stages."""

import copy
import json

import pytest
from test_citations import CITING
from test_courts import register
from test_workbench_citations import signed_in
from test_workbench_citations import world as world  # noqa: F401

from api import courts
from operations.precedent import PrecedentFile
from workbench import precedent

ADVOCATE = "Advocate of the High Court of Xland"
URL = f"/api/documents/{CITING}"


@pytest.fixture
def books(tmp_path, monkeypatch):
    """Xland's register written where registers are read; the test may rewrite it."""
    folder = tmp_path / "courts"
    folder.mkdir()
    monkeypatch.setattr(courts, "COURTS", folder)

    def write(data):
        (folder / "xx.json").write_text(json.dumps(data))
        return data

    return write


def stated(**values):
    return {
        "court": "ng-sc", "decided_on": "2024-03-01", "opinion": "majority", "locator": "para_3",
        "quote": "That decision is overruled.", "language": "en", "role": "holding",
        "issue": "whether the earlier decision stands", "statement": "Bello v. The State is overruled.", **values,
    }  # fmt: skip


def propose(browser, **values):
    return browser.post(f"{URL}/propositions/proposals", json={"proposition": stated(**values)})


def decide(browser, kind, item_id, status, expected, **values):
    body = {f"{kind}_id": item_id, "status": status, "expected_revision": expected, **values}
    return browser.post(f"{URL}/{kind}s", json=body)


def assess(browser, proposition, **values):
    body = {"proposition": proposition, "forum": "high", "forum_jurisdiction": "xx", "valid_from": "2024-03-01",
            "outcome": "binding", "reasons": "The apex court's holding binds the High Court.",
            "rests_on": ["apex-on-high", "precedent"], **values}  # fmt: skip
    return browser.post(f"{URL}/assessments/proposals", json={"assessment": body})


def exported(browser):
    answer = browser.get(f"{URL}/propositions/export")
    assert answer.status_code == 200, answer.text
    return PrecedentFile.model_validate(answer.json())


def approved(world):
    """One approved proposition: its ID, and the three accounts."""
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    pid = propose(reviewer).json()["proposition_id"]
    assert (
        decide(approver, "proposition", pid, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 200
    )
    return pid, reviewer, approver


def test_a_proposition_under_a_dissenting_heading_is_not_recorded_as_the_majoritys(world, books, monkeypatch):
    """EDT-06, KW-S4-01: the opinion a proposition names is the one the text heads its paragraph with."""
    books(register())
    reviewer = signed_in(world, "reviewer@example.org")
    read = precedent.paragraphs
    monkeypatch.setattr(
        precedent,
        "paragraphs",
        lambda text: {k: v | {"opinion": "DISSENTING JUDGMENT OF ROE, JSC"} for k, v in read(text).items()},
    )
    refused = propose(reviewer)
    assert refused.status_code == 422
    assert "heads this paragraph's opinion as a dissent" in refused.json()["message"]
    assert propose(reviewer, opinion="dissent", role="other").status_code == 200


def test_a_proposition_is_a_paragraphs_own_words_proposed_by_one_account_and_approved_by_another(
    world, books, monkeypatch
):
    books(register())
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    assert "not this paragraph's words" in propose(reviewer, quote="Never said.").json()["message"]
    assert "No paragraph para_9" in propose(reviewer, locator="para_9").json()["message"]
    for values, why in (
        ({"role": "holding", "opinion": "dissent"}, "majority"),
        ({"role": "holding", "opinion": "plurality"}, "shared rationale"),
        ({"statement": None}, "statement"),
        ({"approved_by": "Someone"}, "states only"),
        ({"decision": "another-case"}, "states only"),
    ):
        refused = propose(reviewer, **values)
        assert refused.status_code == 422 and why in refused.json()["message"], values
    assert propose(reviewer, opinion="plurality", shared_rationale_verified=True).status_code == 200
    library, real = world[1], world[1].act
    with monkeypatch.context() as other:  # the same document, were it an Act
        other.setattr(library, "act", lambda act_id: real(act_id) | {"type": "act"})
        of_an_act = propose(reviewer)
    assert of_an_act.status_code == 422 and "of a judgment" in of_an_act.json()["message"]
    made = propose(reviewer)
    pid = made.json()["proposition_id"]
    assert made.status_code == 200 and pid.startswith("prp_")
    [shown] = [
        p for p in reviewer.get(f"{URL}/propositions").json()["propositions"] if p["proposition_id"] == pid
    ]
    assert shown["status"] == "proposed" and shown["proposition"]["decision"] == CITING
    assert (
        shown["proposition"]["jurisdiction"] == "ng"
        and shown["proposition"]["proposed_by"] == "reviewer@example.org"
    )
    assert exported(reviewer).propositions == ()  # a proposal is not exported

    assert (
        decide(reviewer, "proposition", pid, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 403
    )
    advocate = signed_in(world, "advocate@example.org")
    assert "qualification" in decide(approver, "proposition", pid, "approved", 1).json()["message"]
    assert (
        decide(approver, "proposition", pid, "approved", 0, approver_qualification=ADVOCATE).status_code
        == 409
    )
    assert decide(approver, "proposition", "prp_x", "approved", 1).status_code == 422
    assert (
        decide(approver, "proposition", pid, "withdrawn", 1, comment="No.").status_code == 409
    )  # not approved yet
    assert (
        decide(approver, "proposition", pid, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 200
    )
    assert decide(advocate, "proposition", pid, "rejected", 2).status_code == 409  # decided already
    [one] = [p for p in exported(reviewer).propositions if p.id == pid]
    assert (one.revision, one.review_state, one.proposed_by, one.approved_by) == (
        1,
        "approved",
        "Rev",
        "App",
    )
    assert one.approver_qualification == ADVOCATE and one.decision == CITING and one.statement
    # Withdrawn, with a reason: a second revision of the same proposition.
    assert "Say why" in decide(advocate, "proposition", pid, "withdrawn", 2).json()["message"]
    assert (
        decide(advocate, "proposition", pid, "withdrawn", 2, comment="The passage is obiter.").status_code
        == 200
    )
    assert [(p.revision, p.review_state) for p in exported(reviewer).propositions if p.id == pid] == [
        (1, "approved"), (2, "withdrawn")]  # fmt: skip


def test_nobody_decides_their_own_proposal_and_an_agent_records_none(world, books):
    books(register())
    advocate = signed_in(world, "advocate@example.org")  # holds both roles
    pid = propose(advocate).json()["proposition_id"]
    for status in ("approved", "rejected"):
        own = decide(advocate, "proposition", pid, status, 1, approver_qualification=ADVOCATE)
        assert own.status_code == 409 and "Another account" in own.json()["message"]
    assert (
        decide(signed_in(world, "approver@example.org"), "proposition", pid, "rejected", 1).status_code == 200
    )
    assert exported(advocate).propositions == ()
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    assert propose(agent).status_code == 403 and assess(agent, pid).status_code == 403


def test_an_assessment_rests_on_reviewed_register_entries_as_they_are(world, books):
    data = books(register())
    pid, reviewer, approver = approved(world)
    advocate = signed_in(world, "advocate@example.org")
    shown = reviewer.get("/api/court-registers/xx").json()["register"]
    assert {"id": "high", "name": "High Court"} in shown["courts"] or [
        c for c in shown["courts"] if c["id"] == "high"
    ]
    assert {e["id"] for e in shown["entries"]} >= {"precedent", "apex-on-high"}
    for values, why in (
        ({"forum": "nowhere"}, "not a court"),
        ({"forum_jurisdiction": "zz"}, "No court register"),
        ({"rests_on": []}, "rests on"),
        ({"rests_on": ["no-such-entry"]}, "rests on"),
        ({"matter": "no-such-matter"}, "not a matter"),
        ({"valid_until": "2024-01-01"}, "ends after"),
        ({"outcome": "always"}, "outcome"),
    ):
        refused = assess(reviewer, pid, **values)
        assert refused.status_code == 422 and why in refused.json()["message"], (values, refused.text)
    assert (
        "approved proposition"
        in assess(reviewer, "prp_00000000-0000-4000-8000-000000000009").json()["message"]
    )
    waiting = propose(reviewer, issue="another issue").json()["proposition_id"]  # proposed, not approved
    assert "approved proposition" in assess(reviewer, waiting).json()["message"]
    # Only a holding is assessed as binding.
    said = propose(reviewer, role="obiter").json()["proposition_id"]
    assert (
        decide(approver, "proposition", said, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 200
    )
    assert "Only a holding" in assess(reviewer, said).json()["message"]
    assert assess(reviewer, said, outcome="persuasive").status_code == 200
    # An unreviewed entry carries nothing.
    bare = copy.deepcopy(data)
    next(r for r in bare["relations"] if r["id"] == "apex-on-high")["review"] = None
    books(bare)
    assert "Not reviewed" in assess(reviewer, pid).json()["message"]
    books(data)

    made = assess(reviewer, pid)
    aid = made.json()["assessment_id"]
    assert made.status_code == 200 and aid.startswith("fas_")
    [held] = [
        a for a in reviewer.get(f"{URL}/propositions").json()["assessments"] if a["assessment_id"] == aid
    ]
    book = courts.CourtRegister.model_validate(data)
    digests = {e.id: courts.digest(book, e) for e in book.entries() if e.id in ("apex-on-high", "precedent")}
    assert held["assessment"]["rests_on"] == digests and held["assessment"]["proposition_revision"] == 1
    assert (
        decide(reviewer, "assessment", aid, "approved", 1, approver_qualification=ADVOCATE).status_code == 403
    )
    # The register changed after the proposal: it is not approved as it stands.
    edited = copy.deepcopy(data)
    edited["precedent"]["note"] = "Edited after the assessment was proposed."
    books(edited)
    moved = decide(approver, "assessment", aid, "approved", 1, approver_qualification=ADVOCATE)
    assert moved.status_code == 409 and "register changed" in moved.json()["message"]
    books(data)
    assert (
        decide(approver, "assessment", aid, "approved", 1, approver_qualification=ADVOCATE).status_code == 200
    )
    file = exported(reviewer)
    [one] = [a for a in file.assessments if a.id == aid]
    assert (one.revision, one.proposition, one.proposition_revision, one.forum, one.outcome) == (
        1,
        pid,
        1,
        "high",
        "binding",
    )
    assert one.rests_on == digests and one.approved_by == "App"
    # Its proposition withdrawn: a proposed assessment of it is no longer approved.
    second = assess(reviewer, pid, forum="appeal", rests_on=["precedent"], outcome="persuasive").json()[
        "assessment_id"
    ]
    assert decide(advocate, "proposition", pid, "withdrawn", 2, comment="Wrong passage.").status_code == 200
    gone = decide(approver, "assessment", second, "approved", 1, approver_qualification=ADVOCATE)
    assert gone.status_code == 409 and "no longer approved" in gone.json()["message"]
    assert (
        decide(
            advocate, "assessment", aid, "withdrawn", 2, comment="Its proposition was withdrawn."
        ).status_code
        == 200
    )
    assert [(a.revision, a.review_state) for a in exported(reviewer).assessments if a.id == aid] == [
        (1, "approved"), (2, "withdrawn")]  # fmt: skip
