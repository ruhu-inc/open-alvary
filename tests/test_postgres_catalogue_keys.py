"""S2 M7 step 5 on PostgreSQL (AR22, migration 0077): a catalogue row's key columns say what its payload
says, so the bounded reads (Store.load_works, the recheck under the work locks) find every row by them; a
row that does not exist cannot be named; and a merged ID's record is a record in the catalogue."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_citations import ACT, CITED, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import store as store  # noqa: F401

from api.store import RELATIONS, tables

pytestmark = pytest.mark.postgres


def refused(store, sql, params):  # noqa: F811
    with pytest.raises(IntegrityError) as error, store.engine.begin() as conn:
        conn.execute(text(sql), params)
    return error.value.orig.diag.constraint_name


def test_the_migration_names_every_key_api_store_keeps():
    from importlib import import_module

    migration = import_module("migrations.versions.0077_catalogue_keys_match_payloads")
    assert {name: tuple(keys) for name, keys in RELATIONS.items()} == migration.RELATIONS


def test_a_key_column_changed_without_its_payload_is_refused(store):  # noqa: F811
    """The competing writer: the column moved, the payload did not (or the other way round)."""
    case_law(store)
    assert (
        refused(
            store, "UPDATE rights SET source_id = :other WHERE source_id = :w", {"w": ACT, "other": CITED}
        )
        == "rights_keys_match_payload"
    )
    payload = "(payload::jsonb || jsonb_build_object('source_id', CAST(:other AS text)))::json"
    assert (
        refused(
            store, f"UPDATE rights SET payload = {payload} WHERE source_id = :w", {"w": ACT, "other": CITED}
        )
        == "rights_keys_match_payload"
    )
    assert (
        refused(
            store,
            'UPDATE sources SET payload = (payload::jsonb || \'{"id": "x"}\')::json WHERE id = :w',
            {"w": ACT},
        )  # fmt: skip
        == "sources_keys_match_payload"
    )
    assert next(r for r in store.load_works([ACT]).rights if r.source_id == ACT)


def test_a_payload_missing_a_key_is_refused_not_taken_as_a_match(store):  # noqa: F811
    """NULL handling: a payload without source_id gives NULL, which never equals the column."""
    case_law(store)
    assert (
        refused(
            store,
            "UPDATE rights SET payload = (payload::jsonb - 'source_id')::json WHERE source_id = :w",
            {"w": ACT},
        )  # fmt: skip
        == "rights_keys_match_payload"
    )


def test_a_row_naming_a_work_that_does_not_exist_is_refused(store):  # noqa: F811
    case_law(store)
    payload = {"id": "rights-none", "source_id": "ng-no-such-work"}
    with pytest.raises(IntegrityError) as error, store.engine.begin() as conn:
        conn.execute(
            tables["rights"].insert().values(id="rights-none", source_id="ng-no-such-work", payload=payload)
        )
    assert "foreign key" in str(error.value).lower()


def test_a_merged_id_must_name_a_record_in_the_catalogue(store):  # noqa: F811
    from changes.record import namespace

    case_law(store)
    with store.engine.connect() as conn:
        ledger = namespace(conn).qualified(conn, "corpus", "merged_identity")
    sql = f"INSERT INTO {ledger} (work_id, merged_into) VALUES (:w, :k)"
    assert refused(store, sql, {"w": "ng-old-id", "k": "ng-no-such-work"}) == "merged_identity_into_a_record"
    with store.engine.begin() as conn:
        conn.execute(text(sql), {"w": "ng-old-id", "k": ACT})


def test_the_writers_that_change_payloads_keep_their_keys(store, monkeypatch):  # noqa: F811
    """Store.save and the operator's confidential withdrawal (which writes rights payloads directly) pass."""
    from changes import admin

    case_law(store)
    corpus = store.load_works([ACT])
    next(s for s in corpus.sources if s.id == ACT).title = "Retitled"
    store.save(corpus, bounded=True, works=[ACT])
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", ACT]) == 0
    assert not next(r for r in store.load().rights if r.source_id == ACT).metadata_public


@pytest.mark.fresh_migrations
def test_an_existing_row_that_disagrees_stops_the_upgrade_and_changes_nothing(pg_engine):  # noqa: F811
    """A row whose payload disagrees with its keys is never taken for another work's, nor thrown away."""
    from test_postgres import migrate

    from api.store import Store, seed

    migrate(pg_engine, "0076")
    seed(Store(pg_engine))
    with pg_engine.begin() as conn:
        work = conn.scalar(text("SELECT source_id FROM rights ORDER BY id LIMIT 1"))
        conn.execute(
            text("UPDATE rights SET payload = (payload::jsonb || '{\"source_id\": \"elsewhere\"}')::json"
                 " WHERE source_id = :w"),
            {"w": work},
        )  # fmt: skip
    with pytest.raises(IntegrityError):
        migrate(pg_engine)
    with pg_engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0076"
        assert (
            conn.scalar(text("SELECT count(*) FROM rights WHERE payload ->> 'source_id' = 'elsewhere'")) == 1
        )
