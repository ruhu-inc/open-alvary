"""Operator commands for the public change log (changes-contracts.md C1).

sweep               compare every work with its last recorded projection (expiries); after each
                    seed and daily
new-epoch --reason  start a new feed epoch: required after any database restore or loss of a
                    cursor key (SYS-07); clients then reconcile (409 feed_reset)
purge               remove events past retention (400 days) and raise purged_through
status              epoch, baseline, events and the highest publication revision
withdraw-confidentially --work ID
                    take a public record out of public view for a reason that must not be told
                    (privacy, a legal or court order, or another confidential reason): its rights
                    record stops allowing its metadata, and its withdrawal names nothing, to anyone.
                    For a record already withdrawn whose withdrawal keyed callers are told of, stop
                    telling them: a withdrawal naming nothing is appended (what was delivered stays).
                    Either way its privacy review is set to blocked, which the publish job never
                    publishes over, even with a current approval: only an operator lifts that
lift-privacy-block --work ID
                    lift that block: the record's privacy review goes back to pending and nothing
                    else changes. Nothing is published or announced by it: what was withdrawn stays
                    out of public view until a publishing run finds a current approval and a current
                    decision for it

Any other write that takes a record out of public view by changing its rights record is announced as a
withdrawal with reason_code rights_changed, which names the record by its IDs to keyed callers (owner
decision, 2026-10-22). Use withdraw-confidentially, not a catalogue edit, when the reason must not be
told: the withdrawal is recorded with the write that makes it, so it cannot be made confidential later.
"""

import argparse
import json

from sqlalchemy import select, text, update

from api.store import check_legacy_authority, engine_for, tables
from changes.record import current, fence_catalogue, namespace, publish, sweep, withhold


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sweep")
    epoch = commands.add_parser("new-epoch")
    epoch.add_argument("--reason", required=True)
    commands.add_parser("purge")
    commands.add_parser("status")
    confidential = commands.add_parser("withdraw-confidentially")
    confidential.add_argument("--work", required=True)
    lift = commands.add_parser("lift-privacy-block")
    lift.add_argument("--work", required=True)
    args = parser.parse_args(argv)
    engine = engine_for()
    if engine.dialect.name != "postgresql":
        raise SystemExit("The change log lives in PostgreSQL")
    with engine.begin() as conn:
        if args.command != "status":
            # Exclusively, before any row lock: a bounded save holds it shared, then row locks (AG-M7S4-03).
            fence_catalogue(conn)
        ns = namespace(conn)
        state, events = (ns.qualified(conn, "changes", n) for n in ("feed_state", "change_event"))
        if args.command == "sweep":
            check_legacy_authority(conn, write=False)
            print(f"Recorded {sweep(conn)} changes")
        elif args.command == "withdraw-confidentially":
            check_legacy_authority(conn, write=True)
            rights = tables["rights"]
            record = conn.scalar(select(rights.c.payload).where(rights.c.source_id == args.work))
            held = (record or {}) | {"metadata_public": False, "privacy_status": "blocked"}
            # The series it was published in are told no more, from this moment and not from the next
            # publishing run: its publications come down and what was told of them is denied
            # (AG-WHOLE-06). The run keeps the hold while the block stands (operations.publish).
            from operations.series import Step, begin_hold

            if (series := Step.ready(conn)) is not None:
                reached = conn.scalar(text(f"SELECT coalesce(max(publication_revision), 0) FROM {events}"))
                former = conn.scalar(
                    select(tables["sources"].c.payload).where(tables["sources"].c.id == args.work)
                )
                begin_hold(
                    conn, series, args.work, "privacy_hold", reached, (former or {}).get("former_ids") or ()
                )
                others = set(
                    conn.scalars(
                        text(
                            f"DELETE FROM {series['source_publication']} WHERE work_id = :w"
                            " OR origin_work_id = :w RETURNING work_id"
                        ),
                        {"w": args.work},
                    )
                ) - {args.work}
                if others:
                    publish(conn, sorted(others))
            if not current(conn, [args.work]):
                if record is None:
                    # Approved, perhaps, but never public: held back so no publishing run makes it so.
                    hold = ns.qualified(conn, "corpus", "privacy_hold")
                    conn.execute(
                        text(f"INSERT INTO {hold} (work_id) VALUES (:w) ON CONFLICT (work_id) DO NOTHING"),
                        {"w": args.work},
                    )
                    print("Held back: no publishing run publishes it until lift-privacy-block")
                    return 0
                if not withhold(conn, args.work):
                    raise SystemExit("No public record, or withdrawal told to keyed callers, has that ID")
                conn.execute(update(rights).where(rights.c.source_id == args.work).values(payload=held))
                # A record merged into another is named by it no more (DAT-01, D2 2026-12-06).
                sources = tables["sources"]
                for kept, payload in conn.execute(select(sources.c.id, sources.c.payload)).all():
                    if args.work in ((payload or {}).get("former_ids") or ()):
                        former = [i for i in payload["former_ids"] if i != args.work]
                        new = {k: v for k, v in payload.items() if k != "former_ids"}
                        conn.execute(
                            update(sources)
                            .where(sources.c.id == kept)
                            .values(payload=new | ({"former_ids": former} if former else {}))
                        )
                print("Its withdrawal is no longer told; answers already delivered cannot be recalled")
                return 0
            conn.execute(update(rights).where(rights.c.source_id == args.work).values(payload=held))
            recorded = publish(conn, [args.work], confidential=[args.work])
            print(f"Withdrawn; recorded {recorded} changes, none naming the record")
        elif args.command == "lift-privacy-block":
            check_legacy_authority(conn, write=True)
            rights = tables["rights"]
            record = conn.scalar(select(rights.c.payload).where(rights.c.source_id == args.work))
            hold = ns.qualified(conn, "corpus", "privacy_hold")
            if conn.execute(text(f"DELETE FROM {hold} WHERE work_id = :w"), {"w": args.work}).rowcount:
                print("No longer held back. The next publishing run decides whether it is published")
                return 0
            if (record or {}).get("privacy_status") != "blocked":
                raise SystemExit("No record with that ID has its privacy review blocked")
            # Pending clears no text and leaves metadata_public as it is: nothing becomes public by this.
            # The database lets only this transaction take a row out of "blocked" (migration 0054).
            conn.execute(text("SELECT set_config('open_alvary.lift_privacy_block', 'on', true)"))
            conn.execute(
                update(rights)
                .where(rights.c.source_id == args.work)
                .values(payload=record | {"privacy_status": "pending"})
            )
            recorded = publish(conn, [args.work])
            print(
                f"Its privacy review is no longer blocked; recorded {recorded} changes. The next publishing"
                " run decides whether it returns"
            )
        elif args.command == "new-epoch":
            conn.execute(
                text(
                    f"UPDATE {state} SET epoch = gen_random_uuid(), epoch_started_at = statement_timestamp(),"
                    " epoch_reason = :r"
                ),
                {"r": args.reason.strip()[:500]},
            )
            print("New feed epoch started; clients will be told to reconcile")
        elif args.command == "purge":
            # The purge is one function (migration 0055), so the daily job's restricted login, which may
            # not delete from the log, may run it; the database checks the 400 days are kept.
            purge = ns.qualified(conn, "changes", "purge_change_log")
            removed = conn.scalar(text(f"SELECT {purge}(400)"))
            print(f"Purged {removed} events past retention" if removed else "Nothing past retention")
        else:
            row = conn.execute(text(f"SELECT * FROM {state}")).mappings().one()
            count, high = conn.execute(
                text(f"SELECT count(*), coalesce(max(publication_revision), 0) FROM {events}")
            ).one()
            print(json.dumps(dict(row) | {"events": count, "highest_revision": high}, default=str, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
