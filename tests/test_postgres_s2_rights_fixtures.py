"""S1 Slice 2 on PostgreSQL: the grant by version on every read path (AR21, POL-T21).

Phase A names the versions a record grants and rights.policy.decide holds every read that goes through it
to that list. The gate columns of migration 0045 still read the hash only, so a count taken from them can
name a version decide refuses: Phase B. That test is strict-xfail until then.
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
PHASE_B = pytest.mark.xfail(strict=True, reason="S1 Slice 2 Phase B: SQL gates still grant by hash")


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


@PHASE_B
def test_the_published_counts_count_only_named_versions(store):
    from datetime import UTC, datetime

    from api.repositories import LegacyRepository

    unnamed_twin(store)
    with store.engine.connect() as conn:
        counts = LegacyRepository(conn).published_counts(datetime.now(UTC))
    assert counts["ng"] == (1, 1)
