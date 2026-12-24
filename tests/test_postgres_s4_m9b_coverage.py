"""S4 (M9b, Q04-T5): no all-clear without a standing, scoped, approved statement.

With no rows and no attestation the answer is unknown. A valid statement with an empty inventory permits
only "No recorded changes in the checked scope" with its cutoff. One change it does not list, its
deadline passing, its evidence leaving public view, its withdrawal or a second statement each remove the
all-clear, and no answer names who made the statement or what it rests on.
"""

from datetime import date

import pytest
from pydantic import ValidationError
from test_dated_reading import A
from test_dated_reading import editions as editions  # noqa: F401
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_s4_m9b_at11 import EVENT, recorded
from test_postgres_s4_m9b_stored import store as store  # noqa: F401
from test_v1_text import WORK

from operations import coverage as cover
from operations.coverage import NONE_RECORDED, AttestationIn
from operations.dated_reviews import Refused

pytestmark = pytest.mark.postgres
EVIDENCE = "ng-renumbering"  # a public record the statement rests on
COV = "cov_00000000-0000-4000-8000-000000000001"
DAY = date(2026, 6, 1)


def statement(**values):
    return AttestationIn.model_validate({
        "id": COV, "revision": 1, "work": WORK, "programme": "ng-acts", "cutoff": "2026-05-01",
        "review_due": "2026-12-31", "inventory": [], "evidence_work": EVIDENCE,
        "reviewed_by": "Test Reviewer", "approved_by": "Test Approver",
        "reviewed_at": "2026-05-01T09:00:00+00:00", "approved_at": "2026-05-01T10:00:00+00:00",
    } | values)  # fmt: skip


@pytest.fixture
def page(store, editions, monkeypatch):
    client, _ = editions
    monkeypatch.setattr("api.site.COVERAGE_STATEMENTS", True)
    real = cover.coverage
    monkeypatch.setattr(
        cover, "coverage", lambda service, work, today=None: real(service, work, today=today or DAY)
    )

    def read(work=WORK):
        answer = client().get(f"/sources/{work}/legal-changes")
        assert answer.status_code == 200, answer.text
        return answer

    return read


CHECKED = {"state": "checked", "scope": "whole", "cutoff": "2026-05-01", "statement": NONE_RECORDED}


def test_no_rows_and_no_statement_is_unknown_and_off_by_default(store, editions, page, monkeypatch):
    assert page().json()["coverage"] == {"state": "unknown"} and page().json()["total"] == 0
    monkeypatch.setattr("api.site.COVERAGE_STATEMENTS", False)
    cover.stage(store.engine, [statement()])
    assert "coverage" not in page().json()  # the flag is off: no statement either way


def test_a_standing_statement_with_an_empty_inventory_permits_only_the_scoped_words(store, page):
    assert cover.stage(store.engine, [statement()]) == {"added": 1, "unchanged": 0}
    answer = page()
    assert answer.json()["coverage"] == CHECKED
    for hidden in ("Test Reviewer", "Test Approver", EVIDENCE, "ng-acts", COV):
        assert hidden not in answer.text
    assert page(A).json()["coverage"] == {"state": "unknown"}  # another record: its own statement or none
    assert cover.stage(store.engine, [statement()]) == {"added": 0, "unchanged": 1}


def test_one_change_the_statement_does_not_list_removes_the_all_clear(store, editions, page):
    cover.stage(store.engine, [statement()])
    recorded(store, editions[1])
    answer = page().json()
    assert answer["total"] == 1 and answer["coverage"] == {"state": "unknown"}
    # A new revision that lists it: checked, and no "none recorded".
    cover.stage(store.engine, [statement(revision=2, inventory=[EVENT])])
    assert page().json()["coverage"] == CHECKED | {"statement": None}
    cover.stage(store.engine, [statement(revision=3, inventory=[EVENT, EVENT.replace("a1", "b2")])])
    assert page().json()["coverage"] == {"state": "unknown"}  # it lists one the catalogue does not hold


@pytest.mark.parametrize("how", ["expired", "not yet", "evidence hidden", "withdrawn", "a second statement"])
def test_a_statement_that_no_longer_stands_gives_unknown_and_names_nothing(store, page, monkeypatch, how):
    cover.stage(store.engine, [statement()])
    assert page().json()["coverage"] == CHECKED
    if how in ("expired", "not yet"):
        day = date(2027, 1, 1) if how == "expired" else date(2026, 4, 30)
        real = cover.coverage.__closure__[0].cell_contents
        monkeypatch.setattr(
            cover, "coverage", lambda service, work, today=None: real(service, work, today=day)
        )
    elif how == "evidence hidden":
        corpus = store.load()
        next(r for r in corpus.rights if r.source_id == EVIDENCE).metadata_public = False
        store.save(corpus)
    elif how == "withdrawn":
        cover.stage(store.engine, [statement(revision=2, review_state="withdrawn")])
    else:
        cover.stage(store.engine, [statement(id=COV[:-1] + "2", cutoff="2026-05-15")])
    answer = page()
    assert answer.json()["coverage"] == {"state": "unknown"}
    assert EVIDENCE not in answer.text and NONE_RECORDED not in answer.text


def test_a_statement_is_written_once_by_two_accounts(store):
    with pytest.raises(ValidationError, match="not the account that reviewed"):
        statement(approved_by="test reviewer ")
    with pytest.raises(ValidationError, match="listed once"):
        statement(inventory=[EVENT, EVENT])
    with pytest.raises(ValidationError):
        statement(scope="part")
    cover.stage(store.engine, [statement()])
    with pytest.raises(Refused, match="not edited"):
        cover.stage(store.engine, [statement(cutoff="2026-05-02")])
    with pytest.raises(Refused, match="next revision is 2"):
        cover.stage(store.engine, [statement(revision=3)])
