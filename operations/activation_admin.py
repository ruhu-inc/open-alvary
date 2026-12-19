"""Offline publication evidence maintenance. Never run as part of a scheduled publish."""

import argparse
import json
import os
import re
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from api.store import Conflict
from operations.activation import Activation
from operations.activation_postgres import LOCAL, LOG, PostgresDecisions, identity, install


def recover_map(log, source, target):
    """Create a private ID correspondence only. Never overwrite a file or restore access."""
    from schema.models import SourceVersion, StructureNode

    data = json.loads(Path(source).read_bytes())
    if not isinstance(data, dict) or set(data) != {"issued_version", "version", "nodes"}:
        raise Conflict("Supply an issued version ID and the complete rebuilt version and nodes")
    version = SourceVersion.model_validate(data["version"])
    nodes = [StructureNode.model_validate(n) for n in data["nodes"]]
    recovered, remapped = log.recover_ids(data["issued_version"], version, nodes)
    result = {
        "purpose": "identity-recovery-only",
        "version": [version.id, recovered.id],
        "nodes": sorted([old.id, new.id] for old, new in zip(nodes, remapped, strict=True)),
    }
    payload = json.dumps(result, sort_keys=True).encode()
    with open(target, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())
    return len(remapped)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "install-journal",
            "install-catalogue",
            "install-preferences",
            "status",
            "verify",
            "abort-reserved",
            "abort-unapplied",
            "confirm",
            "recover-map",
        ),
    )
    parser.add_argument("--catalogue", required=True, help="Expected catalogue database name")
    parser.add_argument("--journal", required=True, help="Expected independent database name")
    parser.add_argument("--writer", help="Runtime role on the side being installed")
    parser.add_argument("--operation", help="Exact oa_ operation from status")
    parser.add_argument("--writers-stopped", action="store_true", help="Attest all publishers are fenced")
    parser.add_argument("--rebuild", help="Private rebuilt version and nodes in JSON")
    parser.add_argument("--output", help="New private path for the ID map")
    parser.add_argument("--reader", help="Role allowed to read the catalogue preference projection")
    args = parser.parse_args(argv)
    if args.reader and (
        args.action not in ("install-catalogue", "install-preferences")
        or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", args.reader)
    ):
        parser.error("Supply a single catalogue reader role only when installing the catalogue")
    if args.action == "recover-map":
        if not args.rebuild or not args.output:
            parser.error("Both --rebuild and --output are required to recover IDs")
    elif args.rebuild is not None or args.output is not None:
        parser.error("Rebuild paths are only accepted for recover-map")
    installing = args.action.startswith("install-")
    resolving = args.action in ("abort-reserved", "abort-unapplied", "confirm")
    if installing != bool(args.writer) or (
        args.writer and not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", args.writer)
    ):
        parser.error("Supply a single lower-case runtime role only when installing")
    if resolving != bool(args.operation) or (
        args.operation and not re.fullmatch("oa_[0-9a-f]{32}", args.operation)
    ):
        parser.error("Supply an exact operation only for abort-reserved, abort-unapplied or confirm")
    if args.action != "status" and not args.writers_stopped:
        parser.error("Fence publishers first and attest with --writers-stopped")
    if args.catalogue == args.journal:
        parser.error("Use two different databases")
    try:
        with ExitStack() as stack:

            def connect(variable, expected):
                engine = create_engine(os.environ[variable], poolclass=NullPool)
                stack.callback(engine.dispose)
                if engine.dialect.name != "postgresql":
                    raise Conflict("Both databases must be PostgreSQL")
                with engine.connect() as conn:
                    if conn.scalar(text("SELECT current_database()")) != expected:
                        raise Conflict("Unexpected database")
                return engine

            catalogue = connect("DATABASE_URL", args.catalogue)
            journal = connect("ALVARY_ACTIVATION_DATABASE_URL", args.journal)
            if args.action == "status":
                # Read-only diagnostic: inspect unresolved operations without certifying a broken topology.
                from operations.journal_check import cluster_id

                try:
                    c_id, j_id = cluster_id(catalogue), cluster_id(journal)
                    topology = "distinct_clusters" if (c_id and j_id and c_id != j_id) else "shared_cluster"
                except Exception:
                    topology = "unverified"
                with journal.connect() as conn:
                    rows = conn.execute(text(f"SELECT operation, phase FROM {LOG} ORDER BY seq")).all()
                history: dict[str, set[str]] = {}
                for operation, phase in rows:
                    history.setdefault(operation, set()).add(phase)
                print(
                    json.dumps(
                        {
                            "topology": topology,
                            "certified": False,
                            "operations": len(history),
                            "unresolved": {
                                k: "committed" if "committed" in phases else "reserved"
                                for k, phases in history.items()
                                if "applied" not in phases and "aborted" not in phases
                            },
                        }
                    )
                )
                return
            from operations.journal_check import require_independent

            require_independent(catalogue, journal)
            if args.action == "install-journal":
                install(journal, catalogue=False, writer=args.writer)
                return
            if args.action == "install-catalogue":
                with journal.begin() as db:
                    authority = identity(db, "journal")
                    db.exec_driver_sql(f"LOCK TABLE {LOG} IN SHARE MODE NOWAIT")
                    if db.scalar(text(f"SELECT EXISTS(SELECT FROM {LOG})")):
                        raise Conflict("Do not initialize a fresh catalogue against an existing history")
                    install(
                        catalogue, catalogue=True, writer=args.writer, authority=authority, reader=args.reader
                    )
                return
            log = PostgresDecisions(journal, catalogue)
            if args.action == "install-preferences":
                log.install_choices(args.writer, args.reader)
                return
            if args.action == "recover-map":
                count = recover_map(log, args.rebuild, args.output)
                print(json.dumps({"mapped_nodes": count, "permission_granted": False}))
                return
            candidate = Activation(catalogue, log, UUID(hex=args.operation[3:]) if resolving else UUID(int=0))
            if args.action == "verify":
                print(json.dumps({"bindings": candidate.reconcile()}))
                return
            row = log.history().get(candidate.key)
            if not row:
                raise Conflict("No such reservation")
            if args.action == "abort-reserved":
                if set(row) not in ({"reserved"}, {"reserved", "aborted"}):
                    raise Conflict("Cannot abort a committed operation")
                with catalogue.connect() as conn:
                    if conn.scalar(text(f"SELECT 1 FROM {LOCAL} WHERE operation=:k"), {"k": candidate.key}):
                        raise Conflict("A catalogue witness exists")
                candidate.abort_reserved()
            elif args.action == "abort-unapplied":
                log.abort_unapplied(candidate.key)
            else:
                if "committed" not in row or "aborted" in row:
                    raise Conflict("No commit to confirm")
                with catalogue.connect() as conn:
                    if not candidate._confirmed(conn, row):
                        raise Conflict("Unknown outcome. Keep publication closed")
                candidate.finish_prepared()
    except Conflict as exc:
        parser.error(str(exc))
    except Exception:
        parser.error(
            "Could not verify both databases. Check configuration, permissions and evidence offline."
        )


if __name__ == "__main__":
    main()
