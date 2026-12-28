"""Manage workbench operators (run on the server; there is no web route that adds operators).

python -m workbench.admin add reviewer@example.org --name "Ada Reviewer" --roles reviewer,approver
python -m workbench.admin add agent@example.org --name "Review agent" --roles reviewer --agent
python -m workbench.admin deactivate someone@example.org
python -m workbench.admin reactivate someone@example.org
python -m workbench.admin list
python -m workbench.admin enrol someone@example.org   a one-time code (24 hours) to register a passkey
python -m workbench.admin enrol someone@example.org --replace   ...after revoking their passkeys (one lost)
python -m workbench.admin structure-check run --out gs://bucket/folder/   every document built (read-only)
python -m workbench.admin structure-check compare before/ after/ --new-rules ug-act-1   before a rules release
"""

import argparse
import sys

from sqlalchemy import select

from ingestion import settings
from workbench.store import Store, engine_from_environment, operator


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    delivery = sub.add_parser(
        "review-denials", help="Verify or dispatch restrictions to the dedicated workbench journal."
    )
    delivery.add_argument("command", choices=("verify", "dispatch", "backlog"))
    delivery.add_argument("--workbench", required=True)
    delivery.add_argument("--journal", help="Required for verify and dispatch")
    intents = sub.add_parser(
        "structure-intents",
        help="Discover or reconcile pending crash-safe structural hold intents against the structural authority.",
    )
    intents.add_argument("command", choices=("list", "reconcile"))
    intents.add_argument("--act-id", help="Optional single document ID")
    intents.add_argument(
        "--execute",
        action="store_true",
        help="With reconcile: execute still-valid pending intents whose operator remains authorised",
    )
    reset = sub.add_parser(
        "restrict-restored-copy", help="Offline only. Retire all restored access before re-enrolment."
    )
    reset.add_argument("--incident", required=True)
    reset.add_argument(
        "--offline-database",
        required=True,
        help="Exact database name or SQLite path of the isolated restored copy",
    )
    add = sub.add_parser("add")
    add.add_argument("email")
    add.add_argument("--name", required=True)
    add.add_argument(
        "--roles", required=True, help="comma-separated: reviewer, approver, admin, access_admin"
    )
    # Left out, an existing operator keeps what it had (Store.add_operator); a new one is a person.
    add.add_argument(
        "--agent",
        action="store_true",
        default=None,
        help="an agent account (reviewer role only), as the Operators page's 'Agent account'",
    )
    add.add_argument(
        "--may-change-approved",
        action="store_true",
        default=None,
        help="the account may change approved documents (with the guard on approved documents)",
    )
    off = sub.add_parser("deactivate")
    off.add_argument("email")
    on = sub.add_parser("reactivate", help="bring back an operator deactivated earlier")
    on.add_argument("email")
    sub.add_parser("list")
    enrol = sub.add_parser("enrol")
    enrol.add_argument("email")
    enrol.add_argument("--replace", action="store_true", help="Revoke the operator's passkeys first")
    impact = sub.add_parser(
        "impact", help="what a newly prepared copy of the collections would do to review work"
    )
    impact.add_argument("places", help="the new copy's collections, as ALVARY_REVIEW_COLLECTIONS names them")
    impact.add_argument(
        "--gate",
        action="store_true",
        help="the check before a switch: exit 1 if the new copy would harm review work (design 4.4)",
    )
    impact.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="ID",
        help="with --gate: a document or work id the owner allows to be affected (repeat; never a count)",
    )
    impact.add_argument(
        "--snapshot",
        action="store_true",
        help="with --gate: when it passes, copy the current manifests to work/<country>/manifests/",
    )
    carry = sub.add_parser(
        "carry",
        help="a renamed document's page checks carried to its successor, where its pages read the same",
    )
    carry.add_argument("old", help="the document's id before it was renamed")
    carry.add_argument("new", help="its id now, in the collections the workbench reads")
    carry.add_argument(
        "--apply", action="store_true", help="write them; without it, only list what would carry"
    )
    unchanged = sub.add_parser(
        "carry-unchanged",
        help="page checks kept where only a page's flags changed, its text the same and no medium or "
        "high flag new",
    )
    unchanged.add_argument("previous", help="the copy the checks were made in: <place>[:<place>…]")
    unchanged.add_argument(
        "--apply", action="store_true", help="write them; without it, only list what would carry"
    )
    merges = sub.add_parser(
        "identity-merges",
        help="the records of a place found to be the same, as the collection's preparation reads them "
        "(merges.json); it changes nothing",
    )
    merges.add_argument("jurisdiction")
    statuses = sub.add_parser(
        "move-status",
        help="each work's researched legal status, copied from its confirmed Details into its status record",
    )
    statuses.add_argument("--apply", action="store_true", help="write them; without it, only count them")
    moved = sub.add_parser(
        "carry-moved",
        help="page checks carried to the document a checked page moved into, where it reads the same",
    )
    moved.add_argument("previous", help="the copy the checks were made in: <place>[:<place>…]")
    moved.add_argument(
        "--apply", action="store_true", help="write them; without it, only list what would carry"
    )
    check = sub.add_parser(
        "structure-check",
        help="every document's text and structure as publishing builds them, and two such runs compared "
        "(read-only; workbench.structure_check)",
    )
    steps = check.add_subparsers(dest="check", required=True)
    built = steps.add_parser("run", help="build every document of the collections and write one row each")
    built.add_argument(
        "--out", required=True, help="a file, a folder, or gs://bucket/folder/ (never replaced)"
    )
    built.add_argument(
        "--shard", help="K/N: this part of the documents (default: Cloud Run's task index/count)"
    )
    compared = steps.add_parser("compare", help="what the candidate changes; exit 1 where it must not")
    compared.add_argument("before", help="the baseline run: a file or a folder of part files")
    compared.add_argument("after", help="the candidate run")
    compared.add_argument(
        "--new-rules", action="append", default=[], metavar="ID", help="a rules id the release adds (repeat)"
    )
    compared.add_argument(
        "--new-key",
        action="append",
        default=[],
        metavar="JURISDICTION/TYPE",
        help="a (jurisdiction, type) key the release adds: its approved documents are listed (repeat)",
    )
    compared.add_argument(
        "--out-of-date", help="the out-of-date approvals list of the time (CSV with doc_id)"
    )
    fetch = steps.add_parser(
        "golden-fetch", help="choose the local golden corpus (G2) from a baseline run and download it"
    )
    fetch.add_argument(
        "baseline", help="a whole-corpus run (structure-check run): a file or a folder of parts"
    )
    fetch.add_argument(
        "--to", required=True, help="the corpus's folder, e.g. private-staging/structure-golden"
    )
    golden = steps.add_parser("golden", help="build the local golden corpus (no database, no network)")
    golden.add_argument("corpus", help="the corpus's folder")
    golden.add_argument("--out", required=True, help="the rows' file (never replaced)")
    args = parser.parse_args(argv)
    if args.action == "structure-check" and args.check != "run":
        from workbench import structure_check

        return structure_check.main(None, args)  # files only: no database
    settings.load()
    if args.action == "review-denials":
        import json
        import os

        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool

        from operations.journal_postgres import PostgresJournal
        from workbench.restrictions import reconcile

        if args.command == "backlog":
            if args.journal:
                parser.error("The local backlog check uses only --workbench")
            from workbench.restrictions import backlog

            try:
                engine = create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"], poolclass=NullPool)
                try:
                    result = backlog(engine, args.workbench)
                finally:
                    engine.dispose()
            except Exception:
                parser.error("Review backlog unavailable")
            print(json.dumps(result))
            return 1 if result["pending"] else 0
        if not args.journal or args.workbench == args.journal:
            parser.error("Configure a dedicated review journal database")
        try:
            from contextlib import ExitStack

            # Never bootstrap schemas or refresh grants as a side effect of checking.
            with ExitStack() as cleanup:
                engine = create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"], poolclass=NullPool)
                cleanup.callback(engine.dispose)
                journal = create_engine(os.environ["ALVARY_REVIEW_JOURNAL_DATABASE_URL"], poolclass=NullPool)
                cleanup.callback(journal.dispose)
                for service, expected in ((engine, args.workbench), (journal, args.journal)):
                    with service.connect() as db:
                        if (
                            db.dialect.name != "postgresql"
                            or db.scalar(text("SELECT current_database()")) != expected
                        ):
                            parser.error("Wrong review or journal database")
                result = reconcile(engine, PostgresJournal(journal), deliver=args.command == "dispatch")
        except Exception:
            parser.error("Review denials could not be verified. Keep recovery restrictions in place.")
        print(json.dumps(result))
        return 1 if result["pending"] or result["uncovered_revocations"] else 0
    engine = engine_from_environment()
    if args.action == "restrict-restored-copy":
        if not args.offline_database or args.offline_database != engine.url.database:
            parser.error("The named offline copy does not match the configured workbench database.")
        if not args.incident.strip() or len(args.incident) > 200:
            parser.error("Give a bounded incident reference.")
        Store(engine).restrict_after_restore(incident=args.incident)
        print("Restored access restricted. Keep offline until operator authority has been verified.")
        return 0
    store = Store(engine)
    if args.action == "structure-intents":
        import json

        from workbench.structure_edits import pending_hold_intents, reconcile_hold_intents

        if args.command == "list":
            with store.engine.connect() as db:
                rows = pending_hold_intents(db, args.act_id)
            print(json.dumps({"pending": len(rows), "items": rows}))
            return 1 if rows else 0
        counts = reconcile_hold_intents(store, args.act_id, execute=args.execute)
        print(json.dumps(counts))
        return 1 if counts["pending"] else 0
    if args.action == "add":
        store.add_operator(
            args.email,
            args.name,
            {r.strip() for r in args.roles.split(",") if r.strip()},
            agent=args.agent,
            may_change_approved=args.may_change_approved,
        )
    elif args.action == "deactivate":
        store.deactivate(args.email)
    elif args.action == "reactivate":
        store.reactivate(args.email)
    elif args.action == "impact":
        import json

        from schema.jurisdictions import registry
        from workbench import impact

        current, new = impact.libraries(args.places)
        if args.gate:
            checked = impact.gate(store, current, new, registry(), allow=args.allow)
            print(json.dumps({"passes": checked["passes"], **checked["summary"]}, ensure_ascii=False))
            for row in checked["blocking"]:
                print(json.dumps({"blocking": row}, ensure_ascii=False))
            for row in checked["already"]:
                print(json.dumps({"already": row}, ensure_ascii=False))
            for act_id, pages in sorted(checked["carried_after_switch"].items()):
                print(json.dumps({"carry_after_switch": {"id": act_id, "pages": pages}}, ensure_ascii=False))
            if not checked["passes"]:
                print("The gate refuses this switch: see the blocking rows above.", file=sys.stderr)
                return 1
            if args.snapshot:
                for name in impact.snapshot_manifests(current):
                    print(json.dumps({"snapshot": name}, ensure_ascii=False))
            return 0
        found = impact.report(store, current, new, registry())
        print(json.dumps(found["summary"], ensure_ascii=False))
        for key in ("documents_gone", "changed", "approvals_lapsing", "details_orphaned"):
            for row in found[key]:
                print(json.dumps({key: row}, ensure_ascii=False))
    elif args.action == "carry":
        import json

        from workbench import content, impact

        found = impact.carry(store, content.Library(), args.old, args.new, apply=args.apply)
        print(json.dumps({"old": args.old, "new": args.new, "applied": args.apply, **found}))
    elif args.action == "carry-unchanged":
        import json

        from workbench import impact

        library, previous = impact.libraries(args.previous)
        found = impact.carry_unchanged(store, previous, library, apply=args.apply)
        counts = {kind: sum(map(len, pages.values())) for kind, pages in found.items()}
        print(json.dumps({"previous": args.previous, "applied": args.apply, "pages": counts, **found}))
    elif args.action == "identity-merges":
        import json

        from workbench import content, identity

        found = identity.merges(store, content.Library(), args.jurisdiction)
        print(json.dumps(found, ensure_ascii=False, indent=1))
    elif args.action == "move-status":
        import json

        from workbench import status as legal_status

        print(json.dumps({"applied": args.apply, **legal_status.move_from_details(store, apply=args.apply)}))
    elif args.action == "carry-moved":
        import json

        from schema.jurisdictions import registry
        from workbench import impact
        from workbench.review import Review

        library, previous = impact.libraries(args.previous)
        review = Review(store, library, registry())
        found = impact.carry_moved(
            store,
            previous,
            library,
            apply=args.apply,
            stands_approved=lambda a: review.approved(library.act(a)),
        )
        counts = {kind: len(rows) for kind, rows in found.items()}
        print(json.dumps({"previous": args.previous, "applied": args.apply, "pages": counts}))
        for kind, rows in found.items():
            for row in rows:
                print(json.dumps({kind: row}, ensure_ascii=False))
    elif args.action == "structure-check":
        from workbench import structure_check

        return structure_check.main(store, args)
    elif args.action == "enrol":
        if args.replace:
            for key in store.passkeys(args.email.strip().lower()):
                store.revoke_passkey(args.email.strip().lower(), key["credential_id"])
        # Give the code to the operator yourself; it registers a passkey for the Access section.
        print(
            f"Passkey enrolment code for {args.email} (one use, 24 hours): {store.issue_enrolment(args.email)}"
        )
    else:
        with store.engine.connect() as db:
            for row in db.execute(select(operator).order_by(operator.c.email)):
                print(f"{row.email:40} {row.roles:26} {'active' if row.active else 'inactive'}  {row.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
