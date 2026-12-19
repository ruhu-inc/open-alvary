from dataclasses import replace

import pytest

from demo.quality.continuity import Closed, Ledger, Restore
from demo.quality.publication import Reading, comparison, publish, visible

A = Reading("first", "A", "en", "main", "one", 1)
B = Reading("best", "B", "en", "main", "two", 2, parents=("A",))
FR = Reading("translation", "F", "fr", "main", "trois", 1)
ANNEX = Reading("extra", "C", "en", "annex", "schedule", 1)


@pytest.fixture
def log(tmp_path):
    ledger = Ledger(tmp_path / "shadow.db", create=True)
    ledger.append("start", "open")
    return ledger


def send(log, op, *rows, **kw):
    return publish(log, "work", op, log.snapshot().head, rows, **kw)


def default(log):
    return visible(log.snapshot(), "work").get("default", {}).get("en/main")


def test_component_signatures_and_loss_of_support(log):
    send(log, "first", A, FR, ANNEX)
    send(log, "second", A, B, FR, ANNEX)
    assert default(log) == "B"
    send(log, "mapping", replace(A, pages="new"), B, FR, ANNEX)
    send(log, "lapse", replace(A, state="waiting"), replace(B, state="waiting"), FR, ANNEX)
    send(log, "partial", A, replace(B, state="waiting"), FR, ANNEX)
    assert default(log) == "B" and len(log.snapshot().events) == 4
    send(log, "remove", A, replace(B, state="revoked"), FR, ANNEX)
    assert default(log) == "A"
    send(log, "fault", replace(A, state="unsafe"), FR, ANNEX)
    assert visible(log.snapshot(), "work")["default"] == {"fr/main": "F", "en/annex": "C"}
    send(log, "again", A, B, FR, ANNEX)
    assert default(log) == "B" and log.snapshot().revisions["publish:B"] == 2
    send(log, "duplicate", A, B, replace(B, document="second-support"), FR, ANNEX)
    send(log, "independent", A, replace(B, state="revoked"), replace(B, document="second-support"), FR, ANNEX)
    assert default(log) == "B" and log.snapshot().revisions["withdraw:B"] == 1


def test_verification_retries_reversal_and_replay(log):
    send(log, "first", A)
    send(log, "failed", replace(A, verified=False, version="B"))
    assert default(log) == "A"
    stale = log.snapshot().head
    send(log, "second", A, B)
    with pytest.raises(Closed):
        publish(log, "work", "stale", stale, [A, B], choice=("en/main", "A"))
    head = log.snapshot().head

    def prefer():
        return publish(log, "work", "prefer", head, [B, A], choice=("en/main", "A"))

    receipt = prefer()
    send(log, "routine", A, B)
    assert prefer() == receipt and default(log) == "A"
    assert len(log.snapshot().events) == 2
    with pytest.raises(Closed):
        send(log, "prefer", A, B, choice=("en/main", "B"))
    with pytest.raises(Closed):
        send(log, "missing", B)
    with pytest.raises(Closed):
        send(log, "wrong", A, replace(B, binding="other"))
    with pytest.raises(Closed):
        send(log, "incomplete", A, B, complete=False)
    assert comparison(log.snapshot(), "work", "best", {"A", "B"}) == ("A", "B")
    assert comparison(log.snapshot(), "work", "best", {"B"}) is None
    send(log, "multiple", A, replace(B, parents=("A", "F")))
    assert comparison(log.snapshot(), "work", "best", {"A", "B", "F"}) is None
    log.deny("deny", "publication", "work", "deny")
    with pytest.raises(Closed):
        prefer()
    assert not visible(log.snapshot(), "work")


def test_repeated_metadata_coverage_and_restore(log):
    for i, label in enumerate("XYXY"):
        send(log, str(i), A, details=label)
    events = log.snapshot().events
    assert len(events) == 4 and [e["revision"] for e in events[1:]] == [1, 2, 3]
    for i, active in enumerate([False, True, False]):
        send(log, "op" + str(i), A, record=active)
    p = log.snapshot()
    coverage = [e for e in p.events if e["key"].startswith("coverage:")]
    assert [e["revision"] for e in coverage] == [1, 1, 1]
    assert len({e["event_id"] for e in coverage}) == 3
    log.append("end", "close_epoch", epoch="start")
    restored = Restore(log, log.snapshot().head)
    restored.reconcile({})
    assert not restored.verified
