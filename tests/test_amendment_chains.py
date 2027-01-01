"""Changes to a law the workbench does not hold (owner, 2027-01-01): named as cited and never by a guessed
id, with the earlier Act that put the changed words in; names joined, matched to the law once it is added,
and the match undone. All laws and words here are made up."""

import json
from datetime import UTC, date, datetime

import pytest
from test_editorial import ACT, listed, reading, world  # noqa: F401 - world is a fixture
from test_workbench import node, signed_in

from workbench import content, inclusion, law_links, repeals
from workbench.editorial import histories

TARGET = "ng-students-loans-act-2023"  # a document the test collection lists; its words here are made up
MAIN = "The Example Levies Act, Cap. 12"
LATER = "Example Levies (Amendment) Act, 2099"


def main_law(tmp_path, *texts):
    """Add the main law to the workbench: the store stays, the library is read again."""
    made = reading()
    texts = texts or (
        "1. This is the Example Levies Act.",
        "2. The levy is paid monthly.",
        "3. Officers keep a book.",
    )
    made["pages"][0]["nodes"] = [node(t) for t in texts]
    made["pages"][0]["text"] = "\n".join(texts)
    (tmp_path / f"{TARGET}.reading.json").write_text(json.dumps(made))
    return content.Library(tmp_path)


def propose(browser, rows, act=ACT, name=MAIN, **more):
    body = {
        "amending": {"citation": LATER},
        "target": {"citation": name},
        "date_from": "2026-02-06",
        "evidence": {"url": "https://example.org/levies-2099.pdf"},
        "rows": rows,
    } | more
    return browser.post(f"/api/documents/{act}/changes/batch", json=body)


PUT_IN = {"work": ACT, "locator": "sec_1", "provision": "s. 1"}
REPLACED = {"effect": "substituted", "provision": "s. 2", "asserting_provision": "s. 7", "put_in_by": PUT_IN}
ADDED = {"effect": "inserted", "provision": "s. 39A", "inserted": ["s. 39A(2a)"], "asserting_provision": "s. 11",
         "put_in_by": PUT_IN}  # fmt: skip


def people(world):  # noqa: F811
    return [signed_in(world, f"{name}@example.org") for name in ("reviewer", "approver", "second")]


def approve(browser, act=ACT):
    for item in browser.get(f"/api/documents/{act}/events").json()["events"]:
        if item["status"] == "proposed":
            body = {"event": item["event"], "status": "reviewed", "expected_revision": item["revision"]}
            done = browser.post(f"/api/documents/{act}/events", json=body | {"event_id": item["event_id"]})
            assert done.status_code == 200, done.text


def laws(browser):
    return browser.get("/api/law-links").json()["laws"]


def link(browser, key, action, expected=0, **more):
    return browser.post(
        "/api/law-links", json={"key": key, "action": action, "expected_revision": expected} | more
    )


def places(browser, law):
    found = browser.get("/api/law-links/places", params={"key": law["key"], "document": TARGET})
    assert found.status_code == 200, found.text
    return {i: {"locator": p} if p else {"not_in_text": True} for i, p in found.json()["places"].items()}


def test_a_change_names_a_law_not_held_and_is_reviewed_without_a_guessed_id(world):  # noqa: F811
    reviewer, approver, _ = people(world)
    assert "asked on that law's own text" in propose(reviewer, [REPLACED], in_this_text="no").text
    made = propose(reviewer, [REPLACED, ADDED])
    assert made.status_code == 200, made.text
    approve(approver)
    shown = listed(approver)["events"]
    assert {e["status"] for e in shown} == {"reviewed"}
    for item in shown:
        event = item["event"]
        assert event["affected_work"] is None and event["locators"] == []
        assert event["change"]["affected_citation"] == MAIN and event["change"]["put_in_by"] == PUT_IN
    # A change to another law is never exported as an event of this one.
    assert approver.get(f"/api/documents/{ACT}/events/export").json()["events"] == []


@pytest.mark.parametrize(
    "row, said",
    [
        ({**REPLACED, "provision": None}, "name the provisions it changes"),
        ({**REPLACED, "provision": None, "provisions": ["sec_2"]}, "give its section as cited"),
        ({**REPLACED, "put_in_by": {**PUT_IN, "locator": "sec_99"}}, "sec_99"),
        (
            {**REPLACED, "put_in_by": {"work": "ng-no-such-act", "locator": "sec_1"}},
            "does not hold ng-no-such-act",
        ),
        ({**REPLACED, "put_in_by": {"work": ACT}}, "its section"),
    ],
)
def test_a_change_to_a_law_not_held_that_does_not_add_up_is_refused(world, row, said):  # noqa: F811
    refused = propose(people(world)[0], [row])
    assert refused.status_code == 422 and said in refused.text


def test_two_names_are_joined_matched_confirmed_by_another_and_undone(world, tmp_path):  # noqa: F811
    reviewer, *_ = people(world)
    assert propose(reviewer, [REPLACED, ADDED]).status_code == 200
    assert propose(reviewer, [{**REPLACED, "provision": "s. 3"}], name="Levies Act, 2001").status_code == 200
    store = world[0]
    world = (store, main_law(tmp_path))
    reviewer, approver, second = people(world)
    approve(approver)
    first, other = laws(reviewer)
    assert (first["waiting"], other["waiting"]) == (2, 1)
    assert link(reviewer, other["key"], "join", target=first["key"]).status_code == 200
    (law,) = laws(reviewer)
    assert law["waiting"] == 3 and {n["name"] for n in law["names"]} == {MAIN, "Levies Act, 2001"}

    # Every change is placed by a person: a section not in the text says so.
    placed = places(reviewer, law)
    assert sum("locator" in p for p in placed.values()) == 2
    some = dict(list(placed.items())[:1])
    assert link(reviewer, law["key"], "match", document=TARGET, sections=some).status_code == 422
    assert link(reviewer, law["key"], "match", document=ACT, sections=placed).status_code == 422
    assert link(reviewer, law["key"], "match", document=TARGET, sections=placed).status_code == 200
    assert laws(reviewer)[0]["waiting"] == 3  # proposed only
    assert link(reviewer, law["key"], "match", 1, status="reviewed").status_code == 403
    assert link(approver, law["key"], "match", 1, status="reviewed").status_code == 200
    assert laws(reviewer)[0]["waiting"] == 0

    # The law lists them as its own changes, and its own text is now asked about.
    main = approver.get(f"/api/documents/{TARGET}/events").json()
    assert len(main["events"]) == 3 and {e["event"]["affected_work"] for e in main["events"]} == {
        main["work"]
    }
    item = next(e for e in main["events"] if e["event"]["locators"] == ["sec_2"])
    event = {**item["event"], "change": {**item["event"]["change"], "in_this_text": "yes"}}
    answer = {"expected_revision": item["revision"], "event": event, "event_id": item["event_id"]}
    path = f"/api/documents/{TARGET}/events"
    for browser, state in ((reviewer, "proposed"), (second, "reviewed")):
        answered = browser.post(path, json=answer | {"status": state})
        assert answered.status_code == 200, answered.text

    def counted():
        """The answers publishing would take, for the changes as they now read."""
        heads = {i: h for i, (h, *_) in histories(store.legal_event_revisions(), "event_id").items()}
        heads = law_links.apply(heads, law_links.heads(store.law_link_revisions()))
        return inclusion.reviewed(heads, store.inclusion_decisions(heads))

    assert list(counted()) == [item["event_id"]]
    refused = propose(reviewer, [REPLACED])
    assert refused.status_code == 422 and "in the workbench now" in refused.text

    # Undone: the changes keep their ids and wait again, and both steps stay in the history.
    assert link(reviewer, law["key"], "undo", 2).status_code == 403  # an approver's decision
    assert link(approver, law["key"], "undo", 2).status_code == 200
    (again,) = laws(approver)
    assert again["waiting"] == 3 and [h["action"] for h in again["history"]] == ["undo", "match", "match"]
    assert {c["event_id"] for c in again["changes"]} == {e["event_id"] for e in main["events"]}
    assert approver.get(path).json()["events"] == []
    assert counted() == {}  # answered for the wrong law: it no longer counts


def test_a_match_waits_when_a_change_was_edited_or_added_since(world, tmp_path):  # noqa: F811
    world = (world[0], main_law(tmp_path))
    reviewer, approver, _ = people(world)
    propose(reviewer, [REPLACED])
    (law,) = laws(reviewer)
    assert (
        link(reviewer, law["key"], "match", document=TARGET, sections=places(reviewer, law)).status_code
        == 200
    )
    propose(reviewer, [{**REPLACED, "provision": "s. 3"}])
    late = link(approver, law["key"], "match", 1, status="reviewed")
    assert late.status_code == 409 and "propose it again" in late.text


def test_an_agent_account_decides_no_name(world, tmp_path):  # noqa: F811
    store = world[0]
    world = (store, main_law(tmp_path))
    propose(people(world)[0], [REPLACED])
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    (law,) = laws(agent)
    assert link(agent, law["key"], "match", document=TARGET, sections=places(agent, law)).status_code == 403


def test_a_section_put_in_later_is_changed_once_its_insertion_is_recorded(world, tmp_path):  # noqa: F811
    """Case 5: the main law is held, and a later Act replaces s. 39A(2), which its text does not have."""
    world = (world[0], main_law(tmp_path))
    reviewer, *_ = people(world)
    work = reviewer.get(f"/api/documents/{TARGET}/events").json()["work"]
    row = {"effect": "substituted", "provision": "s. 39A(2)", "asserting_provision": "s. 11"}
    refused = propose(reviewer, [row], act=TARGET, target=None)
    assert refused.status_code == 422 and "no recorded change inserted it" in refused.text
    inserted = {
        "effect": "inserted",
        "inserted": ["s. 39A"],
        "insert_after": "sec_3",
        "asserting_provision": "s. 18",
    }
    assert propose(reviewer, [inserted], act=TARGET, target=None).status_code == 200
    made = propose(reviewer, [row], act=TARGET, target=None)
    assert made.status_code == 200, made.text
    # Entered from the earlier Act, a section the text has is found by its number.
    from_act = propose(reviewer, [REPLACED], target={"work": work})
    assert from_act.status_code == 200, from_act.text
    shown = {e["event_id"]: e["event"] for e in listed(reviewer)["events"]}
    assert shown[from_act.json()["added"][0]]["locators"] == ["sec_2"]


def test_sections_are_compared_as_cited():
    assert law_links.cited("Section 39A (2)") == law_links.cited("s. 39A(2)") == "39a(2)"
    assert law_links.covers("s. 39A", "s. 39A(2)") and not law_links.covers("s. 39A", "s. 39AB")
    assert law_links.base("The Example Levies Act, Cap. 12") == law_links.base("Example Levies Act, 1991")


def status(browser, act, **values):
    body = {"status": "proposed", "expected_revision": 0, "legal_status": "in_force", "as_of": "2026-06-01"}
    return browser.post(f"/api/documents/{act}/status", json=body | values)


def test_no_later_law_changes_it_is_refused_on_both_laws_of_a_recorded_change(world):  # noqa: F811
    reviewer, *_ = people(world)
    propose(reviewer, [REPLACED])
    refused = status(reviewer, ACT, no_changes_found_as_of="2026-06-01")
    assert refused.status_code == 422 and "No later law changes it" in refused.text
    further = status(reviewer, ACT, no_changes_found_as_of="2026-06-01", further_changes=True)
    assert further.status_code == 200, further.text


def test_a_law_whose_every_section_is_repealed_is_not_yet_checked_until_checked_again(world, tmp_path):  # noqa: F811
    store = world[0]
    world = (store, library := main_law(tmp_path))
    reviewer, approver, _ = people(world)
    work = reviewer.get(f"/api/documents/{TARGET}/events").json()["work"]
    assert status(reviewer, TARGET).status_code == 200
    assert status(approver, TARGET, status="checked", expected_revision=1).status_code == 200

    def unsettled():
        return repeals.works_unsettled(store, library, store.latest_statuses([work]), {work})

    gone = [
        {"effect": "repealed", "provisions": [f"sec_{n}"], "asserting_provision": "s. 9"} for n in (1, 2, 3)
    ]
    propose(reviewer, gone[:2], act=TARGET, target=None)
    approve(approver, TARGET)
    seen = reviewer.get(f"/api/documents/{TARGET}/status").json()
    assert (seen["changes"]["repealed"], seen["changes"]["sections"]) == (2, 3) and not unsettled()
    propose(reviewer, gone[2:], act=TARGET, target=None)
    assert not unsettled()  # proposed only
    approve(approver, TARGET)
    assert unsettled() == {work}
    seen = reviewer.get(f"/api/documents/{TARGET}/status").json()
    assert seen["changes"]["unsettled"] and seen["checked"]["legal_status"] == "in_force"  # kept
    assert status(reviewer, TARGET, legal_status="repealed", expected_revision=2).status_code == 200
    assert (
        status(approver, TARGET, legal_status="repealed", status="checked", expected_revision=3).status_code
        == 200
    )
    assert not unsettled()


def test_a_repeal_that_has_not_started_counts_for_nothing():
    event = {"affected_work": "w", "scope": "whole", "locators": [], "date_from": "2099-01-01",
             "change": {"effect": "repealed"}}  # fmt: skip
    head = {"status": "reviewed", "event": event, "created_at": datetime(2026, 1, 1, tzinfo=UTC)}
    assert repeals.repeals([head], "w", date(2027, 1, 1)) == (False, set(), None)
    assert repeals.repeals([head], "w", date(2099, 1, 2))[0]


def test_a_document_of_the_same_name_is_suggested_and_never_matched_by_it(world, tmp_path):  # noqa: F811
    world = (world[0], main_law(tmp_path))
    reviewer, *_ = people(world)
    propose(reviewer, [REPLACED], name="Students Loans (Access to Higher Education) Act, Cap. 9")
    (law,) = laws(reviewer)
    assert [d["id"] for d in law["same_named"]] == [TARGET]
    assert law["live"] is None and law["waiting"] == 1


def test_a_coverage_statement_lists_the_laws_own_changes_and_those_matched_to_it(world, tmp_path):  # noqa: F811
    from workbench.dated import reviewed_events

    reviewer, approver, _ = people(world)
    made = propose(reviewer, [REPLACED]).json()["added"]
    approve(approver)
    store, _ = world
    assert reviewed_events(store, ACT) == []  # recorded here, and made to another law
    head = store.legal_event_revisions(ACT)[-1]
    sections = {made[0]: {"digest": inclusion.legal_digest(head["event"]), "locators": ["sec_2"]}}
    key = law_links.missing_key(head["event"])
    store.save_law_link(key, 0, "approver@example.org", action="match", status="reviewed", target=TARGET,
                        act_id=TARGET, sections=sections, comment="")  # fmt: skip
    assert reviewed_events(store, TARGET) == made and reviewed_events(store, ACT) == []
