"""Only a disposable developer exercise, with a synthetic two-page reading."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import test_workbench as forms
import uvicorn
from test_reading_choice import sibling
from test_structure_editing import ready
from test_workbench import ACT, world

from workbench.app import create_app
from workbench.store import work_claim

if __name__ == "__main__":
    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        fixture = world.__wrapped__(Path(tmp), patch)
        store, library = fixture
        ready(fixture, patch)
        other, _ = sibling(fixture, Path(tmp), patch)
        with patch.context() as setup:
            setup.delenv("ALVARY_REVIEW_CLAIMS")
            setup.setattr(forms, "ACT", other)
            editor = forms.signed_in(fixture, "reviewer@example.org")
            assert forms.save(
                editor, resolutions={forms.flag_id(): {"decision": "use_check", "reader": "mineru"}}
            ).is_success
            assert forms.save(
                editor, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}]
            ).is_success
            assert forms.approve(forms.signed_in(fixture, "approver@example.org")).is_success
        patch.setenv("ALVARY_READING_CHOICE_WORKS", ACT)
        with store.engine.begin() as db:
            db.execute(work_claim.delete().where(work_claim.c.work_id == ACT))
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49791")),
        )
