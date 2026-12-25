"""S2 M7 step 2 (AR20, C2 table, C2-T20 cases): the affected-work plan is sound and bounded.

Sound: every work a full run actually changes is in the plan, or the plan says full. Bounded: a run with
nothing new plans nothing, and one change plans its own work and what is linked to it, not the rest.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_publish import Collection, decided, edit
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from operations import publish
from operations.affected import plan
from schema.models import Amendment

WORKS = 8


def catalogue(tmp_path):
    collection = Collection(tmp_path)
    for n in range(WORKS):
        collection.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"The Fund shall lend {n}.", raw=f"{n % 10}" * 64)
    return collection


def by_work(store) -> dict[str, str]:
    """Every catalogue row, grouped by the work it belongs to (links under both ends)."""
    corpus = store.load()
    out: dict[str, list] = {}
    for name in ("sources", "rights", "versions", "structure", "citations"):
        for row in getattr(corpus, name):
            out.setdefault(getattr(row, "source_id", None) or row.id, []).append(row.model_dump(mode="json"))
    for link in corpus.amendments:
        for work in (link.source_id, link.target_source_id):
            out.setdefault(work, []).append(link.model_dump(mode="json"))
    return {
        work: json.dumps(sorted(rows, key=lambda r: r["id"]), sort_keys=True) for work, rows in out.items()
    }


def planned(collection, store, **given):
    previous = publish.PublicationLog(collection.engine).statuses()
    named = collection.approved_ids()
    listed = {d["id"]: d for d in collection.documents() if d["id"] in named}
    reading = publish.read_country(collection, collection, collection, "rw", set(listed), previous)
    links = store.load().amendments

    def linked(works):
        return {
            w
            for a in links
            for w in (a.source_id, a.target_source_id)
            if {a.source_id, a.target_source_id} & works
        }

    return plan(reading, previous, linked=linked, **given)


def changed_by_a_full_run(collection, store) -> set[str]:
    before = by_work(store)
    collection.run(store)
    after = by_work(store)
    return {w for w in before.keys() | after.keys() if before.get(w) != after.get(w)}


def sound(collection, store, **given):
    found = planned(collection, store, **given)
    changed = changed_by_a_full_run(collection, store)
    assert found.full or changed <= found.works, (changed - found.works, found.reasons)
    return found, changed


def test_a_run_with_nothing_new_plans_nothing(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    found, changed = sound(collection, store)
    assert changed == set() and found.works == set() and not found.full, found.reasons


@pytest.mark.parametrize(
    "change",
    ["new_text", "new_record", "revoked", "waiting_edit", "annex", "merge", "left"],
)
def test_each_change_is_planned_and_only_its_own_work(both_decisions, store, tmp_path, change):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.add("rw-annex", "rw-law-2", words="An annex.", raw="8" * 64, role="annex")
    collection.run(store)
    expected = {
        "new_text": {"rw-law-3"}, "new_record": {"rw-law-new"}, "revoked": {"rw-law-4"},
        "waiting_edit": {"rw-law-5"}, "annex": {"rw-law-2"}, "merge": {"rw-law-6", "rw-law-1"},
        "left": {"rw-law-7"},
    }[change]  # fmt: skip
    if change == "new_text":
        collection.approve("rw-doc-3", "The Fund shall lend money.")
    elif change == "new_record":
        collection.add("rw-doc-new", "rw-law-new", words="A new law.", raw="9" * 64)
    elif change == "revoked":
        sha = collection.docs["rw-doc-4"]["bound"].text_sha256
        collection.docs["rw-doc-4"]["decision"] = "revoked"
        decided(collection, "rw-doc-4", ("approved", sha, 0), ("revoked", sha, 1))
    elif change == "waiting_edit":
        edit(collection, "rw-doc-5", "The Fund may lend.")
    elif change == "annex":
        collection.approve("rw-annex", "An annex, corrected.")
    elif change == "merge":
        del collection.docs["rw-doc-6"]
        collection.docs["rw-doc-1"]["merged_ids"] = ["rw-doc-6"]
    elif change == "left":
        del collection.docs["rw-doc-7"]
    found, changed = sound(collection, store)
    assert not found.full, found.reasons
    assert found.works == expected, found.reasons
    assert changed <= expected
    if change != "waiting_edit":  # an edit that waits leaves what is public as it was
        assert changed, "the scenario changed nothing: soundness was not exercised"


def test_a_link_brings_the_work_at_its_other_end_into_the_plan(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    corpus = store.load()
    corpus.amendments.append(Amendment(id="amendment-1-2", source_id="rw-law-1", target_source_id="rw-law-2",
                                       kind="amends", effective_date="2024-01-01",
                                       evidence_url="https://example.org/a", verified=True))  # fmt: skip
    store.save(corpus)
    collection.approve("rw-doc-1", "The Fund shall lend more.")
    found, _ = sound(collection, store)
    assert found.works == {"rw-law-1", "rw-law-2"}, found.reasons


def test_rights_that_expire_hold_and_merged_identities_are_planned(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    corpus = store.load()
    expired = next(r for r in corpus.rights if r.source_id == "rw-law-0")
    expired.reviewed_at = datetime.now(UTC) - timedelta(days=400)
    expired.expires_at = datetime.now(UTC) - timedelta(days=1)
    store.save(corpus)
    found, _ = sound(collection, store, expiring={"rw-law-0"}, held={"rw-law-3"}, merged={"rw-law-4"})
    assert found.works == {"rw-law-0", "rw-law-3", "rw-law-4"}, found.reasons


def test_unsure_means_full(both_decisions, store, tmp_path):  # noqa: F811
    collection = catalogue(tmp_path)
    collection.run(store)
    assert planned(collection, store, rules_changed=True).full
    statuses = publish.PublicationLog(collection.engine)
    rows = statuses.statuses()
    rows["rw-doc-0"] = {
        **rows["rw-doc-0"],
        "publication_evidence": None,
    }  # published before evidence was kept
    previous = rows
    named = collection.approved_ids()
    listed = {d["id"]: d for d in collection.documents() if d["id"] in named}
    reading = publish.read_country(collection, collection, collection, "rw", set(listed), previous)
    assert plan(reading, previous).full


@pytest.mark.parametrize("seed", range(25))
def test_random_histories_every_change_a_full_run_makes_is_planned(both_decisions, store, tmp_path, seed):  # noqa: F811
    import random

    rng = random.Random(seed)
    collection = catalogue(tmp_path)
    collection.run(store)
    added = 0
    for step in range(6):
        for _ in range(rng.choice([0, 1, 1, 2])):
            docs = sorted(collection.docs)
            doc = rng.choice(docs)
            kind = rng.choice(["text", "revoke", "approve_again", "edit", "add", "remove"])
            if kind == "text":
                collection.approve(doc, f"Words {seed}.{step}.{rng.random():.6f}")
            elif kind == "revoke" and collection.docs[doc]["decision"] == "approved":
                sha = collection.docs[doc]["bound"].text_sha256
                collection.docs[doc]["decision"] = "revoked"
                decided(collection, doc, ("approved", sha, 0), ("revoked", sha, 1))
            elif kind == "approve_again" and collection.docs[doc]["decision"] == "revoked":
                collection.approve(doc, f"Approved again {seed}.{step}.")
            elif kind == "edit":
                edit(collection, doc)
            elif kind == "add":
                added += 1
                collection.add(
                    f"rw-doc-x{added}", f"rw-law-x{added}", words=f"New {seed} {added}.", raw="9" * 64
                )
            elif kind == "remove" and len(docs) > 2:
                del collection.docs[doc]
        sound(collection, store)
