"""The documents the review workbench serves, kept as verified generations (S2 M7 step 6, AR23).

The collections' manifests are outside the review database and can be missing, corrupt or cut short. The
queue must never take that for documents leaving. At each start the workbench reads the manifests into a
candidate generation and checks it against the one it serves (the head). The candidate is refused when:

- a collection's manifest (or, for a first collection in the corpus store, its mirror) cannot be read;
- a document still listed has lost its reading;
- too many documents would leave at once: more than MAX_REMOVED_SHARE of the head (at least
  MAX_REMOVED_FLOOR), every document of the head, or every document of one collection (a manifest cut
  short, emptied, or a collection dropped from ALVARY_REVIEW_COLLECTIONS). An operator who has looked lets
  it through with ``python -m workbench.inventory rebuild --allow-removals N``;
- a manifest read again from its file or bucket after the candidate is written differs from what was read
  (the watermark).

Refused, the head stays, the library serves the head's documents from the collections the head recorded
(Library.adopt), and the queue says it is updating. Otherwise the candidate is written whole and exposed by
moving the head from the generation it was checked against, in one transaction: a head another copy moved
meanwhile is never overwritten. A candidate equal to the head writes nothing. An ID two collections list is
served once, from the first collection that has its reading, and is reported. No queue page reads a
manifest.
"""

import argparse
import hashlib
import json
import logging
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from workbench.store import Store, inventory_document, inventory_generation, inventory_head

log = logging.getLogger(__name__)

# As publishing's mass take-down check (operations.publish.MASS_TAKE_DOWN_*): more than this share of the
# documents served, or this many at least, leaving at once is not a day's changes.
MAX_REMOVED_SHARE = 0.10
MAX_REMOVED_FLOOR = 5


@dataclass
class Status:
    generation: int | None
    state: str  # current | updating
    duplicates: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    # When the list served was last found right (C1): at this start when current, and when it was made the
    # list in use while a newer one could not be checked.
    checked_at: datetime | None = None

    def shown(self) -> dict:
        """As the queue says it: never the reasons, which name files and errors (they are logged)."""
        checked = self.checked_at.isoformat() if self.checked_at else None
        return {"generation": self.generation, "state": self.state, "duplicates": self.duplicates,
                "checked_at": checked}  # fmt: skip


def _sha(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def source_key(staging, place=None) -> str:
    """A collection as the inventory names it: its folder (or a bucket's cache folder), the same at
    every start, read or not; its place where not even that could be worked out."""
    return str(staging if staging is not None else place)


def _header(manifest: dict) -> dict:
    """What a manifest says besides its documents: kept with each generation, so a collection that cannot
    be read, or was dropped, is still found where its readings are (Library.adopt)."""
    return {k: v for k, v in manifest.items() if k not in ("documents", "acts")}


@dataclass
class Head:
    generation: int | None = None
    digest: str | None = None
    rows: dict[str, dict] = field(default_factory=dict)
    sources: dict[str, dict] = field(default_factory=dict)
    duplicates: list[str] = field(default_factory=list)
    exposed_at: datetime | None = None


def _head(conn) -> Head:
    held = conn.execute(select(inventory_head.c.generation, inventory_head.c.exposed_at)).first()
    if held is None:
        return Head()
    generation = held.generation
    row = conn.execute(
        select(
            inventory_generation.c.digest, inventory_generation.c.sources, inventory_generation.c.duplicates
        ).where(inventory_generation.c.id == generation)
    ).first()
    rows = conn.execute(
        select(inventory_document).where(
            inventory_document.c.generation == generation, inventory_document.c.tombstone.is_(False)
        )
    ).all()
    return Head(generation, row.digest, {r.document_id: dict(r._mapping) for r in rows}, row.sources or {},
                list(row.duplicates or []), held.exposed_at)  # fmt: skip


def served(store: Store) -> Head:
    """The head generation: its documents and the collections it recorded."""
    with store.engine.connect() as conn:
        return _head(conn)


def candidate(library, head: Head, allow_removals: int = 0):
    """The documents the manifests list now, beside the head: (entries by ID as (collection, entry),
    tombstones, duplicates, sources, reasons to refuse)."""
    reasons = [
        f"{source_key(s, place)}: its collection could not be read ({why})"
        for place, s, why in library.unreadable
    ]
    unreadable = {source_key(s, place) for place, s, _why in library.unreadable}
    entries: dict[str, tuple[str, dict]] = {}
    listed_by: Counter = Counter()
    sources = {}
    for manifest, staging in library.collections:
        key = source_key(staging)
        documents = manifest.get("documents") or []
        sources[key] = {"sha256": _sha(documents), "documents": len(documents), "header": _header(manifest)}
        for document in documents:
            doc_id = document["id"]
            listed_by[doc_id] += 1
            if doc_id in entries:
                continue
            listed = {
                **document,
                "jurisdiction": document.get("jurisdiction") or manifest.get("jurisdiction"),
                "collection": manifest.get("collection"),
            }
            if not (manifest.get("_remote") or (staging / f"{doc_id}.reading.json").exists()):
                if doc_id in head.rows and head.rows[doc_id]["collection"] == key:
                    reasons.append(f"{doc_id}: still listed by {key}, but its reading is missing")
                continue  # listed, not read yet: not served until it is
            entries[doc_id] = (key, listed)
    for key in unreadable:
        sources[key] = {
            "unreadable": True,
            **({"header": head.sources[key]["header"]} if key in head.sources else {}),
        }
    duplicates = sorted(doc_id for doc_id, n in listed_by.items() if n > 1)
    removed = sorted(set(head.rows) - set(entries))
    if allow_removals < len(removed):
        limit = max(MAX_REMOVED_FLOOR, int(len(head.rows) * MAX_REMOVED_SHARE))
        before = Counter(row["collection"] for row in head.rows.values())
        after = Counter(key for key, _entry in entries.values())
        emptied = sorted(key for key in before if not after.get(key))
        if len(removed) > limit or len(removed) == len(head.rows) or emptied:
            why = f"{len(removed)} of {len(head.rows)} documents would leave at once"
            why += f", every one of {', '.join(emptied)}" if emptied else ""
            reasons.append(
                f"{why}: a manifest cut short or a collection left out looks like this. If it is right: "
                f"python -m workbench.inventory rebuild --allow-removals {len(removed)}"
            )
    return entries, removed, duplicates, sources, reasons


def _digest(entries) -> str:
    return _sha([[doc_id, key, _sha(entry)] for doc_id, (key, entry) in sorted(entries.items())])


def changed_since_read(library, sources: dict[str, dict]) -> str | None:
    """The watermark: each manifest read again from its file or bucket. Why it no longer matches what the
    candidate was built from, or None."""
    for key, reread in library.rereaders().items():
        if sources.get(key, {}).get("unreadable"):
            continue
        try:
            manifest = reread()
        except Exception as error:  # noqa: BLE001 - any failure to read it again refuses the candidate
            return f"{key}: its manifest could not be read again ({type(error).__name__})"
        recorded = sources.get(key, {})
        # Its documents and what it says besides them (AG-M7S6AF-01): a header the generation keeps is
        # what Library.adopt finds the collection by. The place the library added itself (_remote) is not
        # in the file.
        header = {k: v for k, v in _header(manifest).items() if k != "_remote"}
        kept = {k: v for k, v in (recorded.get("header") or {}).items() if k != "_remote"}
        if _sha(manifest.get("documents") or []) != recorded.get("sha256") or _sha(header) != _sha(kept):
            return f"{key}: its manifest changed while it was read"
    return None


def _write_rows(conn, rows: list[dict]) -> None:
    for start in range(0, len(rows), 500):
        conn.execute(insert(inventory_document), rows[start : start + 500])


def _refuse(store: Store, generation: int, reasons: list[str]) -> None:
    with store.engine.begin() as conn:
        conn.execute(
            update(inventory_generation)
            .where(inventory_generation.c.id == generation, inventory_generation.c.state == "building")
            .values(state="refused", finished_at=datetime.now(UTC), reasons=reasons)
        )


def refresh(store: Store, library, *, allow_removals: int = 0) -> Status:
    """Read the manifests into a candidate and expose it if it checks, else keep the head (module doc)."""
    started = datetime.now(UTC)
    head = served(store)
    entries, removed, duplicates, sources, reasons = candidate(library, head, allow_removals)
    digest = _digest(entries)
    if not reasons and digest == head.digest:
        why = changed_since_read(library, sources)
        if why is None:
            return _settled(store, head, digest, duplicates)
        reasons.append(why)
    if reasons:
        with store.engine.begin() as conn:
            conn.execute(
                insert(inventory_generation).values(
                    state="refused", started_at=started, finished_at=datetime.now(UTC), sources=sources,
                    digest=digest, documents=len(entries), tombstones=len(removed), duplicates=duplicates,
                    reasons=reasons,
                )
            )  # fmt: skip
        return _updating(store, reasons)
    with store.engine.begin() as conn:
        generation = conn.execute(
            insert(inventory_generation).values(
                state="building", started_at=started, sources=sources, digest=digest,
                documents=len(entries), tombstones=len(removed), duplicates=duplicates, reasons=[],
            )
        ).inserted_primary_key[0]  # fmt: skip
    failure = ["another instance exposed one meanwhile"]
    try:
        rows = [
            {"generation": generation, "document_id": doc_id, "collection": key, "work": entry.get("work") or doc_id,
             "entry_sha256": _sha(entry), "entry": entry, "tombstone": False}
            for doc_id, (key, entry) in sorted(entries.items())
        ] + [
            {"generation": generation, "document_id": doc_id, "collection": head.rows[doc_id]["collection"],
             "work": head.rows[doc_id]["work"], "entry_sha256": head.rows[doc_id]["entry_sha256"],
             "entry": head.rows[doc_id]["entry"], "tombstone": True}
            for doc_id in removed
        ]  # fmt: skip
        with store.engine.begin() as conn:
            _write_rows(conn, rows)
        if why := changed_since_read(library, sources):
            _refuse(store, generation, [why])
            return _updating(store, [why])
        exposed = _expose(store, generation, head, entries)
        if exposed:
            return Status(generation, "current", duplicates, checked_at=datetime.now(UTC))
        if exposed is False:
            return _updating(store, [f"generation {generation} was not written whole"])
    except IntegrityError:  # two first heads at once: the other one won
        pass
    except Exception as error:  # anything else: the generation is refused for what happened (AG-M7S6AF-02)
        failure = [f"it failed while being written ({type(error).__name__})"]
        raise
    finally:
        _refuse(store, generation, failure)  # only if still building
    return _overtaken(store, digest)


def _expose(store: Store, generation: int, head: Head, entries) -> bool | None:
    """Move the head to ``generation`` if it is still where it was checked against and the generation was
    written whole: True; False when it was not written whole; None if another copy moved the head."""
    with store.engine.begin() as conn:
        written = conn.scalar(
            select(func.count())
            .select_from(inventory_document)
            .where(inventory_document.c.generation == generation, inventory_document.c.tombstone.is_(False))
        )
        if written != len(entries):
            why = f"written {written} of {len(entries)} documents"
            conn.execute(
                update(inventory_generation)
                .where(inventory_generation.c.id == generation)
                .values(state="refused", finished_at=datetime.now(UTC), reasons=[why])
            )
            return False
        now = datetime.now(UTC)
        if head.generation is None:
            conn.execute(insert(inventory_head).values(singleton=True, generation=generation, exposed_at=now))
        else:
            moved = conn.execute(
                update(inventory_head)
                .where(inventory_head.c.singleton.is_(True), inventory_head.c.generation == head.generation)
                .values(generation=generation, exposed_at=now)
            )
            if moved.rowcount != 1:
                return None
        conn.execute(
            update(inventory_generation)
            .where(inventory_generation.c.id == generation)
            .values(state="verified", finished_at=now)
        )
    return True


def _updating(store: Store, reasons: list[str]) -> Status:
    """Refused: the head served now (another copy may have moved it), said as updating."""
    for reason in reasons:
        log.warning("inventory: %s", reason)
    head = served(store)
    return Status(head.generation, "updating", head.duplicates, reasons, head.exposed_at)


def _settled(store: Store, head: Head, digest: str, duplicates: list[str]) -> Status:
    """Nothing changed: current if the head is still the one read, else as another copy left it."""
    if served(store).generation == head.generation:
        return Status(head.generation, "current", duplicates, checked_at=datetime.now(UTC))
    return _overtaken(store, digest)


def _overtaken(store: Store, digest: str) -> Status:
    """Another instance exposed a generation while this one read (copies starting after a release). It is
    never overwritten: the same documents are current; others are served from it, said as updating, until
    the next start or rebuild reads the manifests again."""
    head = served(store)
    if head.generation is not None and head.digest == digest:
        return Status(head.generation, "current", head.duplicates, checked_at=datetime.now(UTC))
    why = "another instance exposed a different generation meanwhile"
    log.warning("inventory: %s", why)
    return Status(head.generation, "updating", head.duplicates, [why], head.exposed_at)


class Served:
    """What one workbench process serves: refreshed once, at its start or its first request."""

    def __init__(self, store: Store, library):
        self.store, self.library = store, library
        self.status: Status | None = None
        self._lock = threading.Lock()

    def ensure(self) -> Status:
        with self._lock:
            if self.status is None:
                self.status = refresh(self.store, self.library)
                head = served(self.store)
                if self.status.state != "current":
                    # The manifests as read now are not served: the verified generation is.
                    self.library.adopt(head.rows, head.sources)
                elif self.status.duplicates:
                    self.library.keep_one(head.rows)
            return self.status


def main(argv=None) -> int:
    from workbench import content
    from workbench.store import connect

    parser = argparse.ArgumentParser(prog="python -m workbench.inventory")
    sub = parser.add_subparsers(dest="command", required=True)
    rebuild = sub.add_parser("rebuild", help="read the manifests and expose them if they check")
    rebuild.add_argument("--database", required=True)
    rebuild.add_argument("--allow-removals", type=int, default=0)
    args = parser.parse_args(argv)
    store = Store(connect(args.database))
    status = refresh(store, content.Library(tolerant=True), allow_removals=args.allow_removals)
    print(json.dumps({**status.shown(), "reasons": status.reasons}, indent=2))
    return 0 if status.state == "current" else 1


if __name__ == "__main__":
    raise SystemExit(main())
