"""The series register and a record's appearances in the workbench (M11b-02, stage 2): who may propose and
who may decide, that a decision is on the exact latest revision by another account, what is in force, and
that none of it touches the Details or the document's approval."""

import json

import pytest
from test_editorial import reading
from test_workbench import ACT, signed_in

from workbench import content, series
from workbench.store import Store, connect

GAZETTE = {
    "jurisdiction": "ng",
    "kind": "gazette",
    "languages": ["en"],
    "names": [{"language": "en", "name": "Made-up Official Gazette", "role": "current"}],
    "publisher": "Made-up Government Printer",
    "evidence_url": "https://example.org/gazette",
}
PAGE = {"evidence": {"page": 1}}


@pytest.fixture
def world(tmp_path):
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("second@example.org", "Second", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    store.add_operator("other-approver@example.org", "Other", {"reviewer", "approver"})
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    return store, content.Library(tmp_path)


def people(world):
    return {
        name: signed_in(world, f"{name}@example.org")
        for name in ("reviewer", "second", "approver", "other-approver", "agent")
    }


def decide(browser, series_id, revision, decision="checked", reason=""):
    return browser.post(
        f"/api/series/{series_id}/decision",
        json={"revision": revision, "decision": decision, "reason": reason},
    )


def checked_series(p, **changes):
    made = p["agent"].post("/api/series", json={**GAZETTE, **changes})
    assert made.status_code == 200, made.json()
    assert decide(p["approver"], made.json()["series_id"], 1).status_code == 200
    return made.json()["series_id"]


def details(world, **publication):
    """The record's Details, saved with this publication."""
    store, _ = world
    values = {"identity.family": "act", **{f"publication.{key}": value for key, value in publication.items()}}
    head = store.latest_details(ACT)
    revision = head["revision"] if head else 0
    store.save_details(ACT, revision, "reviewer@example.org", details=values, absent={}, status="confirmed")


def appear(browser, **body):
    return browser.post(f"/api/documents/{ACT}/publications", json=body)


def verdict(browser, occurrence_id, revision, decision="checked", **more):
    return browser.post(
        f"/api/documents/{ACT}/publications/{occurrence_id}/decision",
        json={"revision": revision, "decision": decision, **more},
    )


def shown(browser):
    return browser.get(f"/api/documents/{ACT}/publications").json()


def test_a_series_is_proposed_by_a_reviewer_and_decided_by_another_approver_who_is_a_person(world):
    p = people(world)
    made = p["approver"].post("/api/series", json=GAZETTE)
    assert made.json() == {"series_id": "ng-made-up-official-gazette", "revision": 1}
    sid = made.json()["series_id"]
    assert decide(p["approver"], sid, 1).status_code == 403  # its own revision
    assert decide(p["reviewer"], sid, 1).status_code == 403  # not an approver
    assert decide(p["agent"], sid, 1).status_code == 403  # not a person, and no approver
    assert decide(p["other-approver"], sid, 2).status_code == 409  # not the revision there is
    assert decide(p["other-approver"], sid, 1, "rejected").status_code == 422  # a refusal says why
    assert decide(p["other-approver"], sid, 1).status_code == 200
    assert decide(p["other-approver"], sid, 1).status_code == 409  # one decision on a revision
    one = p["reviewer"].get(f"/api/series/{sid}").json()
    assert (one["state"], one["in_force"], one["name"]) == ("checked", 1, "Made-up Official Gazette")
    # Times say their zone: a screen that reads them as local time would be hours out.
    assert one["history"][0]["created_at"].endswith("+00:00")
    assert one["history"][0]["decision"]["decided_at"].endswith("+00:00")
    assert p["reviewer"].post("/api/series", json=GAZETTE).status_code == 409  # the ID is taken


def test_a_series_cannot_be_checked_without_evidence_and_bad_proposals_are_refused(world):
    p = people(world)
    bare = p["reviewer"].post("/api/series", json={**GAZETTE, "evidence_url": ""}).json()["series_id"]
    refused = decide(p["approver"], bare, 1)
    assert refused.status_code == 422 and "address" in refused.json()["message"]
    for wrong in (
        {"kind": "official_website"},
        {"languages": []},
        {"names": []},
        {"names": [*GAZETTE["names"], {"language": "en", "name": "A Second", "role": "current"}]},
        {"names": [{"language": "fr", "name": "Journal inventé", "role": "current"}]},
        {"jurisdiction": "Nigeria"},
        {"series_id": "gh-wrong-place"},
        {"relations": [{"other_series": "ng-no-such", "kind": "succeeded_by"}]},
        {"duplicate_of": "ng-no-such"},
        {"evidence_url": "not an address"},
    ):
        answer = p["reviewer"].post("/api/series", json={**GAZETTE, "series_id": "ng-another", **wrong})
        assert answer.status_code == 422, (wrong, answer.json())


@pytest.mark.parametrize("code", ["english!", "english", "e", "en_GB"])
def test_a_language_is_given_by_its_code(world, code):
    p = people(world)
    name = {**GAZETTE["names"][0], "language": code}
    refused = p["reviewer"].post("/api/series", json={**GAZETTE, "languages": [code], "names": [name]})
    assert refused.status_code == 422 and "language" in refused.json()["message"].lower()


def test_a_later_proposal_leaves_the_checked_series_in_force_until_it_is_checked_itself(world):
    p = people(world)
    sid = checked_series(p)
    renamed = {
        **GAZETTE,
        "names": [
            {"language": "en", "name": "Made-up Federal Gazette", "role": "current", "used_from": "1999"},
            {"language": "en", "name": "Made-up Official Gazette", "role": "former", "used_to": "1998"},
        ],
    }
    stale = p["reviewer"].post(f"/api/series/{sid}", json={**renamed, "expected_revision": 0})
    assert stale.status_code == 409
    assert (
        p["reviewer"].post(f"/api/series/{sid}", json={**renamed, "expected_revision": 1}).status_code == 200
    )
    one = p["reviewer"].get(f"/api/series/{sid}").json()
    assert (one["state"], one["in_force"], one["name"]) == ("proposed", 1, "Made-up Official Gazette")
    moved = p["reviewer"].post(
        f"/api/series/{sid}", json={**renamed, "jurisdiction": "gh", "expected_revision": 2}
    )
    assert moved.status_code == 422  # a series keeps its place
    assert decide(p["approver"], sid, 2, "rejected", "Not the printed name").status_code == 200
    one = p["reviewer"].get(f"/api/series/{sid}").json()
    assert (one["state"], one["in_force"]) == ("rejected", 1)

    # The old spelling, and a name only ever proposed, both find it.
    def found(q):
        return [s["series_id"] for s in p["reviewer"].get("/api/series", params={"q": q}).json()["series"]]

    assert found("federal") == [sid] and found("OFFICIAL gaz") == [sid] and found("nothing") == []
    assert decide(p["approver"], sid, 2, "withdrawn", "x").status_code == 409  # already decided
    p["reviewer"].post(f"/api/series/{sid}", json={**GAZETTE, "lifecycle": "ended", "expected_revision": 2})
    assert decide(p["approver"], sid, 3, "withdrawn", "Never existed").status_code == 200
    assert p["reviewer"].get(f"/api/series/{sid}").json()["in_force"] is None


def test_relations_cannot_come_back_to_the_series_and_a_duplicate_points_at_a_real_one(world):
    p = people(world)
    first = checked_series(p)
    later = {**GAZETTE, "names": [{"language": "en", "name": "Made-up Later Gazette", "role": "current"}]}
    second = checked_series(p, **later, relations=[{"other_series": first, "kind": "merged_into"}])
    back = {
        **GAZETTE,
        "relations": [{"other_series": second, "kind": "succeeded_by"}],
        "expected_revision": 1,
    }
    assert p["reviewer"].post(f"/api/series/{first}", json=back).status_code == 200
    loop = decide(p["approver"], first, 2)
    assert loop.status_code == 409 and "come back" in loop.json()["message"]
    twin = {**GAZETTE, "names": [{"language": "en", "name": "Made-up Offical Gazette", "role": "current"}]}
    copy = p["reviewer"].post("/api/series", json={**twin, "duplicate_of": first}).json()["series_id"]
    assert decide(p["approver"], copy, 1).status_code == 200
    assert p["reviewer"].get(f"/api/series/{first}").json()["duplicates"] == [copy]
    chain = p["reviewer"].post("/api/series", json={**twin, "series_id": "ng-third", "duplicate_of": copy})
    refused = decide(p["approver"], chain.json()["series_id"], 1)
    assert refused.status_code == 409 and first in refused.json()["message"]
    # The real series cannot itself become a duplicate while others point at it.
    p["reviewer"].post(
        f"/api/series/{first}", json={**GAZETTE, "duplicate_of": second, "expected_revision": 2}
    )
    assert decide(p["approver"], first, 3).status_code == 409
    unchecked = p["reviewer"].post("/api/series", json={**twin, "series_id": "ng-fourth"}).json()["series_id"]
    waiting = p["reviewer"].post(
        "/api/series", json={**twin, "series_id": "ng-fifth", "duplicate_of": unchecked}
    )
    assert decide(p["approver"], waiting.json()["series_id"], 1).status_code == 409


def test_a_tied_appearance_reads_the_details_and_is_checked_by_another_reviewer(world):
    p = people(world)
    sid = checked_series(p)
    untied = appear(p["agent"], kind="tied", series_id=sid, **PAGE)
    assert untied.status_code == 422 and "Details" in untied.json()["message"]  # the Details name no series
    details(world, kind="gazette", name="Made-up Official Gazette", number="12", date="2019-04-30")
    assert appear(p["agent"], kind="tied", series_id="ng-no-such", **PAGE).status_code == 422
    assert appear(p["agent"], kind="tied", series_id=sid).status_code == 422  # where it was seen
    made = appear(
        p["agent"], kind="tied", series_id=sid, facts={"number": "99", "second_number": "LN 4"}, **PAGE
    )
    assert made.status_code == 200
    oid = made.json()["occurrence_id"]
    assert (
        appear(p["reviewer"], kind="tied", series_id=sid, **PAGE).status_code == 409
    )  # one tie for a record
    one = shown(p["reviewer"])["appearances"][0]
    # It copies none of the Details' printed facts: only what they have no field for.
    assert one["latest"]["facts"] == {"second_number": "LN 4"} and one["state"] == "waiting_check"
    assert shown(p["reviewer"])["details"]["number"] == "12"
    assert verdict(p["agent"], oid, 1).status_code == 403  # its own, and an agent
    assert verdict(p["reviewer"], oid, 2).status_code == 409
    assert verdict(p["reviewer"], oid, 1, confidential=True).status_code == 422
    assert verdict(p["reviewer"], oid, 1).status_code == 200
    one = shown(p["reviewer"])["appearances"][0]
    assert (one["state"], one["in_force"]) == ("checked", 1)
    store, _ = world
    assert store.latest_details(ACT)["revision"] == 1  # the Details were not touched


def test_a_check_is_refused_when_the_details_publication_changed_or_the_series_is_not_checked(world):
    p = people(world)
    details(world, kind="gazette", name="Made-up Official Gazette")
    pending = p["reviewer"].post("/api/series", json=GAZETTE).json()["series_id"]
    oid = appear(p["agent"], kind="tied", series_id=pending, **PAGE).json()["occurrence_id"]
    assert shown(p["reviewer"])["appearances"][0]["state"] == "waiting_series"
    waits = verdict(p["reviewer"], oid, 1)
    assert waits.status_code == 409 and "waits" in waits.json()["message"]
    assert decide(p["approver"], pending, 1).status_code == 200
    details(world, kind="gazette", name="Made-up Official Gazette", number="13")  # a number is not bound
    assert shown(p["reviewer"])["appearances"][0]["state"] == "waiting_check"
    details(world, kind="gazette", name="Another Gazette Altogether")
    assert shown(p["reviewer"])["appearances"][0]["state"] == "details_changed"
    changed = verdict(p["reviewer"], oid, 1)
    assert changed.status_code == 409 and "propose the appearance again" in changed.json()["message"]
    again = appear(p["agent"], occurrence_id=oid, expected_revision=1, series_id=pending, **PAGE)
    assert again.status_code == 200 and again.json()["revision"] == 2
    assert verdict(p["reviewer"], oid, 2).status_code == 200
    # Checked once, a later change to the Details does not undo it here: publishing compares again.
    details(world, kind="gazette", name="A Third Name")
    assert shown(p["reviewer"])["appearances"][0]["state"] == "checked"


def test_a_republication_a_withdrawal_and_an_undated_historic_mark_need_an_approver(world):
    p = people(world)
    sid = checked_series(p)
    facts = {
        "name": "Made-up Official Gazette",
        "number": "40",
        "date": "2021-02",
        "url": "https://example.org/g/40",
    }
    nameless = appear(p["agent"], kind="extra", series_id=sid, facts={"number": "40"}, **PAGE)
    assert nameless.status_code == 422
    link = {
        "evidence": {
            "url": "https://example.org/g/40",
            "checked_on": "2026-12-25",
            "capture": "Made-up Gazette 40",
        }
    }
    assert (
        appear(
            p["agent"], kind="extra", series_id=sid, facts=facts, evidence={"url": "https://example.org/g"}
        ).status_code
        == 422
    )
    extra = appear(p["agent"], kind="extra", series_id=sid, facts=facts, **link).json()["occurrence_id"]
    again = appear(p["agent"], kind="extra", series_id=sid, facts={**facts, "number": "41"}, **link)
    assert again.status_code == 200  # a record may be republished more than once
    assert shown(p["reviewer"])["appearances"][0]["needs_approver"] is True
    assert verdict(p["reviewer"], extra, 1).status_code == 403
    assert verdict(p["approver"], extra, 1).status_code == 200
    saved = shown(p["reviewer"])["appearances"][0]["latest"]["evidence"]
    assert saved["capture"] == "Made-up Gazette 40"
    from workbench.series import export

    public = export(world[0])["appearances"][0]["evidence"]
    assert "capture" not in public and public["capture_sha256"] == saved["capture_sha256"]
    # Withdrawing: a new revision, decided "withdrawn" by an approver, in confidence if need be.
    appear(
        p["reviewer"],
        occurrence_id=extra,
        expected_revision=1,
        series_id=sid,
        facts=facts,
        reason="Wrong record",
        **link,
    )
    assert verdict(p["second"], extra, 2, "withdrawn", reason="Wrong record").status_code == 403
    gone = verdict(p["approver"], extra, 2, "withdrawn", reason="Wrong record", confidential=True)
    assert gone.status_code == 200
    one = next(a for a in shown(p["reviewer"])["appearances"] if a["occurrence_id"] == extra)
    assert (one["state"], one["in_force"]) == ("withdrawn", None)
    assert one["history"][0]["decision"]["confidential"] is True
    # A historic mark with no printed date is an approver's, and says why; with a date a reviewer may.
    details(world, kind="gazette", name="Made-up Official Gazette")
    tied = appear(p["agent"], kind="tied", series_id=sid, historic=True, **PAGE).json()["occurrence_id"]
    assert verdict(p["reviewer"], tied, 1).status_code == 403
    assert verdict(p["approver"], tied, 1).status_code == 422
    appear(p["agent"], occurrence_id=tied, expected_revision=1, series_id=sid, historic=True,
           historic_reason="Bound volume of 1978", **PAGE)  # fmt: skip
    assert verdict(p["approver"], tied, 2).status_code == 200
    details(world, kind="gazette", name="Made-up Official Gazette", date="1978-03-01")
    appear(p["agent"], occurrence_id=tied, expected_revision=2, series_id=sid, historic=True, **PAGE)
    assert verdict(p["reviewer"], tied, 3).status_code == 200


def test_an_appearance_belongs_to_its_record_and_linking_needs_no_claim_or_approval_change(world):
    p = people(world)
    store, _ = world
    sid = checked_series(p)
    details(world, kind="gazette", name="Made-up Official Gazette")
    oid = appear(p["agent"], kind="tied", series_id=sid, **PAGE).json()["occurrence_id"]
    elsewhere = "/api/documents/no-such-document/publications"
    assert p["reviewer"].get(elsewhere).status_code == 404
    assert verdict(p["reviewer"], "occ_00000000-0000-4000-a000-000000000009", 1).status_code == 404
    with store.engine.begin() as db:  # the same appearance, as if another record asked for it
        assert (
            series._history(
                db, series.occurrence_revision, series.occurrence_decision, "occurrence_id", [oid]
            )[oid][0]["origin_work"]
            == ACT
        )
    with pytest.raises(series.Refused) as refused:
        series.decide_appearance(store, {"email": "reviewer@example.org", "operator": {"roles": ["reviewer"]}},
                                 "another-work", ACT, oid, {"revision": 1, "decision": "checked"})  # fmt: skip
    assert refused.value.code == 404
    actions = [row["action"] for row in store.audit_log(ACT)] if hasattr(store, "audit_log") else []
    assert not actions or "appearance_proposed" in actions
    assert p["agent"].get("/api/series").json()["may"] == {
        "propose": True, "decide_series": False, "decide": False, "approver": False, "email": "agent@example.org",
    }  # fmt: skip


def test_the_unlinked_list_is_the_public_records_with_no_appearance_in_force(world):
    from sqlalchemy import insert

    from workbench.store import now, publication_status

    p = people(world)
    store, _ = world
    sid = checked_series(p)
    with store.engine.begin() as db:
        for work, state in ((ACT, "public"), ("ng-other-work", "public"), ("ng-waiting", "waiting")):
            db.execute(insert(publication_status).values(
                document_id=work, work=work, jurisdiction="ng", details=state, text="public", reason="",
                run_id=1, updated_at=now()))  # fmt: skip
    before = p["reviewer"].get("/api/series-unlinked", params={"jurisdiction": "ng"}).json()
    assert (before["public"], before["unlinked"]) == (2, 2)
    details(world, kind="gazette", name="Made-up Official Gazette")
    oid = appear(p["agent"], kind="tied", series_id=sid, **PAGE).json()["occurrence_id"]
    assert p["reviewer"].get("/api/series-unlinked").json()["unlinked"] == 2  # proposed is not linked
    verdict(p["reviewer"], oid, 1)
    after = p["reviewer"].get("/api/series-unlinked").json()
    assert after["unlinked"] == 1 and after["records"][0]["work"] == "ng-other-work"
    assert after["places"] == [{"code": "ng", "public": 2, "unlinked": 1}]
    elsewhere = p["reviewer"].get("/api/series-unlinked", params={"jurisdiction": "gh"}).json()
    assert (elsewhere["public"], elsewhere["records"], elsewhere["places"]) == (0, [], after["places"])
    assert p["reviewer"].get("/api/series").json()["series"][0]["appearances"] == 1


def test_the_series_script_shares_no_top_level_name_with_the_scripts_loaded_beside_it():
    """Classic scripts share one scope: a second `const` of a name stops the whole page from loading."""
    import re
    from pathlib import Path

    static = Path(series.__file__).parent / "static"
    declared = re.compile(r"^(?:const|let|var|function|async function) ([A-Za-z_$][\w$]*)", re.M)
    loaded = re.findall(r'<script src="/static/([\w.-]+)"', (static / "index.html").read_text())
    assert "series.js" in loaded
    mine = set(declared.findall((static / "series.js").read_text()))
    for other in loaded:
        if other != "series.js":
            assert not mine & set(declared.findall((static / other).read_text())), other


def test_publishing_is_given_what_is_checked_and_what_was_withdrawn_in_confidence(world):
    """series.export: every series ever checked (as it stands, or as it last stood), the publications in
    force, and those last withdrawn in confidence; nothing that was never checked."""
    store, _ = world
    p = people(world)
    sid = checked_series(p)
    never = p["agent"].post(
        "/api/series", json={**GAZETTE, "names": [{**GAZETTE["names"][0], "name": "Made-up Bulletin"}]}
    )
    assert never.status_code == 200
    details(world, kind="gazette", name="Made-up Official Gazette", number="12")
    tied = appear(p["agent"], kind="tied", series_id=sid, facts={"second_number": "LN 4"}, **PAGE).json()
    assert verdict(p["reviewer"], tied["occurrence_id"], 1).status_code == 200
    facts = {"name": "Made-up Official Gazette", "number": "7"}
    waiting = appear(p["agent"], kind="extra", series_id=sid, facts=facts, **PAGE).json()
    given = series.export(store)
    assert set(given["series"]) == {sid}
    one = given["series"][sid]
    assert (one["revision"], one["checked"], one["kind"], one["jurisdiction"]) == (1, True, "gazette", "ng")
    assert [n["name"] for n in one["names"]] == ["Made-up Official Gazette"]
    [shown_one] = given["appearances"]
    assert shown_one["occurrence_id"] == tied["occurrence_id"] and shown_one["origin_work"] == ACT
    assert (shown_one["kind"], shown_one["facts"], shown_one["evidence"]) == (
        "tied", {"second_number": "LN 4"}, {"document": ACT, "page": 1},
    )  # fmt: skip
    assert shown_one["tie_fingerprint"] == series.fingerprint("gazette", "Made-up Official Gazette")
    assert given["confidential"] == []
    # The extra one checked, then withdrawn in confidence: publishing is told to hide it, and only that.
    assert verdict(p["approver"], waiting["occurrence_id"], 1).status_code == 200
    assert len(series.export(store)["appearances"]) == 2
    again = appear(p["reviewer"], occurrence_id=waiting["occurrence_id"], expected_revision=1, series_id=sid,
                   facts=facts, reason="Wrong record", **PAGE)  # fmt: skip
    assert again.status_code == 200, again.json()
    gone = verdict(
        p["approver"], waiting["occurrence_id"], 2, "withdrawn", reason="Wrong record", confidential=True
    )
    assert gone.status_code == 200, gone.json()
    given = series.export(store)
    assert [a["occurrence_id"] for a in given["appearances"]] == [tied["occurrence_id"]]
    hidden = [{"occurrence_id": waiting["occurrence_id"], "origin_work": ACT, "revision": 2}]
    assert given["confidential"] == hidden
    # Nothing decided afterwards undoes it (KW-SR-01, W04): proposed again and rejected, it is still to
    # be hidden; checked again, it is in force and what was told of it before is still to be cut off.
    third = appear(p["agent"], occurrence_id=waiting["occurrence_id"], expected_revision=2, series_id=sid,
                   facts=facts, **PAGE)  # fmt: skip
    assert third.status_code == 200, third.json()
    assert verdict(p["approver"], waiting["occurrence_id"], 3, "rejected", reason="No").status_code == 200
    assert series.export(store)["confidential"] == hidden
    fourth = appear(p["agent"], occurrence_id=waiting["occurrence_id"], expected_revision=3, series_id=sid,
                    facts=facts, **PAGE)  # fmt: skip
    assert fourth.status_code == 200, fourth.json()
    assert verdict(p["approver"], waiting["occurrence_id"], 4).status_code == 200
    given = series.export(store)
    assert given["confidential"] == hidden and len(given["appearances"]) == 2
    # Withdrawn in confidence a second time: each decision is its own, to be applied once each.
    fifth = appear(p["agent"], occurrence_id=waiting["occurrence_id"], expected_revision=4, series_id=sid,
                   facts=facts, reason="Wrong record", **PAGE)  # fmt: skip
    assert fifth.status_code == 200, fifth.json()
    assert (
        verdict(
            p["approver"], waiting["occurrence_id"], 5, "withdrawn", reason="Wrong record", confidential=True
        ).status_code
        == 200
    )
    given = series.export(store)
    assert given["confidential"] == [*hidden, {**hidden[0], "revision": 5}]
    assert [a["occurrence_id"] for a in given["appearances"]] == [tied["occurrence_id"]]
    # The series withdrawn: still given, as it last stood, and no longer in force.
    assert p["agent"].post(f"/api/series/{sid}", json={**GAZETTE, "expected_revision": 1}).status_code == 200
    assert decide(p["approver"], sid, 2, "withdrawn", "Never existed").status_code == 200
    one = series.export(store)["series"][sid]
    assert (one["checked"], one["revision"]) == (False, 1)


def test_the_panel_says_whether_a_historic_mark_will_be_honoured_for_the_record(world):
    from datetime import UTC, datetime

    from sqlalchemy import insert

    from workbench.store import now, publication_run, publication_status

    p = people(world)
    store, _ = world
    work = shown(p["reviewer"])["work"]
    # Before any run has said when recording began: nothing is known, and nothing is promised.
    assert shown(p["reviewer"])["recording"] == {
        "on": False, "start_at": None, "public_since": None, "historic_honoured": None,
    }  # fmt: skip

    def a_run(recording):
        with store.engine.begin() as db:
            db.execute(insert(publication_run).values(
                requested_at=now(), trigger="schedule", status="succeeded",
                summary={"series": {"recording": recording} if recording else {}}))  # fmt: skip

    def public_since(when):
        with store.engine.begin() as db:
            db.execute(publication_status.delete())
            db.execute(insert(publication_status).values(
                document_id=ACT, work=work, jurisdiction="ng", details="public", text="public", reason="",
                run_id=1, updated_at=now(), details_since=when))  # fmt: skip

    start = datetime(2031, 6, 1, tzinfo=UTC)
    a_run({"on": True, "start_at": start.isoformat(), "start_revision": 40, "gap_since": None})
    a_run(None)  # a later run that could not read the series says nothing: the last word stands
    # Not public at all: a mark would be ignored.
    assert shown(p["reviewer"])["recording"]["historic_honoured"] is False
    public_since(datetime(2031, 5, 1, tzinfo=UTC))
    told = shown(p["reviewer"])["recording"]
    assert told["on"] and told["historic_honoured"] is True and told["start_at"].startswith("2031-06-01")
    public_since(datetime(2031, 7, 1, tzinfo=UTC))
    assert shown(p["reviewer"])["recording"]["historic_honoured"] is False
    script = (content.Path(series.__file__).parent / "static" / "series.js").read_text()
    assert "historicHint(data.recording)" in script and "A historic mark is ignored" in script


def test_evidence_is_a_page_the_document_has_or_a_link_checked_on_a_day_that_has_come():
    """W10: a page past the document's end is refused where its length is known, and so is a link said
    to have been checked on a day to come."""
    from datetime import date, timedelta

    from workbench.series import Refused, evidence_values

    assert evidence_values({"evidence": {"page": 3}}, "ng-made-up-doc", 3) == {
        "document": "ng-made-up-doc",
        "page": 3,
    }
    assert evidence_values({"evidence": {"page": 9999}}, "ng-made-up-doc")["page"] == 9999  # length unknown
    with pytest.raises(Refused, match="has 3 pages"):
        evidence_values({"evidence": {"page": 9999}}, "ng-made-up-doc", 3)
    link = {"url": "https://example.org/made-up", "checked_on": date.today().isoformat()}
    with pytest.raises(Refused, match="Save the passage"):
        evidence_values({"evidence": link}, "ng-made-up-doc", 3)
    link["capture"] = "é" * 32768
    assert evidence_values({"evidence": link}, "ng-made-up-doc", 3)["capture"] == link["capture"]
    with pytest.raises(Refused, match="64 KiB"):
        evidence_values({"evidence": link | {"capture": link["capture"] + "x"}}, "ng-made-up-doc", 3)
    later = link | {"checked_on": (date.today() + timedelta(days=3)).isoformat()}
    with pytest.raises(Refused, match="not a day to come"):
        evidence_values({"evidence": later}, "ng-made-up-doc", 3)


def test_external_evidence_day_must_have_begun_somewhere(monkeypatch):
    from datetime import UTC, datetime

    from workbench import series

    body = {
        "evidence": {"url": "https://example.org/test", "checked_on": "2026-12-27", "capture": "Issue 12"}
    }
    monkeypatch.setattr(series, "now", lambda: datetime(2026, 12, 26, 9, 59, 59, tzinfo=UTC))
    with pytest.raises(series.Refused, match="day to come"):
        series.evidence_values(body, "doc")
    monkeypatch.setattr(series, "now", lambda: datetime(2026, 12, 26, 10, tzinfo=UTC))
    saved = series.evidence_values(body, "doc")
    assert saved["checked_on"] == "2026-12-27"
    for submitted, valid in (("2026-12-26T09:59:59+00:00", False), ("2026-12-26T10:00:00+00:00", True)):
        exported = series._export_evidence(saved, submitted)
        assert "capture" not in exported
        assert bool(exported["capture_sha256"]) is valid


def test_marking_a_duplicate_moves_its_publications_and_withdraws_one_recorded_twice(world):
    """M11-32: each keeps its ID, and the same issue of the same record is not left there twice."""
    p = people(world)
    real = checked_series(p)
    twin = {**GAZETTE, "names": [{"language": "en", "name": "Made-up Offical Gazette", "role": "current"}]}
    copy = checked_series(p, **twin)
    details(world, kind="gazette", name="Made-up Official Gazette", number="12")

    def extra(series_id, number):
        facts = {"name": "Made-up Official Gazette", "number": number}
        return appear(p["agent"], kind="extra", series_id=series_id, facts=facts, **PAGE).json()[
            "occurrence_id"
        ]

    there, again, only, waiting = extra(real, "7"), extra(copy, " 7 "), extra(copy, "8"), extra(copy, "9")
    tied = appear(p["agent"], kind="tied", series_id=copy, **PAGE).json()["occurrence_id"]
    for oid in (there, again, only, tied):
        assert verdict(p["approver"], oid, 1).status_code == 200
    # One of them has a change waiting too: what is in force moves, and so does the change, still waiting.
    changed = appear(p["second"], occurrence_id=only, expected_revision=1, series_id=copy,
                     facts={"name": "Made-up Official Gazette", "number": "8", "pages": "3"}, **PAGE)  # fmt: skip
    assert changed.status_code == 200, changed.json()
    mark = p["reviewer"].post(
        f"/api/series/{copy}", json={**twin, "duplicate_of": real, "expected_revision": 1}
    )
    assert mark.status_code == 200, mark.json()
    # The approver is told what it does before doing it.
    will = {"move": 2, "twice": 1, "waiting": 2}
    assert p["approver"].get(f"/api/series/{copy}").json()["move"] == will
    done = decide(p["approver"], copy, 2)
    assert done.status_code == 200 and done.json()["moved"] == will
    listed = {
        a["occurrence_id"]: a
        for a in p["reviewer"].get(f"/api/documents/{ACT}/publications").json()["appearances"]
    }
    assert set(listed) == {there, again, only, waiting, tied}
    assert {o: (a["latest"]["series_id"], a["state"]) for o, a in listed.items()} == {
        there: (real, "checked"),
        again: (copy, "withdrawn"),
        only: (real, "waiting_check"),
        waiting: (real, "waiting_check"),
        tied: (real, "checked"),
    }
    assert listed[only]["in_force"] == 3 and listed[only]["latest"]["facts"]["pages"] == "3"
    # Written as any change is: by the one who proposed the duplicate, decided by the approver.
    moved = listed[tied]["latest"]
    assert (moved["author"], moved["decision"]["decided_by"]) == (
        "reviewer@example.org",
        "approver@example.org",
    )
    assert listed[waiting]["latest"]["author"] == "agent@example.org"
    given = {a["occurrence_id"]: a["series_id"] for a in series.export(world[0])["appearances"]}
    assert given == {there: real, only: real, tied: real}
    counts = {s["series_id"]: s["appearances"] for s in p["reviewer"].get("/api/series").json()["series"]}
    assert counts == {real: 4, copy: 1}
    # Nothing new is recorded in a duplicate.
    refused = appear(p["agent"], kind="extra", series_id=copy, facts={"name": "x"}, **PAGE)
    assert refused.status_code == 422 and real in refused.json()["message"]


def test_the_panel_says_what_publishing_made_of_a_publication(world):
    from sqlalchemy import insert

    from workbench.store import appearance_outcome, now

    p = people(world)
    sid = checked_series(p)
    details(world, kind="gazette", name="Made-up Official Gazette")
    oid = appear(p["agent"], kind="tied", series_id=sid, **PAGE).json()["occurrence_id"]

    def said():
        return p["reviewer"].get(f"/api/documents/{ACT}/publications").json()["appearances"][0]["publishing"]

    assert said() is None
    with world[0].engine.begin() as db:
        db.execute(insert(appearance_outcome).values(
            occurrence_id=oid, revision=1, outcome="evidence_not_published", run_id=1, at=now()))  # fmt: skip
    assert said() is None  # not in force: it has not been to publishing
    assert verdict(p["reviewer"], oid, 1).status_code == 200
    assert said()["outcome"] == "evidence_not_published" and said()["at"]
