"""S1 Slice 2 on PostgreSQL: the grant by version on every read path (AR21, POL-T21).

Phase A names the versions a record grants and rights.policy.decide holds every read that goes through it
to that list. Phase B (migration 0074) holds the gate columns' counts and "has a text" answers to it too.
"""

import pytest
from fastapi.testclient import TestClient
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import UNITS
from test_postgres_unapplied_changes import store as store  # noqa: F401
from test_v1_text import WORK, publish_act

from api.store import tables
from api.v1 import create_v1_app

pytestmark = pytest.mark.postgres


def unnamed_twin(store):
    """A published version, and another with its words that no run served: never named in the grant."""
    _, a, _ = publish_act(store, UNITS)
    b = a.model_copy(update={"id": "ver_" + "e" * 32})
    with store.engine.begin() as conn:
        conn.execute(
            tables["versions"]
            .insert()
            .values(id=b.id, source_id=WORK, language=b.language, payload=b.model_dump(mode="json"))
        )
    return a, b


def test_a_version_the_record_does_not_name_is_not_served(store, tmp_path):
    a, b = unnamed_twin(store)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert client.get(f"/versions/{a.id}/text").status_code == 200
    assert client.get(f"/versions/{b.id}/text").status_code == 404
    assert [v["id"] for v in client.get(f"/sources/{WORK}/versions").json()["items"]] == [a.id]


def test_the_gates_count_only_named_versions_as_decide_does(store):
    """Phase B (migration 0074): the counts and "has a text" answers from the gate columns agree with
    rights.policy.decide on a record that names its versions; one it does not name is not counted."""
    from datetime import UTC, datetime

    from api.repositories import LegacyRepository
    from rights.policy import decide

    a, b = unnamed_twin(store)
    now = datetime.now(UTC)
    corpus = store.load()
    record = next(r for r in corpus.rights if r.source_id == WORK)
    assert [
        v.id for v in corpus.versions if v.source_id == WORK and decide(record, v, now=now).full_text
    ] == [a.id]
    with store.engine.connect() as conn:
        repository = LegacyRepository(conn)
        assert repository.published_counts(now)["ng"] == (1, 1)
        assert repository.readable_among([WORK], now) == {WORK}
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == WORK).approved_versions = [b.id]  # only the unserved twin
    store.save(corpus)
    with store.engine.connect() as conn:
        assert LegacyRepository(conn).published_counts(now)["ng"] == (1, 1)


def test_a_version_refused_by_name_is_withdrawn_as_a_correction(store):
    """AG-S1S2A-01: its own grant was taken back while the rights record stands, so the withdrawal says
    correction, as it does when a hash leaves; not rights_changed."""
    from changes.record import _withdrawn_because

    a, b = unnamed_twin(store)
    with store.engine.connect() as conn:
        assert _withdrawn_because(conn, WORK, b.id) == "correction"
        assert _withdrawn_because(conn, WORK, a.id) == "rights_changed"  # still granted: not a correction


def test_before_migration_0074_the_catalogue_reads_the_records_instead_of_the_gates(store):
    """Without gate_granted the gates cannot hold a record to its named versions, so they are not used."""
    from api.repositories import LegacyRepository

    unnamed_twin(store)
    with store.engine.begin() as conn:
        conn.execute(__import__("sqlalchemy").text("ALTER TABLE rights DROP COLUMN gate_granted"))
        assert LegacyRepository(conn).published_counts(__import__("datetime").datetime.now()) is None
        conn.rollback()


def test_the_change_list_and_summary_never_borrow_one_texts_label_for_the_others(store, tmp_path):
    """S1 (brief step 5): two texts of one law that cite a part differently. The record's views name no
    one text, so they give the locator, never the label of whichever text happens to come first."""
    from test_postgres_unapplied_changes import change, record

    # Both texts name their whole document with a heading of their own, so either one's label is wrong
    # for the other whichever comes first (AG-S1DONE-03).
    english = [
        {"kind": "heading", "text": "THE EXAMPLE ACT"},
        {"kind": "paragraph", "text": "1. The Fund shall lend."},
    ]
    french = [
        {"kind": "heading", "text": "PARTIE I PRÉLIMINAIRES"},
        {"kind": "paragraph", "text": "1. Le Fonds prête."},
    ]
    publish_act(store, english)
    publish_act(store, french, language="fr", record=False)
    record(store, change("substituted", locators=("document",)))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    [item] = client.get(f"/sources/{WORK}/legal-changes").json()["items"]
    assert item["affected"] == "document"
    assert client.get(f"/sources/{WORK}").json()["changes_summary"]["affected"] == ["document"]


@pytest.mark.fresh_migrations
def test_migration_0076_names_what_each_hash_only_record_served_and_nothing_more(pg_engine):
    """Phase D cutover: a record stored with hashes only is named with exactly the verified versions its
    hashes served, so the strict rule takes nothing down; an unverified twin is not named, and no change
    is announced."""
    from test_postgres import migrate

    from api.store import Store, seed
    from schema.models import SourceVersion

    migrate(pg_engine, "0075")
    store = Store(pg_engine)
    seed(store)
    _, a, _ = publish_act(store, UNITS)
    rejected = a.model_copy(update={"id": "ver_" + "f" * 32, "verification_status": "rejected"})
    with store.engine.begin() as conn:
        conn.execute(tables["versions"].insert().values(id=rejected.id, source_id=WORK, language=rejected.language,
                                                        payload=SourceVersion.model_validate(rejected).model_dump(mode="json")))  # fmt: skip
        # Verified, but with no verifier recorded: its verification is not complete (AG-S1DONE-01).
        unattested = {**a.model_dump(mode="json"), "id": "ver_" + "e" * 32, "content_verifier": None}
        conn.execute(tables["versions"].insert().values(id=unattested["id"], source_id=WORK,
                                                        language=a.language, payload=unattested))  # fmt: skip
        payload = conn.scalar(
            __import__("sqlalchemy").text("SELECT payload FROM rights WHERE source_id = :w"), {"w": WORK}
        )
        payload.pop("approved_versions", None)  # as stored before versions were named
        conn.execute(
            tables["rights"].update().where(tables["rights"].c.source_id == WORK).values(payload=payload)
        )
    events_before = _events(store)
    migrate(pg_engine)
    record = next(r for r in store.load().rights if r.source_id == WORK)
    assert record.approved_versions == [a.id]
    assert _events(store) == events_before


def _events(store):
    from changes.record import namespace

    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        return conn.scalar(__import__("sqlalchemy").text(f"SELECT count(*) FROM {table}"))
