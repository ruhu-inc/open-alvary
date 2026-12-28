"""S2 M7 step 6b (C6.2, D4-09): the queue's offset paging beside an isolated indexed fixture, on one frozen
synthetic workload (docs/reviews/application-quality-codex-2026-12-17/2026-12-22-s2-m7-step6b-plan-kiro.md).

No change to the running queue and no capacity claim (QD12). The fixture is one table, one row per task,
built from the queue's own complete list (a clean rebuild), with one index on the sort tuple: queue.ordered's
key and the task's full identity (C6.1).

    python tests/c6_2_paging.py cost --documents 1000 [--url postgresql+psycopg://...]
    python tests/c6_2_paging.py walk --documents 1000 [--every 5]   (SQLite: a fresh world per mode)
"""

import argparse
import json
import pathlib
import random
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime

from sqlalchemy import (
    Column,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    func,
    select,
    text,
    tuple_,
)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from test_workbench import node

from workbench import content, queue  # noqa: E402
from workbench.app import create_app  # noqa: E402
from workbench.store import Store, connect  # noqa: E402

SEED = 6202
WORKED = 50
EVENT_WORKS = 100
MAX_RESTARTS = 20
REVIEWER = "reviewer@example.org"
KINDS = [kind for group in queue.IMPORTANCE for kind in group] + ["notice"]
CURRENCIES = ("in_force", "unknown", "repealed")
MOVES = ("start", "check", "propose", "claim")
PLAN_SCANS = {"Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan"}


def reading(pages: int) -> dict:
    return {
        "input_sha256": "a" * 64, "primary": {"reader": "test-reader", "version": {}}, "checks": [],
        "summary": {"pages": pages, "missing_checks": []},
        "pages": [{"page": n, "text": f"Article {n}.", "flags": [], "checks": {}, "tables": [], "furniture": [],
                   "nodes": [node(f"Article {n}.", page=n)]} for n in range(1, pages + 1)],
    }  # fmt: skip


def entries(count: int, rng: random.Random) -> list[dict]:
    """Kinds over every importance rank, currencies, years, works with two language versions, titles that
    repeat (ties decided by identity), and a high flag on one in ten."""
    found = []
    for n in range(count):
        found.append(
            {
                "id": f"rw-doc-{n:06d}",
                "work": f"rw-work-{n // 2:06d}",
                "jurisdiction": "rw",
                "language": ("en", "fr")[n % 2],
                "type": rng.choice(KINDS),
                "currency": {"status": rng.choice(CURRENCIES)},
                "title": f"Law {rng.randrange(count // 4 or 1)}",
                "year": rng.randrange(1960, 2025),
                "page_count": 1 + n % 3,
                "flag_counts": {"high": 1} if rng.random() < 0.1 else {},
            }
        )
    return found


def world(root: pathlib.Path, count: int, url: str | None = None):
    """The collection, the review database and a signed-in reviewer, with WORKED documents worked on and
    two proposed events on each of EVENT_WORKS more."""
    rng = random.Random(SEED)
    listed = entries(count, rng)
    place = root / "rw"
    place.mkdir()
    (place / "manifest.json").write_text(
        json.dumps({"jurisdiction": "rw", "collection": "c62", "documents": listed})
    )
    for document in listed:
        (place / f"{document['id']}.reading.json").write_text(json.dumps(reading(document["page_count"])))
    (root / "first").mkdir()
    import os

    os.environ["ALVARY_REVIEW_COLLECTIONS"] = str(place)
    os.environ["ALVARY_REVIEW_CLAIMS"] = "warn"
    store = Store(connect(url or f"sqlite:///{root / 'review.db'}"))
    store.add_operator(REVIEWER, "Reviewer", {"reviewer", "approver"})
    order = list(range(count))
    rng.shuffle(order)
    worked, proposing = order[:WORKED], order[WORKED : WORKED + EVENT_WORKS]
    for n in worked:
        save(store, listed[n]["id"], 1, "needs_attention")  # worked on: it stays in the queue, in front
    browser = client(root, store)
    for n in proposing:
        for day in ("2024-06-12", "2024-07-01"):
            propose(browser, listed[n]["id"], day)
    return store, browser, listed, order[WORKED + EVENT_WORKS :]


def client(root: pathlib.Path, store: Store) -> TestClient:
    library = content.Library(root / "first", tolerant=True)
    browser = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert browser.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    browser.headers["X-CSRF-Token"] = browser.get("/api/me").json()["csrf"]
    return browser


def page_sha(page: int) -> str:
    """The hash the workbench checks a saved page against (workbench.content.reading_sha256)."""
    return content.reading_sha256(reading(page)["pages"][page - 1])


def save(store: Store, document: str, page: int, status: str = "checked") -> None:
    store.save_page(document, page, 0, REVIEWER, reading_sha256=page_sha(page),
                    units=[{"kind": "paragraph", "text": f"Article {page}."}], status=status,
                    resolutions={})  # fmt: skip


def start(store: Store, document: str) -> None:
    """Its first page checked: the document's task moves to the front with what is left, or leaves."""
    save(store, document, 1)


def propose(browser: TestClient, document: str, day: str) -> None:
    body = {"expected_revision": 0, "status": "proposed", "event": {"type": "commenced", "date_from": day}}
    answer = browser.post(f"/api/documents/{document}/events", json=body)
    assert answer.status_code == 200, answer.text


# --- the sort tuple and identity --------------------------------------------------------------------


def stamp(moment) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") if moment else ""


def identity(task: dict, works: dict) -> tuple:
    """C6.1: (page, document, kind, priority) or (proposal, work, kind, step); a missing step is ''."""
    if task["priority"] == "proposal":
        return "proposal", works.get(task["id"], task["id"]), task["kind"], task.get("step") or ""
    return "page", task["id"], task["kind"], task["priority"]


def obligations(task: dict, works: dict) -> list[tuple]:
    """What a reader must see once (C6.1, an obligation by its underlying document and page, or its work and
    kind and step): a page task's pages (a document nobody has opened: all of them), a proposal task's work. So a
    priority move, which changes a task's group, keeps its pages the same obligations."""
    family, ident, kind, step = identity(task, works)
    if family == "proposal":
        return [("proposal", ident, kind, step)]
    pages = task.get("pages") or range(1, (task.get("count") or 0) + 1)
    return [("page", ident, page) for page in pages]


def full_key(task: dict, works: dict) -> tuple:
    """queue.ordered's key, then the identity, as plain columns (a task as /api/queue lists it)."""
    rank, currency, newest, work, doc = task.get("importance") or (0, 0, 0, "", "")
    since = stamp(datetime.fromisoformat(task["since"])) if task["since"] else None
    return (
        0 if task["started"] else 1, rank, currency, newest, work, doc,
        queue.PRIORITIES.index(task["priority"]), 1 if since is None else 0, since or "",
        task["title"].lower(), *identity(task, works),
    )  # fmt: skip


COLUMNS = ("not_started", "rank", "currency", "newest", "work", "doc", "priority", "since_null", "since",
           "title", "family", "ident", "kind", "step")  # fmt: skip
INTS = {"not_started", "rank", "currency", "newest", "priority", "since_null"}


def baseline_key(task: dict, works: dict) -> tuple:
    """queue.ordered's key alone, on a listed task: ties here are decided by input order today."""
    return full_key(task, works)[:10]


# --- the baseline -----------------------------------------------------------------------------------


def page(browser: TestClient, offset: int, limit: int, kind: str = "") -> dict:
    answer = browser.get("/api/queue", params={"offset": offset, "limit": limit, "kind": kind})
    assert answer.status_code == 200, answer.text
    return answer.json()


def whole(browser: TestClient) -> list[dict]:
    """The complete list, read with nothing changing in between: the oracle and the fixture's input."""
    found, offset = [], 0
    while True:
        body = page(browser, offset, 500)
        found += body["tasks"]
        offset += 500
        if offset >= body["total"]:
            return found


def listed_importance(task: dict, documents: dict) -> dict:
    """/api/queue does not list a task's importance; the fixture computes it from the manifest entry."""
    if task["started"]:
        return task
    return {**task, "importance": queue.importance(documents[task["id"]])}


# --- the indexed fixture ----------------------------------------------------------------------------


def fixture(url: str | None, root: pathlib.Path):
    engine = create_engine(url or f"sqlite:///{root / 'fixture.db'}")
    metadata = MetaData()
    # Text sorted byte by byte, as Python sorts it; on PostgreSQL the index then serves the order.
    words = Text(collation="C") if engine.dialect.name == "postgresql" else Text
    cols = [Column(c, Integer if c in INTS else words, nullable=False) for c in COLUMNS]
    table = Table("c62_task", metadata, Column("row", Integer, primary_key=True), *cols)
    Index("c62_task_order", *(table.c[c] for c in COLUMNS))
    Index("c62_task_kind_order", table.c.kind, *(table.c[c] for c in COLUMNS))
    metadata.drop_all(engine)
    metadata.create_all(engine)
    return engine, table


def load(engine, table, tasks: list[dict], works: dict) -> None:
    with engine.begin() as db:
        db.execute(table.delete())
        rows = [dict(zip(COLUMNS, full_key(t, works), strict=True)) for t in tasks]
        random.Random(SEED + 2).shuffle(rows)  # out of order: the page's ORDER BY must do the work
        db.execute(table.insert(), rows)
        if engine.dialect.name == "postgresql":
            db.execute(text(f"ANALYZE {table.name}"))


def ordering(engine, table):
    return [table.c[c] for c in COLUMNS]


def page_query(engine, table, offset: int, limit: int, kind: str = "", after: tuple | None = None):
    """One page; with ``after`` a keyset page (the rows after that tuple)."""
    query = select(*(table.c[c] for c in COLUMNS))
    if kind:
        query = query.where(table.c.kind == kind)
    if after is not None:
        query = query.where(tuple_(*ordering(engine, table)) > tuple_(*after))
    query = query.order_by(*ordering(engine, table)).limit(limit)
    return query if after is not None else query.offset(offset)


def count_query(table):
    """The exact counts by kind the route returns with every page."""
    return select(table.c.kind, func.count()).group_by(table.c.kind)


def indexed_page(engine, table, offset: int, limit: int, kind: str = "", after: tuple | None = None):
    """One page and the exact counts."""
    with engine.connect() as db:
        rows = [tuple(r) for r in db.execute(page_query(engine, table, offset, limit, kind, after))]
        total = dict(db.execute(count_query(table)).all())
    return rows, total


def examined(engine, query) -> dict | None:
    """PostgreSQL's own count of the rows a query read (EXPLAIN ANALYZE): each scan that reads the table or
    its index once (a bitmap's index scan is not counted again under its heap scan), with the rows its
    filter threw away; and the plan's node types. None elsewhere."""
    if engine.dialect.name != "postgresql":
        return None
    compiled = str(query.compile(engine, compile_kwargs={"literal_binds": True}))
    with engine.connect() as db:
        plan = db.execute(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {compiled}")).scalar()
    rows, nodes = 0, []

    def visit(node) -> None:
        nonlocal rows
        nodes.append(node["Node Type"])
        if node["Node Type"] in PLAN_SCANS:
            kept = node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0)
            rows += (kept + node.get("Rows Removed by Index Recheck", 0)) * node.get("Actual Loops", 1)
        for child in node.get("Plans", ()):
            visit(child)

    visit(plan[0]["Plan"])
    return {"rows": rows, "plan": " > ".join(nodes)}


# --- measures ---------------------------------------------------------------------------------------


def summary(seconds: list[float]) -> dict:
    seconds = sorted(seconds)

    def rank(p):  # nearest rank
        return seconds[max(0, -(-len(seconds) * p // 100) - 1)]

    return {"n": len(seconds), "p50": round(statistics.median(seconds) * 1000, 1),
            "p95": round(rank(95) * 1000, 1), "p99": round(rank(99) * 1000, 1)}  # fmt: skip


def timed(fn, repeats: int, warm: int = 5) -> dict:
    for _ in range(warm):
        fn()
    seconds = []
    for _ in range(repeats):
        began = time.perf_counter()
        fn()
        seconds.append(time.perf_counter() - began)
    return summary(seconds)


def cost(count: int, url: str | None, repeats: int, sizes=(100, 500)) -> dict:
    """Each page read four ways on the same fixture: offset and keyset, each with the route's exact counts
    and without them. The baseline is the route over HTTP (sign-in, claims and JSON included);
    ``http_floor_ms`` is a signed-in request that reads nothing, for scale."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        store, browser, listed, _fresh = world(root, count, url)
        documents = {d["id"]: d for d in listed}
        works = {d["id"]: d["work"] for d in listed}
        tasks = [listed_importance(t, documents) for t in whole(browser)]
        engine, table = fixture(url, root)
        load(engine, table, tasks, works)
        ordered = sorted(tasks, key=lambda t: full_key(t, works))
        expected = [full_key(t, works) for t in ordered]
        joined, offset = [], 0
        while offset < len(tasks):
            joined += indexed_page(engine, table, offset, 100)[0]
            offset += 100
        keys = [baseline_key(t, works) for t in tasks]
        report = {
            "documents": count, "tasks": len(tasks), "db": engine.dialect.name,
            "ties_in_baseline_key": sum(a == b for a, b in zip(keys, keys[1:], strict=False)),
            "baseline_order_is_full_order": [full_key(t, works) for t in tasks] == expected,
            "indexed_pages_joined_equal_full_order": joined == expected,
            "http_floor_ms": timed(lambda: browser.get("/api/me"), repeats),
            "count_examined": examined(engine, count_query(table)),
            "pages": {},
        }  # fmt: skip

        def rows_only(query):
            with engine.connect() as db:
                return db.execute(query).all()

        pages = [
            (f"{name}-{size}", offset, size, "")
            for size in sizes
            for name, offset in (("first", 0), ("next", size), ("deep", max(0, len(tasks) - size)))
        ]
        review = [t for t in ordered if t["kind"] == "review"]
        pages.append(("first-100-review", 0, 100, "review"))
        pages.append(("deep-100-review", max(0, len(review) - 100), 100, "review"))  # fmt: skip
        for name, offset, size, kind in pages:
            within = review if kind else ordered
            after = full_key(within[offset - 1], works) if offset else None
            by_offset = page_query(engine, table, offset, size, kind)
            by_keyset = page_query(engine, table, 0, size, kind, after=after)
            report["pages"][name] = {
                "baseline_ms": timed(lambda o=offset, z=size, k=kind: page(browser, o, z, k), repeats),
                "offset_with_counts_ms": timed(
                    lambda o=offset, z=size, k=kind: indexed_page(engine, table, o, z, k), repeats
                ),
                "keyset_with_counts_ms": timed(
                    lambda a=after, z=size, k=kind: indexed_page(engine, table, 0, z, k, after=a), repeats
                ),
                "offset_only_ms": timed(lambda q=by_offset: rows_only(q), repeats),
                "keyset_only_ms": timed(lambda q=by_keyset: rows_only(q), repeats),
                "offset_examined": examined(engine, by_offset),
                "keyset_examined": examined(engine, by_keyset),
            }
        claimed, released, outcomes = [], [], []
        for n in range(max(20, repeats // 10)):
            # A label per claim, used once: C5.1 reuses a label only after its release, and the rate
            # limit counts a label's claims in the last minute.
            label = f"c62-{n:04d}"
            began = time.perf_counter()
            answer = browser.post("/api/queue/claim-next", json={"task": "review", "label": label})
            claimed.append(time.perf_counter() - began)
            outcomes.append(answer.status_code)
            if answer.status_code == 200:
                held = answer.json()
                body = {"outcome": "abandoned", "reason": "c62 probe", "token": held["token"], "label": label}
                began = time.perf_counter()
                done = browser.post(f"/api/claims/{held['work_id']}/release", json=body)
                released.append(time.perf_counter() - began)
                assert done.status_code == 200, done.text
        report["claim_next_ms"] = summary(claimed[1:])  # the first warms the claim index
        report["release_ms"] = summary(released[1:]) if len(released) > 1 else None
        report["claim_next_status"] = {str(code): outcomes.count(code) for code in sorted(set(outcomes))}
        return report


MODES = ("baseline-offset", "indexed-offset", "indexed-keyset", "indexed-keyset-checked")


def walk(count: int, limit: int = 100, every: int = 1) -> dict:
    """A reviewer reads the queue page by page while it changes: one move per ``every`` page reads (1, the
    plan's frozen rate; C5.1's base mix is one save per five reads). Each mode starts from its own fresh
    world with the same seeds, so all four meet the same workload and the same moves (C6.2, D4-09). An
    obligation present before and after the walk must be read exactly once (C6.4)."""
    results = {}
    for mode in MODES:
        with tempfile.TemporaryDirectory() as tmp:
            results[mode] = walk_one(mode, pathlib.Path(tmp), count, limit, every)
    return {"documents": count, "limit": limit, "move_every": every, **results}


def walk_one(mode: str, root: pathlib.Path, count: int, limit: int, every: int) -> dict:
    store, browser, listed, fresh = world(root, count)
    documents = {d["id"]: d for d in listed}
    works = {d["id"]: d["work"] for d in listed}
    engine, table = fixture(None, root)
    rng, fresh = random.Random(SEED + 1), list(fresh)
    started = [d["id"] for d in listed if d["id"] not in {listed[n]["id"] for n in fresh}]
    saved = {d: {1} for d in started}  # the pages checked so far
    done = {"moves": 0, **dict.fromkeys(MOVES, 0)}
    holding: dict = {}

    def move() -> None:
        """Moves cycle: a document nobody opened is started (its first page checked: its task moves to the
        front with the pages left, or leaves); a worked-on document's next page is checked (its task shrinks
        or leaves); an event is proposed (a proposal task joins, or grows and waits longer); a work is claimed,
        and held across the next page read, then released at the next move."""
        if holding:
            body = {
                "outcome": "abandoned",
                "reason": "c62 walk",
                "token": holding["token"],
                "label": holding["label"],
            }
            assert browser.post(f"/api/claims/{holding['work_id']}/release", json=body).status_code == 200
            holding.clear()
        kind = MOVES[done["moves"] % len(MOVES)]
        done["moves"] += 1
        if kind == "start" and fresh:
            document = listed[fresh.pop(rng.randrange(len(fresh)))]["id"]
            start(store, document)
            started.append(document)
            saved[document] = {1}
        elif kind == "check":
            open_ = [d for d in started if len(saved[d]) < documents[d]["page_count"]]
            if not open_:
                return
            document = rng.choice(open_)
            page = min(set(range(1, documents[document]["page_count"] + 1)) - saved[document])
            save(store, document, page)
            saved[document].add(page)
        elif kind == "propose":
            propose(browser, rng.choice(listed)["id"], f"2025-01-{1 + done['moves'] % 28:02d}")
        elif kind == "claim":
            label = f"c62-walk-{done['moves']:04d}"
            answer = browser.post("/api/queue/claim-next", json={"task": "review", "label": label})
            if answer.status_code != 200:
                return
            holding.update(answer.json(), label=label)
        else:
            return
        done[kind] += 1

    def snapshot() -> tuple[dict, dict]:
        """The whole list, read with nothing changing in between: each obligation's sort key, and each task
        by its identity. The fixture is rebuilt from it (a clean rebuild after each move)."""
        tasks = [listed_importance(t, documents) for t in whole(browser)]
        if mode != "baseline-offset":
            load(engine, table, tasks, works)
        keys, by = {}, {}
        for task in tasks:
            by[identity(task, works)] = task
            for obligation in obligations(task, works):
                keys[obligation] = full_key(task, works)
        return keys, by

    log: list[
        tuple[int, tuple | None, tuple | None]
    ] = []  # (revision, old key, new key) per obligation moved
    keys, _ = snapshot()
    revision = 0

    def crossed(cursor: tuple, since: int) -> bool:
        """C6.4's incompatible change for a keyset walk: an obligation present before and after moved across
        the cursor since the continuation was issued, so the walk would miss or repeat it."""
        return any(
            rev > since and old is not None and new is not None and (old > cursor) != (new > cursor)
            for rev, old, new in log
        )

    before, read, offset, after, reads, restarts, token = set(keys), [], 0, None, 0, 0, 0
    while True:
        if reads % every == 0:
            move()
        reads += 1
        if mode == "baseline-offset":
            body = page(browser, offset, limit)
            got, total = body["tasks"], body["total"]
        else:
            now, by = snapshot()
            revision += 1
            log += [
                (revision, keys.get(o), now.get(o)) for o in set(keys) | set(now) if keys.get(o) != now.get(o)
            ]
            keys = now
            if mode == "indexed-keyset-checked" and after is not None and crossed(after, token):
                restarts += 1  # a visible restart, filters kept
                if restarts > MAX_RESTARTS:
                    break
                before, read, after = set(keys), [], None
            token = revision
            keyset = mode != "indexed-offset"
            rows, counts = indexed_page(engine, table, 0 if keyset else offset, limit, after=after)
            got, total = [by[tuple(row[-4:])] for row in rows], sum(counts.values())
            after = tuple(rows[-1]) if keyset and rows else after
        for task in got:
            read += obligations(task, works)
        offset += limit
        if not got or (mode in ("baseline-offset", "indexed-offset") and offset >= total):
            break
    final, _ = snapshot()
    stable = before & set(final)
    seen = [o for o in read if o in stable]
    return {
        "page_reads": reads, "moves": {k: v for k, v in done.items() if v}, "stable_obligations": len(stable),
        "skipped": len(stable - set(read)), "duplicated": len(seen) - len(set(seen)),
        **({"restarts": restarts, "finished": restarts <= MAX_RESTARTS} if mode == "indexed-keyset-checked" else {}),
    }  # fmt: skip


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("what", choices=("cost", "walk"))
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--url", default=None, help="cost: a database for the review store and the fixture")
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--every", type=int, default=1, help="walk: one move per this many page reads")
    args = parser.parse_args(argv)
    began = datetime.now(UTC)
    import os

    load_avg = os.getloadavg()
    result = (
        cost(args.documents, args.url, args.repeats)
        if args.what == "cost"
        else walk(args.documents, every=args.every)
    )
    result |= {"at": began.isoformat(timespec="seconds"), "load_average": [round(x, 1) for x in load_avg]}
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
