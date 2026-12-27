"""S4 (M9a, EDT-06, EDT-T6): precedent in a named forum, in an invented fixture.

Three facts are answered apart: what was decided (a reviewed proposition), how the deciding court bears
on the forum (the register), and whether this proposition carries that authority there (its own
assessment). Each stops on its own when its evidence stops, and none is inferred from another.
"""

import copy
from datetime import date

import pytest
from pydantic import ValidationError
from test_citations import CITED, CITING, case_law
from test_courts import COMMUNITY, REGIONAL, register, reviewed
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import store as store  # noqa: F401

from api import courts
from api.catalogue import LegacyCatalogue
from api.repositories import LegacyRepository
from operations import precedent
from operations.dated_reviews import Refused
from operations.precedent import PrecedentFile, stage

pytestmark = pytest.mark.postgres
ADVOCATE = "Advocate of the High Court of Xland"
PEOPLE = {"proposed_by": "Test Reviewer", "approved_by": "Test Advocate", "approver_qualification": ADVOCATE}
TODAY = date(2026, 6, 1)


def pid(n):
    return f"prp_00000000-0000-4000-8000-{n:012d}"


def aid(n):
    return f"fas_00000000-0000-4000-8000-{n:012d}"


def proposition(n=1, **values):
    return {
        "id": pid(n), "revision": 1, "decision": CITING, "jurisdiction": "xx", "court": "apex",
        "decided_on": "2024-03-01", "opinion": "majority", "locator": "para_3",
        "quote": "That decision is overruled.", "language": "en", "role": "holding",
        "issue": "whether the earlier decision stands", "statement": "Bello v. The State is overruled.",
        **PEOPLE, **values,
    }  # fmt: skip


def held(data, *entries):
    """The digests of the register entries an assessment rests on, as its reviewer saw them."""
    book = courts.CourtRegister.model_validate(data)
    return {e.id: courts.digest(book, e) for e in book.entries() if e.id in entries}


def assessment(data, n=1, entries=("apex-on-high", "precedent"), **values):
    return {
        "id": aid(n), "revision": 1, "proposition": pid(1), "proposition_revision": 1, "forum": "high",
        "forum_jurisdiction": "xx", "valid_from": "2024-03-01", "outcome": "binding",
        "reasons": "The Supreme Court's holding on this issue binds the High Court.",
        "contrary_considered": ["No later decision of the Supreme Court departs from it."],
        "rests_on": held(data, *entries), **PEOPLE, **values,
    }  # fmt: skip


def put(store, **file):
    return stage(store.engine, PrecedentFile.model_validate(file))


def ask(store, books, n=1, **asked):
    table = {code: courts.CourtRegister.model_validate(data) for code, data in books.items()}
    with store.engine.connect() as conn:
        service = LegacyCatalogue(LegacyRepository(conn))
        return precedent.answer(service, table.get, pid(n), on=asked.pop("on", TODAY), **asked)


@pytest.fixture
def xland(store):
    case_law(store)
    return register()


def test_what_was_decided_how_the_court_bears_and_whether_it_applies_are_three_answers(store, xland):
    put(store, propositions=[proposition()])
    got = ask(store, {"xx": xland}, forum="high")
    assert got["decided"]["state"] == "reviewed" and got["decided"]["role"] == "holding"
    assert got["decided"]["quote"] == "That decision is overruled." and got["decided"]["pinpoint"]
    assert got["court_relation"] == {"state": "binding", "deciding_court": "apex", "forum": "high",
                                     "matter": None, "on": "2026-06-01", "precedent_binds": True}  # fmt: skip
    # A binding court relation says nothing of this proposition here.
    assert got["applies_here"] == {"state": "unassessed"}
    put(store, assessments=[assessment(xland)])
    got = ask(store, {"xx": xland}, forum="high")
    assert got["applies_here"]["state"] == "binding" and got["applies_here"]["contrary_considered"]
    # A missing forum: only what the register says in general, and no assessment.
    general = ask(store, {"xx": xland})
    assert (
        general["court_relation"]["state"] == "no_forum"
        and general["court_relation"]["precedent_binds"] is True
    )
    assert general["applies_here"] == {"state": "unassessed"} and general["decided"]["state"] == "reviewed"
    # Another forum, another matter, a day before it starts: each needs its own assessment.
    for other in (
        {"forum": "appeal"},
        {"forum": "high", "matter": "tax"},
        {"forum": "high", "on": date(2024, 2, 1)},
    ):
        assert ask(store, {"xx": xland}, **other)["applies_here"] == {"state": "unassessed"}, other
    # No register for the jurisdiction: the court relation is unknown, and nothing is assessed from it.
    bare = ask(store, {}, forum="high")
    assert bare["court_relation"]["state"] == "unknown" and bare["applies_here"] == {"state": "unassessed"}
    assert ask(store, {"xx": xland}, n=9, forum="high")["decided"] == {"state": "unassessed"}


def test_two_propositions_of_one_opinion_are_assessed_apart_and_only_a_holding_binds(store, xland):
    q = proposition(2, locator="para_2", quote="The bank processed the appellant's data.", role="obiter",
                    issue="whether the bank processed data", statement="The bank processed the data.")  # fmt: skip
    put(store, propositions=[proposition(), q], assessments=[assessment(xland)])
    assert ask(store, {"xx": xland}, forum="high")["applies_here"]["state"] == "binding"
    other = ask(store, {"xx": xland}, n=2, forum="high")
    assert other["decided"]["role"] == "obiter" and other["applies_here"] == {"state": "unassessed"}
    assert other["court_relation"]["state"] == "binding"  # the same court relation, and still no inference
    with pytest.raises(Refused, match="only a holding"):
        put(store, assessments=[assessment(xland, 2, proposition=pid(2))])
    put(store, assessments=[assessment(xland, 2, proposition=pid(2), outcome="persuasive")])
    assert ask(store, {"xx": xland}, n=2, forum="high")["applies_here"]["state"] == "persuasive"
    # A minority opinion, or a plurality with no verified shared rationale, is never recorded as a holding.
    for opinion in ("dissent", "concurrence", "plurality", "order", "unknown"):
        with pytest.raises(ValidationError, match="holding is recorded from the majority"):
            PrecedentFile.model_validate({"propositions": [proposition(opinion=opinion)]})
    PrecedentFile.model_validate(
        {"propositions": [proposition(opinion="plurality", shared_rationale_verified=True)]}
    )
    PrecedentFile.model_validate({"propositions": [proposition(opinion="dissent", role="other")]})


def test_before_and_after_a_rule_change_and_the_court_as_it_was_on_the_decisions_day(store, xland):
    old = proposition(court="final", decided_on="1950-05-01", decision=CITED, locator="para_4",
                      quote="the first issue is resolved against the appellant.")  # fmt: skip
    put(store, propositions=[old])
    before = ask(store, {"xx": xland}, forum="high", on=date(1960, 1, 1))
    after = ask(store, {"xx": xland}, forum="high", on=date(1970, 1, 1))
    assert (before["court_relation"]["state"], after["court_relation"]["state"]) == ("binding", "persuasive")
    put(store, assessments=[assessment(xland, entries=("final-on-courts-until-1963", "precedent"),
                                       valid_from="1950-05-01", valid_until="1963-10-01")])  # fmt: skip
    assert ask(store, {"xx": xland}, forum="high", on=date(1960, 1, 1))["applies_here"]["state"] == "binding"
    # After the rule changed the old assessment does not speak: a fresh one is needed.
    assert ask(store, {"xx": xland}, forum="high", on=date(1970, 1, 1))["applies_here"] == {
        "state": "unassessed"
    }
    # A decision dated after the court was abolished was not that court's: nothing is said of the relation.
    put(store, propositions=[proposition(3, court="final", decided_on="1970-01-01")])
    late = ask(store, {"xx": xland}, n=3, forum="high", on=date(1975, 1, 1))
    assert late["court_relation"]["state"] == "unknown" and late["decided"]["state"] == "reviewed"


def test_an_assessment_does_not_outlive_the_rule_on_precedent_it_rests_on(store):
    """EDT-T6: the rule itself changes, with its own dates; the same question, a day apart."""
    case_law(store)
    before = {"id": "precedent-until-2025", "binds": True, "note": "Higher courts bind lower ones.",
              "valid_until": "2025-01-01", "sources": ["constitution"]}  # fmt: skip
    now = {
        "binds": False,
        "note": "Decisions no longer bind.",
        "valid_from": "2025-01-01",
        "sources": ["practice"],
    }
    says = {"rests_on": [{"source": "constitution", "provision": "s. 1", "quote": "Synthetic words."}],
            "sources": ["constitution"], "court": "apex", "bound": "high"}  # fmt: skip
    book = register(precedent=now, precedent_before=[before], relations=[
        {"id": "apex-on-high", "relation": "binding", "valid_until": "2025-01-01", **says},
        {"id": "apex-on-high-now", "relation": "persuasive", "valid_from": "2025-01-01", **says}])  # fmt: skip
    rested = ("apex-on-high", "precedent-until-2025")
    put(store, propositions=[proposition()], assessments=[assessment(book, entries=rested)])
    old = ask(store, {"xx": book}, forum="high", on=date(2024, 12, 31))
    new = ask(store, {"xx": book}, forum="high", on=date(2025, 1, 1))
    assert (old["court_relation"]["state"], old["court_relation"]["precedent_binds"]) == ("binding", True)
    assert (new["court_relation"]["state"], new["court_relation"]["precedent_binds"]) == ("persuasive", False)
    assert old["applies_here"]["state"] == "binding" and new["applies_here"] == {"state": "unassessed"}


def test_a_withheld_review_unassesses_what_rested_on_it_until_a_fresh_decision(store, xland):
    put(store, propositions=[proposition()], assessments=[assessment(xland)])
    assert ask(store, {"xx": xland}, forum="high")["applies_here"]["state"] == "binding"
    # The relation's review is withdrawn.
    withheld = copy.deepcopy(xland)
    next(r for r in withheld["relations"] if r["id"] == "apex-on-high")["review"] = None
    got = ask(store, {"xx": withheld}, forum="high")
    assert got["applies_here"] == {"state": "unassessed"} and got["decided"]["state"] == "reviewed"
    # The relation is edited and reviewed again: the old assessment saw another entry.
    edited = copy.deepcopy(withheld)
    next(r for r in edited["relations"] if r["id"] == "apex-on-high")["note"] = "Read again."
    edited = reviewed(edited)
    got = ask(store, {"xx": edited}, forum="high")
    assert got["court_relation"]["state"] == "binding" and got["applies_here"] == {"state": "unassessed"}
    put(store, assessments=[assessment(edited, revision=2)])
    assert ask(store, {"xx": edited}, forum="high")["applies_here"]["state"] == "binding"
    # The proposition is revised: its assessment was of the earlier one.
    put(store, propositions=[proposition(revision=2, statement="Bello v. The State no longer stands.")])
    got = ask(store, {"xx": edited}, forum="high")
    assert got["decided"]["revision"] == 2 and got["applies_here"] == {"state": "unassessed"}
    # Withdrawn: the paragraph may still be shown, the holding is unassessed.
    put(store, propositions=[proposition(revision=3, review_state="withdrawn")])
    got = ask(store, {"xx": edited}, forum="high")
    assert got["decided"] == {"state": "unassessed", "decision": CITING, "locator": "para_3",
                              "pinpoint": got["decided"]["pinpoint"]}  # fmt: skip
    assert got["applies_here"] == {"state": "unassessed"}


def test_where_precedent_does_not_bind_no_assessment_is_told_as_binding(store, xland):
    civil = register(precedent={"binds": False, "note": "Decisions do not bind later courts.",
                                "sources": ["constitution"]},
                     relations=[{"id": "apex-on-high", "court": "apex", "bound": "high", "relation": "persuasive",
                                 "rests_on": [{"source": "constitution", "provision": "s. 1", "quote": "Words."}],
                                 "sources": ["constitution"]}])  # fmt: skip
    put(store, propositions=[proposition()], assessments=[assessment(civil)])
    got = ask(store, {"xx": civil}, forum="high")
    assert (
        got["court_relation"]["state"] == "persuasive" and got["court_relation"]["precedent_binds"] is False
    )
    assert got["applies_here"] == {"state": "unassessed"}
    put(store, assessments=[assessment(civil, revision=2, outcome="persuasive")])
    assert ask(store, {"xx": civil}, forum="high")["applies_here"]["state"] == "persuasive"


def test_a_regional_court_an_unreviewed_membership_and_a_ruling_for_the_referring_court_only(store, xland):
    union = reviewed(copy.deepcopy(REGIONAL))
    p = proposition(jurisdiction="aa-xu", court="ucj")
    put(store, propositions=[p])
    asked = {"forum": "xa-high", "forum_jurisdiction": "xa", "matter": "uniform-acts"}
    got = ask(store, {"aa-xu": union}, **asked)
    assert got["court_relation"]["state"] == "binding" and got["applies_here"] == {"state": "unassessed"}
    put(store, assessments=[assessment(union, entries=("ucj-on-members-uniform-acts", "precedent", "member-xa"),
                                       **asked)])  # fmt: skip
    assert ask(store, {"aa-xu": union}, **asked)["applies_here"]["state"] == "binding"
    assert ask(store, {"aa-xu": union}, **(asked | {"matter": None}))["court_relation"]["state"] == "unknown"
    # The membership it rests on is not reviewed: the relation is unknown and the assessment does not stand.
    loose = copy.deepcopy(union)
    next(m for m in loose["members"] if m["id"] == "member-xa")["review"] = None
    got = ask(store, {"aa-xu": loose}, **asked)
    assert got["court_relation"]["state"] == "unknown" and got["applies_here"] == {"state": "unassessed"}
    # A ruling that binds only the court that referred the question is not general precedent.
    community = reviewed(copy.deepcopy(COMMUNITY))
    put(store, propositions=[proposition(4, jurisdiction="aa-xc", court="xcj")])
    got = ask(store, {"aa-xc": community}, n=4, forum="xa-high", forum_jurisdiction="xa", matter="treaty")
    assert (
        got["court_relation"]["state"] == "prevails_on_matter"
        and got["court_relation"]["precedent_binds"] is None
    )
    assert got["applies_here"] == {"state": "unassessed"}
    referred = assessment(community, 4, proposition=pid(4), entries=("xcj-referred", "member-xa"), forum="xa-high",
                          forum_jurisdiction="xa", matter="treaty")  # fmt: skip
    put(store, assessments=[referred])
    # Recorded as binding, yet the register records no rule that precedent binds: not told as binding.
    assert ask(store, {"aa-xc": community}, n=4, forum="xa-high", forum_jurisdiction="xa",
               matter="treaty")["applies_here"] == {"state": "unassessed"}  # fmt: skip


def test_revisions_are_written_once_by_two_accounts_and_a_hidden_decision_is_not_described(store, xland):
    for same in ("Test Reviewer", " test reviewer"):
        with pytest.raises(ValidationError, match="not the account that reviewed"):
            PrecedentFile.model_validate({"propositions": [proposition(approved_by=same)]})
        with pytest.raises(ValidationError, match="not the account that reviewed"):
            PrecedentFile.model_validate({"assessments": [assessment(xland, approved_by=same)]})
    with pytest.raises(ValidationError, match="qualification"):
        PrecedentFile.model_validate({"propositions": [proposition(approver_qualification="  ")]})
    assert put(store, propositions=[proposition()], assessments=[assessment(xland)]) == {
        "propositions_added": 1, "assessments_added": 1, "unchanged": 0,
    }  # fmt: skip
    assert put(store, propositions=[proposition()], assessments=[assessment(xland)])["unchanged"] == 2
    with pytest.raises(Refused, match="not edited"):
        put(store, propositions=[proposition(statement="Other words.")])
    with pytest.raises(Refused, match="not edited"):
        put(store, assessments=[assessment(xland, outcome="persuasive")])
    with pytest.raises(Refused, match="next revision is 2"):
        put(store, propositions=[proposition(revision=4)])
    with pytest.raises(Refused, match="is not approved"):
        put(store, assessments=[assessment(xland, 5, proposition_revision=2)])
    # The words are no longer in the paragraph as quoted: the paragraph is shown, the holding is not.
    put(store, propositions=[proposition(revision=2, quote="Words the paragraph does not hold.")])
    assert ask(store, {"xx": xland}, forum="high")["decided"]["state"] == "unassessed"
    # An assessment of that very revision does not speak while the holding itself is unassessed.
    put(store, assessments=[assessment(xland, revision=2, proposition_revision=2)])
    assert ask(store, {"xx": xland}, forum="high")["applies_here"] == {"state": "unassessed"}
    # A good revision with its assessment, then the assessment is withdrawn.
    put(store, propositions=[proposition(revision=3)],
        assessments=[assessment(xland, revision=3, proposition_revision=3)])  # fmt: skip
    assert ask(store, {"xx": xland}, forum="high")["applies_here"]["state"] == "binding"
    put(store, assessments=[assessment(xland, revision=4, proposition_revision=3, review_state="withdrawn")])
    assert ask(store, {"xx": xland}, forum="high")["applies_here"] == {"state": "unassessed"}
    # No assessment is recorded of a withdrawn revision of a proposition.
    put(store, propositions=[proposition(revision=4, review_state="withdrawn")])
    with pytest.raises(Refused, match="is not approved"):
        put(store, assessments=[assessment(xland, 6, proposition_revision=4)])
    put(store, propositions=[proposition(revision=5)])
    # The decision leaves public view: nothing of it is described.
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == CITING).metadata_public = False
    store.save(corpus)
    got = ask(store, {"xx": xland}, forum="high")
    assert got["decided"] == {"state": "unassessed"} and got["applies_here"] == {"state": "unassessed"}


# --- the public routes ---------------------------------------------------------------------------------


@pytest.fixture
def served(store, xland, tmp_path, monkeypatch):
    """The API over the invented catalogue, with Xland's register written where registers are read."""
    import json

    from fastapi.testclient import TestClient

    from api.v1 import create_v1_app

    books = tmp_path / "courts"
    books.mkdir()
    (books / "xx.json").write_text(json.dumps(xland))
    monkeypatch.setattr(courts, "COURTS", books)
    return TestClient(create_v1_app(store, tmp_path, lambda: []))


PRIVATE = (
    "statement",
    "reasons",
    "contrary_considered",
    "proposed_by",
    "approved_by",
    "approver_qualification",
)


def test_the_routes_tell_three_answers_apart_and_none_of_the_reviewers_own_words(store, xland, served):
    put(store, propositions=[proposition(), proposition(2, locator="para_2", role="obiter", issue="data",
                                                        quote="The bank processed the appellant's data.")])  # fmt: skip
    listed = served.get(f"/sources/{CITING}/propositions").json()
    assert listed["source_id"] == CITING
    # In the order of the judgment's paragraphs, whatever their IDs.
    assert [(i["proposition_id"], i["locator"], i["role"]) for i in listed["items"]] == [
        (pid(2), "para_2", "obiter"), (pid(1), "para_3", "holding")]  # fmt: skip
    assert (
        listed["items"][1]["quote"] == "That decision is overruled."
        and listed["items"][1]["pinpoint"] == "[3]"
    )
    assert (
        served.get(f"/sources/{CITED}/propositions").json()["items"] == []
    )  # none recorded is an empty list

    general = served.get(f"/propositions/{pid(1)}").json()
    assert general["source_id"] == CITING and general["decided"]["state"] == "reviewed"
    assert general["court_relation"]["state"] == "no_forum" and general["applies_here"] == {
        "state": "unassessed"
    }
    asked = served.get(f"/propositions/{pid(1)}", params={"forum": "high"}).json()
    assert asked["court_relation"] | {"on": None} == {
        "state": "binding", "deciding_court": "apex", "forum": "high", "forum_jurisdiction": None,
        "matter": None, "on": None, "precedent_binds": True}  # fmt: skip
    assert asked["applies_here"] == {
        "state": "unassessed"
    }  # a binding court says nothing of this proposition
    put(store, assessments=[assessment(xland)])
    asked = served.get(f"/propositions/{pid(1)}", params={"forum": "high"}).json()
    assert asked["applies_here"] == {"state": "binding", "revision": 1}
    assert served.get(f"/propositions/{pid(1)}", params={"forum": "appeal"}).json()["applies_here"] == {
        "state": "unassessed"}  # fmt: skip
    for path in (f"/sources/{CITING}/propositions", f"/propositions/{pid(1)}?forum=high"):
        answer = served.get(path).text
        assert not [word for word in PRIVATE if word in answer], path
        assert "Bello v. The State is overruled" not in answer and "binds the High Court" not in answer

    # The paragraph changed under it: listed as unassessed, without the words.
    put(store, propositions=[proposition(3, quote="Words the paragraph never held.")])
    item = next(
        i
        for i in served.get(f"/sources/{CITING}/propositions").json()["items"]
        if i["proposition_id"] == pid(3)
    )
    assert item == {"proposition_id": pid(3), "state": "unassessed", "locator": "para_3", "pinpoint": "[3]"}
    # Withdrawn: no longer listed, and its authority is not told.
    put(store, propositions=[proposition(revision=2, review_state="withdrawn")])
    assert pid(1) not in [
        i["proposition_id"] for i in served.get(f"/sources/{CITING}/propositions").json()["items"]
    ]
    gone = served.get(f"/propositions/{pid(1)}", params={"forum": "high"}).json()
    assert gone["decided"]["state"] == "unassessed" and gone["applies_here"] == {"state": "unassessed"}
    assert "quote" not in gone["decided"]


def test_what_the_routes_refuse(store, xland, served):
    put(store, propositions=[proposition()])
    assert served.get(f"/propositions/{pid(9)}").status_code == 404  # no such proposition
    assert served.get("/propositions/not-an-id").status_code == 400
    assert (
        served.get(f"/propositions/{pid(1)}", params={"matter": "tax"}).status_code == 400
    )  # no court named
    assert (
        served.get(
            f"/propositions/{pid(1)}", params={"forum": "high", "forum_jurisdiction": "../x"}
        ).status_code
        == 400
    )
    assert served.get("/sources/nothing-here/propositions").status_code == 404
    # Out of public view, the decision's propositions are as if they were not there.
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == CITING).metadata_public = False
    store.save(corpus)
    assert served.get(f"/sources/{CITING}/propositions").status_code in (404, 410)
    assert served.get(f"/propositions/{pid(1)}").status_code in (404, 410)


def test_a_plan_without_the_judgments_country_is_refused_both_routes(store, xland, served):
    from api.reach import OutsidePlan, Reach

    def refuse():
        raise OutsidePlan

    put(store, propositions=[proposition()])
    plan = {"reach": Reach.of({"jurisdictions": ["rw"]}, refuse)}

    @served.app.middleware("http")
    async def starter(request, call_next):
        request.state.access = plan
        return await call_next(request)

    for path in (f"/sources/{CITING}/propositions", f"/propositions/{pid(1)}"):
        answer = served.get(path)
        assert answer.status_code == 403 and "jurisdiction_not_included" in answer.text, (path, answer.text)
    plan["reach"] = Reach.of({"jurisdictions": ["ng"]}, refuse)
    assert served.get(f"/propositions/{pid(1)}").status_code == 200


def test_what_the_workbench_approves_is_what_is_staged_and_served(store, tmp_path, monkeypatch):
    """From the workbench to the reader: two accounts record a proposition and its assessment in a court,
    the export is staged by the command's own reader, and the routes tell it; withdrawn, it is not told."""
    import json

    import test_workbench_precedent as wb
    from fastapi.testclient import TestClient
    from test_workbench_citations import signed_in, world

    from api.v1 import create_v1_app

    case_law(store)
    fixture = world.__wrapped__(tmp_path, monkeypatch)
    books = tmp_path / "courts"
    books.mkdir()
    (books / "ng.json").write_text(json.dumps(register(jurisdiction="ng")))
    monkeypatch.setattr(courts, "COURTS", books)
    v1 = TestClient(create_v1_app(store, tmp_path, lambda: []))
    reviewer, approver = (
        signed_in(fixture, "reviewer@example.org"),
        signed_in(fixture, "approver@example.org"),
    )
    made = wb.propose(reviewer, court="apex")
    assert made.status_code == 200, made.text
    pid_ = made.json()["proposition_id"]
    assert (
        wb.decide(approver, "proposition", pid_, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 200
    )
    made = wb.assess(reviewer, pid_, forum_jurisdiction="ng")
    assert made.status_code == 200, made.text
    aid_ = made.json()["assessment_id"]
    assert (
        wb.decide(approver, "assessment", aid_, "approved", 1, approver_qualification=ADVOCATE).status_code
        == 200
    )

    def staged():
        return stage(
            store.engine, PrecedentFile.model_validate(reviewer.get(f"{wb.URL}/propositions/export").json())
        )

    assert staged() == {"propositions_added": 1, "assessments_added": 1, "unchanged": 0}
    assert staged()["unchanged"] == 2  # the same export again changes nothing
    [listed] = v1.get(f"/sources/{CITING}/propositions").json()["items"]
    assert (listed["proposition_id"], listed["state"], listed["role"]) == (pid_, "reviewed", "holding")
    told = v1.get(f"/propositions/{pid_}", params={"forum": "high"}).json()
    assert told["court_relation"]["state"] == "binding" and told["applies_here"] == {
        "state": "binding",
        "revision": 1,
    }
    advocate = signed_in(fixture, "advocate@example.org")
    assert (
        wb.decide(advocate, "assessment", aid_, "withdrawn", 2, comment="Assessed again.").status_code == 200
    )
    assert staged() == {"propositions_added": 0, "assessments_added": 1, "unchanged": 2}
    assert v1.get(f"/propositions/{pid_}", params={"forum": "high"}).json()["applies_here"] == {
        "state": "unassessed"
    }
    assert (
        wb.decide(advocate, "proposition", pid_, "withdrawn", 2, comment="Wrong passage.").status_code == 200
    )
    staged()
    assert v1.get(f"/sources/{CITING}/propositions").json()["items"] == []
