"""S4 (M9b, Q04-T5): no all-clear without a standing, scoped, approved statement.

With no rows and no attestation the answer is unknown. A valid statement with an empty inventory permits
only "No recorded changes in the checked scope" with its cutoff. One change it does not list, its
deadline passing, its evidence leaving public view, its withdrawal or a second statement each remove the
all-clear, and no answer names who made the statement or what it rests on.
"""

import json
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
        cover,
        "coverage",
        lambda service, work, language=None, today=None: real(service, work, language, today=today or DAY),
    )

    def read(work=WORK):
        answer = client().get(f"/sources/{work}/legal-changes")
        assert answer.status_code == 200, answer.text
        return answer

    return read


CHECKED = {"state": "complete", "scope": "whole", "language": None, "since": None, "exclusions": [],
           "cutoff": "2026-05-01", "statement": NONE_RECORDED}  # fmt: skip


def told(answer, language="en"):
    return answer["coverage"][language]


def test_no_rows_and_no_statement_is_unknown_and_off_by_default(store, editions, page, monkeypatch):
    assert told(page().json()) == {"state": "unknown"} and page().json()["total"] == 0
    monkeypatch.setattr("api.site.COVERAGE_STATEMENTS", False)
    cover.stage(store.engine, [statement()])
    assert "coverage" not in page().json()  # the flag is off: no statement either way


def test_a_standing_statement_with_an_empty_inventory_permits_only_the_scoped_words(store, page):
    assert cover.stage(store.engine, [statement()]) == {"added": 1, "unchanged": 0}
    answer = page()
    assert told(answer.json()) == CHECKED
    for hidden in ("Test Reviewer", "Test Approver", EVIDENCE, "ng-acts", COV):
        assert hidden not in answer.text
    assert told(page(A).json()) == {"state": "unknown"}  # another record: its own statement or none
    assert cover.stage(store.engine, [statement()]) == {"added": 0, "unchanged": 1}


def test_one_change_the_statement_does_not_list_removes_the_all_clear(store, editions, page):
    cover.stage(store.engine, [statement()])
    recorded(store, editions[1])
    answer = page().json()
    assert answer["total"] == 1 and told(answer) == {"state": "unknown"}
    # A new revision that lists it: checked, and no "none recorded".
    cover.stage(store.engine, [statement(revision=2, inventory=[EVENT])])
    assert told(page().json()) == CHECKED | {"statement": None}
    cover.stage(store.engine, [statement(revision=3, inventory=[EVENT, EVENT.replace("a1", "b2")])])
    assert told(page().json()) == {"state": "unknown"}  # it lists one the catalogue does not hold


@pytest.mark.parametrize("how", ["expired", "not yet", "evidence hidden", "withdrawn", "a second statement"])
def test_a_statement_that_no_longer_stands_gives_unknown_and_names_nothing(store, page, monkeypatch, how):
    cover.stage(store.engine, [statement()])
    assert told(page().json()) == CHECKED
    if how in ("expired", "not yet"):
        day = date(2027, 1, 1) if how == "expired" else date(2026, 4, 30)
        real = cover.coverage.__closure__[0].cell_contents
        monkeypatch.setattr(
            cover,
            "coverage",
            lambda service, work, language=None, today=None: real(service, work, language, today=day),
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
    assert told(answer.json()) == {"state": "unknown"}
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


@pytest.mark.parametrize("language", [None, "fr"])
def test_a_statement_recorded_while_every_field_was_in_its_digest_is_still_the_same_one(
    store, monkeypatch, language
):
    """R06, KR-AP-04: a revision written by the code of 2026-12-27 is staged again unchanged, and an edit of
    it is still refused."""
    held = statement(language=language)
    with monkeypatch.context() as then:
        then.setattr(cover, "content", lambda a: json.loads(a.model_dump_json()))
        assert cover.stage(store.engine, [held])["added"] == 1
    assert cover.stage(store.engine, [held]) == {"added": 0, "unchanged": 1}
    for edit in ({"cutoff": "2026-05-02"}, {"since": "1990-01-01"}):
        with pytest.raises(Refused, match="not edited"):
            cover.stage(store.engine, [statement(language=language, **edit)])


def test_a_known_gap_a_language_and_a_period_go_with_the_statement(store, page):
    """CL-10: complete is only of the scope named, and a known gap is never an all-clear."""
    gap = ("Legal notices before 1990",)
    cover.stage(store.engine, [statement(state="incomplete", exclusions=gap, since="1990-01-01")])
    found = page().json()
    assert told(found) == told(found, "fr") == CHECKED | {
        "state": "incomplete", "since": "1990-01-01", "exclusions": list(gap), "statement": None,
    }  # fmt: skip
    # One language's statement reaches that language's readers only.
    cover.stage(store.engine, [statement(revision=2, language="fr", exclusions=gap)])
    found = page().json()
    assert told(found) == {"state": "unknown"}
    assert told(found, "fr") == CHECKED | {"language": "fr", "exclusions": list(gap)}
    # One for every language beside it: two statements for one reader are a question, not an answer.
    cover.stage(store.engine, [statement(id=COV[:-1] + "2")])
    found = page().json()
    assert told(found) == CHECKED and told(found, "fr") == {"state": "unknown"}


def test_an_incomplete_statement_says_what_is_missing_and_the_period_is_in_order():
    with pytest.raises(ValidationError, match="says what was not checked"):
        statement(state="incomplete")
    with pytest.raises(ValidationError, match="starts on or before"):
        statement(since="2026-05-02")


def test_a_statement_recorded_before_the_later_fields_is_staged_again_unchanged(store, page):
    """C15: the digest of an earlier revision had none of the four fields 0093 added."""
    import hashlib
    import json

    from sqlalchemy import text

    one = statement()
    cover.stage(store.engine, [one])
    later = {"state", "language", "since", "exclusions"}
    body = {k: v for k, v in json.loads(one.model_dump_json()).items() if k not in later}
    with store.engine.begin() as conn:
        held = conn.scalar(text(f"SELECT content_hash FROM {cover._table(conn)}"))
    first = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    plain = json.dumps(body, sort_keys=True)
    assert held in {hashlib.sha256(form.encode()).hexdigest() for form in (first, plain)}
    assert cover.stage(store.engine, [statement()]) == {"added": 0, "unchanged": 1}
    with pytest.raises(Refused, match="not edited"):  # what it says is still never changed in place
        cover.stage(store.engine, [statement(language="en")])


@pytest.mark.parametrize("scoped", [False, True])
def test_the_way_back_is_closed_only_by_what_the_earlier_form_cannot_say(store, page, scoped):
    """KF-DT-04."""
    from alembic import command
    from alembic.config import Config

    cover.stage(store.engine, [statement(**({"language": "en"} if scoped else {}))])
    config = Config("alembic.ini")
    with store.engine.begin() as conn:
        config.attributes["connection"] = conn
        if scoped:
            with pytest.raises(RuntimeError, match="Coverage statements exist"):
                command.downgrade(config, "0092")
        else:
            command.downgrade(config, "0092")
            command.upgrade(config, "0093")
