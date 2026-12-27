"""Only a disposable developer exercise: the public site over an invented catalogue in a throwaway
PostgreSQL database, with two judgments, reviewed propositions and four findings, to look at a
judgment's page by hand. Needs TEST_DATABASE_URL and a built site: ``python tests/caselaw_ui_server.py
DIST`` (the folder ``vite build --outDir DIST`` wrote)."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
import uvicorn
from postgres_support import database, validated_test_url
from test_citations import CITED, CITING
from test_postgres import migrate
from test_postgres_s4_m9c_scoped import FOUR, put, stage_cases

from api.service import create_service
from api.store import Store

if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        pytest.MonkeyPatch.context() as patch,
        database(validated_test_url(), "ui_" + uuid4().hex) as (engine, _),
    ):
        for name in (
            "PUBLIC_DOMAIN",
            "ALVARY_ADMISSION_CONFIG",
            "ALVARY_SITE_ADMISSION_CONFIG",
            "ALVARY_ACCOUNTS",
        ):
            patch.delenv(name, raising=False)
        migrate(engine)
        store = Store(engine)
        stage_cases(store)
        put(store, *FOUR)
        print(f"Judgments: /sources/{CITED} and /sources/{CITING}", flush=True)
        uvicorn.run(
            create_service(store=store, releases=Path(tmp), frontend=Path(sys.argv[1])),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49794")),
        )
