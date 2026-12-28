"""The C5.1 load profile: fixed arrivals, sessions and the gate that judges them (C5-T1, API-T11).

Building it is not permission to run it. A run needs the owner's decision under QD12 on the profile, the
hardware and the spend: ``run`` takes that decision's own words in ``--approval`` and keeps them with the
result. Without it, only ``plan`` works: it writes the frozen schedule and sends nothing.

    python -m scripts.arrival_load plan --tier base --seed 7 --out schedule.json
    python -m scripts.arrival_load run  --schedule schedule.json --workbench http://127.0.0.1:8197 \
        --site http://127.0.0.1:8198 --approval "<who decided, when, what>" --out result.json

The run saves pages and claims works, so it is for a scratch copy only. It refuses an address that is not
on this machine unless ``--target-is-scratch`` says that address is a scratch copy.

Arrivals keep to their schedule whatever became of the ones before (no later slot moves for a slow
answer), and every latency is counted from the scheduled time. A slot the harness itself could not send in
time makes the run invalid: it is not a result about the service. What was not measured is said to be
unproven, and an unproven run does not pass.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import random
import re
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from scripts.claim_load import is_loopback_url, percentile

MINUTE = 60.0
JITTER = 0.2
LAG = 0.25  # a slot sent later than this was missed by the harness
CUT = 30.0  # an answer not here by now has timed out


@dataclass(frozen=True)
class Operation:
    base: int  # arrivals a minute up to 250,000 documents
    larger: int  # and above
    bound: float  # seconds from the scheduled arrival, for 99 in 100 of any minute
    kind: str  # read or write
    needs: tuple[str, ...]  # what it cannot be answered without: who is suspected when it fails


OPERATIONS = {
    "queue": Operation(60, 150, 3, "read", ("review database", "library", "queue")),
    "claim": Operation(30, 75, 3, "write", ("review database", "library", "claims")),
    "open": Operation(60, 150, 4, "read", ("review database", "library")),
    "save": Operation(12, 30, 3, "write", ("review database", "page saves")),
    "search": Operation(300, 600, 4, "read", ("catalogue database", "search index")),
    "read": Operation(150, 300, 3, "read", ("catalogue database",)),
}
# A3: failed interactive requests under sustained load, and a document's opening at the 95th in 100.
FAILURES = {"base": 0.005, "larger": 0.001}
OPEN_P95 = {"base": 2.0, "larger": 1.0}


# -- the schedule, frozen before anything is sent ------------------------------------------------------


@dataclass(frozen=True)
class Slot:
    op: str
    minute: int
    index: int
    at: float
    jitter: float


def arrivals(op: str, tier: str, minute: int, load: float = 1.0) -> int:
    """How many of one operation a minute holds. A fractional count alternates its floor and ceiling."""
    wanted = getattr(OPERATIONS[op], tier) * load
    return math.floor(wanted) if minute % 2 == 0 else math.ceil(wanted)


def schedule(tier: str, seed: int, minutes: int = 30, overload: int = 0) -> list[Slot]:
    """Slot i of N in a minute falls at (i + 0.5 + j) × 60/N, with j recorded, from a generator of each
    operation's own. ``overload``: the first minutes, at half as much again."""
    slots = []
    for op in OPERATIONS:
        draw = random.Random(f"{seed}:{op}")
        for minute in range(minutes):
            count = arrivals(op, tier, minute, 1.5 if minute < overload else 1.0)
            for index in range(count):
                j = round(draw.uniform(-JITTER, JITTER), 6)
                slots.append(Slot(op, minute, index, minute * MINUTE + (index + 0.5 + j) * MINUTE / count, j))
    return sorted(slots, key=lambda s: (s.at, s.op))


def frozen(tier: str, seed: int, minutes: int = 30, overload: int = 0) -> dict:
    slots = [asdict(s) for s in schedule(tier, seed, minutes, overload)]
    digest = hashlib.sha256(json.dumps(slots, sort_keys=True).encode()).hexdigest()
    return {
        "tier": tier,
        "seed": seed,
        "minutes": minutes,
        "overload": overload,
        "sha256": digest,
        "slots": slots,
    }


def thawed(plan: dict) -> list[Slot]:
    """The slots of a saved schedule, if they are the ones its seed gives. One that was edited, or that
    crowds a minute's arrivals together, is refused."""
    if plan != frozen(plan["tier"], plan["seed"], plan["minutes"], plan["overload"]):
        raise ValueError("The schedule is not the one its seed gives: it was edited or made another way")
    return [Slot(**s) for s in plan["slots"]]


# -- what became of each arrival ------------------------------------------------------------------------

OUTCOMES = ("completed", "failed", "refused", "timed_out", "abandoned", "not_attempted")
# Why, in words of this list only: an answer's own words may hold what was asked or found.
REASONS = frozenset(
    "http_4xx http_5xx connection wrong_answer partial_answer error_in_answer no_work not_saved "
    "at_capacity rate_limited no_answer_in_time harness other".split()
)
TRACE = re.compile(r"[A-Za-z0-9_-]{8,64}")


@dataclass
class Attempt:
    op: str
    minute: int
    index: int
    scheduled: float
    started: float | None = None
    done: float | None = None
    outcome: str = "not_attempted"
    reason: str | None = None
    trace: str | None = None  # the service's own request ID, to find the request in its log
    waited: float | None = None  # in the service's own queue, where it says so

    @property
    def seconds(self) -> float:
        return math.inf if self.outcome != "completed" else self.done - self.scheduled


class Went(Exception):
    """An operation that did not complete correctly: the outcome, the reason, and the request's ID."""

    def __init__(self, outcome: str, reason: str, trace: str | None = None):
        super().__init__(reason)
        self.outcome, self.reason, self.trace = outcome, reason if reason in REASONS else "other", trace


@dataclass
class Answer:
    trace: str | None = None
    waited: float | None = None


@dataclass
class Ledger:
    """What must reconcile when the run has drained, apart from any latency."""

    assigned: int = 0
    released: int = 0
    release_failures: int = 0
    release_seconds: list[float] = field(default_factory=list)
    double_assigned: int = 0
    saves_acknowledged: int = 0
    lost_saves: int = 0
    duplicate_saves: int = 0
    denials_tried: int = 0
    denials_broken: int = 0

    def broken(self) -> list[str]:
        out = []
        if self.assigned != self.released:
            out.append(f"{self.assigned} works were assigned and {self.released} released")
        for name in (
            "release_failures",
            "double_assigned",
            "lost_saves",
            "duplicate_saves",
            "denials_broken",
        ):
            if getattr(self, name):
                out.append(f"{name.replace('_', ' ')}: {getattr(self, name)}")
        return out


Do = Callable[[int], Awaitable[Answer | None]]


async def _attempt(slot: Attempt, do: Do, start: float) -> None:
    now = asyncio.get_running_loop().time
    slot.started = now() - start
    try:
        async with asyncio.timeout_at(start + slot.scheduled + CUT):
            answer = await do(slot.index)
        slot.outcome = "completed"
        slot.trace, slot.waited = (answer.trace, answer.waited) if answer else (None, None)
    except TimeoutError:
        slot.outcome, slot.reason = "timed_out", "no_answer_in_time"
    except asyncio.CancelledError:
        slot.outcome, slot.reason = "abandoned", "no_answer_in_time"
        raise
    except Went as went:
        slot.outcome, slot.reason, slot.trace = went.outcome, went.reason, went.trace
    except httpx.HTTPError:
        slot.outcome, slot.reason = "failed", "connection"
    except Exception:  # noqa: BLE001 - one answer nobody can read is a failure of that arrival, not of the run
        slot.outcome, slot.reason = "failed", "wrong_answer"
    finally:
        slot.done = now() - start


async def run_arrivals(slots: Iterable[Slot], ops: dict[str, Do]) -> list[Attempt]:
    """Send each slot at its time, whatever is still waiting, then give every one its deadline."""
    loop, log, tasks = asyncio.get_running_loop(), [], []
    start = loop.time()
    for slot in slots:
        if (rest := start + slot.at - loop.time()) > 0:
            await asyncio.sleep(rest)
        entry = Attempt(slot.op, slot.minute, slot.index, slot.at)
        log.append(entry)
        tasks.append(asyncio.create_task(_attempt(entry, ops[slot.op], start)))
    if tasks:
        _, left = await asyncio.wait(tasks, timeout=CUT + 1)
        for task in left:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return log


# -- the gate (C5-T1) ------------------------------------------------------------------------------------


def by_minute(log: list[Attempt]) -> dict[tuple[str, int], list[Attempt]]:
    out: dict[tuple[str, int], list[Attempt]] = {}
    for a in log:
        out.setdefault((a.op, a.minute), []).append(a)
    return out


def counted(log: list[Attempt]) -> list[dict]:
    """Each operation's minute, as C5-T1 asks for it to be logged."""
    rows = []
    for (op, minute), mine in sorted(by_minute(log).items()):
        outcomes = Counter(a.outcome for a in mine)
        end = (minute + 1) * MINUTE
        waiting = [
            min(a.done if a.done is not None else end, end) - a.scheduled
            for a in log
            if a.op == op and a.scheduled < end and (a.done is None or a.done > minute * MINUTE)
        ]
        rows.append({
            "op": op, "minute": minute, "scheduled": len(mine),
            "attempted": len(mine) - outcomes["not_attempted"],
            "admitted": len(mine) - outcomes["not_attempted"] - outcomes["refused"],
            **{name: outcomes[name] for name in OUTCOMES if name != "not_attempted"},
            "timely": sum(a.seconds <= OPERATIONS[op].bound for a in mine),
            "p99": percentile([a.seconds for a in mine], 0.99),
            "oldest_waiting": max(waiting, default=0.0),
        })  # fmt: skip
    return rows


@dataclass
class Verdict:
    invalid: list[str] = field(default_factory=list)  # the harness fell short: no result either way
    failed: list[str] = field(default_factory=list)
    unproven: list[str] = field(default_factory=list)  # not measured, so not passed

    @property
    def word(self) -> str:
        return (
            "invalid"
            if self.invalid
            else "failed"
            if self.failed
            else "unproven"
            if self.unproven
            else "passed"
        )


def _generation(log: list[Attempt], slots: list[Slot]) -> list[str]:
    sent = {(a.op, a.minute, a.index) for a in log if a.outcome != "not_attempted"}
    missed = [s for s in slots if (s.op, s.minute, s.index) not in sent]
    late = [a for a in log if a.started is not None and a.started - a.scheduled > LAG]
    out = []
    if missed or len(log) != len(slots):
        out.append(f"{len(missed)} of {len(slots)} scheduled arrivals were not sent")
    if late:
        out.append(f"{len(late)} arrivals were sent more than {LAG} s late")
    return out


def _minutes(rows: list[dict]) -> list[str]:
    out = []
    for row in rows:
        need, bound = math.ceil(0.99 * row["scheduled"]), OPERATIONS[row["op"]].bound
        if row["timely"] < need or row["p99"] > bound:
            out.append(
                f"{row['op']}, minute {row['minute'] + 1}: {row['timely']} of {row['scheduled']} right "
                f"within {bound:g} s, {need} needed"
            )
    return out


def judge(log: list[Attempt], slots: list[Slot], ledger: Ledger, tier: str) -> Verdict:
    """The ordinary load: every operation in every minute, then each over the run, then what must reconcile."""
    verdict = Verdict(invalid=_generation(log, slots), failed=_minutes(counted(log)) + ledger.broken())
    for op in OPERATIONS:
        mine = [a for a in log if a.op == op]
        wrong = sum(a.outcome != "completed" for a in mine)
        if mine and wrong / len(mine) >= FAILURES[tier]:
            verdict.failed.append(
                f"{op}: {wrong} of {len(mine)} failed over the run, under {FAILURES[tier]:.1%} allowed"
            )
    waits = [a.waited for a in log if a.waited is not None]
    if any(w > 1 for w in waits):
        verdict.failed.append(f"an arrival waited {max(waits):.1f} s in the service's queue, 1 s allowed")
    completed = sum(a.outcome == "completed" for a in log)
    if len(waits) < completed:
        verdict.unproven.append(
            f"the wait in the service's own queue: not told for {completed - len(waits)} answers"
        )
    if not ledger.denials_tried:
        verdict.unproven.append("whether a save with no right to it is refused under load: not tried")
    return verdict


def judge_overload(log: list[Attempt], slots: list[Slot], ledger: Ledger, overload: int) -> Verdict:
    """Half as much again: a refusal in time is an answer, a failure is not, nothing is lost, and two
    minutes after it ends every minute is an ordinary one again."""
    verdict = Verdict(invalid=_generation(log, slots), failed=ledger.broken())
    during = [a for a in log if a.minute < overload + 2]
    for op in OPERATIONS:
        mine = [a for a in during if a.op == op]
        wrong = sum(a.outcome not in ("completed", "refused") for a in mine)
        slow = sum(a.outcome == "refused" and a.done - a.scheduled > OPERATIONS[op].bound for a in mine)
        if wrong:
            verdict.failed.append(
                f"{op}: {wrong} arrivals failed or were never answered, instead of being refused"
            )
        if slow:
            verdict.failed.append(f"{op}: {slow} refusals took longer than {OPERATIONS[op].bound:g} s")
    after = [row for row in counted(log) if row["minute"] >= overload + 2]
    if not after:
        verdict.unproven.append(
            "the return to ordinary answers: no minute was measured after the two allowed"
        )
    verdict.failed += _minutes(after)
    if not ledger.denials_tried:
        verdict.unproven.append("whether a save with no right to it is refused under load: not tried")
    return verdict


# -- which operation is failing, and what they share (API-T11) ------------------------------------------


def diagnose(log: list[Attempt], interface: str) -> list[dict]:
    """Each operation that fails its own gate in some minute, found by itself: healthy reads beside it hide
    nothing. A dependency is suspected when a failing operation needs it and no healthy one does. Holds
    no address, words, record or person: an ID to look the request up by, and words of fixed lists."""
    bad = {}
    for row in counted(log):
        if _minutes([row]):
            bad.setdefault(row["op"], []).append(row["minute"])
    healthy = {need for op in {a.op for a in log} - set(bad) for need in OPERATIONS[op].needs}
    out = []
    for op, minutes in bad.items():
        late = OPERATIONS[op].bound
        mine = [a for a in log if a.op == op and a.minute in minutes and not a.seconds <= late]
        out.append({
            "operation": op, "class": OPERATIONS[op].kind, "interface": interface,
            "minutes": [m + 1 for m in minutes],
            "outcomes": dict(Counter(a.outcome if a.outcome != "completed" else "late" for a in mine)),
            "reasons": dict(Counter(a.reason or "late" for a in mine)),
            "suspected": sorted(set(OPERATIONS[op].needs) - healthy),
            "longest_seconds": round(max((a.done or a.scheduled) - a.scheduled for a in mine), 3),
            "requests": [a.trace for a in mine if a.trace and TRACE.fullmatch(a.trace)][:5],
        })  # fmt: skip
    return out


# -- sessions: people who read before they act ------------------------------------------------------------

REVIEWER = ("queue", "claim", "open", "open", "open", "open", "open", "save")  # one save to five opens
CLIENT = ("search", "read", "search", "follow_up", "read")  # one follow-up to two searches
PEOPLE = {"base": (20, 50), "larger": (50, 100)}


def session(seed: int, person: str, steps: tuple[str, ...], minutes: int = 30) -> list[tuple[float, str]]:
    """One person's frozen script: a reading pause of 2 to 8 s, then the next step, long enough for a
    service that answers at once."""
    draw, out, spent = random.Random(f"{seed}:{person}"), [], 0.0
    while spent < minutes * MINUTE:
        pause = round(draw.uniform(2, 8), 3)
        out.append((pause, steps[len(out) % len(steps)]))
        spent += pause
    return out


async def run_sessions(tier: str, seed: int, ops: dict[str, Do], minutes: int = 30) -> dict:
    """Everyone at once, each waiting for their own answer. Someone whose answer never comes leaves."""
    loop = asyncio.get_running_loop()
    start, log, left = loop.time(), [], []
    reviewers, clients = PEOPLE[tier]
    people = [(f"reviewer-{n}", REVIEWER) for n in range(reviewers)] + [
        (f"client-{n}", CLIENT) for n in range(clients)
    ]

    async def one(person: str, steps: tuple[str, ...]) -> None:
        for n, (pause, op) in enumerate(session(seed, person, steps, minutes)):
            await asyncio.sleep(pause)
            at = loop.time() - start
            if at >= minutes * MINUTE:
                return
            entry = Attempt(op, int(at // MINUTE), n, at)
            log.append(entry)
            await _attempt(entry, ops[op], start)
            if entry.outcome == "timed_out":
                left.append(person)
                return

    await asyncio.gather(*(one(*p) for p in people))
    return {"log": log, "abandoned": left, "people": len(people)}


def judge_sessions(found: dict, ledger: Ledger, tier: str) -> Verdict:
    log, verdict = found["log"], Verdict(failed=ledger.broken())
    if found["abandoned"]:
        verdict.failed.append(f"{len(found['abandoned'])} of {found['people']} people left without an answer")
    for op in sorted({a.op for a in log}):
        mine = [a for a in log if a.op == op]
        wrong = sum(a.outcome != "completed" for a in mine)
        if wrong / len(mine) >= FAILURES[tier]:
            verdict.failed.append(f"{op}: {wrong} of {len(mine)} failed, under {FAILURES[tier]:.1%} allowed")
    opened = [a.seconds for a in log if a.op == "open"]
    if opened and percentile(opened, 0.95) >= OPEN_P95[tier]:
        verdict.failed.append(
            f"open: 95 in 100 within {percentile(opened, 0.95):.1f} s, under {OPEN_P95[tier]:g} s needed"
        )
    return verdict


# -- the six operations on a real workbench and site ------------------------------------------------------


class Shortage(Went):
    """The harness has no label, page or input free: that is not the service's failure, and no result."""

    def __init__(self):
        super().__init__("not_attempted", "harness")


def read_answer(response: httpx.Response) -> dict:
    """The body of a right answer, or what went wrong: a refusal with its wait, a failure, or an error told
    inside a successful answer."""
    trace = response.headers.get("x-request-id")
    status = response.status_code
    if status in (429, 503) and response.headers.get("retry-after"):
        raise Went("refused", "rate_limited" if status == 429 else "at_capacity", trace)
    if status != 200:
        raise Went("failed", "http_5xx" if status >= 500 else "http_4xx", trace)
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise Went("failed", "wrong_answer", trace)
    if body.get("error") or body.get("isError") or body.get("is_error"):
        raise Went("failed", "error_in_answer", trace)
    if body.get("partial") is True:
        raise Went("failed", "partial_answer", trace)
    return body


def _answer(response: httpx.Response) -> Answer:
    told = re.search(r"\bqueue;dur=([0-9.]+)", response.headers.get("server-timing", ""))
    return Answer(response.headers.get("x-request-id"), float(told[1]) / 1000 if told else None)


@dataclass
class Page:
    """A page this run holds the claim of, to save on."""

    work: str
    token: str
    path: str
    first: int
    revision: int
    units: list
    resolutions: dict
    acknowledged: int = 0
    unknown: int = 0  # saves whose answer never came: they may or may not be there


class Workbench:
    """The four private operations. Claims are released as "abandoned" and pages saved as "edited", with
    their words unchanged: nothing is reviewed."""

    def __init__(self, client: httpx.AsyncClient, ledger: Ledger, *, labels: int = 60, pages: int = 20):
        self.client, self.ledger = client, ledger
        self.labels = [f"arrival-{n:03d}" for n in range(labels)]
        self.wanted = pages
        self.pages: list[Page] = []
        self.free: list[Page] = []
        self.held: set[str] = set()
        self.documents: list[str] = []
        self.total = 0
        self.after: set[asyncio.Task] = set()

    async def prepare(self, email: str) -> None:
        signed = await self.client.post("/auth/dev", json={"email": email})
        if signed.status_code != 200:
            raise RuntimeError(f"sign-in answered {signed.status_code}")
        me = read_answer(await self.client.get("/api/me"))
        if me.get("claims") != "enforce":
            raise RuntimeError(
                "The workbench does not enforce claims: this run would prove nothing about them"
            )
        if set(me.get("roles") or ()) != {"reviewer"}:
            raise RuntimeError("Sign in as a reviewer only: an approver may save on a work another holds")
        self.client.headers["X-CSRF-Token"] = str(me["csrf"])
        listed = read_answer(await self.client.get("/api/queue", params={"limit": 500}))
        self.total = int(listed["total"])
        self.documents = sorted({str(t["id"]) for t in listed["tasks"]})
        if not self.documents:
            raise RuntimeError("The workbench has no work waiting")
        for n in range(self.wanted):
            claim = read_answer(await self._claim(f"arrival-save-{n:03d}"))
            work, token = str(claim["work_id"]), str(claim["token"])
            self.ledger.assigned += 1
            self.held.add(work)
            act = str(claim["documents"][0]["id"])
            document = read_answer(await self.client.get(f"/api/documents/{act}"))
            path = f"/api/documents/{act}/pages/{int(document['pages'][0]['page'])}"
            seen = read_answer(await self.client.get(path, headers={"X-Claim-Token": token}))
            latest = seen.get("latest") or {}
            at = int(latest.get("revision", 0))
            self.pages.append(Page(work, token, path, at, at, latest.get("units") or seen.get("machine_units", []),
                                   latest.get("resolutions") or {}))  # fmt: skip
        self.free = list(self.pages)

    def _claim(self, label: str):
        return self.client.post("/api/queue/claim-next", json={"label": label, "task": "review"})

    def later(self, work: Awaitable) -> None:
        task = asyncio.ensure_future(work)
        self.after.add(task)
        task.add_done_callback(self.after.discard)

    async def queue(self, index: int) -> Answer:
        """The first page, and as often one deep in the list."""
        offset = 0 if index % 2 == 0 else max(0, self.total // 2)
        response = await self.client.get("/api/queue", params={"offset": offset, "limit": 100})
        body = read_answer(response)
        if body.get("offset") != offset or not isinstance(body.get("tasks"), list):
            raise Went("failed", "wrong_answer", response.headers.get("x-request-id"))
        return _answer(response)

    async def claim(self, index: int) -> Answer:
        if not self.labels:
            raise Shortage()
        label = self.labels.pop(0)
        try:
            response = await self._claim(label)
            if response.status_code == 404:
                raise Went("failed", "no_work", response.headers.get("x-request-id"))
            body = read_answer(response)
        except Went:
            self.labels.append(label)  # refused or failed with an answer: the label holds nothing
            raise
        work = str(body["work_id"])
        self.ledger.assigned += 1
        if work in self.held:
            self.ledger.double_assigned += 1
        self.held.add(work)
        self.later(self._release(work, str(body["token"]), label))
        return _answer(response)

    async def _release(self, work: str, token: str, label: str | None = None) -> None:
        """Through the ordinary route, measured apart. The label is used again only once it is confirmed."""
        loop = asyncio.get_running_loop()
        began = loop.time()
        self.held.discard(work)  # before it is sent: another may be given the work before the answer is here
        try:
            read_answer(await self.client.post(
                f"/api/claims/{work}/release", headers={"X-Claim-Token": token},
                json={"outcome": "abandoned", "reason": "arrival_load test run"},
            ))  # fmt: skip
        except (Went, httpx.HTTPError):
            self.ledger.release_failures += 1
            return
        self.ledger.released += 1
        self.ledger.release_seconds.append(loop.time() - began)
        if label:
            self.labels.append(label)

    async def open(self, index: int) -> Answer:
        act = self.documents[index % len(self.documents)]
        response = await self.client.get(f"/api/documents/{act}")
        if (read_answer(response).get("act") or {}).get("id") != act:
            raise Went("failed", "wrong_answer", response.headers.get("x-request-id"))
        return _answer(response)

    def _body(self, page: Page) -> dict:
        return {"expected_revision": page.revision, "units": page.units, "status": "edited",
                "resolutions": page.resolutions, "comment": "arrival_load test run"}  # fmt: skip

    async def save(self, index: int) -> Answer:
        if not self.free:
            raise Shortage()
        page = self.free.pop(0)
        page.unknown += 1
        response = await self.client.post(
            page.path, headers={"X-Claim-Token": page.token}, json=self._body(page)
        )
        page.unknown -= 1
        try:
            saved = int(read_answer(response).get("revision", -1))
            if saved != page.revision + 1:
                raise Went("failed", "not_saved", response.headers.get("x-request-id"))
        except Went:
            self.free.append(page)
            raise
        page.revision, page.acknowledged = saved, page.acknowledged + 1
        self.ledger.saves_acknowledged += 1
        self.later(self._after_save(page, index % 5 == 0))
        return _answer(response)

    async def _after_save(self, page: Page, deny: bool) -> None:
        if deny:  # one save in five is followed by one with a token that is not the claim's
            self.ledger.denials_tried += 1
            bad = await self.client.post(
                page.path, headers={"X-Claim-Token": "x" + page.token}, json=self._body(page)
            )
            if bad.status_code not in (403, 409, 429, 503):
                self.ledger.denials_broken += 1
        await self.client.post(f"/api/claims/{page.work}/renew", headers={"X-Claim-Token": page.token})
        self.free.append(page)

    async def finish(self) -> None:
        """Let what follows an answer end, count every save that was acknowledged, and give the works back."""
        if self.after:
            await asyncio.gather(*self.after, return_exceptions=True)
        for page in self.pages:
            seen = read_answer(await self.client.get(page.path, headers={"X-Claim-Token": page.token}))
            there = int((seen.get("latest") or {}).get("revision", 0)) - page.first
            self.ledger.lost_saves += max(0, page.acknowledged - there)
            self.ledger.duplicate_saves += max(0, there - page.acknowledged - page.unknown)
            await self._release(page.work, page.token)

    def operations(self) -> dict[str, Do]:
        return {"queue": self.queue, "claim": self.claim, "open": self.open, "save": self.save}


class Site:
    """The two public operations: a search, and a text named by its own version and checked by its hash."""

    WORDS = ("act", "court", "tax", "land", "company", "public service", "labour", "health")

    def __init__(self, client: httpx.AsyncClient, *, pins: int = 50, prefix: str = "/site/v1"):
        self.client, self.wanted, self.prefix = client, pins, prefix
        self.pins: list[tuple[str, str, str]] = []

    async def prepare(self) -> None:
        for word in self.WORDS:
            found = read_answer(await self.client.get(f"{self.prefix}/search", params={"q": word}))
            for item in found["items"]:
                if len(self.pins) >= self.wanted:
                    return
                if any(item["id"] == source for source, _, _ in self.pins):
                    continue
                shown = read_answer(await self.client.get(f"{self.prefix}/sources/{item['id']}/text")).get(
                    "text"
                )
                if shown:
                    self.pins.append((item["id"], shown["id"], shown["content_hash"]))
        if not self.pins:
            raise RuntimeError("The site shows no text to read")

    async def _search(self, index: int, page: int) -> Answer:
        params = {"q": self.WORDS[index % len(self.WORDS)], "page": page}
        response = await self.client.get(f"{self.prefix}/search", params=params)
        body = read_answer(response)
        if not isinstance(body.get("items"), list) or body.get("page") != page:
            raise Went("failed", "wrong_answer", response.headers.get("x-request-id"))
        return _answer(response)

    async def search(self, index: int) -> Answer:
        return await self._search(index, 1)

    async def follow_up(self, index: int) -> Answer:
        return await self._search(index, 2)

    async def read(self, index: int) -> Answer:
        source, version, digest = self.pins[index % len(self.pins)]
        response = await self.client.get(f"{self.prefix}/sources/{source}/text", params={"version": version})
        shown = read_answer(response).get("text") or {}
        if (shown.get("id"), shown.get("content_hash")) != (version, digest):
            raise Went("failed", "wrong_answer", response.headers.get("x-request-id"))
        return _answer(response)

    def operations(self) -> dict[str, Do]:
        return {"search": self.search, "follow_up": self.follow_up, "read": self.read}


# -- the command ------------------------------------------------------------------------------------------


async def trial(plan: dict, workbench: str, site: str, email: str, sessions: bool) -> dict:
    slots, ledger = thawed(plan), Ledger()
    limits = httpx.Limits(max_connections=None)
    async with (
        httpx.AsyncClient(base_url=workbench, timeout=CUT, limits=limits) as private,
        httpx.AsyncClient(base_url=site, timeout=CUT, limits=limits) as public,
    ):
        inside, outside = Workbench(private, ledger), Site(public)
        await inside.prepare(email)
        await outside.prepare()
        ops = inside.operations() | outside.operations()
        try:
            if sessions:
                found = await run_sessions(plan["tier"], plan["seed"], ops, plan["minutes"])
                log = found["log"]
            else:
                log = await run_arrivals(slots, ops)
        finally:
            await inside.finish()
    if sessions:
        verdict = judge_sessions(found, ledger, plan["tier"])
    elif plan["overload"]:
        verdict = judge_overload(log, slots, ledger, plan["overload"])
    else:
        verdict = judge(log, slots, ledger, plan["tier"])
    return {
        "verdict": verdict.word, **asdict(verdict), "ledger": asdict(ledger),
        "minutes": [] if sessions else counted(log),
        "diagnosis": [] if sessions else diagnose(log, "workbench and site-v1"),
        "log": [asdict(a) for a in log],
    }  # fmt: skip


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    command = parser.add_subparsers(dest="command", required=True)
    plan = command.add_parser("plan", help="Write the frozen schedule. Sends nothing.")
    plan.add_argument("--tier", choices=("base", "larger"), default="base")
    plan.add_argument("--seed", type=int, required=True)
    plan.add_argument("--minutes", type=int, default=30)
    plan.add_argument("--overload", type=int, default=0, help="First minutes at 150%%; the trial is 5 of 10")
    plan.add_argument("--out", type=Path, required=True)
    run = command.add_parser("run", help="Run a saved schedule. Needs the owner's decision under QD12.")
    run.add_argument("--schedule", type=Path, required=True)
    run.add_argument("--workbench", required=True)
    run.add_argument("--site", required=True)
    run.add_argument("--email", default="load-agent@example.org")
    run.add_argument("--sessions", action="store_true", help="People with reading pauses, not fixed arrivals")
    run.add_argument("--approval", required=True, help="The owner's decision: who, when, and what it covers")
    run.add_argument("--target-is-scratch", action="store_true")
    run.add_argument("--out", type=Path, required=True)
    ns = parser.parse_args(argv)
    if ns.out.exists():
        parser.error(f"{ns.out} exists: a schedule or a result is not written over")
    if ns.command == "run":
        if len(ns.approval.split()) < 4:
            parser.error("--approval: say who decided, when, and what the decision covers")
        if not ns.target_is_scratch and not (is_loopback_url(ns.workbench) and is_loopback_url(ns.site)):
            parser.error("The run writes to its target: use an address on this machine, or a scratch copy")
    elif ns.minutes < 1 or not 0 <= ns.overload <= ns.minutes:
        parser.error("--minutes must be at least 1, and --overload within them")
    return ns


def main(argv: list[str] | None = None) -> int:
    ns = parse_args(argv)
    if ns.command == "plan":
        made = frozen(ns.tier, ns.seed, ns.minutes, ns.overload)
        ns.out.write_text(json.dumps(made))
        print(f"{len(made['slots'])} arrivals over {ns.minutes} minutes, sha256 {made['sha256']}")
        return 0
    plan = json.loads(ns.schedule.read_text())
    result = asyncio.run(trial(plan, ns.workbench, ns.site, ns.email, ns.sessions))
    result |= {"approval": ns.approval, "schedule": plan["sha256"], "tier": plan["tier"]}
    ns.out.write_text(json.dumps(result))
    print(result["verdict"])
    for kind in ("invalid", "failed", "unproven"):
        for line in result[kind]:
            print(f"  {kind}: {line}")
    return 0 if result["verdict"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
