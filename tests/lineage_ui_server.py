"""A private browser fixture. The database tests separately exercise real activation."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import test_workbench as forms
import uvicorn
from test_reading_choice import prepare
from test_workbench import ACT, world

from operations.publish import PublicationLog, approval_identity
from workbench.app import create_app

PORT = int(os.environ.get("UI_PORT") or 49791)

if __name__ == "__main__":
    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        fixture = world.__wrapped__(Path(tmp), patch)
        store, library = fixture
        sign, _, editor, _, _, sources = prepare(fixture, Path(tmp), patch)
        log = PublicationLog(store.engine)
        proofs = {}
        for n in (1, 2):
            approval = sign(
                ACT,
                n - 1,
                **({"independent_reading": True, "reading_reason": "Printed original B"} if n == 2 else {}),
            )
            proofs[f"version-{n}"] = {
                "revision": n,
                "identity": approval_identity(approval),
                "preference": {"reading": approval["reading_choice"]["reading"], "rank": n},
            }
            log.record(
                n,
                [
                    {
                        "document_id": ACT,
                        "work": ACT,
                        "jurisdiction": "ng",
                        "details": "public",
                        "text": "public",
                        "approved_at": approval["created_at"],
                        "reason": "",
                        "publication_evidence": {"versions": proofs},
                    }
                ],
                log.statuses(),
            )
            sources[ACT] = str(n) * 64
            patch.setattr(forms, "ACT", ACT)
            assert forms.save(
                editor, page=2, expected=n, units=[{"kind": "paragraph", "text": f"2. Revision {n}."}]
            ).is_success
            forms.explain(editor)  # the words this revision took out
        uvicorn.run(create_app(store, library, None, dev_login=True), host="127.0.0.1", port=PORT)
