"""S2 M7 step 6 (AR23, C6-T23): the queue is served from a verified inventory generation.

The oracle: two fresh instances give the same complete order, the same as one computed independently
from the manifests; pages put together give that order once each; manifest order does not matter; and
serving a page reads no collection file. Then AR23: a partial, corrupt or changing manifest, a removed
reading and a duplicated ID neither delete documents nor pass as current (strict xfails until step 6).
"""

import builtins
import json
import pathlib

from fastapi.testclient import TestClient

from workbench import content, queue
from workbench.app import create_app
from workbench.store import Store, connect

REVIEWER = "reviewer@example.org"
READING = {
    "input_sha256": "a" * 64, "primary": "test-reader", "checks": [],
    "summary": {"pages": 1, "missing_checks": []},
    "pages": [{"page": 1, "text": "Article 1.", "flags": [],
               "nodes": [{"kind": "paragraph", "text": "Article 1.", "bbox": [0, 0, 1, 1]}]}],
}  # fmt: skip
KINDS = ("constitution", "organic_law", "law", "ministerial_order", "decree")


def entry(n: int) -> dict:
    """A manifest entry: kinds, years and works mixed, two language versions sharing some works, and
    titles that repeat, so ties are decided by identity."""
    return {
        "id": f"rw-doc-{n:03d}",
        "work": f"rw-work-{n // 2:03d}",
        "jurisdiction": "rw",
        "language": ("en", "fr")[n % 2],
        "type": KINDS[n % len(KINDS)],
        "title": f"Law {n % 4}",
        "year": 2000 + n % 7,
        "page_count": 1 + n % 3,
    }


def collection(path: pathlib.Path, entries: list[dict], name: str) -> pathlib.Path:
    path.mkdir(exist_ok=True)
    manifest = {"jurisdiction": "rw", "collection": name, "documents": entries}
    (path / "manifest.json").write_text(json.dumps(manifest))
    for document in entries:
        (path / f"{document['id']}.reading.json").write_text(json.dumps(READING))
    return path


def world(tmp_path, monkeypatch, count=24, url=None):
    entries = [entry(n) for n in range(count)]
    place = collection(tmp_path / "rw", entries, "rw-test")
    (tmp_path / "first").mkdir(exist_ok=True)  # the shipped first collection: none of its readings here
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(place))
    store = Store(connect(url or f"sqlite:///{tmp_path / 'review.db'}"))
    store.add_operator(REVIEWER, "Reviewer", {"reviewer"})
    for document in entries[:5]:  # worked on: they come first
        store.save_page(document["id"], 1, 0, REVIEWER, reading_sha256="a" * 64,
                        units=[{"kind": "paragraph", "text": "Article 1."}], status="needs_attention",
                        resolutions={})  # fmt: skip
    return store, place, entries


def instance(tmp_path, store) -> TestClient:
    """A fresh instance: a new library read from the manifests and a new app with empty caches."""
    library = content.Library(tmp_path / "first", tolerant=True)
    client = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    return client


def everything(client: TestClient, page=7) -> list[tuple]:
    """The whole ordered queue, read page by page."""
    found, offset = [], 0
    while True:
        body = client.get("/api/queue", params={"offset": offset, "limit": page}).json()
        found += [(t["id"], t["kind"], t["priority"], tuple(t.get("pages") or ())) for t in body["tasks"]]
        offset += page
        if offset >= body["total"]:
            return found


def independent(entries: list[dict], worked: set[str]) -> list[str]:
    """The documents nobody has opened, in the order computed from the manifest alone (queue.importance),
    after those worked on."""
    fresh = sorted((e for e in entries if e["id"] not in worked), key=queue.importance)
    return [e["id"] for e in fresh]


def test_two_fresh_instances_give_the_complete_order_an_independent_inventory_gives(tmp_path, monkeypatch):
    store, _place, entries = world(tmp_path, monkeypatch)
    first, second = everything(instance(tmp_path, store)), everything(instance(tmp_path, store))
    assert first == second
    worked = {e["id"] for e in entries[:5]}
    assert [i for i, *_ in first[: len(first) - (len(entries) - 5)] if i in worked]
    assert [i for i, *_ in first if i not in worked] == independent(entries, worked)
    assert len(first) == len(set(first))  # pages put together: each task once


def test_manifest_order_does_not_change_the_queue(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    collection(place, list(reversed(entries)), "rw-test")
    assert everything(instance(tmp_path, store)) == before


def test_a_queue_page_reads_no_collection_file(tmp_path, monkeypatch):
    store, place, _entries = world(tmp_path, monkeypatch)
    client = instance(tmp_path, store)
    client.get("/api/queue")  # the first request builds what is kept
    touched = []
    real_open, real_stat = builtins.open, pathlib.Path.stat

    def watch_open(file, *args, **kwargs):
        if str(place) in str(file):
            touched.append(str(file))
        return real_open(file, *args, **kwargs)

    def watch_stat(self, *args, **kwargs):
        if str(place) in str(self):
            touched.append(str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", watch_open)
    monkeypatch.setattr(pathlib.Path, "stat", watch_stat)
    everything(client)
    assert touched == []
    content.Library(tmp_path / "first")  # the watch sees a read: a restart reads every reading's file
    assert touched


def test_a_partial_manifest_neither_drops_documents_nor_passes_as_current(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    collection(place, entries[: len(entries) // 2], "rw-test")  # a truncated manifest, still valid JSON
    client = instance(tmp_path, store)
    body = client.get("/api/queue", params={"limit": 500}).json()
    assert everything(client) == before
    assert body["inventory"]["state"] == "updating"


def test_a_removed_reading_is_not_a_deletion_until_a_verified_generation_says_so(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    (place / f"{entries[-1]['id']}.reading.json").unlink()
    client = instance(tmp_path, store)
    assert everything(client) == before
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"


def test_a_corrupt_manifest_restarts_on_the_last_verified_generation(tmp_path, monkeypatch):
    store, place, _entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    (place / "manifest.json").write_text("{not json")
    client = instance(tmp_path, store)  # today: JSONDecodeError, the instance does not start
    assert everything(client) == before
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"


def test_a_document_id_in_two_collections_is_one_document_and_is_reported(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    other = collection(tmp_path / "rw-2", [entries[-1]], "rw-second")
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", f"{place}:{other}")
    client = instance(tmp_path, store)
    ids = [i for i, *_ in everything(client)]
    assert ids.count(entries[-1]["id"]) == 1  # today: listed twice
    assert entries[-1]["id"] in client.get("/api/queue").json()["inventory"]["duplicates"]


def generations(store) -> list[tuple[int, str]]:
    from sqlalchemy import select

    from workbench.store import inventory_generation

    with store.engine.connect() as conn:
        return [
            tuple(r) for r in conn.execute(select(inventory_generation.c.id, inventory_generation.c.state))
        ]


def test_a_restart_with_nothing_changed_writes_no_generation(tmp_path, monkeypatch):
    store, _place, _entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    assert generations(store) == [(1, "verified")]
    for _ in range(3):
        assert instance(tmp_path, store).get("/api/queue").json()["inventory"] == {
            "generation": 1, "state": "current", "duplicates": []
        }  # fmt: skip
    assert generations(store) == [(1, "verified")]


def test_a_refused_manifest_put_right_is_current_at_the_next_start(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    collection(place, entries[:6], "rw-test")
    assert instance(tmp_path, store).get("/api/queue").json()["inventory"]["state"] == "updating"
    collection(place, entries, "rw-test")
    client = instance(tmp_path, store)
    assert everything(client) == before
    assert client.get("/api/queue").json()["inventory"] == {
        "generation": 1,
        "state": "current",
        "duplicates": [],
    }


def test_a_few_documents_leaving_is_a_new_generation_with_their_tombstones(tmp_path, monkeypatch):
    from sqlalchemy import select

    from workbench.store import inventory_document

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, entries[:-2], "rw-test")  # two leave: within MAX_REMOVED_FLOOR
    client = instance(tmp_path, store)
    assert client.get("/api/queue").json()["inventory"]["state"] == "current"
    ids = {i for i, *_ in everything(client)}
    assert entries[-1]["id"] not in ids and entries[-3]["id"] in ids
    with store.engine.connect() as conn:
        gone = conn.execute(
            select(inventory_document.c.document_id).where(
                inventory_document.c.generation == 2, inventory_document.c.tombstone.is_(True)
            )
        ).scalars()
        assert sorted(gone) == sorted(e["id"] for e in entries[-2:])


def test_an_operator_allows_a_large_removal_by_its_count(tmp_path, monkeypatch):
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, entries[:6], "rw-test")
    library = content.Library(tmp_path / "first", tolerant=True)
    assert inventory.refresh(store, library, allow_removals=17).state == "updating"  # one fewer than leave
    assert inventory.refresh(store, library, allow_removals=18).state == "current"
    assert len(everything(instance(tmp_path, store))) == 6


def test_a_manifest_that_changes_while_it_is_read_is_not_exposed(tmp_path, monkeypatch):
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    library = content.Library(tmp_path / "first", tolerant=True)
    library.collections[-1][0]["documents"].append(entry(99))
    (place / "rw-doc-099.reading.json").write_text(json.dumps(READING))
    real, reads = inventory.candidate, []

    def changing(lib, head, allow=0):
        reads.append(1)
        if len(reads) == 2:  # someone edits the manifest between the two reads
            lib.collections[-1][0]["documents"].append(entry(98))
            (place / "rw-doc-098.reading.json").write_text(json.dumps(READING))
        return real(lib, head, allow)

    monkeypatch.setattr(inventory, "candidate", changing)
    status = inventory.refresh(store, library)
    assert status.state == "updating" and "a manifest changed while it was read" in status.reasons
    assert generations(store)[-1][1] == "refused"


def test_a_changed_work_mapping_is_a_new_generation(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    moved = [dict(e, work="rw-work-999") if e["id"] == entries[-1]["id"] else e for e in entries]
    collection(place, moved, "rw-test")
    body = instance(tmp_path, store).get("/api/queue").json()
    assert body["inventory"] == {"generation": 2, "state": "current", "duplicates": []}


def test_a_first_start_on_a_corrupt_manifest_says_it_is_updating(tmp_path, monkeypatch):
    store, place, _entries = world(tmp_path, monkeypatch)
    (place / "manifest.json").write_text("{not json")
    body = instance(tmp_path, store).get("/api/queue").json()
    assert body["inventory"] == {"generation": None, "state": "updating", "duplicates": []}
    assert body["total"] == 0  # nothing verified to serve yet, and it says so


def test_two_instances_exposing_the_same_documents_at_once_agree(tmp_path, monkeypatch):
    from workbench import inventory

    store, _place, _entries = world(tmp_path, monkeypatch)
    real, other = inventory.candidate, []

    def meanwhile(lib, head, allow=0):
        if not other:  # a second copy starts and exposes while this one reads
            other.append(None)
            other[0] = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
        return real(lib, head, allow)

    monkeypatch.setattr(inventory, "candidate", meanwhile)
    mine = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
    assert other[0].state == mine.state == "current" and mine.generation == other[0].generation == 1
    assert generations(store) == [(1, "verified"), (2, "refused")]


def test_an_instance_overtaken_by_a_different_generation_serves_it_and_says_so(tmp_path, monkeypatch):
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)  # generation 1
    library = content.Library(tmp_path / "first", tolerant=True)  # reads all 24
    collection(place, entries[:-1], "rw-test")  # then one leaves, and another copy starts on that
    real, other = inventory.candidate, []

    def meanwhile(lib, head, allow=0):
        if not other:
            other.append(None)
            other[0] = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
        return real(lib, head, allow)

    monkeypatch.setattr(inventory, "candidate", meanwhile)
    mine = inventory.refresh(store, library)
    assert other[0] == inventory.Status(2, "current")
    assert (mine.generation, mine.state) == (2, "updating")  # never overwritten by an older reading
    assert [state for _, state in generations(store)] == ["verified", "verified"]
