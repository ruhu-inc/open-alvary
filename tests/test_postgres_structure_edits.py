"""Race distinct saved comparisons against the same PostgreSQL review document."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select, text
from test_postgres_multi_agent import scratch_url as scratch_url
from test_structure_editing import PATH, ready
from test_workbench import ACT, signed_in
from test_workbench import world as world

from workbench.store import Store, connect, structure_revision

pytestmark = pytest.mark.postgres


def test_concurrent_structure_saves_have_one_winner(world, monkeypatch, scratch_url):
    db = Store(connect(scratch_url))
    try:
        # Reproduce a non-UTC database even on a UTC CI worker.
        with db.engine.begin() as conn:
            database = conn.scalar(text("SELECT current_database()"))
            conn.exec_driver_sql(
                f"""ALTER DATABASE {conn.dialect.identifier_preparer.quote_identifier(database)} SET timezone TO 'Africa/Lagos'"""
            )
        db.engine.dispose()
        db.add_operator("reviewer@example.org", "Rev", {"reviewer"})
        db.add_operator("approver@example.org", "App", {"reviewer", "approver"})
        bench = (db, world[1])
        first, signer = ready(bench, monkeypatch)
        second = signed_in(bench, "reviewer@example.org")
        second.headers["X-Claim-Token"] = first.headers["X-Claim-Token"]
        data = first.get(PATH).json()
        at = data["current"]["text"].encode().index(b"3. This Act")
        barrier = Barrier(2)

        def save(client):
            body = {"base": data["base"], "operations": [{"start_section": at}], "reason": "Printed number."}
            preview = client.post(PATH + "/preview", json=body)
            assert preview.is_success, preview.text
            command = body | {key: preview.json()[key] for key in ("command", "comparison")}
            barrier.wait(timeout=10)
            return client.post(PATH, json=command), command

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(save, (first, second)))
        assert sorted(r.status_code for r, _ in responses) == [200, 409], [r.text for r, _ in responses]
        winner = next(cmd for r, cmd in responses if r.status_code == 200)
        assert second.post(PATH, json=winner).json()["replayed"]
        assert not signer.get(f"/api/documents/{ACT}").json()["approved"]
        with db.engine.connect() as conn:
            assert conn.scalar(select(func.count()).select_from(structure_revision)) == 1
    finally:
        db.engine.dispose()


def test_concurrent_report_and_correction_compare_the_same_head(world, monkeypatch, scratch_url):
    from test_structure_followups import preview

    from workbench.store import structure_tasks

    db = Store(connect(scratch_url))
    try:
        db.add_operator("reviewer@example.org", "Rev", {"reviewer"})
        db.add_operator("approver@example.org", "App", {"reviewer", "approver"})
        bench = (db, world[1])
        first, signer = ready(bench, monkeypatch)
        second = signed_in(bench, "reviewer@example.org")
        second.headers["X-Claim-Token"] = first.headers["X-Claim-Token"]
        data = first.get(PATH).json()
        task = preview(first)
        marker = next(m for m in data["markers"] if m["snippet"].startswith("3. This Act"))
        body = {
            "base": data["base"],
            "reason": "Printed label",
            "operations": [{"start_section": marker["byte"]}],
        }
        comparison = second.post(PATH + "/preview", json=body).json()
        edit = body | {k: comparison[k] for k in ("command", "comparison")}
        barrier = Barrier(2)

        def send(c):
            browser, command = c
            barrier.wait(timeout=10)
            return browser.post(PATH, json=command)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(send, [(first, task), (second, edit)]))
        assert sorted(r.status_code for r in results) == [200, 409]
        with db.engine.connect() as conn:
            assert (
                len(structure_tasks(conn, ACT))
                + conn.scalar(select(func.count()).select_from(structure_revision))
                == 1
            )
        winner = task if results[0].is_success else edit
        assert first.post(PATH, json=winner).json()["replayed"]
        assert signer.get(f"/api/documents/{ACT}").json()["approved"] == results[0].is_success
    finally:
        db.engine.dispose()
