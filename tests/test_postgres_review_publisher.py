"""The publisher's own login to the review database (workbench.store.provision_publisher): it reads what
publishing needs, writes only the publishing tables, and can read no session, passkey or enrolment code
and change no review."""

import secrets
import string
from uuid import uuid4

import pytest
from postgres_support import validated_test_url
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import NullPool

from operations import publish
from workbench import store as review

pytestmark = pytest.mark.postgres
FORBIDDEN = (
    "SELECT * FROM session",
    "SELECT * FROM operator_passkey",
    "SELECT * FROM passkey_enrolment",
    "SELECT * FROM auth_flow",
    "SELECT * FROM audit_event",
    "UPDATE operator SET name = 'x'",
    "UPDATE approval SET decision = 'approved'",
    "DELETE FROM approval",
    "INSERT INTO page_revision (act_id) VALUES ('x')",
    "DELETE FROM publication_status",
    "CREATE TABLE intruder (id int)",
)


def test_the_publisher_reads_what_publishing_needs_and_writes_only_its_own_tables(monkeypatch, capsys):
    """As on Cloud SQL: the review database belongs to the workbench's own login, which may create roles
    but is no superuser; the publisher's login is made at one start and its password set at the next."""
    url = validated_test_url()
    name = "oa_" + uuid4().hex + "_test"
    owner_role = "review_owner_" + uuid4().hex[:8]
    admin = create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    alphabet = string.ascii_letters + string.digits
    password, owner_password = ("".join(secrets.choice(alphabet) for _ in range(32)) for _ in range(2))
    engines = []
    with admin.connect() as conn:
        conn.execute(text(f"CREATE ROLE {owner_role} LOGIN CREATEROLE CREATEDB PASSWORD '{owner_password}'"))
        conn.execute(text(f'CREATE DATABASE "{name}" OWNER {owner_role}'))
    try:
        owner_url = url.set(database=name, username=owner_role, password=owner_password).render_as_string(
            hide_password=False
        )
        publisher_url = url.set(database=name, username=review.PUBLISHER, password=password)
        monkeypatch.setenv(
            "ALVARY_REVIEW_PUBLISHER_DATABASE_URL", publisher_url.render_as_string(hide_password=False)
        )
        owner = review.connect(owner_url)
        engines.append(owner)
        store = review.Store(owner)
        store.add_operator("app@example.org", "App", {"approver"})
        publisher = create_engine(publisher_url, poolclass=NullPool)
        engines.append(publisher)
        with publisher.connect() as db:
            assert db.execute(text("SELECT count(*) FROM approval")).scalar() == 0
            assert db.execute(text("SELECT name FROM operator")).scalar() == "App"
            assert db.execute(text("SELECT count(*) FROM detail_revision")).scalar() == 0
        # Each question publishing asks of the review store, with that login (warning_looks was refused on
        # staging, 30 December 2026).
        asked = review.Store(publisher)
        assert not asked.warning_looks("rw-x") and not asked.structures_for(["rw-x"])
        for question in ("latest_pages", "latest_details", "latest_component_details"):
            assert not getattr(asked, question)("rw-x")
        assert asked.names(["app@example.org"]) == {"app@example.org": "App"}
        assert not asked.approved_ids() and not asked.latest_statuses(["rw-x"])
        for statement in FORBIDDEN:
            with publisher.connect() as db, pytest.raises(ProgrammingError, match="permission denied"):
                db.execute(text(statement))
        # Its own record of a run, which the workbench reads.
        log = publish.PublicationLog(publisher)
        run, trigger, _ = log.start()
        row = {
            "document_id": "rw-x",
            "work": "rw-x",
            "jurisdiction": "rw",
            "details": "public",
            "text": "no_decision",
            "reason": "",
        }
        log.record(run, [row], {})
        log.record(run, [row], log.statuses())  # an update, not a second row
        log.finish(run, "succeeded", {"countries": {}})
        assert trigger == "schedule" and store.publication_statuses()["rw-x"]["details"] == "public"
        assert [r["status"] for r in store.publication_runs()] == ["succeeded"]
        # An older copy starting beside this one, or put back by an undo, keeps the rights a newer one gave.
        with owner.begin() as db:
            db.execute(text("UPDATE publisher_rights SET version = version + 1"))
        with monkeypatch.context() as older:
            older.setattr(
                review, "PUBLISHER_READS", tuple(t for t in review.PUBLISHER_READS if t != "warning_look")
            )
            review.provision_publisher(owner, password)
        assert not asked.warning_looks("rw-x")
        # The newest copy takes back what the publisher is no longer to have.
        with owner.begin() as db:
            db.execute(text("UPDATE publisher_rights SET version = version - 1"))
            db.execute(text(f"GRANT SELECT ON session TO {review.PUBLISHER}"))
        review.provision_publisher(owner, password)
        with publisher.connect() as db, pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("SELECT 1 FROM session"))
        # The next start sets the password again (a new one after a rotation) without a superuser.
        rotated = "".join(secrets.choice(alphabet) for _ in range(32))
        monkeypatch.setenv(
            "ALVARY_REVIEW_PUBLISHER_DATABASE_URL",
            publisher_url.set(password=rotated).render_as_string(hide_password=False),
        )
        engines.append(review.connect(owner_url))
        assert "not made" not in capsys.readouterr().err
        rotated_engine = create_engine(publisher_url.set(password=rotated), poolclass=NullPool)
        engines.append(rotated_engine)
        with rotated_engine.connect() as db:
            db.execute(text("SELECT 1 FROM approval LIMIT 1"))
        with pytest.raises(SystemExit, match="generated"):
            review.provision_publisher(owner, "short'; DROP TABLE approval; --")
        # A refusal is logged without the statement, so the password never reaches the log.
        with admin.connect() as conn:
            conn.execute(text(f"ALTER ROLE {owner_role} NOCREATEROLE"))
        engines.append(review.connect(owner_url))
        err = capsys.readouterr().err
        assert "the publisher's login was not made: InsufficientPrivilege" in err and rotated not in err
    finally:
        for engine in engines:
            engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))  # its grants to the publisher with it
            conn.execute(text(f"DROP ROLE IF EXISTS {review.PUBLISHER}"))
            conn.execute(text(f"DROP ROLE IF EXISTS {owner_role}"))
        admin.dispose()
