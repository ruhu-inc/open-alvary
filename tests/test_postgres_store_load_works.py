"""S2 M7 step 1 on PostgreSQL: Store.load_works matches Store.load on published texts and links."""

import pytest
from test_citations import ACT, CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_unapplied_changes import store as store  # noqa: F401
from test_store_load_works import by_work, dumped

from api.store import Conflict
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


def test_a_stale_bounded_writer_is_refused_on_postgresql(store):  # noqa: F811
    case_law(store)
    first, second = store.load_works([ACT]), store.load_works([ACT])
    first.sources[0].title = "Changed"
    store.save(first)
    second.sources[0].title = "Stale"
    with pytest.raises(Conflict):
        store.save(second)
