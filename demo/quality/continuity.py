"""Disposable M2/M3 implementation of independent decisions and recovery.

Keep the SQLite file outside the catalogue being lost. In this exercise an external
observer retains the head. A local file does not prove independent storage or custody.
"""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from operations.journal import GENESIS, chain


class Closed(RuntimeError):
    """A required fact cannot be established."""


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


DOMAINS = {"publication", "account", "subscription"}
DENIALS = {
    "publication": {"deny", "revoke"},
    "account": {"close", "erase", "revoke_key", "remove_role"},
    "subscription": {"opt_out", "suppress"},
}
EFFECTS = {"payment", "delivery", "quota"}


@dataclass
class Projection:
    head: tuple = (0, GENESIS)
    floors: dict = field(default_factory=dict)
    blocked: set = field(default_factory=set)
    erased: set = field(default_factory=set)
    bindings: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    outcomes: dict = field(default_factory=dict)
    revisions: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)
    effects: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    selections: dict = field(default_factory=dict)
    epoch: str | None = None

    def apply(self, op, entry):
        kind = entry["kind"]
        if kind == "open":
            if self.epoch:
                raise Closed("Unclosed epoch")
            self.epoch = op
        elif kind == "close_epoch":
            if self.epoch != entry["epoch"]:
                raise Closed("Wrong epoch")
            self.epoch = None
        elif kind == "deny":
            domain = entry["domain"]
            subject = (domain, entry["subject"])
            if entry["action"] not in DENIALS.get(domain, set()):
                raise Closed("Unknown denial")
            allocator = "account" if domain == "subscription" else domain
            self.floors[allocator] = self.floors.get(allocator, 0) + 1
            if "allocated" in entry and entry["allocated"] != self.floors[allocator]:
                raise Closed("Discontinuous denial allocation")
            self.blocked.add(subject)
            if entry["action"] == "erase":
                self.erased.add(subject)
        elif kind == "reserve":
            version = entry["version"]
            if self.bindings.setdefault(version, entry["binding"]) != entry["binding"]:
                raise Closed("Issued identity changed")
            self.pending[op] = entry
        elif kind in {"commit", "abort"}:
            request = entry["request"]
            if request not in self.pending:
                raise Closed("No outstanding reservation")
            candidate = self.pending.pop(request)
            self.outcomes[request] = kind
            if kind == "commit":
                if ("publication", candidate["subject"]) in self.blocked:
                    raise Closed("Denied")
                key = candidate["key"]
                revision = self.revisions.get(key, 0) + 1
                self.revisions[key] = revision
                self.floors["publication"] = self.floors.get("publication", 0) + 1
                self.events.append(
                    {
                        "key": key,
                        "revision": revision,
                        "event_id": op,
                        "request": request,
                        "version": candidate["version"],
                        "binding": candidate["binding"],
                        "subject": candidate["subject"],
                    }
                )
        elif kind == "activate":
            if not self.epoch or ("publication", entry["subject"]) in self.blocked:
                raise Closed("Activation fenced")
            self.selections[entry["subject"]] = entry["snapshot"]
            self.floors["publication"] = self.floors.get("publication", 0) + 1
            for item in entry["changes"]:
                key = item["key"]
                version = item["version"]
                if (
                    key.startswith("publish:")
                    and self.bindings.setdefault(version, item["binding"]) != item["binding"]
                ):
                    raise Closed("Conflicting issued version")
                revision = self.revisions.get(key, 0) + 1
                self.revisions[key] = revision
                self.events.append(
                    item
                    | {
                        "revision": revision,
                        "event_id": digest([op, key]),
                        "request": op,
                        "subject": entry["subject"],
                    }
                )
        elif kind == "intent":
            if entry["effect"] not in EFFECTS:
                raise Closed("Unknown external effect")
            if any((d, entry["subject"]) in self.blocked for d in DOMAINS):
                raise Closed("Denied")
            self.effects[op] = "unknown"
        elif kind == "settle":
            ref = entry["request"]
            if self.effects.get(ref) != "unknown" or entry["result"] not in {"accepted", "rejected"}:
                raise Closed("Ambiguous effect")
            self.effects[ref] = entry["result"]
        else:
            raise Closed("Unsupported operation")


class Ledger:
    def __init__(self, path, *, create=False):
        self.path = path
        if create:
            with path.open("xb"):
                pass
            with self.transaction() as db:
                db.execute(
                    "CREATE TABLE decisions(seq INTEGER PRIMARY KEY,op TEXT UNIQUE,body TEXT,seal TEXT)"
                )
                for action in ("update", "delete"):
                    db.execute(
                        f"CREATE TRIGGER no_{action} BEFORE {action} ON decisions BEGIN SELECT RAISE(ABORT,'immutable'); END"
                    )

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def read(db):
        p = Projection()
        for seq, op, body, seal in db.execute("SELECT * FROM decisions ORDER BY seq"):
            entry = json.loads(body)
            checksum = digest([op, entry])
            if seq != p.head[0] + 1 or seal != chain(p.head[1], seq, checksum):
                raise Closed("Missing decision")
            p.apply(op, entry)
            p.head = (seq, seal)
            p.receipts[op] = (checksum, seq, seal)
        return p

    def snapshot(self):
        with self.transaction() as db:
            return self.read(db)

    def append(self, op, kind, *, expected=None, **fields):
        entry = {"kind": kind, **fields}
        checksum = digest([op, entry])
        with self.transaction() as db:
            p = self.read(db)
            if op in p.receipts:
                receipt = p.receipts[op]
                if receipt[0] != checksum:
                    raise Closed("Conflicting retry")
                return receipt
            if kind != "deny" and expected is not None and p.head != expected:
                raise Closed("Stale checkpoint")
            if kind in {"reserve", "commit", "intent"} and not p.epoch:
                raise Closed("Epoch closed")
            p.apply(op, entry)
            seq = p.head[0] + 1
            seal = chain(p.head[1], seq, checksum)
            db.execute("INSERT INTO decisions VALUES(?,?,?,?)", (seq, op, encoded(entry), seal))
            return checksum, seq, seal

    def deny(self, op, domain, subject, action):
        return self.append(op, "deny", domain=domain, subject=digest(subject), action=action)

    def reserve(self, op, subject, key, version, binding):
        return self.append(
            op, "reserve", subject=digest(subject), key=key, version=version, binding=digest(binding)
        )


@dataclass
class Restore:
    ledger: Ledger
    witness: tuple
    generation: str = field(default_factory=lambda: uuid4().hex)
    feed: str | None = None
    branch: str | None = None
    verified: dict = field(default_factory=dict)
    opened: bool = False

    def reconcile(self, backup, *, reset=False):
        self.opened = False
        self.branch = None
        self.feed = None
        self.verified = {}
        p = self.ledger.snapshot()
        if not self.witness or p.head != self.witness:
            raise Closed("Continuity unproved")
        if p.epoch or p.pending or "unknown" in p.effects.values():
            if not reset:
                raise Closed("Unresolved history")
        live = {}
        for e in p.events:
            if ("publication", e["subject"]) in p.blocked:
                continue
            if e["key"].startswith("withdraw:"):
                live.pop(e["version"], None)
            elif e["key"].startswith("publish:"):
                live[e["version"]] = e["binding"]
        for version, binding in live.items():
            if version not in backup or digest(backup[version]) != binding:
                if not reset:
                    raise Closed("Inconsistent version")
            elif not reset:
                self.verified[version] = binding
        self.branch = "reset" if reset else "continuity"
        self.feed = uuid4().hex
        return p

    def open_restricted(self, *, operator, observer, checked):
        if not self.branch or not self.feed or self.witness != self.ledger.snapshot().head:
            raise Closed("Reconciliation required")
        if not operator or not observer or operator == observer or checked != self.verified:
            raise Closed("Independent check required")
        self.opened = True

    def can_read(self, version, binding):
        return bool(
            self.opened
            and self.ledger.snapshot().head == self.witness
            and self.verified.get(version) == digest(binding)
        )
