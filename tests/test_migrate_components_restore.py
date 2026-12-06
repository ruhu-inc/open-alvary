"""operations.migrate_components restores only what an annex's Details page overwrote, and only while
it still holds the overwritten value: a correction made since is kept, as is all later research."""

from __future__ import annotations

import pytest

from operations import migrate_components as mig
from workbench import content
from workbench.store import Conflict, Store, connect

WORK = "rw-law-016-2024"
MAIN = {"id": f"{WORK}-en", "work": WORK, "jurisdiction": "rw", "language": "en", "type": "law"}
ANNEX = {
    "id": f"{WORK}-annex-7-en",
    "work": WORK,
    "part": "annex-7",
    "jurisdiction": "rw",
    "language": "en",
    "type": "law",
    "title": "Annex to Law n° 016/2024",
    "pages": [59, 97],
}
DOCS = [MAIN, ANNEX]
CLEAN = {
    "identity.title": "Law n° 016/2024",
    "identity.full_title": "Law n° 016/2024 approving the Grant Agreement",
    "identity.number.printed": "N° 016/2024",
    "publication.pages": "54–58",
    "status.legal": "in_force",
    "status.as_of": "2026-11-20",
    "expressions": [{"language": "en", "title": "Law n° 016/2024"}],
}


def _store(tmp_path, *revisions: dict) -> Store:
    store = Store(connect(f"sqlite:///{tmp_path / 'review.db'}"))
    for number, details in enumerate(revisions):
        store.save_details(WORK, number, "rev@example.org", details=details, absent={}, status="confirmed")
    return store


def _report(store: Store) -> dict:
    return mig.analyze_migration(store.engine, DOCS)


def test_a_pages_only_overwrite_is_found_from_the_annexs_pages(tmp_path):
    store = _store(tmp_path, CLEAN, {**CLEAN, "publication.pages": "59-97"})
    [item] = _report(store)["overwritten_works"]
    assert item["restore"] == {"publication.pages": {"now": "59-97", "back_to": "54–58"}}
    mig.apply_migration(store, _report(store), actor="owner@example.org", docs=DOCS)
    assert store.latest_details(WORK)["details"]["publication.pages"] == "54–58"


def test_a_pages_edit_that_is_no_annexs_pages_is_left_alone(tmp_path):
    store = _store(tmp_path, CLEAN, {**CLEAN, "publication.pages": "54–60"})
    assert _report(store)["overwritten_works"] == []


def test_a_field_corrected_since_the_overwrite_is_kept_and_the_rest_restored(tmp_path):
    overwritten = {
        **CLEAN,
        "identity.title": "Annex to Law n° 016/2024",
        "identity.full_title": "Annex to Law n° 016/2024 approving the Grant Agreement",
        "publication.pages": "59–97",
    }
    corrected = {**overwritten, "identity.title": "Law n° 016/2024 (Grant)", "status.legal": "repealed"}
    store = _store(tmp_path, CLEAN, overwritten, corrected)
    [item] = _report(store)["overwritten_works"]
    assert item["corrected_since"] == ["identity.title"]
    assert set(item["restore"]) == {"identity.full_title", "publication.pages"}

    mig.apply_migration(store, _report(store), actor="owner@example.org", docs=DOCS)
    latest = store.latest_details(WORK)
    details = latest["details"]
    assert details["identity.title"] == "Law n° 016/2024 (Grant)"  # the later correction stays
    assert details["identity.full_title"] == CLEAN["identity.full_title"]
    assert details["publication.pages"] == "54–58"
    assert details["status.legal"] == "repealed"  # later research stays
    assert latest["author"] == "owner@example.org"
    assert "identity.full_title" in latest["comment"]


def test_a_work_whose_first_save_was_an_annexs_is_left_for_a_person(tmp_path):
    store = _store(tmp_path, {**CLEAN, "identity.title": "Annex to Law n° 016/2024"})
    [item] = _report(store)["overwritten_works"]
    assert item["restore"] == {} and item["left_for_a_person"] == ["identity.title"]
    assert mig.apply_migration(store, _report(store), actor="owner@example.org")["restored_works"] == []


def test_the_report_names_approvals_a_restore_makes_stale(tmp_path):
    overwritten = {**CLEAN, "identity.title": "Annex to Law n° 016/2024"}
    store = _store(tmp_path, CLEAN, overwritten)
    store.record_approval(
        MAIN["id"],
        0,
        "approver@example.org",
        decision="approved",
        content_sha256="c" * 64,
        details_sha256=content.details_sha256(store.latest_details(WORK)),
        rights_basis="RW-1",
        materials={},
    )
    [item] = _report(store)["overwritten_works"]
    assert item["approvals_made_stale"] == [MAIN["id"]]


def test_a_work_the_owner_left_for_reviewers_is_never_set_back(tmp_path, monkeypatch):
    monkeypatch.setattr(mig, "LEFT_FOR_REVIEWERS", (WORK,))
    overwritten = {**CLEAN, "identity.title": "Annex to Law n° 016/2024", "publication.pages": "59–97"}
    store = _store(tmp_path, CLEAN, overwritten)
    [item] = _report(store)["overwritten_works"]
    assert item["restore"] == {} and item["left_for_reviewers_by_owner"]
    assert item["left_for_a_person"] == ["identity.title", "publication.pages"]
    assert (
        mig.apply_migration(store, _report(store), actor="owner@example.org", docs=DOCS)["restored_works"]
        == []
    )
    assert store.latest_details(WORK)["details"]["identity.title"] == "Annex to Law n° 016/2024"


def test_a_save_made_after_the_report_stops_the_restore(tmp_path):
    store = _store(tmp_path, CLEAN, {**CLEAN, "identity.title": "Annex to Law n° 016/2024"})
    report = _report(store)
    store.save_details(WORK, 2, "rev@example.org", details=CLEAN, absent={}, status="confirmed")
    with pytest.raises(Conflict):
        mig.apply_migration(store, report, actor="owner@example.org")


def test_apply_needs_an_actor_and_the_live_manifests(tmp_path, capsys):
    url = f"sqlite:///{tmp_path / 'review.db'}"
    with pytest.raises(SystemExit):
        mig.main(["--db-url", url, "--apply", "--collections-root", str(tmp_path)])
    with pytest.raises(SystemExit):
        mig.main(["--db-url", url])


def test_pages_a_main_text_shares_with_an_annex_are_no_sign_of_an_overwrite(tmp_path):
    one_page = [{**MAIN, "pages": [22, 22]}, {**ANNEX, "pages": [22, 22]}]
    store = _store(tmp_path, CLEAN, {**CLEAN, "publication.pages": "22"})
    assert mig.analyze_migration(store.engine, one_page)["overwritten_works"] == []


def test_a_later_save_of_another_annexs_title_is_no_correction(tmp_path):
    # rw-law-031-2024 on staging: overwritten by one annex, then by another. Its title still reads as
    # an annex's, so it goes back to the main law's, not into "corrected since".
    first = {
        **CLEAN,
        "identity.title": "Annex to Law n° 016/2024",
        "identity.full_title": "Annex to Law n° 016/2024 approving the Grant Agreement",
        "publication.pages": "59–97",
    }
    second = {
        **first,
        "identity.title": "Annex to Law n° 016/2024 of 26/01/2024 (Grant Agreement)",
        "identity.full_title": "Annex to Law n° 016/2024 of 26/01/2024 approving the Grant Agreement",
        "status.legal": "repealed",
    }
    store = _store(tmp_path, CLEAN, first, second)
    [item] = _report(store)["overwritten_works"]
    assert item["corrected_since"] == []
    assert item["restore"]["identity.title"]["back_to"] == CLEAN["identity.title"]
    assert set(item["restore"]) == {"identity.title", "identity.full_title", "publication.pages"}

    mig.apply_migration(store, _report(store), actor="owner@example.org", docs=DOCS)
    details = store.latest_details(WORK)["details"]
    assert details["identity.title"] == CLEAN["identity.title"]
    assert details["identity.full_title"] == CLEAN["identity.full_title"]
    assert details["publication.pages"] == "54–58"
    assert details["status.legal"] == "repealed"  # later research stays


def test_pages_changed_while_a_title_still_reads_as_an_annexs_are_left_for_a_person(tmp_path):
    overwritten = {**CLEAN, "identity.title": "Annex to Law n° 016/2024", "publication.pages": "59–97"}
    later = {**overwritten, "publication.pages": "60–61"}  # no annex's own pages, but no correction either
    store = _store(tmp_path, CLEAN, overwritten, later)
    [item] = _report(store)["overwritten_works"]
    assert item["corrected_since"] == []
    assert item["left_for_a_person"] == ["publication.pages"]
    assert set(item["restore"]) == {"identity.title"}


def test_the_printed_report_hides_the_database_password(tmp_path, capsys, monkeypatch):
    seen = []
    monkeypatch.setattr(
        mig,
        "create_engine",
        lambda url, **kw: seen.append(url) or Store(connect(f"sqlite:///{tmp_path / 'review.db'}")).engine,
    )
    mig.main(
        ["--db-url", "postgresql://publisher:s3cret@10.0.0.5/review", "--collections-root", str(tmp_path)]
    )
    out = capsys.readouterr().out
    assert "s3cret" not in out
    assert "publisher:***@10.0.0.5/review" in out
    assert seen == ["postgresql://publisher:s3cret@10.0.0.5/review"]


def test_a_title_naming_the_annex_in_brackets_reads_as_an_annexs():
    assert content.is_annex_title("Air Services Agreement Rwanda - Maldives (Annex to Law n° 019/2024)")
    assert content.is_annex_title("Accord (Annexe à la loi n° 019/2024)")
    assert content.is_annex_title("Annex to Law n° 019/2024")
    assert not content.is_annex_title("Law n° 012/2020 amending Annex I to Law n° 5/2019")
    assert not content.is_annex_title(None)


def test_a_first_save_with_an_annexs_pages_and_bracketed_title_is_left_for_a_person(tmp_path):
    store = _store(
        tmp_path,
        {
            **CLEAN,
            "identity.title": "Grant Agreement (Annex to Law n° 016/2024)",
            "publication.pages": "59–97",
        },
    )
    [item] = _report(store)["overwritten_works"]
    assert item["restore"] == {}
    assert set(item["left_for_a_person"]) == {"identity.title", "publication.pages"}
