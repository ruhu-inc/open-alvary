"""Positive activation with ordinary PostgreSQL transactions and a second decision store."""

import json
from uuid import uuid4

import pytest
from postgres_support import database, validated_test_url
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_publish import Collection
from test_publish import both_decisions as both_decisions
from test_publish import decisions as decisions
from test_v1_text import UNITS, WORK, catalogue, publish_act, withdraw

from api.store import Conflict, Store, seed
from operations import publish
from operations.activation import Activation, Decisions
from operations.activation_postgres import PostgresDecisions, install

pytestmark = pytest.mark.postgres


@pytest.fixture
def isolated(pg_engine, tmp_path):
    migrate(pg_engine)
    store = Store(pg_engine)
    catalogue(store, WORK, "Example Act, 2023", "en")
    return store, Decisions(tmp_path / "receipts", create=True)


def test_commit_before_exposure_and_retry_after_lost_reply(isolated, monkeypatch):
    store, log = isolated
    candidate = Activation(store.engine, log, uuid4())
    append = log.append

    def lose_reply(key, phase, data):
        if phase == "committed":
            assert not store.load().versions
            append(key, phase, data)
            raise ConnectionError("Lost reply")
        return append(key, phase, data)

    with monkeypatch.context() as during:
        during.setattr(log, "append", lose_reply)
        with pytest.raises(ConnectionError, match="Lost reply"):
            publish_act(candidate, UNITS, record=False)
    assert not store.load().versions
    with pytest.raises(Conflict):
        candidate.finish_prepared()
    assert "aborted" in log.history()[candidate.key]
    # An unsent COMMIT is a proven rollback. A new operation may publish.
    candidate = Activation(store.engine, log, uuid4())
    publish_act(candidate, UNITS, record=False)
    receipt = candidate.finish_prepared()
    corpus = store.load()
    assert log.verify(corpus) == 1
    assert any(e["type"] == "text_version_published" for e in receipt["events"])
    assert candidate.save(corpus) == receipt
    assert candidate.finish_prepared() == receipt
    assert UNITS[0]["text"] not in log.path.read_bytes().decode(errors="ignore")
    corpus.structure[0].end_byte -= 1
    with pytest.raises(Conflict):
        log.verify(corpus)
    with pytest.raises(Conflict):
        candidate.save(corpus)
    withdraw(store)


def test_proven_abort_is_not_a_public_occurrence(isolated, monkeypatch):
    store, log = isolated
    candidate = Activation(store.engine, log, uuid4())
    from changes import record

    def reject(*args, **kwargs):
        raise ValueError("write failed")

    with monkeypatch.context() as during:
        during.setattr(record, "_insert", reject)
        with pytest.raises(ValueError, match="write failed"):
            publish_act(candidate, UNITS, record=False)
    assert set(log.history()[candidate.key]) == {"reserved", "aborted"}
    assert not store.load().versions
    fresh = Activation(store.engine, log, uuid4())
    publish_act(fresh, UNITS, record=False)
    events = log.history()[fresh.key]["committed"]["events"]
    assert [e["reviewed"] for e in events if e["type"] == "text_version_published"] == [1]


def test_commit_ack_lost_and_same_version_returns_again(isolated, monkeypatch):
    store, log = isolated
    original = Activation(store.engine, log, uuid4())
    publish_act(original, UNITS, record=False)
    active = store.load().rights[0].status
    assert original.reconcile() == 1
    returns = []
    for revision in (2, 3):
        withdraw(store)
        proposed = store.load()
        proposed.rights[0].status = active
        restore = Activation(store.engine, log, uuid4())
        append = log.append

        def lose_ack(key, phase, data, append=append):
            if phase == "applied":
                raise ConnectionError("Commit acknowledgement lost")
            append(key, phase, data)

        with monkeypatch.context() as patch:
            patch.setattr(log, "append", lose_ack)
            with pytest.raises(ConnectionError):
                restore.save(proposed)
        receipt = restore.finish_prepared()
        assert receipt == restore.save(proposed)
        assert restore.reconcile() == 1
        [event] = [e for e in receipt["events"] if e["type"] == "text_version_published"]
        assert event["reviewed"] == revision
        returns.append(event)
    assert returns[0]["id"] != returns[1]["id"]
    assert returns[0]["key"] == returns[1]["key"]


def test_recover_exact_opaque_pins_from_rebuilt_copy_without_granting_access(isolated):
    store, log = isolated
    original = Activation(store.engine, log, uuid4())
    _, version, nodes = publish_act(original, UNITS, record=False)
    draft = version.model_copy(update={"id": "ver_rebuilt"})
    ids = {n.id: "nod_" + uuid4().hex for n in nodes.values()}
    alternate = [
        n.model_copy(
            update={
                "id": ids[n.id],
                "version_id": draft.id,
                "parent_id": ids.get(n.parent_id),
                "target_node_id": ids.get(n.target_node_id),
            }
        )
        for n in reversed(list(nodes.values()))
    ]
    withdraw(store)
    recovered, spans = log.recover_ids(version.id, draft, alternate)
    assert recovered == version and {n.locator: n for n in spans} == nodes
    assert store.load().rights[0].status == "RIGHTS_UNDER_REVIEW"
    alternate[0].end_byte -= 1
    with pytest.raises(Conflict, match="Range"):
        log.recover_ids(version.id, draft, alternate)


@pytest.fixture
def same_cluster_pair(pg_engine):
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    with database(validated_test_url(), "test_" + uuid4().hex) as (aux, _):
        authority = install(aux, catalogue=False)
        install(store.engine, catalogue=True, authority=authority)
        yield store, aux


@pytest.fixture
def authorities(same_cluster_pair, monkeypatch):
    # The CI database fixture creates two databases on one server. Only
    # substitute the topology probe for the transaction/recovery scenarios.
    store, aux = same_cluster_pair
    monkeypatch.setattr("operations.journal_check.cluster_id", lambda engine: engine.url.database)
    return store, PostgresDecisions(aux, store.engine)


def test_normal_run_is_atomic_and_denial_does_not_wait_for_journal(
    authorities, tmp_path, both_decisions, monkeypatch
):
    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    result = collection.run(store, activation_log=log)
    assert result["activations"]["rw"]["events"]
    from operations.activation import digest

    by_work = result["activations"]["rw"]["works"]
    assert by_work[digest("rw-law")]["events"]
    assert collection.statuses()["rw-doc"]["text"] == "public"
    repeated = collection.run(store, activation_log=log)["activations"]["rw"]
    assert repeated["replayed"] and repeated["operation"] == result["activations"]["rw"]["operation"]
    assert len(log.history()) == 1
    assert repeated["works"] == by_work
    first = store.load()

    def unavailable():
        raise ConnectionError("decision database down")

    collection.docs["rw-doc"].update(approved=False, decision="revoked")
    with monkeypatch.context() as during:
        during.setattr(log, "history", unavailable)
        with pytest.raises(ConnectionError):
            collection.run(store, activation_log=log)
    assert len(publish._public_reviewed_texts(store.load())) < len(publish._public_reviewed_texts(first))
    Activation(store.engine, log, uuid4()).reconcile()


def test_a_protected_run_publishes_a_records_series_inside_its_activation(
    authorities, tmp_path, both_decisions, monkeypatch
):
    """The series step under protected activation (operations.series): the copy is made in the activation's
    own write, what the workbench gave is part of what the activation commits to, and an unchanged run is
    a replay. The series and the publication are made up."""
    from sqlalchemy import text

    from changes.record import namespace

    store, log = authorities
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    given = {"series": {}, "appearances": [], "confidential": []}
    monkeypatch.setattr("workbench.series.export", lambda review_store: json.loads(json.dumps(given)))
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    first = collection.run(store, activation_log=log)
    assert first["series"]["publications"]["added"] == 0 and "failed" not in first["series"]

    def rows(name, schema="changes"):
        with store.engine.connect() as conn:
            table = namespace(conn).qualified(conn, schema, name)
            return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table}")).mappings()]

    assert [w["kind"] for w in rows("series_window")] == ["start"]
    given["series"]["rw-made-up-gazette"] = {
        "revision": 1, "checked": True, "jurisdiction": "rw", "kind": "gazette", "lifecycle": "active",
        "publisher": None, "languages": ["en"], "numbering_note": None, "duplicate_of": None,
        "names": [{"position": 1, "language": "en", "name": "Made-up Gazette", "role": "current",
                   "used_from": None, "used_to": None}],
        "relations": [],
    }  # fmt: skip
    occurrence = "occ_00000000-0000-4000-a000-000000000001"
    given["appearances"].append(
        {
            "occurrence_id": occurrence, "origin_work": "rw-law", "revision": 1,
            "series_id": "rw-made-up-gazette", "kind": "extra", "scope": None,
            "facts": {"name": "Made-up Gazette", "number": "7"}, "tie_fingerprint": None,
            "evidence": {"document": "rw-doc", "page": 1}, "historic": False, "historic_reason": None,
        }
    )  # fmt: skip
    second = collection.run(store, activation_log=log)
    assert not second["activations"]["rw"]["replayed"]
    assert second["series"]["publications"]["added"] == 1 and "failed" not in second["series"]
    [row] = rows("source_publication", "corpus")
    assert (row["occurrence_id"], row["work_id"]) == (occurrence, "rw-law")
    [route] = rows("change_event_series")
    assert (route["series_id"], route["role"]) == ("rw-made-up-gazette", "current")
    # Nothing new: the same activation, by its receipt, and nothing written again.
    third = collection.run(store, activation_log=log)
    assert third["activations"]["rw"]["replayed"]
    assert len(rows("change_event_series")) == 1 and len(log.history()) == 2


def test_recheck_discards_changed_authority_before_exposure(
    authorities, tmp_path, both_decisions, monkeypatch
):
    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    before = store.load()
    append = log.append

    def racing(key, phase, data):
        append(key, phase, data)
        if phase == "reserved":
            collection.docs["rw-doc"].update(approved=False, decision="revoked")

    monkeypatch.setattr(log, "append", racing)
    with pytest.raises(publish.Refused, match="changed during"):
        collection.run(store, activation_log=log)
    assert store.load().model_dump() == before.model_dump()
    assert "aborted" in next(iter(log.history().values()))


def test_zero_event_witness_repairs_lost_ack_and_detects_detached_journal(authorities, monkeypatch):
    store, log = authorities
    with pytest.raises(Conflict):
        PostgresDecisions(store.engine, store.engine)
    candidate = Activation(store.engine, log, uuid4())
    append = log.append

    def lose(key, phase, data):
        if phase == "applied":
            raise ConnectionError
        append(key, phase, data)

    with monkeypatch.context() as during:
        during.setattr(log, "append", lose)
        with pytest.raises(ConnectionError):
            candidate.save(store.load())
    assert candidate.finish_prepared() == {"events": []}
    candidate.reconcile()
    with pytest.raises(Conflict):
        candidate.abort_reserved()
    with pytest.raises(Conflict):
        with store.engine.connect() as db:
            log.verify_catalogue(db, {})
    with pytest.raises(DBAPIError, match="foreign key"), store.engine.begin() as db:
        db.exec_driver_sql("TRUNCATE oa_activation_commit")
    for engine, stmt in [
        # Exercise the immutable triggers even when the referencing table
        # is included. A single-table truncate is already stopped by the FK.
        (store.engine, "TRUNCATE oa_activation_commit, oa_reading_choice"),
        (log.engine, "DELETE FROM oa_activation_decision"),
    ]:
        with pytest.raises(DBAPIError, match="Immutable"):
            with engine.begin() as db:
                db.exec_driver_sql(stmt)


def test_fenced_abort_stops_an_uncommitted_prepare(authorities, monkeypatch):
    store, log = authorities
    candidate = Activation(store.engine, log, uuid4())
    append = log.append

    def disconnect(key, phase, data):
        if phase == "committed":
            raise ConnectionError
        append(key, phase, data)

    with monkeypatch.context() as during:
        during.setattr(log, "append", disconnect)
        with pytest.raises(ConnectionError):
            candidate.save(store.load())
    candidate.abort_reserved()
    candidate.abort_reserved()
    candidate.reconcile()
    with pytest.raises(Conflict):
        candidate.finish_prepared()


def test_registered_catalogue_cannot_fall_back_after_config_loss(authorities, tmp_path, both_decisions):
    from operations.journal import FileJournal
    from rights.database import PolicyNamespace
    from rights.recovery import RecoveryRequired, open_epoch

    store, log = authorities
    with store.engine.connect() as db:
        ns = PolicyNamespace(db.scalar(text("SELECT current_schema()")))
    (tmp_path / "deny").mkdir()
    journal = FileJournal(tmp_path / "deny")
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    collection.run(store, activation_log=log)
    before = store.load()
    collection.approve("rw-doc", "A new draft.")
    with pytest.raises(Conflict, match="required"):
        collection.run(store)
    assert store.load().model_dump() == before.model_dump()
    with pytest.raises(RecoveryRequired, match="Activation history"):
        open_epoch(store.engine, ns, journal)
    log.append("oa_" + uuid4().hex, "reserved", {})
    with pytest.raises(RecoveryRequired, match="Activation history"):
        open_epoch(store.engine, ns, journal, activation_log=log)


def test_wrong_journal_url_cannot_block_a_recorded_withdrawal(authorities, tmp_path, both_decisions):
    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    collection.run(store, activation_log=connection_url(log.engine))
    count = len(publish._public_reviewed_texts(store.load()))
    collection.docs["rw-doc"].update(approved=False, decision="revoked")
    with pytest.raises(Conflict, match="separate decision database"):
        collection.run(store, activation_log=connection_url(store.engine))
    assert len(publish._public_reviewed_texts(store.load())) < count
    assert len(log.history()) == 1


def test_unreadable_positive_evidence_does_not_veto_a_hold(
    authorities, tmp_path, both_decisions, monkeypatch
):
    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    collection.run(store, activation_log=log)
    count = len(publish._public_reviewed_texts(store.load()))
    collection.docs["rw-doc"]["text_held"] = "Rights review"

    def unreadable(*_):
        raise OSError("missing evidence")

    monkeypatch.setattr(publish, "_activation_inputs", unreadable)
    with pytest.raises(publish.Refused, match="Activation evidence unavailable"):
        collection.run(store, activation_log=log)
    assert len(publish._public_reviewed_texts(store.load())) < count
    assert len(log.history()) == 1


@pytest.mark.parametrize("durable", [False, True])
def test_journal_interruption_releases_catalogue_before_recovery(authorities, monkeypatch, durable):
    store, log = authorities
    candidate = Activation(store.engine, log, uuid4())
    append = log.append

    def interrupt(key, phase, data):
        if phase == "committed":
            if durable:
                append(key, phase, data)
            raise ConnectionError("journal interrupted")
        if phase == "aborted":
            raise ConnectionError("journal offline")
        append(key, phase, data)

    with monkeypatch.context() as patch:
        patch.setattr(log, "append", interrupt)
        with pytest.raises(ConnectionError):
            candidate.save(store.load())
        with store.engine.begin() as conn:
            assert conn.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended('open-alvary:catalogue', 0))")
            )
            assert not conn.scalar(
                text("SELECT EXISTS(SELECT FROM pg_prepared_xacts WHERE gid=:key)"), {"key": candidate.key}
            )
        before = store.load()
        before.rights[0].approved_content_hashes = []
        store.save(before)
        assert not store.load().rights[0].approved_content_hashes
    with pytest.raises(Conflict):
        candidate.reconcile()


def connection_url(engine):
    with engine.connect() as conn:
        name = conn.scalar(text("SELECT current_schema()"))
    return engine.url.update_query_dict({"options": "-csearch_path=" + name}).render_as_string(
        hide_password=False
    )


@pytest.mark.parametrize("after_decision", [False, True])
def test_writer_crash_does_not_strand_emergency_withdrawal(authorities, after_decision, monkeypatch):
    """Exit without Python cleanup while the real catalogue write is still uncommitted."""
    import os
    import subprocess
    import sys

    store, log = authorities
    script = """
import os
from uuid import uuid4
from sqlalchemy import create_engine
from operations.activation import Activation
from operations.activation_postgres import PostgresDecisions
import operations.journal_check as _jc
_jc.cluster_id = lambda e: e.url.database
engine=create_engine(os.environ["TEST_CATALOGUE"])
log=PostgresDecisions(create_engine(os.environ["TEST_JOURNAL"]),engine)
append=log.append
def crash(key,phase,data):
    if phase=="committed":
        if os.environ["AFTER"]=="yes":
            append(key,phase,data)
        os._exit(72)
    return append(key,phase,data)
log.append=crash
candidate=Activation(engine,log,uuid4())
data=candidate.load()
data.sources[0].title="An interrupted change"
candidate.save(data)
"""

    env = os.environ | {
        "TEST_CATALOGUE": connection_url(store.engine),
        "TEST_JOURNAL": connection_url(log.engine),
        "AFTER": "yes" if after_decision else "no",
    }
    assert subprocess.run([sys.executable, "-c", script], env=env, timeout=40).returncode == 72
    with store.engine.begin() as db:
        db.exec_driver_sql("SET LOCAL lock_timeout='2s'")
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue',0))"))
        assert not db.scalar(
            text("SELECT EXISTS(SELECT FROM pg_prepared_xacts WHERE database=current_database())")
        )
    assert store.load().sources[0].title != "An interrupted change"
    withdraw(store)
    assert store.load().rights[0].status == "RIGHTS_UNDER_REVIEW"
    with pytest.raises(Conflict):
        Activation(store.engine, log, uuid4()).reconcile()

    (key,) = log.history()
    recover_interrupted(store, log, key, monkeypatch, after_decision)


def recover_interrupted(store, log, key, monkeypatch, after_decision):
    from operations.activation_admin import main

    monkeypatch.setenv("DATABASE_URL", connection_url(store.engine))
    monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(log.engine))
    pair = ["--catalogue", store.engine.url.database, "--journal", log.engine.url.database]
    args = ["abort-unapplied" if after_decision else "abort-reserved", *pair, "--operation", key]
    with pytest.raises(SystemExit):
        main(args)
    for _ in range(2):
        main([*args, "--writers-stopped"])
    assert "aborted" in log.history()[key]
    main(["verify", *pair, "--writers-stopped"])
    replacement = Activation(store.engine, log, uuid4())
    replacement.save(store.load())
    assert "applied" in log.history()[replacement.key]
    assert store.load().rights[0].status == "RIGHTS_UNDER_REVIEW"


@pytest.mark.parametrize("point", ["recheck", "after_reply"])
def test_stalled_publisher_releases_withdrawal_before_nine_seconds(authorities, monkeypatch, point):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic

    from operations import activation

    store, log = authorities
    candidate = Activation(store.engine, log, uuid4())
    corpus = store.load()
    corpus.sources[0].title = "A stalled change"
    paused, resume = Event(), Event()

    def stall():
        paused.set()
        assert resume.wait(25)

    request = activation._request_decision

    def wait_after_reply(*args):
        future = request(*args)
        result = future.result

        def pause(**kwargs):
            result(**kwargs)
            stall()

        future.result = pause
        return future

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        if point == "after_reply":
            patch.setattr(activation, "_request_decision", wait_after_reply)
        else:
            candidate.recheck = stall
        writer = pool.submit(candidate.save, corpus)
        try:
            assert paused.wait(10)
            started = monotonic()
            withdraw(store)
            assert monotonic() - started < 9
            assert store.load().sources[0].title != "A stalled change"
            assert store.load().rights[0].status == "RIGHTS_UNDER_REVIEW"
        finally:
            resume.set()
        with pytest.raises(DBAPIError):
            writer.result(timeout=5)
    if point == "after_reply":
        recover_interrupted(store, log, candidate.key, monkeypatch, True)
    else:
        assert "aborted" in log.history()[candidate.key]
        candidate.reconcile()


def test_second_decision_records_only_new_bindings(isolated):
    store, log = isolated
    publish_act(Activation(store.engine, log, uuid4()), UNITS, record=False)
    again = Activation(store.engine, log, uuid4())
    again.save(store.load())
    assert log.history()[again.key]["reserved"]["bindings"] == {}
    assert again.reconcile() == 1


@pytest.mark.parametrize("state", ["active", "committed", "other_primary", "other_database", "busy"])
def test_absence_of_a_witness_is_never_rollback_proof(authorities, state):
    store, log = authorities
    candidate = Activation(store.engine, log, uuid4())
    with store.engine.connect() as conn:
        proof = log._transaction(conn)
        if state == "committed":
            conn.commit()
        elif state != "active":
            conn.rollback()
            if state == "other_primary":
                proof["started"] = "0"
            elif state == "other_database":
                proof["database_oid"] = "0"
            elif state == "busy":
                conn.exec_driver_sql(
                    "SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue',0))"
                )
        log.append(candidate.key, "reserved", {"bindings": {}})
        log.append(candidate.key, "committed", {"events": [], "transaction": proof})
        with pytest.raises(Conflict, match="No proof|writer still active"):
            log.abort_unapplied(candidate.key)
        assert set(log.history()[candidate.key]) == {"reserved", "committed"}


def test_operator_resolves_only_known_outcomes(authorities, monkeypatch, capsys):
    from operations.activation_admin import main

    store, log = authorities
    monkeypatch.setenv("DATABASE_URL", connection_url(store.engine))
    monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(log.engine))
    pair = ["--catalogue", store.engine.url.database, "--journal", log.engine.url.database]
    fenced = pair + ["--writers-stopped"]
    candidate = Activation(store.engine, log, uuid4())
    log.append(candidate.key, "reserved", {"bindings": {}})
    main(["status", *pair])
    assert candidate.key in capsys.readouterr().out
    for command in (
        ["abort-reserved", *pair],
        ["confirm", *fenced],
        ["abort-reserved", *fenced, "--catalogue", "wrong"],
    ):
        with pytest.raises(SystemExit):
            main([*command, "--operation", candidate.key])
    assert set(log.history()[candidate.key]) == {"reserved"}
    main(["abort-reserved", *fenced, "--operation", candidate.key])
    assert "aborted" in log.history()[candidate.key]
    pending = Activation(store.engine, log, uuid4())
    append = log.append

    def lost(key, phase, body):
        if phase == "applied":
            raise ConnectionError
        append(key, phase, body)

    with monkeypatch.context() as patch:
        patch.setattr(log, "append", lost)
        with pytest.raises(ConnectionError):
            pending.save(store.load())
    with pytest.raises(SystemExit):
        main(["abort-reserved", *fenced, "--operation", pending.key])
    with pytest.raises(SystemExit):
        main(["abort-unapplied", *fenced, "--operation", pending.key])
    main(["confirm", *fenced, "--operation", pending.key])
    main(["verify", *fenced])
    unknown = Activation(store.engine, log, uuid4())
    log.append(unknown.key, "reserved", {"bindings": {}})
    log.append(unknown.key, "committed", {"events": []})
    for cmd in ("confirm", "abort-reserved", "abort-unapplied"):
        with pytest.raises(SystemExit):
            main([cmd, *fenced, "--operation", unknown.key])
    assert set(log.history()[unknown.key]) == {"reserved", "committed"}


def test_empty_unrelated_journal_is_not_a_replacement_even_before_first_decision(authorities):
    store, original = authorities
    with database(validated_test_url(), "test_" + uuid4().hex) as (other, _):
        install(other, catalogue=False)
        with pytest.raises(Conflict, match="different authorities"):
            PostgresDecisions(other, store.engine)
        assert not original.history()
        with pytest.raises(DBAPIError, match="Immutable"), other.begin() as db:
            db.exec_driver_sql("UPDATE oa_activation_authority SET authority=gen_random_uuid()")


def test_offline_pair_setup_and_writer_permissions(pg_engine, monkeypatch, capsys):
    from operations.activation_admin import main

    migrate(pg_engine)
    role = "positive_" + uuid4().hex
    reader = "projection_" + uuid4().hex
    with pg_engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
        conn.exec_driver_sql(f"CREATE ROLE {reader} NOLOGIN")
    try:
        with database(validated_test_url(), "test_" + uuid4().hex) as (aux, _):
            monkeypatch.setenv("DATABASE_URL", connection_url(pg_engine))
            monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(aux))
            pair = ["--catalogue", pg_engine.url.database, "--journal", aux.url.database]
            args = [*pair, "--writers-stopped", "--writer", role]
            with pytest.raises(SystemExit):
                main(["install-catalogue", *args])
            with pytest.raises(SystemExit):
                main(["install-journal", *args, "--writer", pg_engine.url.username])
            with pytest.raises(SystemExit):
                main(["install-journal", *args])
            monkeypatch.setattr("operations.journal_check.cluster_id", lambda engine: engine.url.database)
            main(["install-journal", *args])
            main(["install-catalogue", *args, "--reader", reader])
            with pg_engine.connect() as db:
                db.exec_driver_sql(f"SET LOCAL ROLE {reader}")
                assert db.exec_driver_sql("SELECT count(*) FROM oa_reading_choice").scalar() == 0
                for name, privilege in (
                    ("oa_reading_choice", "INSERT"),
                    ("oa_activation_commit", "SELECT"),
                    ("oa_activation_authority", "SELECT"),
                ):
                    assert not db.scalar(
                        text("SELECT has_table_privilege(:name,:privilege)"),
                        {"name": name, "privilege": privilege},
                    )
            main(["status", *pair])
            assert '"operations": 0' in capsys.readouterr().out
            main(["verify", *pair, "--writers-stopped"])
            for engine, table in ((pg_engine, "oa_activation_commit"), (aux, "oa_activation_decision")):
                with engine.connect() as db:
                    db.exec_driver_sql(f"SET LOCAL ROLE {role}")
                    assert db.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar() == 0
                with engine.connect() as db:

                    def granted(name, privilege):
                        return db.scalar(
                            text("SELECT has_table_privilege(:role,:name,:privilege)"),
                            {"role": role, "name": name, "privilege": privilege},
                        )

                    assert granted(table, "SELECT") and granted(table, "INSERT")
                    assert granted("oa_activation_authority", "SELECT")
                    assert not granted("oa_activation_authority", "INSERT")
                    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                        assert not granted(table, privilege)
    finally:
        with pg_engine.begin() as conn:
            conn.exec_driver_sql(f"DROP OWNED BY {role}")
            conn.exec_driver_sql(f"DROP ROLE {role}")
            conn.exec_driver_sql(f"DROP OWNED BY {reader}")
            conn.exec_driver_sql(f"DROP ROLE {reader}")


def test_multi_batch_recheck_binds_full_event_even_after_first_256(isolated):
    from sqlalchemy import event

    store, log = isolated
    candidate = Activation(store.engine, log, uuid4())
    publish_act(candidate, UNITS, record=False)
    events = log.history()[candidate.key]["committed"]["events"]
    first = events[0]
    statements = []

    with store.engine.connect() as conn:

        @event.listens_for(conn, "before_cursor_execute")
        def count(conn, cursor, statement, parameters, context, executemany):
            if "JOIN unnest" in statement:
                statements.append(statement)

        assert candidate._events_confirmed(conn, [first] * 257)
        assert len(statements) == 2
        for stale in (
            {"revision": first["revision"] + 10},
            {"id": str(uuid4())},
            {"payload": "0" * 64},
            {"work": "0" * 64},
            {"epoch": str(uuid4())},
            {"reviewed": first["reviewed"] + 1},
        ):
            assert not candidate._events_confirmed(conn, [first] * 256 + [first | stale])


def test_offline_restore_map_preserves_only_ids_and_cannot_publish(pg_engine, monkeypatch, tmp_path, capsys):
    import json

    from operations.activation_admin import main

    migrate(pg_engine)
    store = Store(pg_engine)
    catalogue(store, WORK, "Example Act, 2023", "en")
    with database(validated_test_url(), "test_" + uuid4().hex) as (aux, _):
        authority = install(aux, catalogue=False)
        install(pg_engine, catalogue=True, authority=authority)
        monkeypatch.setattr("operations.journal_check.cluster_id", lambda engine: engine.url.database)
        log = PostgresDecisions(aux, pg_engine)
        _, version, nodes = publish_act(Activation(pg_engine, log, uuid4()), UNITS, record=False)
        withdraw(store)
        before = store.load().model_dump()
        monkeypatch.setenv("DATABASE_URL", connection_url(pg_engine))
        monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(aux))
        rebuilt = tmp_path / "rebuilt.json"
        output = tmp_path / "map.json"
        args = [
            "recover-map",
            "--catalogue",
            pg_engine.url.database,
            "--journal",
            aux.url.database,
            "--writers-stopped",
            "--rebuild",
            str(rebuilt),
            "--output",
            str(output),
        ]
        ids = {n.id: "nod_" + uuid4().hex for n in nodes.values()}
        body = {
            "issued_version": version.id,
            "version": version.model_dump(mode="json") | {"id": "ver-rebuild"},
            "nodes": [
                n.model_dump(mode="json")
                | {
                    "version_id": "ver-rebuild",
                    "id": ids[n.id],
                    "parent_id": ids.get(n.parent_id),
                    "target_node_id": ids.get(n.target_node_id),
                }
                for n in nodes.values()
            ],
        }
        rebuilt.write_text(json.dumps(body))
        main(args)
        assert "permission_granted" in capsys.readouterr().out
        assert output.stat().st_mode & 0o077 == 0
        expected = output.read_text()
        assert UNITS[0]["text"] not in expected
        assert json.loads(expected)["nodes"] == sorted([v, k] for k, v in ids.items())
        with pytest.raises(SystemExit):
            main(args)
        assert output.read_text() == expected
        bad = tmp_path / "bad.json"
        body["nodes"][0]["end_byte"] -= 1
        rebuilt.write_text(json.dumps(body))
        with pytest.raises(SystemExit):
            main(args[:-1] + [str(bad)])
        assert not bad.exists()
        assert store.load().model_dump() == before


def test_protected_legal_changes_and_text_commit_together(authorities, tmp_path, both_decisions, monkeypatch):
    from test_postgres_legal_changes import head, legal_events, rows

    from operations import legal_changes

    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    key, item = head("repealed", work="rw-law", locators=())
    item["event_id"] = key
    collection.legal_event_revisions = lambda: [item]
    original = store.load().model_dump()
    original_changes = rows(store)
    original_events = legal_events(store)
    publish_related = legal_changes.publish

    def interrupt(*args, **kw):
        result = publish_related(*args, **kw)
        assert result["events"]["added"] == 1 and result["changes"]["added"] == 1
        assert rows(store) == original_changes
        assert legal_events(store) == original_events
        raise RuntimeError("after writing legal event")

    with monkeypatch.context() as patch:
        patch.setattr(legal_changes, "publish", interrupt)
        with pytest.raises(RuntimeError, match="after writing legal"):
            collection.run(store, activation_log=log)
    assert rows(store) == original_changes and legal_events(store) == original_events
    assert store.load().model_dump() == original
    assert all("aborted" in row for row in log.history().values())
    summary = collection.run(store, activation_log=log)
    assert key in rows(store) and key in legal_events(store)
    assert summary["legal_changes"]["events"]["added"] == 1
    receipt = log.history()[summary["activations"]["rw"]["operation"]]["committed"]
    assert any(e["type"] == "legal_effect_recorded" for e in receipt["events"])
    assert collection.run(store, activation_log=log)["legal_changes"] == {"replayed": True}
    assert len(log.history()) == 2


@pytest.mark.parametrize(
    "case",
    ["reviewed", "proposed", "other_words", "edited_since", "batch_copy", "two_documents_disagree"],
)
def test_an_edition_answer_is_published_for_the_version_it_served_and_nothing_else(
    authorities, tmp_path, both_decisions, case
):
    """S1 Q04.2: a reviewed answer for a document is published for the versions that document served,
    by version id, while its words and the event's legal content are as answered; a hash-keyed answer left
    in the event (as saved before) is never published."""
    from test_postgres_legal_changes import head, rows

    from workbench.inclusion import legal_digest

    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    key, item = head("repealed", work="rw-law", locators=())  # its event holds a legacy hash answer
    item["event_id"] = key
    collection.legal_event_revisions = lambda: [item]
    words = collection.docs["rw-doc"]["bound"].text_sha256

    def decision(document, answer="yes", **more):
        return {"event_id": key, "document_id": document, "revision": 1, "work": "rw-law", "language": "en",
                "text_sha256": words, "content_digest": legal_digest(item["event"]), "answer": answer,
                "origin": "direct", "status": "reviewed", "author": "rev@example.org", **more}  # fmt: skip

    collection.decisions = {
        "reviewed": [decision("rw-doc")],
        "proposed": [decision("rw-doc", status="proposed")],
        "other_words": [decision("rw-doc", text_sha256="f" * 64)],
        "edited_since": [decision("rw-doc", content_digest="0" * 64)],
        "batch_copy": [decision("rw-doc", origin="batch_copy", status="proposed")],
        "two_documents_disagree": [decision("rw-doc"), decision("rw-doc-2", answer="no")],
    }[case]
    if case == "two_documents_disagree":
        collection.add("rw-doc-2", "rw-law")  # the same words: the same version as rw-doc
    collection.run(store, activation_log=log)
    [version] = [v for v in store.load().versions if v.source_id == "rw-law"]
    expected = {version.id: "yes"} if case == "reviewed" else {}
    assert rows(store)[key].in_texts == expected


def test_unreadable_events_stop_new_text_and_never_stop_revocation(authorities, tmp_path, both_decisions):
    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    collection.run(store, activation_log=log)
    first = len(publish._public_reviewed_texts(store.load()))

    def unreadable():
        raise ConnectionError("unavailable")

    collection.legal_event_revisions = unreadable
    collection.docs["rw-doc"].update(approved=False, decision="revoked")
    with pytest.raises(ConnectionError):
        collection.run(store, activation_log=log)
    assert len(publish._public_reviewed_texts(store.load())) < first
    assert len(log.history()) == 1


@pytest.mark.parametrize("after_decision", [False, True])
def test_wedged_writer_cannot_block_withdrawal(authorities, monkeypatch, after_decision):
    """Hold the live publisher in its last journal round trip. Never kill the client."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    store, log = authorities
    candidate = Activation(store.engine, log, uuid4())
    proposed = store.load()
    proposed.sources[0].title = "An unconfirmed change"
    committed = Event()
    resume = Event()
    append = log.append

    finished = Event()
    recorded = Event()

    def stall(key, phase, data):
        if phase != "committed":
            append(key, phase, data)
            if phase == "aborted":
                recorded.set()
            return
        if after_decision:
            append(key, phase, data)
        committed.set()
        assert resume.wait(30)
        if not after_decision:
            append(key, phase, data)
        finished.set()

    monkeypatch.setattr(log, "append", stall)
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(candidate.save, proposed)
        try:
            assert committed.wait(15)
            with store.engine.begin() as db:
                db.exec_driver_sql("SET LOCAL lock_timeout='9s'")
                db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue',0))"))
            # The application must roll back on its own, while the peer is still stalled.
            with pytest.raises(Conflict, match="Decision deadline"):
                writer.result(timeout=2)
            assert not finished.is_set()
            withdraw(store)
            with pytest.raises(Conflict):
                candidate.reconcile()
        finally:
            resume.set()
        assert finished.wait(10)
    assert store.load().rights[0].status == "RIGHTS_UNDER_REVIEW"
    assert store.load().sources[0].title != "An unconfirmed change"
    assert recorded.wait(10)
    row = log.history()[candidate.key]
    assert set(row) == {"reserved", "committed", "aborted"}
    assert row["aborted"] == {"before_commit": True}
    candidate.reconcile()
    with pytest.raises(Conflict):
        candidate.finish_prepared()


def test_private_selection_replay_binds_language_support_and_parent(authorities, tmp_path, both_decisions):
    from operations.activation import digest, selection_history

    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-document-secret", "rw-law")
    collection.add(
        "rw-language-secret", "rw-law", language="fr", words="La loi est applicable.", raw="8" * 64
    )

    def current():
        return selection_history(log.history())[digest("rw-law")]

    collection.run(store, activation_log=log)
    first = current()
    defaults = first["state"]["defaults"]
    assert first["revision"] == 1 and set(defaults) == {"en", "fr"}
    assert all(group["eligible"][0]["support"] for group in first["state"]["groups"].values())
    assert "secret" not in str(first) and "loi" not in str(first)
    collection.run(store, activation_log=log)
    assert current() == first
    collection.approve("rw-document-secret", "A new provision.")
    collection.run(store, activation_log=log)
    second = current()
    assert second["revision"] == 2 and second["state"]["defaults"]["fr"] == defaults["fr"]
    assert second["state"]["defaults"]["en"] != defaults["en"]
    assert any(
        group["eligible"][0]["prior"] == defaults["en"] for group in second["state"]["groups"].values()
    )
    history = log.history()
    last = list(history.values())[-1]
    last["reserved"]["selections"][digest("rw-law")]["revision"] = 4
    with pytest.raises(Conflict, match="Discontinuous"):
        selection_history(history)


def test_real_preference_reapproval_reselection_and_withdrawal(authorities, tmp_path, both_decisions):
    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository
    from operations.activation import digest, selection_history
    from workbench.reading_choice import snapshot

    store, log = authorities

    class Alternatives(Collection):
        def state(self, act, text=False):
            now = super().state(act, text)
            now["head"] = now["approvals"][0]
            return now

        def sign(self, doc, n, *, prefer=False, revoked=False):
            item = self.docs[doc]
            item["decision"] = "revoked" if revoked else "approved"
            act = self.act(doc)
            now = super().state(act, True)
            choice = snapshot(act, now, self.provenance(doc))
            history = item.setdefault("approvals", [])
            history.insert(
                0,
                now["head"]
                | {
                    "revision": len(history) + 1,
                    "id": n,
                    "reading_choice": None
                    if revoked
                    else choice | {"open": prefer, "independent": doc == "b"},
                },
            )

    c = Alternatives(tmp_path)

    def run():
        result = c.run(store, activation_log=log)
        state = selection_history(log.history())[digest("rw-law")]
        with store.engine.connect() as conn:
            service = LegacyCatalogue(LegacyRepository(conn))
            selected = service.reading("rw-law", language="en")["text"]
            assert selected["id"] == state["state"]["defaults"]["en"]
            for v in state["state"]["groups"].values():
                for entry in v["eligible"]:
                    assert (
                        service.reading("rw-law", version_id=entry["version"])["text"]["id"]
                        == entry["version"]
                    )
        return selected["id"], state["choice_revision"], result["activations"]["rw"]["events"]

    c.add("a", "rw-law")
    c.sign("a", 1)
    a, index, _ = run()
    assert index == 1
    c.add("b", "rw-law", words="The Fund may lend.", raw="8" * 64)
    c.sign("b", 2)
    b, index, _ = run()
    assert index == 2 and b != a
    c.add("support", "rw-law")
    c.sign("support", 3)
    assert run() == (b, 2, 0)
    c.sign("a", 4)
    assert run() == (b, 2, 0)
    c.sign("a", 5, prefer=True)
    assert run() == (a, 3, 0)
    c.docs = dict(reversed(c.docs.items()))
    assert run() == (a, 3, 0)
    c.add("copy", "rw-law")
    c.sign("copy", 6)
    assert run() == (a, 3, 0)
    c.sign("a", 7, revoked=True)
    assert run() == (a, 3, 0)
    c.sign("copy", 8, revoked=True)
    assert run() == (a, 3, 0)
    c.sign("support", 9, revoked=True)
    assert run()[:2] == (b, 4)
    versions = [v for v in store.load().versions if v.source_id == "rw-law"]
    assert {v.id for v in versions} == {a, b} and all(v.prior_version_id is None for v in versions)
    prior = c.docs["b"]["approvals"][0]
    c.approve("b", "The Fund may lend on request.", raw="6" * 64)
    c.sign("b", 10)
    choice = c.docs["b"]["approvals"][0]["reading_choice"]
    choice["independent"] = False
    choice["parent"] = {
        "version": b,
        "reading": prior["reading_choice"]["reading"],
        "revision": prior["revision"],
        "wording": prior["text_sha256"],
    }
    updated, index, _ = run()
    assert index == 5 and updated not in {a, b}
    version = next(v for v in store.load().versions if v.id == updated)
    assert version.prior_version_id == b
    with store.engine.begin() as conn:
        log.verify_catalogue(conn, log.history())
        with pytest.raises(DBAPIError), conn.begin_nested():
            conn.exec_driver_sql("DELETE FROM oa_reading_choice")
        conn.exec_driver_sql("ALTER TABLE oa_reading_choice DISABLE TRIGGER immutable")
        conn.exec_driver_sql("DELETE FROM oa_reading_choice")
        with pytest.raises(Conflict, match="preferences"):
            log.verify_catalogue(conn, log.history())
        conn.rollback()
    with store.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE oa_reading_choice")
    with pytest.raises(Conflict, match="preferences"):
        log.install_choices(store.engine.url.username, "unused_reader")


@pytest.mark.parametrize("via_url", [False, True])
def test_signed_workbench_choice_reaches_the_real_reader(
    authorities, tmp_path, decisions, monkeypatch, via_url
):
    import test_workbench as forms
    from test_publish import EVIDENCE, TEXT_DECISION
    from test_reading_choice import prepare
    from test_workbench import ACT

    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository
    from schema.jurisdictions import registry
    from workbench.review import Review

    store, journal = authorities
    world = forms.world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    sign, preview, editor, signer, other, _ = prepare(world, tmp_path, monkeypatch)
    if via_url:
        journal = connection_url(journal.engine)

    def run():
        publish.run(review, library, review_store, store, log, activation_log=journal)
        with store.engine.connect() as conn:
            service = LegacyCatalogue(LegacyRepository(conn))
            result = service.reading(ACT)
            return result["text"]["id"], result["canonical_text"]

    sign(ACT, 0)
    a, words = run()
    assert "Citation 0" in words
    sign(other, 0, independent_reading=True, reading_reason="Distinct printed text")
    b, words = run()
    assert b != a and "Citation 1" in words
    monkeypatch.setattr(forms, "ACT", ACT)
    assert forms.confirm_details(
        editor, expected=1, **{"publication.name": "Revised Example Gazette"}
    ).is_success
    assert run()[0] == b
    panel = signer.get(f"/api/documents/{ACT}").json()["reading_choice"]
    assert panel["ordinary"] == other and panel["others"][0]["waiting"]
    sign(ACT, 1)
    assert run()[0] == b
    sign(other, 1)
    assert run()[0] == b
    sign(ACT, 2, open_reading=True, reading_reason="Original checked")
    assert run()[0] == a
    monkeypatch.setattr(forms, "ACT", ACT)
    assert forms.save(
        editor, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Corrected citation."}]
    ).is_success
    assert run()[0] == a
    assert preview(ACT, 3, revision_of=b, reading_reason="Wrong file")[0].status_code == 422
    sign(ACT, 3, revision_of=a, reading_reason="Correction checked against page two")
    corrected, words = run()
    assert corrected not in (a, b) and "Corrected citation" in words
    versions = {v.id: v for v in store.load().versions if v.source_id == ACT}
    assert set(versions) == {a, b, corrected}
    assert versions[b].prior_version_id is None and versions[corrected].prior_version_id == a
    assert forms.approve(signer, expected=4, decision="revoked").is_success
    assert run()[0] == b


def test_preference_upgrade_preserves_old_witness_and_needs_fenced_writer(
    authorities, tmp_path, both_decisions, monkeypatch
):
    from operations.activation import digest
    from operations.activation_admin import main

    store, log = authorities
    c = Collection(tmp_path)
    c.add("legacy", "rw-law")
    writer = "legacy_" + uuid4().hex
    reader = "reading_" + uuid4().hex
    with store.engine.begin() as db:
        db.exec_driver_sql("DROP TABLE oa_reading_choice")
        db.exec_driver_sql(f"CREATE ROLE {writer} NOLOGIN")
        db.exec_driver_sql(f"CREATE ROLE {reader} NOLOGIN")
        db.exec_driver_sql(f"GRANT INSERT,SELECT ON oa_activation_commit TO {writer}")
    try:
        c.run(store, activation_log=log)
        history = log.history()
        prior = list(history.values())[0]["reserved"]["selections"][digest("rw-law")]
        assert set(prior) == {"revision", "state"}
        with pytest.raises(Conflict, match="offline"):
            log.require_choices()
        monkeypatch.setenv("DATABASE_URL", connection_url(store.engine))
        monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(log.engine))
        args = [
            "install-preferences",
            "--catalogue",
            store.engine.url.database,
            "--journal",
            log.engine.url.database,
            "--writer",
            writer,
            "--reader",
            reader,
        ]
        with pytest.raises(SystemExit):
            main(args)
        main([*args, "--writers-stopped"])
        log.require_choices()
        with pytest.raises(SystemExit):
            main([*args, "--writers-stopped"])
        c.run(store, activation_log=log)
        assert log.history() == history
    finally:
        with store.engine.begin() as db:
            for role in (reader, writer):
                db.exec_driver_sql(f"DROP OWNED BY {role}")
                db.exec_driver_sql(f"DROP ROLE {role}")


@pytest.mark.parametrize("failure", ["before", "after", None])
def test_two_evidenced_predecessors_retire_only_with_replacement(
    authorities, tmp_path, decisions, monkeypatch, failure
):
    import test_workbench as forms
    from test_publish import EVIDENCE, TEXT_DECISION
    from test_reading_choice import prepare
    from test_workbench import ACT

    from operations.activation import digest, selection_history
    from rights.policy import public_corpus
    from schema.jurisdictions import registry
    from workbench.review import Review

    store, journal = authorities
    world = forms.world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    sign, preview, editor, signer, other, sources = prepare(world, tmp_path, monkeypatch)

    def run():
        return publish.run(review, library, review_store, store, log, activation_log=journal)

    def public():
        return {v.id: v for v in public_corpus(store.load()).versions if v.source_id == ACT}

    def edit_source(value, n):
        sources[ACT] = value * 64
        monkeypatch.setattr(forms, "ACT", ACT)
        assert forms.save(
            editor, page=2, expected=n, units=[{"kind": "paragraph", "text": f"2. Printed revision {n}."}]
        ).is_success
        forms.explain(editor)  # the words this revision took out

    sign(ACT, 0)
    run()
    (a,) = public()
    edit_source("5", 1)
    sign(ACT, 1, independent_reading=True, reading_reason="Second independent original")
    run()
    (b,) = set(public()) - {a}
    assert set(public()) == {a, b}
    edit_source("6", 2)
    run()
    choices = signer.get(f"/api/documents/{ACT}").json()["reading_choice"]
    assert sorted(p["version"] for p in choices["parents"]) == sorted([a, b])
    for invalid in ([a], [a, a], [a, "unknown"], "bad", True, [a, {}]):
        assert preview(ACT, 2, merged_from=invalid, reading_reason="Bad input")[0].status_code == 422
    for conflict in ({"revision_of": a}, {"independent_reading": True}, {"reading_reason": ""}):
        assert (
            preview(ACT, 2, **({"merged_from": [a, b], "reading_reason": "Evidence"} | conflict))[
                0
            ].status_code
            == 422
        )
    sign(ACT, 2, merged_from=[b, a], reading_reason="Both earlier versions replaced by the checked original")
    assert set(public()) == {a, b}

    def lost(*args, **kwargs):
        raise RuntimeError("Interrupted replacement")

    if failure:
        with monkeypatch.context() as scope:
            if failure == "before":
                scope.setattr(Activation, "save", lost)
            else:
                scope.setattr(log, "record", lost)
            with pytest.raises(RuntimeError, match="Interrupted replacement"):
                run()
        if failure == "before":
            assert set(public()) == {a, b}
        else:
            assert len(public()) == 1 and not set(public()) & {a, b}
    report = run()
    (child,) = public()
    assert child not in {a, b} and public()[child].prior_version_id is None
    receipts = journal.history()
    witness = receipts[report["activations"]["ng"]["operation"]]["committed"]
    assert sorted(e["type"] for e in witness["events"]) == [
        "text_version_published",
        "withdrawal",
        "withdrawal",
    ]
    selection = selection_history(receipts)[digest(ACT)]["state"]
    (group,) = selection["groups"].values()
    (row,) = group["eligible"]
    assert row["version"] == child and row["prior"] is None and row["parents"] == sorted([a, b])
    run()
    assert set(public()) == {child} and journal.history() == receipts
    from changes.feed import Feed, Filters, Tokens

    for keyed in (False, True):
        with store.engine.connect() as conn:
            feed = Feed(conn, Tokens({"local": b"3" * 32}, "local"), keyed=keyed)
            publications = feed.page(Filters.parse({"type": ["text_version_published"]}))["events"]
            event = next(e for e in publications if e["version"]["id"] == child)
            assert feed.event(event["event_id"]) == event
            assert event["version_diff"] is None and event["change_reason"] == "unknown"
            assert a not in str(event) and b not in str(event)


def test_separate_database_names_are_not_proof_of_independent_recovery(
    same_cluster_pair, monkeypatch, capsys, tmp_path
):
    import json

    from operations import activation_admin, journal_check
    from operations.activation_postgres import configure
    from operations.journal_postgres import PostgresJournal
    from operations.journal_postgres import install as install_denial_journal
    from rights import journal_delivery, recovery
    from rights.database import PolicyNamespace
    from workbench import restrictions as wb_restrictions
    from workbench.store import Store as WorkbenchStore

    store, aux = same_cluster_pair
    # Direct library construction and configure must both refuse two DBs on one cluster.
    with pytest.raises(Conflict, match="independent cluster"):
        PostgresDecisions(aux, store.engine)
    with pytest.raises(Conflict, match="independent cluster"):
        configure(store.engine, connection_url(aux))

    for name, engine in zip(journal_check.PAIRS["activation"], (store.engine, aux), strict=True):
        monkeypatch.setenv(name, connection_url(engine))
    args = ["activation", "--primary", store.engine.url.database, "--journal", aux.url.database]
    assert journal_check.main(args) == 1
    assert capsys.readouterr().out.strip() == '{"status": "shared_cluster"}'
    assert journal_check.main(args[:-1] + ["unexpected"]) == 2
    assert capsys.readouterr().out.strip() == '{"status": "unverified"}'

    # activation_admin: status is read-only diagnostic (never certifies shared_cluster),
    # while every mutating/certifying action refuses same-cluster before any mutation.
    pair = ["--catalogue", store.engine.url.database, "--journal", aux.url.database]
    activation_admin.main(["status", *pair])
    status_out = json.loads(capsys.readouterr().out.strip())
    assert status_out["topology"] == "shared_cluster" and status_out["certified"] is False
    op = "oa_" + "0" * 32
    for argv in (
        ["verify", *pair, "--writers-stopped"],
        ["confirm", *pair, "--writers-stopped", "--operation", op],
        ["abort-reserved", *pair, "--writers-stopped", "--operation", op],
        ["abort-unapplied", *pair, "--writers-stopped", "--operation", op],
        [
            "recover-map",
            *pair,
            "--writers-stopped",
            "--rebuild",
            str(tmp_path / "r.json"),
            "--output",
            str(tmp_path / "o.json"),
        ],
    ):
        with pytest.raises(SystemExit):
            activation_admin.main(argv)

    # Direct library calls for denial recovery, open_epoch, dispatch, and workbench reconcile
    # must ALL refuse a co-located PostgreSQL journal before any mutation.
    install_denial_journal(aux)
    pg_journal = PostgresJournal(aux)
    with store.engine.connect() as conn:
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    with pytest.raises(Conflict, match="independent cluster"):
        recovery.recover(store.engine, ns, pg_journal, None, "same-cluster test", restored=True)
    with pytest.raises(Conflict, match="independent cluster"):
        recovery.open_epoch(store.engine, ns, pg_journal)
    with store.engine.begin() as conn:
        with pytest.raises(Conflict, match="independent cluster"):
            journal_delivery.dispatch(conn, ns, pg_journal)
    WorkbenchStore(store.engine)
    with pytest.raises(Conflict, match="independent cluster"):
        wb_restrictions.reconcile(store.engine, pg_journal, deliver=True)

    # Prevent unintended file-journal fallback in persistent mode or when DB journal URL is set.
    monkeypatch.setenv("ALVARY_JOURNAL_DATABASE_URL", connection_url(aux))
    assert recovery.main(["open", "--journal", str(tmp_path)]) == 1
    assert journal_delivery.main(["--journal", str(tmp_path)]) == 2


def test_real_two_cluster_independence_without_mocking_cluster_id(pg_engine, monkeypatch, capsys):
    import json
    import os

    from operations import activation_admin, journal_check
    from operations.journal_postgres import PostgresJournal
    from operations.journal_postgres import install as install_denial_journal
    from rights import journal_delivery, recovery, structure_holds
    from rights.database import PolicyNamespace
    from workbench import restrictions as wb_restrictions
    from workbench.store import Store as WorkbenchStore

    second_url = os.environ.get("TEST_JOURNAL_DATABASE_URL")
    if not second_url:
        pytest.skip("Set TEST_JOURNAL_DATABASE_URL to a distinct PostgreSQL cluster for two-cluster proof")
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    from sqlalchemy.engine import make_url

    with database(make_url(second_url), "test_c2_" + uuid4().hex[:12]) as (cluster2, _):
        assert journal_check.cluster_id(pg_engine) != journal_check.cluster_id(cluster2)
        authority = install(cluster2, catalogue=False)
        install(pg_engine, catalogue=True, authority=authority)
        # Zero mocking of cluster_id: PostgresDecisions + activation_admin succeed cleanly!
        decisions = PostgresDecisions(cluster2, pg_engine)
        assert decisions.history() == {}
        monkeypatch.setenv("DATABASE_URL", connection_url(pg_engine))
        monkeypatch.setenv("ALVARY_ACTIVATION_DATABASE_URL", connection_url(cluster2))
        pair = ["--catalogue", pg_engine.url.database, "--journal", cluster2.url.database]
        activation_admin.main(["status", *pair])
        status_out = json.loads(capsys.readouterr().out.strip())
        assert status_out["topology"] == "distinct_clusters" and status_out["certified"] is False
        activation_admin.main(["verify", *pair, "--writers-stopped"])
        assert '"bindings": 0' in capsys.readouterr().out
        assert (
            journal_check.main(
                ["activation", "--primary", pg_engine.url.database, "--journal", cluster2.url.database]
            )
            == 0
        )
        assert capsys.readouterr().out.strip() == '{"status": "distinct_clusters"}'

        # Real two-cluster denial journal + recovery + dispatch + workbench reconcile.
        install_denial_journal(cluster2)
        pg_journal = PostgresJournal(cluster2)
        with pg_engine.connect() as conn:
            ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
        with pg_engine.begin() as conn:
            dispatched = journal_delivery.dispatch(conn, ns, pg_journal)
            assert dispatched.delivered == 0
        rec = recovery.recover(pg_engine, ns, pg_journal, None, "two-cluster verification", restored=False)
        assert rec.decision == "continuity_verified"
        from workbench.store import metadata as wb_metadata

        wb_metadata.create_all(pg_engine)
        WorkbenchStore(pg_engine)
        wb_res = wb_restrictions.reconcile(pg_engine, pg_journal, deliver=True)
        assert wb_res["pending"] == 0

        # Real two-cluster structural authority topology check.
        sh_auth = structure_holds.install(cluster2)
        monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_DATABASE_URL", connection_url(cluster2))
        monkeypatch.setenv("ALVARY_STRUCTURE_HOLDS_AUTHORITY", str(sh_auth))
        assert (
            journal_check.main(
                ["structure_holds", "--primary", pg_engine.url.database, "--journal", cluster2.url.database]
            )
            == 0
        )
        assert capsys.readouterr().out.strip() == '{"status": "distinct_clusters"}'
        structure_holds.reset_pools(clear_watermarks=True)


@pytest.mark.parametrize("replay", [False, True])
def test_late_series_withdrawal_survives_protected_refusal(
    authorities, tmp_path, both_decisions, monkeypatch, replay
):
    from test_postgres_series_privacy import told
    from test_postgres_series_publishing import GAZETTE, appearance, export, occ, rows

    from changes import series

    store, log = authorities
    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    register = export()
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    monkeypatch.setattr("workbench.series.export", lambda _: json.loads(json.dumps(register)))
    collection.run(store, activation_log=log)
    register["appearances"] = [appearance(1, "rw-law")]
    collection.run(store, activation_log=log)
    assert told(store)
    with store.engine.connect() as conn:
        assert series.public(conn, [GAZETTE])
    previous = len(log.history())
    if not replay:
        register["series"][GAZETTE]["revision"] += 1
    reads = 0

    def reread(_):
        nonlocal reads
        reads += 1
        if reads == 2:
            register.update(export(confidential=[(1, "rw-law", 2)]))
        return json.loads(json.dumps(register))

    monkeypatch.setattr("workbench.series.export", reread)
    with pytest.raises(publish.Refused, match="changed during activation"):
        collection.run(store, activation_log=log)
    history = log.history()
    assert len(history) == previous + (not replay)
    if not replay:
        assert "aborted" in list(history.values())[-1]
    assert rows(store, "source_publication", "corpus") == []
    assert told(store) == []
    assert [(d["occurrence_id"], d["occurrence_revision"]) for d in rows(store, "series_denial")] == [
        (occ(1), 2)
    ]
    with store.engine.connect() as conn:
        assert series.public(conn, [GAZETTE]) == {}
