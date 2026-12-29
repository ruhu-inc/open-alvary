"""Second-review fixes to the two-level Work/Component change: an opinion never makes its work public on its
own (Option A), a reader is told only what a reviewer gave or a document's own pages show, and only a
missing table reads as "no component details"."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from operations import publish
from workbench import content
from workbench.store import Store, connect

WORK = "ng-sc-sc-1024-2019-2026-06-05"
LEAD = {"id": WORK, "type": "judgment", "jurisdiction": "ng", "language": "en"}
OPINION = {
    "id": f"{WORK}-hon-justice-haruna-simon-tsammani",
    "type": "judgment",
    "jurisdiction": "ng",
    "language": "en",
    "work": WORK,
    "title": "1. HON. MINISTER OF FEDERAL CAPITAL TERRITORY v. AMINU DANKAMA ABDULLAHI",
    "url": "https://scnwebsites3.s3.af-south-1.amazonaws.com/judgements/watermarked/contributor_c88.pdf",
}
WHEN = datetime(2026, 12, 1, tzinfo=UTC)
TEXT = SimpleNamespace(
    errors=[], text_sha256="t" * 64, structure_sha256="s" * 64, profile_id="p", rules_id="r"
)


class _Library:
    def __init__(self, docs):
        self.docs = {d["id"]: d for d in docs}

    def documents(self):
        return list(self.docs.values())

    def act(self, act_id):
        return self.docs[act_id]

    def provenance(self, act_id):
        return {"url": self.docs[act_id].get("url", ""), "sha256": "f" * 64, "retrieved_at": WHEN.isoformat()}

    def manifest_for(self, act_id):
        return {}


class _Review:
    """A document's review state as workbench.review.Review.state gives it, for the documents named."""

    def __init__(self, approved: set[str], overrides: dict[str, dict] | None = None, pages=None):
        self.approved, self.overrides, self.pages = approved, overrides or {}, pages or {}

    def state(self, act, text=False):
        given = self.overrides.get(act["id"], {})
        values = {**content.component_defaults(act), **given}
        head = {
            "decision": "approved",
            "author": "approver@example.org",
            "created_at": WHEN,
            "materials": {},
            "text_sha256": TEXT.text_sha256,
            "structure_sha256": TEXT.structure_sha256,
            "serialization_profile": "p",
            "structure_rules": "r",
        }
        return {
            "approved": act["id"] in self.approved,
            "head": head if act["id"] in self.approved else None,
            "approvals": [head] if act["id"] in self.approved else [],
            "view": {"values": {}},
            "component": {"values": values, "overrides": given},
            "final": [{"page": p} for p in self.pages.get(act["id"], [1])],
            "text": TEXT,
        }

    def built(self, act, view):
        return SimpleNamespace(
            expressions=[SimpleNamespace(language="en")],
            identity=SimpleNamespace(family="judgment", type="judgment"),
            absent={},
        )


class _Names:
    def names(self, emails):
        return {}


def test_an_approved_opinion_alone_makes_no_record_public():
    library = _Library([LEAD, OPINION])
    approved, waiting = publish.from_workbench(_Review({OPINION["id"]}), library, _Names(), "ng")
    assert approved == [] and waiting == {WORK}


def test_the_lead_judgments_approval_makes_the_record_public():
    library = _Library([LEAD, OPINION])
    approved, waiting = publish.from_workbench(_Review({WORK, OPINION["id"]}), library, _Names(), "ng")
    assert [item.work for item in approved] == [WORK] and waiting == set()


def test_a_component_tells_readers_only_a_reviewers_title_and_its_own_pages():
    annex = {
        "id": "rw-law-001-2024-annex-1-fr",
        "type": "law",
        "jurisdiction": "rw",
        "language": "fr",
        "work": "rw-law-001-2024",
        "part": "annex-1",
        "title": "Annexe à la loi n° 001/2024 du 17/01/2024 approuvant la ratification de l’Accord…",
        "pages": [8, 87],
    }
    library = _Library([annex])
    review = _Review({annex["id"]}, pages={annex["id"]: [8, 9, 87]})
    texts = publish.texts_from_workbench(review, library, _Names(), "rw")
    [item] = texts.approved
    assert item.component_role == "annex"
    assert item.component_title is None  # the collection's title, cut short, is never published as one
    assert item.component_pages == "8–9, 87"  # not the span "8–87"

    review = _Review(
        {OPINION["id"]},
        overrides={OPINION["id"]: {"component_title": "Opinion of Hon. Justice Haruna Simon Tsammani"}},
    )
    [item] = publish.texts_from_workbench(review, _Library([OPINION]), _Names(), "ng").approved
    assert item.component_title == "Opinion of Hon. Justice Haruna Simon Tsammani"
    assert item.official_copy_url == OPINION["url"]


def test_page_ranges_join_runs_and_list_the_rest():
    assert content.page_ranges([87, 8, 9]) == "8–9, 87"
    assert content.page_ranges([5]) == "5"
    assert content.page_ranges([]) is None


def test_only_a_missing_table_reads_as_no_component_details(tmp_path, monkeypatch):
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    assert store.latest_component_details("rw-law-001-2024-en") is None
    with store.engine.begin() as db:
        db.exec_driver_sql("DROP TABLE component_detail_revision")
    assert store.latest_component_details("rw-law-001-2024-en") is None  # the table is not made yet
    assert store.latest_component_details_all() == {}

    def dropped(*args, **kwargs):
        raise OperationalError("SELECT …", {}, Exception("server closed the connection unexpectedly"))

    monkeypatch.setattr(store.engine, "connect", dropped)
    with pytest.raises(OperationalError):
        store.latest_component_details("rw-law-001-2024-en")
    with pytest.raises(OperationalError):
        store.latest_component_details_all()


def test_a_postgresql_undefined_table_is_missing_and_a_refused_grant_is_not():
    from workbench.store import _missing_table

    def error(sqlstate, message):
        return OperationalError(
            "SELECT …", {}, SimpleNamespace(sqlstate=sqlstate, __str__=lambda self: message)
        )

    assert _missing_table(error("42P01", 'relation "component_detail_revision" does not exist'))
    assert not _missing_table(error("42501", "permission denied for table component_detail_revision"))
    assert not _missing_table(error("08006", "connection failure"))
