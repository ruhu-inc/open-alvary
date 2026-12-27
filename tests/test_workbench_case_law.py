"""Legal reviews as work (EDT-07, items 4 and 5): what is proposed and what no longer stands as it was
approved are in the work queue with why, and the counts say how far the review has come without ever
giving a share of a court."""

import copy

from test_citations import CITED, CITING
from test_courts import register
from test_workbench_citations import proposed as proposed  # noqa: F401
from test_workbench_citations import signed_in
from test_workbench_citations import world as world  # noqa: F401
from test_workbench_findings import cited
from test_workbench_findings import decide as decide_finding
from test_workbench_findings import propose as propose_finding
from test_workbench_precedent import ADVOCATE, URL, approved, assess, decide, propose
from test_workbench_precedent import books as books

from workbench import case_law, content, queue


def waiting(browser, *kinds):
    found = browser.get("/api/queue").json()
    legal = [t for t in found["tasks"] if t["kind"] in (kinds or queue.LEGAL)]
    assert found["counts"] == {k: sum(t["kind"] == k for t in found["tasks"]) for k in queue.KINDS}
    return [(t["kind"], t["step"], t["count"], t["why"]) for t in legal]


def test_what_is_proposed_waits_in_the_queue_until_it_is_decided(world, proposed, books):  # noqa: F811
    books(register())
    ids = cited(world, proposed)
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    assert waiting(reviewer) == []
    pid = propose(reviewer).json()["proposition_id"]
    propose(reviewer, issue="another issue")
    fid = propose_finding(reviewer, ids[CITED]).json()["finding_id"]
    assert waiting(reviewer) == [("propositions", "review", 2, []), ("findings", "review", 1, [])]
    [task] = [t for t in reviewer.get("/api/queue?kind=findings").json()["tasks"]]
    assert (task["id"], task["priority"], task["count"]) == (CITING, "proposal", 1) and task["since"]
    decide(approver, "proposition", pid, "approved", 1, approver_qualification=ADVOCATE)
    decide_finding(approver, fid, "rejected", 1)
    assert waiting(reviewer) == [("propositions", "review", 1, [])]


def test_what_a_change_overtook_is_to_be_looked_at_again_with_why(world, proposed, books):  # noqa: F811
    data = books(register())
    ids = cited(world, proposed)
    pid, reviewer, approver = approved(world)
    aid = assess(reviewer, pid).json()["assessment_id"]
    decide(approver, "assessment", aid, "approved", 1, approver_qualification=ADVOCATE)
    # A finding on another judgment's proposition, which this workbench does not hold, stands.
    fid = propose_finding(reviewer, ids[CITED]).json()["finding_id"]
    decide_finding(approver, fid, "approved", 1, approver_qualification=ADVOCATE)
    assert waiting(reviewer) == [] and reviewer.get(f"{URL}/findings").json()["again"] == {}

    # The register changed.
    edited = copy.deepcopy(data)
    edited["precedent"]["note"] = "Changed after approval."
    books(edited)
    assert waiting(reviewer) == [("propositions", "again", 1, [case_law.REGISTER])]
    assert reviewer.get(f"{URL}/propositions").json()["again"] == {aid: case_law.REGISTER}
    books(data)
    assert waiting(reviewer) == []

    # The proposition withdrawn: its assessment rests on nothing.
    decide(approver, "proposition", pid, "withdrawn", 2, comment="Misread.")
    assert waiting(reviewer) == [("propositions", "again", 1, [case_law.PROPOSITION])]
    decide(approver, "assessment", aid, "withdrawn", 2, comment="Its proposition is gone.")
    assert waiting(reviewer) == []

    # The citation withdrawn.
    gone = {"citation_id": ids[CITED], "expected_revision": 2, "status": "withdrawn"}
    assert approver.post(f"{URL}/citations", json=gone).status_code == 200
    assert waiting(reviewer) == [("findings", "again", 1, [case_law.CITATION])]
    assert reviewer.get(f"{URL}/findings").json()["again"] == {fid: case_law.CITATION}


def test_a_passage_corrected_after_approval_is_to_be_looked_at_again(world, proposed, books):  # noqa: F811
    books(register())
    ids = cited(world, proposed)
    pid, reviewer, approver = approved(world)
    fid = propose_finding(reviewer, ids[CITED]).json()["finding_id"]
    decide_finding(approver, fid, "approved", 1, approver_qualification=ADVOCATE)
    read = content.units_from(world[1].reading(CITING)["pages"][0])
    units = [
        u | {"text": u["text"].replace("That decision is overruled", "That decision is not overruled")}
        for u in read
    ]
    assert units != read
    saved = reviewer.post(f"{URL}/pages/1", json={"expected_revision": 0, "status": "edited", "units": units,
                                                  "resolutions": {}, "note": ""})  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert waiting(reviewer) == [
        ("propositions", "again", 1, [case_law.TEXT]), ("findings", "again", 1, [case_law.TEXT])
    ]  # fmt: skip
    assert reviewer.get(f"{URL}/propositions").json()["again"][pid] == case_law.TEXT


def test_the_counts_are_by_country_and_language_and_never_a_share_of_a_court(world, proposed, books):  # noqa: F811
    books(register())
    reviewer = signed_in(world, "reviewer@example.org")
    [line] = reviewer.get("/api/case-law/progress").json()["lines"]
    held = line["held"]
    assert held >= 1 and line == {
        "jurisdiction": "ng", "language": "", "held": held, "readable": held, "cited": 0, "waiting": 0,
        "citations": 0, "assessed": 0, "contested": 0, "again": 0,
    }  # fmt: skip
    ids = cited(world, proposed)
    [line] = reviewer.get("/api/case-law/progress").json()["lines"]
    assert (line["cited"], line["waiting"], line["citations"], line["assessed"]) == (1, 0, 1, 0)
    approver = signed_in(world, "approver@example.org")
    fid = propose_finding(reviewer, ids[CITED]).json()["finding_id"]
    assert (
        reviewer.get("/api/case-law/progress").json()["lines"][0]["assessed"] == 0
    )  # proposed is not assessed
    decide_finding(approver, fid, "approved", 1, approver_qualification=ADVOCATE)
    [line] = reviewer.get("/api/case-law/progress").json()["lines"]
    assert (line["assessed"], line["contested"], line["again"]) == (1, 0, 0)
    decide_finding(approver, fid, "contested", 2, comment="Another reader disagrees.")
    [line] = reviewer.get("/api/case-law/progress").json()["lines"]
    assert (line["assessed"], line["contested"], line["again"]) == (0, 1, 0)
    # Nothing in the answer says a share, or a number expected.
    assert not {"expected", "share", "percent"} & set(line)
