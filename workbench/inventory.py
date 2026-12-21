"""The documents the review workbench serves, kept as verified generations (S2 M7 step 6, AR23).

The collections' manifests are outside the review database and can be missing, corrupt or cut short. The
queue must never take that for documents leaving. At each start the workbench reads the manifests into a
candidate generation and checks it against the one it serves (the head):

- a manifest that cannot be read keeps its collection's documents as they were;
- a document still listed whose reading went missing is an inconsistency, not a removal;
- more documents leaving at once than MAX_REMOVED_SHARE of the head (at least MAX_REMOVED_FLOOR), as a
  cut-short manifest would look, waits for an operator (``python -m workbench.inventory rebuild
  --allow-removals N``);
- a manifest that changed while it was read is read again at the next start;
- an ID two collections list is one document, from the first collection that lists it, and is reported.

A candidate with any of these is refused: the head stays, the library serves the head's documents
(Library.adopt), and the queue says it is updating. Otherwise it is written whole, then exposed by moving
the head in one transaction, and the library goes on serving what it read, which is what the head now
holds. A candidate equal to the head writes nothing. No queue page reads a manifest.
"""

import argparse
import hashlib
import json
import logging
import threading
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

    def shown(self) -> dict:
        """As the queue says it: never the reasons, which name files and errors (they are logged)."""
        return {"generation": self.generation, "state": self.state, "duplicates": self.duplicates}


def _sha(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def source_key(staging, place=None) -> str:
    """A collection as the inventory names it: its folder (or a bucket's cache folder), the same at
    every start, read or not; its place where not even that could be worked out."""
    return str(staging if staging is not None else place)


def _read(library) -> tuple[list[tuple[str, dict, object]], list[tuple[str, object, str]]]:
    """The readable collections as (key, manifest, staging) and the unreadable as (key, staging, why)."""
    readable = [(source_key(s), m, s) for m, s in library.collections]
    unreadable = [(source_key(s, place), s, why) for place, s, why in library.unreadable]
    return readable, unreadable


def _head(conn) -> tuple[int | None, str | None, dict[str, dict]]:
    row = conn.execute(select(inventory_head.c.generation)).first()
    if row is None:
        return None, None, {}
    generation = row.generation
    digest = conn.scalar(select(inventory_generation.c.digest).where(inventory_generation.c.id == generation))
    rows = conn.execute(
        select(inventory_document).where(
            inventory_document.c.generation == generation, inventory_document.c.tombstone.is_(False)
        )
    ).all()
    return generation, digest, {r.document_id: dict(r._mapping) for r in rows}


def served(store: Store) -> tuple[int | None, list[tuple[str, dict]]]:
    """The head generation and its documents, in ID order: (collection, entry as its manifest listed it)."""
    with store.engine.connect() as conn:
        generation, _digest, rows = _head(conn)
    return generation, [(rows[i]["collection"], rows[i]["entry"]) for i in sorted(rows)]


def candidate(library, head: dict[str, dict], allow_removals: int = 0):
    """The documents the manifests list now, beside the head: (entries by ID, tombstones, duplicates,
    source fingerprints, reasons to refuse)."""
    readable, unreadable = _read(library)
    reasons = [f"{key}: its manifest could not be read ({why})" for key, _s, why in unreadable]
    entries: dict[str, tuple[str, dict]] = {}
    duplicates: set[str] = set()
    fingerprints = {}
    for key, manifest, staging in readable:
        documents = manifest.get("documents") or []
        fingerprints[key] = {"sha256": _sha(documents), "documents": len(documents)}
        for document in documents:
            doc_id = document["id"]
            if doc_id in entries:
                duplicates.add(doc_id)
                continue
            listed = {
                **document,
                "jurisdiction": document.get("jurisdiction") or manifest.get("jurisdiction"),
                "collection": manifest.get("collection"),
            }
            if not (manifest.get("_remote") or (staging / f"{doc_id}.reading.json").exists()):
                if doc_id in head:
                    reasons.append(f"{doc_id}: still listed by {key}, but its reading is missing")
                continue  # listed, not read yet: not served until it is
            entries[doc_id] = (key, listed)
    # A collection that could not be read keeps what it had; an ID listed twice is still served once.
    kept = {key for key, _s, _w in unreadable}
    for doc_id, row in head.items():
        if row["collection"] in kept and doc_id not in entries:
            entries[doc_id] = (row["collection"], row["entry"])
    for key, _s, _w in unreadable:
        fingerprints[key] = {"unreadable": True}
    removed = sorted(set(head) - set(entries))
    limit = max(MAX_REMOVED_FLOOR, int(len(head) * MAX_REMOVED_SHARE))
    if len(removed) > limit and allow_removals < len(removed):
        reasons.append(
            f"{len(removed)} of {len(head)} documents would leave at once, more than {limit}: a manifest "
            f"cut short looks like this. If it is right: python -m workbench.inventory rebuild "
            f"--allow-removals {len(removed)}"
        )
    return entries, removed, sorted(duplicates), fingerprints, reasons


def _digest(entries) -> str:
    return _sha([[doc_id, key, _sha(entry)] for doc_id, (key, entry) in sorted(entries.items())])


def refresh(store: Store, library, *, allow_removals: int = 0) -> Status:
    """Read the manifests into a candidate and expose it if it checks, else keep the head (module doc)."""
    started = datetime.now(UTC)
    with store.engine.connect() as conn:
        base, base_digest, head = _head(conn)
    entries, removed, duplicates, fingerprints, reasons = candidate(library, head, allow_removals)
    # The watermark: a manifest changed while it was read is not exposed half old, half new.
    again = candidate(library, head, allow_removals)[3]
    if again != fingerprints:
        reasons.append("a manifest changed while it was read")
    digest = _digest(entries)
    if reasons:
        with store.engine.begin() as conn:
            conn.execute(
                insert(inventory_generation).values(
                    state="refused", started_at=started, finished_at=datetime.now(UTC), sources=fingerprints,
                    digest=digest, documents=len(entries), tombstones=len(removed), duplicates=duplicates,
                    reasons=reasons,
                )
            )  # fmt: skip
        for reason in reasons:
            log.warning("inventory: %s", reason)
        return Status(base, "updating", duplicates, reasons)
    if digest == base_digest:
        with store.engine.connect() as conn:
            if conn.scalar(select(inventory_head.c.generation)) == base:
                return Status(base, "current", duplicates)
        return _overtaken(store, digest, duplicates)
    with store.engine.begin() as conn:
        generation = conn.execute(
            insert(inventory_generation).values(
                state="building", started_at=started, sources=fingerprints, digest=digest,
                documents=len(entries), tombstones=len(removed), duplicates=duplicates, reasons=[],
            )
        ).inserted_primary_key[0]  # fmt: skip
        rows = [
            {"generation": generation, "document_id": doc_id, "collection": key, "work": entry.get("work") or doc_id,
             "entry_sha256": _sha(entry), "entry": entry, "tombstone": False}
            for doc_id, (key, entry) in sorted(entries.items())
        ] + [
            {"generation": generation, "document_id": doc_id, "collection": head[doc_id]["collection"],
             "work": head[doc_id]["work"], "entry_sha256": head[doc_id]["entry_sha256"],
             "entry": head[doc_id]["entry"], "tombstone": True}
            for doc_id in removed
        ]  # fmt: skip
        for start in range(0, len(rows), 500):
            conn.execute(insert(inventory_document), rows[start : start + 500])
    try:
        with store.engine.begin() as conn:
            # Exposed only over the head it was checked against, and only whole.
            if conn.dialect.name == "postgresql":
                current = conn.scalar(select(inventory_head.c.generation).with_for_update())
            else:
                current = conn.scalar(select(inventory_head.c.generation))
            written = conn.scalar(
                select(func.count())
                .select_from(inventory_document)
                .where(
                    inventory_document.c.generation == generation, inventory_document.c.tombstone.is_(False)
                )
            )
            now = datetime.now(UTC)
            if current == base and written == len(entries):
                conn.execute(
                    update(inventory_generation)
                    .where(inventory_generation.c.id == generation)
                    .values(state="verified", finished_at=now)
                )
                if current is None:
                    conn.execute(
                        insert(inventory_head).values(singleton=True, generation=generation, exposed_at=now)
                    )
                else:
                    conn.execute(update(inventory_head).values(generation=generation, exposed_at=now))
                return Status(generation, "current", duplicates)
            conn.execute(
                update(inventory_generation)
                .where(inventory_generation.c.id == generation)
                .values(state="refused", finished_at=now, reasons=["another instance exposed one meanwhile"])
            )
    except IntegrityError:  # two first heads at once: the other one won
        pass
    return _overtaken(store, digest, duplicates)


def _overtaken(store: Store, digest: str, duplicates: list[str]) -> Status:
    """Another instance exposed a generation while this one read (copies starting after a release). It is
    never overwritten: the same documents are current; others are served from it, said as updating, until
    the next start or rebuild reads the manifests again."""
    with store.engine.connect() as conn:
        current = conn.scalar(select(inventory_head.c.generation))
        theirs = conn.scalar(
            select(inventory_generation.c.digest).where(inventory_generation.c.id == current)
        )
    if current is not None and theirs == digest:
        return Status(current, "current", duplicates)
    why = "another instance exposed a different generation meanwhile"
    log.warning("inventory: %s", why)
    return Status(current, "updating", duplicates, [why])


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
                if self.status.state != "current":
                    # The manifests as read now are not served: the verified generation is.
                    self.library.adopt(served(self.store)[1])
                elif self.status.duplicates:
                    self.library.drop_duplicates()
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
