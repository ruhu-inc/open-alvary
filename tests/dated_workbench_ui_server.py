"""Local only. A throwaway workbench for the Wording by date screens: one made-up work in two approved,
public editions, and made-up accounts (reviewer@, approver@ and agent@example.org; sign in at /auth/dev)."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import uvicorn
from test_workbench import ACT, reading
from test_workbench_dated import LATER, edition

from workbench import content
from workbench.app import create_app
from workbench.store import Store, connect

if __name__ == "__main__":
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        root = Path(folder)
        (root / f"{ACT}.reading.json").write_text(json.dumps(reading()))
        store = Store(connect(f"sqlite:///{root / 'workbench.db'}"))
        store.add_operator("reviewer@example.org", "Rita Reviewer", {"reviewer"})
        store.add_operator("approver@example.org", "Ade Approver", {"reviewer", "approver"})
        store.add_operator("agent@example.org", "Review agent", {"reviewer"}, agent=True)
        library = content.Library(root)
        image = root / "page.jpg"
        image.write_bytes(b"\xff\xd8\xff\xd9")
        patch.setattr(library, "image", lambda act_id, page: image)
        world = (store, library)
        edition(world, root, patch, ACT, "1. Accounts prepared under section 199 of this Act.")
        edition(world, root, patch, LATER, "1. Accounts prepared under section 200 of this Act.")
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49793")),
        )
