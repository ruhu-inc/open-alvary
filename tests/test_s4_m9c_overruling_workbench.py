"""S4 (M9c safety fix): the workbench refuses an overruling recorded from any opinion but the majority,
when it is recorded, so a publishing run is never stopped by one later."""

import pytest
from test_citations import CITED, CITING
from test_workbench_citations import ADVOCATE, by_cited, signed_in
from test_workbench_citations import proposed as proposed  # noqa: F401
from test_workbench_citations import world as world  # noqa: F401


@pytest.mark.parametrize("opinion", ["dissent", "concurrence", "plurality", "order", "unknown", None])
def test_an_overruling_is_recorded_only_from_the_majority_opinion(world, proposed, opinion):
    reviewer, approver = signed_in(world, "reviewer@example.org"), signed_in(world, "approver@example.org")
    advocate = signed_in(world, "advocate@example.org")
    reviewer.post(f"/api/documents/{CITING}/citations/proposals", json=proposed)
    item = by_cited(reviewer)[CITED]
    confirm = {"citation_id": item["citation_id"], "expected_revision": 1, "status": "confirmed",
               "reviewer_role": "owner"}  # fmt: skip
    assert approver.post(f"/api/documents/{CITING}/citations", json=confirm).status_code == 200

    def treat(kind, opinion):
        body = {"expected_revision": 2, "action": "record", "review_level": "doctrinal", "kind": kind,
                "quote": "That decision is overruled.", "reviewer_role": "Nigerian advocate",
                "reviewer_qualification": ADVOCATE} | ({"opinion": opinion} if opinion else {})  # fmt: skip
        return advocate.post(f"/api/documents/{CITING}/citations/{item['citation_id']}/treatment", json=body)

    refused = treat("overrules", opinion)
    assert refused.status_code == 422 and "majority opinion" in refused.json()["message"], refused.text
    assert treat("doubts", opinion).status_code == 200  # what that opinion does say is recorded as it is


def test_a_paragraph_under_a_dissenting_heading_is_not_recorded_as_another_opinion():
    from workbench.citations import said_otherwise

    assert said_otherwise("DISSENTING JUDGMENT DELIVERED BY JANE ROE, JSC", "majority") == "dissent"
    assert said_otherwise("Dissent of Roe JSC", "unknown") == "dissent"
    assert said_otherwise("DISSENTING JUDGMENT", "dissent") is None
    assert said_otherwise("CONCURRING JUDGMENT OF ROE, JSC", "majority") == "concurrence"
    assert said_otherwise("Concurrence", "concurrence") is None
    # A heading that names neither says nothing: the reviewer's own reading stands.
    for heading in ("LEAD JUDGMENT DELIVERED BY JOHN DOE, JSC", "", "JUDGMENT"):
        for opinion in ("majority", "dissent", "concurrence", "plurality", "unknown"):
            assert said_otherwise(heading, opinion) is None
