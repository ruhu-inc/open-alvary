"""Durable negative review decisions. Only the separate dispatcher talks to the journal.

A missed revocation cannot be reconstructed from a later approval. A restored copy remains
fenced on any discrepancy, including missing pre-upgrade evidence. Access events identify
no individual because recovery retires every restored workbench credential.
"""

import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy import func, select, text

from operations.journal import GENESIS, Event, JournalConflict, chain
from workbench.store import _aware, approval, now, review_denial

ACCESS = frozenset(
    {
        "operator_changed",
        "operator_deactivated",
        "agents_paused_all",
        "signed_out",
        "sessions_ended_all",
        "session_ended",
        "passkey_removed",
        "restore_restricted",
    }
)


def subject(act_id, revision):
    raw = json.dumps(["review-revocation-1", act_id, revision], separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def queue(db, kind, act_id=None, revision=None):
    # Allocation is transactional and gap-free, including on rollback. The calling
    # transaction already holds the SQLite write lock. Never contact the journal here.
    if db.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('oa:review-denials',0))"))
    number = (db.scalar(select(func.max(review_denial.c.revision))) or 0) + 1
    key = uuid4()
    if kind in ACCESS:
        opaque = hashlib.sha256(key.bytes).hexdigest()
    elif kind == "approval_revoked" and act_id and revision:
        opaque = subject(act_id, revision)
    else:
        raise ValueError("Invalid review denial")
    db.execute(
        review_denial.insert().values(revision=number, event_id=str(key), kind=kind, subject=opaque, at=now())
    )


def event_for(row):
    return Event(
        UUID(row.event_id), "review_deny", (row.kind, row.subject), row.revision, "review", _aware(row.at)
    )


def snapshot(engine):
    with engine.connect() as db:
        if db.dialect.name == "postgresql":
            db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        else:
            db.exec_driver_sql("BEGIN")
        rows = db.execute(select(review_denial).order_by(review_denial.c.revision)).all()
        revoked = {
            subject(*pair)
            for pair in db.execute(
                select(approval.c.act_id, approval.c.revision).where(approval.c.decision == "revoked")
            )
        }
    recorded = {row.subject for row in rows if row.kind == "approval_revoked"}
    if recorded - revoked:
        raise JournalConflict("A review decision is missing from this copy")
    return rows, len(revoked - recorded)


def reconcile(engine, journal, *, deliver=False):
    """Verify the immutable remote prefix before appending or repairing a lost reply.

    This command cannot authorise publication or revive access. An exact match covers
    recorded events only. Lost, never-delivered restrictions still require a reset.
    """
    if engine.dialect.name == "postgresql" and hasattr(journal, "engine"):
        from operations.journal_check import require_independent

        require_independent(engine, journal.engine)
    rows, legacy = snapshot(engine)
    position = 0
    previous = GENESIS
    prior = []
    while batch := journal.read(after=position, limit=1000):
        for receipt, event in batch:
            if (
                position >= len(rows)
                or event != event_for(rows[position])
                or receipt.sequence != position + 1
            ):
                raise JournalConflict("Review journal differs or is ahead. Keep the restored copy fenced.")
            prior.append(receipt)
            position += 1
    if journal.high_watermark() != (position, prior[-1].chain_sha256 if prior else GENESIS):
        raise JournalConflict("Review journal changed during verification")
    # Validate the entire local sequence before appending even its first pending
    # event. A gap near the end may indicate an older, divergent restore.
    validated = []
    seen = set()
    pending = 0
    for n, row in enumerate(rows, 1):
        event = event_for(row)
        payload = hashlib.sha256(event.canonical()).hexdigest()
        previous = chain(previous, n, payload)
        if row.revision != n or (row.sequence, row.chain) not in ((None, None), (n, previous)):
            raise JournalConflict("Invalid local review sequence or receipt")
        if n > position and row.sequence is not None:
            raise JournalConflict("Acknowledged review evidence is missing")
        if event.event_id in seen:
            raise JournalConflict("Duplicate review event")
        seen.add(event.event_id)
        validated.append((n, row, event, payload, previous))
    for n, row, event, payload, previous in validated:
        if n <= position:
            receipt = prior[n - 1]
        elif deliver:
            receipt = journal.append(event)
        else:
            pending += 1
            continue
        if (receipt.sequence, receipt.event_id, receipt.payload_sha256, receipt.chain_sha256) != (
            n,
            event.event_id,
            payload,
            previous,
        ):
            raise JournalConflict("Wrong review receipt")
        if row.sequence is None:
            if not deliver:
                pending += 1
                continue
            with engine.begin() as db:
                current = db.execute(
                    select(review_denial).where(review_denial.c.revision == n).with_for_update()
                ).one_or_none()
                if (
                    not current
                    or event_for(current) != event
                    or (current.sequence, current.chain) not in ((None, None), (n, previous))
                ):
                    raise JournalConflict("Local review evidence changed during dispatch")
                db.execute(
                    review_denial.update()
                    .where(review_denial.c.revision == n)
                    .values(sequence=n, chain=previous)
                )
    if deliver and journal.high_watermark() != (len(rows), previous):
        raise JournalConflict("Review journal did not acknowledge the expected history")
    latest, uncovered = snapshot(engine)
    if legacy != uncovered or [event_for(r) for r in rows] != [event_for(r) for r in latest]:
        raise JournalConflict("New review restrictions arrived. Repeat the check.")
    return {"review_revisions": len(rows), "pending": pending, "uncovered_revocations": legacy}


def backlog(engine, expected):
    """Local acknowledgements only. A remote outage must not hide the local queue."""
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    with engine.begin() as db:
        db.exec_driver_sql("SET TRANSACTION READ ONLY")
        db.exec_driver_sql("SET LOCAL statement_timeout='5s'")
        if db.scalar(text("SELECT current_database()")) != expected:
            raise ValueError("Unexpected workbench")
        total, oldest, clock = db.execute(
            select(func.count(), func.min(review_denial.c.at), func.statement_timestamp()).where(
                review_denial.c.sequence.is_(None) | review_denial.c.chain.is_(None)
            )
        ).one()
    return {
        "status": "pending" if total else "empty",
        "pending": total,
        "oldest_pending_seconds": max(0, int((clock - _aware(oldest)).total_seconds())) if total else None,
    }
