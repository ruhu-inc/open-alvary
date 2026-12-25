"""Isolated positive-publication path. Never route a suppression through this coordinator.

The decision file must be provisioned outside the catalogue failure domain and protected as
private recovery data. The durable decision precedes a normal catalogue COMMIT. No lock survives session loss.
An uncertain or missing outcome stops this path until recovery reconciles both stores.
"""

import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from concurrent.futures import Future
from contextlib import closing, contextmanager
from itertools import batched
from threading import Thread
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import text

from api.store import Conflict, Store

# The database idle timeout remains a fallback for a dead application. A
# responsive publisher must release its own locks before relying on that timeout.
DECISION_WAIT_SECONDS = 6


def _request_decision(journal, key, decision):
    """Only the independent journal is used by the worker, never the catalogue
    transaction. A late acknowledgement has no route to COMMIT.
    """
    outcome = Future()

    def record():
        try:
            journal.append(key, "committed", decision)
        except BaseException as exc:
            outcome.set_exception(exc)
        else:
            outcome.set_result(None)

    Thread(target=record, daemon=True, name="activation-decision").start()
    return outcome


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def projection(corpus):
    rows = corpus.model_dump(mode="json")
    return digest({k: sorted(v, key=lambda row: row["id"]) for k, v in rows.items()})


def catalogue_revision(conn):
    from changes.record import namespace

    table = namespace(conn).qualified(conn, "policy", "publication_revision")
    return conn.execute(text(f"SELECT revision FROM {table} WHERE singleton")).scalar_one()


def version_hash(version):
    return digest(
        version.model_dump(
            mode="json", exclude={"verification_status", "content_verifier", "content_verified_at"}
        )
    )


def bindings(corpus):
    """IDs and exact snapshot commitments. Do not put words, names or destinations in receipts."""
    nodes = defaultdict(list)
    for n in corpus.structure:
        nodes[n.version_id].append(
            [n.id, n.start_byte, n.end_byte, digest(n.model_dump(mode="json")), digest(n.locator)]
        )
    return {v.id: {"version": version_hash(v), "nodes": sorted(nodes[v.id])} for v in corpus.versions}


def _check_derivations(by_id, merged):
    """The private graph must be acyclic and stay within one source and component."""

    def scope(v):
        return v.source_id, v.language, v.component_role or "main", v.component_key

    done = set()
    for start in merged:
        if start not in by_id:
            raise Conflict("Unknown replacement")
        work = [(start, False)]
        path = set()
        while work:
            key, leaving = work.pop()
            if leaving:
                done.add(key)
                path.remove(key)
                continue
            if key in done:
                continue
            if key in path:
                raise Conflict("Cyclic replacement")
            path.add(key)
            node = by_id[key]
            if node.prior_version_id and key in merged:
                raise Conflict("Several parents cannot supply a singular reference")
            parents = merged.get(key) or ([node.prior_version_id] if node.prior_version_id else [])
            work.append((key, True))
            for parent in parents:
                if parent not in by_id or scope(by_id[parent]) != scope(node):
                    raise Conflict("Missing or unrelated predecessor")
                work.append((parent, False))


def selection_evidence(corpus, rows):
    """Private record of reader choices at activation. Never a grant of current access.

    Preserve eligible ordering, the actual reader default for each language, and
    distinct supporting decisions. A prior version is the publisher's explicit
    pointer only. No derivation from timing, title or repeated numbering.
    """
    from api.reader import age, reader_text
    from rights.policy import decide

    requested = {row["work"] for row in rows}
    records = defaultdict(list)
    support = defaultdict(list)
    ranks = defaultdict(int)
    merged = {}
    for row in rows:
        work = row["work"]
        evidence = row.get("publication_evidence") or {}

        def binding(proof, doc=row["document_id"]):
            return [digest(doc), proof.get("revision"), digest(proof)]

        if evidence.get("record"):
            records[work].append(binding(evidence["record"]))
        for version, proof in (evidence.get("versions") or {}).items():
            support[work, version].append(binding(proof))
            if preference := proof.get("preference"):
                rank = preference["rank"]
                if type(rank) is not int or rank <= 0:
                    raise Conflict("Invalid approval rank")
                ranks[work, version] = max(ranks[work, version], rank)
                if "parents" in preference:
                    parents = preference["parents"]
                    if (
                        not isinstance(parents, list)
                        or not all(isinstance(p, str) for p in parents)
                        or len(parents) < 2
                        or parents != sorted(set(parents))
                        or merged.setdefault(version, parents) != parents
                    ):
                        raise Conflict("Inconsistent private replacement parents")
    rights = {item.source_id: item for item in corpus.rights}
    by_id = {v.id: v for v in corpus.versions}
    if merged:
        _check_derivations(by_id, merged)
    eligible = defaultdict(list)
    for v in corpus.versions:
        if v.source_id in requested and decide(rights.get(v.source_id), v).full_text:
            eligible[v.source_id].append(v)
    choices = {}
    for work in sorted(requested):
        versions = eligible[work]
        defaults = {}
        candidates = defaultdict(list)
        for v in versions:
            if v.language not in defaults:
                selected, _, _ = reader_text(versions, language=v.language)
                defaults[v.language] = selected.id
            scope = digest([v.language, v.component_role or "main", v.component_key])
            candidates[scope].append(v)
            cursor = v
            seen = set()
            while cursor.prior_version_id:
                seen.add(cursor.id)
                parent = by_id.get(cursor.prior_version_id)
                if parent is None or parent.id in seen or parent.source_id != work:
                    raise Conflict("Unresolved or cyclic publication predecessor")
                cursor = parent
        groups = {}
        preferences = {}
        for scope, group in sorted(candidates.items()):
            ordered = sorted(group, key=lambda v: (ranks[work, v.id], age(v)), reverse=True)
            if ranks[work, ordered[0].id]:
                preferences[scope] = [digest(v.id) for v in ordered]
            selected, _, _ = reader_text(
                group, language=group[0].language, preferences=preferences, component=True
            )
            groups[scope] = {
                "opened": selected.id,
                "eligible": [
                    {
                        "version": v.id,
                        "prior": v.prior_version_id,
                        "support": sorted(support[work, v.id]),
                        **({"parents": merged[v.id]} if v.id in merged else {}),
                    }
                    for v in ordered
                ],
            }
        choices[digest(work)] = {"record": sorted(records[work]), "defaults": defaults, "groups": groups}
        if preferences:
            choices[digest(work)]["preferences"] = preferences
            from datetime import UTC, datetime

            from api.catalogue import SourceUnavailable, legacy_preference

            for language in list(defaults):
                edition = [v for v in versions if v.language == language]
                try:
                    legacy_preference(edition, preferences, datetime.now(UTC).date())
                except SourceUnavailable as error:
                    raise Conflict(
                        "Reading choice cannot be represented by the legacy language group"
                    ) from error
                selected, _, _ = reader_text(edition, language=language, preferences=preferences)
                if selected:
                    defaults[language] = selected.id
                else:
                    del defaults[language]
    return choices


def selection_change(earlier, state):
    prior = earlier.get("state", {})
    if not state.get("preferences") and "choice_revision" not in earlier:
        # Keep pre-preference receipts byte-compatible on ordinary retries.
        return {"revision": earlier.get("revision", 0) + 1, "state": state}

    def opened(selection):
        return {key: group["opened"] for key, group in selection.get("groups", {}).items()}

    # Supporting decisions can change while the edition a reader opens stays the same.
    count = earlier.get("choice_revision", 0)
    if any(opened(prior).get(k) != value for k, value in opened(state).items()):
        count += 1
    return {
        "revision": earlier.get("revision", 0) + 1,
        "state": state,
        "choice_revision": count,
        "materialize": bool(state.get("preferences") or prior.get("preferences")),
    }


def check_new_derivations(history, selections, known):
    """Do not rewrite old lineage, even if a workbench acknowledgement was lost."""
    requested = {
        row["version"]: row["parents"]
        for selection in selections.values()
        for group in selection.get("groups", {}).values()
        for row in group["eligible"]
        if row.get("parents")
    }
    if not requested:
        return
    recorded = {}
    for receipt in history.values():
        if "applied" not in receipt:
            continue
        for change in receipt["reserved"].get("selections", {}).values():
            for group in change["state"].get("groups", {}).values():
                for item in group["eligible"]:
                    key = item["version"]
                    if key in requested and recorded.setdefault(key, item.get("parents")) != item.get(
                        "parents"
                    ):
                        raise Conflict("Conflicting predecessor history")
    for child, parents in requested.items():
        if any(p not in known for p in parents):
            raise Conflict("Predecessor has no prior activation")
        if child in known and recorded.get(child) != parents:
            raise Conflict("Cannot change the parents of an issued version")


def selection_history(history):
    """Replay the last witnessed state per work, never an undecided reservation."""
    selected = {}
    for row in history.values():
        if "aborted" in row:
            continue
        if "applied" not in row:
            raise Conflict("Unresolved activation")
        for work, change in row["reserved"].get("selections", {}).items():
            prior = selected.get(work)
            if change["revision"] != (prior["revision"] if prior else 0) + 1:
                raise Conflict("Discontinuous selection history")
            if "choice_revision" in change and change != selection_change(prior or {}, change["state"]):
                raise Conflict("Invalid reading choice history")
            selected[work] = change
    return selected


class Decisions:
    def __init__(self, path, *, create=False):
        self.path = path.resolve()
        if create:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with self.write() as db:
                db.execute(
                    "CREATE TABLE log(seq INTEGER PRIMARY KEY,operation TEXT,phase TEXT,body TEXT,seal TEXT, UNIQUE(operation,phase))"
                )
                for op in ("UPDATE", "DELETE"):
                    db.execute(
                        f"CREATE TRIGGER block_{op} BEFORE {op} ON log BEGIN SELECT RAISE(ABORT,'immutable'); END"
                    )

    @contextmanager
    def write(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def rows(self, db):
        return db.execute("SELECT * FROM log ORDER BY seq")

    def record(self, db, values):
        db.execute("INSERT INTO log VALUES(?,?,?,?,?)", values)

    def read(self, db):
        previous = "0" * 64
        entries = {}
        for i, (seq, key, phase, body, seal) in enumerate(self.rows(db), 1):
            if seq != i or seal != digest([previous, seq, key, phase, body]):
                raise Conflict("Publication decision history is corrupt")
            entries.setdefault(key, {})[phase] = json.loads(body)
            previous = seal
        return entries, previous

    def append(self, key, phase, data):
        with self.write() as db:
            entries, previous = self.read(db)
            seen = entries.get(key, {})
            if phase != "reserved" and phase in seen and seen[phase] == data:
                return
            if phase == "reserved":
                if seen or any("applied" not in r and "aborted" not in r for r in entries.values()):
                    raise Conflict("Outstanding or conflicting publication decision")
            elif (
                phase == "aborted"
                and set(seen) == {"reserved", "committed"}
                and (
                    data == {"before_commit": True}
                    or (
                        "transaction" in seen["committed"]
                        and data == {"aborted_transaction": seen["committed"]["transaction"]}
                    )
                )
            ):
                # Distinguish a writer's pre-COMMIT rollback from an operator's
                # proof of an aborted transaction after losing the writer.
                pass
            elif set(seen) != ({"reserved", "committed"} if phase == "applied" else {"reserved"}):
                raise Conflict("Invalid publication transition")
            elif phase == "committed":
                # Protect every issued event identity, producer floor and immutable binding.
                floors = {}
                for prior in entries.values():
                    if "committed" not in prior or "aborted" in prior:
                        continue
                    for vid, binding in prior["reserved"]["bindings"].items():
                        if (
                            vid in seen["reserved"]["bindings"]
                            and seen["reserved"]["bindings"][vid] != binding
                        ):
                            raise Conflict("Issued version binding differs")
                    for event in prior["committed"]["events"]:
                        floors[event["type"], event["key"]] = event["reviewed"]
                for event in data["events"]:
                    pair = event["type"], event["key"]
                    if pair in floors and event["reviewed"] != floors[pair] + 1:
                        raise Conflict("Producer revision requires reconciliation")
                    floors[pair] = event["reviewed"]
            elif phase not in ("applied", "aborted"):
                raise Conflict("Invalid phase")
            seq = 1 + sum(len(r) for r in entries.values())
            body = json.dumps(data, sort_keys=True, separators=(",", ":"))
            self.record(db, (seq, key, phase, body, digest([previous, seq, key, phase, body])))

    def history(self):
        with self.write() as db:
            return self.read(db)[0]

    def recover_ids(self, version_id, version, nodes):
        """Reattach an exact independently rebuilt snapshot to issued pins, privately.

        This returns no permission or approval. The caller must reconcile current denials,
        authority and event history before using the recovered snapshot.
        """
        self_history = self.history()
        if any("applied" not in entry and "aborted" not in entry for entry in self_history.values()):
            raise Conflict("Unresolved publication decision")
        known = [
            entry["reserved"]["bindings"][version_id]
            for entry in self_history.values()
            if "applied" in entry and version_id in entry["reserved"]["bindings"]
        ]
        if not known or any(v != known[0] for v in known):
            raise Conflict("No unique issued version")
        proof = known[0]
        rebuilt = version.model_copy(update={"id": version_id})
        if version_hash(rebuilt) != proof["version"]:
            raise Conflict("Rebuilt edition differs")
        lookup = {row[4]: row for row in proof["nodes"]}
        if len(nodes) != len(lookup) or len(nodes) != len(proof["nodes"]):
            raise Conflict("Different number of issued nodes")
        key = {n.id: lookup.get(digest(n.locator)) for n in nodes}
        if None in key.values() or len(key) != len(nodes) or len({r[0] for r in key.values()}) != len(nodes):
            raise Conflict("Changed or duplicated provision")

        def remap(node):
            if node.version_id != version.id or any(
                ref and ref not in key for ref in (node.parent_id, node.target_node_id)
            ):
                raise Conflict("Unverified reference")
            row = key[node.id]
            fresh = node.model_copy(
                update={
                    "id": row[0],
                    "version_id": version_id,
                    "parent_id": key[node.parent_id][0] if node.parent_id else None,
                    "target_node_id": key[node.target_node_id][0] if node.target_node_id else None,
                }
            )
            if digest(fresh.model_dump(mode="json")) != row[3]:
                raise Conflict("Range or structure changed")
            return fresh

        return rebuilt, [remap(node) for node in nodes]

    def verify(self, corpus):
        return self.verify_history(corpus, self.history())

    @staticmethod
    def verify_history(corpus, history):
        selection_history(history)
        issued = {}
        for row in history.values():
            if "aborted" in row:
                continue
            if "applied" not in row:
                raise Conflict("Unresolved activation")
            issued.update(row["reserved"]["bindings"])
        current = bindings(corpus)
        if any(current.get(k) != v for k, v in issued.items()):
            raise Conflict("A committed binding is missing or changed")
        return len(issued)


def _receipt(row):
    """Keep database recovery metadata inside the private journal."""
    return {key: value for key, value in row["committed"].items() if key != "transaction"}


class Activation(Store):
    """One command per positive activation. A repeated command only returns history."""

    def __init__(self, engine, decisions, operation: UUID):
        super().__init__(engine)
        if engine.dialect.name != "postgresql" or not isinstance(operation, UUID):
            raise ValueError("A PostgreSQL candidate and operation UUID are required")
        self.log = decisions
        self.key = "oa_" + operation.hex
        self.input_digest = None
        self.batch = None
        self.recheck = None
        self.related = None
        self.selections = None

    def save(self, corpus, confidential=(), *, lift_privacy_block=False):
        if confidential or lift_privacy_block:
            raise Conflict("Apply restrictions and privacy decisions independently")
        history = self.log.history()
        # Persist immutable bindings once. The full projection still commits to the
        # complete selection, and replay uses the original operation's own baseline.
        known = {}
        for key, entry in history.items():
            if key == self.key:
                break
            if "applied" in entry:
                known.update(entry["reserved"]["bindings"])
        current = bindings(corpus)
        if any(current.get(k) != v for k, v in known.items()):
            raise Conflict("Issued version binding differs")
        proposed = {
            "intent": projection(corpus),
            "bindings": {k: v for k, v in current.items() if k not in known},
        }
        if self.batch is not None:
            proposed["batch"] = self.batch
        if self.selections is not None:
            prefix = {}
            for key, row in history.items():
                if key == self.key:
                    break
                prefix[key] = row
            earlier = selection_history(prefix)
            check_new_derivations(prefix, self.selections, known)
            proposed["selections"] = {
                key: selection_change(earlier.get(key, {}), state)
                for key, state in self.selections.items()
                if earlier.get(key, {}).get("state") != state
            }
        if self.input_digest is not None:
            proposed["inputs"] = self.input_digest
        prior = history.get(self.key)
        if prior:
            if prior["reserved"] != proposed:
                raise Conflict("Conflicting publication replay")
            if "applied" not in prior:
                raise Conflict("Resolve the preceding transaction first")
            self.reconcile()
            return _receipt(prior)
        self.reconcile()
        if any(change.get("materialize") for change in proposed.get("selections", {}).values()):
            if not hasattr(self.log, "require_choices"):
                raise Conflict("A catalogue preference projection is required")
            self.log.require_choices()
        self.request = proposed
        self.log.append(self.key, "reserved", proposed)
        super().save(corpus)
        return _receipt(self.log.history()[self.key])

    @contextmanager
    def _write_transaction(self):
        events = []
        with self.engine.connect() as conn:
            tx = conn.begin()
            try:
                # A dead or wedged peer must not strand an emergency withdrawal.
                # The decision database also has its own shorter statement deadline.
                conn.exec_driver_sql("SET LOCAL idle_in_transaction_session_timeout='7s'")
                conn.exec_driver_sql("SET LOCAL synchronous_commit=on")
                if self.batch is not None:
                    conn.execute(
                        text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue', 0))")
                    )
                    if catalogue_revision(conn) != self.batch["expected"]:
                        raise Conflict("Catalogue revision changed while staging")
                yield conn.execution_options(publication_evidence=events)
                if self.related is not None:
                    self.related(conn)
                if self.recheck is not None:
                    self.recheck()
                decision = {"events": events}
                if self.batch is not None:
                    decision["revision"] = catalogue_revision(conn)
                    # A single catalogue commit can select several works. Each has
                    # an independently addressable outcome, even without an event.
                    receipts = {
                        work: {
                            "operation": digest(
                                [
                                    work,
                                    self.input_digest,
                                    self.batch["expected"],
                                    self.batch["action"],
                                    self.key,
                                ]
                            ),
                            "revision": decision["revision"],
                            "events": [],
                        }
                        # The feed can also observe expiry or an initial baseline for
                        # another record. Retain its events under that work alone.
                        for work in sorted(set(self.batch["works"]) | {event["work"] for event in events})
                    }
                    for event in events:
                        work = event["work"]
                        receipts[work]["events"].append([event["epoch"], event["id"], event["revision"]])
                    decision["works"] = receipts
                if hasattr(self.log, "witness"):
                    self.log.witness(conn, self.key, self.request, decision)
            except BaseException:
                tx.rollback()
                self.log.append(self.key, "aborted", {})
                raise

            def record_rollback(_outcome):
                # Only this live writer knows it never sent COMMIT and completed
                # its rollback. An interrupted callback leaves the recovery fence.
                try:
                    self.log.append(self.key, "aborted", {"before_commit": True})
                except Exception:
                    pass

            outcome = _request_decision(self.log, self.key, decision)
            try:
                outcome.result(timeout=DECISION_WAIT_SECONDS)
            except TimeoutError as exc:
                # Never compete with an in-flight decision. Positive runs remain
                # fenced until both sides agree on the outcome.
                tx.rollback()
                outcome.add_done_callback(record_rollback)
                raise Conflict(
                    "Decision deadline exceeded before catalogue commit. Reconcile both stores."
                ) from exc
            except BaseException:
                # COMMIT has never been sent. Release the catalogue before any
                # journal retry. A process crash also releases ordinary locks.
                tx.rollback()
                record_rollback(outcome)
                raise
            # A lost acknowledgement here is ambiguous. Never infer a rollback
            # from absence or rerun the write. Verify the witness in recovery.
            tx.commit()
            self.log.append(self.key, "applied", {})

    def _confirmed(self, conn, row, key=None):
        """Verify both halves before acknowledging an uncertain commit."""
        events = row["committed"]["events"]
        if hasattr(self.log, "confirmed"):
            if not self.log.confirmed(conn, key or self.key, row):
                return False
        elif not events:
            return False
        return self._events_confirmed(conn, events)

    @staticmethod
    def _events_confirmed(conn, events):
        # Bound round trips and query size while checking every field on every
        # historical event. A later revision of the same UUID is a different row.
        from changes.record import namespace

        table = namespace(conn).qualified(conn, "changes", "change_event")
        query = text(f"""SELECT e.event_id,e.event_revision,e.event_type,e.logical_event_key,e.reviewed_revision,
                e.publication_revision,e.feed_epoch,e.payload_hash,e.work_id FROM {table} e
                JOIN unnest(CAST(:ids AS uuid[]),CAST(:revisions AS integer[])) requested(id,rev)
                ON e.event_id=requested.id AND e.event_revision=requested.rev""")
        for batch in batched(events, 256):
            keys = [(event["id"], event["revision"]) for event in batch]
            rows = conn.execute(query, {"ids": [k[0] for k in keys], "revisions": [k[1] for k in keys]})
            matched = {(str(r.event_id), r.event_revision): r for r in rows}
            for identity, event in zip(keys, batch, strict=True):
                item = matched.get(identity)
                if (
                    item is None
                    or ("work" in event and digest(item.work_id) != event["work"])
                    or (
                        item.event_type,
                        digest(item.logical_event_key),
                        item.reviewed_revision,
                        item.publication_revision,
                        str(item.feed_epoch),
                        item.payload_hash,
                    )
                    != (
                        event["type"],
                        event["key"],
                        event["reviewed"],
                        event["publication"],
                        event["epoch"],
                        event["payload"],
                    )
                ):
                    return False
        return True

    def reconcile(self):
        """Fail closed on a stale backup, even when its version IDs still exist."""
        history = self.log.history()
        count = self.log.verify_history(self.load(), history)
        with self.engine.connect() as conn:
            if hasattr(self.log, "verify_catalogue"):
                self.log.verify_catalogue(conn, history)
            events = (
                event for row in history.values() if "applied" in row for event in row["committed"]["events"]
            )
            if not self._events_confirmed(conn, events):
                raise Conflict("Restore the independent event history before activation")
        return count

    def abort_reserved(self):
        """With writers fenced, durably reject an undecided operation before releasing its locks."""
        row = self.log.history().get(self.key)
        if not row:
            raise Conflict("No reservation")
        if "aborted" in row and row["aborted"].get("before_commit"):
            return
        self.log.append(self.key, "aborted", {})
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if conn.scalar(
                text(
                    "SELECT EXISTS(SELECT FROM pg_prepared_xacts WHERE gid=:gid AND database=current_database() AND owner=current_user)"
                ),
                {"gid": self.key},
            ):
                conn.exec_driver_sql(f"ROLLBACK PREPARED '{self.key}'")

    def finish_prepared(self):
        """Resolve an acknowledgement from durable evidence. Never apply an old
        prepared transaction over intervening withdrawals."""
        row = self.log.history()[self.key]
        if "applied" in row:
            return _receipt(row)
        if "committed" not in row or "aborted" in row:
            raise Conflict("No proven commit")
        with self.engine.connect() as conn:
            if not self._confirmed(conn, row):
                raise Conflict("Unknown outcome. Reconcile the transaction before serving.")
        self.log.append(self.key, "applied", {})
        return _receipt(row)


def activate_batch(
    engine,
    log,
    *,
    country,
    works,
    inputs,
    expected,
    projected,
    recheck,
    related=None,
    rows=None,
    before_changes=None,
):
    """Co-activate a country's interdependent works. Repeat an unchanged success by receipt.

    The prior command distinguishes a new occurrence from a retry even if the same
    projection returns. Only hashes of the private cohort and review evidence leave it.
    """
    works = sorted(set(works))
    cohort = digest([country, works])
    history = log.history()
    last = next(reversed(history), None)
    batch = {"action": "publish", "cohort": cohort, "expected": expected, "works": [digest(w) for w in works]}
    selections = selection_evidence(projected, rows) if rows is not None else None
    if selections is not None:
        batch["selection_hash"] = digest(selections)
    key = uuid5(NAMESPACE_URL, digest(["open-alvary", batch, inputs, last]))
    tx = Activation(engine, log, key)
    tx.recheck = recheck
    tx.related = related
    tx.before_changes = before_changes
    tx.selections = selections
    tx.input_digest = inputs
    tx.batch = batch
    for prior, row in reversed(history.items()):
        request = row["reserved"]
        if (request.get("batch") or {}).get("cohort") != cohort or "aborted" in row:
            continue
        if (
            "applied" in row
            and request.get("inputs") == inputs
            and (request.get("batch") or {}).get("selection_hash") == batch.get("selection_hash")
            and row["committed"].get("revision") == expected
            and request["intent"] == projection(projected)
            and request["intent"] == projection(tx.load())
        ):
            tx.reconcile()
            recheck()
            with engine.connect() as conn:
                if catalogue_revision(conn) != expected:
                    raise Conflict("Catalogue changed during retry")
            return prior, _receipt(row), True
        break
    receipt = tx.save(projected)
    tx.reconcile()
    if projection(tx.load()) != tx.request["intent"]:
        raise Conflict("The committed projection changed. Reconcile before recording standing.")
    return tx.key, receipt, False
