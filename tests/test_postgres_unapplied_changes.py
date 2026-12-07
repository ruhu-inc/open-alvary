"""Legal-status plan, Phase 2B (sections 4.2, 4.5, 9.2–9.4): an assistant reading an amended part through
the API or MCP is told its words may not be current, the same way on every surface, while the part stays in
force; a text recorded as including the change is not qualified; a historical read is told of a later
change the text includes; an insertion qualifies its neighbour; the record says what was changed before any
part is read."""

import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_v1_text import WORK, publish_act

from api.store import Store
from api.v1 import create_v1_app
from operations import events, legal_changes

pytestmark = pytest.mark.postgres
WHEN = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
UNITS = [
    {"kind": "heading", "text": "EXAMPLE ACT, 2023"},
    {"kind": "paragraph", "text": "1. (1) The Fund shall lend to students.", "notes": ["Loans"]},
    {"kind": "paragraph", "text": "(2) A loan is repaid from salary."},
    {"kind": "paragraph", "text": "2. The levy is payable monthly.", "notes": ["Levy"]},
    {"kind": "paragraph", "text": "3. The Board meets quarterly.", "notes": ["Board"]},
]  # fmt: skip
SENTENCE = "S. 2 was substituted by Finance Act 2024, s. 3, from 1 March 2024; this text does not include the change."


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def change(effect, locators=("sec_2",), date_from="2024-03-01", in_texts=None, **extra):
    event = {
        "type": "repealed" if effect == "repealed" else "amended", "affected_work": WORK, "asserting_work": None,
        "scope": "explicit_nodes" if locators else "whole", "locators": list(locators), "date_from": date_from,
        "precision": "day" if date_from else "unknown",
        "evidence": {"url": "https://www.nass.gov.ng/finance-act-2024.pdf", "locator": None, "quote": None},
        "change": {"effect": effect, "asserting_citation": "Finance Act 2024", "asserting_provision": "s. 3",
                   "in_texts": in_texts or {}, **extra},
    }  # fmt: skip
    return f"evt_{uuid.uuid4()}", {"revision": 1, "status": "reviewed", "author": "a@example.org",
                                   "created_at": WHEN, "event": event}  # fmt: skip


def commenced(store):
    """The Act's commencement, so its parts are in force at provision level."""
    item = {
        "id": f"evt_{uuid.uuid4()}", "type": "commenced", "affected_work": WORK, "scope": "whole",
        "date_from": "2023-06-12", "evidence": {"url": "https://www.nass.gov.ng/example-act.pdf"},
        "reviewed_by": "Editor", "reviewed_at": WHEN.isoformat(),
    }  # fmt: skip
    events.publish(store.engine, events.EventFile.model_validate({"events": [item]}))


def record(store, *items):
    report = legal_changes.publish(store.engine, dict(items), {}, {}, set())
    assert not report["quarantined"], report


def test_an_amended_section_is_in_force_and_qualified_alike_on_every_surface(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    commenced(store)
    record(store, change("substituted", in_texts={version.content_hash: "no"}))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    unit = client.get("/retrieve", params={"q": "levy payable monthly"}).json()["evidence"][0]
    assert (
        unit["locator"] == "sec_2" and unit["currentness"]["state"] == "in_force"
    )  # amended, still in force
    assert unit["unapplied_changes_total"] == 1
    [entry] = unit["unapplied_changes"]
    assert entry["statement"] == SENTENCE and entry["timing"] == "in_effect" and entry["in_this_text"] == "no"
    assert any(SENTENCE in w for w in unit["warnings"])
    checked = client.post("/currentness", json={"items": [{"anchor_id": nodes["sec_2"].id}]}).json()[
        "results"
    ][0]
    assert checked["unapplied_changes"][0]["statement"] == SENTENCE
    assert (
        checked["currentness"]["state"] == "in_force"
        and "unapplied_changes" in checked["currentness"]["reasons"][-1]
    )
    anchor = client.get(f"/anchors/{nodes['sec_2'].id}").json()
    assert anchor["unapplied_changes"][0]["statement"] == SENTENCE and anchor["warnings"]
    other = client.get(f"/anchors/{nodes['sec_3'].id}").json()
    assert "unapplied_changes" not in other and "warnings" not in other  # an unchanged part says nothing
    source = client.get(f"/sources/{WORK}").json()
    assert source["changes_summary"] == {
        "total": 1,
        "affected": ["s. 2"],
        "affected_more": 0,
        "not_in_text": 1,
    }


def test_a_text_that_includes_the_change_is_not_qualified_except_for_an_earlier_date(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    record(store, change("substituted", in_texts={version.content_hash: "yes"}))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    now = client.get(f"/anchors/{nodes['sec_2'].id}").json()
    assert "unapplied_changes" not in now
    then = client.post(
        "/currentness", json={"items": [{"anchor_id": nodes["sec_2"].id, "as_of": "2023-12-01"}]}
    ).json()["results"][0]
    [entry] = then["unapplied_changes"]
    assert entry["in_this_text"] == "yes" and entry["timing"] == "prospective"
    assert "after the date asked" in entry["statement"]  # the words served are later than the date asked


def test_reach_both_ways_insertions_and_uncertain_dates(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    sub = change("words_amended", locators=("sec_1__subsec_2",))  # no answer for this text: "may not include"
    inserted = change("inserted", locators=(), inserted=["s. 2A"], insert_after="sec_2", date_from=None)
    record(store, sub, inserted)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    one = client.get(f"/anchors/{nodes['sec_1'].id}").json()["unapplied_changes"][0]  # s. 1(2) reaches s. 1
    assert one["in_this_text"] == "unknown" and "may not include" in one["statement"]
    two = client.get(f"/anchors/{nodes['sec_2'].id}").json()["unapplied_changes"][0]
    assert two["effect"] == "inserted" and two["inserted"] == ["s. 2A"] and two["timing"] == "uncertain"
    assert two["statement"].startswith("S. 2A was inserted after s. 2")


def test_every_change_is_listed_newest_first_with_each_text(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    first = change("substituted", in_texts={version.content_hash: "no"})
    second = change("repealed", locators=("sec_3",), date_from="2025-01-01")
    record(store, first, second)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    page = client.get(f"/sources/{WORK}/legal-changes").json()
    assert page["total"] == 2 and [c["event_id"] for c in page["items"]] == [
        second[0],
        first[0],
    ]  # newest first
    [text] = page["items"][1]["texts"]
    assert text["version_id"] == version.id and text["in_this_text"] == "no"
    assert page["items"][0]["texts"][0]["in_this_text"] == "unknown"
    only = client.get(f"/sources/{WORK}/legal-changes", params={"locator": "sec_2", "limit": 1}).json()
    assert only["total"] == 1 and only["items"][0]["affected"] == "s. 2" and only["next_cursor"] is None
    paged = client.get(f"/sources/{WORK}/legal-changes", params={"limit": 1}).json()
    rest = client.get(
        f"/sources/{WORK}/legal-changes", params={"limit": 1, "cursor": paged["next_cursor"]}
    ).json()
    assert rest["items"][0]["event_id"] == first[0]
    assert client.get(f"/sources/{WORK}/legal-changes", params={"cursor": "nonsense"}).status_code == 400


def test_a_claim_quoting_substituted_words_gets_an_oa_receipt_2(store):
    """9.5: Law check never certifies words a later law substituted as the law's words now."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from api.catalogue import LegacyCatalogue
    from api.receipts import ReceiptSigner, verify_receipt
    from api.repositories import LegacyRepository
    from retrieval.verify import verify_claim

    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    commenced(store)
    record(store, change("substituted", in_texts={version.content_hash: "no"}))
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    signer = ReceiptSigner(pem, "oa-receipt-test", "2026-01-01T00:00:00Z")
    raw = version.canonical_text.encode()

    def whole(locator):
        return raw[nodes[locator].start_byte : nodes[locator].end_byte].decode()

    with store.engine.connect() as conn:
        catalogue = LegacyCatalogue(LegacyRepository(conn))
        changed = verify_claim(
            catalogue, {"anchor_id": nodes["sec_2"].id, "quote": whole("sec_2")}, signer=signer
        )
        unchanged = verify_claim(
            catalogue, {"anchor_id": nodes["sec_3"].id, "quote": whole("sec_3")}, signer=signer
        )
    receipt = changed["receipt"]
    assert receipt["schema_version"] == "oa-receipt-2" and receipt["status"] == "matches_as_published"
    assert receipt["findings"]["qualifications"][0]["statement"] == SENTENCE
    assert SENTENCE in receipt["statement"] and "as published" in receipt["statement"]
    assert (
        unchanged["receipt"]["schema_version"] == "oa-receipt-1"
        and unchanged["receipt"]["status"] == "matches"
    )
    assert "qualifications" not in unchanged["receipt"]["findings"]
    assert verify_receipt(receipt, signer.jwks())["ok"] is True


def test_the_raw_text_and_structure_say_how_many_changes_they_do_not_include(store, tmp_path):
    _, version, _ = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert "X-Unapplied-Changes" not in client.get(f"/versions/{version.id}/text").headers
    record(store, change("substituted", in_texts={version.content_hash: "no"}),
           change("repealed", locators=("sec_3",), in_texts={version.content_hash: "yes"}))  # fmt: skip
    assert client.get(f"/versions/{version.id}/text").headers["X-Unapplied-Changes"] == "1"
    assert client.get(f"/versions/{version.id}/structure").headers["X-Unapplied-Changes"] == "1"
