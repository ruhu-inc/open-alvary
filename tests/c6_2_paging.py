"""S2 M7 step 6b (C6.2, D4-09): the queue's offset paging beside an isolated indexed fixture, on one frozen
synthetic workload (docs/reviews/application-quality-codex-2026-12-17/2026-12-22-s2-m7-step6b-plan-kiro.md).

No change to the running queue and no capacity claim (QD12). The fixture is one table, one row per task,
built from the queue's own complete list (a clean rebuild), with one index on the sort tuple: queue.ordered's
key and the task's full identity (C6.1).

    python tests/c6_2_paging.py cost --documents 1000 [--url postgresql+psycopg://...]
    python tests/c6_2_paging.py walk --documents 1000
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
READING = {
    "input_sha256": "a" * 64, "primary": "test-reader", "checks": [],
    "summary": {"pages": 1, "missing_checks": []},
    "pages": [{"page": 1, "text": "Article 1.", "flags": [],
               "nodes": [{"kind": "paragraph", "text": "Article 1.", "bbox": [0, 0, 1, 1]}]}],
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
                "currency": rng.choice(CURRENCIES),
                "title": f"Law {rng.randrange(count // 4 or 1)}",
                "year": rng.randrange(1960, 2025),
                "page_count": 1,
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
        (place / f"{document['id']}.reading.json").write_text(json.dumps(READING))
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
        start(store, listed[n]["id"])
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


def start(store: Store, document: str) -> None:
    store.save_page(document, 1, 0, REVIEWER, reading_sha256="a" * 64,
                    units=[{"kind": "paragraph", "text": "Article 1."}], status="needs_attention",
                    resolutions={})  # fmt: skip


def check(store: Store, document: str) -> None:
    store.save_page(document, 1, 1, REVIEWER, reading_sha256="a" * 64,
                    units=[{"kind": "paragraph", "text": "Article 1."}], status="checked", resolutions={})  # fmt: skip


def propose(browser: TestClient, document: str, day: str) -> None:
    body = {"expected_revision": 0, "status": "proposed", "event": {"type": "commenced", "date_from": day}}
    answer = browser.post(f"/api/documents/{document}/events", json=body)
    assert answer.status_code == 200, answer.text


# --- the sort tuple and identity --------------------------------------------------------------------


def stamp(moment) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") if moment else ""


def identity(task: dict) -> tuple:
    """C6.1: (page, document, kind, priority) or (proposal, document shown, kind, step)."""
    family = "proposal" if task["priority"] == "proposal" else "page"
    return family, task["id"], task["kind"], task["step"] if family == "proposal" else task["priority"]


def full_key(task: dict) -> tuple:
    """queue.ordered's key, then the identity, as plain columns (a task as /api/queue lists it)."""
    rank, currency, newest, work, doc = task.get("importance") or (0, 0, 0, "", "")
    since = stamp(datetime.fromisoformat(task["since"])) if task["since"] else None
    return (
        0 if task["started"] else 1, rank, currency, newest, work, doc,
        queue.PRIORITIES.index(task["priority"]), 1 if since is None else 0, since or "",
        task["title"].lower(), *identity(task),
    )  # fmt: skip


COLUMNS = ("not_started", "rank", "currency", "newest", "work", "doc", "priority", "since_null", "since",
           "title", "family", "ident", "kind", "step")  # fmt: skip
INTS = {"not_started", "rank", "currency", "newest", "priority", "since_null"}


def baseline_key(task: dict) -> tuple:
    """queue.ordered's key alone, on a listed task: ties here are decided by input order today."""
    return full_key(task)[:10]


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


def load(engine, table, tasks: list[dict]) -> None:
    with engine.begin() as db:
        db.execute(table.delete())
        db.execute(table.insert(), [dict(zip(COLUMNS, full_key(t), strict=True)) for t in tasks])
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


def rows_examined(engine, query) -> int | None:
    """PostgreSQL's own count of the rows a query read (EXPLAIN ANALYZE); None elsewhere."""
    if engine.dialect.name != "postgresql":
        return None
    compiled = str(query.compile(engine, compile_kwargs={"literal_binds": True}))
    with engine.connect() as db:
        plan = db.execute(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {compiled}")).scalar()

    def scanned(node) -> int:
        own = node.get("Actual Rows", 0) * node.get("Actual Loops", 1) if "Scan" in node["Node Type"] else 0
        return own + sum(scanned(child) for child in node.get("Plans", ()))

    return scanned(plan[0]["Plan"])


# --- measures ---------------------------------------------------------------------------------------


def timed(fn, repeats: int, warm: int = 5) -> dict:
    for _ in range(warm):
        fn()
    seconds = []
    for _ in range(repeats):
        began = time.perf_counter()
        fn()
        seconds.append(time.perf_counter() - began)
    seconds.sort()

    def rank(p):  # nearest rank
        return seconds[max(0, -(-len(seconds) * p // 100) - 1)]

    return {"p50": round(statistics.median(seconds) * 1000, 1), "p95": round(rank(95) * 1000, 1),
            "p99": round(rank(99) * 1000, 1)}  # fmt: skip


def cost(count: int, url: str | None, repeats: int, sizes=(100, 500)) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        store, browser, listed, _fresh = world(root, count, url)
        documents = {d["id"]: d for d in listed}
        tasks = [listed_importance(t, documents) for t in whole(browser)]
        engine, table = fixture(url, root)
        load(engine, table, tasks)
        expected = [full_key(t) for t in sorted(tasks, key=full_key)]
        joined, offset = [], 0
        while offset < len(tasks):
            joined += indexed_page(engine, table, offset, 100)[0]
            offset += 100
        keys = [baseline_key(t) for t in tasks]
        report = {
            "documents": count, "tasks": len(tasks), "db": engine.dialect.name,
            "ties_in_baseline_key": sum(a == b for a, b in zip(keys, keys[1:], strict=False)),
            "baseline_order_is_full_order": [full_key(t) for t in tasks] == expected,
            "indexed_pages_joined_equal_full_order": joined == expected,
            "pages": {},
        }  # fmt: skip
        for size in sizes:
            for name, offset in (("first", 0), ("next", size), ("deep", max(0, len(tasks) - size))):
                after = expected[offset - 1] if offset else None  # the same page by keyset

                def keyset(a=after, s=size):
                    with engine.connect() as db:
                        return db.execute(page_query(engine, table, 0, s, after=a)).all()

                report["pages"][f"{name}-{size}"] = {
                    "baseline_ms": timed(lambda o=offset, s=size: page(browser, o, s), repeats),
                    "indexed_ms": timed(lambda o=offset, s=size: indexed_page(engine, table, o, s), repeats),
                    "indexed_rows_examined": rows_examined(engine, page_query(engine, table, offset, size)),
                    "keyset_ms": timed(keyset, repeats),
                    "keyset_rows_examined": rows_examined(
                        engine, page_query(engine, table, 0, size, after=after)
                    ),
                }
        report["count_rows_examined"] = rows_examined(engine, count_query(table))
        outcomes = []

        def claim_and_release():
            # A label per claim, used once: C5.1 reuses a label only after its release, and the rate
            # limit counts a label's claims in the last minute.
            label = f"c62-{len(outcomes):04d}"
            answer = browser.post("/api/queue/claim-next", json={"task": "review", "label": label})
            outcomes.append(answer.status_code)
            if answer.status_code == 200:
                held = answer.json()
                body = {"outcome": "abandoned", "reason": "c62 probe", "token": held["token"], "label": label}
                released = browser.post(f"/api/claims/{held['work_id']}/release", json=body)
                assert released.status_code == 200, released.text

        report["claim_next_ms"] = timed(claim_and_release, max(20, repeats // 10), warm=1)
        report["claim_next_status"] = {str(code): outcomes.count(code) for code in sorted(set(outcomes))}
        return report


def walk(count: int, url: str | None, limit: int = 100, every: int = 1) -> dict:
    """A reviewer reads the queue page by page while it changes: one move before each page read. A task
    present before and after the walk must be read exactly once (C6.4). ``every``: one move per that
    many page reads (1, the plan's frozen rate; C5.1's base mix is one save per five reads)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        store, browser, listed, fresh = world(root, count, url)
        documents = {d["id"]: d for d in listed}
        engine, table = fixture(url, root)
        rng = random.Random(SEED + 1)
        started = [d["id"] for d in listed if d["id"] not in {listed[n]["id"] for n in fresh}]

        def move(step: int) -> None:
            if step % 3 == 0 and fresh:
                document = listed[fresh.pop(rng.randrange(len(fresh)))]["id"]
                start(store, document)
                started.append(document)
            elif step % 3 == 1:
                document = rng.choice(started)
                try:
                    check(store, document)
                except Exception:  # noqa: BLE001 - already checked: no move this time
                    pass
            else:
                propose(browser, rng.choice(listed)["id"], f"2025-01-{1 + step % 28:02d}")

        def rebuild() -> list[dict]:
            tasks = [listed_importance(t, documents) for t in whole(browser)]
            load(engine, table, tasks)
            return tasks

        log: list[tuple[int, tuple | None, tuple | None]] = []  # (revision, old key, new key) per task moved
        keys: dict[tuple, tuple] = {}

        def changed() -> None:
            """The fixture rebuilt, and each task whose sort tuple changed logged under a new revision."""
            nonlocal keys
            now = {identity(t): full_key(t) for t in rebuild()}
            revision = len(log) + 1
            for task in set(keys) | set(now):
                if keys.get(task) != now.get(task):
                    log.append((revision, keys.get(task), now.get(task)))
            keys = now

        def crossed(cursor: tuple, since: int) -> bool:
            """C6.4's incompatible change for a keyset walk: a task present before and after moved across
            the cursor since the continuation was issued, so the walk would miss or repeat it."""
            return any(
                rev > since and old is not None and new is not None and (old > cursor) != (new > cursor)
                for rev, old, new in log
            )

        results = {}
        for mode in ("baseline-offset", "indexed-offset", "indexed-keyset", "indexed-keyset-checked"):
            changed()
            before = set(keys)
            read, offset, after, step, restarts, token = [], 0, None, 0, 0, len(log)
            while True:
                if step % every == 0:
                    move(step)
                step += 1
                if mode == "baseline-offset":
                    body = page(browser, offset, limit)
                    got, total = [identity(t) for t in body["tasks"]], body["total"]
                else:
                    changed()  # the fixture kept up to date: a clean rebuild after each move
                    if mode == "indexed-keyset-checked" and after is not None and crossed(after, token):
                        restarts += 1  # a visible restart, filters kept
                        if restarts > MAX_RESTARTS:
                            break
                        before, read, after = set(keys), [], None
                    token = len(log)
                    keyset = mode.startswith("indexed-keyset")
                    rows, counts = indexed_page(engine, table, 0 if keyset else offset, limit, after=after)
                    got, total = [r[-4:] for r in rows], sum(counts.values())
                    after = rows[-1] if rows and mode.startswith("indexed-keyset") else after
                read += got
                offset += limit
                if not got or (not mode.startswith("indexed-keyset") and offset >= total):
                    break
            changed()
            stable = before & set(keys)
            seen = [r for r in read if r in stable]
            results[mode] = {
                "page_reads": step, "stable_tasks": len(stable), "skipped": len(stable - set(read)),
                "duplicated": len(seen) - len(set(seen)),
                **({"restarts": restarts, "finished": restarts <= MAX_RESTARTS}
                   if mode == "indexed-keyset-checked" else {}),
            }  # fmt: skip
        return {"documents": count, "limit": limit, "move_every": every, **results}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("what", choices=("cost", "walk"))
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--url", default=None, help="a database for both the review store and the fixture")
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--every", type=int, default=1, help="walk: one move per this many page reads")
    args = parser.parse_args(argv)
    began = datetime.now(UTC)
    import os

    load_avg = os.getloadavg()
    result = (
        cost(args.documents, args.url, args.repeats)
        if args.what == "cost"
        else walk(args.documents, args.url, every=args.every)
    )
    result |= {"at": began.isoformat(timespec="seconds"), "load_average": [round(x, 1) for x in load_avg]}
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
