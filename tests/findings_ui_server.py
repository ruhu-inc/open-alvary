"""Only a disposable developer exercise: a judgment with two confirmed citations, to try the findings
and "What it decided" screens by hand (court register: the invented xx). Sign in at /auth/dev as reviewer@, approver@ or advocate@example.org."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from test_citations import CITING, case_law
from test_workbench_citations import signed_in, world
from test_workbench_findings import cited

from api.store import Store, metadata
from operations import citations
from workbench.app import create_app

if __name__ == "__main__":
    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        fixture = world.__wrapped__(Path(tmp), patch)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        metadata.create_all(engine)
        catalogue = Store(engine)
        case_law(catalogue)
        with catalogue.engine.begin() as conn:
            proposed = citations.propose(conn, CITING)
        cited(fixture, proposed)
        assert signed_in(fixture, "reviewer@example.org").get(f"/api/documents/{CITING}/findings").is_success
        import json

        from test_courts import register

        from api import courts

        books = Path(tmp) / "courts"
        books.mkdir()
        (books / "xx.json").write_text(json.dumps(register()))
        patch.setattr(courts, "COURTS", books)
        store, library = fixture
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49793")),
        )
