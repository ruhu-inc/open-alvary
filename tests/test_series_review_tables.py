"""The series register's tables in the review database (M11b-02 stage 1): what the database itself
refuses, before any screen or store rule is built on them. Run on SQLite here and on PostgreSQL in
test_postgres_series_tables_review."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.exc import IntegrityError

from workbench import store

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SERIES = {
    "series_id": "ng-made-up-gazette", "revision": 1, "jurisdiction": "ng", "kind": "gazette",
    "languages": ["en"], "lifecycle": "active", "author": "one@example.org", "created_at": NOW,
    "numbering_note": "", "reason": "",
}  # fmt: skip
APPEARANCE = {
    "occurrence_id": "occ_00000000-0000-4000-a000-000000000001", "revision": 1, "origin_work": "ng-work-1",
    "series_id": "ng-made-up-gazette", "kind": "tied", "facts": {}, "tie_fingerprint": "0" * 64,
    "evidence": {"page": 1}, "historic": False, "historic_reason": "", "reason": "",
    "author": "one@example.org", "created_at": NOW,
}  # fmt: skip
TABLES = (
    store.series_revision, store.series_name, store.series_relation, store.series_decision,
    store.occurrence_revision, store.occurrence_decision,
)  # fmt: skip


def refused(conn, table, values):
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.execute(insert(table).values(**values))


def check(engine):
    with engine.begin() as conn:
        add = lambda table, **values: conn.execute(insert(table).values(**values))  # noqa: E731
        add(store.series_revision, **SERIES)
        # A revision is written once, follows the one before it, and is of a kind a series can be.
        refused(conn, store.series_revision, SERIES)
        refused(conn, store.series_revision, SERIES | {"revision": 3, "expected_head": 1})
        refused(conn, store.series_revision, SERIES | {"revision": 2})
        refused(conn, store.series_revision, SERIES | {"series_id": "ng-site", "kind": "official_website"})
        refused(conn, store.series_revision, SERIES | {"series_id": "ng-loop", "duplicate_of": "ng-loop"})
        refused(conn, store.series_revision, SERIES | {"series_id": "ng-limbo", "lifecycle": "retired"})
        add(store.series_revision, **SERIES | {"revision": 2, "expected_head": 1, "lifecycle": "ended"})

        name = {"series_id": "ng-made-up-gazette", "revision": 1, "language": "en", "role": "current"}
        add(store.series_name, **name, position=1, name="Made-up Gazette")
        add(store.series_name, **name | {"role": "former"}, position=2, name="Made-up Gazette of Old")
        add(store.series_name, **name | {"language": "fr"}, position=3, name="Journal inventé")
        add(store.series_name, **name | {"revision": 2}, position=1, name="Made-up Gazette")
        refused(conn, store.series_name, name | {"position": 4, "name": "A Second Current Name"})
        refused(conn, store.series_name, name | {"position": 1, "name": "The Same Place", "role": "former"})
        refused(conn, store.series_name, name | {"position": 5, "name": "Neither", "role": "other"})

        relation = {"series_id": "ng-made-up-gazette", "revision": 1, "kind": "succeeded_by"}
        add(store.series_relation, **relation, other_series="ng-made-up-successor")
        add(store.series_relation, **relation | {"kind": "split_into"}, other_series="ng-made-up-successor")
        add(store.series_relation, **relation | {"kind": "split_into"}, other_series="ng-made-up-second")
        refused(conn, store.series_relation, relation | {"other_series": "ng-made-up-successor"})
        refused(conn, store.series_relation, relation | {"other_series": "ng-made-up-gazette"})
        refused(conn, store.series_relation, relation | {"other_series": "ng-x", "kind": "renamed"})

        decision = {
            "series_id": "ng-made-up-gazette",
            "revision": 1,
            "decided_by": "two@example.org",
            "decided_at": NOW,
        }
        add(store.series_decision, **decision, decision="checked", reason="")
        # One decision on one exact revision.
        refused(conn, store.series_decision, decision | {"decision": "rejected", "reason": ""})
        refused(conn, store.series_decision, decision | {"revision": 2, "decision": "approved", "reason": ""})

        add(store.occurrence_revision, **APPEARANCE)
        refused(conn, store.occurrence_revision, APPEARANCE)
        # One tied appearance for a record, for good; an extra one copies no fingerprint.
        second = APPEARANCE | {"occurrence_id": "occ_00000000-0000-4000-a000-000000000002"}
        refused(conn, store.occurrence_revision, second)
        refused(conn, store.occurrence_revision, second | {"kind": "extra"})
        refused(conn, store.occurrence_revision, second | {"tie_fingerprint": None})
        add(store.occurrence_revision, **second | {"kind": "extra", "tie_fingerprint": None})
        add(
            store.occurrence_revision,
            **second
            | {"origin_work": "ng-work-2"}
            | {"occurrence_id": "occ_00000000-0000-4000-a000-000000000003"},
        )
        # A later revision of the tied appearance is not a second tie.
        add(
            store.occurrence_revision,
            **APPEARANCE | {"revision": 2, "expected_head": 1, "series_id": "ng-made-up-successor"},
        )

        verdict = {
            "occurrence_id": APPEARANCE["occurrence_id"],
            "revision": 1,
            "decided_by": "two@example.org",
            "decided_at": NOW,
            "reason": "",
        }
        refused(conn, store.occurrence_decision, verdict | {"decision": "checked", "confidential": True})
        add(store.occurrence_decision, **verdict, decision="withdrawn", confidential=True)
        refused(conn, store.occurrence_decision, verdict | {"decision": "checked", "confidential": False})


def test_the_review_database_refuses_what_the_register_must_never_hold():
    engine = create_engine("sqlite://")
    store.metadata.create_all(engine, tables=list(TABLES))
    check(engine)


def test_the_publisher_reads_the_register_and_writes_none_of_it():
    names = {table.name for table in TABLES}
    assert names <= set(store.PUBLISHER_READS) and not names & set(store.PUBLISHER_WRITES)
