"""Local only. Serve a made-up Act with one divided and one joined provision through the real site API."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import uvicorn
from dated_ui_server import catalogue
from test_dated_reading import editions
from test_s4_split_and_merged import divided, joined, provisions

from scripts.record_page_local import serve_site

if __name__ == "__main__":
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch, catalogue(folder) as store:
        made = provisions.__wrapped__(store, editions.__wrapped__(store, Path(folder), patch))
        reviews = divided(made) + joined(made)
        app = made[0](lambda: reviews).app
        uvicorn.run(serve_site(app), host="127.0.0.1", port=int(os.environ.get("UI_PORT", "49792")))
