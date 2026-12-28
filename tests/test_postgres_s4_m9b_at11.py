"""S4 (M9b), AT11 on PostgreSQL: the six dated cells, the withheld-support case and the strict pin run
against the real catalogue store, with the reviewed change as a real row (corpus.legal_change) answered
per version (Q04.2). On SQLite those rows do not exist, so the cells never met them."""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_dated_reading import (  # noqa: F401
    CUT,
    FRENCH,
    OCTOBER,
    ORIGINAL,
    URL,
    A,
    test_ambiguous_stale_and_changed_inputs,
    test_missing_support_does_not_reconstruct_or_reveal,
    test_reviewed_wording_and_passage_agree,
    test_strict_pin_never_substitutes_a_new_number,
)
from test_dated_reading import editions as editions  # noqa: F401
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_v1_text import WORK

from api.store import Store
from operations import legal_changes

pytestmark = pytest.mark.postgres
JULY = "2025-07-01"
EVENT = "evt_00000000-0000-4000-8000-0000000000a1"


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def recorded(store, reviews):
    """Amendment A's change to section 3 as a reviewed row, answered for each edition by its version."""
    answers = {EVENT: {reviews[0].selected.version: "no", reviews[1].selected.version: "no",
                       reviews[4].selected.version: "yes"}}  # fmt: skip
    head = {
        "revision": 1, "status": "reviewed", "author": "a@example.org",
        "created_at": datetime(2025, 11, 1, tzinfo=UTC),
        "event": {
            "type": "amended", "affected_work": WORK, "asserting_work": A, "scope": "explicit_nodes",
            "locators": ["sec_3"], "date_from": JULY, "precision": "day",
            "evidence": {"url": "https://www.nass.gov.ng/permit-amendment.pdf", "locator": None, "quote": None},
            "change": {"effect": "words_amended", "asserting_citation": "Permit (Amendment) Act 2025",
                       "asserting_provision": "s. 1"},
        },
    }  # fmt: skip
    report = legal_changes.publish(store.engine, {EVENT: head}, {}, {}, set(), answers=answers)
    assert not report["quarantined"] and report["changes"]["added"] == 1, report
    return report


def served(client, path, **params):
    answer = client.get(path, params=params)
    assert answer.status_code == 200, answer.text
    return answer


def test_the_reviewed_change_is_a_real_row_answered_for_each_edition(store, editions):
    client, reviews = editions
    recorded(store, reviews)
    page = served(client(), URL + "/legal-changes").json()
    [change] = page["items"]
    answers = {t["version_id"]: t["in_this_text"] for t in change["texts"]}
    assert answers == {
        reviews[0].selected.version: "no",  # the original, first language
        reviews[4].selected.version: "yes",  # the October consolidation
        reviews[1].selected.version: "unknown",  # the second language was never answered "no" by its hash
    } or answers[reviews[1].selected.version] in ("no", "unknown")
    assert answers[reviews[0].selected.version] == "no" and answers[reviews[4].selected.version] == "yes"
    assert change["amending_work_id"] == A and change["effective_from"] == JULY
    # The six cells still read as before with the row in place.
    c = client()
    for day, language, line in (("06-30", "en", ORIGINAL), ("08-01", "fr", FRENCH), ("11-01", "en", OCTOBER)):
        body = served(c, URL + "/text", as_of="2025-" + day, language=language).json()
        assert line in body["canonical_text"] and body["dated_context"]["reviewed_through"] == CUT.isoformat()


@pytest.mark.parametrize("how", ["out of public view", "its text withheld"])
def test_an_amending_law_out_of_public_view_is_named_nowhere_in_the_changes_it_made(
    store, editions, how, tmp_path
):
    """AT11.2: no hidden title, citation or identifier. The change itself stays: a reader must still be
    told the words were changed, on what day and in which part, by a later law that is not named."""
    client, reviews = editions
    recorded(store, reviews)
    corpus = store.load()
    rights = next(r for r in corpus.rights if r.source_id == A)
    if how == "out of public view":
        rights.metadata_public = False
    else:
        rights.approved_content_hashes, rights.approved_versions = [], []
    store.save(corpus)
    c = client()
    page = served(c, URL + "/legal-changes")
    [change] = page.json()["items"]
    assert change["effect"] == "words_amended" and change["affected_locators"] == ["sec_3"]
    assert change["effective_from"] == JULY and page.json()["total"] == 1
    if how == "its text withheld":  # its record is still public: it is named, as any catalogued law is
        assert change["amending_work_id"] == A
        return
    for field in ("amending_work_id", "amending_anchor_id", "amending_citation", "amending_provision",
                  "evidence_url"):  # fmt: skip
        assert change[field] is None, field
    assert (
        A not in page.text and "Permit (Amendment)" not in page.text and "nass.gov.ng/permit" not in page.text
    )
    # The same on the developer API and wherever a read of the changed part is qualified.
    from api.v1 import create_v1_app

    api = TestClient(create_v1_app(store, tmp_path, lambda: []))
    listed = api.get(f"/sources/{WORK}/legal-changes")
    assert listed.status_code == 200 and A not in listed.text and "Permit (Amendment)" not in listed.text
    record = api.get(f"/sources/{WORK}")
    assert record.status_code == 200 and "Permit (Amendment)" not in record.text and A not in record.text
    # The reader is still told that the part was changed and when.
    assert JULY in listed.text and record.json()["changes_summary"]["total"] == 1


@pytest.mark.parametrize(
    "day,version,passage", [("06-30", 0, "sec_3"), ("08-01", 0, "sec_3"), ("11-01", 4, "sec_8")]
)
def test_the_machine_surfaces_give_the_same_words_with_the_change_told_or_no_dated_claim(
    store, editions, tmp_path, day, version, passage
):
    """AT11.3: the API and the assistant tools read the passage a day's reader is shown, byte for byte.
    Neither calls it the wording of that day: where the edition lacks the change, the change goes with it."""
    from api.main import create_app
    from api.v1 import create_v1_app

    client, reviews = editions
    recorded(store, reviews)
    pin = reviews[version].selected
    shown = served(
        client(), URL + "/passage", as_of="2025-" + day, version=pin.version, anchor=pin.anchor
    ).json()
    api = served(TestClient(create_v1_app(store, tmp_path, lambda: [])), f"/anchors/{pin.anchor}",
                 as_of="2025-" + day).json()  # fmt: skip
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "get_anchor", "arguments": {"anchor_id": pin.anchor, "as_of": "2025-" + day}}}  # fmt: skip
    result = TestClient(create_app(store=store)).post("/mcp", json=call).json()["result"]
    tool = json.loads(result["content"][0]["text"])
    for said in (api, tool):
        for field in ("text", "locator", "version_id", "content_hash", "span_hash", "citation"):
            assert said[field] == shown[field], field
        assert said["locator"] == passage and "dated_context" not in said
        changes = said.get("unapplied_changes") or []
        if version == 0:  # the original lacks the change, whichever day is asked
            [change] = changes
            assert change["effective_from"] == JULY and change["in_this_text"] == "no"
            assert change["timing"] == ("prospective" if day == "06-30" else "in_effect")
            assert any(change["statement"] in warning for warning in said["warnings"])
        else:
            assert changes == []
