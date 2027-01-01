"""Legal-status plan, Phase 2B (sections 4.2, 4.5, 9.2–9.4): an assistant reading an amended part through
the API or MCP is told about a relevant change independently of the part's status; a text recorded as including the change is not qualified; a historical read is told of a later
change the text includes; an insertion qualifies its neighbour; the record says what was changed before any
part is read."""

import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_dated_reading import Every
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
    """Publish reviewed changes, each with the answers by version id its change names (``in_texts``)."""
    answers = {i: dict(h["event"]["change"].get("in_texts") or {}) for i, h in items}
    report = legal_changes.publish(store.engine, dict(items), {}, {}, set(), answers=answers)
    assert not report["quarantined"], report


def test_an_amended_section_is_in_force_and_qualified_alike_on_every_surface(store, tmp_path):
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    commenced(store)
    record(store, change("substituted", in_texts={version.id: "no"}))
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
    record(store, change("substituted", in_texts={version.id: "yes"}))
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
    first = change("substituted", in_texts={version.id: "no"})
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


@pytest.mark.parametrize("effect", ["substituted", "inserted"])
def test_a_claim_quoting_a_qualified_passage_gets_an_oa_receipt_2(store, effect):
    """9.5: Law check never certifies words a later law substituted as the law's words now."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from api.catalogue import LegacyCatalogue
    from api.receipts import ReceiptSigner, verify_receipt
    from api.repositories import LegacyRepository
    from retrieval.verify import verify_claim

    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    commenced(store)
    scope = {"locators": (), "inserted": ["s. 2A"], "insert_after": "sec_2"} if effect == "inserted" else {}
    record(store, change(effect, in_texts={version.id: "no"}, **scope))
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
    qualification = receipt["findings"]["qualifications"][0]["statement"]
    if effect == "inserted":
        assert qualification.startswith("S. 2A was inserted after s. 2")
        assert receipt["findings"]["quote"] == "exact"
        assert "changed the words" not in receipt["statement"]
    else:
        assert qualification == SENTENCE
    assert qualification in receipt["statement"] and "as published" in receipt["statement"]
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
    record(store, change("substituted", in_texts={version.id: "no"}),
           change("repealed", locators=("sec_3",), in_texts={version.id: "yes"}))  # fmt: skip
    assert client.get(f"/versions/{version.id}/text").headers["X-Unapplied-Changes"] == "1"
    assert client.get(f"/versions/{version.id}/structure").headers["X-Unapplied-Changes"] == "1"


def test_dated_provision_reader_matches_api_and_never_falls_back(store, tmp_path, monkeypatch):
    from api import site as site_module
    from api.site import create_site_app

    assert site_module.DATED_PASSAGES is False  # off until the dated-wording decision
    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    commenced(store)
    record(store, change("substituted", in_texts={version.id: "yes"}))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    site = TestClient(create_site_app(store, tmp_path))
    p = f"/sources/{WORK}/passage"
    q = {"anchor": nodes["sec_2"].id, "version": version.id, "as_of": "2023-12-01"}
    original = client.get("/anchors/" + q["anchor"], params={"as_of": q["as_of"]})
    assert original.is_success, original.text
    view = original.json()
    assert "after the date asked" in view["warnings"][0]
    assert site.get(p, params=q).status_code == 400
    assert "dated_passages" not in site.get(f"/sources/{WORK}/text").json()
    from api.main import create_app

    mcp = TestClient(create_app(store, tmp_path))
    rpc = mcp.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 1,
            "params": {"name": "get_anchor", "arguments": {"anchor_id": q["anchor"], "as_of": q["as_of"]}},
        },
    )
    assert rpc.status_code == 200, rpc.text
    import json

    assert json.loads(rpc.json()["result"]["content"][0]["text"])["warnings"] == view["warnings"]
    monkeypatch.setattr(site_module, "DATED_PASSAGES", True)
    monkeypatch.setattr(site_module, "opened", lambda service, capability: Every())
    assert site.get(f"/sources/{WORK}/text").json()["dated_passages"] is True
    got = site.get(p, params=q)
    assert got.is_success, got.text
    data = got.json()
    for field in ("span_hash", "content_hash", "text", "citation", "official_url", "anchor_id", "version_id"):
        assert data[field] == view[field]
    assert view["warnings"][0] in data["warnings"]
    assert site.get(p, params=q | {"version": "ver_other"}).status_code == 404
    assert site.get(p, params=q | {"as_of": "2024-02-30"}).status_code == 400
    assert site.get(p + "?version=other", params=list(q.items()) + [("version", "other")]).status_code == 400


@pytest.mark.parametrize("language", ["en", "fr"])
def test_history_source_pins_agree_across_all_three_dates(store, tmp_path, language, monkeypatch):
    """An explicit original pin never follows a later translation or a renumbering."""
    import json

    from api import site as site_module
    from api.main import create_app
    from api.site import create_site_app

    monkeypatch.setattr(site_module, "DATED_PASSAGES", True)
    monkeypatch.setattr(site_module, "opened", lambda service, capability: Every())
    from demo.quality.reader import ORIGINAL

    words = ORIGINAL[language]
    _, edition, nodes = publish_act(
        store,
        [*UNITS[:4], {"kind": "paragraph", "text": words}],
        language=language,
        effective_from=date(2025, 1, 1),
    )
    record(
        store,
        change(
            "substituted",
            locators=("sec_3",),
            date_from="2025-07-01",
            in_texts={edition.id: "no"},
            asserting_citation="Amendment A",
        ),
    )
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    site = TestClient(create_site_app(store, tmp_path))
    mcp = TestClient(create_app(store, tmp_path))
    anchor = nodes["sec_3"].id
    for day, affected in [("2025-06-30", False), ("2025-08-01", True), ("2025-11-01", True)]:
        query = {"as_of": day}
        rest = client.get("/anchors/" + anchor, params=query)
        assert rest.is_success, rest.text
        view = rest.json()
        response = site.get(
            f"/sources/{WORK}/passage", params=query | {"anchor": anchor, "version": edition.id}
        )
        assert response.is_success, response.text
        page = response.json()
        rpc = mcp.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_anchor", "arguments": query | {"anchor_id": anchor}},
            },
        )
        machine = json.loads(rpc.json()["result"]["content"][0]["text"])
        for field in (
            "span_hash",
            "content_hash",
            "text",
            "start_byte",
            "end_byte",
            "version_id",
            "anchor_id",
            "citation",
        ):
            assert page[field] == view[field] == machine[field]
        assert page["text"].strip() == words
        assert page["version_id"] == edition.id and page["as_of"] == day
        assert machine.get("warnings") == view.get("warnings")
        # A reviewed future change is disclosed separately, never applied to the source words.
        [entry] = view["unapplied_changes"]
        assert entry["timing"] == ("in_effect" if affected else "prospective")
        assert entry["in_this_text"] == "no"
        assert ("after the date asked" in entry["statement"]) == (not affected)
        assert entry["statement"] in page["warnings"] and "Amendment A" in entry["statement"]
        assert all(w in page["warnings"] for w in view.get("warnings", []))


def test_the_record_page_route_takes_no_date_while_the_date_field_is_off(store, tmp_path, monkeypatch):
    from api.site import create_site_app

    _, version, nodes = publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    site = TestClient(create_site_app(store, tmp_path))
    query = {"anchor": nodes["sec_2"].id, "version": version.id}
    plain = site.get(f"/sources/{WORK}/passage", params=query)
    assert plain.is_success and plain.json()["as_of"] is None
    for day in ("2023-12-01", "1900-01-01", "9999-12-31"):
        assert site.get(f"/sources/{WORK}/passage", params=query | {"as_of": day}).status_code == 400
    monkeypatch.setattr("api.site.QUOTE_PROVISIONS", False)
    assert site.get(f"/sources/{WORK}/passage", params=query).status_code == 404
    ordinary = site.get(f"/sources/{WORK}/text")
    assert ordinary.is_success and ordinary.json()["quote_provisions"] is False


def test_site_counts_the_omitted_change_beyond_the_first_page(store, tmp_path):
    from api.site import create_site_app

    _, version, _ = publish_act(store, UNITS)
    included = {version.id: "yes"}
    record(
        store,
        change("repealed", date_from="2023-10-01"),
        *(change("substituted", in_texts=included) for _ in range(100)),
    )
    page = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/legal-changes").json()
    assert page["total"] == 101 and len(page["items"]) == 100
    assert all(c["texts"][0]["in_this_text"] == "yes" for c in page["items"])
    assert page["version_summaries"] == [
        {
            "version_id": version.id, "language": "en", "content_hash": version.content_hash,
            "included": 100, "omitted": 0, "partial": 0, "unchecked": 1,
            "timing": {"in_effect": 1, "prospective": 0, "uncertain": 0},
            "assessed_on": page["version_summaries"][0]["assessed_on"],
            "unlisted": page["version_summaries"][0]["unlisted"],
        }
    ]  # fmt: skip
    assert date.fromisoformat(page["version_summaries"][0]["assessed_on"])
    # AR06: the one that has no room is explained by the law that made it, never listed itself.
    unlisted = page["version_summaries"][0]["unlisted"]
    assert unlisted["total"] == 1 and [law["count"] for law in unlisted["laws"]] == [1]
    assert not {"event_id", "affected"} & set(unlisted["laws"][0])


def test_the_summary_tells_timing_apart_and_names_at_most_three_laws():
    """Q04.2: each current change once; a corrected one never; a law not public is counted, not named."""
    from retrieval.qualifications import Change, bounded

    def one(n, law, day=date(2020, 1, 1), **more):
        return Change(
            f"e{n}",
            "repealed",
            "whole",
            (),
            day,
            amending_citation=law,
            evidence_url=f"https://x/{law}",
            **more,
        )

    changes = [
        one(1, "Act A"), one(2, "Act A", date(2999, 1, 1)), one(3, "Act B", conditions="when notified"),
        one(4, "Act C"), one(5, "Act D"), one(6, None), one(7, "Act A", in_texts={"v": "yes"}),
        one(8, "Act E", supersedes="e9"), one(9, "Act Z"),
    ]  # fmt: skip
    found = bounded(changes, "v", date(2026, 1, 1), listed={"e8"})
    assert (found["included"], found["unchecked"]) == (1, 7) and found["assessed_on"] is None
    assert found["timing"] == {"in_effect": 5, "prospective": 1, "uncertain": 1}
    assert found["unlisted"]["total"] == 6
    assert [(x["amending_citation"], x["count"]) for x in found["unlisted"]["laws"]] == [
        ("Act A", 2), ("Act B", 1), ("Act C", 1),
    ]  # fmt: skip


def test_a_hundred_corrected_changes_cannot_hide_the_current_ones(store, tmp_path):
    """AR25 (Q04-T25): what a later review corrected is left out before the reader's hundred are chosen,
    counted or cut; the history keeps every one, and says which change corrects it."""
    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository
    from api.site import create_site_app

    _, version, _ = publish_act(store, UNITS)
    no, yes = {version.id: "no"}, {version.id: "yes"}
    wrong = [change("substituted", date_from="2030-01-01", in_texts=no) for _ in range(100)]
    right = [change("substituted", date_from="2023-10-02", in_texts=yes) for _ in wrong]
    for (_, corrected), (old, _) in zip(right, wrong, strict=True):
        corrected["event"]["supersedes"] = old
    record(store, *wrong, *right, change("repealed", date_from="2023-10-01", in_texts=no))
    page = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/legal-changes").json()
    assert page["total"] == 101 and len(page["items"]) == 100
    assert all(c["effective_from"] == "2023-10-02" and not c["superseded_by"] for c in page["items"])
    counts = page["version_summaries"][0]
    assert [counts[k] for k in ("included", "omitted", "partial", "unchecked")] == [100, 1, 0, 0]
    with store.engine.connect() as connection:
        history = LegacyCatalogue(LegacyRepository(connection)).legal_changes(WORK, limit=100)
    assert history.total == 201 and all(c.superseded_by for c in history.items)


def test_a_change_withdrawn_while_the_answer_is_sent_sends_none_of_it(store, tmp_path, monkeypatch):
    """GRF-11: the site reads the list again just before its first byte."""
    from api.catalogue import LegacyCatalogue
    from api.site import create_site_app

    _, version, _ = publish_act(store, UNITS)
    record(store, change("repealed", date_from="2023-10-01"), change("substituted", date_from="2023-11-01"))
    site = TestClient(create_site_app(store, tmp_path))
    path = f"/sources/{WORK}/legal-changes"
    assert site.get(path).status_code == 200
    read, calls = LegacyCatalogue.legal_changes, []

    def changing(self, *args, **asked):
        calls.append(1)
        page = read(self, *args, **asked)
        return page if len(calls) == 1 else page.model_copy(update={"items": page.items[:1], "total": 1})

    monkeypatch.setattr(LegacyCatalogue, "legal_changes", changing)
    refused = site.get(path)
    assert refused.status_code == 503 and len(calls) == 2 and "items" not in refused.json()


def test_an_answer_kept_only_by_hash_is_not_checked_and_an_answer_never_crosses_editions(store, tmp_path):
    """S1 Q04.2: a hash names no edition, even while it is unique, so an answer kept by hash counts as not
    checked; an answer for one version is never read for a twin with the same words."""
    from api.store import tables

    _, version, nodes = publish_act(store, UNITS)
    by_hash = change("substituted", in_texts={version.content_hash: "yes"})
    record(store, by_hash)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    path = f"/anchors/{nodes['sec_2'].id}"
    [warning] = client.get(path).json()["unapplied_changes"]
    assert warning["in_this_text"] == "unknown"
    record(store, by_hash, change("substituted", in_texts={version.id: "yes"}))
    assert len(client.get(path).json()["unapplied_changes"]) == 1  # the hash-keyed one only
    other = version.model_copy(update={"id": "ver_" + "a" * 32})
    with store.engine.begin() as conn:
        conn.execute(
            tables["versions"]
            .insert()
            .values(
                id=other.id, source_id=WORK, language=other.language, payload=other.model_dump(mode="json")
            )
        )
    from test_postgres_s1_inclusion_fixtures import grant_by_name

    grant_by_name(store, other.id)
    assert client.get(f"/versions/{version.id}/text").headers.get("x-unapplied-changes") == "1"
    assert client.get(f"/versions/{other.id}/text").headers.get("x-unapplied-changes") == "2"


def test_the_amending_words_are_given_with_the_change_and_a_page_ends_before_they_overfill_it(
    store, tmp_path
):
    """The words stand under the law they change, whether or not the amending law has a record here."""
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    words = "3. Section 2 is substituted—\n\n“2. The levy is payable yearly.”"
    short = [change("substituted", amending_words=words), change("repealed", ("sec_3",), "2023-09-01")]
    record(store, *short)
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    first, second = client.get(f"/sources/{WORK}/legal-changes").json()["items"]
    assert first["amending_words"] == words and first["amending_work_id"] is None
    assert "amending_words" not in second  # none recorded, none invented

    long = [change("substituted", date_from=f"2025-0{n}-01", amending_words="w" * 15_000) for n in (1, 2, 3)]
    record(store, *short, *long)  # a run publishes the whole set
    seen, cursor, pages = [], None, 0
    while True:
        params = {"cursor": cursor} if cursor else {}
        page = client.get(f"/sources/{WORK}/legal-changes", params=params).json()
        assert sum(len(c.get("amending_words", "")) for c in page["items"]) <= 20_000
        seen, cursor, pages = [*seen, *(c["event_id"] for c in page["items"])], page["next_cursor"], pages + 1
        if not cursor:
            break
    assert pages == 3 and len(seen) == len(set(seen)) == 5  # every change once, none dropped


def test_the_words_go_when_the_changed_law_s_text_is_no_longer_published(store, tmp_path):
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    record(store, change("substituted", amending_words="The levy is payable yearly."))
    client = TestClient(create_v1_app(store, tmp_path, lambda: []))
    assert client.get(f"/sources/{WORK}/legal-changes").json()["items"][0]["amending_words"]
    with store.engine.begin() as conn:
        conn.execute(
            text("UPDATE rights SET payload = jsonb_set(payload::jsonb, '{approved_versions}', '[]')::json")
        )
    answer = client.get(f"/sources/{WORK}/legal-changes")
    assert "payable yearly" not in answer.text
