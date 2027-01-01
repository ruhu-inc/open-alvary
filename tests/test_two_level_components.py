"""Regression test suite for the Two-Level Work vs. Component Architecture (FRBR / Akoma Ntoso)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from api import reader as public_reader
from ingestion import nicn, rw_gazette
from operations import migrate_components
from schema.jurisdictions import registry as load_profiles
from schema.public import TextDetails
from workbench import app as wb_app
from workbench import content, publishing
from workbench.review import Review
from workbench.store import Store, connect


def _make_reading(pages: int = 1, text: str = "Article 1. Purpose.") -> dict:
    return {
        "input_sha256": "a" * 64,
        "primary": {"reader": "test-reader", "version": {}},
        "checks": [],
        "summary": {"pages": pages, "missing_checks": []},
        "pages": [
            {
                "page": i + 1,
                "text": text,
                "nodes": [
                    {
                        "kind": "paragraph",
                        "text": text,
                        "bbox": [0, 0, 100, 20],
                    }
                ],
                "flags": [],
            }
            for i in range(pages)
        ],
    }


class _MiniLibrary:
    def __init__(self, docs: list[dict], readings: dict[str, dict]):
        self._docs = {d["id"]: d for d in docs}
        self._readings = readings
        self._manifest = {
            "collection": "test",
            "jurisdiction": docs[0]["jurisdiction"],
            "rights_basis": "Official legislative text.",
            "documents": docs,
        }

    def documents(self) -> list[dict]:
        return list(self._docs.values())

    def has(self, act_id: str) -> bool:
        return act_id in self._docs

    def listed(self, act_id: str) -> dict:
        return self._docs[act_id]

    def act(self, act_id: str) -> dict:
        return self._docs[act_id]

    def reading(self, act_id: str) -> dict:
        return self._readings[act_id]

    def manifest_for(self, act_id: str) -> dict:
        return self._manifest

    def staging_for(self, act_id: str) -> Path:
        return Path("no-such-folder")

    def provenance(self, act_id: str) -> dict:
        return {
            "url": self._docs[act_id].get("url") or "https://www.minijust.gov.rw/gazette.pdf",
            "sha256": "b" * 64,
            "retrieved_at": "2026-11-20T00:00:00+00:00",
        }

    def has_original(self, act_id: str) -> bool:
        return False


def _valid_rw_details(title: str = "Law n° 031/2024", number_printed: str = "Law n° 031/2024") -> dict:
    return {
        "identity.family": "legislation",
        "identity.type": "act",
        "identity.title": title,
        "identity.number.value": "031/2024",
        "identity.number.printed": number_printed,
        "identity.year": "2024",
        "identity.citation": title,
        "issued_by": "Parliament of Rwanda",
        "publication.name": "Official Gazette of the Republic of Rwanda",
        "publication.url": "https://www.minijust.gov.rw/gazette-31-2024.pdf",
        "publication.date": "2024-06-01",
        "text.form": "gazette_publication",
        "text.version.label": "As published",
        "status.legal": "in_force",
        "status.as_of": "2026-12-01",
        "classification.hierarchy": "primary",
        "expressions": [{"language": "en", "direction": "ltr", "this_text": "yes", "title": title}],
    }


# ---------------------------------------------------------------------------
# Edge Case 8: Hash backward compatibility & per-component invalidation
# ---------------------------------------------------------------------------


def test_hash_backward_compatibility_and_per_component_invalidation(tmp_path: Path):
    store = Store(connect(f"sqlite:///{tmp_path / 'wb.db'}"))
    docs = [
        {
            "id": "rw-law-031-2024-en",
            "work": "rw-law-031-2024",
            "jurisdiction": "rw",
            "language": "en",
            "type": "act",
            "title": "Law n° 031/2024",
            "pages": [54, 58],
        },
        {
            "id": "rw-law-031-2024-annex-1-en",
            "work": "rw-law-031-2024",
            "part": "annex-1",
            "jurisdiction": "rw",
            "language": "en",
            "type": "act",
            "title": "Annex 1 — Grant Agreement",
            "pages": [59, 97],
        },
    ]
    readings = {d["id"]: _make_reading() for d in docs}
    lib = _MiniLibrary(docs, readings)
    review = Review(store, lib, load_profiles())

    # Save Level 1 confirmed details
    store.save_details(
        "rw-law-031-2024",
        0,
        "reviewer@example.org",
        details=_valid_rw_details(),
        absent={},
        status="confirmed",
    )
    rec = store.latest_details("rw-law-031-2024")

    # 1. Exact legacy hash when no Level 2 override exists
    legacy_hash = content.details_sha256(rec)
    assert content.details_sha256(rec, None) == legacy_hash
    assert content.details_sha256(rec, {"component": {"component_role": "main"}}) == legacy_hash

    # Approve both Main Law and Annex under the legacy hash
    for d in docs:
        store.save_page(
            d["id"],
            1,
            0,
            "reviewer@example.org",
            reading_sha256=content.reading_sha256(readings[d["id"]]["pages"][0]),
            units=content.units_from(readings[d["id"]]["pages"][0]),
            status="checked",
            resolutions={},
            comment="ok",
        )
        st = review.state(d)
        store.record_approval(
            d["id"],
            0,
            "approver@example.org",
            decision="approved",
            content_sha256=st["content_sha256"],
            details_sha256=st["details_sha256"],
            text_sha256=None,
            structure_sha256=None,
            serialization_profile=None,
            structure_rules=None,
            rights_basis="RW-1",
            materials={k: True for k in content.MATERIALS},
        )

    assert review.state(docs[0])["approved"] is True
    assert review.state(docs[1])["approved"] is True

    # 2. Editing Level 2 on the Annex invalidates ONLY the Annex, never the Main Law
    store.save_component_details(
        "rw-law-031-2024-annex-1-en",
        0,
        "reviewer@example.org",
        component=content.validate_component_details(
            {
                "component_role": "annex",
                "component_key": "annex-1",
                "component_order": 1,
                "component_title": "Annex 1 — Grant Agreement (Nyungwe-Ruhango Corridor)",
                "component_pages": "59–97",
                "component_status_override": "superseded",
                "component_status_note": "Replaced by Protocol of 2027",
            }
        ),
    )
    assert review.state(docs[0])["approved"] is True  # Main Law untouched!
    assert review.state(docs[1])["approved"] is False  # Only Annex invalidated!

    # 3. Editing Level 1 (e.g., repealing the Main Law) invalidates ALL components of the Work
    updated = {**_valid_rw_details(), "status.legal": "repealed"}
    store.save_details(
        "rw-law-031-2024",
        1,
        "reviewer@example.org",
        details=updated,
        absent={},
        status="confirmed",
    )
    assert review.state(docs[0])["approved"] is False
    assert review.state(docs[1])["approved"] is False


# ---------------------------------------------------------------------------
# Edge Cases 1, 2, 4b, 5, 9: Annex-title guard, status overrides, multi-opinion URLs,
# Where it stands reconciliation, and Option A (waiting_main)
# ---------------------------------------------------------------------------


def test_annex_title_guard_and_component_endpoints(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ALVARY_REVIEW_DEV_LOGIN", "1")
    monkeypatch.delenv("ALVARY_REVIEW_OIDC_CLIENT_ID", raising=False)
    store = Store(connect(f"sqlite:///{tmp_path / 'wb.db'}"))
    docs = [
        {
            "id": "rw-law-031-2024-en",
            "work": "rw-law-031-2024",
            "jurisdiction": "rw",
            "language": "en",
            "type": "act",
            "title": "Law n° 031/2024",
            "pages": [54, 58],
            "currency": {"status": "in_force", "basis": "listing"},
        },
        {
            "id": "rw-law-031-2024-annex-1-en",
            "work": "rw-law-031-2024",
            "part": "annex-1",
            "jurisdiction": "rw",
            "language": "en",
            "type": "act",
            "title": "Annex 1 — Grant Agreement",
            "pages": [59, 97],
            "currency": {"status": "unknown", "basis": "none"},
        },
        {
            "id": "ng-sc-sc-1024-2019-2026-06-05",
            "jurisdiction": "ng",
            "language": "en",
            "type": "judgment",
            "title": "Lead Case v. Respondent",
            "url": "https://supremecourt.gov.ng/lead.pdf",
        },
        {
            "id": "ng-sc-sc-1024-2019-2026-06-05-hon-justice-tsammani",
            "work": "ng-sc-sc-1024-2019-2026-06-05",
            "opinion": "contribution",
            "justice": "Hon. Justice Haruna Simon Tsammani",
            "jurisdiction": "ng",
            "language": "en",
            "type": "judgment",
            "title": "Lead Case v. Respondent",
            "url": "https://supremecourt.gov.ng/contributor_c8868172.pdf",
        },
    ]
    readings = {d["id"]: _make_reading() for d in docs}
    lib = _MiniLibrary(docs, readings)
    store.add_operator("reviewer@example.org", "Reviewer", {"reviewer", "approver"})
    app = wb_app.create_app(store=store, library=lib, dev_login=True)
    client = TestClient(app, base_url="http://127.0.0.1")

    # Dev sign-in
    r = client.post("/auth/dev", json={"email": "reviewer@example.org"})
    assert r.status_code == 200
    csrf = client.get("/api/me").json()["csrf"]
    headers = {"X-CSRF-Token": csrf}

    # Annex-title guard blocks saving "Annex to Law..." into shared Work Details
    bad_details = _valid_rw_details(title="Annex to Law n° 031/2024")
    r_bad = client.post(
        "/api/documents/rw-law-031-2024-annex-1-en/details",
        json={"expected_revision": 0, "status": "draft", "details": bad_details, "absent": {}},
        headers=headers,
    )
    assert r_bad.status_code == 422
    assert "This document only" in (r_bad.json().get("message") or r_bad.json().get("detail") or "")

    # ... and an annex's title that names the annex in brackets (rw-law-019-2024 on staging)
    r_bad_mid = client.post(
        "/api/documents/rw-law-031-2024-annex-1-en/details",
        json={
            "expected_revision": 0,
            "status": "draft",
            "details": _valid_rw_details(title="Loan Agreement Rwanda - AfDB (Annex to Law n° 031/2024)"),
            "absent": {},
        },
        headers=headers,
    )
    assert r_bad_mid.status_code == 422

    # Pages guard blocks saving Annex's own page span (59–97) into shared Work publication.pages
    bad_pages_details = {**_valid_rw_details(), "publication.pages": "59–97"}
    r_bad_pages = client.post(
        "/api/documents/rw-law-031-2024-annex-1-en/details",
        json={"expected_revision": 0, "status": "draft", "details": bad_pages_details, "absent": {}},
        headers=headers,
    )
    assert r_bad_pages.status_code == 422
    assert "This document only" in (
        r_bad_pages.json().get("message") or r_bad_pages.json().get("detail") or ""
    )

    # Saving Level 2 component details independently works & returns revision 1
    r_comp = client.post(
        "/api/documents/rw-law-031-2024-annex-1-en/component-details",
        json={
            "expected_revision": 0,
            "component": {
                "component_role": "annex",
                "component_key": "annex-1",
                "component_order": 1,
                "component_title": "Annex 1 — Grant Agreement",
                "component_pages": "59–97",
                "component_status_override": "in_force",
                "component_status_note": "Saved under s. 98 of Repealing Act",
            },
            "comment": "Set savings clause override",
        },
        headers=headers,
    )
    assert r_comp.status_code == 200
    assert r_comp.json()["revision"] == 1

    # Edge Case 9: Multi-opinion SC judgment saves its own official_copy_url without clobbering Lead
    r_op = client.post(
        "/api/documents/ng-sc-sc-1024-2019-2026-06-05-hon-justice-tsammani/component-details",
        json={
            "expected_revision": 0,
            "component": {
                "component_role": "opinion",
                "component_key": "opinion-tsammani",
                "component_order": 2,
                "component_title": "Concurring Opinion — Hon. Justice Haruna Simon Tsammani",
                "official_copy_url": "https://supremecourt.gov.ng/contributor_c8868172.pdf",
            },
        },
        headers=headers,
    )
    assert r_op.status_code == 200
    op_det = client.get("/api/documents/ng-sc-sc-1024-2019-2026-06-05-hon-justice-tsammani/details").json()
    assert (
        op_det["component"]["values"]["official_copy_url"]
        == "https://supremecourt.gov.ng/contributor_c8868172.pdf"
    )

    # "Where it stands" distinguishes confirmed Repealed superseding older RLRC In force
    store.save_details(
        "rw-law-031-2024",
        0,
        "reviewer@example.org",
        details={**_valid_rw_details(), "status.legal": "repealed", "status.as_of": "2026-12-02"},
        absent={},
        status="confirmed",
    )
    main_doc = client.get("/api/documents/rw-law-031-2024-en").json()
    assert main_doc["standing"]["standing_state"] == "superseded_by_review"
    annex_doc = client.get("/api/documents/rw-law-031-2024-annex-1-en").json()
    assert annex_doc["standing"]["standing_state"] == "listing_omitted"


# ---------------------------------------------------------------------------
# Edge Cases 3, 4b (Option A), 5: Public reader ordering, main-first, & Option A hold
# ---------------------------------------------------------------------------


def test_public_reader_component_ordering_and_option_a_waiting_main():
    # Edge Case 5: strict integer sort (annex-2 before annex-10), main-first selection
    now = datetime(2026, 12, 1, tzinfo=UTC)
    v_annex10 = TextDetails(
        id="ver_a10",
        source_id="rw-law-001-2024",
        content_hash="1" * 64,
        verification_status="verified",
        content_verifier="rev",
        content_verified_at=now,
        language="en",
        retrieved_at=now,
        component_role="annex",
        component_key="annex-10",
        component_order=10,
        component_title="Annex 10",
    )
    v_annex2 = TextDetails(
        id="ver_a2",
        source_id="rw-law-001-2024",
        content_hash="2" * 64,
        verification_status="verified",
        content_verifier="rev",
        content_verified_at=now,
        language="en",
        retrieved_at=now,
        component_role="annex",
        component_key="annex-2",
        component_order=2,
        component_title="Annex 2",
    )
    v_main = TextDetails(
        id="ver_main",
        source_id="rw-law-001-2024",
        content_hash="3" * 64,
        verification_status="verified",
        content_verifier="rev",
        content_verified_at=now,
        language="en",
        retrieved_at=now,
    )
    chosen, matched, missed = public_reader.reader_text([v_annex10, v_annex2, v_main], "en")
    assert chosen.id == "ver_main"
    assert matched == "default"
    assert missed == []

    ordered = public_reader.listed([v_annex10, v_annex2, v_main])
    assert [row["id"] for row in ordered] == ["ver_main", "ver_a2", "ver_a10"]
    # Non-component main version keeps legacy JSON shape (no component_* keys emitted)
    assert "component_role" not in ordered[0]
    assert ordered[1]["component_order"] == 2

    # Edge Case 4b (Option A): Approved Annex with unapproved Main Law shows waiting_main
    where = publishing.standing(
        {"id": "rw-law-001-2024-annex-1-en", "part": "annex-1"},
        {
            "approved": True,
            "head": {"created_at": now},
            "component": {"values": {"component_role": "annex", "component_key": "annex-1"}},
        },
        None,
        {
            "catalogue": {"until": "2027-10-18", "by": "Owner"},
            "text": {"until": "2027-10-27", "types": ["act"]},
        },
        main_approved=False,
    )
    assert where["state"] == "waiting_main"
    assert "Main Law" in where["words"]


# ---------------------------------------------------------------------------
# Edge Cases 10 & 11: Rwanda signature/Seal boundary & NICN duplicate suppression
# ---------------------------------------------------------------------------


def test_rwanda_annex_trailing_signature_page_and_nicn_duplicates():
    # Edge Case 10: Standalone trilingual signature page following "Seen to be annexed" stays in annex
    split = [
        {"page": 1, "columns": [{"language": "en", "lines": [{"text": "ANNEX I: GRANT AGREEMENT"}]}]},
        {
            "page": 2,
            "columns": [{"language": "en", "lines": [{"text": "Seen to be annexed to Law n° 031/2024"}]}],
        },
        {
            "page": 3,
            "columns": [
                {
                    "language": "en",
                    "lines": [
                        {"text": "Kigali, on 01/06/2024"},
                        {"text": "(sé)"},
                        {"text": "President of the Republic"},
                    ],
                }
            ],
        },
    ]
    roles = rw_gazette.annex_pages(split)
    assert roles == {1: 1, 2: 1, 3: 1}

    # Edge Case 11: NICN duplicate `-r<id>` detection
    items = {
        "item-1": {
            "source": nicn.SOURCE,
            "sha256": "1" * 64,
            "listed": {"record_id": 100, "suit_no": "NICN/LA/497/2020", "judgment_date": "2026-01-08"},
        },
        "item-2": {
            "source": nicn.SOURCE,
            "sha256": "2" * 64,
            "listed": {"record_id": 10704, "suit_no": "NICN/LA/497/2020", "judgment_date": "2026-01-08"},
        },
    }
    dups = nicn.find_duplicate_record_ids(items)
    assert dups == {"ng-nicn-la-497-2020-2026-01-08-r10704": "ng-nicn-la-497-2020-2026-01-08"}


# ---------------------------------------------------------------------------
# Dry-run migration & restoration test (simulating overwritten Rwandan Work)
# ---------------------------------------------------------------------------


def test_migrate_components_dry_run_and_apply_restoration(tmp_path: Path, monkeypatch):
    # The restore itself, on a work the owner has not left for reviewers (rw-law-031-2024 is, since 2026-12-06).
    monkeypatch.setattr(migrate_components, "LEFT_FOR_REVIEWERS", ())
    store = Store(connect(f"sqlite:///{tmp_path / 'mig.db'}"))
    # Rev 1: clean Main Law title
    store.save_details(
        "rw-law-031-2024",
        0,
        "reviewer@example.org",
        details=_valid_rw_details(title="Law n° 031/2024"),
        absent={},
        status="confirmed",
    )
    # Rev 2: accidentally overwritten from Annex
    store.save_details(
        "rw-law-031-2024",
        1,
        "reviewer@example.org",
        details=_valid_rw_details(title="Annex to Law n° 031/2024"),
        absent={},
        status="confirmed",
    )
    docs = [
        {"id": "rw-law-031-2024-en", "work": "rw-law-031-2024", "jurisdiction": "rw", "language": "en"},
        {
            "id": "rw-law-031-2024-annex-1-en",
            "work": "rw-law-031-2024",
            "part": "annex-1",
            "jurisdiction": "rw",
            "language": "en",
            "title": "Annex 1",
            "pages": [59, 97],
        },
        {"id": "ng-nicn-la-10-2022-2025-01-01", "jurisdiction": "ng"},
        {"id": "ng-nicn-la-10-2022-2025-01-01-r10704", "jurisdiction": "ng"},
    ]

    report = migrate_components.analyze_migration(store, docs)
    assert report["approved_hash_drift_count"] == 0
    assert report["overwritten_works_count"] == 1
    assert report["overwritten_works"][0]["work_id"] == "rw-law-031-2024"
    assert report["overwritten_works"][0]["in_known_14"] is True
    assert report["overwritten_works"][0]["restore_from_revision"] == 1
    assert report["nicn_duplicates_count"] == 1

    # Apply restoration and confirm Work title is restored cleanly while preserving later status research
    applied = migrate_components.apply_migration(store, report, actor="owner@example.org", docs=docs)
    assert len(applied["restored_works"]) == 1
    assert store.latest_details("rw-law-031-2024")["details"]["identity.title"] == "Law n° 031/2024"


# ---------------------------------------------------------------------------
# Second-pass peer-review regression tests (all 5 Blocking + 6 Important fixes)
# ---------------------------------------------------------------------------


def test_live_sc_opinion_detection_and_per_work_annex_labels():
    # Blocking #1: live SC opinions have language="en" and NO "opinion" key yet
    live_sc_opinion = {
        "id": "ng-sc-sc-1024-2019-2026-06-05-hon-justice-haruna-simon-tsammani",
        "work": "ng-sc-sc-1024-2019-2026-06-05",
        "type": "judgment",
        "jurisdiction": "ng",
        "language": "en",
        "title": "Lead Case v. Respondent",
        "url": "https://supremecourt.gov.ng/contributor_c8868172.pdf",
    }
    defaults = content.component_defaults(live_sc_opinion)
    assert defaults["component_role"] == "opinion"
    assert defaults["official_copy_url"] == "https://supremecourt.gov.ng/contributor_c8868172.pdf"
    assert defaults["component_title"] == "Opinion — Hon. Justice Haruna Simon Tsammani"

    # Blocking #4: Gazette issue-wide annex-7 on a work with 1 annex renders as "Annex", never "Annex 7"
    assert content.annex_display_label("annex-7", ["annex-7"]) == "Annex"
    assert content.annex_display_label("annex-7", ["annex-7", "annex-9"]) == "Annex 1"
    assert content.annex_display_label("annex-9", ["annex-7", "annex-9"]) == "Annex 2"


def test_reader_listed_preserves_newest_first_when_effective_from_is_none():
    # Blocking #5: texts with effective_from=None must sort newest retrieved_at first, not by random id
    older = TextDetails(
        id="ver_aaa",
        source_id="ng-act-1",
        content_hash="1" * 64,
        verification_status="verified",
        content_verifier="rev",
        content_verified_at=datetime(2026, 11, 1, tzinfo=UTC),
        language="en",
        effective_from=None,
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    newer = TextDetails(
        id="ver_zzz",
        source_id="ng-act-1",
        content_hash="2" * 64,
        verification_status="verified",
        content_verifier="rev",
        content_verified_at=datetime(2026, 12, 1, tzinfo=UTC),
        language="en",
        effective_from=None,
        retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    ordered = public_reader.listed([older, newer])
    assert [row["id"] for row in ordered] == ["ver_zzz", "ver_aaa"]


def test_migration_dry_run_is_strictly_read_only_and_surgical_restore_preserves_status(tmp_path: Path):
    from sqlalchemy import create_engine
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text as sa_text

    # Blocking #3c: dry-run on a DB without component_detail_revision must NOT create the table
    db_url = f"sqlite:///{tmp_path / 'readonly.db'}"
    eng = create_engine(db_url, future=True)
    with eng.begin() as conn:
        conn.execute(sa_text("CREATE TABLE dummy (id INTEGER PRIMARY KEY)"))
    assert "component_detail_revision" not in sa_inspect(eng).get_table_names()
    rep = migrate_components.analyze_migration(eng, [])
    assert rep["overwritten_works_count"] == 0
    assert "component_detail_revision" not in sa_inspect(eng).get_table_names()

    # Blocking #3a & #3b: surgical restoration fixes Full title, Pages, and expressions[].title
    # while preserving later status.legal / status.as_of edits!
    store = Store(connect(f"sqlite:///{tmp_path / 'surgical.db'}"))
    clean_v1 = {
        **_valid_rw_details(title="Law n° 016/2024"),
        "identity.full_title": "Law n° 016/2024 approving the Grant Agreement",
        "publication.pages": "54–58",
        "status.legal": "in_force",
        "status.as_of": "2026-11-20",
    }
    store.save_details(
        "rw-law-016-2024", 0, "rev@example.org", details=clean_v1, absent={}, status="confirmed"
    )
    # Rev 2: Annex overwrites Full title, Pages, and expressions[0].title, AND later reviewer updates status to repealed
    overwritten_v2 = {
        **clean_v1,
        "identity.full_title": "Annex to Law n° 016/2024",
        "publication.pages": "59–97",
        "expressions": [
            {"language": "en", "direction": "ltr", "this_text": "yes", "title": "Annex to Law n° 016/2024"}
        ],
        "status.legal": "repealed",
        "status.as_of": "2026-12-02",
    }
    store.save_details(
        "rw-law-016-2024", 1, "rev@example.org", details=overwritten_v2, absent={}, status="confirmed"
    )

    report = migrate_components.analyze_migration(store.engine, [])
    assert report["overwritten_works_count"] == 1
    assert "identity.full_title" in report["overwritten_works"][0]["overwritten_fields"]
    assert "expressions.en.title" in report["overwritten_works"][0]["overwritten_fields"]

    migrate_components.apply_migration(store, report, actor="owner@example.org")
    restored = store.latest_details("rw-law-016-2024")["details"]
    assert restored["identity.full_title"] == "Law n° 016/2024 approving the Grant Agreement"
    assert restored["publication.pages"] == "54–58"
    assert restored["expressions"][0]["title"] == "Law n° 016/2024"
    # Later status research MUST be preserved!
    assert restored["status.legal"] == "repealed"
    assert restored["status.as_of"] == "2026-12-02"


def test_nicn_opt_in_skip_duplicates_uses_word_counter_without_crashing(monkeypatch):
    """Verify prepare_items(..., skip_duplicates=True) passes Counter objects to same_text()."""
    from collections import Counter

    assert (
        nicn.same_text(Counter(["judgment", "2026", "award"]), Counter(["judgment", "2026", "award"])) is True
    )
    assert (
        nicn.same_text(Counter(["judgment", "2026", "award"]), Counter(["ruling", "2026", "dismissed"]))
        is False
    )

    class _FakeCollection:
        def __init__(self):
            self.written = []

        def done(self, sha):
            return False

        def write(self, doc, reading, prov, sha):
            self.written.append(doc["id"])
            return doc

        def finish(self, sha, entries, reason=None, held=None):
            pass

    items = {
        "nicn:100": {
            "source": nicn.SOURCE,
            "sha256": "1" * 64,
            "listed": {"record_id": 100, "suit_no": "NICN/LA/497/2020", "judgment_date": "2026-01-08"},
        },
        "nicn:10704": {
            "source": nicn.SOURCE,
            "sha256": "2" * 64,
            "listed": {"record_id": 10704, "suit_no": "NICN/LA/497/2020", "judgment_date": "2026-01-08"},
        },
        "nicn:10705": {
            "source": nicn.SOURCE,
            "sha256": "3" * 64,
            "listed": {"record_id": 10705, "suit_no": "NICN/LA/497/2020", "judgment_date": "2026-01-08"},
        },
    }

    def fake_prepare_page(item_id, record, raw, sidecar, doc_id, duplicates):
        text = "In the National Industrial Court 2026 judgment entered for claimant."
        if item_id == "nicn:10705":
            text = "Completely different ruling 2026 dismissing preliminary objection."
        return (
            {"id": doc_id, "type": "judgment"},
            {"pages": [{"page": 1, "text": text}]},
            {"sha256": record["sha256"]},
        ), None

    monkeypatch.setattr(nicn, "prepare_page", fake_prepare_page)
    col = _FakeCollection()
    counts = nicn.prepare_items(
        items,
        ["nicn:100", "nicn:10704", "nicn:10705"],
        lambda rec: (b"html", {}),
        col,
        log=lambda m: None,
        skip_duplicates=True,
    )
    assert counts["prepared"] == 2
    assert counts["skipped_duplicate"] == 1
    assert col.written == ["ng-nicn-la-497-2020-2026-01-08", "ng-nicn-la-497-2020-2026-01-08-r10705"]
