"""Local only. A throwaway workbench for the series screens: made-up gazettes, two made-up public records with
their publications in them, and made-up accounts (reviewer@, second@, approver@example.org; sign in at
/auth/dev)."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from sqlalchemy import insert
from test_editorial import reading
from test_workbench import ACT, signed_in
from test_workbench_series import GAZETTE, PAGE, appear, checked_series, verdict

from workbench import content
from workbench.app import create_app
from workbench.record_view import base_values
from workbench.store import Store, appearance_outcome, connect, now, publication_status

if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / f"{ACT}.reading.json").write_text(json.dumps(reading()))
        store = Store(connect(f"sqlite:///{root / 'workbench.db'}"))
        for name, roles in (
            ("reviewer", {"reviewer"}),
            ("second", {"reviewer"}),
            ("approver", {"reviewer", "approver"}),
        ):
            store.add_operator(f"{name}@example.org", name.capitalize(), roles)
        store.add_operator("agent@example.org", "Review agent", {"reviewer"}, agent=True)
        world = store, content.Library(root)
        library = world[1]
        p = {n: signed_in(world, f"{n}@example.org") for n in ("reviewer", "second", "approver", "agent")}
        # A full set of Details, as the document's own page reads them.
        printed = {"kind": "gazette", "name": "Made-up Official Gazette", "number": "12"}
        full = base_values(library.act(ACT), library.manifest_for(ACT)) | {
            f"publication.{k}": v for k, v in printed.items()
        }
        store.save_details(ACT, 0, "reviewer@example.org", details=full, absent={}, status="confirmed")
        real = checked_series(p)
        twin = {
            **GAZETTE,
            "names": [{"language": "en", "name": "Made-up Offical Gazette", "role": "current"}],
        }
        copy = checked_series(p, **twin)
        facts = {"name": "Made-up Official Gazette", "number": "7"}
        made = [appear(p["agent"], kind="tied", series_id=copy, **PAGE).json()["occurrence_id"]]
        for series_id in (real, copy):
            made.append(
                appear(p["agent"], kind="extra", series_id=series_id, facts=facts, **PAGE).json()[
                    "occurrence_id"
                ]
            )
        for occurrence_id in made:
            assert verdict(p["approver"], occurrence_id, 1).status_code == 200
        with store.engine.begin() as db:
            for occurrence_id, outcome in zip(
                made, ("published", "evidence_not_published", "published"), strict=True
            ):
                db.execute(insert(appearance_outcome).values(
                    occurrence_id=occurrence_id, revision=1, outcome=outcome, run_id=1, at=now()))  # fmt: skip
            for work, place in ((ACT, "ng"), *((f"gh-made-up-act-{n}", "gh") for n in range(1, 26))):
                db.execute(insert(publication_status).values(
                    document_id=work, work=work, jurisdiction=place, details="public", text="public", reason="",
                    run_id=1, updated_at=now()))  # fmt: skip
        uvicorn.run(
            create_app(store, library, None, dev_login=True),
            host="127.0.0.1",
            port=int(os.environ.get("UI_PORT", "49794")),
        )
