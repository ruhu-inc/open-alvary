"""S2 M7 step 3 (AR20): when a routine run reads only the works its plan names, and what it still sees
country-wide. The bounded run's results are compared with a full reconciliation in
test_m7_bounded_matches_full; these name each rule on its own."""

from datetime import UTC, datetime, timedelta

from test_publish import Collection, named_judgment, public_records
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from operations import publish


def catalogue(tmp_path, works=6):
    collection = Collection(tmp_path)
    for n in range(works):
        collection.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"The Fund shall lend {n}.", raw=f"{n % 10}" * 64)
    return collection


def test_a_routine_run_counts_its_inventory_check_and_says_what_it_read(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    first = collection.run(store)
    assert first["scope"] == {"bounded": False, "why": "no run has ended yet"}
    collection.approve("rw-doc-2", "The Fund shall lend money.")
    second = collection.run(store)
    assert second["scope"] == {"bounded": True, "works": 1}
    assert second["inventory"]["checks"] == 1 and second["inventory"]["rows"] > 0
    assert second["countries"]["rw"]["texts"]["published"] == 1


def test_an_explicit_reconciliation_a_failed_run_or_changed_rules_read_everything(
    both_decisions, store, tmp_path, monkeypatch
):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    assert collection.run(store, full=True)["scope"]["bounded"] is False
    assert collection.run(store, dry_run=True)["scope"]["bounded"] is False
    assert collection.run(store)["scope"]["bounded"] is True
    # A run that failed: the next one reconciles everything.
    broken = publish.publish_records

    def failing(*args, **kwargs):
        raise publish.Refused("stopped")

    monkeypatch.setattr(publish, "publish_records", failing)
    collection.approve("rw-doc-1", "Changed.")
    try:
        collection.run(store)
    except publish.Refused:
        pass
    monkeypatch.setattr(publish, "publish_records", broken)
    assert collection.run(store)["scope"] == {"bounded": False, "why": "the last run did not succeed"}
    assert collection.run(store)["scope"]["bounded"] is True
    # A decision recorded again, or a deploy: the decisions or rules a run rests on changed.
    publish.decide("rw", "Ada Reviewer", 6, [], "", "")
    assert collection.run(store)["scope"] == {
        "bounded": False,
        "why": "the decisions or the rules changed since the last run",
    }
    assert collection.run(store)["scope"]["bounded"] is True


def test_an_operators_write_outside_a_run_brings_its_work_into_the_next(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    corpus = store.load()
    corpus.rights = [
        r.model_copy(update={"privacy_status": "blocked", "metadata_public": False})
        if r.source_id == "rw-law-4"
        else r
        for r in corpus.rights
    ]
    store.save(corpus)
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 1}
    assert collection.statuses()["rw-doc-4"]["details"] == "blocked"
    assert "rw-law-4" not in public_records(store)


def test_names_withheld_outside_the_plan_still_keep_their_events_private(
    both_decisions, store, tmp_path, monkeypatch
):  # noqa: F811
    """The legal events publish with every work whose names are withheld held back, read from the whole
    country's approvals, not only the works the bounded run read."""
    from operations import legal_changes

    collection = catalogue(tmp_path, works=3)
    collection.add("rw-case", "rw-case", record=named_judgment(True), anonymisation="partial")
    collection.run(store)
    collection.run(store)
    held = []
    monkeypatch.setattr(
        legal_changes, "publish", lambda engine, heads, names, aliases, h, **_: held.append(h) or {}
    )
    collection.approve("rw-doc-0", "The Fund shall lend money.")
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 1}
    assert held and "rw-case" in held[-1]


def test_a_legal_status_checked_since_the_last_run_is_published_by_the_next(both_decisions, store, tmp_path):  # noqa: F811
    """A status is checked outside the approval: the plan reads when it was checked, not the approval."""
    collection = catalogue(tmp_path, works=3)
    collection.run(store)
    checked = {"legal_status": "repealed", "as_of": "2026-12-01", "note": None, "evidence_url": None}
    collection.docs["rw-doc-1"]["status"] = checked | {"created_at": datetime.now(UTC)}
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 1}
    assert next(s for s in store.load().sources if s.id == "rw-law-1").status_as_of is not None
    # Checked before the last run began: that run published it, and the next has nothing to do.
    collection.docs["rw-doc-1"]["status"] = checked | {"created_at": datetime.now(UTC) - timedelta(days=1)}
    assert collection.run(store)["scope"] == {"bounded": True, "works": 0}


def test_a_record_an_operator_withdrew_with_no_text_public_is_still_seen(both_decisions, store, tmp_path):  # noqa: F811
    """Names withheld: the record is public and no text of it is. An operator's withdrawal of the record
    alone shows only as the record differing from what the log says the last run left."""
    collection = catalogue(tmp_path, works=2)
    collection.add("rw-case", "rw-case", record=named_judgment(True), anonymisation="partial")
    collection.run(store)
    collection.run(store)
    assert "rw-case" in public_records(store)
    corpus = store.load()
    corpus.rights = [
        r.model_copy(update={"privacy_status": "blocked", "metadata_public": False})
        if r.source_id == "rw-case"
        else r
        for r in corpus.rights
    ]
    store.save(corpus)
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 1}
    assert collection.statuses()["rw-case"]["details"] == "blocked"


def test_an_edit_undone_is_said_on_its_document_at_the_next_run(both_decisions, store, tmp_path):  # noqa: F811
    from test_publish import edit

    collection = catalogue(tmp_path, works=3)
    collection.run(store)
    edit(collection, "rw-doc-1", "An unapproved draft.")
    collection.run(store)
    assert collection.statuses()["rw-doc-1"]["reason"] == publish.EDIT_WAITS
    collection.docs["rw-doc-1"].update(built=collection.docs["rw-doc-1"]["bound"], approved=True)
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 1}
    assert collection.statuses()["rw-doc-1"]["reason"] == ""


def test_a_bounded_run_that_meets_a_conflict_starts_again_once_from_fresh_evidence(
    both_decisions, store, tmp_path, monkeypatch
):  # noqa: F811
    """AR20: on changed membership restart from fresh evidence. The run is recorded failed and started
    again; after a failed run the next is full, so it reconciles whatever the other writer changed."""
    from api import store as store_module

    collection = catalogue(tmp_path, works=3)
    collection.run(store)
    collection.approve("rw-doc-1", "Changed.")
    real, met = store_module.Store.save, []

    def conflict_once(self, corpus, *args, bounded=False, **kwargs):
        if bounded and not met:
            met.append(True)
            raise store_module.Conflict("The catalogue changed while this was prepared (sources rw-law-1)")
        return real(self, corpus, *args, bounded=bounded, **kwargs)

    monkeypatch.setattr(store_module.Store, "save", conflict_once)
    summary = collection.run(store)
    assert met and summary["scope"] == {"bounded": False, "why": "the last run did not succeed"}
    assert [r["status"] for r in collection.runs()][-2:] == ["failed", "succeeded"]
    assert collection.statuses()["rw-doc-1"]["text"] == "public"


def test_a_routine_runs_save_is_bounded_to_the_works_its_plan_named():
    """S2 M7 step 4 (AG-M7S4-04): Store.save rechecks exactly these works under its locks; without them
    it saves as a whole-catalogue write."""
    seen = {}

    class Real:
        engine = None

        def save(self, corpus, **kwargs):
            seen.update(kwargs)

    publish._Scoped(Real(), ["rw-law-2", "rw-law-1"]).save("corpus", lift_privacy_block=False)
    assert seen["bounded"] is True and set(seen["works"]) == {"rw-law-1", "rw-law-2"}


def test_a_routine_run_reads_a_few_unplanned_works_and_expects_no_change(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    assert "control" not in collection.run(store)  # it read everything
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 0}
    assert len(summary["control"]["works"]) == publish.CONTROL_WORKS and summary["control"]["changed"] == []
    collection.approve("rw-doc-2", "The Fund shall lend money.")
    summary = collection.run(store)
    assert "rw-law-2" not in summary["control"]["works"] and summary["scope"]["works"] == 1
    assert summary["control"]["changed"] == []


def test_a_work_the_plan_missed_is_found_by_the_control_and_everything_is_read_next(
    both_decisions, store, tmp_path, monkeypatch
):  # noqa: F811
    from operations import affected

    collection = catalogue(tmp_path)
    collection.run(store)
    real = affected.plan

    def forgetful(*args, **kwargs):
        found = real(*args, **kwargs)
        found.works.discard("rw-law-2")
        return found

    monkeypatch.setattr(affected, "plan", forgetful)
    monkeypatch.setattr(publish, "CONTROL_WORKS", 6)
    collection.approve("rw-doc-2", "The Fund shall lend money.")
    summary = collection.run(store)
    assert summary["scope"] == {"bounded": True, "works": 0}
    assert summary["control"]["changed"] == ["rw-law-2"]  # and this run put it right
    after = collection.run(store)
    assert after["scope"]["bounded"] is False and "its control found a work" in after["scope"]["why"]
    assert collection.run(store)["scope"]["bounded"] is True
