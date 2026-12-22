"""S2 M7 step 6b (C6.2, C6.4): the paging probe on a small world. The indexed fixture gives the queue's own
order page by page; a walk while the queue changes finds offset paging's skips and repeats; a keyset walk
that restarts when a task crosses its cursor reads every task once."""

import c6_2_paging as probe


def test_the_indexed_fixture_pages_give_the_queues_complete_order(monkeypatch):
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    report = probe.cost(300, None, repeats=2, sizes=(50,))
    assert report["baseline_order_is_full_order"] and report["indexed_pages_joined_equal_full_order"]
    assert report["ties_in_baseline_key"] == 0
    assert set(report["claim_next_status"]) == {"200"}


def test_a_walk_while_the_queue_changes(monkeypatch):
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "")
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "off")
    report = probe.walk(300, None, limit=20, every=1)
    offset = report["baseline-offset"]
    assert offset["skipped"] + offset["duplicated"] > 0  # the probe sees offset paging's traversal errors
    checked = report["indexed-keyset-checked"]
    assert checked["skipped"] == checked["duplicated"] == 0 or not checked["finished"]
    report = probe.walk(300, None, limit=20, every=5)
    checked = report["indexed-keyset-checked"]
    assert checked["finished"] and checked["skipped"] == checked["duplicated"] == 0
