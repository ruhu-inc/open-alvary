"""Version-specific structural denials, independent of the signed text.

Use a separately protected PostgreSQL primary across all processes, pinned by
ALVARY_STRUCTURE_HOLDS_AUTHORITY (outside the authority's rollback domain).
A bare UUID names the authority but is not continuity evidence. Serving also
needs an external continuity witness (ALVARY_STRUCTURE_HOLDS_CONTINUITY_FILE),
which every hold advances, or outside persistent mode a '<uuid>@<seq>:<chain>'
floor. The file backend is only for isolated local rehearsals. Both keep
append-only event history.
"""

import atexit
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

SETTING = "ALVARY_STRUCTURE_HOLDS_FILE"
DATABASE = "ALVARY_STRUCTURE_HOLDS_DATABASE_URL"
AUTHORITY = "ALVARY_STRUCTURE_HOLDS_AUTHORITY"
CONTINUITY_FILE = "ALVARY_STRUCTURE_HOLDS_CONTINUITY_FILE"
LIMIT = 1024 * 1024
KEY = re.compile("[0-9a-f]{64}:[0-9a-f]{64}")
_ROLE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

_POOL_LOCK = threading.Lock()
_POOLS: dict[str, object] = {}
_WATERMARK_LOCK = threading.Lock()
_SEEN_WATERMARKS: dict[str, tuple[int, str, str]] = {}


def reset_pools(*, clear_watermarks: bool = False) -> None:
    """Dispose all cached structural-authority connection pools (rotation, shutdown, tests)."""
    with _POOL_LOCK:
        engines = list(_POOLS.values())
        _POOLS.clear()
    for eng in engines:
        try:
            eng.dispose()
        except Exception:
            pass
    if clear_watermarks:
        with _WATERMARK_LOCK:
            _SEEN_WATERMARKS.clear()


atexit.register(reset_pools)


def _pool_int(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return max(low, min(high, int(raw)))
    except ValueError:
        return default


def _pool_float(name: str, default: float, low: float, high: float) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return max(low, min(high, float(raw)))
    except ValueError:
        return default


def _pool_for(dsn: str):
    with _POOL_LOCK:
        engine = _POOLS.get(dsn)
        if engine is not None:
            return engine
        # Bound cached pools so DSN rotation disposes superseded pools cleanly.
        while len(_POOLS) >= 4:
            _, oldest = _POOLS.popitem()
            try:
                oldest.dispose()
            except Exception:
                pass
        engine = create_engine(
            dsn,
            pool_size=_pool_int("ALVARY_STRUCTURE_HOLDS_POOL_SIZE", 4, 1, 16),
            max_overflow=_pool_int("ALVARY_STRUCTURE_HOLDS_MAX_OVERFLOW", 4, 0, 16),
            pool_timeout=_pool_float("ALVARY_STRUCTURE_HOLDS_POOL_TIMEOUT", 2.0, 0.1, 10.0),
            pool_recycle=300,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 3},
        )
        if engine.dialect.name != "postgresql":
            engine.dispose()
            raise ValueError("PostgreSQL required")
        _POOLS[dsn] = engine
        return engine


def token(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def scope(work, language, content, version):
    if not version:
        raise ValueError("A published version is required")
    return token(work, (language or "").strip() or "en", content, version)


def enabled():
    return SETTING in os.environ or DATABASE in os.environ


def parse_authority_pin(raw: str | None) -> tuple[str, int, str]:
    """Parse ALVARY_STRUCTURE_HOLDS_AUTHORITY: '<uuid>', '<uuid>@<min_seq>' or '<uuid>@<min_seq>:<min_chain>'."""
    if not raw or not raw.strip():
        raise ValueError("ALVARY_STRUCTURE_HOLDS_AUTHORITY must pin the intended structural authority")
    text_val = raw.strip()
    head, sep, tail = text_val.partition("@")
    try:
        authority_id = str(UUID(head))
    except ValueError as exc:
        raise ValueError("Invalid ALVARY_STRUCTURE_HOLDS_AUTHORITY UUID") from exc
    if not sep:
        return authority_id, 0, ""
    seq_part, colon, chain_part = tail.partition(":")
    if not seq_part.isdigit():
        raise ValueError("Invalid ALVARY_STRUCTURE_HOLDS_AUTHORITY sequence floor")
    min_seq = int(seq_part)
    if colon:
        if min_seq == 0 and not chain_part:
            return authority_id, 0, ""
        if not _HEX64.fullmatch(chain_part):
            raise ValueError("Invalid ALVARY_STRUCTURE_HOLDS_AUTHORITY chain floor")
        return authority_id, min_seq, chain_part
    return authority_id, min_seq, ""


@contextmanager
def _exclusive_lock(path: Path):
    """Hold an exclusive lock on a 0640 sidecar that is never followed through a symlink."""
    import fcntl

    fd = os.open(path.with_name(path.name + ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o640)
    try:
        os.fchmod(fd, 0o640)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _read_continuity_witness() -> dict | None:
    raw = os.environ.get(CONTINUITY_FILE)
    if raw is None:
        return None
    path = Path(raw)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Unavailable structural continuity witness")
    data = json.loads(path.read_bytes().decode("utf-8"))
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("authority_id"), str)
        or type(data.get("seq")) is not int
        or data["seq"] < 0
        or not isinstance(data.get("event_id"), str)
        or not isinstance(data.get("chain"), str)
    ):
        raise ValueError("Invalid structural continuity witness")
    UUID(data["authority_id"])
    if data["seq"] > 0 and (not data["event_id"] or not _HEX64.fullmatch(data["chain"])):
        raise ValueError("Incomplete structural continuity witness")
    return data


def _write_continuity_witness(
    path: Path, authority_id: str, seq: int, event_id: str, chain: str, *, advance_only: bool = False
) -> None:
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Invalid structural continuity witness path")
    if advance_only:
        # Writers commit under the database lock but write the witness after commit.
        # Never let a slower writer move the witness back over a newer hold.
        with _exclusive_lock(path):
            if path.exists():
                current = json.loads(path.read_bytes().decode("utf-8"))
                if (
                    current.get("authority_id") == str(UUID(authority_id))
                    and int(current.get("seq", 0)) >= seq
                ):
                    return
            _write_continuity_witness(path, authority_id, seq, event_id, chain)
        return
    payload = json.dumps(
        {
            "authority_id": str(UUID(authority_id)),
            "seq": int(seq),
            "event_id": event_id,
            "chain": chain,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            mode = (path.stat().st_mode & 0o640) if path.exists() else 0o640
            os.fchmod(tmp.fileno(), mode)
            tmp.write(payload)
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


def install(
    engine, *, reader: str | None = None, writer: str | None = None, authority: UUID | None = None
) -> UUID:
    """Offline administrator only. Never create an empty store on startup.

    Returns the immutable authority UUID, which operators must pin outside the
    structural database's rollback domain via ALVARY_STRUCTURE_HOLDS_AUTHORITY.
    The pin alone is not continuity evidence: also run bootstrap_continuity once
    and set ALVARY_STRUCTURE_HOLDS_CONTINUITY_FILE on every process.
    """
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    for role_name in (r for r in (reader, writer) if r is not None):
        if not _ROLE.fullmatch(role_name):
            raise ValueError("Invalid PostgreSQL role name")
    if reader and writer and reader == writer:
        raise ValueError("Use distinct reader and writer roles")
    authority_id = authority or uuid4()
    with engine.begin() as db:
        quote = db.dialect.identifier_preparer.quote_identifier
        schema = quote(db.scalar(text("SELECT current_schema()")))
        for role_name in (r for r in (reader, writer) if r is not None):
            if db.scalar(
                text(
                    """
                    SELECT coalesce((SELECT rolsuper OR rolcreaterole OR
                        pg_has_role(oid, current_user, 'MEMBER') FROM pg_roles WHERE rolname=:role), true)
                    """
                ),
                {"role": role_name},
            ):
                raise ValueError("Supply an existing unprivileged runtime role separate from the installer")
        db.exec_driver_sql("""
            CREATE TABLE oa_structure_authority (
                singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
                authority_id uuid NOT NULL,
                created_at timestamptz NOT NULL DEFAULT statement_timestamp()
            );
            REVOKE ALL ON oa_structure_authority FROM PUBLIC;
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
            CREATE FUNCTION oa_keep_structure_event() RETURNS trigger LANGUAGE plpgsql
                SET search_path TO 'pg_catalog','pg_temp' AS $$
            BEGIN RAISE EXCEPTION 'Immutable structural decision'; END $$;
            CREATE TRIGGER immutable_structure_event BEFORE DELETE OR UPDATE OR TRUNCATE ON oa_structure_event
                FOR EACH STATEMENT EXECUTE FUNCTION oa_keep_structure_event();
            ALTER TABLE oa_structure_event ENABLE ALWAYS TRIGGER immutable_structure_event;
            CREATE TRIGGER immutable_structure_authority BEFORE DELETE OR UPDATE OR TRUNCATE ON oa_structure_authority
                FOR EACH STATEMENT EXECUTE FUNCTION oa_keep_structure_event();
            ALTER TABLE oa_structure_authority ENABLE ALWAYS TRIGGER immutable_structure_authority;
            CREATE VIEW oa_structure_active AS
                SELECT assertion FROM (SELECT DISTINCT ON (assertion) assertion,action
                FROM oa_structure_event ORDER BY assertion,seq DESC) latest WHERE action <> 'reinstate';
            REVOKE ALL ON oa_structure_active FROM PUBLIC;
            CREATE VIEW oa_structure_state AS
                SELECT a.authority_id::text AS authority_id,
                    coalesce((SELECT max(seq) FROM oa_structure_event), 0) AS head_seq,
                    coalesce((SELECT event_id FROM oa_structure_event ORDER BY seq DESC LIMIT 1), '') AS head_event_id,
                    coalesce((SELECT coalesce(evidence->>'chain', '') FROM oa_structure_event ORDER BY seq DESC LIMIT 1), '') AS head_chain
                FROM oa_structure_authority a;
            REVOKE ALL ON oa_structure_state FROM PUBLIC;
            CREATE VIEW oa_structure_checkpoints AS
                SELECT seq, event_id, coalesce(evidence->>'chain', '') AS chain
                FROM oa_structure_event;
            REVOKE ALL ON oa_structure_checkpoints FROM PUBLIC;
        """)
        db.execute(
            text("INSERT INTO oa_structure_authority(authority_id) VALUES (:authority_id)"),
            {"authority_id": str(authority_id)},
        )
        if reader:
            read_role = quote(reader)
            db.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {read_role}")
            db.exec_driver_sql(
                f"GRANT SELECT ON oa_structure_active, oa_structure_state, oa_structure_checkpoints TO {read_role}"
            )
        if writer:
            write_role = quote(writer)
            db.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {write_role}")
            db.exec_driver_sql(f"GRANT SELECT, INSERT ON oa_structure_event TO {write_role}")
            db.exec_driver_sql(f"GRANT USAGE, SELECT ON SEQUENCE oa_structure_event_seq_seq TO {write_role}")
            db.exec_driver_sql(
                f"GRANT SELECT ON oa_structure_authority, oa_structure_active, oa_structure_state, oa_structure_checkpoints TO {write_role}"
            )
    return authority_id


def authority_pin(engine) -> str:
    """Read the current authority pin '<authority_id>@<seq>:<chain>' (or '<authority_id>@0') offline."""
    with engine.begin() as db:
        row = db.execute(
            text("SELECT authority_id, head_seq, head_event_id, head_chain FROM oa_structure_state")
        ).one()
        if int(row.head_seq) == 0:
            return f"{row.authority_id}@0"
        return f"{row.authority_id}@{int(row.head_seq)}:{row.head_chain}"


def bootstrap_continuity(engine, witness_path: Path) -> str:
    """Offline admin helper: write the external continuity witness outside the authority DB's rollback domain."""
    with engine.begin() as db:
        row = db.execute(
            text("SELECT authority_id, head_seq, head_event_id, head_chain FROM oa_structure_state")
        ).one()
        _write_continuity_witness(
            Path(witness_path), row.authority_id, int(row.head_seq), row.head_event_id, row.head_chain
        )
        return (
            f"{row.authority_id}@0"
            if int(row.head_seq) == 0
            else f"{row.authority_id}@{int(row.head_seq)}:{row.head_chain}"
        )


def _chain_hash(
    authority_id: str, prev_chain: str, event_id: str, key: str, action: str, core_digest: str
) -> str:
    return token("structure-chain-1", authority_id, prev_chain, event_id, key, action, core_digest)


def _core_digest(e: dict) -> str:
    return token({k: v for k, v in e.items() if k not in ("digest", "chain")})


def import_holds(engine, events: list[dict], *, witness_path: Path | None = None) -> str:
    """Offline admin helper: import validated prior hold events into an empty authority, chaining each event."""
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    with engine.begin() as db:
        db.exec_driver_sql("SELECT pg_advisory_xact_lock(118120417)")
        state = db.execute(
            text("SELECT authority_id, head_seq, head_event_id, head_chain FROM oa_structure_state")
        ).one()
        if int(state.head_seq) != 0:
            raise ValueError("Import requires an empty installed structural authority")
        authority_id = state.authority_id
        prev_chain = ""
        last_seq, last_id = 0, ""
        for raw in events:
            if (
                not isinstance(raw, dict)
                or not KEY.fullmatch(raw.get("key", ""))
                or raw.get("action") not in ("hold", "request", "reinstate")
                or not isinstance(raw.get("id"), str)
                or raw.get("digest") != token({k: v for k, v in raw.items() if k != "digest"})
            ):
                raise ValueError("Invalid event in structural hold import")
            entry = {k: v for k, v in raw.items() if k not in ("digest", "chain")}
            core = _core_digest(entry)
            chain = _chain_hash(authority_id, prev_chain, entry["id"], entry["key"], entry["action"], core)
            entry["chain"] = chain
            entry["digest"] = token(entry)
            last_seq = int(
                db.scalar(
                    text(
                        "INSERT INTO oa_structure_event(event_id,assertion,action,evidence)"
                        " VALUES (:id,:key,:action,CAST(:payload AS jsonb)) RETURNING seq"
                    ),
                    dict(entry, payload=json.dumps(entry)),
                )
            )
            prev_chain = chain
            last_id = entry["id"]
    if witness_path is not None:
        _write_continuity_witness(Path(witness_path), authority_id, last_seq, last_id, prev_chain)
    return f"{authority_id}@0" if last_seq == 0 else f"{authority_id}@{last_seq}:{prev_chain}"


def _verify_checkpoint(db, seq: int, event_id: str | None, expected_chain: str) -> None:
    row = db.execute(
        text("SELECT event_id, chain FROM oa_structure_checkpoints WHERE seq = :seq"),
        {"seq": seq},
    ).one_or_none()
    if row is None:
        raise ValueError("Missing structural continuity checkpoint")
    if event_id and row.event_id != event_id:
        raise ValueError("Structural continuity event mismatch")
    if expected_chain and row.chain != expected_chain:
        raise ValueError("Structural continuity chain mismatch")


def _verify_continuity(db) -> tuple[str, int, str, str]:
    expected_authority, min_seq, min_chain = parse_authority_pin(os.environ.get(AUTHORITY))
    state = db.execute(
        text("SELECT authority_id, head_seq, head_event_id, head_chain FROM oa_structure_state")
    ).one_or_none()
    if state is None:
        raise ValueError("Structural authority state missing")
    authority_id = str(state.authority_id)
    head_seq = int(state.head_seq)
    head_event_id = str(state.head_event_id or "")
    head_chain = str(state.head_chain or "")
    if authority_id != expected_authority:
        raise ValueError("Structural authority identity mismatch")
    if head_seq > 0 and (not head_event_id or not _HEX64.fullmatch(head_chain)):
        raise ValueError("Unchained structural decision history")
    if head_seq < min_seq:
        raise ValueError("Structural authority is behind pinned continuity floor")
    if min_seq > 0 and min_chain:
        if head_seq == min_seq and head_chain != min_chain:
            raise ValueError("Structural authority diverged from pinned continuity floor")
        if head_seq > min_seq:
            _verify_checkpoint(db, min_seq, None, min_chain)
    witness = _read_continuity_witness()
    # A bare authority UUID only names the store. It cannot tell a reconciled empty
    # install from an empty copy that lost its denials, so it is never evidence.
    # Persistent serving needs the external witness, which advances with every hold.
    # Elsewhere a pinned sequence and chain floor proves its own prefix.
    if os.getenv("ALVARY_RUNTIME_MODE") == "persistent":
        if witness is None:
            raise ValueError("Persistent structural serving requires the external continuity witness")
    elif witness is None and not (min_seq > 0 and min_chain):
        raise ValueError("Structural continuity evidence required: a seq:chain floor or continuity witness")
    if witness is not None:
        if witness["authority_id"] != authority_id:
            raise ValueError("External continuity witness belongs to another structural authority")
        if head_seq < witness["seq"]:
            raise ValueError("Structural authority is behind external continuity witness")
        if witness["seq"] > 0:
            if head_seq == witness["seq"] and (
                head_event_id != witness["event_id"] or head_chain != witness["chain"]
            ):
                raise ValueError("Structural authority diverged from external continuity witness")
            if head_seq > witness["seq"]:
                _verify_checkpoint(db, witness["seq"], witness["event_id"], witness["chain"])
    with _WATERMARK_LOCK:
        seen = _SEEN_WATERMARKS.get(authority_id)
    if seen is not None:
        seen_seq, seen_id, seen_chain = seen
        if head_seq < seen_seq:
            raise ValueError("Structural authority regressed below observed high-water mark")
        if seen_seq > 0:
            if head_seq == seen_seq and (head_event_id != seen_id or head_chain != seen_chain):
                raise ValueError("Structural authority diverged from observed high-water mark")
            if head_seq > seen_seq:
                _verify_checkpoint(db, seen_seq, seen_id, seen_chain)
    with _WATERMARK_LOCK:
        current_seen = _SEEN_WATERMARKS.get(authority_id)
        if current_seen is None or head_seq >= current_seen[0]:
            _SEEN_WATERMARKS[authority_id] = (head_seq, head_event_id, head_chain)
    return authority_id, head_seq, head_event_id, head_chain


def _statement_ms() -> int:
    """Four seconds at most, and never past what is left of the request's deadline (AG-M7S7-02)."""
    from api.structure_guard import current_deadline

    deadline = current_deadline()
    if deadline is None:
        return 4000
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise ValueError("Structural authority unavailable: the request deadline was reached")
    return max(1, min(4000, remaining))


@contextmanager
def _database(write=False):
    if SETTING in os.environ:
        raise ValueError("Configure one structural authority")
    try:
        engine = _pool_for(os.environ[DATABASE])
        _statement_ms()  # a deadline already passed never waits for a pooled connection
        with engine.begin() as db:
            db.exec_driver_sql(f"SET LOCAL statement_timeout='{_statement_ms()}ms'")
            if db.scalar(text("SELECT pg_is_in_recovery()")):
                raise ValueError("A replica cannot establish current structural decisions")
            if write:
                db.exec_driver_sql("SELECT pg_advisory_xact_lock(118120417)")
            state = _verify_continuity(db)
            yield db, state
    except SQLAlchemyError as exc:
        raise ValueError("Structural authority unavailable") from exc


def _file():
    if os.getenv("ALVARY_RUNTIME_MODE") == "persistent":
        raise ValueError("File structural holds are not permitted in persistent runtime mode")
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
            with _database() as (db, _):
                return frozenset(db.scalars(text("SELECT assertion FROM oa_structure_active")))
        return frozenset(k for k, e in _latest(_file()).items() if e["action"] != "reinstate")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def generation():
    """An opaque revision of the structural authority, or None if it cannot be established.

    Every hold, request and reinstatement changes it, so two equal readings prove that no
    decision was committed between them, even one that left the same visible set.
    """
    if not enabled():
        return ("off",)
    try:
        if DATABASE in os.environ:
            with _database() as (_, state):
                return ("db", *state)
        _file()
        return ("file", hashlib.sha256(Path(os.environ[SETTING]).read_bytes()).hexdigest())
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
        new_head = None
        with _database(write=True) as (db, state):
            authority_id, head_seq, head_event_id, prev_chain = state
            added = change(_events(db, document))
            for raw in added:
                entry = {k: v for k, v in raw.items() if k not in ("digest", "chain")}
                core = _core_digest(entry)
                chain = _chain_hash(
                    authority_id, prev_chain, entry["id"], entry["key"], entry["action"], core
                )
                entry["chain"] = chain
                entry["digest"] = token(entry)
                head_seq = int(
                    db.scalar(
                        text(
                            "INSERT INTO oa_structure_event(event_id,assertion,action,evidence)"
                            " VALUES (:id,:key,:action,CAST(:payload AS jsonb)) RETURNING seq"
                        ),
                        dict(entry, payload=json.dumps(entry)),
                    )
                )
                head_event_id = entry["id"]
                prev_chain = chain
                new_head = (authority_id, head_seq, head_event_id, prev_chain)
        if new_head is not None:
            with _WATERMARK_LOCK:
                _SEEN_WATERMARKS[new_head[0]] = (new_head[1], new_head[2], new_head[3])
            witness_raw = os.environ.get(CONTINUITY_FILE)
            if witness_raw is not None:
                _write_continuity_witness(Path(witness_raw), *new_head, advance_only=True)
        return
    if SETTING not in os.environ:
        raise ValueError("Structure policy disabled")
    _file()
    path = Path(os.environ[SETTING])
    with _exclusive_lock(path):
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


def _document_events(document):
    if DATABASE in os.environ:
        with _database() as (db, _):
            return _events(db, document)
    return _file()


def outstanding(document):
    rows = _document_events(document)
    return [
        {k: e[k] for k in ("id", "action", "version", "locator", "at")}
        for e in _latest(rows).values()
        if e["document"] == token(document) and e["action"] != "reinstate"
    ]


def describe(document, event_id):
    """Return the exact current event metadata if event_id is still the latest event for its assertion."""
    rows = _document_events(document)
    doc_hash = token(document)
    for key, e in _latest(rows).items():
        if e["id"] == event_id and e["document"] == doc_hash:
            return {
                "id": e["id"],
                "action": e["action"],
                "key": key,
                "version": e.get("version"),
                "locator": e.get("locator"),
                "actor": e["actor"],
                "originator": e.get("originator", e["actor"]),
                "at": e.get("at"),
            }
    return None


def lookup_event(document, event_id):
    """Look up any committed event by id for a document (used for crash-safe reconciliation)."""
    rows = _document_events(document)
    doc_hash = token(document)
    for e in rows:
        if e["id"] == event_id and e["document"] == doc_hash:
            return {
                "id": e["id"],
                "action": e["action"],
                "key": e["key"],
                "parent": e.get("parent"),
                "version": e.get("version"),
                "locator": e.get("locator"),
                "actor": e["actor"],
                "reason": e["reason"],
                "originator": e.get("originator", e["actor"]),
                "at": e.get("at"),
            }
    return None


class StaleDecision(ValueError):
    pass


def decide(document, event_id, action, actor, reason, *, idempotent=False):
    """The second decision targets one exact, still-current request.

    When ``idempotent=True`` (replaying a durable private intent after a crash or lost
    acknowledgement), an already-committed matching result event for the exact same
    ``(document, event_id, action, actor, reason)`` returns ``"already_recorded"`` without
    inserting a duplicate or releasing a newer denial.
    """
    outcome = {"status": "recorded"}
    result_id = token(action, event_id)
    doc_hash = token(document)
    actor_hash = token(actor)
    reason_hash = token(reason)

    def change(events):
        if idempotent:
            for existing in events:
                if existing["id"] == result_id and existing["document"] == doc_hash:
                    if (
                        existing["action"] == action
                        and existing.get("parent") == event_id
                        and existing["actor"] == actor_hash
                        and existing["reason"] == reason_hash
                    ):
                        outcome["status"] = "already_recorded"
                        return []
                    raise StaleDecision("Structural decision changed")
        for key, e in _latest(events).items():
            if e["id"] != event_id or e["document"] != doc_hash:
                continue
            if (e["action"], action) not in (("hold", "request"), ("request", "reinstate")):
                break
            if action == "reinstate" and actor_hash in (e["actor"], e.get("originator", e["actor"])):
                raise PermissionError("Independent confirmation required")
            return [
                _event(
                    action,
                    key,
                    actor,
                    reason,
                    id=result_id,
                    parent=event_id,
                    originator=e.get("originator", e["actor"]),
                    document=e["document"],
                    version=e["version"],
                    locator=e["locator"],
                )
            ]
        raise StaleDecision("Structural decision changed")

    _update(document, change)
    return outcome["status"]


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
