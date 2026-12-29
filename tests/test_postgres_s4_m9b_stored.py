"""S4 (M9b, Q04.4 "Persistent decision", Q04-T7): dated reviews as stored, approved revisions.

The six AT11 cells are answered from rows, after a restart and with the input reversed, and agree with
the key prepared apart from them (the reviews the fixture holds in memory). A revision is not edited, the
approver is not the reviewer, activation checks every dependency again and refuses two answers for one
provision, language and day.
"""

from datetime import date

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_dated_reading import FRENCH, OCTOBER, ORIGINAL, URL, A
from test_dated_reading import editions as editions  # noqa: F401
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_activation import connection_url
from test_s4_split_and_merged import compare, divided, joined
from test_s4_split_and_merged import provisions as provisions  # noqa: F401

from api.dated_reading import INCOMPLETE, OVERDUE
from api.store import Store, engine_for
from changes.record import namespace
from operations import dated_reviews
from operations.dated_reviews import DatedReviewFile, Refused, activate, record_of, stage, stored

pytestmark = pytest.mark.postgres
CELLS = [(d, lang) for d in ("06-30", "08-01", "11-01") for lang in ("en", "fr")]
PEOPLE = {
    "reviewed_by": "Test Reviewer", "reviewer_role": "legal editor", "approved_by": "Test Approver",
    "approver_role": "owner", "reviewed_at": "2025-11-02T09:00:00+00:00",
    "approved_at": "2025-11-02T10:00:00+00:00", "authority": "authoritative", "programme": "ng-acts",
    "review_due": "2099-01-01",
}  # fmt: skip


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def rid(n: int) -> str:
    return f"dtr_00000000-0000-4000-8000-{n:012d}"


def entries(reviews, **values):
    """The fixture's reviews as file entries, with the mapping the consolidation rests on."""
    out, mappings = [], []
    for n, review in enumerate(reviews, 1):
        component = "permit-term" if review.selected.work == reviews[0].selected.work else "amendment-s1"
        entry = record_of(review, id=rid(n), revision=1, component=component, **PEOPLE) | values
        if review.previous:
            entry["mapping_revision"] = 1
            mappings.append({
                "work": review.selected.work, "component": component, "language": review.selected.language,
                "revision": 1, "from_pin": entry["previous"], "to_pin": entry["selected"],
                "reviewed_by": "Test Reviewer", "approved_by": "Test Approver",
            })  # fmt: skip
        if review.kind == "translation":
            entry["authority"] = "translation"
        out.append(entry)
    return {"mappings": mappings, "reviews": out}


def put(store, body, ids=None):
    report = stage(store.engine, DatedReviewFile.model_validate(body))
    return report, activate(store.engine, ids or [r["id"] for r in body["reviews"]], by="Test Approver")


def answers(c):
    out = {}
    for day, language in CELLS:
        whole = c.get(URL + "/text", params={"as_of": "2025-" + day, "language": language})
        assert whole.status_code == 200, whole.text
        context = whole.json()["dated_context"]
        part = c.get(URL + "/passage", params={"as_of": "2025-" + day, "version": context["version"],
                                               "anchor": context["anchor"]})  # fmt: skip
        assert part.status_code == 200, part.text
        out[day, language] = (whole.json(), part.json())
    return out


def rows(store, name="dated_review"):
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", name)
        return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table} ORDER BY 1, 2")).mappings()]


def test_the_six_cells_from_stored_approvals_agree_with_the_key_after_restart_and_in_reverse(
    store, editions, pg_engine
):
    client, reviews = editions
    key = answers(client())  # prepared apart: the fixture's own reviews, never stored
    assert (
        ORIGINAL in key["06-30", "en"][0]["canonical_text"]
        and OCTOBER in key["11-01", "en"][0]["canonical_text"]
    )
    assert FRENCH in key["11-01", "fr"][0]["canonical_text"]
    body = entries(reviews)
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 404
    staged = stage(store.engine, DatedReviewFile.model_validate(body))
    assert staged == {"mappings_added": 1, "reviews_added": 7, "unchanged": 0}
    # Staged is not in use: nothing is answered from a row until it is activated.
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 404
    ids = [r["id"] for r in body["reviews"]]
    assert activate(store.engine, list(reversed(ids)), by="Test Approver")["activated"] == 7
    assert answers(client(stored(store.engine))) == key
    # A restart: another process, another pool, nothing held in memory.
    again = engine_for(connection_url(pg_engine))
    try:
        assert answers(client(stored(again))) == key
        assert stage(again, DatedReviewFile.model_validate(body))["unchanged"] == 8
        assert activate(again, ids, by="Test Approver") == {"activated": 0, "deactivated": 0, "unchanged": 7}
    finally:
        again.dispose()
    # Staged in the reverse order into an empty catalogue, the same answers (the mapping first, as it must be).
    with store.engine.begin() as conn:
        ns = namespace(conn)
        for name in reversed(dated_reviews.TABLES):
            conn.execute(text(f"DELETE FROM {ns.qualified(conn, 'corpus', name)}"))
    body["reviews"].reverse()
    put(store, body)
    assert answers(client(stored(store.engine))) == key


def test_a_revision_is_written_once_by_two_accounts(store, editions):
    _, reviews = editions
    body = entries(reviews)
    for same in ("Test Reviewer", " test reviewer "):
        with pytest.raises(ValidationError, match="not the account that reviewed"):
            DatedReviewFile.model_validate(entries(reviews, approved_by=same))
    with pytest.raises(ValidationError, match="not the account that reviewed"):
        DatedReviewFile.model_validate(
            body | {"mappings": [body["mappings"][0] | {"approved_by": "Test Reviewer"}]}
        )
    put(store, body)
    edited = body["reviews"][0] | {"reference": "another reading"}
    with pytest.raises(Refused, match="not edited"):
        stage(store.engine, DatedReviewFile.model_validate({"reviews": [edited]}))
    with pytest.raises(Refused, match="next revision is 2"):
        stage(store.engine, DatedReviewFile.model_validate({"reviews": [edited | {"revision": 3}]}))
    moved = body["mappings"][0] | {"to_pin": body["mappings"][0]["to_pin"] | {"span_hash": "3" * 64}}
    with pytest.raises(Refused, match="not edited"):
        stage(store.engine, DatedReviewFile.model_validate({"mappings": [moved]}))
    # The consolidation rests on the reviewed mapping, at the revision it names.
    later = next(r for r in body["reviews"] if r["reference"] == "later")
    for wrong in ({"mapping_revision": 2}, {"previous": later["previous"] | {"span_hash": "4" * 64}}):
        with pytest.raises(Refused, match="no mapping revision"):
            stage(
                store.engine, DatedReviewFile.model_validate({"reviews": [later | wrong | {"revision": 2}]})
            )
    with pytest.raises(ValidationError, match="mapping revision"):
        DatedReviewFile.model_validate({"reviews": [later | {"mapping_revision": None}]})
    assert len(rows(store)) == 7 and len(rows(store, "component_mapping")) == 1
    # The database holds the same line: the account that approves is another.
    with pytest.raises(Exception, match="check"), store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "corpus", "dated_review")
        conn.execute(text(f"UPDATE {table} SET approved_by = reviewed_by"))


def test_a_late_correction_with_an_earlier_effect_day_keeps_what_was_recorded(store, editions):
    client, reviews = editions
    body = entries(reviews)
    put(store, body)
    c = client(stored(store.engine))
    before = c.get(URL + "/text?as_of=2025-06-15&language=en").json()
    assert before["dated_context"]["warnings"] == [] and not before["dated_context"]["source_only"]
    # Recorded later: the change took effect on 1 June, not 1 July.
    first, changed = (next(r for r in body["reviews"] if r["reference"] == name and r["selected"]["language"] == "en")
                      for name in ("first", "changed"))  # fmt: skip
    first2 = first | {"revision": 2, "ends_on": "2025-06-01"}
    changed2 = changed | {"revision": 2, "starts_on": "2025-06-01",
                          "absent_change": changed["absent_change"] | {"effective": "2025-06-01"}}  # fmt: skip
    stage(store.engine, DatedReviewFile.model_validate({"reviews": [first2, changed2]}))
    assert c.get(URL + "/text?as_of=2025-06-15&language=en").json() == before  # staged is not in use
    # One of the two alone would leave two answers for 15 June: refused, and nothing changes.
    with pytest.raises(Refused, match="would both answer permit-term in en on 2025-06-01"):
        activate(store.engine, [changed["id"]], by="Test Approver")
    assert c.get(URL + "/text?as_of=2025-06-15&language=en").json() == before
    assert activate(store.engine, [changed["id"], first["id"]], by="Test Approver")["activated"] == 2
    after = c.get(URL + "/text?as_of=2025-06-15&language=en").json()
    assert ORIGINAL in after["canonical_text"] and after["dated_context"]["source_only"]
    assert (
        "took effect on 2025-06-01 and is absent from this edition" in after["dated_context"]["warnings"][1]
    )
    assert c.get(URL + "/text?as_of=2025-05-31&language=en").json()["dated_context"]["warnings"] == []
    # What the catalogue held before is still there, as recorded.
    kept = [r for r in rows(store) if r["review_id"] == first["id"]]
    assert [(r["revision"], r["ends_on"]) for r in kept] == [(1, date(2025, 7, 1)), (2, date(2025, 6, 1))]
    assert {r["review_id"]: r["revision"] for r in rows(store, "dated_review_active")}[first["id"]] == 2


def test_activation_checks_every_dependency_again_and_names_none(store, editions):
    client, reviews = editions
    body = entries(reviews)
    stage(store.engine, DatedReviewFile.model_validate(body))
    corpus = store.load()
    rights = next(r for r in corpus.rights if r.source_id == A)
    rights.approved_content_hashes, rights.approved_versions = [], []
    store.save(corpus)
    resting = [r["id"] for r in body["reviews"] if any(p["work"] == A for p in r["requires"])]
    assert len(resting) == 5
    for one in resting:
        with pytest.raises(Refused) as refused:
            activate(store.engine, [one], by="Test Approver")
        assert A not in str(refused.value) and "not available as reviewed" in str(refused.value)
    with pytest.raises(Refused):  # all, or none
        activate(store.engine, [r["id"] for r in body["reviews"]], by="Test Approver")
    assert rows(store, "dated_review_active") == []
    free = [r["id"] for r in body["reviews"] if r["id"] not in resting]
    assert activate(store.engine, free, by="Test Approver")["activated"] == 2
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-06-30&language=en").status_code == 200
    assert client(stored(store.engine)).get(URL + "/text?as_of=2025-08-01&language=en").status_code == 404
    with pytest.raises(Refused, match="not recorded"):
        activate(store.engine, [rid(99)], by="Test Approver")
    with pytest.raises(Refused, match="Name who"):
        activate(store.engine, free, by=" ")


def test_a_withdrawn_or_superseded_review_goes_out_of_use_and_an_overdue_one_says_so(store, editions):
    client, reviews = editions
    body = entries(reviews)
    put(store, body)
    c = client(stored(store.engine))
    first = next(
        r for r in body["reviews"] if r["reference"] == "first" and r["selected"]["language"] == "en"
    )
    link = URL + "/text?as_of=2025-06-30&language=en"
    # Another review takes its place: the old one leaves use in the same step.
    other = first | {"id": rid(50), "supersedes": first["id"], "reference": "first, read again"}
    with pytest.raises(Refused, match="not recorded"):
        stage(store.engine, DatedReviewFile.model_validate({"reviews": [other | {"supersedes": rid(77)}]}))
    report = put(store, {"reviews": [other]})[1]
    assert report == {"activated": 1, "deactivated": 1, "unchanged": 0} and c.get(link).status_code == 200
    assert first["id"] not in {r["review_id"] for r in rows(store, "dated_review_active")}
    # Withdrawn: a new revision says so, and activation takes it out of use.
    gone = other | {"revision": 2, "review_state": "withdrawn"}
    assert put(store, {"reviews": [gone]})[1]["deactivated"] == 1
    assert c.get(link).status_code == 404 and len(rows(store)) == 9
    # Past its deadline a review is not activated; one in use is told as overdue.
    with pytest.raises(Refused, match="overdue"):
        activate(store.engine, [body["reviews"][1]["id"]], by="Test Approver", today=date(2099, 1, 2))
    late = client(stored(store.engine, today=date(2099, 1, 2)))
    november = late.get(URL + "/text?as_of=2025-11-01&language=en").json()
    assert ORIGINAL in november["canonical_text"] and OCTOBER not in november["canonical_text"]
    assert november["dated_context"]["warnings"] == [INCOMPLETE, OVERDUE]
    on_time = client(stored(store.engine, today=date(2099, 1, 1)))
    assert on_time.get(URL + "/text?as_of=2025-11-01&language=en").json()["dated_context"]["warnings"] == []


def test_a_review_that_starts_before_its_text_is_recorded_no_more_and_used_no_more(
    store, editions, monkeypatch
):
    """R19, KR-AP-02: one recorded before the rule neither fails the file it is in nor goes into use."""
    _, reviews = editions
    body = entries(reviews)
    early = body["reviews"][0] | {"starts_on": "2024-12-01"}
    first = {"reviews": [early]}
    with pytest.raises(Refused, match="before a text it rests on was published"):
        stage(store.engine, DatedReviewFile.model_validate(first))
    with monkeypatch.context() as then:
        then.setattr(dated_reviews, "too_early", lambda review: None)
        stage(store.engine, DatedReviewFile.model_validate(first))
    whole = {"mappings": body["mappings"], "reviews": [early, *body["reviews"][1:]]}
    assert stage(store.engine, DatedReviewFile.model_validate(whole))["unchanged"] == 1
    with pytest.raises(Refused, match="before a text it rests on was published"):
        activate(store.engine, [early["id"]], by="Test Approver")
    put(store, {"reviews": [body["reviews"][0] | {"revision": 2}]})  # put right by its next revision
    # And one recorded before the rule can still be withdrawn.
    gone = early | {"revision": 3, "review_state": "withdrawn"}
    assert put(store, {"reviews": [gone]})[1]["deactivated"] == 1


def test_two_reviews_never_replace_each_other(store, editions):
    """KR-RS-06: the circle came through a later revision."""
    _, reviews = editions
    one, two = entries(reviews)["reviews"][:2]
    stage(store.engine, DatedReviewFile.model_validate({"reviews": [one, two | {"supersedes": one["id"]}]}))
    with pytest.raises(Refused, match="already replaces it"):
        stage(
            store.engine,
            DatedReviewFile.model_validate({"reviews": [one | {"revision": 2, "supersedes": two["id"]}]}),
        )


def test_an_end_recorded_as_not_known_draws_no_conclusion(store, editions):
    client, reviews = editions
    body = entries(reviews)
    for r in body["reviews"]:
        if r["reference"] == "later":
            r["end_state"] = "unknown"
    put(store, body)
    november = client(stored(store.engine)).get(URL + "/text?as_of=2025-11-01&language=en").json()
    assert ORIGINAL in november["canonical_text"] and november["dated_context"]["warnings"] == [INCOMPLETE]
    with pytest.raises(ValidationError, match="only when, the end is known"):
        DatedReviewFile.model_validate({"reviews": [body["reviews"][0] | {"end_state": "open"}]})


def change_rows(store, *changes):
    """Reviewed changes to section 3 as rows, each with its answer for the October consolidation."""
    from datetime import UTC, datetime

    from test_v1_text import WORK

    from operations import legal_changes

    heads, answers = {}, {}
    for n, (values, october, answer) in enumerate(changes, 1):
        event = f"evt_00000000-0000-4000-8000-{n:012d}"
        answers[event] = {october: answer}
        heads[event] = {
            "revision": 1, "status": "reviewed", "author": "a@example.org",
            "created_at": datetime(2025, 11, 1, tzinfo=UTC),
            "event": {
                "type": "amended", "affected_work": WORK, "asserting_work": A, "scope": "explicit_nodes",
                "locators": ["sec_8"], "date_from": "2025-07-01", "precision": "day",
                "evidence": {"url": "https://www.nass.gov.ng/a.pdf", "locator": None, "quote": None},
                "change": {"effect": "words_amended", "asserting_citation": "Permit (Amendment) Act 2025",
                           "asserting_provision": f"s. {n}"},
            } | values,
        }  # fmt: skip
    report = legal_changes.publish(store.engine, heads, {}, {}, set(), answers=answers)
    assert not report["quarantined"] and report["changes"]["added"] == len(changes), report


REPEAL = {"type": "repealed", "change": {"effect": "repealed", "asserting_provision": "s. 9",
                                         "asserting_citation": "Permit (Amendment) Act 2025"}}  # fmt: skip


@pytest.mark.parametrize("case", ["omitted schedule", "uncertain commencement", "equal-day conflict"])
def test_the_named_cases_keep_the_words_and_draw_no_dated_conclusion(store, editions, case):
    """Q04-T7: an amendment whose schedule the consolidation left out, one with no certain first day, and
    two operations on one provision on one day. The edition's own words are still shown, exactly, as a
    source only; nothing is composed, and which of two operations prevails is not guessed."""
    client, reviews = editions
    put(store, entries(reviews))
    october = next(r for r in reviews if r.reference == "later").selected.version
    link = URL + "/text?as_of=2025-11-01&language=en"
    c = client(stored(store.engine))
    before = c.get(link).json()
    assert before["dated_context"]["warnings"] == []
    change_rows(store, *{
        "omitted schedule": [({"scope": "whole", "locators": []}, october, "partly")],
        "uncertain commencement": [({"date_from": None, "precision": "unknown",
                                     "conditions": "on a day the Minister appoints"}, october, "no")],
        "equal-day conflict": [({}, october, "no"), (REPEAL, october, "no")],
    }[case])  # fmt: skip
    after = c.get(link).json()
    assert after["canonical_text"] == before["canonical_text"] and OCTOBER in after["canonical_text"]
    context = after["dated_context"]
    assert context["source_only"] and context["warnings"] == [INCOMPLETE]
    assert context["earlier"] == []
    # Before the change could reach it, the earlier wording is answered as it was.
    assert c.get(URL + "/text?as_of=2025-06-30&language=en").json()["dated_context"]["warnings"] == []


def test_a_divided_and_a_joined_provision_answer_from_rows_as_they_do_from_the_reviews(store, provisions):  # noqa: F811
    """One mapping for each part, each under its own name: the rows keep them all, in any order."""
    client, pins, _ = provisions
    reviews = divided(provisions) + joined(provisions)
    out, mappings = [], []
    for n, review in enumerate(reviews, 1):
        entry = record_of(review, id=rid(n), revision=1, component=review.component, **PEOPLE)
        if review.previous:
            entry["mapping_revision"] = 1
            mappings.append({
                "work": review.selected.work, "component": review.component, "language": "en", "revision": 1,
                "from_pin": entry["previous"], "to_pin": entry["selected"],
                "reviewed_by": "Test Reviewer", "approved_by": "Test Approver",
            })  # fmt: skip
        out.append(entry)
    put(store, {"mappings": mappings, "reviews": out[::-1]})
    held, key = client(stored(store.engine)), client(lambda: reviews)
    for name, pin in pins.items():
        found = compare(held, pin.anchor)
        assert found.status_code == 200 and found.json() == compare(key, pin.anchor).json(), name
