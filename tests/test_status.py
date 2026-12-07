"""A work's legal status in a record of its own, outside its text's approval (legal-status plan, Phase 1b,
2026-12-06): proposed by one account, checked unchanged by another (an approver when it says the law has
ceased); the Details keep a copy of the checked status; the status gate reads it; the data move copies only
researched statuses and touches no Details."""

import json

import pytest
from test_editorial import reading
from test_workbench import ACT, signed_in

from workbench import content, review, status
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
