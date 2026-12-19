from dataclasses import replace

import pytest

from demo.quality.continuity import Closed, Ledger
from demo.quality.corrections import HASH, RAW, Editor, Grant, preview
from demo.quality.publication import Reading, publish, visible


@pytest.fixture
def staff(tmp_path):
    editor = Grant("e", "pilot", "editor", frozenset({2, 8, 9}), 100000)
    grants = {"e": editor, "a": replace(editor, actor="a", role="approver")}
    now = [0]
    return Editor(tmp_path / "reviews.db", grants.get, lambda: now[0]), grants, now


def test_exact_split_only():
    assert len(RAW) == 134 and HASH == "1b4b25067f88950ad1b591e9b61ea71f3610cf09b92153ef8ded521239f9489c"
    assert RAW[41:68] == b"3. A permit lasts one year."
    assert RAW[69:97] == b"5. Fees are payable in June."
    assert RAW[101:133] == b"3. This Act commences on 1 July."
    for offset in (0, 39, 41, 69, 100, 102, 134):
        with pytest.raises(Closed):
            preview(RAW, offset)
    for kwargs in ({"language": "fr"}, {"layout": "table"}, {"layout": "columns"}):
        with pytest.raises(Closed):
            preview(RAW, 101, **kwargs)


def test_claim_coverage_replay_and_competing_edits(staff):
    service, grants, now = staff
    grant = grants["e"]

    def issue():
        return service.compare("e", "save", expected=0, offset=101)

    for wrong in (
        dict(role="audit"),
        dict(role="status"),
        dict(work="another"),
        dict(pages={8, 9}),
        dict(expires=0),
    ):
        grants["e"] = replace(grant, **wrong)
        with pytest.raises(Closed, match="Unavailable"):
            issue()
    grants["e"] = grant
    first, race = issue(), issue()
    receipt, _ = service.execute("e", "save", *first)
    with pytest.raises(Closed, match="Refresh"):
        service.execute("e", "save", *race)
    again, state = service.execute("e", "save", *first)
    assert receipt == again and state["revision"] == 1
    with pytest.raises(Closed):
        service.execute("e", "save", first[0], {})
    grants["e"] = replace(grant, role="approver")
    with pytest.raises(Closed):
        service.compare("e", "sign", expected=1)
    with pytest.raises(Closed):
        service.execute("e", "save", *first)
    grants["e"] = grant
    sign = service.compare("a", "sign", expected=1)
    service.rules = "changed"
    with pytest.raises(Closed):
        service.execute("a", "sign", *sign)
    now[0] = 86400
    with pytest.raises(Closed):
        service.execute("e", "save", *first)


def test_review_to_publisher_and_historical_signature(staff, tmp_path):
    service, grants, now = staff
    log = Ledger(tmp_path / "p.db", create=True)
    log.append("start", "open")
    a = Reading("en", "orig", "en", "main", HASH, 1)
    publish(log, "pilot", "baseline", log.snapshot().head, [a])
    for n in range(6):
        cmd = service.compare("e", "save", expected=n, offset=101)
        service.execute("e", "save", *cmd)
    service = Editor(service.path, grants.get, service.clock)
    state = service.inspect("e", "save")
    assert state["signed"] == 0
    publish(
        log,
        "pilot",
        "scheduled",
        log.snapshot().head,
        [replace(a, version="corrected", state=state["status"])],
    )
    assert visible(log.snapshot(), "pilot")["default"] == {"en/main": "orig"}
    assert len(log.snapshot().events) == 1
    split = state["snapshot"]
    assert split["ranges"] == [[0, 101], [101, 133]]
    assert b"".join(RAW[start:end] for start, end in [*split["ranges"], split["profile"]]) == RAW
    sign = service.compare("a", "sign", expected=6)
    receipt, signed = service.execute("a", "sign", *sign)
    assert signed["signed"] == 7
    for op in ("replacement", "repeat"):
        publish(log, "pilot", op, log.snapshot().head, [replace(a, version="corrected")])
    assert log.snapshot().revisions["publish:corrected"] == 1
    revoke = service.compare("a", "revoke", reason="Unsafe", expected=7)
    service.execute("a", "revoke", *revoke)
    earlier, current = service.execute("a", "sign", *sign)
    assert earlier == receipt and current["status"] == "revoked" and current["revision"] == 8
    service.status_available = False
    assert service.execute("a", "sign", *sign) == (receipt, None)
    del grants["a"]
    with pytest.raises(Closed):
        service.execute("a", "sign", *sign)
