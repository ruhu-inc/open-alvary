"""Local only. A throwaway workbench for comparing two records or two courts: made-up records and made-up
accounts (reviewer@, approver@example.org; sign in at /auth/dev)."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from pytest import MonkeyPatch
from test_workbench_identity import RECORDS, REGISTERS, library_of

from workbench import identity
from workbench.app import create_app
from workbench.store import Store, connect

if __name__ == "__main__":
    with TemporaryDirectory() as folder, MonkeyPatch.context() as patch:
        patch.setattr(identity, "_registers", lambda: REGISTERS)
        store = Store(connect(f"sqlite:///{Path(folder) / 'workbench.db'}"))
        for name, roles in (("reviewer", {"reviewer"}), ("approver", {"reviewer", "approver"})):
            store.add_operator(f"{name}@example.org", name.capitalize(), roles)
        library = library_of(Path(folder), patch, RECORDS)
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49798")),
            log_level="warning",
        )
