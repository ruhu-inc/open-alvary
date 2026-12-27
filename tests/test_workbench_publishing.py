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
        "view": {
            "family": family,
            "values": {
                "profile.anonymisation": anonymisation,
                "publication.url": "https://example.org/gazette.pdf",
                "publication.name": "Official Gazette",
            },
        },
    }


def row(details="public", text="no_decision", updated=NOW + timedelta(hours=1), **more):
    return {
        # The approval the run found it public under (operations.publish, stood_under): the one of state().
        "approved_at": NOW if "public" in (details, text) else None,
        "details": details,
        "text": text,
        "details_since": NOW,
        "text_since": None,
        "updated_at": updated,
        **more,
    }


@pytest.mark.parametrize(
    ("field", "action"),
    [("publication.url", "Official copy online"), ("publication.name", "Publication name")],
)
def test_approval_without_a_named_official_link_does_not_promise_publication(field, action):
    now = state()
    decided = {**DECIDED, "text": {"types": ["act"]}}
    values = now["view"]["values"]
    values[field] = " "
    message = publishing.publication_problem(now)
    assert action in message and "Details" in message
    where = publishing.standing({}, now, None, decided)
    assert (
        where["state"] == publishing.short("approved", None, decided, missing_publication=True) == "blocked"
    )
    assert "Approved" in where["words"] and message in where["words"]
    assert "blocked" in where["text"] and "next run" not in str(where)
    # Keep the recorded reason alongside the guidance only for the approval the run checked.
    skipped = row(details="blocked", reason="no official publication link in its details")
    after_run = publishing.standing({}, now, skipped, decided)
    assert after_run["state"] == "blocked"
    assert skipped["reason"] in after_run["words"] and message in after_run["words"]
    newer = {**now, "head": {**now["head"], "created_at": NOW + timedelta(hours=2)}}
    current = publishing.standing({}, newer, skipped, decided)
    assert current["state"] == "blocked" and message in current["words"]
    assert skipped["reason"] not in current["words"]
    # A replacement must not erase the standing of the previously published version.
    earlier = row(text="public", text_since=NOW, publication_evidence={"record": {"revision": 1}})
    now["head"]["revision"] = 2
    replacement = publishing.standing({}, now, earlier, decided)
    assert (
        replacement["state"]
        == publishing.short("approved", earlier, decided, head=now["head"], missing_publication=True)
        == "blocked"
    )
    assert (
        "earlier record is public" in replacement["words"]
        and "earlier text stays public" in replacement["text"]
    )
    values[field] = state()["view"]["values"][field]
    assert publishing.publication_problem(now) is None
    assert publishing.standing({}, now, None, decided)["state"] == "next_run"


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
    # Replacement needs a successful publication. A withdrawal is independent.
    public_text = row(text="public", text_since=NOW)
    again = state(at=NOW + timedelta(hours=2))
    assert publishing.standing(act, again, public_text, texts)["text"] == (
        "The earlier text stays public until replaced or withdrawn."
    )
    assert publishing.standing(act, again, public_text, DECIDED)["text"].startswith(
        "The earlier text stays public unless withdrawn."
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
    assert publishing.short("out_of_date", row(), DECIDED, publishing.edit(state(approved=False))) == (
        "public_edited"
    )
    assert publishing.short(None, row(), DECIDED) == "taken_down_next"  # revoked
    assert publishing.short(None, None, DECIDED) is None


def test_a_database_from_before_gains_the_approval_a_document_stands_under(tmp_path):
    """The publisher's login cannot alter a table: the workbench adds the column when it starts, and until
    a run has written it nothing is taken to have been published under an approval."""
    from sqlalchemy import create_engine, inspect, text

    from operations import publish
    from workbench import store as workbench_store

    # Start from the old layout itself. Dropping a new column would make the test
    # fail before upgrade even ran against the previous code.
    engine = create_engine(f"sqlite:///{tmp_path / 'before.db'}")
    with engine.begin() as db:
        db.execute(
            text("""CREATE TABLE publication_status (
            document_id VARCHAR PRIMARY KEY, work VARCHAR, jurisdiction VARCHAR,
            details VARCHAR, text VARCHAR, reason TEXT, details_since TIMESTAMP,
            text_since TIMESTAMP, run_id INTEGER, updated_at TIMESTAMP)""")
        )
    workbench_store._make_schema(engine)
    workbench_store._make_schema(engine)
    assert {"approved_at", "publication_evidence"} <= {
        c["name"] for c in inspect(engine).get_columns("publication_status")
    }
    log = publish.PublicationLog(engine)
    written = {"document_id": "rw-law-1", "work": "rw-law-1", "jurisdiction": "rw", "details": "public",
               "text": "public", "reason": ""}  # fmt: skip
    log.record(log.start()[0], [{**written, "approved_at": None}], {})
    assert publish.stood_under(log.statuses()["rw-law-1"]) is None
    log.record(log.start()[0], [{**written, "approved_at": NOW}], log.statuses())
    assert publish.stood_under(log.statuses()["rw-law-1"]) == NOW


def edited(*decisions, masked=False, anonymisation="none"):
    """A review state changed after its approval: (decision, hours after NOW), oldest first; the last is
    the approval now out of date."""
    approvals = [
        {"decision": decision, "created_at": NOW + timedelta(hours=hours)} for decision, hours in decisions
    ][::-1]
    return {
        "approved": False,
        "head": {**approvals[0], "materials": {"withheld_wording": {"title": "A.B."}} if masked else {}},
        "approvals": approvals,
        "view": {"family": "legislation", "values": {"profile.anonymisation": anonymisation}},
    }


def both(now, status, act=None):
    """What the document's own page says and what the Documents list says, which never differ."""
    act = act or {"id": "rw-law-1", "jurisdiction": "rw"}
    found = publishing.edit(now)
    return publishing.standing(act, now, status, DECIDED)["state"], publishing.short(
        "out_of_date" if found else None, status, DECIDED, found
    )


def test_the_list_and_the_page_say_the_same_of_a_document_changed_after_its_approval():
    """Codex, 18 December 2026: the list and the page each worked it out, and differed; both promised that
    a text would stay which the publisher took down."""
    public = row(text="public", text_since=NOW)
    plain = edited(("approved", 0))
    assert both(plain, public) == ("public_edited", "public_edited")
    # A saved edit that withholds names: it comes down, and both say so.
    assert both(edited(("approved", 0), anonymisation="partial"), public) == (
        "taken_down_next", "taken_down_next",
    )  # fmt: skip
    # Revoked, approved again and then edited since the run that found it public: what is public is what
    # was revoked. Before the run both say it comes down; after it, with another language keeping the
    # record, both say its text was withdrawn.
    again = edited(("approved", 0), ("revoked", 2), ("approved", 3))
    assert both(again, public) == ("taken_down_next", "taken_down_next")
    assert both(again, row(text="withdrawn", approved_at=None)) == ("text_withdrawn", "text_withdrawn")
    # A revocation the run had already seen takes nothing more down.
    assert both(again, row(text="public", approved_at=NOW + timedelta(hours=3))) == (
        "public_edited", "public_edited",
    )  # fmt: skip
    # Approved with names withheld after the run, then edited: what is public is from before.
    masked = edited(("approved", 0), ("approved", 2), masked=True)
    assert both(masked, public) == ("taken_down_next", "taken_down_next")
    assert both(masked, row(approved_at=NOW + timedelta(hours=2))) == ("public_edited", "public_edited")
    # An approval no run ever published promises nothing: its work is public through another document.
    assert both(plain, row(approved_at=None)) == ("taken_down_next", "taken_down_next")
    assert both(plain, None) == ("not_approved", None)


def test_a_held_text_is_never_said_to_stay_as_approved():
    act = {"id": "rw-law-1", "jurisdiction": "rw", "text_held": {"note": "masked"}}
    now = edited(("approved", 0))
    gone = publishing.standing(act, now, row(), DECIDED)
    assert gone["state"] == "public_edited" and gone["text"].startswith("Text held")
    still = publishing.standing(act, now, row(text="public", text_since=NOW), DECIDED)
    assert "comes down at the next run" in still["text"] and "as approved" not in still["text"]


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


def test_blocked_approval_does_not_claim_an_earlier_record_as_its_own():
    status = row(publication_evidence={"record": {"revision": 1}}, reason="missing link")
    now = state()
    now["head"]["revision"] = 2
    result = publishing.standing({"id": "rw-law-1"}, now, status, DECIDED)
    assert "earlier record is public" in result["words"]
    assert publishing.short("approved", status, DECIDED, head=now["head"]) == result["state"] == "blocked"


def test_incomplete_history_is_public_with_an_action_and_denials_still_win():
    status = row(text="public", publication_evidence=None)
    for approved in (False, True):
        where = publishing.standing({}, state(approved=approved), status, DECIDED)
        assert where["state"] == "evidence_waits" and "public" in where["words"]
        assert ("next run" in where["words"]) == approved
        assert publishing.short("approved" if approved else "out_of_date", status, DECIDED) == where["state"]
    assert publishing.standing({}, state(decision="revoked"), status, DECIDED)["state"] == "taken_down_next"
    assert publishing.short(None, status, DECIDED) == "taken_down_next"
    assert (
        publishing.standing({}, state(approved=False, anonymisation="partial"), status, DECIDED)["state"]
        == "taken_down_next"
    )


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_runs_list_names_every_unresolved_document():
    said = _run_node(
        _harness_preamble()
        + 'console.log(JSON.stringify(sandbox.runWords({summary:{publication_evidence_missing:["rw-a","rw-b"],'
        'publication_versions_to_check:{"rw-a":["ver-a1","ver-a2"]}}})));'
    )
    assert "2 public documents" in said and "rw-a, rw-b" in said
    assert "Compare rw-a with ver-a1, ver-a2" in said
