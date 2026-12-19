"""Read-only check for co-located journals. Never a substitute for a recovery rehearsal."""

import argparse
import json
import os
from contextlib import ExitStack

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from operations.activation_postgres import identity

PAIRS = {
    "activation": ("DATABASE_URL", "ALVARY_ACTIVATION_DATABASE_URL"),
    "denials": ("DATABASE_URL", "ALVARY_JOURNAL_DATABASE_URL"),
    "review": ("ALVARY_REVIEW_DATABASE_URL", "ALVARY_REVIEW_JOURNAL_DATABASE_URL"),
    "structure_holds": ("DATABASE_URL", "ALVARY_STRUCTURE_HOLDS_DATABASE_URL"),
    "structure_holds_review": ("ALVARY_REVIEW_DATABASE_URL", "ALVARY_STRUCTURE_HOLDS_DATABASE_URL"),
}


def cluster_id(engine):
    if engine.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    with engine.begin() as db:
        db.exec_driver_sql("SET TRANSACTION READ ONLY")
        db.exec_driver_sql("SET LOCAL statement_timeout='5s'")
        return db.scalar(text("SELECT system_identifier FROM pg_catalog.pg_control_system()"))


def require_independent(primary, journal):
    from api.store import Conflict

    try:
        a, b = cluster_id(primary), cluster_id(journal)
    except Exception as exc:
        raise Conflict("Cannot verify independent journal clusters") from exc
    if not a or not b or a == b:
        raise Conflict("A separate decision database on an independent cluster is required")


def inspect_pair(kind, primary, journal):
    """Reject even different databases on the same cluster. Never print database identities."""
    clusters = []
    pair = []
    with ExitStack() as stack:
        for index, expected in enumerate((primary, journal)):
            engine = create_engine(
                os.environ[PAIRS[kind][index]], poolclass=NullPool, connect_args={"connect_timeout": 5}
            )
            stack.callback(engine.dispose)
            if engine.dialect.name != "postgresql":
                raise ValueError("PostgreSQL required")
            conn = stack.enter_context(engine.begin())
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql("SET LOCAL statement_timeout='5s'")
            if conn.scalar(text("SELECT current_database()")) != expected:
                raise ValueError("Unexpected database")
            identifier = conn.scalar(text("SELECT system_identifier FROM pg_catalog.pg_control_system()"))
            if not identifier:
                raise ValueError("Unable to identify cluster")
            clusters.append(identifier)
            if kind == "activation":
                pair.append(identity(conn, ("catalogue", "journal")[index]))
            elif kind.startswith("structure_holds"):
                if index:
                    if not conn.scalar(text("SELECT to_regclass('oa_structure_authority') IS NOT NULL")):
                        raise ValueError("Structural authority missing")
                    if os.environ.get("ALVARY_STRUCTURE_HOLDS_AUTHORITY"):
                        from rights.structure_holds import parse_authority_pin

                        expected_id, _, _ = parse_authority_pin(
                            os.environ["ALVARY_STRUCTURE_HOLDS_AUTHORITY"]
                        )
                        actual_id = conn.scalar(text("SELECT authority_id::text FROM oa_structure_authority"))
                        if actual_id != expected_id:
                            raise ValueError("Structural authority identity mismatch")
            elif index and not conn.scalar(text("SELECT to_regclass('journal_event') IS NOT NULL")):
                raise ValueError("Journal missing")
    if pair and (not pair[0] or pair[0] != pair[1]):
        raise ValueError("Pairing mismatch")
    return clusters[0] != clusters[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=PAIRS)
    parser.add_argument("--primary", required=True)
    parser.add_argument("--journal", required=True)
    args = parser.parse_args(argv)
    try:
        separate = inspect_pair(args.kind, args.primary, args.journal)
    except Exception:
        print(json.dumps({"status": "unverified"}))
        return 2
    print(json.dumps({"status": "distinct_clusters" if separate else "shared_cluster"}))
    return 0 if separate else 1


if __name__ == "__main__":
    raise SystemExit(main())
