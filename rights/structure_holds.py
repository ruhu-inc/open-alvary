"""Version-specific structural denials, independent of the signed text.

Use a separately protected PostgreSQL primary across all processes. The file
backend is only for isolated rehearsals. Both keep append-only event history.
"""

import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

SETTING = "ALVARY_STRUCTURE_HOLDS_FILE"
DATABASE = "ALVARY_STRUCTURE_HOLDS_DATABASE_URL"
LIMIT = 1024 * 1024
KEY = re.compile("[0-9a-f]{64}:[0-9a-f]{64}")


def token(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def scope(work, language, content, version):
    if not version:
        raise ValueError("A published version is required")
    return token(work, (language or "").strip() or "en", content, version)


def enabled():
    return SETTING in os.environ or DATABASE in os.environ


def install(engine):
    """Offline administrator only. Never create an empty store on startup."""
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    with engine.begin() as db:
        db.exec_driver_sql("""
            CREATE TABLE oa_structure_event (
                seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                event_id text UNIQUE NOT NULL,
                assertion text NOT NULL CHECK(assertion ~ '^[0-9a-f]{64}:[0-9a-f]{64}$'),
                action text NOT NULL CHECK(action IN ('hold','request','reinstate')),
                evidence jsonb NOT NULL,
                recorded_at timestamptz NOT NULL DEFAULT statement_timestamp()
            );
            CREATE INDEX ON oa_structure_event(assertion,seq DESC);
            CREATE INDEX ON oa_structure_event((evidence->>'document'),seq);
            REVOKE ALL ON oa_structure_event FROM PUBLIC;
            CREATE FUNCTION oa_keep_structure_event() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Immutable structural decision'; END $$;
            CREATE TRIGGER immutable_structure_event BEFORE DELETE OR UPDATE OR TRUNCATE ON oa_structure_event
                FOR EACH STATEMENT EXECUTE FUNCTION oa_keep_structure_event();
            ALTER TABLE oa_structure_event ENABLE ALWAYS TRIGGER immutable_structure_event;
            CREATE VIEW oa_structure_active AS
                SELECT assertion FROM (SELECT DISTINCT ON (assertion) assertion,action
                FROM oa_structure_event ORDER BY assertion,seq DESC) latest WHERE action <> 'reinstate';
            REVOKE ALL ON oa_structure_active FROM PUBLIC;
        """)


@contextmanager
def _database(write=False):
    if SETTING in os.environ:
        raise ValueError("Configure one structural authority")
    engine = None
    try:
        engine = create_engine(os.environ[DATABASE], poolclass=NullPool, connect_args={"connect_timeout": 3})
        if engine.dialect.name != "postgresql":
            raise ValueError("PostgreSQL required")
        with engine.begin() as db:
            db.exec_driver_sql("SET LOCAL statement_timeout='4s'")
            if db.scalar(text("SELECT pg_is_in_recovery()")):
                raise ValueError("A replica cannot establish current structural decisions")
            if write:
                db.exec_driver_sql("SELECT pg_advisory_xact_lock(118120417)")
            yield db
    except SQLAlchemyError as exc:
        raise ValueError("Structural authority unavailable") from exc
    finally:
        if engine is not None:
            engine.dispose()


def _file():
    path = Path(os.environ[SETTING])
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Unavailable structure holds")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Structure hold limit reached")
    events = json.loads(raw.decode())
    if not isinstance(events, list):
        raise ValueError("Invalid structure holds")
    # Never silently reinterpret the old unversioned keys as permission.
    for e in events:
        if (
            not isinstance(e, dict)
            or not KEY.fullmatch(e.get("key", ""))
            or e.get("action") not in ("hold", "request", "reinstate")
            or e.get("digest") != token({k: v for k, v in e.items() if k != "digest"})
        ):
            raise ValueError("Reconcile invalid or legacy structural holds offline")
    return events


def _latest(events):
    return {e["key"]: e for e in events}


_unset = object()
_projection = ContextVar("structure_projection", default=_unset)


@contextmanager
def projection(holds):
    """Share a single read across search hits, never across requests or final checks."""
    marker = _projection.set(holds)
    try:
        yield
    finally:
        _projection.reset(marker)


def projection_snapshot():
    held = _projection.get()
    return snapshot() if held is _unset else held


def snapshot():
    if not enabled():
        return frozenset()
    try:
        if DATABASE in os.environ:
            with _database() as db:
                return frozenset(db.scalars(text("SELECT assertion FROM oa_structure_active")))
        return frozenset(k for k, e in _latest(_file()).items() if e["action"] != "reinstate")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def _persist(path, events):
    data = json.dumps(events, separators=(",", ":")).encode()
    if len(data) > LIMIT:
        raise ValueError("Structure hold limit reached")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            os.fchmod(tmp.fileno(), path.stat().st_mode & 0o640)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(temp, path)
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


def _events(db, document):
    return list(
        db.scalars(
            text(
                "SELECT evidence FROM oa_structure_event WHERE evidence->>'document'=:document ORDER BY seq"
            ),
            {"document": token(document)},
        )
    )


def _update(document, change):
    if DATABASE in os.environ:
        with _database(write=True) as db:
            for e in change(_events(db, document)):
                db.execute(
                    text(
                        "INSERT INTO oa_structure_event(event_id,assertion,action,evidence)"
                        " VALUES (:id,:key,:action,CAST(:payload AS jsonb))"
                    ),
                    dict(e, payload=json.dumps(e)),
                )
        return
    import fcntl

    if SETTING not in os.environ:
        raise ValueError("Structure policy disabled")
    _file()
    path = Path(os.environ[SETTING])
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = _file()
        added = change(events)
        if added:
            _persist(path, events + added)


def _event(action, key, actor, reason, **fields):
    e = dict(
        action=action,
        key=key,
        actor=token(actor),
        reason=token(reason),
        at=datetime.now(UTC).isoformat(),
        **fields,
    )
    e["digest"] = token(e)
    return e


def record(keys, *, command, document, version, actor, reason):
    """Deny before acknowledging save. A rollback may leave a conservative denial."""

    def change(events):
        seen = {e["id"] for e in events}
        return [
            _event(
                "hold",
                key,
                actor,
                reason,
                id=token(command, key),
                document=token(document),
                version=version,
                locator=locator,
            )
            for key, locator in sorted(keys.items())
            if token(command, key) not in seen
        ]

    if keys:
        _update(document, change)


def outstanding(document):
    if DATABASE in os.environ:
        with _database() as db:
            rows = _events(db, document)
    else:
        rows = _file()
    return [
        {k: e[k] for k in ("id", "action", "version", "locator", "at")}
        for e in _latest(rows).values()
        if e["document"] == token(document) and e["action"] != "reinstate"
    ]


class StaleDecision(ValueError):
    pass


def decide(document, event_id, action, actor, reason):
    """The second decision targets one exact, still-current request."""

    def change(events):
        for key, e in _latest(events).items():
            if e["id"] != event_id or e["document"] != token(document):
                continue
            if (e["action"], action) not in (("hold", "request"), ("request", "reinstate")):
                break
            if action == "reinstate" and token(actor) in (e["actor"], e["originator"]):
                raise PermissionError("Independent confirmation required")
            return [
                _event(
                    action,
                    key,
                    actor,
                    reason,
                    id=token(action, event_id),
                    parent=event_id,
                    originator=e.get("originator", e["actor"]),
                    document=e["document"],
                    version=e["version"],
                    locator=e["locator"],
                )
            ]
        raise StaleDecision("Structural decision changed")

    _update(document, change)


def assertion(prefix, kind, locator, start, end, target=None):
    return prefix + ":" + token(kind, locator, start, end, target)


def pending(work, language, before, after, version):
    """Only explicit contradictions. A moved boundary alone never denies a section."""
    if before.text_sha256 != after.text_sha256:
        raise ValueError("Structure-only review requires unchanged text")
    prefix = scope(work, language, before.text_sha256, version)
    old = {n.locator: n for n in before.structure.nodes}
    new = {n.locator: n for n in after.structure.nodes}
    quotes = [n for n in new.values() if n.kind == "quotation"]
    keys = {}
    for node in old.values():
        if node.kind == "contents_entry" and node.target in old:
            replacement = new.get(node.locator)
            target = old[node.target]
            if replacement and replacement.target != node.target:
                keys[
                    assertion(
                        prefix,
                        node.kind,
                        node.locator,
                        node.start,
                        node.end,
                        (target.locator, target.start, target.end),
                    )
                ] = node.locator
        if (
            node.kind in ("section", "article")
            and node.locator not in new
            and any(q.start <= node.start < node.end <= q.end for q in quotes)
        ):
            keys[assertion(prefix, node.kind, node.locator, node.start, node.end)] = node.locator
    return keys


def applies(holds, version):
    if not holds:
        return holds is None
    prefix = scope(version.source_id, version.language, version.content_hash, version.id) + ":"
    return any(key.startswith(prefix) for key in holds)


def project(holds, versions, nodes):
    """Preserve the stored tree. Suppress a false section and its subtree or only the bad edge."""
    if not holds and holds is not None:
        return nodes
    if holds is None:
        return []
    prefixes = {
        v.id: scope(v.source_id, v.language, v.content_hash, v.id) for v in versions if applies(holds, v)
    }
    if not prefixes:
        return nodes
    by_id = {n.id: n for n in nodes}
    denied, unlink = set(), set()
    children = {}
    for n in nodes:
        if n.version_id not in prefixes:
            continue
        children.setdefault(n.parent_id, []).append(n.id)
        key = (prefixes[n.version_id], n.kind, n.locator, n.start_byte, n.end_byte)
        if n.kind in ("section", "article") and assertion(*key) in holds:
            denied.add(n.id)
        if n.kind == "contents_entry" and (target := by_id.get(n.target_node_id)):
            if assertion(*key, (target.locator, target.start_byte, target.end_byte)) in holds:
                unlink.add(n.id)
    todo = list(denied)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in denied:
                denied.add(child)
                todo.append(child)
    return [
        n.model_copy(update={"target_node_id": None}) if n.id in unlink or n.target_node_id in denied else n
        for n in nodes
        if n.id not in denied
    ]
