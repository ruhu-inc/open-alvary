"""AT12 and EDT-T7: a proposition traced from its own paragraph to what later courts said of it, then
corrected, through the website, the API and the assistant tools.

A majority decides P and Q. A later majority distinguishes P only, a dissent disputes P, and the order is
reversed; another judgment cites the first without analysis; a fourth relies on P. An appellant with a
similar name stands in another case. Each fact keeps its own scope; what is not assessed says so; and a
withdrawn or disputed conclusion leaves every surface at once.
"""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_citations import CITED, CITING, COURT, published
from test_judgment_structure import head, para
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import publish, related, to_judgment
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_citations import v1 as v1  # noqa: F401
from test_postgres_s4_m9c_scoped import P, Q, cases, finding, order, proposition, put, served  # noqa: F401

from api.main import create_app
from api.site import create_site_app
from operations import precedent

pytestmark = pytest.mark.postgres
MENTIONS, RELIES, NAMESAKE = "ng-ngsc-2025-11", "ng-ngsc-2026-3", "ng-ngsc-2018-9"
CIT_MENTIONS, CIT_RELIES = (f"cit_00000000-0000-4000-8000-{n:012d}" for n in (21, 22))
LATER, DISSENT, ORDER, RELIANCE, AGAIN = (f"tas_00000000-0000-4000-8000-{n:012d}" for n in range(31, 36))
MENTION = "[1] Counsel referred to Bello v. The State [2019] NGSC 4 at [4]."
RELIANCE_WORDS = "[1] We follow Bello v. The State [2019] NGSC 4 at [4] on the first issue."
FACTS = (
    finding(LATER, treatment="distinguishes", direction="neutral", quote="That decision is overruled."),
    finding(DISSENT, treatment="doubts", opinion="dissent", direction="negative", locator="para_4",
            quote="The dissent doubts Bello on the first issue but would let it stand."),
    order(id=ORDER, locator="para_4", quote="We reverse the order for costs only."),
    finding(RELIANCE, citation=CIT_RELIES, locator="para_1",
            quote="We follow Bello v. The State [2019] NGSC 4 at [4] on the first issue."),
)  # fmt: skip


@pytest.fixture
def surfaces(cases, v1, tmp_path):  # noqa: F811
    for work, title, citation, words in (
        (MENTIONS, "Okafor v. Example Ltd", "[2025] NGSC 11", MENTION),
        (RELIES, "Musa v. The State", "[2026] NGSC 3", RELIANCE_WORDS),
        (NAMESAKE, "Bello v. The Republic", "[2018] NGSC 9", "[1] The appeal of this Bello is dismissed."),
    ):
        published(cases, work, title, citation, "judgment", [head("JUDGMENT"), para(words)])
    for cit, work, words in ((CIT_MENTIONS, MENTIONS, MENTION), (CIT_RELIES, RELIES, RELIANCE_WORDS)):
        publish(cases, to_judgment(id=cit, citing_work=work, citing_locator="para_1", quote=words,
                                   evidence_url=f"{COURT}{work}.pdf"))  # fmt: skip
    site = TestClient(create_site_app(cases, tmp_path))
    tools = TestClient(create_app(store=cases))

    def page(work=CITED):
        answer = site.get(f"/sources/{work}/case-law")
        assert answer.status_code == 200, answer.text
        return answer.json()

    def tool(work=CITED):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_relationships", "arguments": {"source_id": work}}}  # fmt: skip
        return tools.post("/mcp", json=body).json()["result"]["content"][0]["text"]

    return cases, v1, page, tool


def by_case(page):
    return {pair["source_id"]: pair for pair in page["findings"]}


@pytest.mark.parametrize("dissent_first", [False, True])
def test_a_proposition_is_traced_to_each_later_word_on_it_and_back(surfaces, dissent_first):
    store, v1, page, tool = surfaces
    put(store, *(sorted(FACTS, key=lambda f: f["opinion"] != "dissent") if dissent_first else FACTS))
    start = page()
    decided = {p["proposition_id"]: p for p in start["propositions"]}
    assert set(decided) == {P, Q} and {p["role"] for p in decided.values()} == {"holding"}
    later = by_case(start)
    assert set(later) == {CITING, MENTIONS, RELIES}  # the namesake's case is nowhere
    # Which proposition, in whose opinion: the majority and the dissent on P, and nothing about Q.
    pair = later[CITING]
    assert {(t["opinion"], t["treatment"], t["cited_locator"]) for t in pair["treatments"]} == {
        ("majority", "distinguishes", decided[P]["locator"]),
        ("dissent", "doubts", decided[P]["locator"]),
    }
    told = [t for one in later.values() for t in one["treatments"]]
    assert decided[Q]["locator"] not in {t["cited_locator"] for t in told}
    # The order reversed is a fact about the order, never a view of the law.
    [procedure] = pair["procedure"]
    assert procedure["outcome"] == "reversed" and "treatment" not in procedure
    # Reliance is told only where it was reviewed; a citation alone says it was not assessed.
    assert [t["treatment"] for t in later[RELIES]["treatments"]] == ["follows"]
    bare = later[MENTIONS]
    assert not (bare["treatments"] or bare["procedure"] or bare["unresolved"])
    # The contrary passage, and back: the same findings from the other judgment.
    [back] = [pair for pair in page(CITING)["findings"] if pair["source_id"] == CITED]
    assert {t["id"] for t in back["treatments"]} == {LATER, DISSENT} and back["kind"] == "cites"
    # The API says the same; an old client of its links, and the assistant tools, are told the citations only.
    listed = {item["source_id"]: item for item in served(v1)}
    assert {t["id"] for t in listed[CITING]["treatments"]} == {LATER, DISSENT}
    assert {(i["kind"], i["source_id"]) for i in related(v1, CITED)["items"]} == {
        ("cited_by", CITING), ("cited_by", MENTIONS), ("cited_by", RELIES)}  # fmt: skip
    assert json.loads(tool()) == related(v1, CITED)
    for word in ("distinguishes", "doubts", "reversed", "follows"):
        assert f'"{word}"' not in tool()
    # The person with a similar name: no finding, and no citation, of theirs.
    assert page(NAMESAKE)["findings"] == [] and related(v1, NAMESAKE)["items"] == []


def test_a_correction_takes_the_conclusion_off_every_surface_and_brings_none_back(surfaces):
    store, v1, page, tool = surfaces
    put(store, *FACTS)
    before = related(v1, CITED)

    def conclusions():
        return {t["id"] for pair in page()["findings"] for t in pair["treatments"]}

    assert conclusions() == {LATER, DISSENT, RELIANCE}
    # The reliance is withdrawn: what is left of that citation is that nobody has assessed it.
    put(store, FACTS[3] | {"revision": 2, "review_state": "withdrawn"})
    gone = by_case(page())[RELIES]
    assert not (gone["treatments"] or gone["unresolved"]) and conclusions() == {LATER, DISSENT}
    # Reviewers disagree about the majority: both views stay on record, and neither is told as settled.
    put(store, FACTS[0] | {"revision": 2, "review_state": "contested"})
    pair = by_case(page())[CITING]
    assert [(u["id"], u["state"]) for u in pair["unresolved"]] == [(LATER, "contested")]
    assert "treatment" not in pair["unresolved"][0] and conclusions() == {DISSENT}
    # The proposition itself changes: everything that rests on it loses its conclusion, on both routes.
    changed = proposition(P, "the first issue, restated", revision=2)
    precedent.stage(store.engine, precedent.PrecedentFile.model_validate({"propositions": [changed]}))
    assert conclusions() == set()
    assert not [t for item in served(v1) for t in item["treatments"]]
    assert {u["state"] for u in by_case(page())[CITING]["unresolved"]} == {"contested", "unassessed"}
    assert len(by_case(page())[CITING]["procedure"]) == 1  # the order was reversed all the same
    # A fresh finding on the proposition as it now stands, and only that one, is told.
    put(store, FACTS[0] | {"id": AGAIN, "proposition_revision": 2})
    assert conclusions() == {AGAIN}
    # The citations never moved, for an old client or an assistant.
    assert related(v1, CITED) == before == json.loads(tool())


def test_the_same_person_under_another_spelling_is_not_a_second_reviewer(surfaces):
    store, *_ = surfaces
    for again in ("Test Reviewer", " test reviewer "):
        with pytest.raises(ValidationError, match="not the account"):
            put(store, FACTS[0] | {"approved_by": again})
        with pytest.raises(ValidationError, match="not the account"):
            precedent.PrecedentFile.model_validate({"propositions": [proposition(P, "x", approved_by=again)]})
