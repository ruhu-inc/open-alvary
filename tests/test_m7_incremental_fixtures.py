"""S2 (M7) prerequisite tests for AR20 and C2-T20: routine publication reads only what changed. Not product code.

The reference oracle the incremental path must keep matching: a run that changes one work leaves the
catalogue exactly as a clean full replay of the same approvals would. The AR20 bound: what a routine run
materialises (Store.load and Store.load_works alike) holds no unrelated work and does not grow with the
catalogue. They were strict xfails until S2 M7 step 3.
"""

from test_publish import Collection, public_records, public_texts, snapshot
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from api import store as store_module
from api.store import Store
from operations import publish

WORKS = 12


def catalogue(tmp_path, works=WORKS):
    collection = Collection(tmp_path)
    for n in range(works):
        collection.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"The Fund shall lend {n}.", raw=f"{n % 10}" * 64)
    return collection


def materialised(monkeypatch):
    """Every catalogue row Store.load() or Store.load_works() hands back, by the work it belongs to."""
    seen: list[str] = []
    real, bounded = store_module.Store.load, store_module.Store.load_works

    def count(corpus):
        for name in ("sources", "rights", "versions", "structure", "citations"):
            seen.extend(getattr(row, "source_id", None) or row.id for row in getattr(corpus, name))
        return corpus

    monkeypatch.setattr(store_module.Store, "load", lambda self: count(real(self)))
    monkeypatch.setattr(store_module.Store, "load_works", lambda self, ids: count(bounded(self, ids)))
    return seen


def test_a_run_that_changes_one_work_matches_a_clean_full_replay(both_decisions, store, tmp_path):  # noqa: F811
    """C2-T20 oracle: the incremental result equals a clean replay of the same approvals."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from api.store import metadata

    collection = catalogue(tmp_path)
    collection.run(store)
    collection.approve("rw-doc-3", "The Fund shall lend money.")
    collection.run(store)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    clean = Store(engine)
    (tmp_path / "replay").mkdir()
    replay = catalogue(tmp_path / "replay")
    replay.docs = collection.docs
    replay.run(clean)
    assert public_records(clean) == public_records(store)
    assert public_texts(clean) == public_texts(store)
    ours, theirs = snapshot(store), snapshot(clean)
    by_words = lambda corpus: sorted(v["content_hash"] for v in corpus["versions"])  # noqa: E731
    assert by_words(ours) != [] and set(by_words(theirs)) <= set(by_words(ours))  # history kept, as approved
    engine.dispose()


def test_a_routine_run_materialises_no_unrelated_work(both_decisions, store, tmp_path, monkeypatch):  # noqa: F811
    """C2-T20: for a fixed affected set, no unrelated work's payloads or nodes are materialised."""
    collection = catalogue(tmp_path)
    collection.run(store)
    collection.approve("rw-doc-3", "The Fund shall lend money.")
    seen = materialised(monkeypatch)
    summary = collection.run(store)
    unrelated = {work for work in seen if work.startswith("rw-law-") and work != "rw-law-3"}
    # Only the few picked at random as a control (C4), however large the catalogue.
    assert unrelated == set(summary["control"]["works"]) and len(unrelated) == publish.CONTROL_WORKS
    assert "rw-law-3" in seen  # the changed work was read: the run was not empty


def test_what_a_routine_run_reads_does_not_grow_with_the_catalogue(
    both_decisions, store, tmp_path, monkeypatch
):  # noqa: F811
    """AR20: a bounded read set. Rows read for one changed work stay the same at twice the size."""
    counts = []
    for works in (WORKS, 2 * WORKS):
        path = tmp_path / str(works)
        path.mkdir()
        engine_store = Store(store.engine) if works == WORKS else None
        target = engine_store or _fresh_store()
        collection = catalogue(path, works)
        collection.run(target)
        collection.approve("rw-doc-3", "The Fund shall lend money.")
        seen = materialised(monkeypatch)
        collection.run(target)
        counts.append(len(seen))
        monkeypatch.undo()
    assert counts[1] == counts[0] > 0, counts


def _fresh_store():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from api.store import metadata

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    return Store(engine)
