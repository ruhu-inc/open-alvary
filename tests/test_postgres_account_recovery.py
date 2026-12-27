"""Exercise the deployed schema and the real journal dispatcher, without pilot helpers."""

from dataclasses import make_dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_privacy import Deleter, person
from test_postgres_privacy import accounts as accounts
from test_postgres_recovery import CrashAfterAppend, snapshot

from accounts import privacy
from accounts.store import Accounts
from changes.watches import Watches
from operations.journal import FileJournal
from rights.journal_delivery import dispatch
from rights.recovery import EpochRefused, open_epoch, recover

pytestmark = pytest.mark.postgres


def test_account_and_publication_revision_one_and_rollback(accounts, tmp_path):
    uid, _ = person(accounts, "separate")
    ns = accounts.namespace
    log = FileJournal(tmp_path)
    with accounts.engine.connect() as conn:
        conn.execute(
            text(f"UPDATE {accounts._t(conn, 'person')} SET state='suspended' WHERE id=:id"), {"id": uid}
        )
        conn.rollback()
    with accounts.engine.begin() as conn:
        conn.execute(
            text(f"UPDATE {accounts._t(conn, 'person')} SET state='suspended' WHERE id=:id"), {"id": uid}
        )
        conn.execute(
            text(
                f"SELECT {ns.qualified(conn, 'policy', 'record_denial')}('publication_deny', ARRAY['example'],false)"
            )
        )
        result = dispatch(conn, ns, log)
        assert result.delivered == 2 and result.pending == 0
    assert {(e.revision_domain, e.revision) for _, e in log.read()} == {("account", 1), ("publication", 1)}
    assert uid not in log.path.read_text()


def test_real_restore_replays_closure_and_fences_old_sessions(accounts, tmp_path):
    uid, org = person(accounts, "restore")
    secret = accounts.create_key(uid, org, kind="personal", name="key")["secret"]
    session, _ = accounts.create_session(uid, second_factor=False)
    watches = Watches(accounts)
    keeper, keeps = person(accounts, "keeper")
    monitors = [
        watches.create(keeper, keeps, {"name": n, "filters": {"q": "levy"}})["id"] for n in ("one", "two")
    ]
    with accounts.engine.begin() as conn:
        token = watches.issue_token(conn, uid, None)
        state = accounts.namespace.qualified(conn, "changes", "feed_state")
        old = conn.scalar(text(f"SELECT epoch FROM {state}"))
    ns = accounts.namespace
    log = FileJournal(tmp_path)
    with snapshot(make_dataclass("Fixture", ["engine", "ns"])(accounts.engine, ns)) as backup:
        # Paused after the backup was taken: the restored copy still holds it as active.
        watches.update(keeper, keeps, monitors[0], {"state": "paused", "revision": 1})
        watches.unsubscribe(token)
        privacy.close_account(accounts, uid)
        with pytest.raises(RuntimeError, match="crash"), accounts.engine.begin() as conn:
            dispatch(conn, ns, CrashAfterAppend(log))
        with accounts.engine.begin() as conn:
            delivered = dispatch(conn, ns, log)
            assert delivered.delivered == log.high_watermark()[0]
            stamp = conn.scalar(
                text(f"SELECT closed_at FROM {accounts._t(conn, 'person')} WHERE id=:id"), {"id": uid}
            )
        events = [e for _, e in log.read() if e.revision_domain == "account"]
        assert any(e.kind == "subscription_deny" for e in events)
        assert all(
            v not in log.path.read_text() for v in (uid, token, secret, session, "restore@example.org")
        )
        restored = Accounts(backup.engine, ns, key_pepper=b"k" * 32)
        from accounts.store import AccountError
        from changes import webhooks, worker

        hooks = webhooks.Webhooks(restored)
        for task in (
            lambda: worker.match(restored),
            lambda: worker.digests(restored, None, ""),
            lambda: worker.enforce_limits(restored, None, ""),
            lambda: webhooks.deliver(restored, hooks, None, ""),
            lambda: hooks.test(uid, org, "unknown"),
            lambda: hooks.verify(uid, org, "unknown"),
            lambda: worker.run(restored, None, "", hooks),
        ):
            with pytest.raises(AccountError, match="paused"):
                task()
        assert restored.resume(session) is None
        assert restored.check_credential({}) == {"ok": False, "code": "temporarily_unavailable"}
        with pytest.raises(AccountError, match="paused"):
            restored.create_session(uid, second_factor=False)
        result = recover(backup.engine, ns, log, None, "Restore rehearsal", restored=True)
        with backup.engine.connect() as conn:
            assert restored._permitted(conn)
        assert result.predicate["account_recovery"]["mode"] == "restricted"
        with pytest.raises(EpochRefused, match="pending"):
            open_epoch(backup.engine, ns, log)
        with backup.engine.begin() as conn:
            # Every restored monitor waits for its owner, the one never paused too (M11 T9).
            held = conn.execute(
                text(f"SELECT id, state, paused_at IS NOT NULL FROM {restored._t(conn, 'watch')}")
            ).all()
            assert sorted(held) == sorted((m, "paused", True) for m in monitors)
            assert conn.scalar(text(f"SELECT epoch FROM {state}")) != old
            assert (
                conn.scalar(
                    text(f"SELECT closed_at FROM {restored._t(conn, 'person')} WHERE id=:id"), {"id": uid}
                )
                == stamp
            )
            for table in ("api_key", "console_session", "client_grant", "admin_key"):
                assert (
                    conn.scalar(
                        text(f"SELECT count(*) FROM {restored._t(conn, table)} WHERE revoked_at IS NULL")
                    )
                    == 0
                )
            assert (
                conn.scalar(
                    text(
                        f"SELECT email_on FROM {restored._t(conn, 'notification_pref')} WHERE person_id=:id"
                    ),
                    {"id": uid},
                )
                is None
            )
            assert (
                conn.scalar(
                    text(
                        f"SELECT count(*) FROM {restored._t(conn, 'unsubscribe_token')} WHERE person_id=:id"
                    ),
                    {"id": uid},
                )
                == 0
            )
            assert dispatch(conn, ns, log).pending == 0
        open_epoch(backup.engine, ns, log)
        from rights.recovery import RecoveryRequired

        with pytest.raises(RecoveryRequired, match="active instance"):
            recover(backup.engine, ns, log, None, "Unfenced", restored=True)
        assert privacy.purge(restored, Deleter(), now=datetime.now(UTC) + timedelta(days=31))["accounts"] == 1
        with backup.engine.begin() as conn:
            assert dispatch(conn, ns, log).pending == 0
        revisions = [e.revision for _, e in log.read() if e.revision_domain == "account"]
        assert revisions == list(range(1, len(revisions) + 1))


def test_clean_publication_checkpoint_with_populated_accounts_remains_clean(accounts, tmp_path):
    from rights.recovery import close_epoch

    log = FileJournal(tmp_path)
    ns = accounts.namespace
    recover(accounts.engine, ns, log, None, "Set up isolated source")
    open_epoch(accounts.engine, ns, log)
    uid, _ = person(accounts, "clean")
    session, _ = accounts.create_session(uid, second_factor=False)
    close_epoch(accounts.engine, ns, log)
    seq, chain = log.high_watermark()
    checkpoint = {"journal_sequence": seq, "journal_chain": chain}
    with snapshot(make_dataclass("Source", ["engine", "ns"])(accounts.engine, ns)) as backup:
        result = recover(backup.engine, ns, log, checkpoint, "Clean rehearsal", restored=True)
        assert result.decision == "continuity_verified", result.predicate
        assert result.predicate["account_recovery"]["mode"] == "restricted"
        assert result.predicate["account_recovery"]["continuity_verified"] is False
        assert Accounts(backup.engine, ns).resume(session) is None
        with backup.engine.connect() as conn:
            table = ns.qualified(conn, "policy", "recovery_floor")
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def test_missing_closure_cannot_be_undone_by_an_ordinary_operator(accounts, tmp_path):
    from sqlalchemy.exc import DBAPIError

    from accounts.access_admin import AccessAdmin, Action
    from accounts.store import AccountError

    log = FileJournal(tmp_path)
    ns = accounts.namespace
    uid, org = person(accounts, "unreported")
    with snapshot(make_dataclass("Source", ["engine", "ns"])(accounts.engine, ns)) as backup:
        # A disaster intervenes after closing, before dispatch reaches the journal.
        privacy.close_account(accounts, uid)
        recover(backup.engine, ns, log, None, "Restore before dispatch", restored=True)
        restored = Accounts(backup.engine, ns)
        admin = AccessAdmin(restored)
        request = Action("operator@example.org", "Routine reactivation", "case 45")
        for restore, target in ((admin.set_person, uid), (admin.set_organisation, org)):
            with pytest.raises(AccountError, match="reconciliation"):
                restore(request, target, "restore")
        for name, target in (("person", uid), ("organisation", org)):
            with pytest.raises(DBAPIError, match="Reconcile"), backup.engine.begin() as db:
                db.execute(
                    text(f"UPDATE {restored._t(db, name)} SET state='active' WHERE id=:id"), {"id": target}
                )
        # New account access isn't held back by old uncertainty.
        fresh, _ = person(restored, "after")
        admin.set_person(request, fresh, "suspend")
        admin.set_person(request, fresh, "restore")


@pytest.mark.parametrize("existing", [False, True])
def test_bounce_suppression_is_durable_without_a_second_opt_out(accounts, tmp_path, existing):
    uid, _ = person(accounts, "delivery")
    watches = Watches(accounts)
    if existing:
        with accounts.engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {accounts._t(conn, 'notification_pref')}(person_id,email_on) VALUES (:p,true)"
                ),
                {"p": uid},
            )
    for _ in range(2):
        assert watches.mail_event("bounce", ["delivery@example.org"]) == 1
    pref = watches.preferences(uid)
    assert pref["bounced"] and pref["email_on"]
    log = FileJournal(tmp_path)
    with accounts.engine.begin() as conn:
        assert dispatch(conn, accounts.namespace, log).pending == 0
    events = [e for _, e in log.read() if e.affected[0] == "email.bounce"]
    assert len(events) == 1 and events[0].kind == "subscription_deny"
    assert events[0].revision_domain == "account"
    assert uid not in log.path.read_text() and "delivery@example.org" not in log.path.read_text()


def test_overdue_account_purge_requires_provider_and_recovery_before_reopening(accounts, tmp_path):
    ns = accounts.namespace
    uid, org = person(accounts, "past")
    log = FileJournal(tmp_path)
    with snapshot(make_dataclass("Fixture", ["engine", "ns"])(accounts.engine, ns)) as backup:
        stamp = datetime.now(UTC) - privacy.CLOSED_KEPT - timedelta(minutes=1)
        with accounts.engine.begin() as conn:
            # Mirror the sole-owner closure transaction with a backdated clock.
            accounts._delete_organisation(conn, org, ("system", "test"))
            conn.execute(
                text(f"UPDATE {accounts._t(conn, 'person')} SET state='closed',closed_at=:stamp WHERE id=:p"),
                {"p": uid, "stamp": stamp},
            )
            assert dispatch(conn, ns, log).pending == 0
        restored = Accounts(backup.engine, ns, key_pepper=b"k" * 32)
        result = recover(backup.engine, ns, log, None, "Replay overdue closure", restored=True)
        assert result.predicate["account_recovery"]["overdue_erasure"]
        with backup.engine.begin() as conn:
            assert not restored._permitted(conn)
            assert dispatch(conn, ns, log).pending == 0
        assert privacy.purge(restored, Deleter(ok=False))["provider_pending"] == 1
        with pytest.raises(EpochRefused, match="overdue"):
            open_epoch(backup.engine, ns, log)
        assert privacy.purge(restored, Deleter(), now=stamp + privacy.CLOSED_KEPT)["accounts"] == 1
        with backup.engine.begin() as conn:
            assert dispatch(conn, ns, log).pending == 0
        with pytest.raises(EpochRefused, match="Repeat fenced recovery"):
            open_epoch(backup.engine, ns, log)
        clean = recover(backup.engine, ns, log, None, "Confirm erasure", restored=True)
        assert not clean.predicate["account_recovery"]["overdue_erasure"]
        with backup.engine.begin() as conn:
            assert restored._permitted(conn)
            assert dispatch(conn, ns, log).pending == 0
        open_epoch(backup.engine, ns, log)


def test_a_paused_monitor_reaches_the_independent_journal_once(accounts, tmp_path):
    """M11 T9: a pause is a restriction its owner chose, kept with the others."""
    uid, org = person(accounts, "pauser")
    watches, ns, log = Watches(accounts), accounts.namespace, FileJournal(tmp_path)
    watch = watches.create(uid, org, {"name": "Levies", "filters": {"q": "levy"}})
    for state in ("paused", "paused", "active"):
        watches.update(uid, org, watch["id"], {"state": state})
    with accounts.engine.begin() as conn:
        dispatch(conn, ns, log)
    [event] = [e for _, e in log.read() if e.affected[0] == "watch.pause"]
    assert event.kind == "subscription_deny" and event.revision_domain == "account"
    assert all(value not in log.path.read_text() for value in (uid, org, watch["id"], "Levies"))


def test_scope_changes_reach_the_independent_journal_once(accounts, tmp_path):
    from test_postgres_watches import grant

    from accounts.ids import new_id

    uid, org = person(accounts, "narrow")
    accounts.create_key(uid, org, kind="personal", name="restricted")
    grant(accounts, org, "developer")
    ns, log = accounts.namespace, FileJournal(tmp_path)
    with accounts.engine.begin() as db:

        def table(name):
            return accounts._t(db, name)

        db.execute(
            text(
                f"INSERT INTO {table('invitation')} (id,organisation_id,email,role,invited_by)"
                " VALUES (:id,:org,'invite@example.org','viewer',:by)"
            ),
            dict(id=new_id("inv"), org=org, by=uid),
        )
        dispatch(db, ns, log)
        before = len(log.read())
        for _ in range(2):
            db.execute(
                text(
                    f"""UPDATE {table("project")} SET restrictions=jsonb_build_object('classes',ARRAY['rest'])"""
                )
            )
            db.execute(text(f"UPDATE {table('api_key')} SET classes=ARRAY['rest']"))
            db.execute(text(f"UPDATE {table('invitation')} SET state='void', ended_at=statement_timestamp()"))
            db.execute(text(f"UPDATE {table('entitlement')} SET state='revoked'"))
        dispatch(db, ns, log)
    events = [e for _, e in log.read()[before:]]
    assert len(events) == 4
    assert {e.affected[0] for e in events} == {
        "project.restrict",
        "api_key.restrict",
        "invitation.restrict",
        "entitlement.restrict",
    }
    assert all(e.kind == "account_deny" and e.revision_domain == "account" for e in events)
    assert all(value not in log.path.read_text() for value in (uid, org, "invite@example.org"))
