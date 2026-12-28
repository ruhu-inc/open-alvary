"""AR24 on PostgreSQL: the last check, and the answer it is of, each read one moment of the catalogue."""

import pytest
from fastapi.testclient import TestClient
from postgres_support import migrate
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_s4_m9d1_keyset import hide

from api import disclosure
from api.catalogue import LegacyCatalogue
from api.repositories import LegacyRepository
from api.store import Store
from api.v1 import create_v1_app

pytestmark = pytest.mark.postgres


def test_two_reads_of_one_check_are_of_one_moment(pg_engine, cleared):  # noqa: F811
    migrate(pg_engine)
    store = Store(pg_engine)
    store.save(cleared)
    source = cleared.sources[0].id
    answer = {"source_id": source, "version_id": "test-version"}
    with pg_engine.begin() as connection:
        catalogue = LegacyCatalogue(LegacyRepository(disclosure.snapshot(connection)))
        first = disclosure.standing(catalogue, answer)
        assert first[source] is True and first["test-version"]
        store.save(hide(store.load(), source))  # committed by another transaction, between the two reads
        assert disclosure.standing(catalogue, answer) == first
        assert connection.scalar(text("SHOW transaction_isolation")) == "repeatable read"
    with pg_engine.begin() as connection:
        catalogue = LegacyCatalogue(LegacyRepository(disclosure.snapshot(connection)))
        assert disclosure.standing(catalogue, answer) == {source: False, "test-version": None}


def test_an_answer_overtaken_by_a_hold_is_not_sent(pg_engine, cleared, tmp_path, monkeypatch):  # noqa: F811
    from test_disclosure import race

    migrate(pg_engine)
    store = Store(pg_engine)
    store.save(cleared)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    source = cleared.sources[0]
    assert client.get(f"/sources/{source.id}").status_code == 200
    race(monkeypatch, lambda: store.save(hide(store.load(), source.id)))
    answer = client.get(f"/sources/{source.id}")
    assert answer.status_code == 503 and source.title not in answer.text
    assert client.get(f"/sources/{source.id}").status_code == 404
