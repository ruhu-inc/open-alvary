"""Each worked-on document's summary, page tasks and place in publishing, kept in the review database between copies of the workbench.

A new copy used to open every document anyone had worked on before its lists were ready: 912 seconds for 55,322
documents on 30 December 2026, most of it after the copy had begun taking visitors, when it has little processor of
its own. A summary is now kept with a key of all it was made from, and a copy that finds the same key uses it as it
is. A release changes the code, so its summaries are made again; until each is, the lists show the one the earlier
code made from the same review, and a document's own page is always worked out afresh.

Nothing is decided from what is kept: an approval, a claim and a save each read the document itself.
"""

import hashlib
import json
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from workbench import routing

ROOT = Path(__file__).resolve().parents[1]
CODE = ("workbench", "schema", "ingestion", "rights", "api")
SETTINGS = (  # what a summary depends on besides the documents and their review
    "ALVARY_REVIEW_STATUS_GATE",
    "ALVARY_STRUCTURE_EDIT_DOCUMENTS",
    "ALVARY_READING_CHOICE_WORKS",
    routing.SALT_ENV,
)
SHAPE = 1  # raise it when a summary's or a task's fields change: one of another shape is never shown


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@lru_cache(maxsize=1)
def code() -> str:
    """A digest of the code that makes a summary."""
    found = hashlib.sha256()
    for path in sorted(p for folder in CODE for p in (ROOT / folder).rglob("*.py")):
        found.update(f"{path.relative_to(ROOT)}\0".encode() + path.read_bytes() + b"\0")
    return found.hexdigest()


def settings() -> str:
    policy = routing.POLICY.read_text() if routing.POLICY.exists() else None
    return _digest([policy, *(os.environ.get(name) for name in SETTINGS)])


class Kept:
    """What the review database holds when this copy starts, read once, and what it adds."""

    def __init__(self, store, library):
        self.store, self.library = store, library
        self._found: dict[str, tuple[str, str, dict]] | None = None
        self._settings = settings()
        self._headers: dict[int, str] = {}

    def key(self, document: dict, stamp: tuple) -> str:
        """All a document's summary is made from but the code: its review (the stamps), its entry in the
        collection, where its reading is, what its collection says of itself, and the settings."""
        act_id = document["id"]
        manifest, place = self.library.manifest_for(act_id), self.library.staging_for(act_id)
        if id(manifest) not in self._headers:
            self._headers[id(manifest)] = _digest({k: v for k, v in manifest.items() if k != "documents"})
        reading = None
        if not manifest.get("_remote"):  # a folder's files can be written again in place; a bucket's are not
            for suffix in (".reading.json", ".document.json"):
                path = Path(place) / f"{act_id}{suffix}"
                found = path.stat() if path.exists() else None
                reading = [reading, found and [found.st_mtime_ns, found.st_size]]
        return _digest([stamp, document, str(place), self._headers[id(manifest)], reading, self._settings])

    def take(self, document: dict, stamp: tuple) -> tuple[dict, list[dict], list | None, bool] | None:
        """The summary, tasks and place in publishing kept for a document as its review now stands, and whether
        this very code made them; None where there are none."""
        if self._found is None:
            try:
                self._found = self.store.kept_summaries(SHAPE)
            except Exception as error:  # noqa: BLE001 - only a help: without it they are made again
                print(f"Kept summaries not read ({type(error).__name__})", flush=True)
                self._found = {}
        found = self._found.pop(document["id"], None)
        if found is None or found[0] != self.key(document, stamp):
            return None
        _, made_by, body = found
        tasks = [_task(t, datetime.fromisoformat) for t in body["tasks"]]
        return body["row"], tasks, body.get("place"), made_by == code()

    def add(self, made: list[tuple[dict, tuple, dict, list[dict], list | None]]) -> None:
        """Keep these: (document, stamp, summary, tasks, place). One that would not come back the same is left out."""
        rows = []
        for document, stamp, row, tasks, place in made:
            body = {"row": row, "tasks": [_task(t, datetime.isoformat) for t in tasks], "place": place}
            try:
                same = json.loads(json.dumps(body))
                back = [_task(t, datetime.fromisoformat) for t in same["tasks"]]
            except (TypeError, ValueError):
                continue
            if same["row"] == row and back == tasks and same["place"] == place:
                rows.append(
                    {"act_id": document["id"], "key": self.key(document, stamp), "code": code(), "body": body}
                )
        try:
            self.store.keep_summaries(rows, SHAPE)
        except Exception as error:  # noqa: BLE001 - the lists are made all the same
            print(f"Summaries not kept ({type(error).__name__})", flush=True)


def _task(task: dict, change) -> dict:
    return {**task, "since": change(task["since"])} if task.get("since") else task
