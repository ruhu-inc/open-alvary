"""S2 M7 step 6b (C6.2, C6.4): the paging probe on a small world. The indexed fixture gives the queue's own
order page by page; every walk mode meets the same workload and moves; offset paging read on the route and
on the fixture misses and repeats the same obligations; a keyset walk that restarts when an obligation
crosses its cursor reads each once, or says it did not finish."""

import c6_2_paging as probe


def test_the_indexed_fixture_pages_give_the_queues_complete_order(monkeypatch):
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    report = probe.cost(300, None, repeats=2, sizes=(50,))
    assert report["baseline_order_is_full_order"] and report["indexed_pages_joined_equal_full_order"]
    assert set(report["claim_next_status"]) == {"200"}
    assert report["claim_next_ms"]["n"] >= 19 and report["release_ms"]["n"] >= 1


def test_every_walk_mode_meets_the_same_workload_and_offsets_agree(monkeypatch):
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    report = probe.walk(300, limit=20, every=1)
    route, fixture = report["baseline-offset"], report["indexed-offset"]
    assert route["stable_obligations"] == fixture["stable_obligations"]
    assert (route["skipped"], route["duplicated"]) == (fixture["skipped"], fixture["duplicated"])
    assert route["skipped"] + route["duplicated"] > 0  # the probe sees offset paging's traversal errors
    checked = report["indexed-keyset-checked"]
    assert not checked["finished"] or checked["skipped"] == checked["duplicated"] == 0


def test_at_the_c5_mix_a_short_keyset_walk_restarting_on_crossing_finishes_reading_each_once(monkeypatch):
    """AG-M7S6BF R3: a walk that restarts on every page never finishes; one that restarts only on a
    crossing does, at this depth and rate."""
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    checked = probe.walk(300, limit=20, every=5)["indexed-keyset-checked"]
    assert checked["finished"] and checked["skipped"] == checked["duplicated"] == 0
    assert checked["restarts"] < checked["page_reads"] // 2


def test_a_checked_page_leaves_the_queue_and_a_held_claim_shows_on_its_task(tmp_path, monkeypatch):
    """AG-M7S6BF R1, R2: the probe's saves carry the page's own reading hash, so they change the queue as a
    reviewer's would; a claim held across a page read is visible on it."""
    # probe.world sets both in os.environ itself: named here so that they are put back after the test.
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "warn")
    store, browser, listed, fresh = probe.world(tmp_path, 300)
    three = next(listed[n]["id"] for n in fresh if listed[n]["page_count"] == 3)
    one = next(listed[n]["id"] for n in fresh if listed[n]["page_count"] == 1)

    def pages(document):
        return [tuple(t.get("pages") or ()) for t in probe.whole(browser) if t["id"] == document]

    probe.start(store, three)
    probe.start(store, one)
    assert pages(three) == [(2, 3)] and pages(one) == []
    held = browser.post("/api/queue/claim-next", json={"task": "review", "label": "c62-held"}).json()
    assert any(
        t.get("claim")
        for t in probe.whole(browser)
        if t["id"] in {held["work_id"], *[d["id"] for d in held["documents"]]}
    )


def test_two_steps_open_on_one_work_are_two_obligations():
    """AG-M7S6BF R3: an instruction waiting for its review and another for its second review on one work."""
    task = {"id": "rw-doc-000001", "kind": "instructions", "priority": "proposal", "step": "review"}
    works = {"rw-doc-000001": "rw-work-000000"}
    first = probe.obligations(task, works)
    second = probe.obligations({**task, "step": "second_review"}, works)
    assert first != second and first[0][1] == second[0][1] == "rw-work-000000"
