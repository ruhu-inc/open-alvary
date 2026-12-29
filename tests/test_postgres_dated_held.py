"""M9b, stage 6: what the workbench approved reaches the catalogue. The workbench names a provision by
its work, language, text hash, locator, span hash and publication day; ``operations.dated_held`` finds
the one public version and anchor with those bytes and stages the reviews, mappings and coverage
statements. The six AT11 cells answered from rows staged this way agree with the key prepared apart from
them; a provision the catalogue does not hold with those bytes is refused, named, and nothing is staged."""

import json
from dataclasses import asdict

import pytest
from test_dated_reading import URL
from test_dated_reading import editions as editions  # noqa: F401
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_s4_m9b_stored import answers, rid, rows
from test_postgres_s4_m9b_stored import store as store  # noqa: F401

from operations import dated_held
from operations.dated_reviews import Refused, activate, stored

pytestmark = pytest.mark.postgres
MAPPING = "cmp_00000000-0000-4000-8000-000000000001"
COVERAGE = "cov_00000000-0000-4000-8000-000000000001"
PEOPLE = {
    "reviewed_by": "Test Reviewer", "approved_by": "Test Approver", "approver_role": "owner",
    "proposed_at": "2025-11-02T09:00:00+00:00", "approved_at": "2025-11-02T10:00:00+00:00",
}  # fmt: skip


def held_pin(pin):
    """A catalogue pin as the workbench holds it: no version and no anchor."""
    return {
        "document": pin.work, "work": pin.work, "language": pin.language, "locator": pin.locator,
        "label": pin.locator, "content_hash": pin.content_hash, "span_hash": pin.span_hash,
        "published": pin.published.isoformat(),
    }  # fmt: skip


def held(reviews):
    """The fixture's reviews as the workbench exports them, with the one mapping and a coverage statement."""
    out = {"mappings": [], "reviews": [], "coverage": []}
    work = reviews[0].selected.work
    for n, review in enumerate(reviews, 1):
        component = "permit-term" if review.selected.work == work else "amendment-s1"
        entry = {
            "id": rid(n), "revision": 1, "review_state": "approved", "component": component,
            "reference": review.reference, "starts_on": review.start.isoformat(),
            "end_state": "known" if review.until else "open", "reviewed_through": review.reviewed_through.isoformat(),
            "authority": "translation" if review.kind == "translation" else "authoritative",
            "programme": "ng-acts", "review_due": "2099-01-01", "kind": review.kind, "result": review.result,
            "reviewer_role": "legal editor", "selected": held_pin(review.selected),
            "requires": [held_pin(p) for p in review.requires], **PEOPLE,
        }  # fmt: skip
        if review.until:
            entry["ends_on"] = review.until.isoformat()
        for name in ("fallback", "translation", "previous"):
            if getattr(review, name):
                entry[name] = held_pin(getattr(review, name))
        if review.absent_change:
            entry["absent_change"] = {"amendment": held_pin(review.absent_change[0]),
                                      "effective": review.absent_change[1].isoformat()}  # fmt: skip
        if review.previous:
            entry["mapping"] = MAPPING
            out["mappings"].append({
                "id": MAPPING, "revision": 1, "review_state": "approved", "component": component,
                "language": review.selected.language, "from_pin": entry["previous"],
                "to_pin": entry["selected"], **PEOPLE,
            })  # fmt: skip
        out["reviews"].append(entry)
    out["coverage"].append({
        "id": COVERAGE, "revision": 1, "review_state": "approved", "work": work, "programme": "ng-acts",
        "cutoff": "2025-11-01", "review_due": "2099-01-01", "inventory": [],
        "evidence": {"document": "ng-renumbering", "work": "ng-renumbering"}, **PEOPLE,
    })  # fmt: skip
    return out


def test_the_six_cells_from_what_the_workbench_approved_agree_with_the_key(
    store, editions, tmp_path, capsys, monkeypatch
):
    client, reviews = editions
    key = answers(client())
    body = held(reviews)
    report = dated_held.stage_held(store.engine, body)
    assert report == {"mappings_added": 1, "reviews_added": 7, "unchanged": 0, "coverage_added": 1,
                      "coverage_unchanged": 0}  # fmt: skip
    # Each provision was found: the version and anchor staged are the ones the fixture published.
    staged = {r["review_id"]: r for r in rows(store)}
    for n, review in enumerate(reviews, 1):
        found = staged[rid(n)]["decision"]["selected"]
        assert (found["version"], found["anchor"]) == (review.selected.version, review.selected.anchor)
        assert found == asdict(review.selected) | {"published": review.selected.published.isoformat()}
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 404
    ids = [r["id"] for r in body["reviews"]]
    assert activate(store.engine, ids, by="Test Approver")["activated"] == 7
    assert answers(client(stored(store.engine))) == key
    # The same export again changes nothing, from the command line too.
    path = tmp_path / "dated.held.json"
    path.write_text(json.dumps(body))
    monkeypatch.setattr("api.store.engine_for", lambda *a, **k: store.engine)
    assert dated_held.main(["stage", str(path)]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again == {"mappings_added": 0, "reviews_added": 0, "unchanged": 8, "coverage_added": 0,
                     "coverage_unchanged": 1}  # fmt: skip


def test_a_provision_the_catalogue_does_not_hold_with_those_bytes_is_refused_and_nothing_is_staged(
    store, editions
):
    _, reviews = editions
    for change, why in (
        ({"span_hash": "0" * 64}, "holds no public provision with those bytes"),
        ({"content_hash": "0" * 64}, "holds no public provision with those bytes"),
        ({"locator": "sec_99"}, "holds no public provision with those bytes"),
        ({"work": "ng-no-such-work"}, "holds no public provision with those bytes"),
        ({"language": "rw"}, "holds no public provision with those bytes"),
    ):
        body = held(reviews)
        body["reviews"][0]["selected"] |= change
        with pytest.raises(Refused, match=why) as refused:
            dated_held.stage_held(store.engine, body)
        assert body["reviews"][0]["selected"]["label"] in str(refused.value)
        assert rows(store) == [] and rows(store, "component_mapping") == []
    body = held(reviews)
    [joined] = [r for r in body["reviews"] if r.get("previous")]
    joined["mapping"] = "cmp_00000000-0000-4000-8000-000000000009"
    with pytest.raises(Refused, match="not among the approved ones"):
        dated_held.stage_held(store.engine, body)


def test_a_review_that_starts_too_early_is_held_back_and_the_others_are_staged(store, editions):
    """KT-AP-05: one approved before the rule kept every sound review of the export out."""
    _, reviews = editions
    body = held(reviews)
    body["reviews"][0]["starts_on"] = "2024-12-01"
    body["reviews"].append(body["reviews"][0] | {"revision": 2, "review_state": "withdrawn"})
    report = dated_held.stage_held(store.engine, body)
    assert report["reviews_added"] == 6
    [why] = report["held_back"]
    assert body["reviews"][0]["id"] in why and "before a text it rests on was published" in why


def test_a_withdrawal_in_the_workbench_is_the_reviews_next_revision_and_takes_it_out_of_use(store, editions):
    client, reviews = editions
    body = held(reviews)
    dated_held.stage_held(store.engine, body)
    ids = [r["id"] for r in body["reviews"]]
    activate(store.engine, ids, by="Test Approver")
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 200
    body["reviews"].append(body["reviews"][0] | {"revision": 2, "review_state": "withdrawn"})
    # A mapping withdrawn in the workbench keeps its place: the catalogue's mappings are never edited. No
    # approved review is left standing on one: the export is refused until it is withdrawn too.
    body["mappings"].append(body["mappings"][0] | {"revision": 2, "review_state": "withdrawn"})
    mapped = next(r for r in body["reviews"] if r.get("mapping") == MAPPING)
    with pytest.raises(Refused, match="which was withdrawn: withdraw it too"):
        dated_held.stage_held(store.engine, body)
    assert len(rows(store)) == 7
    body["reviews"].append(mapped | {"revision": 2, "review_state": "withdrawn"})
    report = dated_held.stage_held(store.engine, body)
    assert (report["reviews_added"], report["mappings_added"], report["unchanged"]) == (2, 0, 8)
    assert activate(store.engine, [rid(1)], by="Test Approver")["deactivated"] == 1
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 404
