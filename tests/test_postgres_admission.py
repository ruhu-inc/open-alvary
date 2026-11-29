"""ACS-05 admission primitive: debits, refill, rollback, leases and concurrency races."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_policy import foundation as foundation

from api.admission import AdmissionStore, AdmissionUnavailable
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres


def request(capacity=3, refill=60, concurrency=10, global_limit=100, key="ip:a"):
    return {
        "buckets": [{"key": key, "capacity": capacity, "refill_per_minute": refill}],
        "concurrency": [{"key": key, "limit": concurrency}, {"key": "global:all", "limit": global_limit}],
        "lease_seconds": 30,
    }


@pytest.fixture
def store(pg_engine):
    migrate(pg_engine)
    with pg_engine.connect() as conn:
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return AdmissionStore(pg_engine, ns)


def tokens(store, key="ip:a"):
    with store.engine.connect() as conn:
        table = store.namespace.qualified(conn, "policy", "admission_bucket")
        return conn.scalar(text(f"SELECT tokens FROM {table} WHERE scope_key=:k"), {"k": key})


def test_bucket_debits_one_per_admission_and_rejection_debits_nothing(store):
    results = [store.admit(request(refill=0.001)) for _ in range(4)]
    assert [r["admitted"] for r in results] == [True, True, True, False]
    assert results[3]["blocked"] == ["ip:a"] and results[3]["retry_after"] >= 1
    before = tokens(store)
    store.admit(request(refill=0.001))
    assert tokens(store) - before < 0.01  # only refill, never a debit


def test_refill_uses_database_time_and_clock_rollback_removes_nothing(store):
    store.admit(request(capacity=5))
    with store.engine.begin() as conn:
        table = store.namespace.qualified(conn, "policy", "admission_bucket")
        conn.execute(
            text(f"UPDATE {table} SET tokens=0, last_refill_at=statement_timestamp()+interval '1 hour'")
        )
    result = store.admit(request(capacity=5))
    assert not result["admitted"] and tokens(store) == 0  # future refill time: nothing added or removed
    with store.engine.begin() as conn:
        conn.execute(text(f"UPDATE {table} SET last_refill_at=statement_timestamp()-interval '2 seconds'"))
    assert store.admit(request(capacity=5))["admitted"]  # 60/min refill restores ~2 tokens


def test_concurrency_and_global_leases_block_until_release_or_expiry(store):
    first = store.admit(request(concurrency=1))
    blocked = store.admit(request(concurrency=1))
    assert blocked["blocked"] == ["ip:a"] and 1 <= blocked["retry_after"] <= 30
    store.release(first["lease_id"])
    second = store.admit(request(concurrency=1))
    assert second["admitted"]
    other = store.admit(request(key="ip:b", global_limit=1))
    assert other["blocked"] == ["global:all"]
    with store.engine.begin() as conn:
        table = store.namespace.qualified(conn, "policy", "admission_lease")
        conn.execute(text(f"UPDATE {table} SET expires_at=statement_timestamp()-interval '1 second'"))
    assert store.admit(request(key="ip:b", global_limit=1))["admitted"]


def test_an_address_at_its_cap_is_refused_while_others_are_admitted_up_to_the_ceiling(store):
    limits = dict(capacity=100, concurrency=2, global_limit=4)
    held = [store.admit(request(**limits)) for _ in range(2)]
    assert all(lease["admitted"] for lease in held)
    refused = store.admit(request(**limits))
    assert refused["blocked"] == ["ip:a"] and 1 <= refused["retry_after"] <= 30
    others = [store.admit(request(key="ip:b", **limits)) for _ in range(2)]
    assert all(lease["admitted"] for lease in others)
    store.release(held[0]["lease_id"])  # a finished request frees its slot at once
    assert store.admit(request(**limits))["admitted"]


def test_parallel_arrivals_never_exceed_capacity_or_global_ceiling(store):
    with ThreadPoolExecutor(12) as pool:
        results = list(
            pool.map(
                lambda i: store.admit(request(capacity=5, refill=0.001, key=f"ip:{i % 2}", global_limit=6)),
                range(24),
            )
        )
    admitted = [r for r in results if r["admitted"]]
    assert len(admitted) == 6  # global ceiling, though each identity could admit 5
    assert all(set(r["blocked"]) <= {"ip:0", "ip:1", "global:all"} for r in results if not r["admitted"])


def test_invalid_requests_are_rejected(store):
    bad = request()
    bad["lease_seconds"] = 0
    with pytest.raises(AdmissionUnavailable):
        store.admit(bad)


def test_serving_role_may_admit_but_cannot_read_or_edit_admission_state(foundation):
    f = foundation
    with f.as_role("serving") as conn:
        fn = f.name(conn, "policy", "admit")
        result = conn.scalar(text(f"SELECT {fn}(CAST(:r AS jsonb))"), {"r": json.dumps(request())})
        assert result["admitted"]
    with pytest.raises(DBAPIError) as denied, f.as_role("serving") as conn:
        conn.execute(text(f"UPDATE {f.name(conn, 'policy', 'admission_bucket')} SET tokens=1000"))
    assert denied.value.orig.sqlstate == "42501"


def test_real_app_enforces_admission_from_configuration(pg_engine, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import create_app
    from api.store import Store
    from scripts.seed import seed

    migrate(pg_engine)
    seed(Store(pg_engine))
    settings = dict(
        policy_revision="synthetic-1",
        capacity=2,
        refill_per_minute=0.001,
        identity_concurrency=2,
        global_concurrency=4,
        lease_seconds=30,
        queue_size=1,
        queue_deadline_seconds=0.2,
        trusted_proxies=1,
        hmac_secret="ab" * 32,
        db_connections=10,
        operator_reserve=2,
        other_workers=1,
        public_pool_size=5,
        api_replicas=1,
    )
    path = tmp_path / "admission.json"
    path.write_text(json.dumps(settings))
    monkeypatch.setenv("ALVARY_ADMISSION_CONFIG", str(path))
    with pg_engine.connect() as conn:
        monkeypatch.setenv("ALVARY_POLICY_SCHEMA", conn.scalar(text("SELECT current_schema()")))
    client = TestClient(create_app(Store(pg_engine), tmp_path), headers={"X-Forwarded-For": "203.0.113.9"})
    statuses = [client.get("/sources").status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    assert client.get("/healthz").status_code == 200
    limited = client.get("/sources")
    assert limited.headers["Retry-After"] and limited.headers["Cache-Control"] == "no-store"
    assert "items" not in limited.json()


def test_real_app_charges_text_bytes_and_settles_with_the_payload_length(
    pg_engine, tmp_path, monkeypatch, cleared
):
    from fastapi.testclient import TestClient

    from api.main import create_app
    from api.store import Store

    migrate(pg_engine)
    Store(pg_engine).save(cleared)
    mib = 10 * 1024 * 1024
    settings = dict(
        policy_revision="synthetic-1",
        capacity=10,
        refill_per_minute=60,
        identity_concurrency=2,
        global_concurrency=4,
        lease_seconds=30,
        queue_size=1,
        queue_deadline_seconds=0.2,
        trusted_proxies=1,
        hmac_secret="ab" * 32,
        db_connections=10,
        operator_reserve=2,
        other_workers=1,
        public_pool_size=5,
        api_replicas=1,
        byte_limits=dict(
            capacity=mib,
            refill_per_minute=1,
            global_capacity=4 * mib,
            global_refill_per_minute=1,
            emission_lease_seconds=60,
        ),
    )
    path = tmp_path / "admission.json"
    path.write_text(json.dumps(settings))
    monkeypatch.setenv("ALVARY_ADMISSION_CONFIG", str(path))
    with pg_engine.connect() as conn:
        schema = conn.scalar(text("SELECT current_schema()"))
    monkeypatch.setenv("ALVARY_POLICY_SCHEMA", schema)
    client = TestClient(create_app(Store(pg_engine), tmp_path), headers={"X-Forwarded-For": "203.0.113.9"})
    response = client.get(f"/sources/{cleared.sources[0].id}/versions")
    assert response.status_code == 200 and "Test only" in response.text
    with pg_engine.connect() as conn:
        ns = PolicyNamespace(schema)
        rows = conn.execute(
            text(f"SELECT state,settled_bytes FROM {ns.qualified(conn, 'policy', 'byte_reservation')}")
        ).all()
        spent = conn.scalar(
            text(
                f"SELECT spent FROM {ns.qualified(conn, 'policy', 'byte_bucket')} WHERE scope_key='global:bytes'"
            )
        )
    assert rows == [("settled", len(response.content))] and int(spent) == len(response.content)


def test_real_service_admits_the_website_in_its_own_class(pg_engine, tmp_path, monkeypatch):
    """The site class against the real admission function: its keys pass the database's checks,
    its buckets are separate from the API's, and refusals are problem details (MAC-01)."""
    from fastapi.testclient import TestClient

    from api.service import create_service
    from api.store import Store
    from scripts.seed import seed

    migrate(pg_engine)
    seed(Store(pg_engine))
    settings = dict(
        policy_revision="synthetic-1",
        capacity=2,
        refill_per_minute=0.001,
        identity_concurrency=2,
        global_concurrency=4,
        lease_seconds=30,
        queue_size=1,
        queue_deadline_seconds=0.2,
        trusted_proxies=1,
        db_connections=10,
        operator_reserve=2,
        other_workers=1,
        public_pool_size=5,
        api_replicas=1,
    )
    for name, secret in [("ALVARY_ADMISSION_CONFIG", "ab"), ("ALVARY_SITE_ADMISSION_CONFIG", "cd")]:
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({**settings, "hmac_secret": secret * 32}))
        monkeypatch.setenv(name, str(path))
    with pg_engine.connect() as conn:
        monkeypatch.setenv("ALVARY_POLICY_SCHEMA", conn.scalar(text("SELECT current_schema()")))
    client = TestClient(
        create_service(Store(pg_engine), tmp_path), headers={"X-Forwarded-For": "203.0.113.9"}
    )
    assert [client.get("/site/v1/sources").status_code for _ in range(3)] == [200, 200, 429]
    refused = client.get("/site/v1/sources")
    assert refused.json()["code"] == "rate_limited" and refused.headers["Retry-After"]
    # The sitemap draws on the same allowance: it is the one page that reads across the records.
    assert client.get("/sitemap.xml").status_code == 429
    assert client.get("/sitemap-1.xml").status_code == 429
    assert client.get("/sitemap.xml", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 200
    # The website's class spent its own allowance; the API's is untouched.
    assert client.get("/api/sources").status_code == 200
    with pg_engine.connect() as conn:
        table = PolicyNamespace(conn.scalar(text("SELECT current_schema()"))).qualified(
            conn, "policy", "admission_bucket"
        )
        keys = conn.scalars(text(f"SELECT scope_key FROM {table}")).all()
    assert any(k.startswith("site:ip-") for k in keys) and any(k.startswith("ip:") for k in keys)


def test_law_check_session_requests_fit_the_store(store, cleared, pg_engine):
    """Law check's session keys and its issuance bucket (no concurrency, a fractional refill) are
    accepted by the real store, and a session has its own share inside the address ceiling."""
    from dataclasses import replace

    from test_law_check_service import _admission_config

    from api.admission import SessionLimits
    from api.law_check import SESSION_HEADER, LawCheckMCP

    limits = SessionLimits(
        secret=b"k" * 32,
        capacity=2,
        refill_per_minute=1,
        concurrency=2,
        issue_capacity=2,
        issue_per_hour=1,
        lifetime_seconds=3600,
    )
    law_check = LawCheckMCP(
        None, admission_config=replace(_admission_config(capacity=3), sessions=limits), admission_store=store
    )
    scope = {"client": ("203.0.113.9", 1), "headers": []}
    import asyncio

    identity = law_check._identity(scope)
    issued = [asyncio.run(law_check._issue_session(identity)) for _ in range(3)]
    assert issued[0] and issued[1] and issued[2] is None  # two sessions an address, then none
    with_session = law_check._identity(
        {**scope, "headers": [(SESSION_HEADER.lower().encode(), issued[0].encode())]}
    )
    assert with_session["session"]
    request_ = law_check._admission_request(scope, with_session)
    results = [store.admit(request_) for _ in range(3)]
    assert [r["admitted"] for r in results] == [True, True, False]
    assert set(results[2]["blocked"]) == {f"agents:session-{with_session['session']}"}
    # The address still has one left of its ceiling of 3, for a caller without a session.
    other = law_check._admission_request(scope, identity)
    assert store.admit(other)["admitted"] is True
    assert store.admit(other)["admitted"] is False
