"""A work's legal status in a record of its own, outside its text's approval (legal-status plan, Phase 1b,
2026-12-06): proposed by one account, checked unchanged by another (an approver when it says the law has
ceased); the Details keep a copy of the checked status; the status gate reads it; the data move copies only
researched statuses and touches no Details."""

import json

import pytest
from test_editorial import reading
from test_workbench import ACT, signed_in

from workbench import claims, content, review, status
from workbench.store import Store, connect


@pytest.fixture
def world(tmp_path):
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    return store, content.Library(tmp_path)


def save(browser, state, expected, **values):
    return browser.post(
        f"/api/documents/{ACT}/status", json={"status": state, "expected_revision": expected, **values}
    )


IN_FORCE = {
    "legal_status": "in_force",
    "as_of": "2026-12-06",
    "note": "In force. No repealing law was found.",
}


def test_a_status_is_proposed_by_one_account_and_checked_unchanged_by_another(world):
    agent = signed_in(world, "agent@example.org")  # status research is the agents'
    assert save(agent, "proposed", 0, **IN_FORCE).status_code == 200
    reviewer = signed_in(world, "reviewer@example.org")
    assert save(agent, "checked", 1, **IN_FORCE).status_code == 403  # not its own proposal
    changed = save(reviewer, "checked", 1, **{**IN_FORCE, "note": "Something else"})
    assert changed.status_code == 409 and "exactly as proposed" in changed.json()["message"]
    assert save(reviewer, "checked", 1, **IN_FORCE).status_code == 200
    shown = reviewer.get(f"/api/documents/{ACT}/status").json()
    assert (
        shown["checked"]["legal_status"] == "in_force"
        and shown["checked"]["author"] == "reviewer@example.org"
    )
    assert [r["status"] for r in shown["history"]] == ["checked", "proposed"]


def test_a_check_needs_its_day_and_a_ceased_law_an_approver(world):
    agent, reviewer = signed_in(world, "agent@example.org"), signed_in(world, "reviewer@example.org")
    save(agent, "proposed", 0, legal_status="in_force")
    undated = save(reviewer, "checked", 1, legal_status="in_force")
    assert undated.status_code == 422 and "day it was checked" in undated.json()["message"]
    repealed = {"legal_status": "repealed", "as_of": "2026-12-06", "note": "Repealed by s. 9 of X Act."}
    save(agent, "proposed", 1, **repealed)
    assert save(reviewer, "checked", 2, **repealed).status_code == 403  # an approver checks a repeal
    approver = signed_in(world, "approver@example.org")
    assert save(approver, "checked", 2, **repealed).status_code == 200
    assert save(agent, "proposed", 3, legal_status="nonsense").status_code == 422
    assert save(agent, "proposed", 3, evidence_url="not a url").status_code == 422


def test_the_details_keep_a_copy_of_the_checked_status_and_a_status_save_leaves_them_alone(world):
    store, _ = world
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    assert status.details_copy(store, ACT) is None  # no checked status: the form's own is kept
    save(reviewer, "proposed", 0, **IN_FORCE)
    save(approver, "checked", 1, **IN_FORCE)
    assert status.details_copy(store, ACT) == {
        "status.legal": "in_force", "status.as_of": "2026-12-06", "status.note": IN_FORCE["note"],
    }  # fmt: skip
    before = store.latest_details(ACT)
    save(reviewer, "proposed", 2, **{**IN_FORCE, "as_of": "2026-12-07"})
    assert store.latest_details(ACT) == before  # a status save writes no Details revision


def test_the_status_gate_reads_the_status_record(world):
    confirmed = {
        "status": "confirmed",
        "details": {"identity.family": "legislation", "status.legal": "unknown"},
    }
    act = {"id": ACT, "type": "act"}
    assert review.research_pending(confirmed, act, None)  # no record: the Details decide, as before
    proposed = {"status": "proposed", "legal_status": "in_force", "note": None}
    assert not review.research_pending(confirmed, act, proposed)  # research done, even before its check
    blank = {"status": "proposed", "legal_status": "unknown", "note": None}
    assert review.research_pending(confirmed, act, blank)
    rejected = {"status": "rejected", "legal_status": "in_force", "note": None}
    assert review.research_pending(confirmed, act, rejected)  # a rejected one says nothing: the Details do
    draft = {**confirmed, "status": "draft"}
    assert not review.research_pending(draft, act, blank)  # only confirmed Details wait for research


def test_the_data_move_copies_only_researched_statuses_and_no_details(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))

    def details(work, legal, note=None, state="confirmed"):
        values = {"identity.family": "legislation", "status.legal": legal}
        if note:
            values["status.note"] = note
        store.save_details(work, 0, "rev@example.org", details=values, absent={}, status=state, comment="")

    details("ng-a", "in_force", "In force.")
    details("ng-b", "unknown")  # not researched: left for research
    details("ng-c", "unknown", "Nothing found at nass.gov.ng.")  # a note says something
    details("ng-d", "repealed", state="draft")  # not confirmed
    details("ng-e", "decided")  # a judgment's default: left
    listed = status.move_from_details(store)
    assert listed["moved"] == {"in_force": 1, "unknown": 1} and listed["not_researched"] == 1
    assert listed["not_confirmed"] == 1 and listed["judgments_left"] == 1
    assert store.latest_statuses(["ng-a"]) == {}  # nothing written
    before = {w: store.latest_details(w) for w in ("ng-a", "ng-b", "ng-c")}
    status.move_from_details(store, apply=True)
    found = store.latest_statuses(["ng-a", "ng-b", "ng-c"])
    assert found["ng-a"]["checked"]["legal_status"] == "in_force" and "ng-b" not in found
    assert found["ng-a"]["checked"]["author"] == status.MOVED_BY
    assert {w: store.latest_details(w) for w in before} == before  # no Details touched
    assert status.move_from_details(store)["already"] == 2  # run again: nothing moves twice


# --- Phase 2A: what publishing makes of the status ------------------------------------------------------


def test_publishing_takes_the_checked_status_and_keeps_five_values_for_legal_status():
    from datetime import date
    from types import SimpleNamespace

    from operations.publish import published_status

    details = SimpleNamespace(
        status=SimpleNamespace(legal="in_force", as_of=date(2026, 1, 5), note="Old note.")
    )
    checked = {"legal_status": "partly_in_force", "as_of": "2026-12-06", "note": "Part II not commenced.",
               "evidence_url": "https://nass.gov.ng/x"}  # fmt: skip
    out = published_status(details, checked, withheld=False)
    assert out == {"legal_status": "current", "legal_status_detail": "partly_in_force", "status_as_of": "2026-12-06",
                   "status_note": "Part II not commenced.", "status_evidence": "https://nass.gov.ng/x"}  # fmt: skip
    # No checked status: the approved Details' copy, as before; a withheld-name case never shows its note.
    assert published_status(details, None, withheld=True) == {
        "legal_status": "current", "legal_status_detail": "in_force", "status_as_of": date(2026, 1, 5),
    }  # fmt: skip
    struck = published_status(details, {**checked, "legal_status": "struck_down"}, withheld=False)
    assert struck["legal_status"] == "historical"  # no longer law: never "unknown"
    blank = published_status(
        SimpleNamespace(status=SimpleNamespace(legal="unknown", as_of=None, note=None)), None, False
    )
    assert blank == {"legal_status": "unknown"}


def test_a_law_partly_in_force_is_never_answered_in_force_for_its_whole_text():
    from datetime import date
    from types import SimpleNamespace

    from retrieval.legal_time import record_currentness

    version = SimpleNamespace(effective_from=None, effective_until=None)
    today = date(2026, 12, 6)
    assert record_currentness("partly_in_force", version, None, today).state == "partly_in_force"
    assert record_currentness("suspended", version, None, today).state == "not_in_force"
    assert record_currentness("current", version, None, today).state == "in_force"


def test_publishing_goes_on_with_the_details_copy_when_statuses_cannot_be_read(capsys):
    from operations.publish import from_workbench

    class Library:
        def documents(self):
            return []

    class Store:
        def latest_statuses(self, works):
            raise PermissionError("permission denied for table work_status_revision")

    assert from_workbench(None, Library(), Store(), "ng") == ([], set())
    assert "Legal statuses not read" in capsys.readouterr().out


def test_the_preview_shows_the_checked_status_without_touching_what_an_approval_binds(world):
    """Status-and-changes plan, part 2: the workbench preview shows the status publishing takes, while the
    Details (and so any approval's details hash) keep their own copy."""
    store, _ = world
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    before = store.latest_details(ACT)
    save(reviewer, "proposed", 0, **IN_FORCE)
    save(approver, "checked", 1, **IN_FORCE)
    preview = reviewer.get(f"/api/documents/{ACT}/public-preview").json()
    assert preview["view"]["values"]["status.legal"] == "in_force"
    assert preview["view"]["values"]["status.note"] == IN_FORCE["note"]
    assert store.latest_details(ACT) == before  # nothing written to the Details


# --- Review → Approval (owner, 2026-12-10): the approver confirms the status in its approval pass ---------


def approver_only(world, email="approve-agent@example.org"):
    """An approver-only account, as an approval tool's (``--roles approver``; an agent account holds only the
    reviewer role)."""
    store, _ = world
    store.add_operator(email, "Approve agent", {"approver"})
    return signed_in(world, email)


def test_an_approver_only_account_confirms_in_force_and_ceased_proposals_and_rejects_one(world, monkeypatch):
    """An approver-only account confirms another account's proposals, a repeal and a supersession included, and
    rejects one, on a work nobody holds (the proposals' claim since released): no claim is taken, and each
    save is logged."""
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    store, _ = world
    approver = approver_only(world)
    work = approver.get(f"/api/documents/{ACT}/status").json()["work"]

    def propose(expected, values):
        store.save_status(work, expected, "agent@example.org", act_id=ACT, status="proposed", comment="",
                          **status.status_values(values))  # fmt: skip

    propose(0, IN_FORCE)
    done = save(approver, "checked", 1, **IN_FORCE)
    assert done.status_code == 200, done.text
    for n, legal in enumerate(("repealed", "superseded")):
        values = {"legal_status": legal, "as_of": "2026-12-10", "note": f"{legal.title()} by s. 9 of X Act."}
        propose(2 + 2 * n, values)
        assert save(approver, "checked", 3 + 2 * n, **values).status_code == 200, legal
    propose(6, IN_FORCE)
    assert save(approver, "rejected", 7).status_code == 200
    shown = approver.get(f"/api/documents/{ACT}/status").json()
    assert shown["latest"]["status"] == "rejected" and shown["checked"]["legal_status"] == "superseded"
    assert shown["checked"]["author"] == "approve-agent@example.org"
    without = [e for e in store.events() if e["action"] == "saved_without_claim"]
    assert len(without) == 4 and {e["actor"] for e in without} == {"approve-agent@example.org"}
    assert claims.list_claims(store) == []  # the work stays free for whoever claims it next


def test_an_approver_only_account_never_proposes_nor_confirms_its_own_proposal(world):
    store, _ = world
    approver = approver_only(world)
    refused = save(approver, "proposed", 0, **IN_FORCE)
    assert refused.status_code == 403 and "reviewer role" in refused.json()["message"]
    work = approver.get(f"/api/documents/{ACT}/status").json()["work"]
    # A proposal in its own name (an account whose roles changed since): never checked by it.
    store.save_status(work, 0, "approve-agent@example.org", act_id=ACT, status="proposed", comment="",
                      **status.status_values(IN_FORCE))  # fmt: skip
    own = save(approver, "checked", 1, **IN_FORCE)
    assert own.status_code == 403 and "other than the one that proposed" in own.json()["message"]


def test_a_reviewer_only_agent_still_needs_its_claim_and_a_reviewer_still_checks(world, monkeypatch):
    """Unchanged: a reviewer-only agent proposes only under the work's claim; a reviewer may still check a
    proposal that does not say the law has ceased; approver checks pass a claim another account holds."""
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    store, _ = world
    agent = signed_in(world, "agent@example.org")
    assert save(agent, "proposed", 0, **IN_FORCE).status_code == 409  # no claim
    work = agent.get(f"/api/documents/{ACT}/status").json()["work"]
    claim = agent.post(f"/api/claims/{work}", json={"task": "status", "label": "status-1"})
    assert claim.status_code == 200, claim.text
    agent.headers["X-Claim-Token"] = claim.json()["token"]
    assert save(agent, "proposed", 0, **IN_FORCE).status_code == 200
    approver = approver_only(world)
    assert save(approver, "checked", 1, **IN_FORCE).status_code == 200  # over the agent's claim, logged
    assert any(e["action"] == "saved_over_claim" for e in store.events())


def test_an_approval_tool_s_account_is_approver_only_and_never_an_agent(world):
    """Owner, 2026-12-10, (a): the approve-… accounts stay plain approver-only accounts (12-hour sessions);
    an agent account holds only the reviewer role."""
    store, _ = world
    with pytest.raises(ValueError, match="only the reviewer role"):
        store.add_operator("approve-agent@example.org", "Approve agent", {"approver"}, agent=True)


def test_not_yet_checked_is_proposed_only_with_what_was_searched(world):
    """W17: "not yet checked" with nothing said gives the other account nothing to check."""
    agent = signed_in(world, "agent@example.org")
    empty = save(agent, "proposed", 0, legal_status="unknown")
    assert empty.status_code == 422 and "what was searched" in empty.json()["message"]
    said = save(
        agent, "proposed", 0, legal_status="unknown", note="Searched the official site: nothing found."
    )
    assert said.status_code == 200


def test_events_that_supersede_one_another_in_a_circle_are_refused():
    """KF-GP-06: a circle would leave no current statement, so none can be recorded."""
    from types import SimpleNamespace

    from operations.events import Refused, superseding_order

    circle = [SimpleNamespace(id="a", supersedes="b"), SimpleNamespace(id="b", supersedes="a")]
    with pytest.raises(Refused, match="circle"):
        superseding_order(circle)
