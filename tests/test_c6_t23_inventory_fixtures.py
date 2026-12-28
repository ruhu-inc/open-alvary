"""S2 M7 step 6 (AR23, C6-T23): the queue is served from a verified inventory generation.

The oracle: two fresh instances give the same complete order, the same as one computed independently
from the manifests; pages put together give that order once each; manifest order does not matter; and
serving a page reads no collection file. Then AR23: a partial, corrupt or changing manifest, a removed
reading and a duplicated ID neither delete documents nor pass as current. Then Antigravity's findings on
5a97ab0b (F1-F10), each named in its test.
"""

import builtins
import json
import pathlib
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from workbench import content, queue
from workbench.app import create_app
from workbench.store import Store, connect, inventory_head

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
        said = instance(tmp_path, store).get("/api/queue").json()["inventory"]
        assert said.pop("checked_at")
        assert said == {"generation": 1, "state": "current", "duplicates": []}
    assert generations(store) == [(1, "verified")]


def test_a_refused_manifest_put_right_is_current_at_the_next_start(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    before = everything(instance(tmp_path, store))
    collection(place, entries[:6], "rw-test")
    assert instance(tmp_path, store).get("/api/queue").json()["inventory"]["state"] == "updating"
    collection(place, entries, "rw-test")
    client = instance(tmp_path, store)
    assert everything(client) == before
    said = client.get("/api/queue").json()["inventory"]
    assert said.pop("checked_at")
    assert said == {"generation": 1, "state": "current", "duplicates": []}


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


def test_a_manifest_that_changes_on_disk_while_it_is_read_is_not_exposed(tmp_path, monkeypatch):
    """F1: the watermark reads each manifest again from its file after the candidate is written."""
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, [*entries, entry(99)], "rw-test")  # a document added: a new generation to write
    library = content.Library(tmp_path / "first", tolerant=True)
    real = inventory._write_rows

    def edited_meanwhile(conn, rows):
        real(conn, rows)
        collection(place, [*entries, entry(99), entry(98)], "rw-test")  # someone saves the manifest again

    monkeypatch.setattr(inventory, "_write_rows", edited_meanwhile)
    status = inventory.refresh(store, library)
    assert (status.generation, status.state) == (1, "updating")
    assert any("changed while it was read" in why for why in status.reasons)
    assert generations(store) == [(1, "verified"), (2, "refused")]


def test_a_changed_work_mapping_is_a_new_generation(tmp_path, monkeypatch):
    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    moved = [dict(e, work="rw-work-999") if e["id"] == entries[-1]["id"] else e for e in entries]
    collection(place, moved, "rw-test")
    body = instance(tmp_path, store).get("/api/queue").json()
    checked = datetime.fromisoformat(body["inventory"].pop("checked_at"))
    assert timedelta(0) <= datetime.now(UTC) - checked < timedelta(minutes=5)  # found right at this start
    assert body["inventory"] == {"generation": 2, "state": "current", "duplicates": []}


def test_a_first_start_on_a_corrupt_manifest_says_it_is_updating(tmp_path, monkeypatch):
    store, place, _entries = world(tmp_path, monkeypatch)
    (place / "manifest.json").write_text("{not json")
    body = instance(tmp_path, store).get("/api/queue").json()
    assert body["inventory"] == {
        "generation": None,
        "state": "updating",
        "duplicates": [],
        "checked_at": None,
    }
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
    """F5: the head moves only from the generation it was checked against, on SQLite as on PostgreSQL."""
    from sqlalchemy import insert, update

    from workbench import inventory
    from workbench.store import inventory_generation, inventory_head

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)  # generation 1
    collection(place, entries[:-1], "rw-test")
    library = content.Library(tmp_path / "first", tolerant=True)
    real = inventory.changed_since_read

    def another_copy_moves_the_head(lib, sources):
        with store.engine.begin() as other:
            moved = other.execute(
                insert(inventory_generation).values(
                    state="verified", started_at=datetime.now(UTC), sources={}, digest="theirs", reasons=[]
                )
            ).inserted_primary_key[0]
            other.execute(update(inventory_head).values(generation=moved))
        return real(lib, sources)

    monkeypatch.setattr(inventory, "changed_since_read", another_copy_moves_the_head)
    mine = inventory.refresh(store, library)
    assert (mine.generation, mine.state) == (3, "updating")  # never overwritten by this copy
    assert generations(store) == [(1, "verified"), (2, "refused"), (3, "verified")]


class FakeBucket:
    """A corpus-store bucket in memory (ingestion.corpus_store's get and list), which can go away."""

    def __init__(self, files: dict[str, bytes]):
        self.files, self.down = files, False

    def get(self, name: str) -> bytes:
        if self.down:
            raise ConnectionError("the bucket is out of reach")
        return self.files[name]

    def exists(self, name: str) -> bool:
        if self.down:
            raise ConnectionError("the bucket is out of reach")
        return name in self.files

    def list(self, prefix: str):
        if self.down:
            raise ConnectionError("the bucket is out of reach")
        return [name for name in self.files if name.startswith(prefix)]


def remote_world(tmp_path, monkeypatch):
    entries = [entry(n) for n in range(8)]
    bucket = FakeBucket({"rw/manifest.json": json.dumps({"jurisdiction": "rw", "collection": "rw-remote",
                                                          "documents": entries}).encode()})  # fmt: skip
    for e in entries:
        bucket.files[f"rw/{e['id']}.reading.json"] = json.dumps(READING).encode()
        bucket.files[f"rw/{e['id']}.document.json"] = json.dumps({"id": e["id"]}).encode()
    monkeypatch.setattr(content, "_store", lambda name: bucket)
    monkeypatch.setenv("ALVARY_REVIEW_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", "gs://open-alvary-test/rw/")
    (tmp_path / "first").mkdir(exist_ok=True)
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    store.add_operator(REVIEWER, "Reviewer", {"reviewer"})
    return store, bucket, entries


def test_a_bucket_out_of_reach_keeps_its_documents_with_their_bucket(tmp_path, monkeypatch):
    """F2: a remote collection that cannot be read is served from the head with its bucket, so a reading
    already fetched is found in the cache and the original is still known to be in the bucket."""
    store, bucket, entries = remote_world(tmp_path, monkeypatch)
    first = instance(tmp_path, store)
    before = everything(first)
    doc = entries[0]["id"]
    content.Library(tmp_path / "first", tolerant=True).reading(doc)  # fetched into the cache
    bucket.down = True
    library = content.Library(tmp_path / "first", tolerant=True)
    client = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"
    assert everything(client) == before
    assert library.has_original(doc)  # its bucket is known: the original is there by design
    assert library.manifest_for(doc)["_remote"]["bucket"] == "open-alvary-test"
    assert library._here(doc, ".reading.json").exists()  # the reading fetched before is found, not fetched


def test_a_first_collection_mirrored_from_a_bucket_out_of_reach_does_not_stop_the_start(
    tmp_path, monkeypatch
):
    """F2: ALVARY_REVIEW_STAGING naming a bucket: its mirror failing is an unreadable collection."""
    store, bucket, _entries = remote_world(tmp_path, monkeypatch)
    bucket.down = True
    library = content.Library("gs://open-alvary-test/first/", tolerant=True)
    assert [place for place, _s, _w in library.unreadable][0] == "gs://open-alvary-test/first/"
    try:
        content.Library("gs://open-alvary-test/first/")
    except ConnectionError:
        pass
    else:
        raise AssertionError("a strict library must still fail on it")


def test_a_collection_left_out_of_the_settings_keeps_its_documents(tmp_path, monkeypatch):
    """F3: every document of a collection leaving is refused, and the head's documents are served from
    where the head recorded them."""
    store, place, entries = world(tmp_path, monkeypatch)
    other = collection(tmp_path / "rw-2", [entry(n) for n in range(100, 112)], "rw-second")
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", f"{place}:{other}")
    before = everything(instance(tmp_path, store))
    assert len({i for i, *_ in before}) == 36
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", str(place))  # the second left out
    library = content.Library(tmp_path / "first", tolerant=True)
    client = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"
    assert everything(client) == before
    assert library.reading("rw-doc-105")["pages"]


def test_an_emptied_small_collection_is_refused(tmp_path, monkeypatch):
    """F4: five documents leaving of five is not within MAX_REMOVED_FLOOR."""
    store, place, entries = world(tmp_path, monkeypatch, count=5)
    before = everything(instance(tmp_path, store))
    collection(place, [], "rw-test")
    client = instance(tmp_path, store)
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"
    assert everything(client) == before


def test_a_long_collection_folder_fits(tmp_path, monkeypatch):
    """F6: a collection's key is its folder: a long one (a bucket's cache folder) is stored whole."""
    deep = tmp_path.joinpath(*(["a-rather-long-folder-name"] * 10))
    deep.mkdir(parents=True)
    store, _place, _entries = world(deep, monkeypatch)
    assert len(str(deep / "rw")) > 235
    assert instance(deep, store).get("/api/queue").json()["inventory"]["state"] == "current"


def test_copies_starting_first_at_once_leave_no_generation_building(tmp_path, monkeypatch):
    """F7: the copy whose first head loses the race marks its generation refused."""
    from workbench import inventory

    store, _place, _entries = world(tmp_path, monkeypatch)
    real, other = inventory.changed_since_read, []

    def first_meanwhile(lib, sources):
        if not other:
            other.append(None)
            other[0] = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
        return real(lib, sources)

    monkeypatch.setattr(inventory, "changed_since_read", first_meanwhile)
    mine = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
    assert other[0].state == mine.state == "current" and other[0].generation == mine.generation
    assert "building" not in [state for _, state in generations(store)]


def test_a_document_one_collection_lists_unread_opens_from_the_one_that_read_it(tmp_path, monkeypatch):
    """F8: the copy served is the one with its reading, whatever order the collections come in."""
    store, place, entries = world(tmp_path, monkeypatch)
    unread = tmp_path / "rw-0"
    unread.mkdir()
    listed = [entries[3], entry(200)]  # rw-doc-003 listed here without its reading; one more with it
    (unread / "manifest.json").write_text(
        json.dumps({"jurisdiction": "rw", "collection": "rw-0", "documents": listed})
    )
    (unread / "rw-doc-200.reading.json").write_text(json.dumps(READING))
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", f"{unread}:{place}")
    library = content.Library(tmp_path / "first", tolerant=True)
    client = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    assert client.get("/api/queue").json()["inventory"]["duplicates"] == ["rw-doc-003"]
    assert library.staging_for("rw-doc-003") == place and library.reading("rw-doc-003")["pages"]
    assert [d["id"] for d in library.documents()].count("rw-doc-003") == 1


def test_the_queue_page_says_it_is_updating_rather_than_nothing_waiting():
    """F9: the work queue shows the inventory's state."""
    script = (pathlib.Path(content.__file__).parent / "static" / "app.js").read_text()
    view = script.split("async function queueView()")[1].split("\nasync function ")[0]
    assert 'data.inventory.state === "updating"' in view
    assert (
        "The list of documents is updating" in view and 'updating ? "Updating…" : "Nothing waiting."' in view
    )


def test_a_generation_not_written_whole_is_refused(tmp_path, monkeypatch):
    """F10 (M2): the head moves only to a generation whose rows are all there."""
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, [*entries, entry(99)], "rw-test")
    real = inventory._write_rows
    monkeypatch.setattr(inventory, "_write_rows", lambda conn, rows: real(conn, rows[:-2]))
    status = inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
    assert (status.generation, status.state) == (1, "updating")
    assert generations(store) == [(1, "verified"), (2, "refused")]


def test_a_library_is_strict_unless_asked(tmp_path, monkeypatch):
    """F10 (M6): publishing and the tools build it strict: a corrupt manifest stops them."""
    _store, place, _entries = world(tmp_path, monkeypatch)
    (place / "manifest.json").write_text("{not json")
    try:
        content.Library(tmp_path / "first")
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("a strict library read a corrupt manifest")


def test_a_refused_start_reports_the_duplicates_it_serves(tmp_path, monkeypatch):
    """F10: refused, the duplicates said are the served head's, not the candidate's."""
    store, place, entries = world(tmp_path, monkeypatch)
    other = collection(tmp_path / "rw-2", [entries[-1]], "rw-second")
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", f"{place}:{other}")
    assert instance(tmp_path, store).get("/api/queue").json()["inventory"]["duplicates"] == [
        entries[-1]["id"]
    ]
    collection(other, [entries[-1], entries[-2]], "rw-second")
    (place / "manifest.json").write_text("{not json")
    with store.engine.connect() as conn:
        exposed = conn.scalar(select(inventory_head.c.exposed_at))
    body = instance(tmp_path, store).get("/api/queue").json()["inventory"]
    # Not checked now: when the list still served was made the one in use.
    assert datetime.fromisoformat(body.pop("checked_at")) == exposed
    assert body == {"generation": 1, "state": "updating", "duplicates": [entries[-1]["id"]]}


def test_a_document_two_collections_read_opens_from_the_one_the_head_chose(tmp_path, monkeypatch):
    """F8: listing, files and the queue agree on one copy: the first collection with its reading."""
    store, place, entries = world(tmp_path, monkeypatch)
    first = collection(tmp_path / "rw-0", [dict(entries[3], title="First copy")], "rw-0")
    monkeypatch.setenv("ALVARY_REVIEW_COLLECTIONS", f"{first}:{place}")
    library = content.Library(tmp_path / "first", tolerant=True)
    client = TestClient(create_app(store, library, dev_login=True), base_url="http://127.0.0.1")
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
    assert client.get("/api/queue").json()["inventory"]["duplicates"] == ["rw-doc-003"]
    assert library.staging_for("rw-doc-003") == first
    assert library.listed("rw-doc-003")["title"] == "First copy"
    assert [d["id"] for d in library.documents()].count("rw-doc-003") == 1


def test_a_header_edit_while_the_manifest_is_read_is_caught_too(tmp_path, monkeypatch):
    """AG-M7S6AF-01: the watermark compares what a manifest says besides its documents as well."""
    from workbench import inventory

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, [*entries, entry(99)], "rw-test")
    library = content.Library(tmp_path / "first", tolerant=True)
    real = inventory._write_rows

    def header_edited(conn, rows):
        real(conn, rows)
        manifest = json.loads((place / "manifest.json").read_text())
        (place / "manifest.json").write_text(json.dumps(manifest | {"objects": "moved/"}))

    monkeypatch.setattr(inventory, "_write_rows", header_edited)
    status = inventory.refresh(store, library)
    assert status.state == "updating" and any("changed while it was read" in why for why in status.reasons)


def test_a_failure_while_writing_is_recorded_as_that_failure(tmp_path, monkeypatch):
    """AG-M7S6AF-02: a generation that fails while being written says so, not that it lost a race."""
    from sqlalchemy import select

    from workbench import inventory
    from workbench.store import inventory_generation

    store, place, entries = world(tmp_path, monkeypatch)
    instance(tmp_path, store)
    collection(place, [*entries, entry(99)], "rw-test")

    def broken(conn, rows):
        raise OSError("disk full")

    monkeypatch.setattr(inventory, "_write_rows", broken)
    try:
        inventory.refresh(store, content.Library(tmp_path / "first", tolerant=True))
    except OSError:
        pass
    with store.engine.connect() as conn:
        state, reasons = conn.execute(
            select(inventory_generation.c.state, inventory_generation.c.reasons).order_by(
                inventory_generation.c.id.desc()
            )
        ).first()
    assert state == "refused" and reasons == ["it failed while being written (OSError)"]
