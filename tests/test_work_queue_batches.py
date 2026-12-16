"""The work queue reads its documents a hundred at a time and builds several at once, so a fresh
instance answers before the request timeout: the tasks are the ones each document gives on its own,
in the same order, kept until a document changes."""

from __future__ import annotations

from fastapi.testclient import TestClient
from test_two_level_components import _make_reading, _MiniLibrary

from schema.jurisdictions import registry as load_profiles
from workbench import app as wb_app
from workbench import queue
from workbench.review import Review
from workbench.store import Store, connect

REVIEWER = "reviewer@example.org"
# More than four, so the queue builds them several at once.
DOCS = [
    {
        "id": f"rw-law-{n:03d}-2024-en",
        "work": f"rw-law-{n:03d}-2024",
        "type": "law",
        "jurisdiction": "rw",
        "language": "en",
        "title": f"Law n° {n:03d}/2024",
    }
    for n in range(1, 8)
]


def _one_by_one(store: Store, library: _MiniLibrary) -> list[tuple]:
    """Each document's page tasks as the queue gave them before it read in batches."""
    review = Review(store, library, load_profiles())
    began = store.activity_began()
    out = []
    for document in library.documents():
        now = review.state(document)
        listed = {"id": document["id"], "title": document["title"], "type": "law", "year": None}
        for task in queue.page_tasks(
            {**document, **listed}, now["readiness"], now["latest"], began.get(document["id"])
        ):
            out.append((task["id"], task["kind"], task["priority"], task.get("pages")))
    return out


def _shown(found: dict) -> list[tuple]:
    return [
        (t["id"], t["kind"], t["priority"], t.get("pages")) for t in found["tasks"] if t["kind"] != "details"
    ]


def test_the_queue_built_in_batches_is_the_queue_built_one_by_one(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    library = _MiniLibrary(DOCS, {d["id"]: _make_reading(pages=3) for d in DOCS})
    store.add_operator(REVIEWER, "Reviewer", {"reviewer"})
    for document in DOCS[:3]:  # some worked on, some not
        page = {"kind": "paragraph", "text": "Article 1. Purpose."}
        store.save_page(
            document["id"],
            1,
            0,
            REVIEWER,
            reading_sha256="a" * 64,
            units=[page],
            status="checked",
            resolutions={},
        )
    client = TestClient(
        wb_app.create_app(store=store, library=library, dev_login=True), base_url="http://127.0.0.1"
    )
    assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200

    first = client.get("/api/queue", params={"limit": 500}).json()
    expected = _one_by_one(store, library)
    assert expected and sorted(_shown(first)) == sorted(t for t in expected if t[1] != "details")
    started = {t["id"] for t in first["tasks"] if t.get("started")}
    assert started == {d["id"] for d in DOCS[:3]}

    assert client.get("/api/queue", params={"limit": 500}).json() == first  # kept, unchanged

    page = {"kind": "paragraph", "text": "Article 2. Scope."}
    store.save_page(
        DOCS[4]["id"], 2, 0, REVIEWER, reading_sha256="a" * 64, units=[page], status="checked", resolutions={}
    )
    after = client.get("/api/queue", params={"limit": 500}).json()
    assert sorted(_shown(after)) == sorted(t for t in _one_by_one(store, library) if t[1] != "details")
    assert _shown(after) != _shown(first)  # the changed document was built again


def test_the_queue_is_ready_when_a_new_copy_takes_visitors(tmp_path, monkeypatch, capsys):
    """The first visit to the queue after a release read every worked-on document again and took two and a
    half minutes: the summaries built at start now give the queue's tasks from the same reading."""
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    library = _MiniLibrary(DOCS, {d["id"]: _make_reading(pages=3) for d in DOCS})
    store.add_operator(REVIEWER, "Reviewer", {"reviewer"})
    page = {"kind": "paragraph", "text": "Article 1. Purpose."}
    for document in DOCS[:3]:
        store.save_page(
            document["id"],
            1,
            0,
            REVIEWER,
            reading_sha256="a" * 64,
            units=[page],
            status="checked",
            resolutions={},
        )
    built: list[str] = []
    page_tasks = queue.page_tasks

    def counted(document, *rest):
        built.append(document["id"])
        return page_tasks(document, *rest)

    monkeypatch.setattr(queue, "page_tasks", counted)
    monkeypatch.setenv("ALVARY_REVIEW_WARM_SECONDS", "30")
    app = wb_app.create_app(store=store, library=library, dev_login=True)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert "Summaries ready: 7 documents" in capsys.readouterr().out
        at_start = list(built)
        assert {d["id"] for d in DOCS[:3]} <= set(at_start)
        worked_on = {d["id"] for d in DOCS[:3]}
        built.clear()
        assert client.post("/auth/dev", json={"email": REVIEWER}).status_code == 200
        found = client.get("/api/queue", params={"limit": 500}).json()
        assert {t["id"] for t in found["tasks"] if t.get("started")} == worked_on
        assert not worked_on & set(built)  # not read again

        # A saved page is read once, for the home page and the queue alike.
        built.clear()
        store.save_page(
            DOCS[0]["id"], 2, 0, REVIEWER, reading_sha256="a" * 64, units=[page], status="checked", resolutions={}
        )  # fmt: skip
        rows = client.get("/api/documents").json()["documents"]
        assert next(r["checked"] for r in rows if r["id"] == DOCS[0]["id"]) == 2
        client.get("/api/queue")
        assert built.count(DOCS[0]["id"]) == 1
