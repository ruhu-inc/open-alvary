"""Relational identities and foreign keys, with validated JSON entity payloads."""

import hashlib
import json
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    literal_column,
    select,
    text,
)
from sqlalchemy.engine import Connection, Engine, make_url

from schema.models import Corpus

ROOT = Path(__file__).resolve().parents[1]
metadata = MetaData()
# Rows can carry what a caller sent (a search's words come back as its terms), so the engine never logs
# one, whatever level logging is set to: SQLAlchemy writes rows at DEBUG to the engine's own logger.
ENGINE_LOGGING_NAME = "open_alvary"
logging.getLogger(f"sqlalchemy.engine.Engine.{ENGINE_LOGGING_NAME}").addFilter(
    lambda record: record.levelno > logging.DEBUG
)
RELATIONS = {
    "languages": {},
    "jurisdictions": {},
    "authorities": {"jurisdiction_id": "jurisdictions"},
    "sources": {"jurisdiction_id": "jurisdictions", "authority_id": "authorities", "language": "languages"},
    "rights": {"source_id": "sources"},
    "versions": {"source_id": "sources", "language": "languages"},
    "structure": {"source_id": "sources", "version_id": "versions"},
    "citations": {"source_id": "sources"},
    "amendments": {"source_id": "sources", "target_source_id": "sources"},
    "translations": {
        "source_version_id": "versions",
        "translated_version_id": "versions",
        "language": "languages",
    },
}
tables = {
    name: Table(
        name,
        metadata,
        Column("id", String(160), primary_key=True),
        *[
            Column(
                key,
                String(160),
                ForeignKey(f"{target}.id"),
                nullable=False,
                index=True,
                unique=(name == "rights" and key == "source_id"),
            )
            for key, target in refs.items()
        ],
        Column("payload", JSON, nullable=False),
    )
    for name, refs in RELATIONS.items()
}


# A persistent process's catalogue pool when no admission budget sizes it: SQLAlchemy's base size, no
# overflow, and the same 5 s wait as a budgeted pool.
DEFAULT_POOL_SIZE = 5


def engine_for(url: str | None = None, pool_size: int | None = None) -> Engine:
    mode = os.getenv("ALVARY_RUNTIME_MODE", "development")
    if mode not in {"development", "persistent"}:
        raise ValueError("ALVARY_RUNTIME_MODE must be development or persistent")
    url = url or os.getenv("DATABASE_URL")
    if mode == "persistent":
        if not url:
            raise ValueError("Persistent mode requires DATABASE_URL")
        try:
            parsed = make_url(url)
            valid = parsed.drivername == "postgresql+psycopg" and bool(parsed.database)
        except Exception:
            valid = False
        if not valid:
            raise ValueError("Persistent mode requires a postgresql+psycopg database URL") from None
    url = url or f"sqlite:///{ROOT / 'open_alvary.db'}"
    # A connection the database or its proxy closed while idle (Cloud SQL does) must never reach a
    # request: each is checked before use and replaced after 30 minutes.
    live = {} if url.startswith("sqlite") else {"pool_pre_ping": True, "pool_recycle": 1800}
    # An error's text never carries its statement's values (a search's words, a citation), so nothing a
    # caller sent reaches a log through an exception (OA-A2); nor does a row (ENGINE_LOGGING_NAME).
    live["hide_parameters"] = True
    live["logging_name"] = ENGINE_LOGGING_NAME
    if pool_size is None and mode == "persistent":
        # No admission budget names this process's share (a worker, a job, an operator command): it gets a
        # fixed pool all the same, never SQLAlchemy's default of 5 plus 10 overflow and a 30 s wait, so a
        # pool used up fails a request within its deadline and never takes more than the database's budget
        # counts for it (C6-T24; AdmissionConfig.other_workers).
        pool_size = DEFAULT_POOL_SIZE
    if pool_size is not None and not url.startswith("sqlite"):
        # A fixed, budgeted pool: no overflow beyond the share approved for this replica.
        engine = create_engine(url, pool_size=pool_size, max_overflow=0, pool_timeout=5, **live)
    else:
        engine = create_engine(
            url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {}, **live
        )
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


def check_legacy_authority(connection: Connection, *, write: bool) -> None:
    """Hold the migrated PG fence through caller commit; SQLite/0001 remain pilots."""
    if (
        connection.dialect.name == "postgresql"
        and connection.scalar(text("SELECT to_regclass('identity_migration_state')")) is not None
    ):
        connection.execute(text("SELECT identity_check_legacy_authority(:write)"), {"write": write})


class Conflict(RuntimeError):
    """The catalogue changed between a load and the save built on it: nothing was written."""


class MergedRefused(ValueError):
    """A write would make a merged ID public again as its own record (AR09): nothing was written."""


MERGED_REFUSED = (
    "merged into another record: under the v1 change feed a merged ID is not published again as its own "
    "record, even with a fresh approval (AR09; D2 as amended by the owner, 19 December 2026)"
)


def _merged_identity_table(conn: Connection) -> str | None:
    """corpus.merged_identity (migration 0073), where this database has it."""
    if conn.dialect.name != "postgresql":
        return None
    from changes.record import namespace

    table = namespace(conn).qualified(conn, "corpus", "merged_identity")
    return table if conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is not None else None


def merged_ids(conn: Connection) -> set[str]:
    """Every ID merged into another record: named by a record's former_ids now, or kept in
    corpus.merged_identity, which a confidential withdrawal does not clear (AR09)."""
    found = {
        old
        for payload in conn.scalars(select(tables["sources"].c.payload))
        for old in ((payload or {}).get("former_ids") or ())
    }
    table = _merged_identity_table(conn)
    if table is not None:
        found |= set(conn.scalars(text(f"SELECT work_id FROM {table}")))
    return found


@dataclass(frozen=True)
class Inventory:
    """What Store.inventory reads: keys, rights records and public flags, no text (S2 M7 step 3)."""

    places: dict[str, str]  # work -> its jurisdiction
    classes: dict[str, str]  # work -> its class of document (Source.document_type)
    flagged: set[str]  # works whose rights record says metadata_public
    records: set[str]  # works whose record is public (rights.policy.decide(record).metadata)
    cleared: set[str]  # works whose privacy review is cleared or redacted
    reviewed: set[tuple[str, str]]  # (work, language) with a reviewed text its record approves by hash
    served: set[tuple[str, str]]  # (work, language) with a reviewed text the public projection serves now
    versions: dict[str, tuple[str, str]]  # version -> (work, content hash)
    links: dict[str, tuple[str, str, bool, str | None]]  # link -> (source, target, verified, evidence url)
    urls: dict[str, str]  # work -> its official link (Source.canonical_url), as stored
    statuses: dict[str, dict]  # work -> its published status (STATUS_FIELDS)
    expires: dict[str, datetime]  # work -> when its rights review expires
    rows: int  # rows read, as the run reports its inventory check


REFERENCE_TABLES = ("jurisdictions", "authorities", "languages")


def _read_works(conn: Connection, ids: list[str]) -> dict[str, list[dict]]:
    """What Store.load_works reads of these works (its docstring), each table's payloads in ID order. Also
    what a bounded save reads again under its locks (_recheck)."""

    def payloads(name: str, column: str, keys) -> list[dict]:
        table, keys, found = tables[name], sorted(set(keys)), []
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            found += conn.scalars(
                select(table.c.payload).where(table.c[column].in_(chunk)).order_by(table.c.id)
            ).all()
        return found

    rows: dict[str, list] = {
        name: list(conn.scalars(select(tables[name].c.payload).order_by(tables[name].c.id)))
        for name in REFERENCE_TABLES
    }
    amendments = {
        p["id"]: p
        for column in ("source_id", "target_source_id")
        for p in payloads("amendments", column, ids)
    }
    rows["amendments"] = [amendments[key] for key in sorted(amendments)]
    linked = {p[end] for p in rows["amendments"] for end in ("source_id", "target_source_id")}
    rows["sources"] = payloads("sources", "id", set(ids) | linked)
    rows["rights"] = payloads("rights", "source_id", set(ids) | linked)
    for name in ("versions", "structure", "citations"):
        rows[name] = payloads(name, "source_id", ids)
    version_ids = [p["id"] for p in rows["versions"]]
    rows["translations"] = payloads("translations", "source_version_id", version_ids)
    for name in rows:
        rows[name].sort(key=lambda payload: payload["id"])
    return rows


# The fields of a source that say its legal status (operations.publish.published_status).
STATUS_FIELDS = ("legal_status", "legal_status_detail", "status_as_of", "status_note", "status_evidence")


def _has_gates(conn: Connection) -> bool:
    """Whether versions carries migration 0045's gate columns (PostgreSQL only)."""
    if conn.dialect.name != "postgresql":
        return False
    return bool(
        conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name = 'versions' AND column_name IN ('gate_text', 'gate_content_hash', 'gate_verified_at')"
            )
        )
        == 3
    )


def privacy_held(conn: Connection) -> set[str]:
    """The works an operator held back before they were ever public (corpus.privacy_hold); none where there
    is no table."""
    if conn.dialect.name != "postgresql":
        return set()
    from changes.record import namespace

    table = namespace(conn).qualified(conn, "corpus", "privacy_hold")
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is None:
        return set()
    return set(conn.scalars(text(f"SELECT work_id FROM {table}")))


def _digest(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Store:
    def __init__(self, engine: Engine):
        self.engine = engine

    def load(self) -> Corpus:
        with self.engine.begin() as conn:
            check_legacy_authority(conn, write=False)
            rows = {
                name: list(conn.scalars(select(table.c.payload).order_by(table.c.id)))
                for name, table in tables.items()
            }
        corpus = Corpus.model_validate(rows)
        # What each row held when read (a digest of its payload), carried by the corpus and its copies: a
        # save writes only what the caller changed, and stops if anyone else changed that row meanwhile
        # (findings 2026-11-16, item 36: a run's save rewrote a withdrawal made during the run).
        corpus._loaded = {
            (name, payload["id"]): _digest(payload) for name, payloads in rows.items() for payload in payloads
        }
        return corpus

    # Set by a publishing run for its length (operations.series.Step.copy): called with the connection of
    # each write and the records that write concerns, it returns the records it changed.
    before_changes = None

    def load_works(self, work_ids: Iterable[str]) -> Corpus:
        """Only what routine publication of these works reads (S2 M7 step 1, AR20): the reference tables
        (jurisdictions, authorities, languages), each named work's source, rights, versions, structure,
        citations and translations, every link (amendment) touching it, and the source and rights of the
        work at a link's other end, which a link cannot be checked without. No other work's texts or nodes
        are read. One consistent read, recorded like load() so save() refuses a row changed since; save()
        writes only rows changed, so a bounded corpus saves just as a whole one does."""
        ids = sorted(set(work_ids))
        with self.engine.begin() as conn:
            # One snapshot for every statement below (AG-M7S1-01): under READ COMMITTED a save committed
            # between two of them would be half seen. Not READ ONLY: the legacy authority check below
            # takes a FOR SHARE row lock, which PostgreSQL refuses in a read-only transaction.
            if conn.dialect.name == "postgresql":
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            check_legacy_authority(conn, write=False)
            rows = _read_works(conn, ids)
        corpus = Corpus.model_validate(rows)
        corpus._loaded = {
            (name, payload["id"]): _digest(payload)
            for name, payloads_ in rows.items()
            for payload in payloads_
        }
        return corpus

    def inventory(self) -> "Inventory":
        """What a bounded run must still see country-wide (S2 M7 step 3; AR20's separate inventory check,
        counted on the run): each work's place and published status, its rights record (small: no text), each
        link's ends, and of each version only its keys and what the public projection reads
        (rights.policy.decide). No title, text or node is read. On PostgreSQL a version's flags come from
        the gate columns of migration 0045, so its payload, which holds the text, is read only for a version
        some rights record grants by hash, and then once (AG-M7S23-04). One snapshot, like load_works."""
        from types import SimpleNamespace

        from rights.policy import decide
        from schema.models import RightsRecord

        rights, versions, sources, links = (
            tables["rights"],
            tables["versions"],
            tables["sources"],
            tables["amendments"],
        )
        v, src = versions.c.payload, sources.c.payload

        def when(at):
            return datetime.fromisoformat(at.replace("Z", "+00:00")) if at else None

        with self.engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            check_legacy_authority(conn, write=False)
            status_fields = STATUS_FIELDS
            places, classes, statuses, urls = {}, {}, {}, {}
            for row in conn.execute(
                select(
                    sources.c.id, sources.c.jurisdiction_id, src["canonical_url"].as_string(),
                    src["document_type"].as_string(),
                    *(src[f].as_string() for f in status_fields),
                )
            ):  # fmt: skip
                places[row[0]], urls[row[0]], classes[row[0]] = row[1], row[2], row[3]
                statuses[row[0]] = dict(zip(status_fields, row[4:], strict=True))
            granted = list(conn.scalars(select(rights.c.payload)))
            records = {payload["source_id"]: RightsRecord.model_validate(payload) for payload in granted}
            stated = {
                row[0]: (row[1], row[2], bool(row[3]), row[4])
                for row in conn.execute(
                    select(
                        links.c.id,
                        links.c.source_id,
                        links.c.target_source_id,
                        links.c.payload["verified"].as_boolean(),
                        links.c.payload["evidence_url"].as_string(),
                    )
                )
            }
            if _has_gates(conn):
                keys = [
                    (vid, work, language, sha, None, "verified" if gate else None, "gate" if gate else None, when(at))
                    for vid, work, language, sha, gate, at in conn.execute(
                        select(versions.c.id, versions.c.source_id, versions.c.language,
                               literal_column("gate_content_hash"), literal_column("gate_text"),
                               literal_column("gate_verified_at"))
                    )
                ]  # fmt: skip
                wanted = sorted(
                    vid for vid, work, _l, sha, *_ in keys
                    if work in records and sha in records[work].approved_content_hashes
                )  # fmt: skip
                profiles = {}
                for start in range(0, len(wanted), 500):
                    profiles |= dict(
                        conn.execute(
                            select(versions.c.id, v["serialization_profile"].as_string()).where(
                                versions.c.id.in_(wanted[start : start + 500])
                            )
                        ).all()
                    )
                keys = [
                    (vid, w, lang, sha, profiles.get(vid), *rest) for vid, w, lang, sha, _p, *rest in keys
                ]
            else:
                keys = [
                    (vid, work, language, sha, profile, status, verifier, when(at))
                    for vid, work, language, sha, profile, status, verifier, at in conn.execute(
                        select(
                            versions.c.id, versions.c.source_id, versions.c.language,
                            v["content_hash"].as_string(), v["serialization_profile"].as_string(),
                            v["verification_status"].as_string(), v["content_verifier"].as_string(),
                            v["content_verified_at"].as_string(),
                        )
                    )
                ]  # fmt: skip
        light = [
            SimpleNamespace(
                id=vid, source_id=work, language=language, content_hash=sha, serialization_profile=profile,
                verification_status=status, content_verifier=verifier, content_verified_at=at,
            )
            for vid, work, language, sha, profile, status, verifier, at in keys
        ]  # fmt: skip
        return Inventory(
            places=places,
            classes=classes,
            flagged={work for work, r in records.items() if r.metadata_public},
            records={work for work, r in records.items() if decide(r).metadata},
            cleared={work for work, r in records.items() if r.privacy_status in ("cleared", "redacted")},
            reviewed={
                (x.source_id, x.language)
                for x in light
                if x.serialization_profile
                and x.verification_status == "verified"
                and x.source_id in records
                and x.content_hash in records[x.source_id].approved_content_hashes
            },
            served={
                (x.source_id, x.language)
                for x in light
                if x.serialization_profile and decide(records.get(x.source_id), x).full_text
            },
            versions={x.id: (x.source_id, x.content_hash) for x in light},
            links=stated,
            urls=urls,
            statuses=statuses,
            expires={work: r.expires_at for work, r in records.items() if r.expires_at},
            rows=len(places) + len(granted) + len(light) + len(stated),
        )

    def linked(self, works: Iterable[str]) -> set[str]:
        """The works at either end of a link (amendment) touching these works: keys only."""
        table, works, found = tables["amendments"], sorted(set(works)), set()
        with self.engine.connect() as conn:
            for start in range(0, len(works), 500):
                chunk = works[start : start + 500]
                for column in (table.c.source_id, table.c.target_source_id):
                    for row in conn.execute(
                        select(table.c.source_id, table.c.target_source_id).where(column.in_(chunk))
                    ):
                        found.update(row)
        return found

    def _write_transaction(self):
        return self.engine.begin()

    def save(
        self,
        corpus: Corpus,
        confidential: Iterable[str] = (),
        *,
        lift_privacy_block: bool = False,
        bounded: bool = False,
        works: Iterable[str] | None = None,
    ) -> None:
        """Write the corpus and, in the same transaction, what it changed in the public change log. A work
        in ``confidential`` that this write takes out of public view is withdrawn for a reason that must not
        be told (changes.record.publish). Only a save that says ``lift_privacy_block`` may take a record out
        of an operator's privacy block (migration 0054); no publishing run or seed says it.

        On PostgreSQL a save holds the catalogue lock (CATALOGUE_LOCK) exclusively: one at a time. A
        ``bounded`` save (a routine run's, of the corpus Store.load_works read for ``works``: S2 M7 step 4,
        AR20) holds it shared, with a lock per work it holds and per reference row it writes, and a shared
        lock per reference row it only read, taken in ID order (lock_plan). It then reads those works
        again and refuses if anything differs from what it read, a row added since included (_recheck):
        saves of different works commit at once, a save of
        the same work waits, and any whole-catalogue writer excludes them all. Before the change feed has
        its baseline every save is exclusive: a baseline covers the whole catalogue."""
        given, loaded = corpus, corpus._loaded
        corpus = Corpus.model_validate(corpus.model_dump(mode="json"))
        written: dict[tuple[str, str], str] = {}
        status_changes: dict[str, list[str]] = {}
        scope = sorted(set(works)) if works is not None else None
        bounded = bounded and loaded is not None and scope is not None
        with self._write_transaction() as conn:
            check_legacy_authority(conn, write=True)
            if conn.dialect.name == "postgresql":
                # Read without a lock: a baseline is made once, never unmade (AG-M7S4-02).
                from changes.record import feed_baselined

                bounded = bounded and feed_baselined(conn)
                if bounded:
                    conn.execute(text(f"SELECT pg_advisory_xact_lock_shared({CATALOGUE_LOCK})"))
                    for key, exclusive in lock_plan(corpus, loaded):
                        mode = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
                        conn.execute(text(f"SELECT {mode}({WORK_LOCK})"), {"key": key})
                    _recheck(conn, loaded, scope)
                else:  # one whole-catalogue write at a time, on any instance
                    conn.execute(text(f"SELECT pg_advisory_xact_lock({CATALOGUE_LOCK})"))
                if lift_privacy_block:
                    conn.execute(text("SELECT set_config('open_alvary.lift_privacy_block', 'on', true)"))
            # AR09, under the write lock: no merged ID becomes public again as its own record, whatever
            # the caller planned from. Read before this write changes any former_ids.
            changed_public = [
                r.source_id
                for r in corpus.rights
                if r.metadata_public
                and (loaded is None or loaded.get(("rights", r.id)) != _digest(r.model_dump(mode="json")))
            ]
            merged = merged_ids(conn) & set(changed_public) if changed_public else set()
            # An operator's hold (corpus.privacy_hold), read under the lock: it may be newer than what the
            # caller planned from (AG-M7S4-04). Only lift-privacy-block takes a work out of it.
            held_back = (
                privacy_held(conn) & set(changed_public)
                if changed_public and not lift_privacy_block
                else set()
            )
            merges: list[tuple[str, str]] = []
            for name, table in tables.items():
                for model in getattr(corpus, name):
                    payload = model.model_dump(mode="json")
                    written[(name, model.id)] = _digest(payload)
                    was = loaded.get((name, model.id)) if loaded is not None else None
                    if was is not None and was == _digest(payload):
                        continue  # the caller left it as loaded: whatever is stored now stays
                    old = conn.scalar(select(table.c.payload).where(table.c.id == model.id).with_for_update())
                    stored = None if old is None else _digest(old)
                    if loaded is not None and was != stored:
                        raise Conflict(
                            f"The catalogue changed while this was prepared ({name} {model.id}): nothing was "
                            "written. Run it again."
                        )
                    if stored == _digest(payload):
                        continue  # unchanged: never written back
                    if (
                        name == "rights"
                        and payload.get("metadata_public")
                        and not (old or {}).get("metadata_public")
                        and payload["source_id"] in merged
                    ):
                        raise MergedRefused(f"{payload['source_id']} was {MERGED_REFUSED}")
                    if (
                        name == "rights"
                        and payload.get("metadata_public")
                        and not (old or {}).get("metadata_public")
                        and payload["source_id"] in held_back
                    ):
                        raise Conflict(
                            f"{payload['source_id']} was held back by an operator while this was prepared: "
                            "nothing was written. Run it again."
                        )
                    if name == "sources":
                        gained = set(payload.get("former_ids") or ()) - set(
                            (old or {}).get("former_ids") or ()
                        )
                        merges += [(work, model.id) for work in sorted(gained)]
                    review_fields = (
                        {"verification_status", "content_verifier", "content_verified_at"}
                        if name == "versions"
                        else set()
                    )
                    # A field added to the contract later reads as unset on rows stored before it (DAT-08).
                    if (
                        name in {"versions", "structure"}
                        and old is not None
                        and any(
                            old.get(key) != payload.get(key)
                            for key in set(old) | set(payload)
                            if key not in review_fields
                        )
                    ):
                        raise ValueError(f"{name} are immutable; create a new version")
                    # Compare the locked source, even on the first write after upgrade.
                    # Only field names reach the recorder. Never put status notes or details in event data.
                    if name == "sources" and old is not None:
                        changed = [
                            field
                            for field in ("legal_status_detail", "status_as_of", "status_note")
                            if old.get(field) != payload.get(field)
                        ]
                        # Details first published with a record that had none correct nothing.
                        if old.get("details") and old["details"] != payload.get("details"):
                            changed.append("details")
                        if changed:
                            status_changes[model.id] = changed
                    row = {
                        "id": model.id,
                        "payload": payload,
                        **{key: payload[key] for key in RELATIONS[name]},
                    }
                    if old is None:
                        conn.execute(table.insert().values(**row))
                    else:
                        conn.execute(table.update().where(table.c.id == model.id).values(**row))
            # An ID this write merges leaves public view in it, as publishing's merge does (AG-AR09-01). A
            # bounded corpus (load_works) may not hold the merged work: its stored rights row answers then.
            public_now = {r.source_id for r in corpus.rights if r.metadata_public}
            held = {r.source_id for r in corpus.rights}
            outside = sorted({work for work, _kept in merges} - held)
            rights_table = tables["rights"]
            for start in range(0, len(outside), 500):  # batched like load_works (AG-M7S1-02)
                public_now |= {
                    source_id
                    for source_id, payload in conn.execute(
                        select(rights_table.c.source_id, rights_table.c.payload).where(
                            rights_table.c.source_id.in_(outside[start : start + 500])
                        )
                    )
                    if (payload or {}).get("metadata_public")
                }
            if still_public := sorted({work for work, _kept in merges} & public_now):
                raise MergedRefused(f"{', '.join(still_public)} merged but left public: {MERGED_REFUSED}")
            # Each ID this write merges, kept for good in the same transaction (migration 0073).
            ledger = _merged_identity_table(conn) if merges else None
            for work, kept in merges if ledger else ():
                conn.execute(
                    text(
                        f"INSERT INTO {ledger} (work_id, merged_into) VALUES (:w, :k) ON CONFLICT (work_id) DO NOTHING"
                    ),
                    {"w": work, "k": kept},
                )
            # SUB C1: what this write changed in the public catalogue, recorded before it commits.
            from changes.record import publish

            affected = {s.id for s in corpus.sources} | {r.source_id for r in corpus.rights}
            # What a publishing run copies beside the records (which series each was published in), in
            # this transaction and before its changes are recorded, so that they are one change.
            if self.before_changes is not None and conn.dialect.name == "postgresql":
                concerned = affected | {v.source_id for v in corpus.versions}
                # A bounded save holds only its own works: the copy writes for those and no other.
                locked = (
                    {key.removeprefix("open-alvary:work:") for key in work_lock_keys(corpus)}
                    if bounded
                    else None
                )
                affected |= set(self.before_changes(conn, concerned, only=locked))
            publish(
                conn,
                affected | {v.source_id for v in corpus.versions},
                confidential=confidential,
                status_changes=status_changes,
                late_fence=bounded,
            )
        if loaded is not None:  # saved: what it holds is now what the store holds of it
            given._loaded = loaded | written


# The catalogue lock every whole-catalogue writer holds exclusively and a bounded save holds shared, and the
# lock of one work or one reference row a bounded save holds (Store.save, lock_plan).
CATALOGUE_LOCK = "hashtextextended('open-alvary:catalogue', 0)"
WORK_LOCK = "hashtextextended(:key, 0)"


def lock_plan(corpus: Corpus, loaded: dict | None = None) -> list[tuple[str, bool]]:
    """The locks a bounded save takes, each key with whether it is exclusive, sorted by key so two saves
    never wait on each other in a circle. Exclusive: every work the corpus holds (load_works read them all:
    the named works and both ends of their links), every ID merged into one of them, and each reference
    row (jurisdiction, authority, language) it adds or changes from what was ``loaded``. Shared: each
    reference row it read and leaves as read. Every save reads them all, so an exclusive lock on each would
    make all bounded saves one at a time (AG-M7S4-01); shared, they let saves run together while a save
    that changes one waits for those that read it. A key needs no row, so a work or reference row not yet
    created is fenced too."""
    exclusive = set(work_lock_keys(corpus, loaded))
    shared = {
        f"open-alvary:{name}:{m.id}" for name in REFERENCE_TABLES for m in getattr(corpus, name)
    } - exclusive
    return sorted([(key, True) for key in exclusive] + [(key, False) for key in shared])


def work_lock_keys(corpus: Corpus, loaded: dict | None = None) -> list[str]:
    """The exclusive keys of lock_plan, sorted."""
    works = {s.id for s in corpus.sources} | {r.source_id for r in corpus.rights}
    works |= {v.source_id for v in corpus.versions} | {n.source_id for n in corpus.structure}
    works |= {c.source_id for c in corpus.citations}
    works |= {w for a in corpus.amendments for w in (a.source_id, a.target_source_id)}
    works |= {old for s in corpus.sources for old in s.former_ids}
    keys = {f"open-alvary:work:{w}" for w in works}
    loaded = loaded or {}
    keys |= {
        f"open-alvary:{name}:{m.id}"
        for name in REFERENCE_TABLES
        for m in getattr(corpus, name)
        if loaded.get((name, m.id)) != _digest(m.model_dump(mode="json"))
    }
    return sorted(keys)


def _recheck(conn: Connection, loaded: dict[tuple[str, str], str], works: list[str]) -> None:
    """Under the work locks: these works read again as load_works read them, and the result is what the
    corpus was read with (AR20, "recheck the plan and input revisions under the fence"). A row changed or
    gone since refuses the save, and so does a row added since (AG-M7S4-04: a link added to a locked work).
    Reference rows are checked only for change: one added beside them is another save's."""
    now = {
        (name, payload["id"]): _digest(payload)
        for name, payloads in _read_works(conn, works).items()
        for payload in payloads
    }
    read = {key for key in loaded if key[0] not in REFERENCE_TABLES}
    added = {key for key in now if key[0] not in REFERENCE_TABLES} - read
    changed = sorted(key for key in loaded if now.get(key) != loaded[key]) + sorted(added)
    if changed:
        name, row_id = changed[0]
        raise Conflict(
            f"The catalogue changed while this was prepared ({name} {row_id}): nothing was written. Run it again."
        )


# What the catalogue says to readers about a source; its file stays the authority for these.
CATALOGUE_TEXT = ("summary", "year", "catalogue_note")


def seed(store: Store) -> None:
    catalogue = Corpus.model_validate_json((ROOT / "ingestion/catalogue/ng.json").read_text())
    # Do not overwrite a maintainer's later review when rerunning bootstrap: existing records keep
    # everything but the catalogue's reader-facing text, which follows the file.
    current = store.load()
    for name in Corpus.model_fields:
        existing = {m.id for m in getattr(current, name)}
        getattr(current, name).extend(m for m in getattr(catalogue, name) if m.id not in existing)
    written = {s.id: s for s in catalogue.sources}
    current.sources = [
        s.model_copy(update={f: getattr(written[s.id], f) for f in CATALOGUE_TEXT}) if s.id in written else s
        for s in current.sources
    ]
    # A link between records written in the file is reviewed there (whether it has been checked
    # against the official text), so it follows the file; links made by publishing are left alone.
    links = {a.id: a for a in catalogue.amendments}
    current.amendments = [links.get(a.id, a) for a in current.amendments]
    store.save(current)
