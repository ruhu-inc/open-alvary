"""AT10. Compare a bounded replay to a fresh computation of the eligible set."""

from dataclasses import replace

import pytest
from test_publish import both_decisions as both_decisions
from test_publish import decisions as decisions

from demo.quality.continuity import Ledger, digest
from demo.quality.publication import Reading, publish, visible


@pytest.mark.parametrize("pages_only", [False, True])
def test_twelve_changes_replay_exactly_once_through_worker_restart(tmp_path, pages_only):
    base = {f"law-{i}": Reading(f"d{i}", f"v{i}", "en", "main", f"words-{i}", 1) for i in range(16)}
    changes = list(base)[:12]
    # A shared Details edit, a withdrawal, two members of a changed family and
    # eight ordinary replacements. The last four laws are unrelated controls.
    next_rows = {}
    for n, w in enumerate(changes):
        row = base[w]
        if pages_only:
            next_rows[w] = (replace(row, pages="page-2"), "X")
        elif n == 0:
            next_rows[w] = (row, "Y")
        elif n == 1:
            next_rows[w] = (replace(row, state="revoked"), "X")
        else:
            next_rows[w] = (
                replace(
                    row, version=row.version + "-2", binding=row.binding + ("-rule" if n <= 3 else "-edit")
                ),
                "X",
            )

    log = Ledger(tmp_path / "checkpoint.db", create=True)
    log.append("begin", "open")
    for w, r in base.items():
        publish(log, w, w, log.snapshot().head, [r])
    before = log.snapshot()
    queue = []
    for w in changes:
        op = "update-" + w
        row, details = next_rows[w]
        checkpoint = log.snapshot().head
        receipt = publish(log, w, op, checkpoint, [row], details=details)
        if w == changes[5]:
            # Worker died after the operation committed and before queue acknowledgement.
            log = Ledger(log.path)
            assert publish(log, w, op, checkpoint, [row], details=details) == receipt
        queue.append(w)
    assert queue == changes
    after = log.snapshot()
    for w, r in base.items():
        selected, info = next_rows.get(w, (r, "X"))
        actual = visible(after, w)
        assert actual["details"] == digest(info)
        assert actual["default"] == ({} if selected.state == "revoked" else {"en/main": selected.version})
        if w not in changes:
            assert actual == visible(before, w)
    expected = (
        []
        if pages_only
        else ["details:" + digest(changes[0]), "withdraw:v1"]
        + [key for i in range(2, 12) for key in (f"withdraw:v{i}", f"publish:v{i}-2")]
    )
    assert [e["key"] for e in after.events[len(before.events) :]] == expected
    assert len(after.receipts) - len(before.receipts) == 12


@pytest.mark.parametrize("stopped", [None, "before-the-save", "after-the-save"])
def test_actual_publisher_matches_rebuild_in_reverse_order(
    store, both_decisions, tmp_path, monkeypatch, stopped
):
    """AT10 on the real publisher: twelve changes, its worker stopped on either side of the save and run
    again, against a catalogue built afresh from the same decisions in reverse order."""
    from sqlalchemy import create_engine
    from test_publish import Collection, edit

    from api.store import Store, metadata
    from rights.policy import public_corpus

    def snapshot(db):
        public = public_corpus(db.load())
        return sorted(
            (
                v.source_id,
                v.language,
                v.content_hash,
                sorted(
                    (n.kind, n.locator, n.start_byte, n.end_byte, n.span_hash)
                    for n in public.structure
                    if n.version_id == v.id
                ),
            )
            for v in public.versions
        )

    work = [f"rw-trial-{i}" for i in range(16)]
    initial = Collection(tmp_path)

    def words(i, changed=False):
        return f"Fund {i} {'may' if changed else 'shall'} lend."

    for i, key in enumerate(work):
        initial.add(key, key, words=words(i))
    initial.run(store)
    assert len(snapshot(store)) == 16
    untouched = {v.id for v in store.load().versions if v.source_id in work[12:]}
    edit(initial, work[0], "An unsigned change.")
    initial.docs[work[1]].update(decision="revoked", approved=False)
    for i in range(2, 12):
        initial.approve(work[i], words(i, True))
    if stopped:
        before, save = snapshot(store), Store.save

        def stop(self, *args, **kwargs):
            if stopped == "after-the-save":
                save(self, *args, **kwargs)
            raise ConnectionError("the worker was stopped")

        with monkeypatch.context() as patch:
            patch.setattr(Store, "save", stop)
            with pytest.raises(ConnectionError):
                initial.run(store)
        assert (snapshot(store) == before) == (stopped == "before-the-save")  # all of it, or none
    initial.run(store)
    versions = {v.id for v in store.load().versions}
    assert len(snapshot(store)) == 15 and untouched <= versions
    restart = Collection(tmp_path)
    restart.docs = dict(reversed(list(initial.docs.items())))
    restart.run(store)
    assert {v.id for v in store.load().versions} == versions
    root = tmp_path / "independent"
    root.mkdir()
    rebuilt = Collection(root)
    for i in reversed(range(16)):
        if i != 1:
            rebuilt.add(work[i], work[i], words=words(i, 2 <= i < 12))
    engine = create_engine("sqlite:///" + str(root / "rebuilt.db"))
    try:
        metadata.create_all(engine)
        fresh = Store(engine)
        rebuilt.run(fresh)
        assert snapshot(store) == snapshot(fresh)
    finally:
        engine.dispose()
