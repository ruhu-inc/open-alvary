"""S2 M7 step 1 (AR20): Store.load_works reads only the named works and what their links need.

Parity with Store.load on the same works, nothing of any other work's texts or nodes, and save()
behaving on a bounded corpus as on a whole one: changed rows written, a row changed since refused,
the merge checks still holding for a merged work outside the bounded set.
"""

import pytest
from sqlalchemy import event
from test_publish import Collection
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from api.store import Conflict, MergedRefused

LINKED, OTHER = "ng-isa-2025", "ng-isa-2007"  # the shipped catalogue's one link: 2025 repeals 2007


def by_work(corpus, ids):
    """What Store.load holds of these works, as load_works must give it."""
    links = [a for a in corpus.amendments if a.source_id in ids or a.target_source_id in ids]
    ends = set(ids) | {w for a in links for w in (a.source_id, a.target_source_id)}
    versions = [v for v in corpus.versions if v.source_id in ids]
    shown = {v.id for v in versions}
    return {
        "jurisdictions": corpus.jurisdictions,
        "authorities": corpus.authorities,
        "languages": corpus.languages,
        "sources": [s for s in corpus.sources if s.id in ends],
        "rights": [r for r in corpus.rights if r.source_id in ends],
        "versions": versions,
        "structure": [n for n in corpus.structure if n.source_id in ids],
        "citations": [c for c in corpus.citations if c.source_id in ids],
        "amendments": links,
        "translations": [t for t in corpus.translations if t.source_version_id in shown],
    }


def dumped(fields):
    return {
        name: sorted((m.model_dump(mode="json") for m in rows), key=lambda m: m["id"])
        for name, rows in fields.items()
    }


def test_it_holds_what_load_holds_of_those_works_and_their_links(store, cleared):
    store.save(cleared)
    whole = store.load()
    for ids in ([LINKED], [OTHER], [cleared.sources[0].id], [s.id for s in whole.sources[:3]], []):
        bounded = store.load_works(ids)
        got = {name: getattr(bounded, name) for name in by_work(whole, ids)}
        assert dumped(got) == dumped(by_work(whole, ids)), ids


def test_it_reads_no_text_or_node_of_another_work(both_decisions, store, tmp_path):  # noqa: F811
    collection = Collection(tmp_path)
    for n in range(12):
        collection.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"The Fund shall lend {n}.", raw=f"{n % 10}" * 64)
    collection.run(store)
    bounded = store.load_works(["rw-law-3"])
    assert {v.source_id for v in bounded.versions} == {"rw-law-3"}
    assert {n.source_id for n in bounded.structure} == {"rw-law-3"}
    assert {s.id for s in bounded.sources} == {"rw-law-3"} and {r.source_id for r in bounded.rights} == {
        "rw-law-3"
    }


def test_a_bounded_corpus_saves_only_what_changed_and_refuses_a_row_changed_since(store, cleared):
    store.save(cleared)
    work = cleared.sources[0].id
    first, second = store.load_works([work]), store.load_works([work])
    first.sources[0].title = "Changed through a bounded read"
    store.save(first)
    assert next(s for s in store.load().sources if s.id == work).title == "Changed through a bounded read"
    second.sources[0].title = "A stale writer"
    with pytest.raises(Conflict):
        store.save(second)
    untouched = store.load()
    assert len(untouched.sources) == len(cleared.sources)  # nothing outside the bounded set was dropped


def test_a_merge_through_a_bounded_corpus_must_still_take_the_merged_work_down(store, cleared):
    """AG-AR09-01 holds when the merged work is outside the bounded set: its stored rights answer."""
    store.save(cleared)
    kept, merged = cleared.sources[0].id, cleared.sources[1].id
    corpus = store.load_works([kept])
    assert merged not in {s.id for s in corpus.sources}
    corpus.sources[0].former_ids = [merged]
    with pytest.raises(MergedRefused):
        store.save(corpus)


def test_the_outside_rights_lookup_is_batched_like_load_works(store, cleared):
    """AG-M7S1-02: a save merging more works than one batch reads their rights 500 at a time, and the
    merged work in a later batch still refuses the save."""

    store.save(cleared)
    kept, merged = cleared.sources[0].id, cleared.sources[1].id
    corpus = store.load_works([kept])
    corpus.sources[0].former_ids = [f"aa-merged-{n:04d}" for n in range(700)] + [merged]
    sizes = []

    def count(conn, cursor, statement, parameters, *args):
        if "FROM rights" in statement and "source_id IN" in statement:
            sizes.append(statement.count("?") + statement.count("%("))

    event.listen(store.engine, "before_cursor_execute", count)
    try:
        with pytest.raises(MergedRefused):
            store.save(corpus)
    finally:
        event.remove(store.engine, "before_cursor_execute", count)
    assert len(sizes) == 2 and max(sizes) <= 500, sizes
