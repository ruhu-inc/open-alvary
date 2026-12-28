"""Conclusions that no longer stand as approved (GRF-11): each is listed with what moved, whoever told us or
not; it is given to a person with a day; its attempts are kept; and it leaves only when reviewed again."""

import copy
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import insert
from test_citations import CITING
from test_courts import register
from test_workbench_citations import signed_in
from test_workbench_citations import world as world  # noqa: F401
from test_workbench_identity import OBI, RECORDS, found, library_of, people, propose
from test_workbench_identity import world as entries  # noqa: F401
from test_workbench_precedent import approved, assess, decide
from test_workbench_precedent import books as books  # noqa: F401
from test_workbench_precedent import propose as propose_proposition

from workbench import lapsed
from workbench.store import Store, publication_run

TOMORROW = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


def waiting(browser):
    answer = browser.get("/api/lapsed")
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


def act(browser, item, action, **more):
    body = {"action": action, "steps": item["steps"], **more}
    return browser.post(f"/api/lapsed/{item['dependency']}", json=body)


@pytest.fixture
def moved(world, books):
    """An approved assessment whose court register entry was then corrected."""
    data = books(register())
    pid, reviewer, approver = approved(world)
    made = assess(reviewer, pid)
    assert made.status_code == 200, made.text
    aid = made.json()["assessment_id"]
    done = decide(approver, "assessment", aid, "approved", 1, approver_qualification="Advocate of Xland")
    assert done.status_code == 200, done.text
    assert waiting(reviewer) == []
    changed = copy.deepcopy(data)
    for entry in changed["relations"]:
        if entry["id"] == "apex-on-high":
            entry["valid_until"] = "2030-01-01"
    books(changed)
    return data, pid, aid, reviewer, approver


def test_what_moved_is_listed_without_anyone_being_told_and_goes_when_it_is_put_right(world, books, moved):
    data, _, aid, reviewer, _ = moved
    for _ in range(2):  # read as often as you like: one item, one name
        [item] = waiting(reviewer)
    assert (item["item"], item["kind"], item["document"]) == (aid, "propositions", CITING)
    assert "court register" in item["why"] and item["reviewer"] is None and not item["overdue"]
    books(data)
    assert waiting(reviewer) == []


def test_it_is_given_to_a_person_with_a_day_and_each_attempt_is_kept(world, moved):
    _, _, aid, reviewer, approver = moved
    [item] = waiting(reviewer)
    for wrong, why in (
        ({"reviewer": "nobody@example.org", "due": TOMORROW}, "person who reviews"),
        ({"reviewer": "approver@example.org", "due": "soon"}, "the day"),
        ({"reviewer": "approver@example.org", "due": "2020-01-01"}, "passed"),
    ):
        refused = act(reviewer, item, "assigned", **wrong)
        assert refused.status_code == 422 and why in refused.json()["message"], refused.text
    given = act(reviewer, item, "assigned", reviewer="approver@example.org", due=TOMORROW)
    assert given.status_code == 200, given.text
    late = act(approver, item, "tried", note="From a list read before that.")
    assert late.status_code == 409
    [item] = waiting(approver)
    assert (item["reviewer"], item["due"]) == ("approver@example.org", TOMORROW)
    assert act(approver, item, "tried", note=" ").status_code == 422
    assert act(approver, item, "tried", note="The Act is not online.").status_code == 200
    [item] = waiting(reviewer)
    assert item["tried"]["note"] == "The Act is not online." and item["reviewer"] == "approver@example.org"
    # It cannot be waved through: only another review settles a conclusion.
    refused = act(approver, item, "settled", note="Looks fine.")
    assert refused.status_code == 422 and "reviewing it again" in refused.json()["message"]
    store, library = world
    after = lapsed.listed(store, library, lambda _: {}, date.fromisoformat(TOMORROW) + timedelta(days=1))
    assert next(i for i in after["items"] if i["item"] == aid)["overdue"]


def test_reviewed_again_it_leaves_the_list_and_what_was_done_is_kept(moved):
    _, _, aid, reviewer, approver = moved
    [item] = waiting(reviewer)
    act(reviewer, item, "assigned", reviewer="approver@example.org", due=TOMORROW)
    assert (
        decide(approver, "assessment", aid, "withdrawn", 2, comment="The register moved.").status_code == 200
    )
    answer = approver.get("/api/lapsed").json()
    assert answer["items"] == []
    [settled] = answer["settled"]
    assert settled["what"]["item"] == aid and not settled["by_hand"]
    assert act(approver, item, "tried", note="Too late").status_code == 404


def test_a_proposition_withdrawn_brings_back_what_rested_on_it(moved, books):
    data, pid, aid, reviewer, approver = moved
    books(data)
    decide(approver, "proposition", pid, "withdrawn", 2, comment="Misread.")
    [item] = waiting(reviewer)
    assert item["item"] == aid and "no longer approved" in item["why"]
    # One proposed since is not on the list: it was never approved.
    assert propose_proposition(reviewer).status_code == 200
    assert len(waiting(reviewer)) == 1


def test_two_entries_compared_come_back_when_either_changes(entries, tmp_path, monkeypatch):  # noqa: F811
    store, _ = entries
    p = people(entries)
    found(p, OBI, "same")
    assert waiting(p["reviewer"]) == []

    def held(suit_no):
        changed = {**RECORDS, OBI[1]: {**RECORDS[OBI[1]], "suit_no": suit_no}}
        return people((store, library_of(tmp_path, monkeypatch, changed)))

    p = held("SC/2/2019")
    [item] = waiting(p["reviewer"])
    assert item["kind"] == "identity" and item["pair"] == ["record", *OBI]
    assert propose(p["reviewer"], OBI, "distinct").status_code == 200
    assert waiting(p["reviewer"]) == []  # a new finding on them as they are is waiting for its approver
    p = held("SC/3/2019")
    assert len(waiting(p["reviewer"])) == 1  # and that one was overtaken too
    without = {k: v for k, v in RECORDS.items() if k != OBI[1]}
    p = people((store, library_of(tmp_path, monkeypatch, without)))
    assert "no longer held" in waiting(p["reviewer"])[0]["why"]


def run(store, links):
    now = datetime.now(UTC)
    with store.engine.begin() as db:
        db.execute(insert(publication_run).values(
            requested_at=now, trigger="schedule", status="succeeded", finished_at=now,
            summary={"legal_changes": {"links_to_recheck": links}}))  # fmt: skip


def test_a_link_left_without_a_change_waits_until_an_approver_says_it_holds(entries, monkeypatch):  # noqa: F811
    store, _ = entries
    link = {"link": "link-made-up", "source": OBI[0], "target": "ng-made-up-act", "reason": "none left"}
    run(store, [link])
    run(store, [])  # the run after says nothing of it: it was told once
    p = people(entries)
    [item] = waiting(p["reviewer"])
    assert item["kind"] == "links" and item["title"] == "Obi v State"
    for who in ("reviewer", "agent"):
        assert act(p[who], item, "settled", note="Read again").status_code == 403
    assert act(p["approver"], item, "settled", note="").status_code == 422
    assert act(p["approver"], item, "settled", note="Section 4 of the Act says so.").status_code == 200
    answer = p["approver"].get("/api/lapsed").json()
    assert answer["items"] == [] and answer["settled"][0]["by_hand"]
    run(store, [link])  # lost once more, later: a new question
    [again] = waiting(p["reviewer"])
    assert again["dependency"] != item["dependency"]
    event = {"event_id": "evt", "revision": 1, "created_at": datetime.now(UTC), "event": {
        "asserting_work": OBI[0], "affected_work": "ng-made-up-act"}}  # fmt: skip
    for status, still in (("proposed", 1), ("reviewed", 0)):
        monkeypatch.setattr(Store, "legal_event_revisions", lambda *_, s=status: [{**event, "status": s}])
        assert len(waiting(p["reviewer"])) == still  # until a reviewed change stands behind it again


def test_an_agent_is_never_given_one(moved, world):
    _, _, _, reviewer, _ = moved
    world[0].add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    [item] = waiting(reviewer)
    refused = act(reviewer, item, "assigned", reviewer="agent@example.org", due=TOMORROW)
    assert refused.status_code == 422
    assert "agent@example.org" not in {r["email"] for r in reviewer.get("/api/lapsed").json()["reviewers"]}
    assert signed_in(world, "agent@example.org").get("/api/lapsed").status_code == 200
