"""Negative decisions survive retries and identify stale workbench copies."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from operations.journal import FileJournal, JournalConflict
from workbench.restrictions import reconcile
from workbench.store import Store, approval, connect, review_denial


def revoke(store, i):
    store.record_approval(
        f"doc-private-{i}",
        0,
        "signer@example.org",
        decision="revoked",
        content_sha256="1" * 64,
        rights_basis="",
        materials={},
        note="sensitive",
    )


def test_rollback_retry_and_missing_revocation(tmp_path, monkeypatch):
    store = Store(connect("sqlite://"))
    stale = Store(connect("sqlite://"))
    log = FileJournal(tmp_path)
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise RuntimeError("rollback")

        patch.setattr(store, "_audit", fail)
        with pytest.raises(RuntimeError, match="rollback"):
            revoke(store, 0)
    with store.engine.connect() as db:
        for table in (review_denial, approval):
            assert not db.scalar(select(func.count()).select_from(table))
    revoke(store, 0)
    assert reconcile(store.engine, log)["pending"] == 1
    append = log.append

    def lost(event):
        append(event)
        raise ConnectionError

    with monkeypatch.context() as patch:
        patch.setattr(log, "append", lost)
        with pytest.raises(ConnectionError):
            reconcile(store.engine, log, deliver=True)
    assert reconcile(store.engine, log)["pending"] == 1
    assert reconcile(store.engine, log, deliver=True)["pending"] == 0
    assert len(log.read()) == 1
    assert not any(raw in log.path.read_text() for raw in ("doc-private", "signer", "sensitive"))
    stale.restrict_after_restore(incident="example")
    with pytest.raises(JournalConflict):
        reconcile(stale.engine, log, deliver=True)
    assert stale.publication_fenced()
    with store.engine.begin() as db:
        db.execute(approval.delete())
    with pytest.raises(JournalConflict, match="decision is missing"):
        reconcile(store.engine, log)


def test_uncovered_legacy_revocation_never_gains_a_receipt(tmp_path):
    store = Store(connect("sqlite://"))
    revoke(store, 0)
    with store.engine.begin() as conn:
        conn.execute(review_denial.delete())
    store.add_operator("private@example.org", "User", {"reviewer", "approver"})
    store.add_operator("private@example.org", "User", {"reviewer"})
    store.deactivate("private@example.org")
    log = FileJournal(tmp_path)
    assert reconcile(store.engine, log, deliver=True) == {
        "pending": 0,
        "uncovered_revocations": 1,
        "review_revisions": 2,
    }
    assert "private" not in log.path.read_text()


@pytest.mark.postgres
def test_concurrent_postgres_decisions_and_real_dispatch(tmp_path, monkeypatch, capsys):
    from postgres_support import database, validated_test_url

    from operations.journal_postgres import PostgresJournal, install
    from workbench import admin
    from workbench.store import _make_schema

    url = validated_test_url()
    namespace = "test_" + uuid4().hex
    with database(url, namespace) as (engine, _), database(url, namespace) as (aux, _):
        _make_schema(engine)
        store = Store(engine)
        install(aux)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: revoke(store, i), range(12)))

        def conn_url(e):
            return e.url.update_query_dict({"options": "-csearch_path=" + namespace}).render_as_string(
                hide_password=False
            )

        monkeypatch.setattr(admin.settings, "load", lambda: None)
        monkeypatch.setenv("ALVARY_REVIEW_DATABASE_URL", conn_url(engine))
        monkeypatch.setenv("ALVARY_REVIEW_JOURNAL_DATABASE_URL", conn_url(aux))

        def command(name):
            return admin.main(
                ["review-denials", name, "--workbench", engine.url.database, "--journal", aux.url.database]
            )

        import json

        with monkeypatch.context() as local:
            local.delenv("ALVARY_REVIEW_JOURNAL_DATABASE_URL")
            assert admin.main(["review-denials", "backlog", "--workbench", engine.url.database]) == 1
            report = json.loads(capsys.readouterr().out)
            assert report.pop("oldest_pending_seconds") >= 0
            assert report == {"status": "pending", "pending": 12}
            with pytest.raises(SystemExit):
                admin.main(["review-denials", "backlog", "--workbench", "wrong"])
        with pytest.raises(SystemExit):
            command("dispatch")
        monkeypatch.setattr("operations.journal_check.cluster_id", lambda engine: engine.url.database)
        assert command("verify") == 1
        assert command("dispatch") == 0
        assert command("dispatch") == 0
        assert command("verify") == 0
        assert admin.main(["review-denials", "backlog", "--workbench", engine.url.database]) == 0
        events = PostgresJournal(aux).read()
        assert [e.revision for _, e in events] == list(range(1, 13))
        assert all(e.revision_domain == "review" for _, e in events)
        assert "doc-private" not in capsys.readouterr().out


def test_damaged_tail_cannot_extend_independent_history(tmp_path):
    store = Store(connect("sqlite://"))
    log = FileJournal(tmp_path)
    for index in range(3):
        revoke(store, index)
    with store.engine.begin() as db:
        db.execute(review_denial.delete().where(review_denial.c.revision == 2))
    with pytest.raises(JournalConflict, match="sequence"):
        reconcile(store.engine, log, deliver=True)
    assert log.read() == []
