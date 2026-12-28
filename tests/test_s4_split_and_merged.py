"""S4, split or merged provisions: the earlier or later passage is offered beside explicit choices, each a
passage a reviewer joined to the one asked, and never the first of them."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from test_dated_reading import CUT
from test_dated_reading import editions as editions  # noqa: F401
from test_v1_text import UNITS, publish_act

from api.dated_reading import ONE_SIDE, QUESTIONS, Pin, Review

# A made-up Act whose section 3 becomes sections 3 and 4, and whose sections 5 and 6 become section 7.
ACT = "ng-divided-act"
URL = f"/sources/{ACT}"
FIRST = ["3. A permit lasts one year and costs ten naira.", "5. The Board keeps a register.",
         "6. The register is public."]  # fmt: skip
LATER = [
    "3. A permit lasts one year.",
    "4. A permit costs ten naira.",
    "7. The Board keeps a public register.",
]


@pytest.fixture
def provisions(store, editions):  # noqa: F811
    client, reviews = editions
    pins = {}
    for name, lines, published in (("old", FIRST, date(2025, 1, 1)), ("new", LATER, date(2025, 10, 1))):
        _, version, nodes = publish_act(
            store, [*UNITS[:2], *({"kind": "paragraph", "text": line} for line in lines)],
            record=name == "old", language="en", work=ACT, title="Permits Act", effective_from=published,
        )  # fmt: skip
        raw = version.canonical_text.encode()
        for line in lines:
            node = nodes["sec_" + line.split(".")[0]]
            span = hashlib.sha256(raw[node.start_byte : node.end_byte]).hexdigest()
            pins[name + node.locator[4:]] = Pin(
                ACT, "en", version.id, version.content_hash, node.id, node.locator, span, published
            )
    corpus = store.load()
    for version in corpus.versions:
        version.content_verified_at = datetime(2025, 11, 1, tzinfo=UTC)
    right = next(r for r in corpus.rights if r.source_id == ACT)
    right.reviewed_at = datetime(2025, 11, 1, tzinfo=UTC)
    mine = [v for v in corpus.versions if v.source_id == ACT]
    right.approved_content_hashes = [v.content_hash for v in mine]
    right.approved_versions = sorted(v.id for v in mine)
    store.save(corpus)
    return client, pins, reviews[4].requires


def original(pin, component, until=None):
    return Review("made up", pin.published, until, CUT, "original", "reviewed", pin, component=component)


def later(pin, previous, component, requires):
    return Review("made up", pin.published, None, CUT, "consolidation", "reviewed", pin, None, requires,
                  previous=previous, component=component)  # fmt: skip


def compare(c, anchor, first="2025-06-30", second="2025-11-01"):
    return c.get(
        URL + "/comparison", params={"language": "en", "from": first, "to": second, "anchor": anchor}
    )


def divided(provisions):
    _, pins, needs = provisions
    old = pins["old3"]
    # Each later provision has its own reviews from the first day, as the workbench records them.
    return [r for part, name in (("a", "new3"), ("b", "new4"))
            for r in (original(old, part, pins[name].published), later(pins[name], old, part, needs))]  # fmt: skip


def joined(provisions):
    _, pins, needs = provisions
    new = pins["new7"]
    return [r for part, name in (("c", "old5"), ("d", "old6"))
            for r in (original(pins[name], part, new.published), later(new, pins[name], part, needs))]  # fmt: skip


def anchors(passages):
    return [p["anchor"] for p in passages]


def test_a_divided_provision_offers_each_of_its_parts_and_chooses_none(provisions):
    client, pins, _ = provisions
    old, new, second = pins["old3"], pins["new3"], pins["new4"]
    reviews = divided(provisions)
    for order in (reviews, reviews[::-1]):  # whichever was recorded first
        body = compare(client(lambda order=order: order), old.anchor).json()
        assert body["sides"][0]["anchor_id"] == old.anchor and body["sides"][1] is None
        assert body["questions"] == [None, QUESTIONS["divided"]] and body["notice"] == ONE_SIDE
        assert body["choices"][0] == [] and not body["verified"]
        assert anchors(body["choices"][1]) == [new.anchor, second.anchor]  # in the order of their places
        assert all(c["version"] == new.version and c["locator"] for c in body["choices"][1])
    # The part a reader then chooses: joined to the earlier provision, and said to be one part of it.
    c = client(lambda: reviews)
    for part, other in ((new, second), (second, new)):
        found = compare(c, part.anchor).json()
        assert (found["verified"], found["relation"]) == (True, "divided")
        assert anchors(found["sides"][1]["dated_context"]["beside"]) == [other.anchor]
    # The old citation itself still opens, as what it was, with both later parts beside it.
    pinned = c.get(
        URL + "/passage", params={"as_of": "2025-11-01", "version": old.version, "anchor": old.anchor}
    )
    context = pinned.json()["dated_context"]
    assert context["anchor"] == old.anchor and context["source_only"]
    assert anchors(context["later"]) == [new.anchor, second.anchor]


def test_a_part_that_may_not_be_shown_is_never_passed_over_in_silence(provisions):
    """With one part held back, the other is not told as the whole of the earlier provision."""
    client, pins, _ = provisions
    old, new, second = pins["old3"], pins["new3"], pins["new4"]
    gone = replace(second, span_hash="0" * 64)  # no longer the words that were reviewed
    held = [replace(r, selected=gone) if r.selected == second else r for r in divided(provisions)]
    c = client(lambda: held)
    found = compare(c, new.anchor).json()
    assert (found["verified"], found["relation"]) == (False, None)
    assert found["sides"][1]["dated_context"]["earlier"] == []
    asked = compare(c, old.anchor)
    assert second.anchor not in asked.text and new.anchor not in asked.text


def test_a_provision_that_joins_two_offers_both_for_the_earlier_day(provisions):
    client, pins, _ = provisions
    new, parts = pins["new7"], [pins["old5"], pins["old6"]]
    c = client(lambda: joined(provisions))
    body = compare(c, new.anchor).json()
    assert body["sides"][0] is None and body["sides"][1]["anchor_id"] == new.anchor
    assert body["questions"] == [QUESTIONS["joined"], None]
    assert anchors(body["choices"][0]) == [p.anchor for p in parts]
    assert anchors(body["sides"][1]["dated_context"]["earlier"]) == [p.anchor for p in parts]
    for part in parts:
        found = compare(c, part.anchor).json()
        assert (found["verified"], found["relation"]) == (True, "joined")


def test_two_reviews_no_mapping_relates_stay_unsettled(provisions):
    client, pins, _ = provisions
    old, second = pins["old3"], pins["new4"]
    apart = [r for r in divided(provisions) if r.selected != second]  # part b has no mapping now
    body = compare(client(lambda: apart), old.anchor)
    assert body.status_code == 404 and body.json()["detail"] == QUESTIONS["overlap"]


def test_a_link_to_one_provision_opens_its_text_where_the_law_has_reviews_of_several(provisions):
    client, pins, _ = provisions
    c = client(lambda: divided(provisions) + joined(provisions))
    asked = {"language": "en", "as_of": "2025-11-01"}
    whole = c.get(URL + "/text", params=asked)
    assert whole.status_code == 404 and whole.json()["detail"] == QUESTIONS["several_provisions"]
    for name in ("new3", "new4", "new7", "old3", "old5"):
        pin = pins[name]
        opened = c.get(URL + "/text", params=asked | {"version": pin.version, "anchor": pin.anchor})
        assert opened.status_code == 200, (name, opened.text)
        assert opened.json()["dated_context"]["anchor"] == pin.anchor
        assert opened.json()["dated_context"]["source_only"] == name.startswith("old")
    # The provision is named only with a day: the ordinary reading takes no other question.
    assert c.get(URL + "/text", params={"language": "en", "anchor": pins["new3"].anchor}).status_code == 400
