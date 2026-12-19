"""SYS-07 serving epochs, restore recovery and conservative reset (maintenance authority).

Public serving requires an open epoch bound to this exact database instance. Restores and
clones change the instance, so they serve nothing until ``recover`` has verified the journal,
evaluated the continuity predicate, replayed denials since the backup checkpoint and rebound
the instance. If continuity cannot be proven, every collection stays denied until a reviewer
records a fresh decision revision; no operator command can reopen it.

Each function owns its transactions (taking an Engine) because the journal is outside the
database: markers are appended between committed database steps, never inside one.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from operations.journal import GENESIS, Event
from rights.database import PolicyNamespace

EPOCH_LOCK = 0x4F41_4550
CLOSE_NAMESPACE = uuid5(NAMESPACE_URL, "https://open.alvary.ai/journal/epoch-close")


class RecoveryRequired(RuntimeError):
    """This database instance has not been recovered or rebound; serving stays closed."""


class EpochRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class RecoveryResult:
    recovery_id: UUID
    decision: str
    predicate: dict


def close_event_id(epoch_id: UUID) -> UUID:
    return uuid5(CLOSE_NAMESPACE, str(epoch_id))


def all_events(journal):
    events, after = [], 0
    while batch := journal.read(after=after, limit=1000):
        if any(event.revision_domain == "review" for _, event in batch):
            raise RecoveryRequired("Use the catalogue journal, not the workbench journal")
        events.extend(batch)
        after = batch[-1][0].sequence
    return events


class Tables:
    def __init__(self, conn: Connection, ns: PolicyNamespace):
        q = lambda name, kind="policy": ns.qualified(conn, kind, name)  # noqa: E731
        self.epoch, self.binding, self.record = (
            q("serving_epoch"),
            q("instance_binding"),
            q("recovery_record"),
        )
        self.floor, self.delivery = q("recovery_floor"), q("denial_delivery")
        self.account = q("account_revision")
        self.account_binding = q("account_instance")
        self.feed = q("feed_state", "changes")
        self.revision, self.head = q("publication_revision"), q("revision_head")
        self.metadata, self.staged = q("metadata_projection", "corpus"), q("staged_artifact", "staging")
        self.binding_table = q("version_binding")
        base = conn.dialect.identifier_preparer.quote_identifier(ns.base)
        self.collections = f"{base}.identity_collections"


def instance(conn) -> tuple:
    return tuple(
        conn.execute(
            text(
                "SELECT (SELECT system_identifier FROM pg_catalog.pg_control_system()),"
                " (SELECT oid FROM pg_catalog.pg_database WHERE datname=current_database())"
            )
        ).one()
    )


def bound(conn, t: Tables) -> bool:
    row = conn.execute(text(f"SELECT system_identifier,database_oid FROM {t.binding}")).one_or_none()
    return row is not None and tuple(row) == instance(conn)


def publication_revision(conn, t: Tables, lock=False) -> int:
    suffix = " FOR UPDATE" if lock else ""
    return conn.scalar(text(f"SELECT revision FROM {t.revision} WHERE singleton{suffix}"))


def marker(epoch_id: UUID, kind: str, revision: int, event_id: UUID, occurred_at: datetime) -> Event:
    """Epoch markers are deterministic from stored epoch state, so every retry is identical."""
    return Event(
        event_id=event_id,
        kind=kind,
        affected=(str(epoch_id),),
        revision=revision,
        revision_domain="publication",
        occurred_at=occurred_at,
    )


def lock_allocators(conn, t):
    revision = publication_revision(conn, t, lock=True)
    if conn.scalar(text("SELECT to_regclass(:name)"), {"name": t.account}):
        conn.execute(text(f"SELECT revision FROM {t.account} WHERE singleton FOR UPDATE"))
    return revision


def journal_known(conn, t: Tables) -> set:
    """Every journal event this database can explain: deliveries and epoch markers."""
    known = {row[0] for row in conn.execute(text(f"SELECT event_id FROM {t.delivery}"))}
    for epoch_id, state in conn.execute(text(f"SELECT epoch_id,state FROM {t.epoch}")):
        known.add(epoch_id)
        if state in ("closing", "closed", "abandoned"):
            known.add(close_event_id(epoch_id))
    return known


def fence_if_behind_journal(conn, t: Tables, journal) -> None:
    """Fail closed when the journal holds events this database cannot explain.

    That happens when the database lost history (for example an in-place restore that kept
    the same instance identity). Serving is fenced and recovery becomes mandatory.
    """
    known = journal_known(conn, t)
    # A recovery on this exact instance already accounted for the journal up to its watermark.
    accounted = conn.scalar(
        text(
            f"SELECT coalesce(max(r.journal_sequence),0) FROM {t.record} r JOIN {t.binding} b"
            " ON b.system_identifier=r.system_identifier AND b.database_oid=r.database_oid"
        )
    )
    if all(event.event_id in known for receipt, event in all_events(journal) if receipt.sequence > accounted):
        return
    conn.execute(
        text(
            f"UPDATE {t.epoch} SET state='abandoned',closed_at=coalesce(closed_at,statement_timestamp())"
            " WHERE state IN ('opening','open','closing')"
        )
    )
    conn.execute(
        text(
            f"INSERT INTO {t.binding}(system_identifier,database_oid) VALUES(0,0)"
            " ON CONFLICT(singleton) DO UPDATE SET database_oid=0"
        )
    )
    # A physical rollback can leave both OIDs unchanged. Fence the account
    # worker in the same transaction that closes public serving.
    if conn.scalar(text("SELECT to_regclass(:name)"), {"name": t.account_binding}):
        # Empty catalogues have no binding until first sign-in. An UPDATE
        # alone would still permit the expiry worker on such a restored copy.
        conn.execute(
            text(
                f"INSERT INTO {t.account_binding}(system_identifier,database_oid) VALUES(0,0)"
                " ON CONFLICT(singleton) DO UPDATE SET database_oid=0"
            )
        )
    raise RecoveryRequired("The journal is ahead of this database; recover before serving")


def _activation_ready(engine, activation_log):
    from api.store import Conflict
    from operations.activation import Activation
    from operations.activation_postgres import configure

    try:
        decisions = configure(engine, activation_log)
        if decisions is not None:
            Activation(engine, decisions, uuid4()).reconcile()
    except Conflict as exc:
        raise RecoveryRequired("Activation history needs reconciliation before serving") from exc


def _erasure_ready(conn, ns, tables):
    # Before accounts were introduced there is no account domain to fence.
    if not conn.scalar(text("SELECT to_regclass(:name)"), {"name": tables.account}):
        return
    from rights.account_restore import overdue

    if overdue(conn, ns):
        raise EpochRefused("Complete overdue account erasure before opening a serving epoch")
    gate = ns.qualified(conn, "policy", "account_instance")
    if conn.scalar(text("SELECT to_regclass(:gate)"), {"gate": gate}) and conn.scalar(
        text(f"SELECT EXISTS(SELECT FROM {gate} WHERE database_oid=0)")
    ):
        raise EpochRefused("Repeat fenced recovery after erasure before opening a serving epoch")


def _require_independent_journal(engine: Engine, journal) -> None:
    if hasattr(journal, "engine"):
        from operations.journal_check import require_independent

        require_independent(engine, journal.engine)


def open_epoch(engine: Engine, ns: PolicyNamespace, journal, *, activation_log=None) -> UUID:
    """Commit 'opening' with its marker values, journal the open marker, then commit 'open'."""
    _require_independent_journal(engine, journal)
    _activation_ready(engine, activation_log)
    with engine.begin() as conn:
        t = Tables(conn, ns)
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": EPOCH_LOCK})
        if not bound(conn, t):
            raise RecoveryRequired("Database instance requires recovery before serving")
        if conn.scalar(text(f"SELECT count(*) FROM {t.delivery} WHERE durability='pending'")):
            raise EpochRefused("Deliver pending denials before opening a serving epoch")
        _erasure_ready(conn, ns, t)
        try:
            fence_if_behind_journal(conn, t, journal)
        except RecoveryRequired:
            conn.commit()  # keep the fence, then refuse
            raise
        active = conn.execute(
            text(
                f"SELECT epoch_id,state,opened_at,open_revision FROM {t.epoch} WHERE state IN ('opening','open','closing')"
            )
        ).one_or_none()
        if active is not None and active.state != "opening":
            raise EpochRefused("A serving epoch is already open or closing")
        if active is None:
            epoch_id = uuid4()
            system_identifier, oid = instance(conn)
            row = conn.execute(
                text(
                    f"INSERT INTO {t.epoch}(epoch_id,system_identifier,database_oid,state,open_revision)"
                    f" VALUES (:id,:sid,:oid,'opening',(SELECT revision FROM {t.revision} WHERE singleton))"
                    " RETURNING epoch_id,opened_at,open_revision"
                ),
                {"id": epoch_id, "sid": system_identifier, "oid": oid},
            ).one()
        else:
            row = active
    # Retry-safe: event ID, revision and timestamp all come from the committed 'opening' row.
    opening = marker(row.epoch_id, "epoch_open", row.open_revision, row.epoch_id, row.opened_at)
    receipt = journal.append(opening)
    if (
        receipt.event_id != row.epoch_id
        or receipt.payload_sha256 != hashlib.sha256(opening.canonical()).hexdigest()
    ):
        raise EpochRefused("Invalid serving epoch receipt")
    _activation_ready(engine, activation_log)
    with engine.begin() as conn:
        t = Tables(conn, ns)
        # Appending the marker is outside the transaction. A denial or a restore
        # may have intervened since the first check. Recheck at activation.
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": EPOCH_LOCK})
        if journal.receipt(row.epoch_id) != receipt:
            raise EpochRefused("Serving marker unavailable")
        try:
            fence_if_behind_journal(conn, t, journal)
        except RecoveryRequired:
            conn.commit()
            raise
        # Never wait on external storage with the denial allocator locked.
        lock_allocators(conn, t)
        if not bound(conn, t):
            raise RecoveryRequired("Database instance changed during opening")
        if conn.scalar(text(f"SELECT count(*) FROM {t.delivery} WHERE durability='pending'")):
            raise EpochRefused("Deliver pending denials before opening a serving epoch")
        _erasure_ready(conn, ns, t)
        changed = conn.execute(
            text(
                f"UPDATE {t.epoch} SET state='open',open_sequence=:seq WHERE epoch_id=:id AND state='opening'"
            ),
            {"seq": receipt.sequence, "id": row.epoch_id},
        )
        if changed.rowcount != 1:
            raise EpochRefused("Opening was superseded")
    return row.epoch_id


def close_epoch(engine: Engine, ns: PolicyNamespace, journal) -> UUID:
    """Clean close in two phases: 'closing' stops serving and fixes the checkpoint before the
    close marker is journaled, so the journal can never claim a close the database did not make."""
    _require_independent_journal(engine, journal)
    with engine.begin() as conn:
        t = Tables(conn, ns)
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": EPOCH_LOCK})
        row = conn.execute(
            text(
                f"SELECT epoch_id,state,close_revision,closed_at FROM {t.epoch} WHERE state IN ('open','closing')"
            )
        ).one_or_none()
        if row is None:
            raise EpochRefused("No open serving epoch")
        if row.state == "open":
            # Holding the allocator row fences new denials while the checkpoint is fixed.
            revision = lock_allocators(conn, t)
            if conn.scalar(text(f"SELECT count(*) FROM {t.delivery} WHERE durability='pending'")):
                raise EpochRefused("Deliver pending denials before closing the serving epoch")
            row = conn.execute(
                text(
                    f"UPDATE {t.epoch} SET state='closing',close_revision=:rev,closed_at=statement_timestamp()"
                    " WHERE epoch_id=:id RETURNING epoch_id,state,close_revision,closed_at"
                ),
                {"rev": revision, "id": row.epoch_id},
            ).one()
    event = marker(
        row.epoch_id, "epoch_close", row.close_revision, close_event_id(row.epoch_id), row.closed_at
    )
    receipt = journal.append(event)
    with engine.begin() as conn:
        t = Tables(conn, ns)
        conn.execute(
            text(
                f"UPDATE {t.epoch} SET state='closed',close_sequence=:seq WHERE epoch_id=:id AND state='closing'"
            ),
            {"seq": receipt.sequence, "id": row.epoch_id},
        )
    return row.epoch_id


def recover(
    engine: Engine, ns: PolicyNamespace, journal, checkpoint: dict | None, reason: str, *, restored=False
) -> RecoveryResult:
    """Reconcile a restored or cloned database with the journal before any serving epoch."""
    _require_independent_journal(engine, journal)
    reason = reason.strip()
    if not 1 <= len(reason) <= 2048:
        raise ValueError("Bounded recovery reason required")
    watermark, head_chain = journal.high_watermark()  # verifies the whole chain
    events = all_events(journal)
    start = (checkpoint or {}).get("journal_sequence") or 0
    if type(start) is not int or start < 0:
        raise RecoveryRequired("Invalid backup checkpoint")
    if len(events) != watermark or (events and events[-1][0].chain_sha256 != head_chain):
        raise RecoveryRequired("Journal changed during recovery")
    with engine.begin() as conn:
        t = Tables(conn, ns)
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": EPOCH_LOCK})
        conn.execute(text(f"LOCK TABLE {t.revision} IN EXCLUSIVE MODE"))
        if (
            restored
            and bound(conn, t)
            and conn.scalar(
                text(f"SELECT EXISTS (SELECT 1 FROM {t.epoch} WHERE state IN ('opening','open','closing'))")
            )
        ):
            raise RecoveryRequired("Fence the active instance before restoring accounts or rotating the feed")
        accounts = conn.scalar(text("SELECT to_regclass(:name)"), {"name": t.account})
        if accounts:
            conn.execute(text(f"LOCK TABLE {t.account} IN EXCLUSIVE MODE"))
        predicate = continuity(conn, t, journal, events, checkpoint, start, watermark)
        if accounts:
            floor = max((e.revision for _, e in events if e.revision_domain == "account"), default=0)
            conn.execute(text(f"UPDATE {t.account} SET revision=greatest(revision,:floor)"), {"floor": floor})
            person = ns.qualified(conn, "accounts", "person")
            populated = conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {person})"))
            if populated and not restored:
                raise RecoveryRequired("Use fenced restore recovery for a database with accounts")
            if restored:
                from rights.account_restore import overdue, restrict

                predicate["account_recovery"] = restrict(conn, ns, [e for _, e in events])
                # Account access is reset separately. Its previous credentials never
                # reopen even when the publication history is fully accounted for.
                predicate["account_recovery"]["overdue_erasure"] = overdue(conn, ns)
                predicate["account_recovery"]["prior_accounts_present"] = bool(populated)
                predicate["account_recovery"]["continuity_verified"] = False
        if restored and conn.scalar(text("SELECT to_regclass(:name)"), {"name": t.feed}):
            epoch = conn.scalar(
                text(
                    f"UPDATE {t.feed} SET epoch=gen_random_uuid(), epoch_started_at=statement_timestamp(), epoch_reason='Restore reconciliation' RETURNING epoch"
                )
            )
            predicate["new_feed_epoch"] = str(epoch)
        # Only a verified shared journal can support a clean publication branch.
        # A gap affecting the shared chain continues to fence both domains.
        account_sequence = predicate["checks"].pop("account_sequence_complete")
        predicate["account_sequence_complete"] = account_sequence
        decision = "continuity_verified" if all(predicate["checks"].values()) else "conservative_reset"
        predicate["publication_decision"] = decision
        recovery_id = uuid4()
        system_identifier, oid = instance(conn)
        if restored and accounts:
            gate = ns.qualified(conn, "policy", "account_instance")
            if conn.scalar(text("SELECT to_regclass(:gate)"), {"gate": gate}):
                conn.execute(
                    text(
                        f"INSERT INTO {gate}(system_identifier,database_oid) VALUES (:sid,:oid)"
                        " ON CONFLICT(singleton) DO UPDATE SET system_identifier=excluded.system_identifier,"
                        " database_oid=excluded.database_oid"
                    ),
                    {
                        "sid": system_identifier,
                        "oid": 0 if predicate["account_recovery"]["overdue_erasure"] else oid,
                    },
                )
        conn.execute(
            text(
                f"INSERT INTO {t.record}(id,system_identifier,database_oid,decision,journal_sequence,"
                "journal_chain,predicate,reason) VALUES (:id,:sid,:oid,:decision,:seq,:chain,"
                "CAST(:predicate AS jsonb),:reason)"
            ),
            {
                "id": recovery_id,
                "sid": system_identifier,
                "oid": oid,
                "decision": decision,
                "seq": watermark,
                "chain": head_chain,
                "predicate": json.dumps(predicate, sort_keys=True),
                "reason": reason,
            },
        )
        # Raise the allocator floor first: replay's own denials must get revisions above every
        # revision the journal has seen, preserving commit order equals revision order.
        floor = max([e.revision for _, e in events if e.revision_domain == "publication"], default=0)
        conn.execute(text(f"UPDATE {t.revision} SET revision=greatest(revision,:floor)"), {"floor": floor})
        # A checkpoint from an unrelated history cannot exclude any denial.
        replay_from = start if predicate["checks"]["checkpoint_in_journal"] else 0
        replay(conn, t, [e for r, e in events if r.sequence > replay_from], recovery_id)
        reconcile_pending(conn, t, journal)
        if journal.high_watermark() != (watermark, head_chain):
            raise RecoveryRequired("Journal changed during reconciliation")
        if decision == "conservative_reset":
            conn.execute(
                text(
                    f"INSERT INTO {t.floor}(collection_id,recovery_id,revision)"
                    f" SELECT c.id,:rid,coalesce(h.revision,0) FROM {t.collections} c"
                    f" LEFT JOIN {t.head} h ON h.kind='collection' AND h.scope_id=c.id"
                    " ON CONFLICT DO NOTHING"
                ),
                {"rid": recovery_id},
            )
        conn.execute(
            text(
                f"UPDATE {t.epoch} SET state='abandoned',closed_at=coalesce(closed_at,statement_timestamp())"
                " WHERE state IN ('opening','open','closing')"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO {t.binding}(singleton,system_identifier,database_oid) VALUES (true,:sid,:oid)"
                " ON CONFLICT (singleton) DO UPDATE SET system_identifier=excluded.system_identifier,"
                " database_oid=excluded.database_oid,bound_at=statement_timestamp()"
            ),
            {"sid": system_identifier, "oid": oid},
        )
    return RecoveryResult(recovery_id, decision, predicate)


def continuity(conn, t, journal, events, checkpoint, start, watermark) -> dict:
    """SYS-07 continuity predicate; every input is recorded in the recovery record."""
    by_id = {e.event_id: (r, e) for r, e in events}
    checks = {}
    chain_at = next((r.chain_sha256 for r, _ in events if r.sequence == start), None)
    expected_chain = (checkpoint or {}).get("journal_chain")
    checks["checkpoint_in_journal"] = (
        start == 0
        and expected_chain in (None, GENESIS)
        or 0 < start <= watermark
        and chain_at is not None
        and chain_at == expected_chain
    )
    restored = conn.execute(
        text(f"SELECT epoch_id,state FROM {t.epoch} WHERE state IN ('opening','open','closing')")
    ).all()
    later = [e.event_id for r, e in events if e.kind == "epoch_open" and r.sequence > start]
    # An 'opening' epoch without a journal marker never served. Every epoch that was open in the
    # backup, or opened after it, needs a durable clean-close marker; otherwise it was unclean.
    must_close = [r.epoch_id for r in restored if r.state != "opening" or r.epoch_id in by_id] + later

    def clean(epoch):
        opened = by_id.get(epoch)
        closed = by_id.get(close_event_id(epoch))
        if not opened or not closed:
            return False
        first, opening = opened
        last, closing = closed
        return (
            first.sequence < last.sequence
            and opening.kind == "epoch_open"
            and closing.kind == "epoch_close"
            and opening.affected == closing.affected == (str(epoch),)
            and opening.revision_domain == closing.revision_domain == "publication"
            and closing.revision >= opening.revision
        )

    unclean = [str(epoch) for epoch in dict.fromkeys(must_close) if not clean(epoch)]
    checks["epochs_cleanly_closed"] = not unclean
    pending = conn.execute(
        text(
            f"SELECT event_id,kind,affected,revision,revision_domain,occurred_at,erasure"
            f" FROM {t.delivery} WHERE durability='pending'"
        )
    ).all()
    unmatched = [
        str(row.event_id)
        for row in pending
        if (receipt := journal.receipt(row.event_id)) is None or receipt.payload_sha256 != payload_hash(row)
    ]
    checks["pending_denials_journaled"] = not unmatched
    # A high watermark cannot prove that a restored, already acknowledged row
    # is present at its original position in the independent journal.
    durable = conn.execute(
        text(
            f"SELECT event_id,kind,affected,revision,revision_domain,occurred_at,erasure,journal_sequence,journal_chain FROM {t.delivery} WHERE durability='durable'"
        )
    )
    checks["durable_receipts_match"] = all(
        (pair := by_id.get(row.event_id)) is not None
        and pair[0].sequence == row.journal_sequence
        and pair[0].chain_sha256 == row.journal_chain
        and pair[0].payload_sha256 == payload_hash(row)
        for row in durable
    )
    account_revisions = [e.revision for _, e in events if e.revision_domain == "account"]
    checks["account_sequence_complete"] = all(n == v for n, v in enumerate(account_revisions, 1))
    return {
        "checks": checks,
        "backup_checkpoint": start,
        "journal_watermark": watermark,
        "unclean_epochs": unclean,
        "unmatched_pending": unmatched,
    }


def as_event(row) -> Event:
    return Event(
        event_id=row.event_id,
        kind=row.kind,
        affected=tuple(row.affected),
        revision=row.revision,
        revision_domain=row.revision_domain,
        occurred_at=row.occurred_at,
        erasure=row.erasure,
    )


def payload_hash(row) -> str:
    return hashlib.sha256(as_event(row).canonical()).hexdigest()


def replay(conn, t, events, recovery_id):
    """Apply every journal denial idempotently; restoring access needs a fresh decision."""
    for event in events:
        if event.revision_domain != "publication" or event.kind not in {"publication_deny", "erasure"}:
            continue
        for scope in event.affected:
            collection = conn.scalar(
                text(
                    f"SELECT id FROM {t.collections} WHERE id=:s UNION ALL"
                    f" SELECT collection_id FROM {t.binding_table} WHERE version_id=:s LIMIT 1"
                ),
                {"s": scope},
            )
            if collection is not None:
                conn.execute(
                    text(
                        f"INSERT INTO {t.floor}(collection_id,recovery_id,revision)"
                        f" SELECT :c,:rid,coalesce((SELECT revision FROM {t.head}"
                        " WHERE kind='collection' AND scope_id=:c),0) ON CONFLICT DO NOTHING"
                    ),
                    {"c": collection, "rid": recovery_id},
                )
            conn.execute(
                text(f"UPDATE {t.metadata} SET suspended=true WHERE work_id=:s AND NOT suspended"),
                {"s": scope},
            )
            if event.erasure:
                conn.execute(
                    text(
                        f"UPDATE {t.staged} SET state='erased',private_bytes=NULL"
                        " WHERE id::text=:s AND private_bytes IS NOT NULL"
                    ),
                    {"s": scope},
                )


def reconcile_pending(conn, t, journal):
    """Pending records already in the journal become durable with their original receipt."""
    rows = conn.execute(
        text(
            f"SELECT event_id,kind,affected,revision,revision_domain,occurred_at,erasure"
            f" FROM {t.delivery} WHERE durability='pending'"
        )
    ).all()
    for row in rows:
        receipt = journal.receipt(row.event_id)
        if receipt is not None and receipt.payload_sha256 == payload_hash(row):
            conn.execute(
                text(
                    f"UPDATE {t.delivery} SET durability='durable',journal_sequence=:seq,"
                    " journal_chain=:chain,durable_at=statement_timestamp() WHERE event_id=:id"
                ),
                {"seq": receipt.sequence, "chain": receipt.chain_sha256, "id": row.event_id},
            )


def main(argv=None) -> int:
    import argparse
    import os
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool

    from operations.journal_postgres import open_journal

    parser = argparse.ArgumentParser(description="Serving epochs and restore recovery (maintenance)")
    parser.add_argument("action", choices=["restore-grants", "recover", "open", "close"])
    parser.add_argument(
        "--journal", type=Path, help="Reference file journal; ALVARY_JOURNAL_DATABASE_URL selects production"
    )
    parser.add_argument("--schema", default="public")
    parser.add_argument("--backup-metadata", type=Path, help="recover: the logical backup's .json sidecar")
    parser.add_argument(
        "--point-in-time",
        action="store_true",
        help="recover after a pgBackRest point-in-time restore: replay the whole journal (idempotent)",
    )
    parser.add_argument("--reason", help="recover: incident reference and reason")
    args = parser.parse_args(argv)
    raw = os.environ.get("DATABASE_URL")
    url = make_url(raw) if raw else None
    if url is None or url.drivername != "postgresql+psycopg":
        print(json.dumps({"status": "unavailable"}))
        return 2
    engine = create_engine(url, poolclass=NullPool)
    ns = PolicyNamespace(args.schema)
    try:
        if args.action != "restore-grants":
            if os.environ.get("ALVARY_JOURNAL_DATABASE_URL") and args.journal is not None:
                raise ValueError("Do not pass --journal when ALVARY_JOURNAL_DATABASE_URL is configured")
            if os.getenv("ALVARY_RUNTIME_MODE") == "persistent" and not os.environ.get(
                "ALVARY_JOURNAL_DATABASE_URL"
            ):
                raise ValueError("ALVARY_JOURNAL_DATABASE_URL is required in persistent runtime mode")
        journal = open_journal(args.journal) if args.action != "restore-grants" else None
        if args.action == "restore-grants":
            from rights.database import restore_grants

            with engine.begin() as conn:
                restore_grants(conn, ns)
            result = {"grants": "restored"}
        elif args.action == "open":
            result = {
                "epoch_id": str(
                    open_epoch(
                        engine, ns, journal, activation_log=os.environ.get("ALVARY_ACTIVATION_DATABASE_URL")
                    )
                )
            }
        elif args.action == "close":
            result = {"epoch_id": str(close_epoch(engine, ns, journal))}
        else:
            if (args.backup_metadata is None) == (not args.point_in_time) or not args.reason:
                raise ValueError(
                    "recover needs --reason and exactly one of --backup-metadata or --point-in-time"
                )
            checkpoint = (
                None
                if args.point_in_time
                else json.loads(args.backup_metadata.read_text())["journal_checkpoint"]
            )
            outcome = recover(engine, ns, journal, checkpoint, args.reason, restored=True)
            result = {
                "recovery_id": str(outcome.recovery_id),
                "decision": outcome.decision,
                **outcome.predicate,
            }
    except (RecoveryRequired, EpochRefused, ValueError) as error:
        print(json.dumps({"status": "refused", "reason": str(error)}))
        return 1
    except Exception:
        print(json.dumps({"status": "unavailable"}))
        return 2
    finally:
        engine.dispose()
    print(json.dumps({"status": "ok", **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
