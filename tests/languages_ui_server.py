"""Only a disposable developer exercise: a made-up law in two languages, one version an article short."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import uvicorn
from test_workbench import ACT, reading, rwanda_collection

from workbench import content
from workbench.app import create_app
from workbench.store import Store, connect

WORDS = {
    "en": [
        ("Article One: Purpose", "This Law governs examples."),
        ("Article 2: Fees", "A fee is payable in June."),
        ("Article 3: Commencement", "This Law comes into force on its publication."),
    ],
    "fr": [
        ("Article premier : Objet", "La présente loi régit les exemples."),
        ("Article 3 : Entrée en vigueur", "La présente loi entre en vigueur à sa publication."),
    ],
}

if __name__ == "__main__":
    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        root = Path(tmp)
        rwanda_collection(root / "rw", patch)
        manifest = json.loads((root / "rw" / "manifest.json").read_text())
        for document in manifest["documents"]:
            document["versions"] = {language: f"rw-law-009-2026-{language}" for language in WORDS}
            path = root / "rw" / f"{document['id']}.reading.json"
            read = json.loads(path.read_text())
            read["pages"][0]["nodes"] = [
                node
                for heading, words in WORDS[document["language"]]
                for node in (
                    {"kind": "heading", "level": "heading-3", "text": heading, "page": 3},
                    {"kind": "paragraph", "text": words, "page": 3},
                )
            ]
            path.write_text(json.dumps(read))
        (root / "rw" / "manifest.json").write_text(json.dumps(manifest))
        (root / f"{ACT}.reading.json").write_text(json.dumps(reading()))
        store = Store(connect(f"sqlite:///{root / 'workbench.db'}"))
        store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
        uvicorn.run(
            create_app(store, content.Library(root), None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49798")),
        )
