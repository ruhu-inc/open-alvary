"""Q11 and P6 local controls. Only disposable files, no provider effects."""

from concurrent.futures import ThreadPoolExecutor
from shutil import copyfile

import pytest

from demo.quality.continuity import Closed, Ledger, Restore, digest

PIN = {"start": 101, "end": 133, "source": "demo", "bytes": "3. This Act commences on 1 July."}


@pytest.fixture
def log(tmp_path):
    log = Ledger(tmp_path / "independent.db", create=True)
    log.append("epoch", "open")
    return log


def issue(log, op, key="publish:V"):
    log.reserve(op, "work", key, "V", PIN)
    return log.append("commit-" + op, "commit", request=op)


@pytest.mark.parametrize("committed", [False, True])
def test_restore_lost_return(log, tmp_path, committed):
    issue(log, "first")
    issue(log, "down", "withdraw:V")
    copyfile(log.path, tmp_path / "old.db")
    log.reserve("return", "work", "publish:V", "V", PIN)
    if committed:
        receipt = log.append("confirmed", "commit", request="return")
    else:
        log.append("cancelled", "abort", request="return")
    log = Ledger(log.path)
    if committed:
        assert log.append("confirmed", "commit", request="return") == receipt
    else:
        assert log.snapshot().revisions["publish:V"] == 1
        issue(log, "fresh")
    issue(log, "again", "withdraw:V")
    issue(log, "third")
    log.append("end", "close_epoch", epoch="epoch")
    witness = log.snapshot().head
    with pytest.raises(Closed):
        Restore(Ledger(tmp_path / "old.db"), witness).reconcile({"V": PIN})
    r = Restore(log, witness)
    with pytest.raises(Closed):
        r.reconcile({"V": PIN | {"start": 0}})
    p = r.reconcile({"V": PIN})
    returns = [e for e in p.events if e["key"] == "publish:V"]
    assert [e["revision"] for e in returns] == [1, 2, 3]
    assert len({e["event_id"] for e in returns}) == 3
    assert returns[1]["event_id"] == ("confirmed" if committed else "commit-fresh")
    assert not r.can_read("V", PIN)
    r.open_restricted(operator="responder", observer="observer", checked={"V": digest(PIN)})
    assert r.can_read("V", PIN) and not r.can_read("V", PIN | {"end": 134})
    log.deny("deny", "publication", "work", "revoke")
    assert not r.can_read("V", PIN)
    r2 = Restore(log, log.snapshot().head)
    r2.reconcile({"V": PIN})
    assert r2.feed != r.feed and r2.verified == {}


def test_refuse_both_openings_reset_and_purge(log):
    for domain, action in (("account", "erase"), ("subscription", "opt_out"), ("publication", "deny")):
        log.deny(action, domain, "old", action)
    p = log.snapshot()
    assert p.floors == {"account": 2, "publication": 1}
    assert ("account", digest("old")) in p.erased
    log.reserve("orphan", "other", "publish:V", "V", PIN)
    with pytest.raises(Closed):
        log.reserve("reuse", "other", "publish:V", "V", {})
    r = Restore(log, log.snapshot().head)
    args = dict(operator="other", observer="observer", checked={})
    with pytest.raises(Closed):
        r.open_restricted(**args)
    with pytest.raises(Closed):
        r.reconcile({})
    with pytest.raises(Closed):
        r.open_restricted(**args)
    r.reconcile({}, reset=True)
    with pytest.raises(Closed):
        r.open_restricted(operator="same", observer="same", checked={})
    r.open_restricted(**args)
    assert r.branch == "reset" and not r.can_read("V", PIN)


@pytest.mark.parametrize("effect", ["delivery", "payment", "quota"])
def test_no_duplicate_or_unresolved_dispatch(log, effect):
    def reserve(_):
        return log.append("ref", "intent", subject=digest("old"), effect=effect)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(reserve, range(10)))) == 1
    log.append("end", "close_epoch", epoch="epoch")
    with pytest.raises(Closed):
        Restore(log, log.snapshot().head).reconcile({})
    log.deny("stop", "subscription", "old", "opt_out")
    log.append("known", "settle", request="ref", result="accepted")
    with pytest.raises(Closed):
        log.append("other", "intent", subject=digest("old"), effect=effect)
    with pytest.raises(Closed):
        log.append("known", "settle", request="ref", result="rejected")
    assert Restore(log, log.snapshot().head).reconcile({}).effects == {"ref": "accepted"}
