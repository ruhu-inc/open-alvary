"""S4 (M9b, Q04-T8): one provision on two days, across a renumbering.

Each side is a reading of its own day. The pair is verified only where a reviewed mapping joins the two
passages (or they are one passage); otherwise two labelled sources and no alignment. A side that has no
reviewed source is absent and then there is no comparison. Nothing is inferred from the numbers.
"""

from dataclasses import replace

from test_dated_reading import FRENCH, OCTOBER, ORIGINAL, URL, A
from test_dated_reading import editions as editions  # noqa: F401

from api.dated_reading import ONE_SIDE, QUESTIONS, UNALIGNED


def pair(c, first, second, language="en"):
    return c.get(
        URL + "/comparison", params={"language": language, "from": "2025-" + first, "to": "2025-" + second}
    )


def test_two_days_across_a_renumbering_are_two_exact_passages_joined_by_the_reviewed_mapping(editions):
    client, reviews = editions
    c = client()
    answer = pair(c, "06-30", "11-01")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    june, november = body["sides"]
    assert (body["verified"], body["relation"], body["notice"]) == (True, "mapped", None)
    assert body["wording_differs"] and body["label_differs"]
    assert june["text"].strip() == ORIGINAL and november["text"].strip() == OCTOBER
    assert (june["locator"], november["locator"]) == ("sec_3", "sec_8")
    assert (june["requested_day"], november["requested_day"]) == ("2025-06-30", "2025-11-01")
    assert (
        june["dated_context"]["edition_day"] == "2025-01-01"
        and november["dated_context"]["edition_day"] == "2025-10-01"
    )
    # Each side is the very answer a reading of that day gives.
    for side, day in ((june, "06-30"), (november, "11-01")):
        alone = c.get(URL + "/passage", params={"as_of": "2025-" + day, "version": side["version_id"],
                                                "anchor": side["anchor_id"]}).json()  # fmt: skip
        assert alone["dated_context"] == side["dated_context"] and alone["text"] == side["text"]
        assert alone["span_hash"] == side["span_hash"]
    # Reversed, the same two sides in the order asked and the same finding.
    back = pair(c, "11-01", "06-30").json()
    assert back["sides"] == [november, june]
    assert {k: v for k, v in back.items() if k != "sides"} == {k: v for k, v in body.items() if k != "sides"}
    # Two days of one edition: one passage, nothing differs.
    same = pair(c, "02-01", "06-30").json()
    assert (same["verified"], same["relation"], same["wording_differs"], same["label_differs"]) == (
        True, "same_passage", False, False,
    )  # fmt: skip


def test_without_a_reviewed_mapping_two_labelled_sources_and_no_alignment(editions):
    client, reviews = editions
    unmapped = [replace(r, previous=None) for r in reviews]
    body = pair(client(lambda: unmapped), "06-30", "11-01").json()
    assert (body["verified"], body["relation"], body["notice"]) == (False, None, UNALIGNED)
    assert "wording_differs" not in body and "label_differs" not in body
    assert [s["text"].strip() for s in body["sides"]] == [ORIGINAL, OCTOBER]
    # A side that is only a source (a proven change with no wording for the day) is never aligned.
    gap = pair(client(), "06-30", "08-01").json()
    assert (gap["verified"], gap["notice"]) == (False, UNALIGNED) and "wording_differs" not in gap
    assert gap["sides"][1]["dated_context"]["source_only"]
    french = pair(client(), "06-30", "11-01", "fr").json()
    assert not french["verified"] and [s["text"].strip() for s in french["sides"]] == [FRENCH, FRENCH]


def test_support_missing_from_one_side_leaves_the_other_alone_and_no_comparison(store, editions):
    client, reviews = editions
    only_first = [r for r in reviews if r.reference == "first"]
    body = pair(client(lambda: only_first), "06-30", "11-01").json()
    assert body["sides"][1] is None and body["sides"][0]["text"].strip() == ORIGINAL
    assert body["questions"] == [None, QUESTIONS["no_review"]]  # which question is open, on that side only
    assert (body["verified"], body["relation"], body["notice"]) == (False, None, ONE_SIDE)
    assert "wording_differs" not in body
    assert pair(client(lambda: []), "06-30", "11-01").status_code == 404
    # The amending law's text is withheld: the later side falls back to the reviewed original, as a
    # source only. No verified pair, and nothing of the hidden law is told.
    corpus = store.load()
    rights = next(r for r in corpus.rights if r.source_id == A)
    rights.approved_content_hashes, rights.approved_versions = [], []
    store.save(corpus)
    answer = pair(client(), "06-30", "11-01")
    hidden = answer.json()
    assert not hidden["verified"] and hidden["sides"][1]["text"].strip() == ORIGINAL
    assert A not in answer.text and "two years" not in answer.text


def test_the_comparison_is_off_with_the_dated_control_and_refuses_loose_input(editions, monkeypatch):
    client, reviews = editions
    c = client()
    for params in ({"language": "en", "from": "2025-06-30"}, {"language": "en", "from": "2025-06-30", "to": "2025-06-30"},
                   {"language": "en", "from": "30 June", "to": "2025-11-01"},
                   {"language": "en", "from": "2025-06-30", "to": "2025-11-01", "pin": "x"}):  # fmt: skip
        assert c.get(URL + "/comparison", params=params).status_code == 400, params
    assert pair(c, "06-30", "11-03").json()["sides"][1] is None  # a day after the review's last day
    # A change between the read and the first byte: nothing is sent.
    stream = iter([reviews, [r for r in reviews if r.reference == "first"]])
    changed = pair(client(lambda: next(stream)), "06-30", "11-01")
    assert changed.status_code == 503 and ORIGINAL not in changed.text and OCTOBER not in changed.text
    monkeypatch.setattr("api.site.DATED_PASSAGES", False)
    assert pair(client(), "06-30", "11-01").status_code == 404


def test_no_machine_surface_offers_a_dated_reading_or_comparison():
    """D4-3: the API and the tools do not carry a dated-wording answer. Their as_of chooses an edition."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "api"
    for name in ("v1.py", "mcp.py", "openapi_docs.py"):
        source = (root / name).read_text()
        for word in ("dated_context", "dated_reading", "dated_reviews", "/comparison"):
            assert word not in source, (name, word)
