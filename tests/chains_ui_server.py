"""Local only. A throwaway workbench for changes whose main law is missing: a made-up amending Act of 2019
that names the law it amends, and that law, added under its own title with nothing linking the two. Made-up
accounts (reviewer@, approver@ and agent@example.org; sign in at /auth/dev)."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import uvicorn
from test_workbench import ACT, JPEG, node, reading

from workbench import content
from workbench.app import create_app
from workbench.store import Store, connect

MAIN = "ng-students-loans-act-2023"
TITLES = {ACT: "Example Levies (Amendment) Act, 2019", MAIN: "Example Levies Act"}
AMENDS = "The Example Levies Act, Cap. 12"
TEXTS = {
    ACT: ["1. Section 2 of the principal Act is replaced.", "2. Section 3A is inserted after section 3.",
          "3. This Act is the Example Levies (Amendment) Act."],
    MAIN: [f"{n}. Officers keep book number {n}." for n in range(1, 61)],
}  # fmt: skip


def document(root: Path, doc: str) -> None:
    made = reading()
    made["pages"] = made["pages"][:1]
    made["pages"][0] |= {"nodes": [node(t) for t in TEXTS[doc]], "text": "\n".join(TEXTS[doc]), "flags": []}
    (root / f"{doc}.reading.json").write_text(json.dumps(made))
    relations = [{"kind": "amends", "target": AMENDS}] if doc == ACT else []
    (root / f"{doc}.document.json").write_text(json.dumps({"title": TITLES[doc], "relations": relations}))


if __name__ == "__main__":
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        root = Path(folder)
        for doc in TITLES:
            document(root, doc)
        store = Store(connect(f"sqlite:///{root / 'workbench.db'}"))
        store.add_operator("reviewer@example.org", "Rita Reviewer", {"reviewer"})
        store.add_operator("approver@example.org", "Ade Approver", {"reviewer", "approver"})
        store.add_operator("agent@example.org", "Review agent", {"reviewer"}, agent=True)
        library = content.Library(root)
        for doc, title in TITLES.items():
            library._index[doc]["title"] = title
        image = root / "page.jpg"
        image.write_bytes(JPEG)
        patch.setattr(library, "image", lambda act_id, page: image)
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49795")),
        )
