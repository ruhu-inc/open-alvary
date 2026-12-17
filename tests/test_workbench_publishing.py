"""Publishing in the workbench: approvers and administrators see where each approved document stands in
public view and what the next run will do; an administrator asks for a run now, after a passkey check;
the workbench only asks for the run and starts the publish job, never writing the public catalogue."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_multi_agent_ui import NODE, _harness_preamble, _run_node
from test_passkeys import ORIGIN
from test_workbench_operators import browser, with_passkey

from workbench import content, publishing
from workbench.app import create_app
from workbench.passkeys import RelyingParty
from workbench.store import Store, connect

JOB = "projects/p/locations/europe-west1/jobs/open-alvary-staging-publish"


@pytest.fixture
def bench(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("boss@example.org", "Boss", {"reviewer", "approver", "admin"})
    store.add_operator("app@example.org", "App", {"reviewer", "approver"})
    store.add_operator("rev@example.org", "Rev", {"reviewer"})
    app = create_app(store, content.Library(tmp_path), dev_login=True, relying=RelyingParty(ORIGIN))
    return store, app


def test_approvers_see_publishing_and_only_an_administrator_with_a_passkey_starts_a_run(bench, monkeypatch):
    store, app = bench
    reviewer = browser(app, "rev@example.org")
    assert reviewer.get("/api/me").json()["publishing"] is False
    assert reviewer.get("/api/publishing").status_code == 403
    approver = browser(app, "app@example.org")
    seen = approver.get("/api/publishing").json()
    assert seen["configured"] is False and seen["can_run"] is False and seen["runs"] == []
    assert "every night" in seen["schedule"]
    assert approver.post("/api/publishing/run").status_code == 403  # an approver may not start one

    started = []
    monkeypatch.setattr(publishing, "start_job", started.append)
    boss = browser(app, "boss@example.org")
    off = boss.post("/api/publishing/run")
    assert off.status_code == 403 and off.json()["code"] == "passkey_required"
    boss = with_passkey(app, store, "boss@example.org")
    unset = boss.post("/api/publishing/run")
    assert unset.status_code == 503 and unset.json()["code"] == "publishing_off"
    monkeypatch.setenv("ALVARY_PUBLISH_JOB", JOB)
    assert boss.get("/api/publishing").json()["can_run"] is True
    asked = boss.post("/api/publishing/run")
    assert asked.status_code == 200 and started == [JOB]
    waiting = boss.get("/api/publishing").json()["waiting"]
    assert waiting["status"] == "requested" and waiting["requested_by_name"] == "Boss"
    again = boss.post("/api/publishing/run")
    assert again.status_code == 409 and again.json()["code"] == "run_waiting" and started == [JOB]
    assert "publication_requested" in {e["action"] for e in store.events()}


def test_a_run_that_cannot_be_started_stays_asked_for_the_nightly_run(bench, monkeypatch):
    store, app = bench

    def refused(name):
        raise RuntimeError("Cloud Run refused to start the publish job (403)")

    monkeypatch.setattr(publishing, "start_job", refused)
    monkeypatch.setenv("ALVARY_PUBLISH_JOB", JOB)
    boss = with_passkey(app, store, "boss@example.org")
    failed = boss.post("/api/publishing/run")
    assert failed.status_code == 502 and "next nightly run takes it up" in failed.json()["message"]
    assert [r["status"] for r in store.publication_runs()] == ["requested"]


DECIDED = {
    "catalogue": {"until": "2027-10-18", "by": "Owner"},
    "text": {"refused": "No text decision for rw."},
}
NOW = datetime(2026, 10, 26, 12, tzinfo=UTC)


def state(approved=True, at=NOW, family="legislation", decision="approved", anonymisation="none"):
    return {
        "approved": approved and decision == "approved",
        "head": {"created_at": at, "decision": decision},
        "view": {"family": family, "values": {"profile.anonymisation": anonymisation}},
    }


def row(details="public", text="no_decision", updated=NOW + timedelta(hours=1), **more):
    return {
        "details": details,
        "text": text,
        "details_since": NOW,
        "text_since": None,
        "updated_at": updated,
        **more,
    }


def test_where_a_document_stands_is_said_in_words():
    act = {"id": "rw-law-1", "jurisdiction": "rw"}
    waiting = publishing.standing(act, state(), None, DECIDED)
    assert waiting["state"] == "next_run" and "goes public at the next run" in waiting["words"]
    assert waiting["text"] == "Text not published: No text decision for rw."
    public = publishing.standing(act, state(), row(), DECIDED)
    assert public["state"] == "public" and public["words"] == "Public since 2026-10-26."
    # Approved again after the latest run: the change goes public at the next one.
    changed = publishing.standing(act, state(at=NOW + timedelta(hours=2)), row(), DECIDED)
    assert changed["state"] == "next_run"
    # Changed after its approval: it stays public as approved, and the page says how to take it down.
    edited = publishing.standing(act, state(approved=False), row(text="public", text_since=NOW), DECIDED)
    assert edited["state"] == "public_edited" and "readers keep the approved version" in edited["words"]
    assert "revoke the approval" in edited["words"] and edited["text"].startswith("Text public since")
    assert publishing.standing(act, state(approved=False), row(), DECIDED)["text"] is None
    # Revoked, or an edit that withholds names: it comes down at the next run.
    for gone in (state(decision="revoked"), state(approved=False, anonymisation="partial")):
        lapsed = publishing.standing(act, gone, row(), DECIDED)
        assert lapsed["state"] == "taken_down_next"
        assert "takes down its text" in lapsed["words"] and "another version" in lapsed["words"]
    # Its text is down; the record stays because a sibling language is approved. It says so, and goes on.
    sibling = publishing.standing(act, state(decision="revoked"), row(text="withdrawn"), DECIDED)
    assert sibling["state"] == "text_withdrawn" and "stays public" in sibling["words"]
    assert publishing.short("out_of_date", row(text="withdrawn"), DECIDED) == "text_withdrawn"
    assert publishing.standing(act, state(approved=False), None, DECIDED)["state"] == "not_approved"
    blocked = publishing.standing(
        act, state(), None, {**DECIDED, "catalogue": {"refused": "No catalogue decision."}}
    )
    assert blocked["state"] == "blocked" and "No catalogue decision." in blocked["words"]
    held = publishing.standing({**act, "text_held": {"note": "masked"}}, state(), row(), DECIDED)
    assert held["text"].startswith("Text held")
    texts = {**DECIDED, "text": {"until": "2027-10-19", "by": "Owner", "types": ["act", "constitution"]}}
    judgment = publishing.standing(act, state(family="judgment"), row(), texts)
    assert judgment["text"] == "Text not published: the text decision covers act, constitution only."
    published = publishing.standing(act, state(), row(text="public", text_since=NOW), texts)
    assert published["text"] == "Text public since 2026-10-26."
    # A text the approval no longer binds never stays, whichever decisions stand.
    public_text = row(text="public", text_since=NOW)
    again = state(at=NOW + timedelta(hours=2))
    assert publishing.standing(act, again, public_text, texts)["text"] == (
        "The text approved now replaces the one public at the next run."
    )
    assert publishing.standing(act, again, public_text, DECIDED)["text"].startswith(
        "The text public now comes down at the next run."
    )
    held_now = publishing.standing({**act, "text_held": {"note": "masked"}}, state(), public_text, texts)
    assert "comes down at the next run" in held_now["text"]
    # Published under a decision since lapsed: still public, and nothing new goes up.
    stays = publishing.standing(act, state(), public_text, DECIDED)
    assert (
        stays["text"] == "Text public since 2026-10-26. No other text goes public: No text decision for rw."
    )
    skipped = row(details="blocked", reason="no official publication link in its details")
    refused = publishing.standing(act, state(), skipped, DECIDED)
    assert refused["state"] == "blocked" and "no official publication link" in refused["words"]
    assert (
        publishing.standing(act, state(at=NOW + timedelta(hours=2)), skipped, DECIDED)["state"] == "next_run"
    )
    assert publishing.short("approved", skipped, DECIDED) == "blocked"
    assert publishing.short("approved", row(), DECIDED) == "public"
    assert publishing.short("approved", None, DECIDED) == "next_run"
    assert publishing.short("out_of_date", row(), DECIDED) == "public_edited"
    assert publishing.short(None, row(), DECIDED) == "taken_down_next"  # revoked
    assert publishing.short(None, None, DECIDED) is None


def test_a_public_text_too_large_for_the_record_page_is_said_beside_its_document():
    from operations import record_page

    act = {"id": "ng-rules-2013", "jurisdiction": "ng"}
    texts = {**DECIDED, "text": {"until": "2027-10-19", "by": "Owner", "types": ["act"]}}
    measured = "its answer is up to 2,150,000 bytes; the page reads at most 2,097,152"
    large = row(text="public", text_since=NOW, reason=f"{record_page.TOO_LARGE}: {measured}")
    found = publishing.standing(act, state(), large, texts)
    # Published like any other: only the text's line says the page cannot show it.
    assert found["state"] == "public" and found["words"] == "Public since 2026-10-26."
    assert found["text"] == (
        f"Text public since 2026-10-26. Too large for the record page ({measured}): "
        "the page links the official copy instead."
    )
    assert publishing.short("approved", large, texts) == "public"
    # It is said too where the text decision has since lapsed, and of no text that fits the page.
    lapsed = publishing.standing(act, state(), large, DECIDED)["text"]
    assert lapsed.startswith("Text public since 2026-10-26. Too large for the record page (")
    assert lapsed.endswith("No other text goes public: No text decision for rw.")
    fits = publishing.standing(act, state(), row(text="public", text_since=NOW, reason=""), texts)
    assert fits["text"] == "Text public since 2026-10-26."


def test_a_text_not_published_is_said_beside_the_one_before_it():
    # "Text public since ..." alone hid, for as long as it lasted, that the correction approved was not out.
    act = {"id": "ng-example", "jurisdiction": "ng"}
    texts = {**DECIDED, "text": {"until": "2027-10-19", "by": "Owner", "types": ["act"]}}
    stuck = row(text="public", text_since=NOW, reason="1 problem(s) in its text's structure")
    assert publishing.standing(act, state(), stuck, texts)["text"] == (
        "Text public since 2026-10-26. The text approved now is not published: "
        "1 problem(s) in its text's structure"
    )


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_runs_table_names_files_of_a_law_that_read_it_differently():
    country = {"records": {"updated": 2}, "texts": {"published": 1}, "texts_disagree": {"ng-a": "its reason"}}
    said = _run_node(
        _harness_preamble()
        + f"const runs = {json.dumps({'summary': {'countries': {'ng': country}}})};\n"
        + "console.log(JSON.stringify(sandbox.runWords(runs)));"
    )
    assert said == (
        "NG: 2 documents' details public, 1 text published, "
        "read differently in two approved files: ng-a (its reason)"
    )


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_runs_table_names_public_texts_too_large_for_the_record_page():
    why = "its answer is up to 2,150,000 bytes; the page reads at most 2,097,152"
    nodes = "its structure has 20,001 nodes; one answer holds at most 20,000"
    runs = {
        "one": {
            "ng": {
                "records": {"published": 2, "updated": 0},
                "texts": {"published": 1, "too_large_for_record_page": 1},
                "texts_too_large": {"ng-rules-2013 (en)": why},
            }
        },
        "two": {
            "ng": {
                "records": {"published": 0, "updated": 2},
                "texts": {"published": 0, "too_large_for_record_page": 2},
                "texts_too_large": {"ng-rules-2013 (en)": why, "ng-code (en)": nodes},
            }
        },
        "blocked": {
            "ng": {
                "blocked": "No catalogue decision.",
                "records": {"taken_down": 0},
                "texts": {"withdrawn": 0, "superseded": 0, "too_large_for_record_page": 1},
                "texts_too_large": {"ng-rules-2013 (en)": why},
            }
        },
        "none": {
            "ng": {
                "records": {"published": 2, "updated": 0},
                "texts": {"published": 1, "too_large_for_record_page": 0},
                "texts_too_large": {},
            }
        },
    }
    said = _run_node(
        _harness_preamble()
        + f"""
const runs = {json.dumps(runs)};
const out = {{}};
for (const [name, countries] of Object.entries(runs)) out[name] = sandbox.runWords({{ summary: {{ countries }} }});
console.log(JSON.stringify(out));
"""
    )
    links = "too large for the record page, which links the official copy instead"
    assert said["one"] == (
        f"NG: 2 documents' details public, 1 text published, 1 public text {links}: ng-rules-2013 (en) ({why})"
    )
    assert said["two"].endswith(f"2 public texts {links}: ng-rules-2013 (en) ({why}); ng-code (en) ({nodes})")
    assert said["blocked"] == (
        f"NG: nothing new published (no country decision); 1 public text {links}: ng-rules-2013 (en) ({why})"
    )
    assert said["none"] == "NG: 2 documents' details public, 1 text published"


def _running(store, started):
    from sqlalchemy import insert

    from workbench.store import publication_run

    with store.engine.begin() as db:
        return db.execute(
            insert(publication_run).values(
                requested_at=started,
                trigger="manual",
                requested_by="boss@example.org",
                status="running",
                started_at=started,
                summary={},
            )
        ).inserted_primary_key[0]


def test_a_run_the_time_limit_stopped_no_longer_holds_publish_now(bench, monkeypatch):
    # The job's time limit ended the run of 10 December 2026 before it wrote its end: it stayed "running", and
    # Publish now refused for five runs. A run running longer than the limit no longer counts as running.
    store, app = bench
    started = []
    monkeypatch.setattr(publishing, "start_job", started.append)
    monkeypatch.setenv("ALVARY_PUBLISH_JOB", JOB)
    boss = with_passkey(app, store, "boss@example.org")
    _running(store, datetime.now(UTC) - timedelta(hours=1))
    assert boss.get("/api/publishing").json()["waiting"]["status"] == "running"
    assert boss.post("/api/publishing/run").json()["code"] == "run_waiting" and started == []
    with store.engine.begin() as db:
        db.exec_driver_sql("DELETE FROM publication_run")
    _running(store, datetime.now(UTC) - publishing_limit() - timedelta(minutes=1))
    assert boss.get("/api/publishing").json()["waiting"] is None
    assert boss.post("/api/publishing/run").status_code == 200 and started == [JOB]


def test_the_next_run_records_a_stopped_one_as_failed(bench):
    from operations import publish
    from workbench.store import STOPPED_RUN

    store, _ = bench
    stopped = _running(store, datetime.now(UTC) - publishing_limit() - timedelta(minutes=1))
    # Another task's run, still within the limit, stays running.
    going = _running(store, datetime.now(UTC) - timedelta(minutes=5))
    number, trigger, _ = publish.PublicationLog(store.engine).start()
    runs = {r["id"]: r for r in store.publication_runs()}
    assert (runs[stopped]["status"], runs[stopped]["error"]) == ("failed", STOPPED_RUN)
    assert runs[stopped]["finished_at"] is not None
    assert runs[going]["status"] == "running"
    assert trigger == "schedule" and runs[number]["status"] == "running"


def publishing_limit():
    from workbench.store import PUBLISH_TIME_LIMIT

    return PUBLISH_TIME_LIMIT
