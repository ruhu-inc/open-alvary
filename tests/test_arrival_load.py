"""C5.1 and C5-T1 (the fixed-arrival load profile and its gate), and API-T11 (a failing operation found under
mixed load). The runs here are on a clock that jumps to the next event and against made-up answers: they test
the harness, and say nothing about how fast the service is. No load run is made (QD12)."""

import asyncio
import json
import selectors

import c6_2_paging
import httpx
import pytest
from test_dated_reading import editions as editions  # noqa: F401

from scripts import arrival_load as load
from scripts.arrival_load import OPERATIONS, Answer, Ledger, Went


class Jumping(selectors.DefaultSelector):
    """Waits for nothing: the clock moves to the next thing due."""

    now = 0.0

    def select(self, timeout=None):
        ready = super().select(0)
        if not ready and timeout:
            self.now += timeout
        return ready


def jump(work):
    clock = Jumping()
    loop = asyncio.SelectorEventLoop(clock)
    loop.time = lambda: clock.now
    try:
        return loop.run_until_complete(work)
    finally:
        loop.close()


def service(trouble=None, seconds=0.2, waited=0.1):
    """Six operations that answer in ``seconds``, except as ``trouble(op, now)`` says: more seconds, or how it
    went wrong."""

    def one(op):
        async def do(index):
            at = asyncio.get_running_loop().time()
            what = trouble(op, at, index) if trouble else None
            if isinstance(what, Went):
                await asyncio.sleep(seconds)
                raise what
            await asyncio.sleep(seconds + (what or 0))
            return Answer("req_" + f"{index:08d}", waited)

        return do

    return {op: one(op) for op in OPERATIONS}


def good() -> Ledger:
    return Ledger(assigned=30, released=30, denials_tried=3)


def normal(trouble=None, tier="base", minutes=3, ledger=None, **values):
    slots = load.schedule(tier, 7, minutes)
    log = jump(load.run_arrivals(slots, service(trouble, **values)))
    return log, load.judge(log, slots, ledger or good(), tier)


def test_the_schedule_is_frozen_even_and_the_same_for_one_seed():
    slots = load.schedule("base", 7)
    assert slots == load.schedule("base", 7) and slots != load.schedule("base", 8)
    for op, operation in OPERATIONS.items():
        mine = [s for s in slots if s.op == op]
        assert len(mine) == 30 * operation.base
        for s in mine:
            step = 60 / operation.base
            assert abs(s.jitter) <= 0.2 and s.at == pytest.approx(
                s.minute * 60 + (s.index + 0.5 + s.jitter) * step
            )
    # Twelve saves a minute stand in twelve five-second places.
    saves = [s for s in slots if s.op == "save" and s.minute == 4]
    assert [int((s.at - 240) // 5) for s in saves] == list(range(12))
    # An overload's fractions alternate their floor and ceiling: 75 claims at 150% are 112, then 113.
    heavy = load.schedule("larger", 7, 6, overload=5)
    claims = [sum(s.op == "claim" and s.minute == m for s in heavy) for m in range(6)]
    assert claims == [112, 113, 112, 113, 112, 75]


def test_a_schedule_that_was_edited_or_crowds_its_saves_is_refused():
    plan = json.loads(json.dumps(load.frozen("base", 7, 2)))
    assert load.thawed(plan) == load.schedule("base", 7, 2)
    crowded = json.loads(json.dumps(plan))
    for slot in crowded["slots"]:
        if slot["op"] == "save":
            slot["at"] = slot["minute"] * 60 + slot["index"]  # all twelve in the first twelve seconds
    with pytest.raises(ValueError, match="edited"):
        load.thawed(crowded)


def test_a_healthy_run_passes_and_what_was_not_measured_does_not():
    log, verdict = normal()
    assert verdict.word == "passed", verdict
    row = next(r for r in load.counted(log) if (r["op"], r["minute"]) == ("search", 1))
    assert (row["scheduled"], row["attempted"], row["admitted"], row["completed"], row["timely"]) == (
        300,
    ) * 5
    assert row["p99"] == pytest.approx(0.2, abs=0.01) and not load.diagnose(log, "site-v1")
    assert normal(waited=None)[1].word == "unproven"  # the service did not tell its own queue
    assert normal(ledger=Ledger())[1].word == "unproven"  # no denial was tried
    assert normal(waited=1.5)[1].word == "failed"


def test_a_ten_second_stall_and_one_failed_save_are_both_found_and_no_later_slot_moves():
    def stall(op, at, index):  # everything that arrives in ten seconds of each minute waits for their end
        into = at % 60
        return 30 - into if 20 <= into < 30 else 0

    log, verdict = normal(stall)
    assert verdict.word == "failed"
    assert {line.split(",")[0] for line in verdict.failed} >= set(OPERATIONS) - {"claim"}
    assert all(a.started == pytest.approx(a.scheduled) for a in log)
    # The delay is counted from the scheduled arrival, for the first to come in the stall as for the last.
    worst = max(a.seconds for a in log if a.op == "search")
    assert 9 < worst < 10.5

    def once(op, at, index):
        return Went("failed", "http_5xx") if op == "save" and 60 < at < 65 else None

    log, verdict = normal(once, minutes=30)
    assert sum(a.outcome == "failed" for a in log) == 1
    assert verdict.failed == ["save, minute 2: 11 of 12 right within 3 s, 12 needed"]


def test_the_harness_falling_short_is_no_result():
    slots = load.schedule("base", 7, 2)
    log = jump(
        load.run_arrivals(
            slots, service(lambda op, at, i: load.Shortage() if op == "claim" and i == 3 else None)
        )
    )
    assert load.judge(log, slots, good(), "base").word == "invalid"
    log = jump(load.run_arrivals(slots[:-1], service()))
    assert "1 of 1224 scheduled" in load.judge(log, slots, good(), "base").invalid[0]
    log = jump(load.run_arrivals(slots, service()))
    log[5].started += 1
    assert "sent more than" in load.judge(log, slots, good(), "base").invalid[0]


@pytest.mark.parametrize("name", ["double_assigned", "lost_saves", "duplicate_saves", "denials_broken"])
def test_what_does_not_reconcile_fails_whatever_the_latency(name):
    ledger = good()
    setattr(ledger, name, 1)
    assert normal(ledger=ledger)[1].word == "failed"
    stranded = Ledger(assigned=30, released=29, denials_tried=1)
    assert "30 works were assigned and 29 released" in normal(ledger=stranded)[1].failed


def test_an_overload_is_refused_in_time_and_ends():
    slots = load.schedule("base", 7, 10, overload=5)

    def refused(op, at, index):
        return Went("refused", "at_capacity") if at < 310 and index % 3 == 0 else None

    def verdict(trouble):
        return load.judge_overload(jump(load.run_arrivals(slots, service(trouble))), slots, good(), 5)

    assert verdict(refused).word == "passed"
    broken = verdict(lambda op, at, i: Went("failed", "http_5xx") if op == "save" and at < 60 else None)
    assert broken.failed == ["save: 18 arrivals failed or were never answered, instead of being refused"]
    lasting = verdict(lambda op, at, i: Went("refused", "at_capacity") if at < 430 and i % 3 == 0 else None)
    assert any("minute 8" in line for line in lasting.failed)  # more than two minutes after it ended
    assert load.judge_overload([], [], good(), 5).word == "unproven"


def test_one_failing_operation_is_found_among_healthy_reads_and_told_without_what_was_asked():
    """API-T11: a dependency degraded and one costly operation slowed, while the simpler reads stay well."""
    secret = "the words a person searched"

    def trouble(op, at, index):
        if op == "search":  # an error told inside a successful answer
            return Went("failed", "error_in_answer", f"req_{index:08d}") if index % 2 else 0
        if op == "queue":
            return 5
        return None

    log, verdict = normal(trouble)
    assert verdict.word == "failed"
    found = {d["operation"]: d for d in load.diagnose(log, "site-v1")}
    assert set(found) == {"search", "queue"}  # each by itself: the healthy reads beside them hide nothing
    assert found["search"]["suspected"] == ["search index"]  # reads need the database too, and are well
    assert found["search"]["reasons"] == {"error_in_answer": 450} and found["search"]["class"] == "read"
    assert found["queue"]["suspected"] == ["queue"] and found["queue"]["outcomes"] == {"late": 180}
    assert found["queue"]["longest_seconds"] == pytest.approx(5.2, abs=0.01)
    assert found["search"]["requests"][0].startswith("req_")
    # A reason or an ID that is not of the fixed forms is not passed on.
    odd = Went("failed", secret, secret)
    told = json.dumps(load.diagnose(normal(lambda op, at, i: odd if op == "search" else None)[0], "site-v1"))
    assert secret not in told and '"other"' in told


def test_the_envelope_of_an_answer_is_read_not_only_its_status():
    def of(status, body=None, **headers):
        return httpx.Response(status, json=body, headers=headers | {"X-Request-ID": "req_00000001"})

    assert load.read_answer(of(200, {"results": []})) == {"results": []}
    for response, outcome, reason in (
        (of(200, {"error": {"code": "x"}}), "failed", "error_in_answer"),
        (of(200, {"isError": True}), "failed", "error_in_answer"),
        (of(200, {"partial": True}), "failed", "partial_answer"),
        (of(200, []), "failed", "wrong_answer"),
        (of(429, {}, **{"Retry-After": "1"}), "refused", "rate_limited"),
        (of(503, {}, **{"Retry-After": "1"}), "refused", "at_capacity"),
        (of(503, {}), "failed", "http_5xx"),  # with no word of when to come back, it is a failure
        (of(404, {}), "failed", "http_4xx"),
    ):
        with pytest.raises(Went) as went:
            load.read_answer(response)
        assert (went.value.outcome, went.value.reason, went.value.trace) == (outcome, reason, "req_00000001")


def test_people_read_before_they_act_and_one_who_is_never_answered_leaves():
    script = load.session(7, "reviewer-1", load.REVIEWER)
    assert (
        script == load.session(7, "reviewer-1", load.REVIEWER) != load.session(7, "reviewer-2", load.REVIEWER)
    )
    assert all(2 <= pause <= 8 for pause, _ in script) and sum(p for p, _ in script) >= 1800
    steps = [op for _, op in script[: len(script) // 8 * 8]]
    assert steps.count("open") == 5 * steps.count("save")
    steps = [op for _, op in load.session(7, "client-1", load.CLIENT)[:50]]
    assert steps.count("search") == 2 * steps.count("follow_up")

    def people(trouble=None):
        ops = service(trouble)
        found = jump(load.run_sessions("base", 7, ops | {"follow_up": ops["search"]}, 5))
        return found, load.judge_sessions(found, good(), "base")

    found, verdict = people()
    assert found["people"] == 70 and verdict.word == "passed", verdict
    found, verdict = people(lambda op, at, i: 60 if op == "read" and at > 290 else None)
    assert found["abandoned"] and "left without an answer" in verdict.failed[0]
    assert any(
        line.startswith("open: 95 in 100")
        for line in people(lambda op, at, i: 3 if op == "open" else 0)[1].failed
    )


def test_nothing_runs_without_the_owners_decision_or_on_an_address_that_is_not_a_scratch_copy(tmp_path):
    out = tmp_path / "schedule.json"
    assert load.main(["plan", "--seed", "7", "--minutes", "1", "--out", str(out)]) == 0
    with pytest.raises(SystemExit):  # a frozen schedule is not written over
        load.main(["plan", "--seed", "8", "--out", str(out)])
    run = [
        "run",
        "--schedule",
        str(out),
        "--out",
        str(tmp_path / "r.json"),
        "--workbench",
        "http://127.0.0.1:1",
    ]
    said = ["--approval", "Made-up owner, 1 May 2031, local trial"]
    for wrong in (
        [*run, "--site", "http://127.0.0.1:1"],
        [*run, "--site", "http://127.0.0.1:1", "--approval", "yes"],
        [*run, "--site", "https://open.example.org", *said],
    ):
        with pytest.raises(SystemExit):
            load.parse_args(wrong)
    assert load.parse_args([*run, "--site", "http://127.0.0.1:1", *said]).approval


def test_each_private_operation_works_once_on_the_real_workbench(tmp_path, monkeypatch):
    for name in ("ALVARY_REVIEW_COLLECTIONS", "ALVARY_REVIEW_CLAIMS"):
        monkeypatch.setenv(name, "")  # the world sets both: put back afterwards
    store, browser, *_ = c6_2_paging.world(tmp_path, 400)
    store.add_operator("load@example.org", "Load", {"reviewer"})
    app = browser.app
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    ledger = Ledger()

    async def go():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1"
        ) as client:
            bench = load.Workbench(client, ledger, labels=2, pages=2)
            with pytest.raises(RuntimeError, match="reviewer only"):
                await bench.prepare(c6_2_paging.REVIEWER)  # an approver too
            await bench.prepare("load@example.org")
            for op, do in bench.operations().items():
                for index in range(2):
                    assert await do(index), op
                    await asyncio.gather(*bench.after)
            with pytest.raises(load.Shortage):
                bench.free.clear()
                await bench.save(0)
            await bench.finish()

    asyncio.run(go())
    assert (ledger.assigned, ledger.released, ledger.saves_acknowledged) == (4, 4, 2)
    assert ledger.denials_tried == 1 and ledger.broken() == [], ledger


def test_each_public_operation_works_once_on_the_real_site(editions):  # noqa: F811
    client, _ = editions
    app = client().app

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1") as http:
            site = load.Site(http, prefix="")
            site.WORDS = ("act", "permit")
            await site.prepare()
            assert site.pins
            for do in (site.search, site.read):
                assert isinstance(await do(0), Answer)
            site.pins[0] = (*site.pins[0][:2], "0" * 64)
            with pytest.raises(Went, match="wrong_answer"):  # other words under the version asked for
                await site.read(0)

    asyncio.run(go())
