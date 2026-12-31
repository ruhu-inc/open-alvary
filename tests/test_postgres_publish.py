"""Approved works reach the public catalogue as records, with their changes in the change log; a work
whose approval lapses is taken down (operations.publish)."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_publish import both_decisions as both_decisions  # noqa: F401  (fixture)
from test_publish import decisions as decisions  # noqa: F401  (fixture)
from test_publish import rwanda_law

from api.main import create_app
from api.store import Store, seed
from api.v1 import create_v1_app
from changes import admin
from changes.record import namespace
from operations import publish
from rights.policy import public_corpus

pytestmark = pytest.mark.postgres
WORK = "rw-law-055-2024"
BASE = "https://open.example.org"


@pytest.fixture
def store(pg_engine):
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)  # Nigeria, and the change log's baseline
    return store


def events(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        return [
            (r.event_type, r.work_id)
            for r in conn.execute(text(f"SELECT * FROM {table} ORDER BY publication_revision, event_id"))
        ]


def test_an_approved_work_is_published_as_a_record_and_taken_down_when_approval_lapses(store, decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    approved = [publish.Approved(WORK, rwanda_law(), ["en", "fr", "rw"], "Ada Reviewer", datetime.now(UTC))]
    dry = publish.publish_records(store, "rw", approved, set(), decision, dry_run=True)
    assert dry["published"] == [WORK] and events(store) == []
    report = publish.publish_records(store, "rw", approved, set(), decision)
    assert report["published"] == [WORK]
    # Its rights record's first revision is announced with it.
    assert sorted(events(store)) == [
        ("catalogue_added", WORK),
        ("coverage_changed", "rw"),
        ("rights_changed", WORK),
    ]
    client = TestClient(create_app(store=store))
    record = client.get(f"/sources/{WORK}").json()
    assert record["title"].startswith("Law n° 055/2024") and record["has_full_text"] is False
    assert client.get(f"/sources/{WORK}/versions").json()["items"] == []  # never any text
    assert {"id": "rw", "name": "Rwanda"}.items() <= next(
        j for j in client.get("/jurisdictions").json() if j["id"] == "rw"
    ).items()
    # Publishing again changes nothing; a lapsed approval takes the record down.
    assert publish.publish_records(store, "rw", approved, set(), decision)["updated"] == [WORK]
    assert len(events(store)) == 3
    assert publish.publish_records(store, "rw", [], {WORK}, decision)["taken_down"] == [WORK]
    # One save, one revision: the withdrawal and Rwanda losing its last public record (any order).
    assert set(events(store)[3:]) == {("withdrawal", WORK), ("coverage_changed", "rw")}
    assert client.get(f"/sources/{WORK}").status_code == 404


def test_the_workbench_approval_is_what_publishes(store, decisions, tmp_path, monkeypatch):
    from test_workbench import ACT, approve, confirm_details, flag_id, save, signed_in
    from test_workbench import world as workbench_world  # noqa: F401

    from schema.jurisdictions import registry
    from workbench.review import Review

    world = workbench_world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review = Review(review_store, library, registry())
    approved, waiting = publish.from_workbench(review, library, review_store, "ng")
    assert approved == [] and ACT in waiting  # nothing approved yet
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    confirm_details(approver)
    assert approve(approver).status_code == 200
    approved, waiting = publish.from_workbench(review, library, review_store, "ng")
    assert [a.work for a in approved] == [ACT] and approved[0].approver == "App" and ACT not in waiting


def test_a_link_its_records_no_longer_state_is_withdrawn_and_judicial_links_are_reported(store, decisions):
    from schema.record import Reference, Relation

    def item(work, *relations):
        return publish.Approved(
            work, rwanda_law(relations=relations), ["en"], "Ada Reviewer", datetime.now(UTC)
        )

    def link(kind, work):
        return Relation(kind=kind, target=Reference(citation=f"Instrument {work}", work_uri=work))

    def effects():
        with store.engine.connect() as conn:
            table = namespace(conn).qualified(conn, "changes", "change_event")
            return [
                (r.work_id, r.event_revision, r.payload["legal_effect"].get("review_state"))
                for r in conn.execute(
                    text(
                        f"SELECT * FROM {table} WHERE event_type = 'legal_effect_recorded' ORDER BY work_id, event_revision"
                    )
                )
            ]

    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    law, treaty = "rw-law-domesticating", "rw-treaty-synthetic"
    approved = [item(law, link("domesticates", treaty), link("follows", "rw-judgment")), item(treaty)]
    report = publish.publish_records(store, "rw", approved, set(), decision)
    assert report["links"] == 1 and report["links_withdrawn"] == []
    [withheld] = report["withheld"]
    assert (withheld["work"], withheld["kind"], withheld["other"]) == (law, "follows", "rw-judgment")
    assert "reviewed citation" in withheld["reason"]  # treatment comes with its paragraph and review
    assert effects() == [(law, 1, None), (treaty, 1, None)]  # one on each work
    # Approved again without the link: it is withdrawn, and each work's event says so once.
    report = publish.publish_records(store, "rw", [item(law), item(treaty)], set(), decision)
    assert report["links_withdrawn"] == [f"link-{law}-domesticates-{treaty}"] and report["withheld"] == []
    assert not next(a for a in store.load().amendments if a.id == report["links_withdrawn"][0]).verified
    assert effects() == [(law, 1, None), (law, 2, "withdrawn"), (treaty, 1, None), (treaty, 2, "withdrawn")]
    assert (
        publish.publish_records(store, "rw", [item(law), item(treaty)], set(), decision)["links_withdrawn"]
        == []
    )
    assert len(effects()) == 4


def test_a_run_publishes_what_the_workbench_approved_and_records_where_each_document_stands(
    store, decisions, tmp_path, monkeypatch
):
    """The publish job's run, end to end: it looks at the documents an approval names, publishes their
    details under the country's decision (no text decision: no text), records the run and each
    document's standing for the workbench, takes up a run asked for there, and takes a document down
    when its approval is revoked."""
    from test_workbench import ACT, approve, confirm_details, flag_id, save, signed_in
    from test_workbench import world as workbench_world  # noqa: F401

    from schema.jurisdictions import registry
    from workbench.review import Review

    world = workbench_world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    quiet = publish.run(review, library, review_store, store, log)  # nothing approved: nothing to do
    assert quiet["trigger"] == "schedule" and quiet["countries"] == {}
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    # Approved without its official link: the run skips it, records why, and the workbench says so.
    confirm_details(approver)
    assert approve(approver).status_code == 200
    skipped = publish.run(review, library, review_store, store, log)
    assert "no official publication link" in skipped["countries"]["ng"]["records_skipped"][ACT]
    assert review_store.publication_statuses()[ACT]["details"] == "blocked"
    shown = approver.get(f"/api/documents/{ACT}").json()["publication"]
    assert shown["state"] == "blocked" and "no official publication link" in shown["words"]
    # Corrected and approved again: the next run publishes it.
    official = {
        "publication.kind": "gazette",
        "publication.name": "Federal Republic of Nigeria Official Gazette",
        "publication.url": "https://placng.org/i/documents/cybercrimes-2024",
    }
    assert confirm_details(approver, expected=1, **official).status_code == 200
    assert approve(approver, expected=1).status_code == 200
    review_store.request_publication("approver@example.org")
    summary = publish.run(review, library, review_store, store, log)
    assert summary["trigger"] == "manual" and summary["requested_by"] == "approver@example.org"
    assert summary["countries"]["ng"]["records"]["published"] == 1
    assert "No text decision" in summary["countries"]["ng"]["texts"]["blocked"]
    standing = review_store.publication_statuses()[ACT]
    assert (standing["details"], standing["text"]) == ("public", "no_decision") and standing["details_since"]
    assert [r["status"] for r in review_store.publication_runs()] == ["succeeded"] * 3
    client = TestClient(create_app(store=store))
    assert client.get(f"/sources/{ACT}").status_code == 200
    # The workbench says so, on the document and in the list.
    shown = approver.get(f"/api/documents/{ACT}").json()["publication"]
    assert shown["state"] == "public" and shown["text"].startswith("Text not published: No text decision")
    listed = {d["id"]: d for d in approver.get("/api/documents?limit=200").json()["documents"]}
    assert listed[ACT]["publication"] == "public"
    page = approver.get("/api/publishing").json()
    assert [d["id"] for d in page["countries"][0]["documents"]] == [ACT] and len(page["runs"]) == 3
    # Revoked: the next run takes it down, and says so.
    assert approve(approver, expected=2, decision="revoked").status_code == 200
    assert approver.get(f"/api/documents/{ACT}").json()["publication"]["state"] == "taken_down_next"
    after = publish.run(review, library, review_store, store, log)
    assert after["countries"]["ng"]["records"]["taken_down"] == 1
    assert review_store.publication_statuses()[ACT]["details"] == "taken_down"
    assert client.get(f"/sources/{ACT}").status_code == 404


def test_a_run_publishes_the_series_a_record_was_published_in_with_the_record(
    store, decisions, tmp_path, monkeypatch
):
    """The series step of a run (operations.series): the checked series and the record's checked
    publication in it go out in the write that publishes the record, as one change told to the series."""
    from test_workbench import ACT, approve, confirm_details, flag_id, save, signed_in
    from test_workbench import world as workbench_world  # noqa: F401

    from schema.jurisdictions import registry
    from workbench.review import Review

    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "on")
    world = workbench_world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review_store.add_operator("second@example.org", "Second", {"reviewer", "approver"})
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    # The run that turns recording on writes its start, though it finds nothing.
    quiet = publish.run(review, library, review_store, store, log)
    assert quiet["series"]["publications"] == {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}

    def rows(name, schema="changes"):
        with store.engine.connect() as conn:
            table = namespace(conn).qualified(conn, schema, name)
            return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table}")).mappings()]

    assert [w["kind"] for w in rows("series_window")] == ["start"]
    approver, second = signed_in(world, "approver@example.org"), signed_in(world, "second@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    official = {
        "publication.kind": "gazette",
        "publication.name": "Made-up Official Gazette",
        "publication.number": "12",
        "publication.url": "https://example.org/made-up/12",
    }
    assert confirm_details(approver, **official).status_code == 200
    assert approve(approver).status_code == 200
    made = approver.post(
        "/api/series",
        json={
            "jurisdiction": "ng", "kind": "gazette", "languages": ["en"],
            "names": [{"language": "en", "name": "Made-up Official Gazette", "role": "current"}],
            "evidence_url": "https://example.org/made-up",
        },
    )  # fmt: skip
    assert made.status_code == 200, made.json()
    sid = made.json()["series_id"]
    assert (
        second.post(f"/api/series/{sid}/decision", json={"revision": 1, "decision": "checked"}).status_code
        == 200
    )
    seen = {
        "evidence": {
            "url": "https://example.org/made-up/12",
            "checked_on": "2026-12-25",
            "capture": "Made-up Gazette 12",
        }
    }
    tied = approver.post(
        f"/api/documents/{ACT}/publications", json={"kind": "tied", "series_id": sid, **seen}
    )
    assert tied.status_code == 200, tied.json()
    oid = tied.json()["occurrence_id"]
    checked = second.post(
        f"/api/documents/{ACT}/publications/{oid}/decision", json={"revision": 1, "decision": "checked"}
    )
    assert checked.status_code == 200, checked.json()

    summary = publish.run(review, library, review_store, store, log)
    assert summary["countries"]["ng"]["records"]["published"] == 1
    assert summary["series"]["series"]["added"] == 1 and summary["series"]["publications"]["added"] == 1
    assert "failed" not in summary["series"] and summary["series"]["skipped"] == {}
    [row] = rows("source_publication", "corpus")
    assert (row["occurrence_id"], row["work_id"], row["series_id"], row["tied"]) == (oid, ACT, sid, True)
    assert row["facts"] == {"name": "Made-up Official Gazette", "number": "12"}
    told = rows("change_event_series")
    logged = rows("change_event")
    added = next(e for e in logged if e["event_type"] == "catalogue_added" and e["work_id"] == ACT)
    assert added["event_id"] in {r["event_id"] for r in told}
    assert {(r["series_id"], r["role"]) for r in told} == {(sid, "current")}
    assert not any("publications" in (e["payload"].get("changed_fields") or ()) for e in logged)
    # The record's own panel says so (M11-31), and says why once it is not.
    panel = f"/api/documents/{ACT}/publications"
    assert approver.get(panel).json()["appearances"][0]["publishing"]["outcome"] == "published"
    # The next run finds nothing to do.
    again = publish.run(review, library, review_store, store, log)
    assert again["series"]["publications"] == {"added": 0, "updated": 0, "unchanged": 1, "removed": 0}
    assert len(rows("change_event_series")) == len(told)
    # Revoked: the record comes down, and its publication with it.
    assert approve(approver, expected=1, decision="revoked").status_code == 200
    after = publish.run(review, library, review_store, store, log)
    assert after["countries"]["ng"]["records"]["taken_down"] == 1
    assert rows("source_publication", "corpus") == []
    assert after["series"]["skipped"] == {"record_not_public": 1}
    assert approver.get(panel).json()["appearances"][0]["publishing"]["outcome"] == "record_not_public"
    assert [s["series_id"] for s in rows("source_series", "corpus")] == [sid]  # the series stays


def test_a_real_text_write_supplies_its_own_evidence_on_an_ordinary_run(
    store, tmp_path, monkeypatch, both_decisions
):
    from test_postgres_series_publishing import GAZETTE, appearance, export, routes, rows, run
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law")
    collection.add("rw-sibling", "rw-law", "fr", words="Le fonds prête.", raw="8" * 64)
    # Establish the series before the first text. A copy delayed until the end
    # would still look correct on the record but lose the two text events.
    run(store, export())
    published = appearance(1, "rw-law", url=False)
    published["evidence"] = {"document": "rw-doc", "page": 1}
    monkeypatch.setattr("workbench.series.export", lambda _: export(published))
    first = collection.run(store)
    assert first["series"]["publications"]["added"] == 1
    assert [s for kind, _, s, _, _ in routes(store) if kind == "text_version_published"] == [GAZETTE] * 2
    assert len(rows(store, "source_publication", "corpus")) == 1
    collection.run(store, full=True)
    assert len(rows(store, "source_publication", "corpus")) == 1
    collection.docs["rw-doc"].update(approved=False, decision="revoked")
    collection.run(store)
    assert rows(store, "source_publication", "corpus") == []


def stored(store):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        return [
            dict(r)
            for r in conn.execute(
                text(f"SELECT * FROM {table} ORDER BY publication_revision, event_id, event_revision")
            ).mappings()
        ]


def test_every_take_down_a_run_makes_is_in_the_change_log(store, both_decisions, tmp_path):  # noqa: F811
    """An edited and then a revoked language, a correction and a new official file, through the publish job's run: what the
    change log records of each, and what reading a text answers afterwards."""
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    versions = {v.language: v.id for v in store.load().versions}

    def since(count):
        return [(e["event_type"], e["version_id"]) for e in stored(store)[count:]]

    def readable(version):
        return bare.get(f"/versions/{version}/text").status_code == 200

    # A language is edited after its approval: nothing is announced, and both stay readable.
    count = len(stored(store))
    collection.docs["rw-law-fr"]["approved"] = False
    collection.run(store)
    assert since(count) == [] and readable(versions["en"]) and readable(versions["fr"])

    # Its approval is revoked, its sibling stays: the text is named as withdrawn, and may be told why.
    collection.docs["rw-law-fr"]["decision"] = "revoked"
    collection.run(store)
    changes = stored(store)[count:]
    assert ("withdrawal", versions["fr"]) in [(e["event_type"], e["version_id"]) for e in changes]
    [notice] = [e for e in changes if e["event_type"] == "withdrawal"]
    assert notice["payload"]["withdrawal"] == {"action": "stop_serving", "reason_code": "correction"}
    assert readable(versions["en"]) and not readable(versions["fr"])

    # Nothing has changed: nothing is written, nothing announced.
    count = len(stored(store))
    collection.run(store)
    assert since(count) == []

    # A correction of the same file: published, and what it corrects withdrawn, by the same run.
    count = len(stored(store))
    collection.approve("rw-law-en", "The Fund lends.")
    collection.run(store)
    new = next(v for v in store.load().versions if v.prior_version_id == versions["en"])
    changes = stored(store)[count:]
    assert sorted(e["event_type"] for e in changes if e["version_id"]) == [
        "text_version_published",
        "withdrawal",
    ]
    published = next(e for e in changes if e["event_type"] == "text_version_published")
    assert published["change_reason"] == "extraction_correction"
    assert published["payload"]["version_diff"]["prior_version_id"] == versions["en"]
    assert not readable(versions["en"]) and readable(new.id)
    # A citation to what it corrects is not lost, though its words are no longer served.
    node = next(n for n in store.load().structure if n.version_id == versions["en"] and n.locator == "sec_1")
    cited = {"anchor_id": node.id, "span_hash": node.span_hash}
    [answer] = bare.post("/currentness", json={"items": [cited]}).json()["results"]
    assert answer["result"] == "newer_version" and answer["newer_version_id"] == new.id
    assert answer["same_words"] is False and answer.get("newer_anchor_id") is None
    assert "text" not in answer
    wrong = {"anchor_id": node.id, "span_hash": "0" * 64}
    assert (
        bare.post("/currentness", json={"items": [wrong]}).json()["results"][0]["result"] == "span_mismatch"
    )
    # The record reads whole though the text before is gone, asked for any way.
    for query in ("", "?language=en", "?as_of=2026-01-01"):
        page = bare.get(f"/sources/rw-law/versions{query}")
        assert page.status_code == 200, query
    assert [v["id"] for v in bare.get("/sources/rw-law/versions").json()["items"]] == [new.id]
    assert public_corpus(store.load()).versions[0].prior_version_id is None  # a release stands alone

    # A new official file: published beside the earlier file's text, which a citation still reads.
    count = len(stored(store))
    collection.approve("rw-law-en", "The Fund may lend.", raw="8" * 64)
    collection.run(store)
    latest = next(v for v in store.load().versions if v.prior_version_id == new.id)
    changes = stored(store)[count:]
    assert [e["event_type"] for e in changes if e["version_id"]] == ["text_version_published"]
    assert any(e["change_reason"] == "source_revision" for e in changes)
    assert readable(new.id) and readable(latest.id)
    # This pin is still public. Changed words and a reused number cannot prove a successor.
    check = bare.post("/currentness", json={"items": [{"version_id": new.id, "locator": "sec_1"}]})
    assert check.status_code == 400 and "correspondence" in check.json()["detail"]


def test_names_withheld_later_take_the_texts_down_with_nothing_told(store, both_decisions, tmp_path):  # noqa: F811
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-case-en", "rw-case", "en")
    collection.add("rw-case-fr", "rw-case", "fr", words="Le Fonds prête.", raw="9" * 64)
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    count = len(stored(store))
    collection.docs["rw-case-en"]["anonymisation"] = "partial"
    collection.docs["rw-case-fr"]["anonymisation"] = "partial"
    collection.run(store)
    changes = stored(store)[count:]
    assert {e["event_type"] for e in changes} == {"withdrawal"} and len(changes) == 2
    assert all(e["payload"]["withdrawal"]["reason_code"] == "privacy" for e in changes)
    for event in (e for e in bare.get("/changes").json()["events"] if e["event_type"] == "withdrawal"):
        assert event["work"] is None and event["version"] is None
    rights = bare.get("/rights/rw-case").json()
    assert rights["record"]["approved_content_hashes"] == [] and "privacy_status" not in rights["record"]
    assert not any("rivacy" in reason for reason in rights["decision"]["reasons"])
    # Nothing later names it either: the next run has nothing to announce.
    count = len(stored(store))
    collection.run(store)
    assert stored(store)[count:] == []
    with store.engine.begin() as conn:
        from changes.record import sweep

        sweep(conn)
    assert stored(store)[count:] == []


def test_what_else_changed_with_names_withheld_waits_for_a_later_run(store, both_decisions, tmp_path):  # noqa: F811
    """Approved again with its details changed and names withheld: the unnamed withdrawal stands alone, and
    the record's new details come out at a later run, not at the next revision."""
    from test_publish import Collection, example_law

    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case")
    collection.run(store)
    count = len(stored(store))
    collection.docs["rw-case"].update(anonymisation="partial", record=example_law())
    collection.run(store)
    changes = stored(store)[count:]
    assert [e["event_type"] for e in changes] == ["withdrawal"]
    assert changes[0]["payload"]["withdrawal"]["reason_code"] == "privacy"
    assert next(s for s in store.load().sources if s.id == "rw-case").title.startswith("Law n° 055/2024")
    # The next run: the new title, named, with nothing to tie it to the night before.
    collection.run(store)
    later = stored(store)[count + 1 :]
    assert [e["event_type"] for e in later] == ["metadata_corrected"]
    assert "title" in later[0]["payload"]["changed_fields"]
    assert later[0]["publication_revision"] > changes[0]["publication_revision"]
    assert next(s for s in store.load().sources if s.id == "rw-case").title == "Example Law n° 009/2026"


def test_a_public_title_naming_someone_withheld_leaves_without_being_named(store, both_decisions, tmp_path):  # noqa: F811
    from test_publish import Collection, named_judgment

    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment())
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert "Bello" in bare.get("/sources/rw-case").json()["title"]
    count = len(stored(store))
    collection.docs["rw-case"].update(anonymisation="partial", record=named_judgment(True))
    collection.run(store)
    assert bare.get("/sources/rw-case").status_code == 404
    changes = [e for e in stored(store)[count:] if e["event_type"] != "coverage_changed"]
    assert [e["event_type"] for e in changes] == ["withdrawal"] and "withdrawal" not in changes[0]["payload"]
    # The next run it is back, without the name, and nothing public holds the name.
    collection.run(store)
    assert "Bello" not in bare.get("/sources/rw-case").json()["title"]
    assert "Bello" not in bare.get("/changes").text


def test_a_record_whose_names_are_withheld_is_not_named_when_it_comes_down(
    store,
    both_decisions,  # noqa: F811
    tmp_path,
):
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case")
    collection.run(store)
    # Marked after approval: the approval lapses with its details, so the whole record comes down too.
    collection.docs["rw-case"].update(anonymisation="full", approved=False)
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert bare.get("/sources/rw-case").status_code == 404
    withdrawals = [e for e in stored(store) if e["event_type"] == "withdrawal"]
    assert withdrawals and all(
        (e["payload"].get("withdrawal") or {}).get("reason_code") not in ("rights_changed", "correction")
        for e in withdrawals
    )


def test_a_confidential_withdrawal_is_never_undone_by_the_nightly_run(
    store,
    both_decisions,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert bare.get("/sources/rw-law").status_code == 200
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", "rw-law"]) == 0
    count = len(stored(store))
    summary = collection.run(store)["countries"]["rw"]
    assert "confidential" in summary["records_skipped"]["rw-law"]
    assert bare.get("/sources/rw-law").status_code == 404 and stored(store)[count:] == []
    assert collection.statuses()["rw-law"]["details"] == "blocked"


def test_an_operator_lifts_a_privacy_block_and_the_next_run_decides(
    store,
    both_decisions,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The block withdraw-confidentially sets is lifted by its own command, with the same authority. Lifting it
    publishes nothing and tells no one anything: the record stays down, its privacy review pending, until a
    publishing run finds a current approval for it."""
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    bare = TestClient(create_v1_app(store, tmp_path, lambda: []))
    text_id = bare.get("/sources/rw-law/versions").json()["items"][0]["id"]
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    with pytest.raises(SystemExit):
        admin.main(["lift-privacy-block", "--work", "rw-law"])  # nothing blocks it yet
    assert admin.main(["withdraw-confidentially", "--work", "rw-law"]) == 0
    count = len(stored(store))
    assert admin.main(["lift-privacy-block", "--work", "rw-law"]) == 0
    assert stored(store)[count:] == []
    assert bare.get("/sources/rw-law").status_code == 404
    assert bare.get(f"/versions/{text_id}/text").status_code == 404
    rights = next(r for r in store.load().rights if r.source_id == "rw-law")
    assert rights.privacy_status == "pending" and not rights.metadata_public
    for again in ("rw-law", "rw-no-such-work"):
        with pytest.raises(SystemExit):
            admin.main(["lift-privacy-block", "--work", again])
    assert stored(store)[count:] == []
    # The next run: the approval is current, so the record returns, and its text with it.
    collection.run(store)
    assert bare.get("/sources/rw-law").status_code == 200
    assert bare.get(f"/versions/{text_id}/text").status_code == 200
    assert collection.statuses()["rw-law"]["details"] == "public"
    [restored] = [e for e in stored(store)[count:] if e["event_type"] == "catalogue_added"]
    assert restored["change_reason"] == "restored"


def test_a_name_withheld_since_it_was_announced_is_told_again_by_no_channel(
    store,
    both_decisions,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """A judgment announced under a party's name, given a title without it, then with the name withheld: what
    was announced before still names her, its own events and the one on the record it supersedes. So it comes
    down in confidence, which stops all of them being served, and returns without the name; no feed, single
    event, inbox, digest or webhook delivery tells the name again."""
    from test_postgres_webhooks import URL, Endpoint, Mailer
    from test_publish import NEUTRAL, Collection, named_judgment

    from accounts import policies
    from accounts.store import TIERS, Accounts
    from changes import worker
    from changes.feed import Feed, _Visibility
    from changes.watches import Watches
    from changes.webhooks import Sealer, Sender, Webhooks, deliver
    from rights.database import PolicyNamespace
    from schema.record import Reference, Relation

    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    supersedes = (Relation(kind="supersedes", target=Reference(citation="Example", work_uri="rw-earlier")),)
    collection = Collection(tmp_path)
    collection.add(
        "rw-earlier", "rw-earlier", record=named_judgment(title="Example Holdings v Revenue Board")
    )
    collection.run(store)
    # An organisation's monitor of Rwanda, with a webhook endpoint, from here on.
    with store.engine.connect() as conn:
        accounts = Accounts(store.engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))
    accounts.set_tiers(json.loads(TIERS.read_text()))
    signed = accounts.sign_in(
        issuer="https://login.example.test/",
        subject="email|a",
        method="email",
        email="a@example.org",
        label="a",
    )
    owner = signed["id"]
    accounts.accept_policies(owner, dict(policies.CURRENT))
    organisation = accounts.welcome(owner, "Amina", "Amina")
    accounts.grant_access(
        "op",
        organisation,
        tier="developer",
        scope={"jurisdictions": ["rw"]},
        source="manual",
        ends_at=None,
        reason="Test",
    )
    watches = Watches(accounts)
    watches.set_preferences(owner, {"timezone": "Africa/Kigali", "daily_time": "07:00", "weekly_day": 1})
    monitor = watches.create(
        owner, organisation, {"name": "Rwanda", "filters": {"jurisdiction": ["rw"]}, "email": "weekly"}
    )
    receiver = Endpoint()
    hooks = Webhooks(
        accounts,
        Sender(resolver=lambda host: ["93.184.216.34"], transport=receiver),
        Sealer({"k": b"k" * 32}, "k"),
    )
    hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor["id"]]})
    worker.match(accounts)

    # Announced under her name, with the record it supersedes; then given a title without it.
    collection.add(
        "rw-case", "rw-case", words="The appeal is allowed.", record=named_judgment(relations=supersedes)
    )
    collection.run(store)
    collection.docs["rw-case"]["record"] = named_judgment(title=NEUTRAL, relations=supersedes)
    collection.run(store)
    client = TestClient(create_app(store=store))
    assert "Bello" not in client.get("/sources/rw-case").text
    worker.match(accounts)  # matched while public: in the inbox, and waiting to be delivered

    def channels() -> dict[str, str]:
        found = {
            path: client.get(path).text
            for path in (
                "/changes?limit=100", "/site/v1/changes?limit=100", "/changes/recent", "/changes/feed.atom",
                "/changes/feed.rss", "/site/v1/changes/feed.atom", "/site/v1/changes/feed.rss",
            )
        }  # fmt: skip
        logged = stored(store)
        found |= {f"/changes/{e['event_id']}": client.get(f"/changes/{e['event_id']}").text for e in logged}
        with store.engine.connect() as conn:
            for keyed in (True, False):
                reader, visible = Feed(conn, None, keyed=keyed), _Visibility(conn)
                found[f"projected keyed={keyed}"] = json.dumps(
                    [reader.project(dict(e), visible) for e in logged], default=str
                )
        found["inbox"] = json.dumps(watches.inbox(owner, organisation, BASE), default=str)
        return found

    def naming(found):
        return sorted(path for path, body in found.items() if "Bello" in body)

    before = naming(channels())
    assert {"/changes?limit=100", "/changes/feed.atom", "/changes/feed.rss", "inbox"} <= set(before)
    [effect] = [e for e in stored(store) if e["event_type"] == "legal_effect_recorded"]
    assert effect["work_id"] == "rw-earlier" and "Bello" in effect["payload"]["summary"]
    assert f"/changes/{effect['event_id']}" in before  # another record's event names her

    # Her name withheld: nothing public of the record names her now, but what the log tells of it does.
    collection.docs["rw-case"].update(
        anonymisation="partial", record=named_judgment(True, title=NEUTRAL, relations=supersedes)
    )
    assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 1
    assert client.get("/sources/rw-case").status_code == 404
    collection.run(store)
    assert client.get("/sources/rw-case").json()["title"] == NEUTRAL
    assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 0  # and it stays
    worker.match(accounts)
    assert naming(channels()) == []
    mailer = Mailer()
    due = datetime.now(UTC) + timedelta(days=8)
    worker.match(accounts, now=due)  # a digest window closes only once matching has completed through it
    worker.digests(accounts, mailer, BASE, now=due)
    assert mailer.sent and not [m.subject for m in mailer.sent if "Bello" in m.text]
    deliver(accounts, hooks, Mailer(), BASE)
    sent = [payload for payload, _ in receiver.deliveries()]
    assert sent and not [p["event"]["event_id"] for p in sent if "Bello" in json.dumps(p)]
    # The record it supersedes is told of the link again, under the title the record has now.
    shown = client.get("/changes", params={"limit": 100}).json()["events"]
    assert any(
        e["event_type"] == "legal_effect_recorded"
        and (e["legal_effect"].get("by") or {}).get("title") == NEUTRAL
        for e in shown
    )


def test_a_text_too_large_for_the_record_page_is_named_with_the_bytes_the_site_sends(
    store,
    both_decisions,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """In PostgreSQL the site chooses a text from the gate columns (PRD-06): what a run measures from the
    catalogue it is about to save is still what the site sends, and the text is published and named."""
    from test_publish import Collection
    from test_record_page_bound import _asks

    from api import reader, site
    from operations import record_page

    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête aux étudiants. " * 20, raw="9" * 64)
    first = collection.run(store)["countries"]["rw"]
    assert first["texts"]["published"] == 2 and first["texts_too_large"] == {}
    client = TestClient(site.create_site_app(store, tmp_path))
    texts = {v.id: v for v in store.load().versions if v.source_id == "rw-law"}
    with monkeypatch.context() as bound:
        bound.setattr(reader, "MAX_TEXT_BYTES", 0)
        measured = {u.version: u.size for u in record_page.unshown(store.load(), "rw")}
    assert set(measured) == set(texts)
    for version, held in texts.items():
        answers = [client.get("/sources/rw-law/text", params=asked) for asked in _asks(held)]
        assert {answer.status_code for answer in answers} == {200}
        sent = [len(a.content) for a in answers if a.json()["text"]["id"] == version]
        assert measured[version] == max(sent), held.language
    largest = max(measured, key=measured.get)
    assert texts[largest].language == "fr"
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", measured[largest] - 1)
    monkeypatch.setattr(publish, "run_inputs", lambda *_: "f" * 64)  # a deploy: the run is full
    why = f"its answer is up to {measured[largest]:,} bytes; the page reads at most {measured[largest] - 1:,}"
    for dry_run in (True, False):
        rw = collection.run(store, dry_run=dry_run)["countries"]["rw"]
        assert rw["texts_too_large"] == {"rw-law (fr)": why} and rw["texts"]["unchanged"] == 2
    assert collection.statuses()["rw-law-fr"]["reason"] == f"{record_page.TOO_LARGE}: {why}"
    assert collection.statuses()["rw-law-en"]["reason"] == ""
    # Published all the same: the page is refused the French text and opens the English one.
    assert sorted(v.language for v in public_corpus(store.load()).versions) == ["en", "fr"]
    refused = client.get("/sources/rw-law/text", params={"version": "ver-replaced", "language": "fr"})
    assert refused.status_code == 413 and refused.json()["code"] == "result_too_large"
    assert client.get("/sources/rw-law/text", params={"language": "en"}).status_code == 200


def test_publication_checks_legacy_page_against_bound_original(store, tmp_path, monkeypatch, both_decisions):
    from test_postgres_series_publishing import appearance, export, rows
    from test_publish import Collection

    collection = Collection(tmp_path)
    collection.add("rw-doc", "rw-law", page_count=None)
    pages = [{"text": "first"}, {"text": "second"}, {"text": "last"}]
    monkeypatch.setattr(collection, "reading", lambda _: {"pages": pages}, raising=False)
    published = appearance(1, "rw-law", url=False)
    evidence = {"document": "rw-doc", "page": 9999, "raw_hash": collection.docs["rw-doc"]["raw"]}
    published["evidence"] = evidence
    monkeypatch.setattr("workbench.series.export", lambda _: export(published))
    collection.run(store, full=True)
    assert rows(store, "source_publication", "corpus") == []
    evidence["page"] = 3
    collection.run(store, full=True)
    assert len(rows(store, "source_publication", "corpus")) == 1
    pages.pop()
    collection.run(store, full=True)
    assert rows(store, "source_publication", "corpus") == []
    evidence["page"] = 1

    def missing(_):
        raise FileNotFoundError

    monkeypatch.setattr(collection, "reading", missing)
    collection.run(store, full=True)
    assert rows(store, "source_publication", "corpus") == []
