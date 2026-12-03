"""Two fixes before the two-level release: a judgment's opinions take a stable place after the lead
judgment (by the judge's name, as the court lists them) unless a reviewer gives one, without moving any
approval; and an annex's "Where it stands" applies the publisher's own test of the main law's approval,
text included."""

from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient
from test_two_level_components import _make_reading, _MiniLibrary, _valid_rw_details

from schema.jurisdictions import registry as load_profiles
from workbench import app as wb_app
from workbench import content
from workbench.review import Review
from workbench.store import Store, connect

CASE = "ng-sc-sc-cv-495-2026-2026-09-24"


def _opinion(judge: str) -> dict:
    return {
        "id": f"{CASE}-hon-justice-{judge}",
        "work": CASE,
        "type": "judgment",
        "jurisdiction": "ng",
        "language": "en",
        "title": "A v. B",
        "url": f"https://scnwebsites3.s3.af-south-1.amazonaws.com/{judge}.pdf",
    }


LEAD = {"id": CASE, "type": "judgment", "jurisdiction": "ng", "language": "en", "title": "A v. B"}
# Listed out of order, as a collection might give them.
OPINIONS = [_opinion("stephen-jonah-adah"), _opinion("adamu-jauro"), _opinion("haruna-simon-tsammani")]


def test_opinions_follow_the_lead_judgment_by_the_judges_name():
    orders = content.opinion_orders([LEAD, *OPINIONS])
    assert orders == {
        f"{CASE}-hon-justice-adamu-jauro": 1,
        f"{CASE}-hon-justice-haruna-simon-tsammani": 2,
        f"{CASE}-hon-justice-stephen-jonah-adah": 3,
    }


def test_a_reviewers_order_wins_and_no_approval_moves(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    docs = [LEAD, *OPINIONS]
    library = _MiniLibrary(docs, {d["id"]: _make_reading() for d in docs})
    review = Review(store, library, load_profiles())
    record = {"details": {"identity.title": "A v. B"}, "absent": {}}

    jauro, adah = OPINIONS[1], OPINIONS[0]
    assert review.component_info(LEAD)["values"]["component_order"] == 0
    assert review.component_info(jauro)["values"]["component_order"] == 1
    assert review.component_info(adah)["values"]["component_order"] == 3
    # The order shown as a default is not saved: with no Level 2 values saved, an opinion's Details
    # hash is the one its approval was made with before opinions had an order.
    assert content.details_sha256(record, None) == content.details_sha256(record, {})
    legacy = hashlib.sha256(content.canonical_json(record).encode()).hexdigest()  # before two-level Details
    assert content.details_sha256(record, None) == legacy

    store.save_component_details(
        adah["id"], 0, "reviewer@example.org", component={"component_order": 1}, comment="read first"
    )
    saved = store.latest_component_details(adah["id"])
    assert review.component_info(adah, saved)["values"]["component_order"] == 1


def test_an_annex_waits_again_when_the_main_laws_text_changes_after_approval(tmp_path):
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    main = {
        "id": "rw-law-031-2024-en",
        "work": "rw-law-031-2024",
        "type": "law",
        "jurisdiction": "rw",
        "language": "en",
        "title": "Law n° 031/2024",
    }
    annex = {
        **main,
        "id": "rw-law-031-2024-annex-1-en",
        "part": "annex-1",
        "title": "Annex to Law n° 031/2024",
        "pages": [59, 97],
    }
    library = _MiniLibrary([main, annex], {main["id"]: _make_reading(), annex["id"]: _make_reading()})
    store.add_operator("approver@example.org", "Approver", {"reviewer", "approver"})
    store.save_details(
        "rw-law-031-2024",
        0,
        "approver@example.org",
        details=_valid_rw_details(),
        absent={},
        status="confirmed",
    )
    review = Review(store, library, load_profiles())
    for act in (main, annex):
        now = review.state(act)
        store.record_approval(
            act["id"],
            0,
            "approver@example.org",
            decision="approved",
            content_sha256=content.content_sha256(now["final"]),
            details_sha256=content.details_sha256(now["record"], store.latest_component_details(act["id"])),
            rights_basis="RW-1",
            materials={},
        )
        assert review.approved(act) and review.state(act)["approved"]

    client = TestClient(
        wb_app.create_app(store=store, library=library, dev_login=True), base_url="http://127.0.0.1"
    )
    assert client.post("/auth/dev", json={"email": "approver@example.org"}).status_code == 200

    def standing() -> str:
        return client.get(f"/api/documents/{annex['id']}").json()["publication"]["state"]

    assert standing() != "waiting_main"

    # The main law's text changes after its approval; its Details do not.
    page = review.state(main)["final"][0]
    units = [
        {**unit, "text": unit["text"] + " (corrected)"} if "text" in unit else unit for unit in page["units"]
    ]
    store.save_page(
        main["id"],
        1,
        0,
        "approver@example.org",
        reading_sha256="a" * 64,
        units=units,
        status="checked",
        resolutions={},
    )
    assert not review.approved(main) and not review.state(main)["approved"]
    assert review.approved(annex)  # the annex itself is still approved as it stands
    assert standing() == "waiting_main"
