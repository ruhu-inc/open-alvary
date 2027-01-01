"""CPR-02 and CPR-03 in the workbench: legal events are proposed from a document's text, edited, and
reviewed by an approver, and the reviewed ones export as an events file to publish; an amending
document's consolidation instructions are reviewed by one editor and confirmed by a second, and only
then export for the consolidation applier."""

import json
from datetime import UTC, date, datetime

import pytest
from test_workbench import ACT, client, node, signed_in

from operations import events
from workbench import consolidation, content, publication
from workbench.store import Store, connect

TARGET = "ng-cybercrimes-act-2015"
SOURCE = "https://placng.org/i/wp-content/uploads/2024/05/Cybercrimes-Prohibition-Prevention-etc-Amendment-Act-2024.pdf"


def reading():
    texts = [
        ("1. Section 3 of the principal Act is amended by substituting “two percent” for “one percent”.", "Amendment"),
        ("2. This Act shall come into force on the 12th day of June, 2024.", "Commencement"),
        ("3. The Old Loans Act is hereby repealed.", "Repeal"),
    ]  # fmt: skip
    nodes = [node(text, notes=[note]) for text, note in texts]
    page = {"page": 1, "nodes": nodes, "text": "\n".join(t for t, _ in texts), "tables": [], "furniture": [],
            "flags": [], "checks": {"mineru": "", "azure": ""}}  # fmt: skip
    return {
        "input_sha256": "0" * 64,
        "primary": {"reader": "docai", "version": {"version": "test"}},
        "checks": {"mineru": {}, "azure": {}},
        "summary": {"pages": 1, "flags": {}, "restored_markers": 0, "missing_checks": []},
        "pages": [page],
    }


@pytest.fixture
def world(tmp_path):
    (tmp_path / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"reviewer", "approver"})
    store.add_operator("second@example.org", "Second", {"reviewer", "approver"})
    return store, content.Library(tmp_path)


def listed(browser):
    return browser.get(f"/api/documents/{ACT}/events").json()


def save_event(browser, event, status="proposed", expected=0, event_id=None):
    body = {"expected_revision": expected, "status": status, "event": event}
    if event_id:
        body["event_id"] = event_id
    return browser.post(f"/api/documents/{ACT}/events", json=body)


# --- legal events ----------------------------------------------------------------------------------


def test_proposals_are_read_from_a_text_and_its_nodes_without_a_database():
    pages = [{"page": 1, "units": content.units_from(reading()["pages"][0])}]
    text = publication.build({"id": ACT, "jurisdiction": "ng", "type": "act"}, pages)
    found = events.propose_from(text.serialized.text.encode(), text.structure.canonical(), ACT, SOURCE)
    commenced = next(p for p in found if p["type"] == "commenced")
    assert commenced["date_from"] == "2024-06-12" and commenced["evidence"]["locator"] == "sec_2"
    assert commenced["evidence"]["url"] == SOURCE and commenced["affected_work"] == ACT
    repealed = next(p for p in found if p["type"] == "repealed")
    assert repealed["affected_title"] == "Old Loans Act" and repealed["asserting_work"] == ACT


def test_a_commencement_on_a_day_that_does_not_exist_is_proposed_without_a_date():
    words = b"5. This Act shall come into force on the 31st day of June, 2024."
    nodes = [{"kind": "section", "locator": "sec_5", "start_byte": 0, "end_byte": len(words)}]
    [found] = events.propose_from(words, nodes, ACT, SOURCE)
    assert found["date_from"] is None and found["precision"] == "unknown"
    assert "does not exist" in found["conditions"]


def test_a_reviewer_records_the_texts_proposals_once_each(world):
    reviewer = signed_in(world, "reviewer@example.org")
    added = reviewer.post(f"/api/documents/{ACT}/events/proposals").json()["added"]
    assert len(added) == 2
    assert reviewer.post(f"/api/documents/{ACT}/events/proposals").json() == {"added": []}
    shown = listed(reviewer)
    assert shown["work"] == ACT and shown["source_url"] == SOURCE
    assert [p["locator"] for p in shown["provisions"]] == ["sec_1", "sec_2", "sec_3"]
    by_type = {e["event"]["type"]: e for e in shown["events"]}
    commenced = by_type["commenced"]
    assert commenced["status"] == "proposed" and commenced["event"]["date_from"] == "2024-06-12"
    repeal = by_type["repealed"]
    assert repeal["event"]["affected_work"] is None and "Old Loans Act" in repeal["comment"]
    assert shown["names"] == {"reviewer@example.org": "Rev"}


def test_an_approver_reviews_an_event_and_the_reviewed_events_export_as_an_events_file(world):
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    reviewer.post(f"/api/documents/{ACT}/events/proposals")
    by_type = {e["event"]["type"]: e for e in listed(reviewer)["events"]}
    commenced, repeal = by_type["commenced"], by_type["repealed"]
    key = commenced["event_id"]
    partial = {**commenced["event"], "scope": "explicit_nodes", "locators": ["sec_1"]}
    assert save_event(reviewer, partial, expected=1, event_id=key).json() == {"event_id": key, "revision": 2}
    refused = save_event(reviewer, partial, "reviewed", expected=2, event_id=key)
    assert refused.status_code == 403 and "approver" in refused.json()["message"]
    assert save_event(approver, partial, "reviewed", expected=1, event_id=key).status_code == 409  # stale
    assert save_event(approver, partial, "reviewed", expected=2, event_id=key).status_code == 200

    unnamed = save_event(approver, repeal["event"], "reviewed", expected=1, event_id=repeal["event_id"])
    assert unnamed.status_code == 422 and "affected_work" in unnamed.json()["message"]  # it names its law
    rejected = save_event(approver, {}, "rejected", expected=1, event_id=repeal["event_id"])
    assert rejected.json()["revision"] == 2

    exported = approver.get(f"/api/documents/{ACT}/events/export")
    assert ACT in exported.headers["content-disposition"]
    [event] = events.EventFile.model_validate(exported.json()).events  # what publishing reads
    assert event.id == key and event.type == "commenced" and event.locators == ("sec_1",)
    assert event.affected_work == ACT and event.reviewed_by == "App" and event.reviewed_at.tzinfo is not None
    assert str(event.evidence.url) == SOURCE and event.evidence.locator == "sec_2"
    shown = {e["event_id"]: e for e in listed(reviewer)["events"]}
    assert [h["status"] for h in shown[key]["history"]] == ["reviewed", "proposed", "proposed"]
    actions = [e["action"] for e in approver.get(f"/api/audit?act={ACT}").json()]
    assert actions.count("legal_event_saved") == 5  # two proposals, an edit, a review and a rejection


def test_an_event_added_by_hand_defaults_to_this_work_and_names_only_its_provisions(world):
    approver = signed_in(world, "approver@example.org")
    made = save_event(approver, {"type": "commenced", "date_from": "2024-06-12"}).json()
    [shown] = listed(approver)["events"]
    assert shown["event_id"] == made["event_id"] and made["event_id"].startswith("evt_")
    assert shown["event"]["affected_work"] == ACT and shown["event"]["evidence"]["url"] == SOURCE
    assert shown["event"]["precision"] == "day" and shown["event"]["scope"] == "whole"
    missing = save_event(approver, {"type": "repealed", "scope": "explicit_nodes", "locators": ["sec_99"]})
    assert missing.status_code == 422 and "sec_99" in missing.json()["message"]
    whole = save_event(approver, {"type": "repealed", "scope": "whole", "locators": ["sec_1"]})
    assert whole.status_code == 422 and "names no provisions" in whole.json()["message"]
    other = {"type": "repealed", "affected_work": "ng-old-act", "scope": "explicit_nodes"}
    other["locators"] = ["sec_99"]  # another work's provision
    first = save_event(approver, other)
    assert first.status_code == 200  # checked when published
    second = signed_in(world, "second@example.org")  # reviewed by another account (D-D)
    assert save_event(second, other, "reviewed", 1, first.json()["event_id"]).status_code == 200
    assert save_event(approver, {"type": "moved"}).status_code == 422
    assert approver.post(f"/api/documents/{ACT}/events", json={"status": "done"}).status_code == 422
    assert save_event(approver, {"type": "commenced"}, event_id="evt_not-a-uuid").status_code == 422


def test_an_event_never_replaces_itself_or_one_that_replaces_it(world):
    """KR-RS-01: the publishing run would have stopped at the circle."""
    browser = signed_in(world, "reviewer@example.org")
    said = {"type": "commenced", "date_from": "2024-06-12"}
    first, second, third = (save_event(browser, said).json()["event_id"] for _ in range(3))
    for event, replaced, expected, code in [
        (first, first, 1, 422), (second, first, 1, 200), (third, second, 1, 200), (first, third, 1, 422),
        (first, None, 1, 200),
    ]:  # fmt: skip
        answer = save_event(browser, said | {"supersedes": replaced}, expected=expected, event_id=event)
        assert answer.status_code == code, answer.text
        assert code == 200 or "already replaces this one" in answer.json()["message"]


def test_an_amendment_recorded_on_the_amended_law_names_the_law_that_makes_it(world):
    """Owner, 2026-12-06: the events form gained "Law that makes the change". Recorded on the amended law,
    the event names the amending law, and its evidence is that law's provision, not one of this law's."""
    approver = signed_in(world, "approver@example.org")
    made = save_event(approver, {
        "type": "amended", "scope": "explicit_nodes", "locators": ["sec_1"], "date_from": "2024-06-12",
        "asserting_work": "ng-finance-act-2024", "evidence": {"locator": "sec_3", "quote": "Section 1 is substituted"},
    })  # fmt: skip
    assert made.status_code == 200, made.text
    [shown] = listed(approver)["events"]
    assert (
        shown["event"]["asserting_work"] == "ng-finance-act-2024" and shown["event"]["affected_work"] == ACT
    )
    assert (
        shown["event"]["evidence"]["locator"] == "sec_3"
    )  # the amending law's, not checked against this text
    own = save_event(approver, {"type": "amended", "scope": "whole", "evidence": {"locator": "sec_99"}})
    assert own.status_code == 422 and "sec_99" in own.json()["message"]  # this law's own provision still is


# --- amendment instructions -------------------------------------------------------------------------

INSTRUCTION = {
    "operation": "amend_words",
    "target": "sec_3",
    "words_delete": "one percent",
    "words_insert": "two percent",
    "effective_date": "2024-06-12",
    "amending": {"locator": "sec_1", "citation": "Cybercrimes (Amendment) Act, 2024, s. 1"},
}


def save_instruction(browser, status, expected=0, key=None, instruction=INSTRUCTION, target=TARGET):
    body = {"expected_revision": expected, "status": status, "target_work": target}
    body["instruction"] = instruction
    if key:
        body["instruction_id"] = key
    return browser.post(f"/api/documents/{ACT}/instructions", json=body)


def exported(browser, target=TARGET):
    return browser.get(f"/api/instructions/export?target={target}").json()


def test_an_instruction_exports_only_after_a_second_review_by_another_editor(world):
    reviewer = signed_in(world, "reviewer@example.org")
    approver = signed_in(world, "approver@example.org")
    second = signed_in(world, "second@example.org")
    made = save_instruction(reviewer, "proposed").json()
    key = made["instruction_id"]
    early = save_instruction(approver, "second_reviewed", 1, key)
    assert early.status_code == 409 and "reviewed" in early.json()["message"]  # nobody has reviewed it yet
    assert save_instruction(approver, "reviewed", 1, key).json()["revision"] == 2
    assert exported(approver) == {"instructions": []}
    alone = save_instruction(approver, "second_reviewed", 2, key)
    assert alone.status_code == 403 and "other than" in alone.json()["message"]  # EDT-04: two editors
    assert save_instruction(reviewer, "second_reviewed", 2, key).status_code == 403  # needs the approver role
    other = {**INSTRUCTION, "target": "sec_2"}
    changed = save_instruction(second, "second_reviewed", 2, key, instruction=other)
    assert changed.status_code == 409 and "exactly as reviewed" in changed.json()["message"]
    assert save_instruction(second, "second_reviewed", 2, key).json()["revision"] == 3

    found = exported(reviewer)
    [instruction] = [consolidation.Instruction.model_validate(i) for i in found["instructions"]]
    assert instruction.id == key and instruction.amending.work == ACT
    assert instruction.effective_date == date(2024, 6, 12)
    base = [{"page": 1, "units": [{"kind": "paragraph", "text": "1. Short title."},
                                  {"kind": "paragraph", "text": "3. The levy is one percent.", "notes": ["Levy"]}]}]  # fmt: skip
    result = consolidation.apply(
        {"id": TARGET, "jurisdiction": "ng", "type": "act"}, base, [instruction], date(2025, 1, 1)
    )
    assert result.pages[0]["units"][1]["text"] == "3. The levy is two percent." and result.applied == [key]
    assert exported(reviewer, "ng-another-act") == {"instructions": []}

    shown = reviewer.get(f"/api/documents/{ACT}/instructions").json()
    [listed_one] = shown["instructions"]
    assert [h["status"] for h in listed_one["history"]] == ["second_reviewed", "reviewed", "proposed"]
    assert [h["author"] for h in listed_one["history"]][:2] == ["second@example.org", "approver@example.org"]
    assert shown["targets"] == {TARGET: None} and "amend_words" in shown["operations"]


def test_an_instruction_is_checked_when_saved_and_a_rejected_one_never_exports(world):
    approver = signed_in(world, "approver@example.org")
    second = signed_in(world, "second@example.org")

    def refused(instruction):
        return save_instruction(approver, "proposed", instruction=instruction).json()["message"]

    elsewhere = {**INSTRUCTION["amending"], "locator": "sec_9"}
    assert "amending provision" in refused({**INSTRUCTION, "amending": elsewhere})
    assert refused({**INSTRUCTION, "amending": {"locator": "sec_1"}}) == "Cite the amending provision"
    assert "missing what it needs" in refused({k: v for k, v in INSTRUCTION.items() if k != "words_delete"})
    assert save_instruction(approver, "proposed", target="").status_code == 422
    key = save_instruction(approver, "reviewed").json()["instruction_id"]
    assert save_instruction(second, "rejected", 1, key, instruction={}).json()["revision"] == 2
    assert save_instruction(second, "second_reviewed", 2, key).status_code == 409
    assert exported(approver) == {"instructions": []}


def test_events_instructions_and_the_queue_need_a_signed_in_operator(world):
    stranger = client(world, dev=False)
    for path in (
        f"/api/documents/{ACT}/events",
        f"/api/documents/{ACT}/events/export",
        f"/api/documents/{ACT}/instructions",
        f"/api/instructions/export?target={TARGET}",
        "/api/queue",
    ):
        assert stranger.get(path).status_code == 401
    assert stranger.post(f"/api/documents/{ACT}/events/proposals").status_code == 401
    reviewer = signed_in(world, "reviewer@example.org")
    del reviewer.headers["X-CSRF-Token"]
    assert reviewer.post(f"/api/documents/{ACT}/events/proposals").status_code == 403


def test_events_source_url_prefers_official_publication_url_over_retrieval_mirror(world):
    reviewer = signed_in(world, "reviewer@example.org")
    # Before Details have publication.url, events fall back to the retrieved copy URL.
    assert listed(reviewer)["source_url"] == SOURCE
    official = "https://nass.gov.ng/documents/download/cybercrimes-2024.pdf"
    saved = reviewer.post(
        f"/api/documents/{ACT}/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": {
                "identity.family": "legislation",
                "identity.type": "act",
                "publication.name": "Federal Republic of Nigeria Official Gazette",
                "publication.url": official,
            },
            "absent": {},
        },
    )
    assert saved.status_code == 200
    assert listed(reviewer)["source_url"] == official


# --- changes to a law (legal-status plan, Phase 1, 2026-12-06) -----------------------------------------


def batch(browser, rows, **more):
    body = {
        "amending": {"citation": "Finance Act, 2024"},
        "date_from": "2024-06-12",
        "evidence": {"url": "https://example.org/finance-act-2024.pdf"},
        "in_this_text": "no",
        "rows": rows,
    }
    body.update(more)
    return browser.post(f"/api/documents/{ACT}/changes/batch", json=body)


def test_the_changes_one_amending_law_makes_are_proposed_at_once_and_kept_out_of_the_export(world):
    """A Finance Act's changes, entered once for the amending law and once per section: substituted,
    words amended, an inserted s. 3A after s. 3. Each is an event; what it does to the words stays in the
    workbench, and the insertion, not in the published text, is not exported."""
    reviewer = signed_in(world, "reviewer@example.org")
    made = batch(reviewer, [
        {"effect": "substituted", "provisions": ["sec_1"], "asserting_provision": "s. 3"},
        {"effect": "words_amended", "provisions": ["sec_2"], "asserting_provision": "s. 4", "quote": "for “June” substitute “July”"},
        {"effect": "inserted", "inserted": ["s. 3A"], "insert_after": "sec_3", "asserting_provision": "s. 5"},
    ])  # fmt: skip
    assert made.status_code == 200, made.text
    assert len(made.json()["added"]) == 3
    shown = listed(reviewer)
    changes = {e["event"]["change"]["effect"]: e for e in shown["events"]}
    assert set(changes) == {"substituted", "words_amended", "inserted"}
    sub = changes["substituted"]["event"]
    # The Finance Act is not held: named by its citation, never as this law amending itself.
    assert sub["type"] == "amended" and sub["locators"] == ["sec_1"] and sub["asserting_work"] is None
    assert sub["change"]["asserting_citation"] == "Finance Act, 2024"
    assert sub["change"]["in_texts"] == {shown["text_sha256"]: "no"}  # answered for this text only
    inserted = changes["inserted"]["event"]
    assert inserted["change"]["inserted"] == ["s. 3A"] and inserted["change"]["insert_after"] == "sec_3"
    assert inserted["locators"] == []  # s. 3 is where it goes, not what changed
    approver = signed_in(world, "approver@example.org")
    for item in shown["events"]:
        reviewed = save_event(approver, item["event"], "reviewed", item["revision"], item["event_id"])
        assert reviewed.status_code == 200, reviewed.text
    exported = approver.get(f"/api/documents/{ACT}/events/export").json()["events"]
    assert len(exported) == 2 and all("change" not in e for e in exported)
    events.EventFile.model_validate({"events": exported})


def test_long_amending_words_are_kept_line_by_line_and_never_cut(world):
    """The words are published and the short quote that proves a change is not, so the two stay apart."""
    reviewer = signed_in(world, "reviewer@example.org")
    words = "3. Section 1 is substituted—\n\n“1.  (1) " + "The levy is payable yearly. " * 200 + "”"
    row = {"effect": "substituted", "provisions": ["sec_1"], "quote": "Section 1 is substituted"}
    assert batch(reviewer, [row | {"amending_words": words}]).status_code == 200
    [item] = listed(reviewer)["events"]
    kept = item["event"]["change"]["amending_words"]
    assert kept.split("\n")[:2] == ["3. Section 1 is substituted—", ""] and " ".join(
        kept.split()
    ) == " ".join(words.split())
    assert item["event"]["evidence"]["quote"] == "Section 1 is substituted"
    for too_long in ("w" * 20_001, "ỳ" * 15_000):
        refused = batch(reviewer, [row | {"amending_words": too_long}])
        assert refused.status_code == 422 and "too long" in refused.text
    assert len(listed(reviewer)["events"]) == 1


def test_a_change_that_does_not_add_up_is_refused_and_nothing_of_its_batch_is_saved(world):
    reviewer = signed_in(world, "reviewer@example.org")
    unnamed = batch(
        reviewer,
        [{"effect": "substituted", "provisions": ["sec_1"]}, {"effect": "inserted", "insert_after": "sec_3"}],
    )
    assert unnamed.status_code == 422 and "change 2" in unnamed.json()["message"]
    assert listed(reviewer)["events"] == []  # the first, valid row was not saved either
    nowhere = batch(reviewer, [{"effect": "inserted", "inserted": ["s. 9A"], "insert_after": "sec_9"}])
    assert nowhere.status_code == 422 and "sec_9" in nowhere.json()["message"]
    wrong = save_event(reviewer, {"type": "amended", "scope": "whole", "change": {"effect": "repealed"}})
    assert wrong.status_code == 422 and "repealed event" in wrong.json()["message"]


def test_an_agent_proposes_changes_and_an_approver_reviews_them(world):
    """Plan review, 2026-12-06 (D-D): agent accounts research status, so they may propose events and
    changes; reviewing, rejecting and changing a reviewed event stay with approvers."""
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    proposed = save_event(agent, {"type": "commenced", "date_from": "2024-06-12"})
    assert proposed.status_code == 200, proposed.text
    assert batch(agent, [{"effect": "substituted", "provisions": ["sec_1"]}]).status_code == 200
    event_id = proposed.json()["event_id"]
    assert (
        save_event(
            agent, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed", 1, event_id
        ).status_code
        == 403
    )
    approver = signed_in(world, "approver@example.org")
    assert (
        save_event(
            approver, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed", 1, event_id
        ).status_code
        == 200
    )
    again = save_event(agent, {"type": "commenced", "date_from": "2024-06-13"}, "proposed", 2, event_id)
    assert again.status_code == 403


def test_an_event_recorded_on_the_amending_law_is_listed_on_the_law_it_changes(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    event = {"type": "amended", "affected_work": "ng-old-act", "asserting_work": "ng-finance-act-2024"}
    store.save_legal_event("evt_1", 0, "rev@example.org", work="ng-finance-act-2024", act_id="ng-finance-act-2024",
                           affected_work="ng-old-act", event=event, status="proposed", proposed_from=None, comment="")  # fmt: skip
    assert [r["event_id"] for r in store.legal_events_touching("ng-old-act")] == ["evt_1"]
    assert [r["event_id"] for r in store.legal_events_touching("ng-finance-act-2024")] == ["evt_1"]
    assert store.legal_events_touching("ng-other-act") == []


# --- correctness review of Phase 1a (2026-12-06): regressions ------------------------------------------


def test_an_unheld_amending_law_is_named_by_citation_and_never_borrows_this_laws_address(world):
    reviewer = signed_in(world, "reviewer@example.org")
    # A batch names the amending law's text (status and changes, 2026-12-07: without it no change could be
    # reviewed), and never falls back to the amended law's own address.
    addressless = batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}], evidence={})
    assert addressless.status_code == 422 and "address of the amending law" in addressless.json()["message"]
    made = batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}])
    assert made.status_code == 200, made.text
    [shown] = listed(reviewer)["events"]
    assert shown["event"]["asserting_work"] is None  # not this law amending itself
    assert shown["event"]["evidence"]["url"] == "https://example.org/finance-act-2024.pdf"  # as given
    nameless = batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}], amending={})
    assert nameless.status_code == 422 and "amending law" in nameless.json()["message"]


def test_a_batch_row_without_provisions_is_refused_unless_it_says_whole_law(world):
    reviewer = signed_in(world, "reviewer@example.org")
    empty = batch(reviewer, [{"effect": "substituted"}])
    assert empty.status_code == 422 and "whole law" in empty.json()["message"]
    assert listed(reviewer)["events"] == []
    whole = batch(reviewer, [{"effect": "substituted", "whole": True}])
    assert whole.status_code == 200
    [shown] = listed(reviewer)["events"]
    assert shown["event"]["scope"] == "whole" and shown["event"]["locators"] == []


def test_a_batch_may_give_its_answer_for_every_language_version_of_the_law(world, monkeypatch):
    """Pilot, 2026-12-09: a three-language law took a trip per version to say a whole-law repeal is not in
    its texts. Asked for, the batch copies its answer to each version the workbench holds, as a suggestion
    to confirm on that version (S1 Q04.2, D4-01): an answer for a text no one opened is not a decision.
    Not asked for, only the text shown is answered."""
    store, library = world
    french = f"{ACT}-fr"
    act, reading_of, has = library.act, library.reading, library.has
    other_reading = reading()
    other_reading["pages"][0]["nodes"][0]["text"] = "1. L'article 3 de la loi principale est modifié."

    def versioned(act_id):
        found = act(ACT)
        if act_id == french:
            found = {**found, "id": french, "language": "fr"}
        return {**found, "work": ACT, "versions": {"en": ACT, "fr": french}}

    monkeypatch.setattr(library, "act", versioned)
    monkeypatch.setattr(library, "has", lambda act_id: act_id == french or has(act_id))
    monkeypatch.setattr(
        library, "reading", lambda act_id: other_reading if act_id == french else reading_of(ACT)
    )
    monkeypatch.setitem(library._places, french, library._places[ACT])  # its folder, to open it there
    reviewer = signed_in(world, "reviewer@example.org")
    listing = listed(reviewer)
    assert listing["other_versions"] == [french]
    batch(reviewer, [{"effect": "repealed", "whole": True}], in_this_text_all_versions=True)
    batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}])
    events_by_effect = {e["event"]["change"]["effect"]: e for e in listed(reviewer)["events"]}
    assert events_by_effect["repealed"]["event"]["change"]["in_texts"] == {listing["text_sha256"]: "no"}
    assert events_by_effect["substituted"]["event"]["change"]["in_texts"] == {listing["text_sha256"]: "no"}
    there = {
        e["event"]["change"]["effect"]: e
        for e in reviewer.get(f"/api/documents/{french}/events").json()["events"]
    }
    assert there["repealed"]["event"]["change"]["in_texts"] == {}
    assert there["repealed"]["inclusion"] == {"answer": "unknown", "status": None, "revision": 1,
                                              "suggested": "no", "stale": False, "legacy": None}  # fmt: skip
    assert there["substituted"]["inclusion"]["suggested"] is None


def test_in_this_text_is_answered_per_text_and_kept_until_restated(world):
    reviewer = signed_in(world, "reviewer@example.org")
    batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}])
    listing = listed(reviewer)
    [shown] = listing["events"]
    sha = listing["text_sha256"]
    assert shown["event"]["change"]["in_texts"] == {sha: "no"}
    event = {
        **shown["event"],
        "change": {k: v for k, v in shown["event"]["change"].items() if k != "in_texts"},
    }
    kept = save_event(reviewer, event, "proposed", 1, shown["event_id"])  # "in this text?" not restated
    assert kept.status_code == 200
    [shown] = listed(reviewer)["events"]
    assert shown["event"]["change"]["in_texts"] == {sha: "no"}
    event["change"] = {**event["change"], "in_this_text": "unknown"}
    save_event(reviewer, event, "proposed", 2, shown["event_id"])
    [shown] = listed(reviewer)["events"]
    assert shown["event"]["change"]["in_texts"] == {}
    # Saved from another law's page (here: an event changing another law), no answer is recorded for
    # this text: it is not the changed law's.
    other = {"type": "amended", "affected_work": "ng-old-act", "scope": "whole",
             "change": {"effect": "substituted", "in_this_text": "no", "asserting_citation": "X Act"}}  # fmt: skip
    assert save_event(reviewer, other).status_code == 200
    answered = [
        e["event"]["change"]["in_texts"]
        for e in listed(reviewer)["events"]
        if e["event"]["affected_work"] == "ng-old-act"
    ]
    assert answered == [{}]


def test_an_event_is_reviewed_by_another_account_and_a_reviewed_one_is_not_edited(world):
    approver = signed_in(world, "approver@example.org")
    made = save_event(approver, {"type": "commenced", "date_from": "2024-06-12"})
    event_id = made.json()["event_id"]
    assert (
        save_event(approver, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed").status_code == 409
    )
    own = save_event(approver, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed", 1, event_id)
    assert own.status_code == 403 and "other than" in own.json()["message"]
    second = signed_in(world, "second@example.org")
    assert (
        save_event(
            second, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed", 1, event_id
        ).status_code
        == 200
    )
    edited = save_event(second, {"type": "commenced", "date_from": "2024-06-13"}, "proposed", 2, event_id)
    assert edited.status_code == 409 and "supersedes" in edited.json()["message"]
    assert save_event(approver, {}, "rejected", 2, event_id).status_code == 200  # a rejection is allowed
    # A proposal read from the text, unedited, may be reviewed by the account that asked for it.
    approver.post(f"/api/documents/{ACT}/events/proposals")
    machine = next(
        e for e in listed(approver)["events"] if e["event"]["type"] == "commenced" and e["revision"] == 1
    )
    assert save_event(approver, machine["event"], "reviewed", 1, machine["event_id"]).status_code == 200


def test_a_batch_is_saved_whole_or_not_at_all_and_old_rows_learn_their_affected_law(tmp_path):
    from sqlalchemy.exc import IntegrityError

    from workbench.store import _backfill_affected_work, legal_event_revision

    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    row = {"event_id": "evt_a", "work": "w", "act_id": "w", "affected_work": "w", "event": {}, "status": "proposed",
           "proposed_from": None, "comment": ""}  # fmt: skip
    with pytest.raises(IntegrityError):
        store.save_new_legal_events(
            [row, {**row, "event_id": "evt_b"}, row], "rev@example.org"
        )  # evt_a twice
    assert store.legal_events_touching("w") == []  # nothing of the batch was kept
    with store.engine.begin() as db:
        db.execute(legal_event_revision.insert().values(
            event_id="evt_old", work="w", act_id="w", revision=1, event={"affected_work": "ng-old-act"},
            status="proposed", comment="", author="a", created_at=datetime.now(UTC)))  # fmt: skip
    _backfill_affected_work(store.engine)
    assert [r["event_id"] for r in store.legal_events_touching("ng-old-act")] == ["evt_old"]


def test_an_agent_records_events_and_changes_only_under_the_work_s_claim(world, monkeypatch):
    """Status and changes plan, step 0 (2026-12-07): one agent per work at a time, as for its pages, Details
    and status: without the work's claim an agent's events and changes are refused, with it they are saved."""
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    agent = signed_in(world, "agent@example.org")
    row = [{"effect": "substituted", "provisions": ["sec_1"]}]
    assert batch(agent, row).status_code == 409
    assert save_event(agent, {"type": "commenced", "date_from": "2024-06-12"}).status_code == 409
    assert agent.post(f"/api/documents/{ACT}/events/proposals").status_code == 409
    work = listed(signed_in(world, "reviewer@example.org"))["work"]
    claim = agent.post(f"/api/claims/{work}", json={"task": "status", "label": "status-1"})
    assert claim.status_code == 200, claim.text
    agent.headers["X-Claim-Token"] = claim.json()["token"]
    assert batch(agent, row).status_code == 200
    assert save_event(agent, {"type": "commenced", "date_from": "2024-06-12"}).status_code == 200


def test_an_approver_reviews_a_proposed_change_as_listed(world):
    """Status and changes (2026-12-07): the page's Review button sends the change exactly as the listing
    gives it; it is recorded unchanged, its answers for the texts kept."""
    store, _ = world
    reviewer = signed_in(world, "reviewer@example.org")
    assert batch(reviewer, [{"effect": "substituted", "provisions": ["sec_1"]}]).status_code == 200
    item = next(e for e in listed(reviewer)["events"] if (e["event"].get("change") or {}).get("effect"))
    approver = signed_in(world, "approver@example.org")
    body = {"event_id": item["event_id"], "expected_revision": item["revision"], "status": "reviewed",
            "event": item["event"], "comment": ""}  # fmt: skip
    done = approver.post(f"/api/documents/{ACT}/events", json=body)
    assert done.status_code == 200, done.text
    after = next(e for e in listed(approver)["events"] if e["event_id"] == item["event_id"])
    assert (
        after["status"] == "reviewed"
        and after["event"]["change"]["in_texts"] == item["event"]["change"]["in_texts"]
    )


def test_an_approver_only_account_reviews_and_rejects_another_account_s_proposals_without_a_claim(
    world, monkeypatch
):
    """Review → Approval (owner, 2026-12-10): in its approval pass an approver-only account reviews or rejects
    the events and changes another account proposed, on a work nobody holds, without a claim (each save
    logged); never one it proposed; a reviewer-only agent still only proposes."""
    monkeypatch.setenv("ALVARY_REVIEW_CLAIMS", "enforce")
    store, _ = world
    store.add_operator("agent@example.org", "Agent", {"reviewer"}, agent=True)
    store.add_operator("approve-agent@example.org", "Approve agent", {"approver"})
    agent = signed_in(world, "agent@example.org")
    work = listed(agent)["work"]
    claim = agent.post(f"/api/claims/{work}", json={"task": "status", "label": "status-1"})
    agent.headers["X-Claim-Token"] = claim.json()["token"]
    commenced = save_event(agent, {"type": "commenced", "date_from": "2024-06-12"}).json()["event_id"]
    assert batch(agent, [{"effect": "substituted", "provisions": ["sec_1"]}]).status_code == 200
    other = save_event(agent, {"type": "commenced", "date_from": "2024-07-01"}).json()["event_id"]
    refused = save_event(agent, {"type": "commenced", "date_from": "2024-06-12"}, "reviewed", 1, commenced)
    assert refused.status_code == 403  # a reviewer-only agent never reviews
    assert agent.post(f"/api/claims/{work}/release", json={"outcome": "done"}).status_code == 200

    approver = signed_in(world, "approve-agent@example.org")
    assert save_event(approver, {"type": "commenced", "date_from": "2024-06-13"}).status_code == 403
    events = {e["event_id"]: e for e in listed(approver)["events"]}
    reviewed = save_event(approver, events[commenced]["event"], "reviewed", 1, commenced)
    assert reviewed.status_code == 200, reviewed.text
    change = next(e for e in events.values() if (e["event"].get("change") or {}).get("effect"))
    assert save_event(approver, change["event"], "rejected", 1, change["event_id"]).status_code == 200
    # A proposal in its own name (an account whose roles changed since) is never reviewed by it.
    head = events[other]
    store.save_legal_event(other, 1, "approve-agent@example.org", work=head["recorded_on"], act_id=ACT,
                           affected_work=head["event"]["affected_work"], event=head["event"],
                           status="proposed", proposed_from=None, comment="")  # fmt: skip
    own = save_event(approver, head["event"], "reviewed", 2, other)
    assert own.status_code == 403 and "other than" in own.json()["message"]
    after = {e["event_id"]: e["status"] for e in listed(approver)["events"]}
    assert after[commenced] == "reviewed" and after[change["event_id"]] == "rejected"
    without = [e for e in store.events() if e["action"] == "saved_without_claim"]
    assert {e["actor"] for e in without} == {"approve-agent@example.org"} and len(without) == 2
