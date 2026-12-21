"""S2 M7 step 1 on PostgreSQL: Store.load_works matches Store.load on published texts and links."""

import pytest
from sqlalchemy import event
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import store as store  # noqa: F401
from test_store_load_works import by_work, dumped

from api.store import Conflict, Store
from schema.models import Amendment

pytestmark = pytest.mark.postgres


def test_load_works_matches_load_for_each_work_and_its_links(store):  # noqa: F811
    case_law(store)
    corpus = store.load()
    corpus.amendments.append(
        Amendment(id="amendment-test", source_id=CITING, target_source_id=ACT, kind="amends",
                  effective_date="2024-01-01", evidence_url="https://example.org/link", verified=True)
    )  # fmt: skip
    store.save(corpus)
    whole = store.load()
    for ids in ([ACT], [CITED], [CITING], [ACT, CITING], []):
        bounded = store.load_works(ids)
        got = {name: getattr(bounded, name) for name in by_work(whole, ids)}
        assert dumped(got) == dumped(by_work(whole, ids)), ids
    assert {v.source_id for v in store.load_works([CITED]).versions} == {CITED}


def test_load_works_reads_one_snapshot_under_a_concurrent_save(store):  # noqa: F811
    """AG-M7S1-01: a save committed while load_works is between statements is not seen by the later
    statements. Under READ COMMITTED each statement took its own snapshot and read the new title."""
    case_law(store)
    fired = []

    def write_meanwhile(conn, cursor, statement, *args):
        if fired or "FROM jurisdictions" not in statement:
            return
        fired.append(True)
        other = Store(store.engine)
        corpus = other.load_works([ACT])
        corpus.sources[0].title = "Changed meanwhile"
        other.save(corpus)

    event.listen(store.engine, "before_cursor_execute", write_meanwhile)
    try:
        bounded = store.load_works([ACT])
    finally:
        event.remove(store.engine, "before_cursor_execute", write_meanwhile)
    assert fired
    assert bounded.sources[0].title != "Changed meanwhile"
    assert store.load_works([ACT]).sources[0].title == "Changed meanwhile"
    bounded.sources[0].title = "Stale"
    with pytest.raises(Conflict):
        store.save(bounded)


def test_the_inventory_reads_versions_from_their_gate_columns(store):  # noqa: F811
    """AG-M7S23-04: on PostgreSQL the inventory's walk of every version reads no payload, which holds the
    text; only the versions a rights record grants are read for their profile, once each, in batches. What
    it finds is what the whole catalogue says."""
    from operations.publish import _public_reviewed_texts
    from rights.policy import decide

    case_law(store)
    seen = []

    def watch(conn, cursor, statement, *args):
        if "versions" in statement:
            seen.append(statement)

    event.listen(store.engine, "before_cursor_execute", watch)
    try:
        inventory = store.inventory()
    finally:
        event.remove(store.engine, "before_cursor_execute", watch)
    walks = [s for s in seen if "gate_content_hash" in s and "information_schema" not in s]
    assert len(walks) == 1 and "payload" not in walks[0]
    profile_reads = [s for s in seen if "payload" in s]
    assert profile_reads and all(" IN " in s.upper() for s in profile_reads)
    corpus = store.load()
    rights = {r.source_id: r for r in corpus.rights}
    assert inventory.versions == {v.id: (v.source_id, v.content_hash) for v in corpus.versions}
    assert inventory.reviewed == {(v.source_id, v.language) for v in _public_reviewed_texts(corpus)} != set()
    assert inventory.served == {
        (v.source_id, v.language)
        for v in corpus.versions
        if v.serialization_profile and decide(rights.get(v.source_id), v).full_text
    }
    assert (
        inventory.statuses[ACT]["legal_status"] == next(s for s in corpus.sources if s.id == ACT).legal_status
    )


def test_a_stale_bounded_writer_is_refused_on_postgresql(store):  # noqa: F811
    case_law(store)
    first, second = store.load_works([ACT]), store.load_works([ACT])
    first.sources[0].title = "Changed"
    store.save(first)
    second.sources[0].title = "Stale"
    with pytest.raises(Conflict):
        store.save(second)
