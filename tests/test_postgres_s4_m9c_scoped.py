"""S4 (M9c, EDT-07): scoped findings on one citation, the only form a treatment is recorded and served in.

For the same citation a majority overrules P and distinguishes Q, a dissent doubts P and a later court
reverses only the order. All four are told apart, through the route and in either input order; the
record's links show the citation and no treatment. P disputed, a proposition withdrawn and a roll back
each take a conclusion away and never bring one back.
"""

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import (
    TO_ACT,
    TO_JUDGMENT,
    publish,
    related,
    to_act,
    to_judgment,
    treatment_events,
)
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_citations import v1 as v1  # noqa: F401
from test_workbench_citations import proposed as proposed  # noqa: F401
from test_workbench_citations import signed_in
from test_workbench_citations import world as world  # noqa: F401

from changes.record import namespace
from operations import precedent
from operations.dated_reviews import Refused
from operations.treatments import AssertionFile, findings, stage

pytestmark = pytest.mark.postgres
PEOPLE = {"proposed_by": "Test Reviewer", "approved_by": "Test Advocate",
          "approver_qualification": "Advocate of the High Court of Xland"}  # fmt: skip
P, Q, ELSEWHERE = (f"prp_00000000-0000-4000-8000-{n:012d}" for n in (1, 2, 3))
FOLLOWS_P, DISTINGUISHES_Q, DISSENT_ON_P, ORDER, RIVAL, OVERRULES_P = (
    f"tas_00000000-0000-4000-8000-{n:012d}" for n in range(1, 7)
)


def proposition(pid, issue, decision=CITED, locator="para_4", **values):
    return {
        "id": pid, "revision": 1, "decision": decision, "jurisdiction": "ng", "court": "ng-sc",
        "decided_on": "2019-02-01", "opinion": "majority", "locator": locator,
        "quote": "the first issue is resolved against the appellant.", "language": "en", "role": "holding",
        "issue": issue, "statement": f"The court's holding on {issue}.", **PEOPLE, **values,
    }  # fmt: skip


def finding(fid, target=P, treatment="follows", **values):
    return {
        "id": fid, "revision": 1, "citation": TO_JUDGMENT, "family": "treatment", "opinion": "majority",
        "proposition": target, "proposition_revision": 1, "treatment": treatment, "direction": "positive",
        "issue": "the first issue", "assessed_on": "2026-06-01", "locator": "para_3",
        "quote": "the first issue was resolved against the appellant.", "reasons": "The paragraph says so in terms.", **PEOPLE, **values,
    }  # fmt: skip


def order(**values):
    doctrine = dict.fromkeys(("proposition", "proposition_revision", "treatment", "direction"))
    return finding(ORDER, family="procedure", opinion="order", outcome="reversed",
                   order_scope="the order for costs only") | doctrine | values  # fmt: skip


CITED_PARAGRAPH_3 = "The confession was voluntary, as the exhibits show."
UNHELD = "prp_00000000-0000-4000-8000-000000000009"
FOUR = (
    finding(OVERRULES_P, treatment="overrules", direction="negative", quote="That decision is overruled."),
    finding(
        DISTINGUISHES_Q,
        Q,
        "distinguishes",
        direction="neutral",
        issue="the second issue",
        locator="para_4",
        quote="On the second issue, we distinguish Bello because this case involves no confession.",
    ),
    finding(
        DISSENT_ON_P,
        treatment="doubts",
        opinion="dissent",
        direction="negative",
        locator="para_4",
        quote="The dissent doubts Bello on the first issue but would let it stand.",
    ),
    order(locator="para_4", quote="We reverse the order for costs only."),
)


def put(store, *items):
    return stage(store.engine, AssertionFile.model_validate({"assertions": list(items)}))


def told(store):
    with store.engine.connect() as conn:
        return findings(conn, TO_JUDGMENT)


def served(v1, work=CITED):
    answer = v1.get(f"/sources/{work}/treatment-findings")
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


def links(v1):
    """The record's links between this pair of judgments, from both sides: the citation, and nothing else."""
    there = [(i["kind"], i["source_id"]) for i in related(v1, CITED)["items"]]
    here = [(i["kind"], i["source_id"]) for i in related(v1, CITING)["items"] if i["source_id"] == CITED]
    return there, here


CITATION_ONLY = ([("cited_by", CITING)], [("cites", CITED)])


def stage_cases(store):
    """The same two public judgments, citations and holdings for the tests and the local reader."""
    case_law(store)
    publish(store, to_act(), to_judgment())
    file = {"propositions": [proposition(P, "the first issue"),
                             proposition(Q, "the second issue", locator="para_3", quote=CITED_PARAGRAPH_3),
                             proposition(ELSEWHERE, "whether the earlier decision stands", decision=CITING,
                                         locator="para_3", quote="That decision is overruled.")]}  # fmt: skip
    precedent.stage(store.engine, precedent.PrecedentFile.model_validate(file))


@pytest.fixture
def cases(store):
    stage_cases(store)
    return store


@pytest.mark.parametrize("reverse", [False, True])
def test_four_facts_on_one_citation_are_told_apart(cases, v1, reverse):
    assert served(v1) == [] and links(v1) == CITATION_ONLY  # nothing recorded: nothing listed
    assert put(cases, *(reversed(FOUR) if reverse else FOUR)) == {"added": 4, "unchanged": 0}
    [item] = served(v1)
    assert (item["citation_id"], item["kind"], item["source_id"]) == (TO_JUDGMENT, "cited_by", CITING)
    assert item["title"] == "Adeyemi v. Example Bank"
    by_id = {t["id"]: t for t in item["treatments"]}
    assert by_id[OVERRULES_P] == {
        "id": OVERRULES_P, "revision": 1, "opinion": "majority", "issue": "the first issue",
        "citing_locator": "para_3", "cited_locator": "para_4", "forum": None, "forum_jurisdiction": None,
        "matter": None, "assessed_on": "2026-06-01", "treatment": "overrules", "direction": "negative",
    }  # fmt: skip
    assert (by_id[DISTINGUISHES_Q]["cited_locator"], by_id[DISTINGUISHES_Q]["treatment"]) == (
        "para_3",
        "distinguishes",
    )
    assert (by_id[DISSENT_ON_P]["opinion"], by_id[DISSENT_ON_P]["treatment"]) == ("dissent", "doubts")
    [procedure] = item["procedure"]
    assert (procedure["outcome"], procedure["order_scope"]) == ("reversed", "the order for costs only")
    assert (
        "treatment" not in procedure and item["unresolved"] == []
    )  # an order reversed is no view of the law
    # Nothing a reviewer wrote for themselves, and nobody's name, is served.
    said = str(item)
    for private in ("The paragraph says so in terms.", "The court's holding on", "Test Reviewer", "Test Advocate",
                    "That decision is overruled."):  # fmt: skip
        assert private not in said
    # The same citation from the citing judgment's side; the links themselves carry no treatment.
    [mine] = served(v1, CITING)
    assert (mine["kind"], mine["source_id"]) == ("cites", CITED) and len(mine["treatments"]) == 3
    assert links(v1) == CITATION_ONLY and treatment_events(cases) == []  # and none is announced

    # P is disputed: its finding keeps its scope and loses its conclusion.
    put(cases, FOUR[0] | {"revision": 2, "review_state": "contested"})
    [item] = served(v1)
    [disputed] = item["unresolved"]
    assert (disputed["id"], disputed["state"], disputed["cited_locator"]) == (
        OVERRULES_P,
        "contested",
        "para_4",
    )
    assert "treatment" not in disputed and OVERRULES_P not in {t["id"] for t in item["treatments"]}
    # Roll back: every finding withdrawn. Nothing is listed, and nothing else takes its place.
    put(cases, FOUR[0] | {"revision": 3, "review_state": "withdrawn"},
        *(f | {"revision": 2, "review_state": "withdrawn"} for f in FOUR[1:]))  # fmt: skip
    assert served(v1) == [] and links(v1) == CITATION_ONLY


def test_a_finding_whose_proposition_no_longer_stands_loses_its_conclusion(cases, v1):
    put(cases, finding(FOLLOWS_P))
    assert [t["id"] for t in served(v1)[0]["treatments"]] == [FOLLOWS_P]
    gone = proposition(P, "the first issue", revision=2, review_state="withdrawn")
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [gone]}))
    [item] = served(v1)
    assert item["treatments"] == [] and [(u["id"], u["state"]) for u in item["unresolved"]] == [
        (FOLLOWS_P, "unassessed")
    ]
    # Approved again as a new revision: the finding still names the old one, and stays unassessed
    # until a fresh finding is made.
    again = proposition(P, "the first issue", revision=3)
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [again]}))
    assert served(v1)[0]["treatments"] == []
    put(cases, finding(FOLLOWS_P, revision=2, proposition_revision=3))
    assert [t["id"] for t in served(v1)[0]["treatments"]] == [FOLLOWS_P]


def test_a_finding_whose_passages_no_longer_hold_their_words_loses_its_conclusion(cases, v1):
    """W13: a finding is evidence of two passages. When the cited paragraph does not hold the words of
    the proposition, or the citing paragraph no longer holds the words the finding quoted, the finding
    keeps its scope and is told as unassessed; the proposition itself is told without its words."""
    unheld = proposition(
        UNHELD, "the third issue", locator="para_3", quote="words that paragraph never held."
    )
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [unheld]}))
    put(cases, finding(FOLLOWS_P), finding(RIVAL, UNHELD, "follows", issue="the third issue"))
    [item] = served(v1)
    assert [t["id"] for t in item["treatments"]] == [FOLLOWS_P]
    assert [(u["id"], u["state"], u["cited_locator"]) for u in item["unresolved"]] == [
        (RIVAL, "unassessed", "para_3")
    ]
    assert all("treatment" not in u and "direction" not in u for u in item["unresolved"])
    # The citing paragraph as it would be after its text was replaced: the words quoted are not in it.
    with cases.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "corpus", "treatment_assertion")
        conn.execute(
            text(
                f"UPDATE {table} SET body = jsonb_set(body, '{{quote}}', '\"Words since taken out.\"')"
                " WHERE assertion_id = :id"
            ),
            {"id": FOLLOWS_P},
        )
    [item] = served(v1)
    assert item["treatments"] == [] and {u["id"] for u in item["unresolved"]} == {FOLLOWS_P, RIVAL}
    # Read without a catalogue (the staging tool), nothing is doubted: the rule is the reader's.
    assert [t["id"] for t in told(cases)["treatments"]] == [FOLLOWS_P, RIVAL]


def test_findings_are_served_only_between_public_judgments_and_on_a_reviewed_citation(cases, v1):
    put(cases, finding(FOLLOWS_P, forum="ng-fhc", forum_jurisdiction="ng", matter="criminal"))
    [only] = served(v1)[0]["treatments"]
    assert (only["forum"], only["forum_jurisdiction"], only["matter"]) == ("ng-fhc", "ng", "criminal")
    assert v1.get("/sources/no-such-record/treatment-findings").status_code == 404
    # The citation withdrawn: its findings are served nowhere.
    publish(cases, to_act(), to_judgment(review_state="withdrawn"))
    assert served(v1) == [] and served(v1, CITING) == []
    # And none is recorded on it.
    with pytest.raises(Refused, match="not a reviewed citation"):
        put(cases, finding(RIVAL, treatment="distinguishes", forum="ng-ca", forum_jurisdiction="ng"))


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
    # A citation of an Act: a finding is between two judgments.
    with pytest.raises(Refused, match="between two public judgments"):
        put(cases, finding(FOLLOWS_P, citation=TO_ACT, locator="para_2", quote="the Act applies"))
    # The passage is the citing paragraph's own words.
    with pytest.raises(Refused, match="not the words of para_3"):
        put(cases, finding(FOLLOWS_P, quote="Words never written."))
    with pytest.raises(Refused, match="not the words of para_9"):
        put(cases, finding(FOLLOWS_P, locator="para_9"))
    # A proposition of another case, however alike its name: no attribution to this judgment.
    with pytest.raises(Refused, match="not a proposition of the judgment this citation cites"):
        put(cases, finding(FOLLOWS_P, ELSEWHERE))
    with pytest.raises(Refused, match="revision 7 of its proposition is not approved"):
        put(cases, finding(FOLLOWS_P, proposition_revision=7))
    gone = proposition(Q, "the second issue", locator="para_3", revision=2, review_state="withdrawn")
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


def test_what_the_workbench_approves_is_what_is_staged_and_served(store, v1, world, proposed):  # noqa: F811
    """From the workbench to the reader: two accounts record a finding on a confirmed citation, it is
    exported, staged by the command, and served; contested in the workbench, it loses its conclusion."""
    from test_workbench_findings import ADVOCATE, cited, decide, propose
    from test_workbench_findings import URL as FINDINGS

    from operations import citations, treatments

    ids = cited(world, proposed)
    approver, advocate = signed_in(world, "approver@example.org"), signed_in(world, "advocate@example.org")
    exported = approver.get(f"/api/documents/{CITING}/citations/export").json()
    citations.publish(store.engine, citations.CitationFile.model_validate(exported))
    precedent.stage(store.engine, precedent.PrecedentFile.model_validate({"propositions": [proposition(P, "the first issue")]}))  # fmt: skip
    fid = propose(advocate, ids[CITED], proposition=P, treatment="follows", direction="positive").json()[
        "finding_id"
    ]
    assert decide(approver, fid, "approved", 1, approver_qualification=ADVOCATE).status_code == 200

    def staged():
        file = AssertionFile.model_validate(approver.get(f"{FINDINGS}/export").json())
        return treatments.stage(store.engine, file)

    assert staged() == {"added": 1, "unchanged": 0}
    [item] = served(v1)
    [told_] = item["treatments"]
    assert (item["citation_id"], told_["id"], told_["treatment"], told_["revision"]) == (
        ids[CITED],
        fid,
        "follows",
        1,
    )
    assert staged() == {"added": 0, "unchanged": 1}  # the same export again changes nothing
    assert decide(approver, fid, "contested", 2, comment="A rival reading is arguable.").status_code == 200
    assert staged() == {"added": 1, "unchanged": 1}
    [item] = served(v1)
    assert item["treatments"] == [] and [(u["id"], u["state"]) for u in item["unresolved"]] == [
        (fid, "contested")
    ]
    assert decide(advocate, fid, "withdrawn", 3, comment="Superseded.").status_code == 200
    assert staged() == {"added": 1, "unchanged": 2}
    assert served(v1) == []


def test_a_reviewers_private_words_are_served_nowhere(cases, v1):
    """EDT-08, no public headnotes (the part of EDT-T8 this build can show): a reviewer's reasons, the
    statement of a proposition, the contrary cases considered and the reviewers' names stay in the record.
    None of them is told by the findings route, the links, the record, the change feed or a search."""
    secret = "Zyxquil"
    private = {
        "reasons": f"{secret} reasons the court never wrote.",
        "contrary_considered": (f"{secret} v. Nobody",),
    }
    people = {"proposed_by": f"{secret} Reviewer", "approved_by": f"{secret} Advocate",
              "approver_qualification": f"{secret} of the High Court"}  # fmt: skip
    summary = (
        proposition(ELSEWHERE.replace("3", "9"), "a third issue", statement=f"{secret} headnote.") | people
    )
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [summary]}))
    put(cases, finding(FOLLOWS_P) | private | people, order() | private | people)
    assert len(served(v1)) == 1 and served(v1)[0]["treatments"] and served(v1)[0]["procedure"]
    asked = [
        f"/sources/{CITED}/treatment-findings", f"/sources/{CITING}/treatment-findings",
        f"/sources/{CITED}/relationships", f"/sources/{CITING}/relationships",
        f"/sources/{CITED}", f"/sources/{CITING}", "/changes", f"/search?q={secret}",
    ]  # fmt: skip
    for path in asked:
        answer = v1.get(path)
        assert answer.status_code == 200, (path, answer.text)
        assert secret.lower() not in answer.text.lower(), path


def test_the_judgments_page_reads_what_it_decided_and_how_it_is_treated(cases, tmp_path):
    """The website's own route for a judgment's page: its reviewed propositions and the findings on its
    citations, from both sides, and none of the reviewers' own words."""
    from fastapi.testclient import TestClient

    from api.site import create_site_app

    site = TestClient(create_site_app(cases, tmp_path))
    put(cases, *FOUR)
    cited = site.get(f"/sources/{CITED}/case-law")
    assert cited.status_code == 200, cited.text
    page = cited.json()
    assert page["source_id"] == CITED and page["next_cursor"] is None
    assert page["forums"] == []  # no register is reviewed: no question whose only answer is unknown
    # In paragraph order.
    assert [(p["proposition_id"], p["state"], p.get("role")) for p in page["propositions"]] == [
        (Q, "reviewed", "holding"), (P, "reviewed", "holding")]  # fmt: skip
    assert page["propositions"][0]["quote"] and page["propositions"][1]["quote"]
    [pair] = page["findings"]
    assert (pair["kind"], pair["source_id"]) == ("cited_by", CITING)
    assert len(pair["treatments"]) == 3 and len(pair["procedure"]) == 1 and pair["unresolved"] == []
    other = site.get(f"/sources/{CITING}/case-law").json()
    assert [f["kind"] for f in other["findings"]] == ["cites"]
    assert [p["proposition_id"] for p in other["propositions"]] == [ELSEWHERE]
    holding = other["propositions"][0]
    assert holding["quote"] == "That decision is overruled."
    for side in (pair, other["findings"][0]):
        [majority] = [
            t for t in side["treatments"] if t["opinion"] == "majority" and t["issue"] == "the first issue"
        ]
        assert majority["citing_locator"] == holding["locator"] == "para_3"
        assert (majority["treatment"], majority["direction"]) == ("overrules", "negative")
    for answer in (cited.text, json.dumps(other)):
        assert not [
            w for w in ("statement", "reasons", "proposed_by", "approved_by", "qualification") if w in answer
        ]
    assert site.get("/sources/no-such-record/case-law").status_code == 404
    for wrong in ({"limit": 5}, {"cursor": ""}, {"cursor": "x" * 201}, {"cursor": "nonsense"}):
        assert site.get(f"/sources/{CITED}/case-law", params=wrong).status_code == 400, wrong
    # A law's page has neither.
    law = site.get(f"/sources/{ACT}/case-law").json()
    assert law["propositions"] == [] and law["findings"] == []


def test_the_judgments_page_names_the_court_and_lists_a_citation_nobody_assessed(
    cases, tmp_path, monkeypatch
):
    """A finding limited to one court names it as the register does; a citation with no finding is listed
    as not assessed; and a reader may ask what weight a passage has, once a reviewed register answers."""
    from fastapi.testclient import TestClient
    from test_courts import register

    from api import courts
    from api.site import create_site_app

    site = TestClient(create_site_app(cases, tmp_path))
    bare = site.get(f"/sources/{CITED}/case-law").json()
    [pair] = bare["findings"]
    assert pair["source_id"] == CITING and not (pair["treatments"] or pair["procedure"] or pair["unresolved"])
    put(cases, finding(FOLLOWS_P, forum="ng-ca", forum_jurisdiction="ng"),
        finding(RIVAL, forum="ng-made-up", forum_jurisdiction="ng", issue="another issue"))  # fmt: skip
    named = site.get(f"/sources/{CITED}/case-law").json()
    assert named["courts"] == {"ng-ca": courts.court_name("ng-ca"), "ng-made-up": None}
    assert named["courts"]["ng-ca"]

    # Reviewed test data, in place of the real register, which nobody has reviewed yet.
    data = json.loads(
        json.dumps(register(review=False)).replace('"apex"', '"ng-sc"').replace('"high"', '"ng-hc"')
    )
    data["jurisdiction"] = "ng"
    for court in data["courts"]:
        court["level"] = {"ng-sc": "apex", "ng-hc": "superior"}.get(court["level"], court["level"])
    from test_courts import reviewed

    book = courts.CourtRegister.model_validate(reviewed(data))
    monkeypatch.setattr(
        courts,
        "load",
        lambda code, root=None: book if code == "ng" else courts.CourtRegister(jurisdiction=code),
    )
    [forum] = site.get(f"/sources/{CITED}/case-law").json()["forums"]
    assert forum["jurisdiction"] == "ng" and {"id": "ng-hc", "name": "High Court"} in forum["courts"]
    assert "final" not in {c["id"] for c in forum["courts"]}  # abolished in 1963
    asked = {"forum": "ng-hc", "forum_jurisdiction": "ng"}
    answer = site.get(f"/propositions/{P}", params=asked).json()
    assert (answer["state"], answer["relation"], answer["applies"]) == ("reviewed", "binding", "unassessed")
    assert not [w for w in ("statement", "reasons", "contrary") if w in json.dumps(answer)]
    for wrong in (
        {},
        {"forum": "ng-hc"},
        asked | {"forum_jurisdiction": "../ng"},
        asked | {"on": "2020-01-01"},
    ):
        assert site.get(f"/propositions/{P}", params=wrong).status_code == 400, wrong
    assert site.get("/propositions/prp_nothing", params=asked).status_code == 400
    assert site.get(f"/propositions/{UNHELD}", params=asked).status_code == 404


@pytest.mark.parametrize("work", [CITING, CITED])
def test_findings_require_both_public_texts_even_where_metadata_remains(cases, v1, work):
    put(cases, *FOUR)
    assert served(v1) and served(v1, CITING)
    with cases.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE rights SET payload = jsonb_set(payload::jsonb, '{approved_content_hashes}',"
                " '[]'::jsonb) WHERE source_id = :w"
            ),
            {"w": work},
        )
    assert v1.get(f"/sources/{work}").status_code == 200
    assert served(v1) == [] and served(v1, CITING) == []


def test_a_finding_is_taken_back_whatever_became_of_what_it_rested_on(cases, v1):
    """A dispute or a withdrawal never waits for the words, the proposition or the citation to be there;
    and a judgment's whole history, as the workbench exports it, stages with a last step that takes back."""
    put(cases, finding(FOLLOWS_P))
    gone = proposition(P, "the first issue", revision=2, review_state="withdrawn")
    precedent.stage(cases.engine, precedent.PrecedentFile.model_validate({"propositions": [gone]}))
    publish(cases, to_act(), to_judgment(review_state="withdrawn"))
    history = [finding(FOLLOWS_P), finding(FOLLOWS_P, revision=2, review_state="contested"),
               finding(FOLLOWS_P, revision=3, review_state="withdrawn")]  # fmt: skip
    assert put(cases, *history) == {"added": 2, "unchanged": 1}
    out = told(cases)
    assert out["treatments"] == out["unresolved"] == []
    # A history first staged after its passage was taken out is recorded, for its last step stands on nothing.
    never = {"quote": "Words since taken out.", "forum": "ng-fhc", "forum_jurisdiction": "ng"}
    put(cases, finding(RIVAL, **never), finding(RIVAL, revision=2, review_state="withdrawn", **never))
    # But nothing stands again without them.
    with pytest.raises(Refused, match="not a reviewed citation"):
        put(cases, finding(FOLLOWS_P, revision=4))
    with pytest.raises(Refused, match="not a reviewed citation"):
        put(cases, finding(DISTINGUISHES_Q, Q, citation=TO_JUDGMENT[:-1] + "9", review_state="withdrawn"))
