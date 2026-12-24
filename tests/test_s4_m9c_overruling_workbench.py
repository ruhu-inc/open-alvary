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
