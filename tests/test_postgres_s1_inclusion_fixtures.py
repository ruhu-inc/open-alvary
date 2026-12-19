"""Read-side regression guard for Q04.2 (AR05, D4-01): shared-hash answers count as unknown.

Two published editions share identical bytes. A legacy answer keyed only by that hash cannot say
which edition was reviewed, so every reader must count it as unknown for both, never as a yes
borrowed from the twin. The catalogue does this today (retrieval/qualifications.py drops hashes
held by more than one version). S1 changes the writer; these tests keep the readers honest while
it does, and they must still pass after S1 migrates unattributed answers to unknown.
"""

import pytest
from fastapi.testclient import TestClient
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import UNITS, change, record
from test_postgres_unapplied_changes import store as store  # noqa: F401
from test_v1_text import WORK, publish_act

from api.store import tables
from api.v1 import create_v1_app

pytestmark = pytest.mark.postgres


def twins(store):
    """Edition A, published, and edition B: another version id with identical bytes and hash."""
    _, a, nodes = publish_act(store, UNITS)
    b = a.model_copy(update={"id": "ver_" + "b" * 32})
    with store.engine.begin() as conn:
        conn.execute(
            tables["versions"]
            .insert()
            .values(id=b.id, source_id=WORK, language=b.language, payload=b.model_dump(mode="json"))
        )
    return a, b, nodes


def test_fixture_control_both_editions_are_listed_with_the_same_hash(store, tmp_path):
    """Positive control for the fixture itself: it must really build two same-hash editions."""
    a, b, _ = twins(store)
    record(store, change("substituted", in_texts={a.content_hash: "yes"}))
    page = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/sources/{WORK}/legal-changes").json()
    texts = page["items"][0]["texts"]
    assert {t["version_id"] for t in texts} == {a.id, b.id}
    assert {t["content_hash"] for t in texts} == {a.content_hash}


def test_hash_keyed_yes_is_unknown_for_both_twins_in_the_change_list(store, tmp_path):
    a, _, _ = twins(store)
    record(store, change("substituted", in_texts={a.content_hash: "yes"}))
    page = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/sources/{WORK}/legal-changes").json()
    assert {t["in_this_text"] for t in page["items"][0]["texts"]} == {"unknown"}


def test_unapplied_header_counts_the_unattributed_change_for_each_twin(store, tmp_path):
    a, b, _ = twins(store)
    record(store, change("substituted", in_texts={a.content_hash: "yes"}))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    for version in (a, b):
        response = client.get(f"/versions/{version.id}/text")
        assert response.headers.get("x-unapplied-changes") == "1", version.id


def test_site_summary_counts_the_unattributed_change_for_each_twin(store, tmp_path):
    from api.site import create_site_app

    a, b, _ = twins(store)
    record(store, change("substituted", in_texts={a.content_hash: "yes"}))
    page = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/legal-changes").json()
    assert {s["version_id"]: s["not_in_text"] for s in page["version_summaries"]} == {a.id: 1, b.id: 1}


def test_retrieval_qualifies_a_passage_in_each_twin(store, tmp_path):
    a, _, _ = twins(store)
    record(store, change("substituted", in_texts={a.content_hash: "yes"}))
    units = (
        TestClient(create_v1_app(store, tmp_path, lambda: []))
        .get("/retrieve", params={"q": "levy payable monthly"})
        .json()["evidence"]
    )
    assert units and all(u.get("unapplied_changes_total") == 1 for u in units if u["locator"] == "sec_2")
