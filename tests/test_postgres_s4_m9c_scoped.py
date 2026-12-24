"""S4 (M9c, EDT-07 "Legacy test", AR07): scoped findings on one citation, and what an old client sees.

For the same citation a majority follows P and distinguishes Q, a dissent rejects P and a later court
reverses only the order. All four are told apart in the scoped findings; the old one-treatment shape
gives no generic "follows". The same with the input reversed, with P disputed, and after a roll back:
a withdrawn finding never brings the old treatment back.
"""

import pytest
from pydantic import ValidationError
from test_citations import CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import (
    TO_JUDGMENT,
    overruling,
    publish,
    related,
    to_act,
    to_judgment,
    treatment_events,
)
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_citations import v1 as v1  # noqa: F401

from operations import precedent
from operations.dated_reviews import Refused
from operations.treatments import AssertionFile, findings, stage

pytestmark = pytest.mark.postgres
PEOPLE = {"proposed_by": "Test Reviewer", "approved_by": "Test Advocate",
          "approver_qualification": "Advocate of the High Court of Xland"}  # fmt: skip
P, Q, ELSEWHERE = (f"prp_00000000-0000-4000-8000-{n:012d}" for n in (1, 2, 3))
FOLLOWS_P, DISTINGUISHES_Q, DISSENT_ON_P, ORDER, RIVAL = (
    f"tas_00000000-0000-4000-8000-{n:012d}" for n in range(1, 6)
)


def proposition(pid, issue, decision=CITED, **values):
    return {
        "id": pid, "revision": 1, "decision": decision, "jurisdiction": "ng", "court": "ng-sc",
        "decided_on": "2019-02-01", "opinion": "majority", "locator": "para_4",
        "quote": "the first issue is resolved against the appellant.", "language": "en", "role": "holding",
        "issue": issue, "statement": f"The court's holding on {issue}.", **PEOPLE, **values,
    }  # fmt: skip


def finding(fid, target=P, treatment="follows", **values):
    return {
        "id": fid, "revision": 1, "citation": TO_JUDGMENT, "family": "treatment", "opinion": "majority",
        "proposition": target, "proposition_revision": 1, "treatment": treatment, "direction": "positive",
        "issue": "the first issue", "assessed_on": "2026-06-01", "locator": "para_3",
        "quote": "That decision is overruled.", "reasons": "The paragraph says so in terms.", **PEOPLE, **values,
    }  # fmt: skip


def order(**values):
    doctrine = dict.fromkeys(("proposition", "proposition_revision", "treatment", "direction"))
    return finding(ORDER, family="procedure", opinion="order", outcome="reversed",
                   order_scope="the order for costs only") | doctrine | values  # fmt: skip


FOUR = (
    finding(FOLLOWS_P),
    finding(DISTINGUISHES_Q, Q, "distinguishes", direction="neutral", issue="the second issue"),
    finding(DISSENT_ON_P, treatment="doubts", opinion="dissent", direction="negative"),
    order(),
)


def put(store, *items):
    return stage(store.engine, AssertionFile.model_validate({"assertions": list(items)}))


def told(store):
    with store.engine.connect() as conn:
        return findings(conn, TO_JUDGMENT)


def old_client(v1):
    """What a one-treatment client is given for this pair of judgments, from both sides."""
    there = [(i["kind"], i["source_id"]) for i in related(v1, CITED)["items"]]
    here = [(i["kind"], i["source_id"]) for i in related(v1, CITING)["items"] if i["source_id"] == CITED]
    return sorted(there), sorted(here)


CITATION_ONLY = ([("cited_by", CITING)], [("cites", CITED)])
WITH_FOLLOWS = ([("cited_by", CITING), ("followed_by", CITING)], [("cites", CITED), ("follows", CITED)])


@pytest.fixture
def cases(store):
    """Two public judgments, a reviewed citation between them with the old treatment "follows", and
    two reviewed propositions of the cited judgment."""
    case_law(store)
    publish(store, to_act(), to_judgment(overruling(kind="follows")))
    file = {"propositions": [proposition(P, "the first issue"), proposition(Q, "the second issue"),
                             proposition(ELSEWHERE, "another case", decision=CITING)]}  # fmt: skip
    precedent.stage(store.engine, precedent.PrecedentFile.model_validate(file))
    return store


@pytest.mark.parametrize("reverse", [False, True])
def test_four_facts_on_one_citation_are_told_apart_and_the_old_client_gets_no_follows(cases, v1, reverse):
    assert old_client(v1) == WITH_FOLLOWS  # before any finding: the old observation, scope unknown
    total = related(v1, CITED)["total"]
    assert put(cases, *(reversed(FOUR) if reverse else FOUR)) == {"added": 4, "unchanged": 0}
    out = told(cases)
    by_id = {t["id"]: t for t in out["treatments"]}
    assert (by_id[FOLLOWS_P]["opinion"], by_id[FOLLOWS_P]["proposition"], by_id[FOLLOWS_P]["treatment"]) == (
        "majority", P, "follows",
    )  # fmt: skip
    assert (by_id[DISTINGUISHES_Q]["proposition"], by_id[DISTINGUISHES_Q]["treatment"]) == (
        Q,
        "distinguishes",
    )
    assert (by_id[DISSENT_ON_P]["opinion"], by_id[DISSENT_ON_P]["treatment"]) == ("dissent", "doubts")
    [procedure] = out["procedure"]
    assert (procedure["outcome"], procedure["order_scope"]) == ("reversed", "the order for costs only")
    assert "treatment" not in procedure and out["unresolved"] == []  # an order reversed is no view of the law
    # The old client: the citation, and no treatment from either side; totals follow.
    assert old_client(v1) == CITATION_ONLY and related(v1, CITED)["total"] == total - 1
    assert related(v1, CITED, kind="followed_by")["items"] == []
    # What was announced is corrected as withdrawn at the next publishing run.
    publish(cases, to_act(), to_judgment(overruling(kind="follows")))
    last = treatment_events(cases)[-1]
    assert (
        last["change_reason"] == "corrected" and last["payload"]["treatment"]["review_state"] == "withdrawn"
    )

    # P is disputed: its finding keeps its scope and passage and loses its conclusion.
    put(cases, finding(FOLLOWS_P, revision=2, review_state="contested"))
    out = told(cases)
    [disputed] = out["unresolved"]
    assert (disputed["id"], disputed["state"], disputed["proposition"]) == (FOLLOWS_P, "contested", P)
    assert "treatment" not in disputed and FOLLOWS_P not in {t["id"] for t in out["treatments"]}
    assert old_client(v1) == CITATION_ONLY
    # Roll back: every finding withdrawn. The old conclusion does not come back.
    put(cases, finding(FOLLOWS_P, revision=3, review_state="withdrawn"),
        *(f | {"revision": 2, "review_state": "withdrawn"} for f in FOUR[1:]))  # fmt: skip
    assert told(cases) == {"citation": TO_JUDGMENT, "treatments": [], "procedure": [], "unresolved": []}
    assert old_client(v1) == CITATION_ONLY


def test_the_old_shape_shows_a_treatment_only_for_one_finding_that_says_it_without_loss(cases, v1):
    put(cases, finding(FOLLOWS_P))
    assert old_client(v1) == WITH_FOLLOWS  # one live finding, the majority's, the same treatment
    # Limited to one forum: the old shape cannot say so.
    put(cases, finding(FOLLOWS_P, revision=2, review_state="withdrawn"),
        finding(RIVAL, forum="ng-fhc", forum_jurisdiction="ng"))  # fmt: skip
    assert old_client(v1) == CITATION_ONLY
    put(cases, finding(RIVAL, revision=2, forum="ng-fhc", forum_jurisdiction="ng", review_state="withdrawn"))
    # Two findings that each say "follows", of two propositions: the old shape cannot say of which.
    put(cases, finding(FOLLOWS_P, revision=3), finding(DISTINGUISHES_Q, Q, issue="the second issue"))
    assert len(told(cases)["treatments"]) == 2 and old_client(v1) == CITATION_ONLY


@pytest.mark.parametrize(
    "one,why",
    [
        (finding(FOLLOWS_P, treatment="distinguishes"), "another treatment than the old row"),
        (finding(FOLLOWS_P, opinion="dissent"), "a minority opinion"),
        (finding(FOLLOWS_P, matter="criminal"), "limited to a matter"),
        (finding(FOLLOWS_P, review_state="contested"), "disputed"),
        (order(), "procedure only"),
    ],
)
def test_one_finding_that_the_old_shape_cannot_say_leaves_the_citation_alone(cases, v1, one, why):
    put(cases, one)
    assert old_client(v1) == CITATION_ONLY, why


def test_a_finding_whose_proposition_no_longer_stands_loses_its_conclusion_everywhere(cases, v1):
    put(cases, finding(FOLLOWS_P))
    assert old_client(v1) == WITH_FOLLOWS
    gone = proposition(P, "the first issue", revision=2, review_state="withdrawn")
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [gone]}))
    out = told(cases)
    assert out["treatments"] == [] and [(u["id"], u["state"]) for u in out["unresolved"]] == [
        (FOLLOWS_P, "unassessed")
    ]
    assert old_client(v1) == CITATION_ONLY
    # Approved again as a new revision: the finding still names the old one, and stays unassessed
    # until a fresh finding is made.
    again = proposition(P, "the first issue", revision=3)
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [again]}))
    assert told(cases)["treatments"] == [] and old_client(v1) == CITATION_ONLY
    put(cases, finding(FOLLOWS_P, revision=2, proposition_revision=3))
    assert [t["id"] for t in told(cases)["treatments"]] == [FOLLOWS_P] and old_client(v1) == WITH_FOLLOWS


def test_what_is_refused(cases):
    def invalid(match, **values):
        with pytest.raises(ValidationError, match=match):
            AssertionFile.model_validate({"assertions": [finding(FOLLOWS_P, **values)]})

    invalid(
        "not the account that reviewed", approved_by="test reviewer "
    )  # a second review by the same person
    invalid("states a legal qualification", approver_qualification="  ")
    invalid("recorded from the majority", treatment="overrules", opinion="dissent")
    invalid("names the proposition", proposition=None, proposition_revision=None)
    invalid("names the proposition", outcome="reversed", order_scope="costs")  # disposition is not doctrine
    invalid("named with its jurisdiction", forum="ng-fhc")
    with pytest.raises(ValidationError, match="nothing of the law"):
        AssertionFile.model_validate({"assertions": [order(treatment="overrules")]})
    with pytest.raises(Refused, match="not a reviewed citation"):
        put(cases, finding(FOLLOWS_P, citation=TO_JUDGMENT[:-1] + "9"))
    # A proposition of another case, however alike its name: no attribution to this judgment.
    with pytest.raises(Refused, match="not a proposition of the judgment this citation cites"):
        put(cases, finding(FOLLOWS_P, ELSEWHERE))
    with pytest.raises(Refused, match="revision 7 of its proposition is not approved"):
        put(cases, finding(FOLLOWS_P, proposition_revision=7))
    gone = proposition(Q, "the second issue", revision=2, review_state="withdrawn")
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [gone]}))
    with pytest.raises(Refused, match="revision 2 of its proposition is not approved"):
        put(cases, finding(DISTINGUISHES_Q, Q, proposition_revision=2))
    assert told(cases)["treatments"] == []  # all or none
    put(cases, finding(FOLLOWS_P))
    assert put(cases, finding(FOLLOWS_P)) == {"added": 0, "unchanged": 1}
    with pytest.raises(Refused, match="not edited"):
        put(cases, finding(FOLLOWS_P, reasons="Something else."))
    with pytest.raises(Refused, match="next revision is 2"):
        put(cases, finding(FOLLOWS_P, revision=3))
    with pytest.raises(Refused, match="keeps its scope"):
        put(cases, finding(FOLLOWS_P, Q, revision=2))
    # A second conclusion on the same scope is a disagreement, kept as contested: both, and neither told.
    with pytest.raises(Refused, match="two approved findings for one scope"):
        put(cases, finding(RIVAL, treatment="distinguishes"))
    put(cases, finding(FOLLOWS_P, revision=2, review_state="contested"),
        finding(RIVAL, treatment="distinguishes", review_state="contested"))  # fmt: skip
    out = told(cases)
    assert out["treatments"] == [] and sorted(u["id"] for u in out["unresolved"]) == [FOLLOWS_P, RIVAL]
