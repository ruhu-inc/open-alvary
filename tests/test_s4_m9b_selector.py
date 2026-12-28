"""S4 (M9b): the dated selector with reviews of more than one provision, an overdue review and an end
that is not known. The public date control stays off; these run with it turned on in the test."""

from dataclasses import replace

from test_dated_reading import FRENCH, OCTOBER, ORIGINAL, URL
from test_dated_reading import editions as editions  # noqa: F401

from api.dated_reading import INCOMPLETE, OVERDUE, QUESTIONS


def cell(c, day, language="en"):
    return c.get(URL + "/text", params={"as_of": "2025-" + day, "language": language})


def passage(c, day, pin):
    return c.get(
        URL + "/passage", params={"as_of": "2025-" + day, "version": pin.version, "anchor": pin.anchor}
    )


def asked(answer):
    """The unresolved question an answer names, in the words a reader is given."""
    body = answer.json()
    assert answer.status_code == 404 and body["code"] == "unavailable", answer.text
    if question := body.get("reason_code"):
        assert body["detail"] == QUESTIONS[question]
    else:
        assert body["detail"] == "Source not available"
    return question


def test_a_day_with_no_answer_names_the_open_question_and_never_hidden_evidence(store, editions):
    """D4-4: overlap, a gap and a day to come are told apart; a missing source is only unavailable."""
    client, reviews = editions
    c = client()
    assert asked(cell(c, "11-03")) == "future_day"  # the catalogue's day is 2 November
    assert (
        asked(cell(client(lambda: [r for r in reviews if r.reference != "changed"]), "08-01")) == "no_review"
    )
    assert asked(cell(c, "11-01", "sw")) == "no_review"
    both = [*reviews, replace(reviews[0], reference="a second reading")]
    assert asked(cell(client(lambda: both), "06-30")) == "overlap"
    # The record leaves public view: nothing says it had reviews, or how many.
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == reviews[0].selected.work).metadata_public = False
    store.save(corpus)
    for provider in (lambda: both, lambda: [], lambda: reviews):
        assert asked(cell(client(provider), "06-30")) is None


def test_a_work_with_reviews_of_two_provisions_answers_for_the_one_asked(editions):
    client, reviews = editions
    mine = [replace(r, component="permit-term") if r.selected.work == reviews[0].selected.work else r
            for r in reviews]  # fmt: skip
    other = replace(reviews[0].selected, anchor="n_another_provision", locator="sec_9", span_hash="2" * 64)
    both = [*mine, replace(reviews[0], component="fees", selected=other, until=None)]
    c = client(lambda: both)
    pin = reviews[0].selected
    answer = passage(c, "06-30", pin)
    assert answer.status_code == 200 and answer.json()["text"].strip() == ORIGINAL
    assert answer.json()["dated_context"]["anchor"] == pin.anchor
    # The whole text on a day has no single reviewed provision to speak for it: no dated reading.
    assert asked(cell(c, "06-30")) is None  # one of the two rests on a passage that is not held: not told
    # A provision with no review of its own is not answered by its neighbour's.
    assert passage(c, "06-30", replace(pin, anchor=other.anchor)).status_code == 404
    # Two components that both name the passage: not unique, so no answer.
    twice = [*mine, replace(reviews[0], component="fees")]
    assert asked(passage(client(lambda: twice), "06-30", pin)) == "overlap"
    assert asked(cell(client(lambda: twice), "06-30")) == "several_provisions"


def test_an_overdue_review_draws_no_dated_conclusion_and_says_its_check_is_overdue(editions):
    client, reviews = editions
    late = [replace(r, overdue=True) for r in reviews]
    c = client(lambda: late)
    first = cell(c, "06-30").json()  # an original, reviewed: still opens, as a source only
    assert ORIGINAL in first["canonical_text"] and first["dated_context"]["source_only"]
    assert first["dated_context"]["warnings"] == [INCOMPLETE, OVERDUE]
    november = cell(c, "11-01").json()  # the consolidation is not offered: the reviewed original is
    assert ORIGINAL in november["canonical_text"] and OCTOBER not in november["canonical_text"]
    context = november["dated_context"]
    assert context["edition"] == "original" and context["previous_anchor"] is None
    assert context["warnings"] == [INCOMPLETE, OVERDUE] and not context["translation"]
    gap = cell(c, "08-01", "fr").json()["dated_context"]
    assert gap["warnings"] == [INCOMPLETE, OVERDUE] and gap["source_only"]
    # Only the overdue one is affected.
    one = [replace(r, overdue=r.reference == "later") for r in reviews]
    assert cell(client(lambda: one), "06-30").json()["dated_context"]["warnings"] == []
    assert cell(client(lambda: one), "11-01").json()["dated_context"]["warnings"] == [INCOMPLETE, OVERDUE]


def test_an_end_that_is_not_known_is_not_an_open_end(editions):
    client, reviews = editions
    unknown = [replace(r, end_unknown=r.until is None) for r in reviews]
    c = client(lambda: unknown)
    assert cell(c, "06-30").json()["dated_context"]["warnings"] == []  # its end is known
    november = cell(c, "11-01").json()
    assert ORIGINAL in november["canonical_text"] and OCTOBER not in november["canonical_text"]
    assert november["dated_context"]["warnings"] == [INCOMPLETE]
    french = cell(c, "11-01", "fr").json()
    assert FRENCH in french["canonical_text"] and french["dated_context"]["warnings"] == [INCOMPLETE]
    assert not french["dated_context"]["translation"]


def test_file_reviews_preserve_the_named_provision_and_two_accounts_in_sqlite(editions):
    import pytest
    from pydantic import ValidationError
    from test_postgres_s4_m9b_stored import entries

    from operations.dated_reviews import DatedReviewFile

    client, reviews = editions
    file = entries(reviews)
    checked = DatedReviewFile.model_validate(file)
    first = checked.reviews[0].review()
    assert first.component == "permit-term" and first.selected == reviews[0].selected
    read = client(lambda: [first])
    assert passage(read, "06-30", first.selected).status_code == 200
    other = replace(first.selected, anchor="n_unreviewed")
    assert passage(read, "06-30", other).status_code == 404
    file["reviews"][0]["approved_by"] = " TEST REVIEWER "
    with pytest.raises(ValidationError, match="not the account that reviewed"):
        DatedReviewFile.model_validate(file)


def test_both_legal_review_files_refuse_one_account_even_offline(store):
    import pytest
    from pydantic import ValidationError
    from test_postgres_s4_m9a_precedent import proposition
    from test_postgres_s4_m9c_scoped import FOLLOWS_P, finding

    from operations.precedent import PropositionIn
    from operations.treatments import AssertionIn

    assert store.engine.dialect.name == "sqlite"
    for model, entry in [(PropositionIn, proposition()), (AssertionIn, finding(FOLLOWS_P))]:
        model.model_validate(entry)
        with pytest.raises(ValidationError, match="not the account that reviewed"):
            model.model_validate(entry | {"approved_by": "  TEST REVIEWER "})
