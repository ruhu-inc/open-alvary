"""The assistant reading the service's own catalogue: what it is given is what the website would give it, a
withdrawn text is not among it, and it never takes more than its share of the database's connections."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_v1_text import UNITS, WORK, publish_act, withdraw

from api.ask import library as reading
from api.ask.library import LibraryError, SiteLibrary, StoreLibrary
from api.catalogue import LegacyCatalogue, SourceUnavailable
from api.repositories import LegacyRepository
from api.site import create_site_app
from api.store import Store

pytestmark = pytest.mark.postgres


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def test_its_own_catalogue_gives_what_the_website_gives(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS)
    app = FastAPI()
    app.mount("/site/v1", create_site_app(store, tmp_path))
    site, own = SiteLibrary("", TestClient(app)), StoreLibrary(store)
    assert own.law(WORK) == site.law(WORK) and own.law(WORK).has_text
    assert own.sections(WORK) == site.sections(WORK) and len(own.sections(WORK)) > 1
    assert own.catalogue("example act", "ng") == site.catalogue("example act", "ng") != []
    assert own.links(WORK) == site.links(WORK) and own.reviewed_changes(WORK) == site.reviewed_changes(WORK)
    first = own.search("repaid from salary", "ng")[0]
    assert first.anchor_id == nodes["sec_1"].id and first.citation == own.sections(WORK)[0].citation
    assert first.text in version.canonical_text
    assert own.search("repaid from salary", "rw") == []


def test_a_record_that_is_unknown_or_withdrawn_is_not_there(store, monkeypatch):
    publish_act(store, UNITS)
    own = StoreLibrary(store)
    assert own.law("ng-act-nothing") is None and own.sections("ng-act-nothing") == []
    assert own.sections(WORK) and own.search("repaid from salary", "ng")
    assert own._texts.items  # its words are in memory, and must still not be shown below
    withdraw(store)
    own._kept.seconds = -1  # as when its short while is over
    assert own.sections(WORK) == [] and own.search("repaid from salary", "ng") == []


def test_the_titles_held_are_those_published_with_their_text_or_none_when_too_many(store, monkeypatch):
    publish_act(store, UNITS)
    own = StoreLibrary(store)
    assert [x.id for x in own.titles("ng")] == [WORK] and own.titles("rw") == []
    own._kept.seconds = -1
    monkeypatch.setattr(reading, "MOST_TITLES", 0)
    assert own.titles("ng") == []
    monkeypatch.undo()
    withdraw(store)
    assert own.titles("ng") == []


def test_it_takes_no_more_than_its_share_of_connections(store):
    publish_act(store, UNITS)
    own, lock, held, most = StoreLibrary(store), threading.Lock(), [0], [0]

    def out(*_):
        with lock:
            held[0] += 1
            most[0] = max(most[0], held[0])

    def back(*_):
        with lock:
            held[0] -= 1

    event.listen(store.engine, "checkout", out)
    event.listen(store.engine, "checkin", back)
    with ThreadPoolExecutor(12) as pool:
        assert all(pool.map(lambda n: own.search(f"repaid from salary {n}", "ng"), range(12)))
    assert 1 < most[0] <= reading.READS_AT_ONCE


def test_a_database_that_fails_is_said_to_and_its_error_tells_nothing(store):
    store.engine.dispose()
    broken = Store(store.engine.execution_options())
    with store.engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE sources RENAME TO gone")
    with pytest.raises(LibraryError) as said:
        StoreLibrary(broken).law(WORK)
    assert "sources" not in str(said.value) and WORK not in str(said.value)


def test_one_text_of_a_record_is_read_without_its_others(store, monkeypatch):
    texts = [publish_act(store, UNITS)[1]]
    for year in ("2024", "2025"):
        units = [{**u, "text": u["text"].replace("salary", f"salary in {year}")} for u in UNITS]
        texts.append(publish_act(store, units, record=False)[1])
    assert len({t.content_hash for t in texts}) == 3
    # Read from one file, only the last stays public; approved together, as texts of different files are.
    corpus = store.load()
    corpus.rights[0].approved_content_hashes = tuple(sorted(t.content_hash for t in texts))
    corpus.rights[0].approved_versions = tuple(sorted(t.id for t in texts))  # each is approved by name
    store.save(corpus)
    read, real = [], LegacyRepository.version

    def noted(self, version_id, source_id):
        read.append(version_id)
        return real(self, version_id, source_id)

    monkeypatch.setattr(LegacyRepository, "version", noted)
    for asked in texts:
        with store.engine.begin() as connection:
            version, source, _ = LegacyCatalogue(LegacyRepository(connection)).version(asked.id)
        assert version.canonical_text == asked.canonical_text and source.id == WORK
    assert read == [t.id for t in texts]
    withdraw(store)
    for asked in texts:
        with store.engine.begin() as connection, pytest.raises(SourceUnavailable):
            LegacyCatalogue(LegacyRepository(connection)).version(asked.id)
    assert len(read) == 3


def test_only_published_records_not_the_readers_queries_are_cached(store):
    publish_act(store, UNITS)
    own = StoreLibrary(store)
    assert own.search("repaid from salary", "ng")
    own.catalogue("private search terms", "ng")
    assert "private search terms" not in repr(own._kept.items)
    assert "repaid from salary" not in repr(list(own._kept.items))
