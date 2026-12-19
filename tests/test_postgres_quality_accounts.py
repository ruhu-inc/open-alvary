import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_privacy import accounts as accounts
from test_postgres_privacy import person

from accounts import privacy
from changes.watches import Watches
from demo.quality.accounts import drain, install, reconcile, scope
from demo.quality.continuity import Closed, Ledger

pytestmark = pytest.mark.postgres


def test_real_closure_and_suppression_survive_receipt_loss(accounts, tmp_path):
    user, org = person(accounts, "example")
    api = accounts.create_key(user, org, kind="personal", name="example")["secret"]
    session, _ = accounts.create_session(user, second_factor=False)
    watches = Watches(accounts)
    watches.create(user, org, {"name": "Example", "filters": {"type": ["withdrawal"]}})
    with accounts.engine.begin() as conn:
        token = watches.issue_token(conn, user, None)
    install(accounts)
    log = Ledger(tmp_path / "independent.db", create=True)
    watches.unsubscribe(token)
    assert not watches.preferences(user)["email_on"]
    privacy.close_account(accounts, user)
    with pytest.raises(Closed):
        reconcile(accounts, log, log.snapshot().head)

    def crash():
        raise ConnectionError("Acknowledgement lost")

    with pytest.raises(ConnectionError):
        drain(accounts, log, after_append=crash)
    assert log.snapshot().head[0] == 1
    total = drain(accounts, log)
    assert total >= 6 and drain(accounts, log) == 0
    p = reconcile(accounts, log, log.snapshot().head)
    assert p.floors == {"account": total}
    assert {d for d, _ in p.blocked} == {"account", "subscription"}
    with accounts.engine.connect() as conn:
        q, _ = scope(accounts, conn)
        recorded = conn.execute(text(f"SELECT action FROM {q}")).scalars().all()
        assert {"close", "revoke_key", "opt_out", "suppress", "remove_role"} <= set(recorded)
    raw = log.path.read_bytes()
    for private in [user, api, token, session, "example@example.org"]:
        assert private.encode() not in raw


def test_rollback_leaves_no_denial_or_allocator_gap(accounts, tmp_path):
    user, _ = person(accounts, "test")
    install(accounts)
    with accounts.engine.connect() as conn:
        conn.execute(
            text(f"UPDATE {accounts._t(conn, 'person')} SET state='suspended' WHERE id=:id"), {"id": user}
        )
        conn.rollback()
    log = Ledger(tmp_path / "independent.db", create=True)
    assert drain(accounts, log) == 0
    assert not reconcile(accounts, log, log.snapshot().head).floors


def test_pre_denial_clone_loses_credentials_and_delivery_after_reset(accounts, tmp_path):
    from dataclasses import make_dataclass

    from test_postgres_recovery import snapshot

    from accounts.store import Accounts
    from demo.quality.accounts import fence_restored_clone

    user, org = person(accounts, "reset")
    accounts.create_key(user, org, kind="personal", name="old")
    accounts.create_session(user, second_factor=False)
    watches = Watches(accounts)
    with accounts.engine.begin() as conn:
        token = watches.issue_token(conn, user, None)
    install(accounts)
    log = Ledger(tmp_path / "only-independent.db", create=True)
    fixture = make_dataclass("Clone", ["engine", "ns"])(accounts.engine, accounts.namespace)
    with snapshot(fixture) as copied:
        clone = Accounts(copied.engine, accounts.namespace, key_pepper=b"k" * 32)
        watches.unsubscribe(token)
        privacy.close_account(accounts, user)
        latest = drain(accounts, log)
        with pytest.raises(Closed):
            fence_restored_clone(clone, log, (0, "missing"))
        p = fence_restored_clone(clone, log, log.snapshot().head)
        assert p.floors["account"] > latest
        with clone.engine.connect() as conn:
            for table in ("console_session", "api_key", "client_grant"):
                assert not conn.scalar(
                    text(f"SELECT count(*) FROM {clone._t(conn, table)} WHERE revoked_at IS NULL")
                )
            assert (
                conn.scalar(text(f"SELECT state FROM {clone._t(conn, 'person')} WHERE id=:id"), {"id": user})
                == "closed"
            )
            assert (
                conn.scalar(
                    text(f"SELECT email_on FROM {clone._t(conn, 'notification_pref')} WHERE person_id=:id"),
                    {"id": user},
                )
                is False
            )
        assert fence_restored_clone(clone, log, p.head).head == p.head

        from datetime import UTC, datetime, timedelta

        from test_postgres_privacy import Deleter

        with accounts.engine.connect() as source, clone.engine.connect() as recovered:
            query = text(f"SELECT closed_at FROM {accounts._t(source, 'person')} WHERE id=:id")
            assert source.scalar(query, {"id": user}) == recovered.scalar(query, {"id": user})
        due = datetime.now(UTC) + timedelta(days=31)
        assert privacy.purge(clone, None, now=due)["provider_pending"] == 1
        assert privacy.purge(clone, Deleter(), now=due)["accounts"] == 1
        assert drain(clone, log) > 0
