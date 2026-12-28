"""AT11. A review can select a printed source. It cannot create a sentence."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from test_v1_text import UNITS, WORK, publish_act

from api.catalogue import LegacyCatalogue
from api.dated_reading import INCOMPLETE, Pin, Review
from api.site import create_site_app

CUT = date(2025, 11, 2)
URL = f"/sources/{WORK}"
A = "ng-permit-amendment"
ORIGINAL = "3. A permit lasts one year."
FRENCH = "3. Un permis dure un an."
OCTOBER = "8. A permit lasts two years."


class Every:
    """Every edition open, as a cohort pinning them all would leave it (test_postgres_s5_m8_cohorts opens
    them one cohort at a time)."""

    def __contains__(self, version):
        return version is not None


@pytest.fixture
def editions(store, tmp_path, monkeypatch):
    def issue(line, month, language="en", work=WORK, record=True):
        published = date(2025, month, 1)
        _, version, nodes = publish_act(
            store,
            [*UNITS[:2], {"kind": "paragraph", "text": line}],
            record=record,
            language=language,
            work=work,
            title=work,
            effective_from=published,
        )
        node = nodes["sec_" + line.split(".")[0]]
        span = version.canonical_text.encode()[node.start_byte : node.end_byte]
        return Pin(
            work,
            language,
            version.id,
            version.content_hash,
            node.id,
            node.locator,
            hashlib.sha256(span).hexdigest(),
            published,
        )

    en = issue(ORIGINAL, 1)
    fr = issue(FRENCH, 1, "fr", record=False)
    oct_text = issue(OCTOBER, 10, record=False)
    a = issue("1. From 1 July replace “one year” with “two years”.", 3, work=A)
    tr = issue("1. Remplacer un an par deux ans.", 9, "fr", A + "-translation")
    b = issue("1. Renumber section 3 as section 8.", 10, work="ng-renumbering")
    corpus = store.load()
    verified = datetime(2025, 11, 1, tzinfo=UTC)
    for version in corpus.versions:
        version.content_verified_at = verified
    for right in corpus.rights:
        right.reviewed_at = verified
        right.approved_content_hashes = [
            v.content_hash for v in corpus.versions if v.source_id == right.source_id
        ]
        # Every edition granted by name too: a hash alone grants no version once a record names its
        # versions (S1 Slice 2, AR21).
        right.approved_versions = sorted(v.id for v in corpus.versions if v.source_id == right.source_id)
    store.save(corpus)
    july = date(2025, 7, 1)
    reviews = []
    for p in (en, fr):
        reviews.extend(
            [
                Review("first", p.published, july, CUT, "original", "reviewed", p),
                Review(
                    "changed",
                    july,
                    b.published,
                    CUT,
                    "original",
                    "no_consolidation",
                    p,
                    p,
                    (a,),
                    tr,
                    absent_change=(a, july),
                ),
            ]
        )
    reviews.extend(
        [
            Review(
                "later",
                b.published,
                None,
                CUT,
                "consolidation",
                "reviewed",
                oct_text,
                en,
                (a, b),
                previous=en,
            ),
            Review(
                "absent",
                b.published,
                None,
                CUT,
                "original",
                "language_gap",
                fr,
                fr,
                (a, b),
                tr,
                absent_change=(a, july),
            ),
            Review("translation", tr.published, None, CUT, "translation", "reviewed", tr, requires=(a,)),
        ]
    )

    def frozen(repo):
        service = LegacyCatalogue(repo)
        service.now = datetime(2025, 11, 2, tzinfo=UTC)
        return service

    monkeypatch.setattr("api.site.LegacyCatalogue", frozen)
    monkeypatch.setattr("api.site.DATED_PASSAGES", True)
    monkeypatch.setattr("api.site.opened", lambda service, capability: Every())

    def client(provider=lambda: reviews):
        return TestClient(create_site_app(store, tmp_path, dated_reviews=provider))

    return client, reviews


@pytest.mark.parametrize(
    "day,language,line,warning",
    [
        ("06-30", "en", ORIGINAL, ""),
        ("06-30", "fr", FRENCH, ""),
        ("08-01", "en", ORIGINAL, "No consolidated wording has been verified for 1 August 2025."),
        ("08-01", "fr", FRENCH, "No consolidated wording has been verified for 1 August 2025."),
        ("11-01", "en", OCTOBER, ""),
        ("11-01", "fr", FRENCH, "No consolidation in this language has been verified for 1 November 2025."),
    ],
)
def test_reviewed_wording_and_passage_agree(editions, day, language, line, warning):
    client, reviews = editions
    c = client()
    day = "2025-" + day
    response = c.get(URL + "/text", params=dict(as_of=day, language=language))
    assert response.status_code == 200, response.text
    body = response.json()
    context = body["dated_context"]
    assert line in body["canonical_text"] and len(body["texts"]) == 1
    assert context["source_only"] == bool(warning)
    assert (
        context["language"] == language
        and context["reviewed_through"] == CUT.isoformat()
        and context["requested_day"] == day
    )
    assert bool(context["translation"]) == (day == "2025-11-01" and language == "fr")
    assert [p["anchor"] for p in context["earlier"]] == (
        [reviews[0].selected.anchor] if line == OCTOBER else []
    )
    pin = c.get(
        URL + "/passage", params=dict(as_of=day, version=context["version"], anchor=context["anchor"])
    ).json()
    assert pin["dated_context"] == context and pin["text"].strip() == line
    assert pin["warnings"] == context["warnings"]
    if warning:
        assert "took effect on 2025-07-01 and is absent from this edition" in pin["warnings"][1]
        assert warning in pin["warnings"][0] and warning in body["notice"]
    if context["translation"]:
        trans = c.get("/sources/" + context["translation"]["work"] + "/text?language=fr&as_of=" + day).json()
        assert trans["dated_context"]["edition_day"] == "2025-09-01"
        assert "Remplacer" in trans["canonical_text"] and OCTOBER not in trans["canonical_text"]


def test_missing_support_does_not_reconstruct_or_reveal(store, editions):
    client, _ = editions
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == A).approved_content_hashes = []
    store.save(corpus)
    for language in ("fr", "en"):
        c = client()
        response = c.get(URL + "/text?as_of=2025-11-01&language=" + language)
        body = response.json()
        assert (
            body["notice"] == INCOMPLETE
            and (FRENCH if language == "fr" else ORIGINAL) in body["canonical_text"]
        )
        ctx = body["dated_context"]
        assert not ctx["translation"] and not ctx["earlier"]
        pin = c.get(
            URL + "/passage", params=dict(as_of="2025-11-01", version=ctx["version"], anchor=ctx["anchor"])
        )
        assert pin.json()["warnings"] == [INCOMPLETE]
        for item in (pin, response):
            assert A not in item.text and "two years" not in item.text


def test_ambiguous_stale_and_changed_inputs(editions):
    client, reviews = editions
    link = URL + "/text?language=en&as_of=2025-06-30"
    assert client().get(link + "&language=fr").status_code == 400
    assert client().get(link.replace("06-30", "11-03")).status_code == 404
    assert client(lambda: [*reviews, reviews[0]]).get(link).status_code == 404
    first = replace(reviews[0], selected=replace(reviews[0].selected, span_hash="1" * 64))
    assert client(lambda: [first]).get(link).status_code == 404
    stream = iter([reviews, []])
    denied = client(lambda: next(stream)).get(link)
    assert denied.status_code == 503 and ORIGINAL not in denied.text


def test_strict_pin_never_substitutes_a_new_number(editions):
    client, reviews = editions
    old = reviews[0].selected
    latest = reviews[4].selected
    for pin, day, words in [(old, "11-01", ORIGINAL), (latest, "06-30", OCTOBER)]:
        c = client()
        args = dict(as_of="2025-" + day, version=pin.version)
        data = c.get(URL + "/text", params=dict(**args, language="en")).json()
        assert words in data["canonical_text"] and data["text"]["id"] == pin.version
        ctx = data["dated_context"]
        assert ctx["source_only"] and "Explicit source only" in data["notice"]
        if pin == old:
            assert [p["anchor"] for p in ctx["later"]] == [latest.anchor]
        else:
            assert ctx["later"] == []
        passage = c.get(URL + "/passage", params=dict(**args, anchor=pin.anchor)).json()
        assert passage["text"].strip() == words and passage["dated_context"] == ctx
        assert c.get(URL + "/text", params=dict(**args, language="fr")).status_code == 404
