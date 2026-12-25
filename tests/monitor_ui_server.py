"""Only a disposable developer exercise: the public site and the console over the seeded catalogue in a
throwaway PostgreSQL database, with a few changes recorded, to look at Monitor by hand: following a
record, a search made into a monitor, the inbox's cards and coverage note. No mail can go out. Needs
TEST_DATABASE_URL and a built site: ``python tests/monitor_ui_server.py DIST`` (the folder
``vite build --outDir DIST`` wrote). Sign in at /console/auth/dev with any test address."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
import uvicorn
from postgres_support import database, validated_test_url
from sqlalchemy import text
from test_postgres import migrate

from accounts.store import TIERS, Accounts
from api.service import create_service
from api.store import Store, seed
from rights.database import PolicyNamespace

PORT = 49795

if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        pytest.MonkeyPatch.context() as patch,
        database(validated_test_url(), "ui_" + uuid4().hex) as (engine, url),
    ):
        for name in ("PUBLIC_DOMAIN", "ALVARY_ADMISSION_CONFIG", "ALVARY_SITE_ADMISSION_CONFIG"):
            patch.delenv(name, raising=False)
        for name, value in (
            ("ALVARY_ACCOUNTS", "1"),
            ("ALVARY_CONSOLE_DEV_LOGIN", "1"),
            ("ALVARY_CONSOLE_CLIENT_ID", ""),
            ("RESEND_API_KEY", ""),  # no mail can go out
            ("ALVARY_CONSOLE_BASE_URL", f"http://127.0.0.1:{PORT}"),
            ("ALVARY_SITE_ORIGIN", f"http://127.0.0.1:{PORT}"),
        ):
            patch.setenv(name, value)
        migrate(engine)
        store = Store(engine)
        seed(store)  # the change log's baseline
        with engine.connect() as conn:
            accounts = Accounts(engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))
        accounts.set_tiers(json.loads(TIERS.read_text()))
        corpus = store.load()
        for source in corpus.sources[:3]:
            source.summary = (source.summary or "") + " (corrected)"
        store.save(corpus)
        print(f"Records: {', '.join('/sources/' + s.id for s in corpus.sources[:3])}", flush=True)
        uvicorn.run(
            create_service(store=store, releases=Path(tmp), frontend=Path(sys.argv[1])),
            host="127.0.0.1",
            port=PORT,
        )
