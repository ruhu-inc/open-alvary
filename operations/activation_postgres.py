"""Separate PostgreSQL decision journal and catalogue commit witnesses.

Install once by an offline owner in each isolated database. Runtime accounts receive
only SELECT and INSERT. A matching witness is part of the same transaction as the
catalogue and its feed, including when a transaction has no public event.
"""

import json
from contextlib import contextmanager
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from api.store import Conflict
from operations.activation import Decisions, digest

LOG = "oa_activation_decision"
LOCAL = "oa_activation_commit"
CHOICES = "oa_reading_choice"


def projections(key, request):
    return [
        (work, change["revision"], key, change["state"].get("preferences", {}))
        for work, change in request.get("selections", {}).items()
        if change.get("materialize")
    ]


def installed(engine):
    if engine.dialect.name != "postgresql":
        return False
    with engine.connect() as db:
        return bool(db.scalar(text("SELECT to_regclass(:table) IS NOT NULL"), {"table": LOCAL}))


def configure(catalogue, journal):
    """Never treat loss of one side of an installed pair as a return to legacy mode."""
    if journal is None:
        if installed(catalogue):
            raise Conflict("Activation journal is required for this catalogue")
        return None
    if isinstance(journal, str):
        if not journal:
            raise Conflict("Missing activation database")
        journal = PostgresDecisions(create_engine(journal, poolclass=NullPool), catalogue)
    if not isinstance(journal, PostgresDecisions) or journal.catalogue is not catalogue:
        raise Conflict("Activation journal must be paired with this catalogue")
    from operations.journal_check import require_independent

    require_independent(catalogue, journal.engine)
    return journal


PAIR = "oa_activation_authority"


def identity(db, side):
    """Read the offline pairing. Never synthesize a new pairing during recovery."""
    if not db.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": PAIR}):
        raise Conflict("Activation pairing is missing. Verify the original authority offline.")
    row = db.execute(text(f"SELECT authority,side FROM {PAIR}")).one_or_none()
    if not row or row.side != side:
        raise Conflict("Wrong activation authority")
    return row.authority


def has_choices(db):
    return db.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": CHOICES})


def _install_choices(db, writer, reader):
    name = LOCAL
    quote = db.dialect.identifier_preparer.quote_identifier
    schema = quote(db.scalar(text("SELECT current_schema()")))
    db.exec_driver_sql(f"""CREATE TABLE {CHOICES} (
        work_hash text NOT NULL, revision bigint NOT NULL CHECK(revision>0),
        operation text NOT NULL REFERENCES {LOCAL}(operation), preferences jsonb NOT NULL,
        PRIMARY KEY(work_hash,revision))""")
    db.exec_driver_sql(f"REVOKE ALL ON {CHOICES} FROM PUBLIC")
    db.exec_driver_sql(f"""CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {CHOICES}
        FOR EACH STATEMENT EXECUTE FUNCTION {name}_immutable()""")
    db.exec_driver_sql(f"ALTER TABLE {CHOICES} ENABLE ALWAYS TRIGGER immutable")
    if reader:
        read_role = db.dialect.identifier_preparer.quote_identifier(reader)
        db.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {read_role}")
        db.exec_driver_sql(f"GRANT SELECT ON {CHOICES} TO {read_role}")
    if writer:
        db.exec_driver_sql(f"GRANT SELECT, INSERT ON {CHOICES} TO {quote(writer)}")


def install(engine, *, catalogue, writer=None, authority=None, reader=None):
    """Provision one side only. No automatic installation or authority grants on a run."""
    if reader and (not catalogue or reader == writer):
        raise Conflict("Use a distinct catalogue reader role")
    if catalogue != isinstance(authority, UUID):
        raise Conflict("Install the journal first, then bind the catalogue to its authority")
    authority = authority or uuid4()
    side = "catalogue" if catalogue else "journal"
    name = LOCAL if catalogue else LOG
    columns = (
        "operation text PRIMARY KEY, request_hash text NOT NULL, event_hash text NOT NULL"
        if catalogue
        else """seq bigint PRIMARY KEY CHECK(seq>0), operation text NOT NULL,
            phase text NOT NULL CHECK(phase IN ('reserved','aborted','committed','applied')),
            body text NOT NULL, seal text NOT NULL, UNIQUE(operation,phase)"""
    )
    with engine.begin() as db:
        quote = db.dialect.identifier_preparer.quote_identifier
        schema = quote(db.scalar(text("SELECT current_schema()")))
        if writer and db.scalar(
            text("""
            SELECT coalesce((SELECT rolsuper OR rolcreaterole OR
                pg_has_role(oid, current_user, 'MEMBER') FROM pg_roles WHERE rolname=:writer),true)
        """),
            {"writer": writer},
        ):
            raise Conflict("Supply an existing unprivileged runtime role separate from the installer")
        db.exec_driver_sql(f"""CREATE TABLE {PAIR} (
            singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
            authority uuid NOT NULL, side text NOT NULL CHECK(side IN ('catalogue','journal')))""")
        db.execute(
            text(f"INSERT INTO {PAIR}(authority,side) VALUES (:id,:side)"), {"id": authority, "side": side}
        )
        db.exec_driver_sql(f"REVOKE ALL ON {PAIR} FROM PUBLIC")
        db.exec_driver_sql(f"CREATE TABLE {name} ({columns})")
        db.exec_driver_sql(f"""CREATE FUNCTION {name}_immutable() RETURNS trigger LANGUAGE plpgsql
            SET search_path TO 'pg_catalog','pg_temp' AS $$
            BEGIN RAISE EXCEPTION 'Immutable publication evidence' USING ERRCODE='42501'; END $$""")
        db.exec_driver_sql(f"""CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {name}
            FOR EACH STATEMENT EXECUTE FUNCTION {name}_immutable()""")
        db.exec_driver_sql(f"ALTER TABLE {name} ENABLE ALWAYS TRIGGER immutable")
        db.exec_driver_sql(f"""CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {PAIR}
            FOR EACH STATEMENT EXECUTE FUNCTION {name}_immutable()""")
        db.exec_driver_sql(f"ALTER TABLE {PAIR} ENABLE ALWAYS TRIGGER immutable")
        db.exec_driver_sql(f"REVOKE ALL ON {name} FROM PUBLIC")
        if catalogue:
            _install_choices(db, writer, reader)
        if writer:
            role = db.dialect.identifier_preparer.quote_identifier(writer)
            db.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {role}")
            db.exec_driver_sql(f"GRANT SELECT, INSERT ON {name} TO {role}")
            db.exec_driver_sql(f"GRANT SELECT ON {PAIR} TO {role}")
    return authority


class PostgresDecisions(Decisions):
    def __init__(self, engine, catalogue):
        if engine.dialect.name != "postgresql" or catalogue.dialect.name != "postgresql":
            raise Conflict("PostgreSQL is required for both authorities")
        # Reject aliases of the catalogue, including alternative connection strings,
        # and verify both databases sit on distinct PostgreSQL clusters before any operation.
        if engine.url.database == catalogue.url.database:
            raise Conflict("Use a separate decision database")
        from operations.journal_check import require_independent

        require_independent(catalogue, engine)
        self.engine = engine
        self.catalogue = catalogue
        with engine.connect() as journal, catalogue.connect() as local:
            self.authority = identity(journal, "journal")
            self._check(local, "catalogue")

    def _check(self, conn, side):
        if identity(conn, side) != self.authority:
            raise Conflict("The activation journal and catalogue have different authorities")

    @contextmanager
    def write(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("SET LOCAL synchronous_commit=on")
            db.exec_driver_sql("SET LOCAL lock_timeout='3s'")
            db.exec_driver_sql("SET LOCAL statement_timeout='5s'")
            db.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtextextended('oa-activation-log',0))")
            self._check(db, "journal")
            yield db

    def rows(self, db):
        return db.exec_driver_sql(f"SELECT seq,operation,phase,body,seal FROM {LOG} ORDER BY seq")

    def record(self, db, values):
        db.execute(
            text(f"INSERT INTO {LOG} VALUES(:n,:k,:p,:b,:h)"),
            dict(zip(("n", "k", "p", "b", "h"), values, strict=True)),
        )

    def install_choices(self, writer, reader):
        """Upgrade a fenced pre-preference pair. Never initialise over lost evidence."""
        from operations.activation import selection_history

        if not reader or reader == writer:
            raise Conflict("Supply distinct existing publisher and reader roles")
        with self.engine.begin() as journal, self.catalogue.begin() as db:
            self._check(journal, "journal")
            self._check(db, "catalogue")
            journal.exec_driver_sql(f"LOCK TABLE {LOG} IN SHARE MODE NOWAIT")
            db.exec_driver_sql(f"LOCK TABLE {LOCAL} IN SHARE MODE NOWAIT")
            if has_choices(db):
                raise Conflict("Reading preferences are already installed")
            if not db.scalar(
                text("SELECT has_table_privilege(:role,:table,'INSERT')"), {"role": writer, "table": LOCAL}
            ):
                raise Conflict("Use the existing catalogue publisher role")
            history = self.history()
            selection_history(history)
            self.verify_catalogue(db, history)
            _install_choices(db, writer, reader)

    def require_choices(self):
        with self.catalogue.connect() as db:
            if not has_choices(db):
                raise Conflict("Install reading preferences offline before enabling this work")

    @staticmethod
    def _transaction(db):
        # An XID alone can recur on a different timeline. Only the original
        # database on the same running primary can certify a negative outcome.
        return dict(
            db.execute(
                text("""
            SELECT pg_current_xact_id()::text AS xid, oid::text AS database_oid,
                   extract(epoch FROM pg_postmaster_start_time())::text AS started
              FROM pg_database WHERE datname=current_database() AND NOT pg_is_in_recovery()
        """)
            )
            .mappings()
            .one()
        )

    def abort_unapplied(self, key):
        """Offline only. Never infer rollback from absence of a witness."""
        history = self.history()
        row = history.get(key, {})
        proof = row.get("committed", {}).get("transaction")
        if not proof or "applied" in row:
            raise Conflict("No unresolved transaction proof")
        outcome = {"aborted_transaction": proof}
        if row.get("aborted") == outcome:
            return
        if "aborted" in row:
            raise Conflict("Operation was already resolved by the writer")
        with self.catalogue.begin() as db:
            db.exec_driver_sql("SET LOCAL idle_in_transaction_session_timeout='7s'")
            if not db.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended('open-alvary:catalogue',0))")
            ):
                raise Conflict("Catalogue writer still active")
            # Also reject any missing earlier witness, orphan preference or
            # prepared transaction. A positive witness must go through confirm.
            self.verify_catalogue(db, history)
            current = self._transaction(db)
            xid = proof["xid"]
            if (
                proof != {**current, "xid": xid}
                or db.scalar(text("SELECT pg_xact_status(CAST(:xid AS xid8))"), {"xid": xid}) != "aborted"
            ):
                raise Conflict("No proof of rollback on the original primary. Keep publication closed.")
        # PostgreSQL's abort is final. Do not hold the withdrawal lock during
        # remote journal I/O. append rechecks the transition under its own lock.
        self.append(key, "aborted", outcome)

    def witness(self, db, key, request, decision):
        self._check(db, "catalogue")
        decision["transaction"] = self._transaction(db)
        db.execute(
            text(f"INSERT INTO {LOCAL} VALUES(:k,:r,:e)"),
            {"k": key, "r": digest(request), "e": digest(decision)},
        )

        for work, revision, operation, preferences in projections(key, request):
            db.execute(
                text(f"INSERT INTO {CHOICES} VALUES(:work,:revision,:operation,CAST(:preferences AS jsonb))"),
                {
                    "work": work,
                    "revision": revision,
                    "operation": operation,
                    "preferences": json.dumps(preferences),
                },
            )

    def confirmed(self, db, key, row):
        self._check(db, "catalogue")
        found = db.execute(
            text(f"SELECT request_hash,event_hash FROM {LOCAL} WHERE operation=:k"), {"k": key}
        ).first()
        actual = (
            db.execute(
                text(
                    f"SELECT work_hash,revision,operation,preferences FROM {CHOICES} WHERE operation=:key ORDER BY work_hash"
                ),
                {"key": key},
            ).all()
            if has_choices(db)
            else []
        )
        return (
            actual == sorted(projections(key, row["reserved"]))
            and found is not None
            and tuple(found)
            == (
                digest(row["reserved"]),
                digest(row["committed"]),
            )
        )

    def verify_catalogue(self, db, history):
        self._check(db, "catalogue")
        if db.scalar(
            text(
                "SELECT EXISTS(SELECT FROM pg_prepared_xacts WHERE database=current_database() AND gid ~ '^oa_[0-9a-f]{32}$')"
            )
        ):
            raise Conflict("Pending publication transaction. Resolve before reopening.")
        local = {
            key: (request, events)
            for key, request, events in db.exec_driver_sql(
                f"SELECT operation,request_hash,event_hash FROM {LOCAL}"
            )
        }
        expected = {
            key: (digest(row["reserved"]), digest(row["committed"]))
            for key, row in history.items()
            if "applied" in row
        }
        actual = (
            db.exec_driver_sql(
                f"SELECT work_hash,revision,operation,preferences FROM {CHOICES} ORDER BY work_hash,revision"
            ).all()
            if has_choices(db)
            else []
        )
        wanted = sorted(item for key in expected for item in projections(key, history[key]["reserved"]))
        if actual != wanted:
            raise Conflict("Reading preferences disagree with the activation journal")
        if local != expected:
            raise Conflict("Activation witnesses disagree. Reconcile both stores before publication.")
