"""An older migration refuses the way back once data it would lose exists (W17; owner, 25 December 2026).

0073 keeps merged IDs for good, 0075 binds a quote to the version it was taken from, 0083 pauses webhook
attachments that would keep a withdrawn text. Each goes back freely while it holds nothing of its own, and
refuses, with words that say what to do, once it does."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine

from changes.record import namespace

pytestmark = pytest.mark.postgres


def at(engine, revision):
    """The database as it stood at ``revision``, come back to from the head."""
    migrate(engine)  # nothing to do on a database already at the head
    back(engine, revision)


def back(engine, revision):
    config = Config("alembic.ini")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, revision)


def version(engine):
    with engine.connect() as conn:
        return conn.scalar(text("SELECT version_num FROM alembic_version"))


def qualified(conn, schema, table):
    return namespace(conn).qualified(conn, schema, table)


def test_a_merged_id_kept_nowhere_else_stops_the_way_back(pg_engine):
    at(pg_engine, "0073")
    with pg_engine.begin() as conn:
        table = qualified(conn, "corpus", "merged_identity")
        conn.execute(
            text(f"INSERT INTO {table} (work_id, merged_into) VALUES ('ng-example-old', 'ng-example')")
        )
    with pytest.raises(RuntimeError, match="1 merged IDs are kept only in corpus.merged_identity"):
        back(pg_engine, "0072")
    assert version(pg_engine) == "0073"
    with pg_engine.connect() as conn:
        assert conn.scalar(text(f"SELECT count(*) FROM {qualified(conn, 'corpus', 'merged_identity')}")) == 1


def test_with_no_merged_id_of_its_own_the_way_back_is_open(pg_engine):
    at(pg_engine, "0072")
    assert version(pg_engine) == "0072"


CITATION = """INSERT INTO {table} (citation_id, citing_work, citing_locator, citing_pinpoint, citing_order,
cited_work, printed, quote, evidence_url, extraction, review_state, reviewed_by, reviewer_role, reviewed_at,
source_version_id) VALUES ('cit_00000000-0000-4000-8000-000000000001', 'ng-example-a', 'para_1', '[1]', 0,
'ng-example-b', 'Example v Example', 'As was held.', 'https://example.org/a', 'manual', 'reviewed',
'A Reviewer', 'owner', statement_timestamp(), {version})"""


@pytest.mark.parametrize("bound", [True, False])
def test_a_quote_bound_to_its_version_stops_the_way_back(pg_engine, bound):
    at(pg_engine, "0075")
    with pg_engine.begin() as conn:
        table = qualified(conn, "corpus", "citation")
        conn.execute(text(CITATION.format(table=table, version="'ng-example-a-v1'" if bound else "NULL")))
    if not bound:
        back(pg_engine, "0074")
        assert version(pg_engine) == "0074"
        return
    with pytest.raises(RuntimeError, match="1 rows of corpus.citation name the version"):
        back(pg_engine, "0074")
    assert version(pg_engine) == "0075"
    with pg_engine.connect() as conn:
        assert conn.scalar(text(f"SELECT source_version_id FROM {table}")) == "ng-example-a-v1"


def test_a_paused_webhook_attachment_stops_the_way_back(pg_engine):
    at(pg_engine, "0083")
    with pg_engine.begin() as conn:
        attachments = qualified(conn, "accounts", "webhook_endpoint_watch")
        assert conn.scalar(text(f"SELECT count(*) FROM {attachments}")) == 0
    # Nothing paused: the way back is open, and forward again.
    back(pg_engine, "0082")
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0083")
        # A paused attachment, with the rows it hangs from: checks on those are not what is tested here.
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                f"INSERT INTO {attachments} (endpoint_id, watch_id, paused_at, paused_reason)"
                " VALUES ('whe_example', 'wat_example', statement_timestamp(), 'withdrawal_required')"
            )
        )
    with pytest.raises(RuntimeError, match="1 webhook attachments are paused"):
        back(pg_engine, "0082")
    assert version(pg_engine) == "0083"
