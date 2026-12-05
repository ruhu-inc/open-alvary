"""Reader reports without a database (api.reports): what a report may hold, the record page's anchors, the
words checked against the text, and the ticket."""

import pytest
from test_traffic import counter, from_page, held

from api.reports import Refused, Reports, checked, in_text, page_anchor

TEXT = {
    "text": {"id": "ver-1", "language": "en"},
    "canonical_text": "Article 12: Registration\n\nThe Registrar shall decide within thirty (3O) days.",
    "nodes": [
        {"id": "nod-1", "locator": "art_12", "kind": "article"},
        {"id": "nod-2", "locator": "chap_2__art_3", "kind": "article"},
        {"kind": "paragraph", "depth": 1},
    ],
}


@pytest.mark.parametrize(
    "sent",
    [
        {"scope": "record", "reason": "words_wrong"},
        {"scope": "quote", "reason": "text_missing", "text_id": "ver-1", "quote": "x"},
        {"scope": "quote", "reason": "words_wrong", "text_id": "ver-1"},
        {"scope": "quote", "reason": "words_wrong", "quote": "thirty"},
        {"scope": "record", "reason": "text_missing", "quote": "thirty"},
        {"scope": "part", "reason": "layout_broken", "text_id": "ver-1", "quote": "thirty"},
        {"scope": "record", "reason": "text_missing", "changed_by": "rw-law-2"},
        {"scope": "record", "reason": "text_missing", "note": "anything typed"},
        {"scope": "record", "reason": "text_missing", "anchor": "<script>"},
        {"scope": "quote", "reason": "words_wrong", "text_id": "ver-1", "quote": "x" * 301},
        {"scope": "record", "reason": "text_missing", "text_id": 5},
        ["record"],
    ],
)
def test_a_report_holds_only_what_the_page_sends(sent):
    with pytest.raises(Refused):
        checked(sent)


def test_a_reports_words_are_kept_as_one_line():
    report = checked(
        {
            "scope": "quote",
            "reason": "words_wrong",
            "text_id": "ver-1",
            "quote": " thirty\n (3O)\tdays ",
            "ticket": "t",
        }
    )
    assert report["quote"] == "thirty (3O) days" and report["anchor"] is None


def test_anchors_are_the_record_pages_own():
    assert page_anchor({"locator": "art_12"}) == "article-12"
    assert page_anchor({"locator": "chap_2__art_3"}) == "chapter-2-article-3"
    assert page_anchor({"kind": "contents"}) == "contents"


@pytest.mark.parametrize(
    ("anchor", "quote", "taken"),
    [
        ("article-12", "THIRTY (3O)  days", True),
        ("article-12-2", None, True),  # a second article 12 on the page
        ("chapter-2-article-3", None, True),
        (None, "My landlord owes me money", False),
        ("article-99", None, False),
        ("nod-1", None, False),  # a node's ID is not the page's anchor
    ],
)
def test_words_and_anchors_must_be_in_the_text_the_reader_had(anchor, quote, taken):
    report = {"text_id": "ver-1", "anchor": anchor, "quote": quote}
    assert in_text(report, TEXT) is taken
    assert in_text({**report, "text_id": "ver-2"}, TEXT) is False


def test_a_ticket_is_good_for_its_record_for_two_hours():
    reports = Reports.__new__(Reports)
    reports._key = b"k" * 32
    ticket = reports.ticket("rw-law-1", now=1_000_000)
    assert reports.ticket_good(ticket, "rw-law-1", now=1_000_000 + 7_000)
    assert not reports.ticket_good(ticket, "rw-law-1", now=1_000_000 + 7_300)
    assert not reports.ticket_good(ticket, "rw-law-2", now=1_000_000)
    assert not reports.ticket_good(ticket.replace(".", ".x", 1), "rw-law-1", now=1_000_000)
    assert not reports.ticket_good(None, "rw-law-1", now=1_000_000)


def test_citations_and_reports_are_counted_without_what_they_said():
    traffic = counter()
    traffic._maybe_write = lambda: None
    traffic.cited(from_page(), "rw")
    traffic.cited({**from_page(), "headers": []}, "rw")  # not from the page: on the bots line
    traffic.reported("taken_first", "words_wrong")
    traffic.reported("repeat")
    counts = held(traffic)
    assert counts[("citations", "copied")] == 1 and counts[("citations.jurisdiction", "rw")] == 1
    assert counts[("reports", "taken")] == 1 and counts[("reports", "networks")] == 1
    assert counts[("reports", "repeat")] == 1 and counts[("reports.reason", "words_wrong")] == 1
    assert counts[("bots", "other")] == 1
