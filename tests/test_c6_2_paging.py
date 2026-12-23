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
