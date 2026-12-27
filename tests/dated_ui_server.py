"""Local only. Serve synthetic reviewed editions through the real site API."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
import uvicorn
from sqlalchemy import create_engine
from test_dated_reading import editions

from api.store import Store
from scripts.record_page_local import metadata, serve_site


@contextmanager
def catalogue(folder):
    if sys.argv[1:] == ["--postgres"]:
        from postgres_support import database, migrate, validated_test_url

        with database(validated_test_url(), "test_" + uuid4().hex) as (engine, _):
            migrate(engine)
            yield Store(engine)
    elif not sys.argv[1:]:
        engine = create_engine(f"sqlite:///{folder}/test.db", connect_args={"check_same_thread": False})
        try:
            metadata.create_all(engine)
            yield Store(engine)
        finally:
            engine.dispose()
    else:
        raise SystemExit("Use --postgres or no arguments")


if __name__ == "__main__":
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch, catalogue(folder) as store:
        create, _ = editions.__wrapped__(store, Path(folder), patch)
        uvicorn.run(serve_site(create().app), host="127.0.0.1", port=int(os.environ.get("UI_PORT", "49792")))
