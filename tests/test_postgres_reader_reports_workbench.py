"""The workbench's Reader reports section and the console's two optional answers, end to end (migration 0060).

Reviewers and admins see open reports grouped by the spot they point at, with the page of the review
document where the words are, and close each spot on its own; nobody else sees them. A person's answers to
"What best describes you?" and "Which country do you mainly work in?" are kept only as they chose, shown in
Access, counted as totals, exported with their data and refused when not from the lists."""

from datetime import UTC, datetime
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from test_postgres import pg_engine as pg_engine
from test_postgres_access_admin import person
from test_postgres_access_admin import world as world  # noqa: F401  (fixture)
from test_postgres_console import client, onboard, sign_in
from test_postgres_console import console as console  # noqa: F401  (fixture)
from test_two_level_components import _make_reading, _MiniLibrary

from accounts import policies, privacy
from accounts.store import AccountError
from accounts.traffic import report
from api.reports import Reports
from workbench.app import create_app
from workbench.store import Store, connect

pytestmark = pytest.mark.postgres
WORK = "rw-law-043-2026"
DOCS = [
    {
        "id": f"{WORK}-en",
        "work": WORK,
        "type": "law",
        "jurisdiction": "rw",
        "language": "en",
        "title": "Law n° 043/2026 governing cooperatives",
    }
]
PAGE_TEXT = "The Registrar shall decide within thirty (3O) days of receiving it."


@pytest.fixture
def bench(world, tmp_path):
    owner_store, admin, _, _ = world
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.add_operator("reviewer@example.org", "Rev", {"reviewer"})
    store.add_operator("approver@example.org", "App", {"approver"})
    library = _MiniLibrary(DOCS, {DOCS[0]["id"]: {**_make_reading(pages=3), "pages": pages()}})
    app = create_app(store, library, dev_login=True, access=admin)
    app.state.store = store
    reports = Reports(owner_store.engine, owner_store.namespace)
    return owner_store, app, reports


def pages():
    reading = _make_reading(pages=3)
    reading["pages"][1]["text"] = PAGE_TEXT
    reading["pages"][1]["nodes"][0]["text"] = PAGE_TEXT
    return reading["pages"]


def browser(app, email):
    signed = TestClient(app, base_url="http://127.0.0.1")
    assert signed.post("/auth/dev", json={"email": email}).status_code == 200
    signed.headers["X-CSRF-Token"] = signed.get("/api/me").json()["csrf"]
    return signed


def test_reviewers_see_reports_by_spot_find_the_page_and_close_each_spot(bench):
    _, app, reports = bench
    quote = {
        "scope": "quote",
        "reason": "words_wrong",
        "text_id": "t-1",
        "language": "en",
        "quote": "thirty (3O) days",
    }
    for network in ("aa", "bb", "aa"):
        reports.record(
            WORK, {**quote, "quote": quote["quote"] if network != "aa" else "thirty (3O)"}, network * 16
        )
    reports.record(
        WORK, {"scope": "record", "reason": "status_wrong", "changed_by": "rw-law-012-2025"}, "cc" * 16
    )
    reviewer = browser(app, "reviewer@example.org")
    assert reviewer.get("/api/me").json()["reader_reports"] is True
    listed = reviewer.get("/api/reader-reports").json()["records"]
    assert [(r["source_id"], r["title"], r["reports"], r["networks"]) for r in listed] == [
        (WORK, DOCS[0]["title"], 3, 3)
    ]
    assert reviewer.get("/api/reader-reports/counts").json() == {"documents": {DOCS[0]["id"]: 3}}
    one = reviewer.get(f"/api/reader-reports/{WORK}").json()
    by_quote = {spot["quote"]: spot for spot in one["spots"]}
    assert by_quote["thirty (3O) days"]["where"] == {"document": DOCS[0]["id"], "page": 2, "found": True}
    assert by_quote["thirty (3O)"]["reports"] == 1  # its repeat from the same network was not taken
    status = by_quote[None]
    assert status["changed_by"] == ["rw-law-012-2025"] and status["where"]["found"] is None
    closed = reviewer.post("/api/reader-reports/close", json={"ids": status["ids"], "state": "nothing_wrong"})
    assert closed.json() == {"closed": 1}
    assert reviewer.post(
        "/api/reader-reports/close", json={"ids": status["ids"], "state": "fixed"}
    ).json() == {"closed": 0}
    assert (
        reviewer.post("/api/reader-reports/close", json={"ids": status["ids"], "state": "open"}).status_code
        == 422
    )
    assert reviewer.get(f"/api/reader-reports/{WORK}").json()["reports"] == 2


LATER = datetime(2100, 1, 1, tzinfo=UTC)
EARLIER = datetime(2001, 1, 1, tzinfo=UTC)


def reading(revision):
    return f"The words of approval {revision}."


def signed(revision, when=LATER):
    """An approval, signed after any report the test records unless it says otherwise."""
    digest = sha256(reading(revision).encode()).hexdigest()
    return {"revision": revision, "decision": "approved", "text_sha256": digest, "created_at": when}


def text_of(version, language, locator="art_9", revision=2):
    said = {"id": version, "content_hash": signed(revision)["text_sha256"], "language": language}
    nodes = [{"id": "n1", "kind": "article", "locator": locator}]
    texts = [{"id": version, "language": language}]
    return {
        "schema": "reader-1",
        "text": said,
        "texts": texts,
        "canonical_text": reading(revision),
        "nodes": nodes,
    }


def exactly(spot):
    """The text and approval the page shows a spot as fixed in, and the choice it gives: what its button sends."""
    now = spot["destination"]
    offered = [[one["text"], one["approval"]] for one in now.get("choices") or []]
    named = {"text": now["text"], "approval": now["approval"]} if now["verified"] else {}
    return named | {"offered": offered}


def page(language, version):
    return f"https://public.example/sources/{WORK}?lang={language}&version={version}"


def test_a_spot_closes_as_fixed_only_when_the_approved_correction_is_public(bench, monkeypatch):
    _, app, reports = bench
    store, document = app.state.store, DOCS[0]["id"]
    reports.record(
        WORK,
        {
            "scope": "quote",
            "reason": "words_wrong",
            "text_id": "t-1",
            "language": "en",
            "quote": "forty days",
        },
        "aa" * 16,
    )
    reviewer = browser(app, "reviewer@example.org")
    spot = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"][0]
    assert spot["destination"]["verified"] is False
    fixed = {"ids": spot["ids"], "state": "fixed"}
    refused = reviewer.post("/api/reader-reports/close", json=fixed)
    assert refused.status_code == 409 and "Readers do not have the correction" in refused.json()["message"]

    head = signed(2)
    monkeypatch.setattr(store, "approvals", lambda _: [head])
    monkeypatch.setattr("workbench.review.Review.approved", lambda *_: True)
    public = {"details": "public", "text": "public", "reason": "", "publication_evidence": {}}

    def left(revision):
        proof = {"record": {"revision": revision}, "versions": {"ver_1": {"revision": revision}}}
        monkeypatch.setattr(
            store, "publication_statuses", lambda: {document: public | {"publication_evidence": proof}}
        )

    left(1)  # the approval before the correction is what readers have
    refused = reviewer.post("/api/reader-reports/close", json=fixed)
    assert refused.status_code == 409 and "Approval 2 is not public yet" in refused.json()["message"]
    left(2)
    monkeypatch.setenv("ALVARY_PUBLIC_SITE_URL", "https://public.example")
    monkeypatch.setattr(
        "workbench.reader_reports.outcome.served", lambda *_, **__: {"state": "gone", "words": "x"}
    )
    assert reviewer.post("/api/reader-reports/close", json=fixed).status_code == 409

    def served(*_, sent, **__):
        sent.append(text_of("ver_1", "en") | {"approval": 2})
        return {"state": "served"}

    monkeypatch.setattr("workbench.reader_reports.outcome.served", served)
    spot = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"][0]
    assert spot["destination"]["href"] == page("en", "ver_1")
    assert reviewer.post("/api/reader-reports/close", json=fixed).status_code == 409  # it says no text
    fixed |= exactly(spot)
    assert reviewer.post("/api/reader-reports/close", json=fixed).json() == {"closed": 1}
    [event] = [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert event["act_id"] == document and event["detail"]["approval"] == 2


def test_a_spot_is_fixed_only_as_the_public_site_answers_in_its_language_at_a_part_that_is_there(
    bench, monkeypatch
):
    """C19: an earlier run's word, a text in another language and a link to a part that is gone are no proof."""
    _, app, reports = bench
    store, document = app.state.store, DOCS[0]["id"]
    spot = {"scope": "part", "reason": "words_wrong", "text_id": "t-1"}
    reports.record(WORK, {**spot, "language": "en", "anchor": "article-2-para-1"}, "aa" * 16)
    reports.record(WORK, {**spot, "language": "fr", "anchor": "article-3"}, "bb" * 16)
    head = signed(2)
    monkeypatch.setattr(store, "approvals", lambda _: [head])
    monkeypatch.setattr("workbench.review.Review.approved", lambda *_: True)
    proof = {"record": {"revision": 2}, "versions": {"ver_1": {"revision": 2}}}
    row = {"details": "public", "text": "public", "reason": "", "publication_evidence": proof}
    monkeypatch.setattr(store, "publication_statuses", lambda: {document: row})
    reviewer = browser(app, "reviewer@example.org")

    def spots():
        found = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"]
        return {one["language"]: one for one in found}

    monkeypatch.delenv("ALVARY_PUBLIC_SITE_URL", raising=False)
    unasked = spots()["en"]
    assert unasked["destination"]["verified"] is False  # this workbench cannot ask the site
    refused = reviewer.post("/api/reader-reports/close", json={"ids": unasked["ids"], "state": "fixed"})
    assert refused.status_code == 409

    monkeypatch.setenv("ALVARY_PUBLIC_SITE_URL", "https://public.example")
    answer = text_of("ver_1", "en", "art_2")
    parts = answer["nodes"]
    monkeypatch.setattr("workbench.outcome._get", lambda url: (200, answer))
    now = spots()
    assert now["en"]["destination"]["verified"] is True
    assert now["en"]["destination"]["href"] == page("en", "ver_1") + "#article-2"
    assert "no longer in it" in now["en"]["destination"]["words"]
    assert now["fr"]["destination"]["verified"] is False and "FR text" in now["fr"]["destination"]["words"]
    refused = reviewer.post("/api/reader-reports/close", json={"ids": now["fr"]["ids"], "state": "fixed"})
    assert refused.status_code == 409
    parts[0]["locator"] = "art_9"  # the whole article went: the link opens the text, not a missing place
    assert spots()["en"]["destination"]["href"] == page("en", "ver_1")


def test_a_report_closes_only_on_a_public_text_in_its_own_language(bench, monkeypatch):
    """R07, KR-AP-07: the document here states no language, so only the text readers are sent can say it.
    R08: "the text is missing" is not answered by the details alone."""
    _, app, reports = bench
    store, document = app.state.store, DOCS[0]["id"]
    listed = _MiniLibrary.documents
    monkeypatch.setattr(
        _MiniLibrary, "documents", lambda self: [{**d, "language": None} for d in listed(self)]
    )
    quote = {"scope": "quote", "reason": "words_wrong", "text_id": "t-0", "quote": "forty days"}
    reports.record(WORK, {**quote, "language": "en", "anchor": "article-9"}, "aa" * 16)
    reports.record(WORK, {**quote, "language": "fr", "anchor": "article-9"}, "bb" * 16)
    reports.record(WORK, {"scope": "record", "reason": "text_missing"}, "cc" * 16)
    head = signed(2)
    monkeypatch.setattr(store, "approvals", lambda _: [head])
    monkeypatch.setattr("workbench.review.Review.approved", lambda *_: True)
    proof = {"record": {"revision": 2}, "versions": {"ver_1": {"revision": 2}}}
    row = {"details": "public", "text": "public", "reason": "", "publication_evidence": proof}
    monkeypatch.setattr(store, "publication_statuses", lambda: {document: row})
    monkeypatch.setenv("ALVARY_PUBLIC_SITE_URL", "https://public.example")
    answer = text_of("ver_1", "en", "art_2")
    monkeypatch.setattr("workbench.outcome._get", lambda url: (200, answer))
    reviewer = browser(app, "reviewer@example.org")

    def close(key):
        found = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"]
        ids = next(s["ids"] for s in found if (s["language"] or s["reason"]) == key)
        named = exactly(next(s for s in found if s["ids"] == ids))
        return reviewer.post("/api/reader-reports/close", json={"ids": ids, "state": "fixed", **named})

    refused = close("fr")
    assert refused.status_code == 409 and "FR text" in refused.json()["message"]
    row.update(text="withdrawn", publication_evidence={"record": {"revision": 2}, "versions": {}})
    assert close("text_missing").status_code == 409
    row.update(text="public", publication_evidence=proof)
    assert close("text_missing").json() == close("en").json() == {"closed": 1}


def test_a_report_closes_on_the_very_text_it_was_made_on(bench, monkeypatch):
    """KT-AP-01, F11, F12: another edition with the part, an old revision in the language and the details alone
    are none of them the correction."""
    _, app, reports = bench
    store, document = app.state.store, DOCS[0]["id"]
    listed = _MiniLibrary.documents
    monkeypatch.setattr(
        _MiniLibrary, "documents", lambda self: [{**d, "language": None} for d in listed(self)]
    )
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "anchor": "article-9"}
    reports.record(WORK, {**quote, "language": "en", "text_id": "ver_1"}, "aa" * 16)
    reports.record(WORK, {**quote, "language": "fr", "text_id": "ver_fr"}, "bb" * 16)
    reports.record(WORK, {**quote, "language": "en", "text_id": "ver_0"}, "cc" * 16)
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "dd" * 16)
    rows = [signed(2), signed(1)]
    monkeypatch.setattr(store, "approvals", lambda _: rows)
    monkeypatch.setattr("workbench.review.Review.approved", lambda *_: True)
    made = {"ver_1": (2, "en", "art_2"), "ver_2": (2, "en", "art_9"), "ver_fr": (1, "fr", "art_9")}
    proof = {"record": {"revision": 2}, "versions": {k: {"revision": n} for k, (n, _, _) in made.items()}}
    row = {"details": "public", "text": "public", "reason": "", "publication_evidence": proof}
    monkeypatch.setattr(store, "publication_statuses", lambda: {document: row})
    monkeypatch.setenv("ALVARY_PUBLIC_SITE_URL", "https://public.example")

    def get(url):
        if "version=" not in url:
            return 200, {"id": WORK, "versions": []}
        version = url.rpartition("=")[2]
        revision, language, locator = made[version]
        return 200, text_of(version, language, locator, revision)

    monkeypatch.setattr("workbench.outcome._get", get)
    reviewer = browser(app, "reviewer@example.org")

    def spots():
        found = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"]
        return {s["text_id"] or s["reason"]: s for s in found}

    now = spots()
    # Its own text no longer has the part: the link opens that text, never the other edition's part.
    assert now["ver_1"]["destination"]["href"] == page("en", "ver_1")
    assert "from approval 1" in now["ver_fr"]["destination"]["words"]
    assert "2 texts it may be about" in now["ver_0"]["destination"]["words"]

    def close(key):
        body = {"ids": spots()[key]["ids"], "state": "fixed", **exactly(spots()[key])}
        return reviewer.post("/api/reader-reports/close", json=body).status_code

    assert [close(key) for key in ("ver_fr", "ver_0", "ver_1")] == [409, 409, 200]
    row.update(text="withdrawn", publication_evidence={"record": {"revision": 2}, "versions": {}})
    assert close("different_law") == 409


@pytest.fixture
def editions(bench, monkeypatch):
    """A work of two documents, "en" and "fr" in that order, and what readers have of each: ``public`` maps a
    document to (language, version, approval revision, when it was signed). A document not in it waits."""
    _, app, reports = bench
    store, public = app.state.store, {}
    first = DOCS[0]
    both = [
        {**first, "id": f"{WORK}-{n}", "work": WORK, "language": code} for n, code in ((1, "en"), (2, "fr"))
    ]
    monkeypatch.setattr(_MiniLibrary, "documents", lambda _: [dict(d) for d in both])
    monkeypatch.setattr(store, "approvals", lambda d: [signed(*public[d][2:])] if d in public else [])
    monkeypatch.setattr("workbench.review.Review.approved", lambda _, d, *__: d["id"] in public)

    def statuses():
        return {
            d: {"details": "public", "text": "public", "reason": "",
                "publication_evidence": {"record": {"revision": n}, "versions": {version: {"revision": n}}}}
            for d, (_, version, n, _) in public.items()
        }  # fmt: skip

    def get(url):
        version = url.rpartition("version=")[2]
        return 200, next(text_of(v, code, "art_9", n) for code, v, n, _ in public.values() if v == version)

    monkeypatch.setattr(store, "publication_statuses", statuses)
    monkeypatch.setenv("ALVARY_PUBLIC_SITE_URL", "https://public.example")
    monkeypatch.setattr("workbench.outcome._get", get)
    reviewer = browser(app, "reviewer@example.org")

    def spot(every=False):
        found = reviewer.get(f"/api/reader-reports/{WORK}").json()["spots"]
        return found if every else found[0]

    def close(text=None, approval=2, now=None):
        now = now or spot()
        named = exactly(now) | ({"text": text, "approval": approval} if text else {})
        body = {"ids": now["ids"], "state": "fixed", **named}
        return reviewer.post("/api/reader-reports/close", json=body)

    return public, both, reports, spot, close, store


@pytest.mark.parametrize("order", [("en", "fr"), ("fr", "en")])
def test_a_missing_text_is_answered_by_the_document_that_is_public_whatever_its_id(editions, order):
    """V18."""
    public, both, reports, spot, close, _ = editions
    for document, code in zip(both, order, strict=True):
        document["language"] = code
    french = next(d["id"] for d in both if d["language"] == "fr")
    reports.record(WORK, {"scope": "record", "reason": "text_missing"}, "aa" * 16)
    assert close().status_code == 409
    public[french] = ("fr", "ver_fr", 2, LATER)
    now = spot()
    assert now["destination"]["href"] == page("fr", "ver_fr") and now["where"]["document"] == french
    assert close().json() == {"closed": 1}


def test_a_person_chooses_where_several_texts_may_be_the_corrected_one(editions):
    """APP-03, V18."""
    public, both, reports, spot, close, store = editions
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "aa" * 16)
    public[both[0]["id"]] = ("en", "ver_en", 2, LATER)
    public[both[1]["id"]] = ("fr", "ver_fr", 2, LATER)
    now = spot()["destination"]
    assert not now["verified"] and [c["href"] for c in now["choices"]] == [
        page("en", "ver_en"),
        page("fr", "ver_fr"),
    ]
    assert close().status_code == close(text="ver_other").status_code == 409
    assert close(text=["ver_fr"]).status_code == 422
    assert close(text="ver_fr").json() == {"closed": 1}
    [event] = [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert event["act_id"] == both[1]["id"] and event["detail"]["chosen"] is True


@pytest.mark.parametrize("fr", [("fr", "ver_fr", 2, LATER), ("fr", "ver_fr", 3, LATER)])
def test_a_choice_that_came_up_since_is_never_answered_by_the_page_that_did_not_ask_it(editions, fr):
    """E09: one text and no question; then a second one, and the first page closed it as "chosen"."""
    public, both, reports, spot, close, store = editions
    english, french = (d["id"] for d in both)
    reports.record(WORK, {"scope": "record", "reason": "text_missing"}, "aa" * 16)
    public[english] = ("en", "ver_en", 2, LATER)
    seen = spot()
    assert seen["destination"]["verified"]
    public[french] = fr
    assert close(now=seen).status_code == 409 and not store_closings(store)
    seen = spot()
    assert len(seen["destination"]["choices"]) == 2
    del public[french]  # and the other way about: chosen from two, and one is left
    assert close(text="ver_en", now=seen).status_code == 409 and not store_closings(store)
    assert close().json() == {"closed": 1} and store_closings(store)[0]["chosen"] is False


def test_two_people_closing_one_place_do_not_give_a_report_two_corrections(editions):
    """E10: the second closed one report and wrote that it had closed both."""
    public, both, reports, spot, close, store = editions
    public[both[0]["id"]], public[both[1]["id"]] = ("en", "ver_en", 2, LATER), ("fr", "ver_fr", 2, LATER)
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "aa" * 16)
    first = spot()
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "bb" * 16)
    second = spot()
    assert close("ver_en", now=first).json() == {"closed": 1}
    refused = close("ver_fr", now=second)
    assert refused.status_code == 409 and "closed already" in refused.json()["message"]
    assert [e["ids"] for e in store_closings(store)] == [first["ids"]]
    assert close("ver_fr").json() == {"closed": 1}  # looked at again: the one that is left
    assert [e["ids"] for e in store_closings(store)] == [[2], [1]]


def store_closings(store):
    return [e["detail"] for e in store.events() if e["action"] == "reader_reports_closed"]


@pytest.mark.parametrize("after", ["gone", "being edited", "approved again"])
def test_fixed_closes_on_the_text_the_person_was_shown_and_no_other(editions, monkeypatch, after):
    """D08: the French text chosen, then no longer there: it closed on the English one, "chosen"."""
    public, both, reports, spot, close, store = editions
    english, french = (d["id"] for d in both)
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "aa" * 16)
    public[english], public[french] = ("en", "ver_en", 2, LATER), ("fr", "ver_fr", 2, LATER)
    seen = spot()
    if after == "gone":
        del public[french]
    elif after == "being edited":
        monkeypatch.setattr("workbench.review.Review.approved", lambda _, d, *__: d["id"] == english)
    else:
        public[french] = ("fr", "ver_fr", 3, LATER)
    refused = close(text="ver_fr", now=seen)
    assert refused.status_code == 409 and "changed while this page was open" in refused.json()["message"]
    assert close(text="ver_never", now=seen).status_code == 409  # though one may be the only one left
    assert (
        close(text="ver_en", now=seen).status_code == 409
    )  # chosen from texts that are no longer those (E09)
    assert not [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert close(text="ver_en").json() == {"closed": 1}  # looked at again
    [event] = [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert (event["act_id"], event["detail"]["text"], event["detail"]["approval"]) == (english, "ver_en", 2)


@pytest.mark.parametrize("why", ["being edited", "does not answer"])
def test_a_text_still_sent_keeps_its_report_open_whatever_its_document_waits_for(editions, monkeypatch, why):
    """D09: with its document under review again, the report closed on another document's text."""
    from workbench import outcome

    public, both, reports, spot, close, _ = editions
    both[1]["language"] = "en"
    first, second = (d["id"] for d in both)
    public[first], public[second] = ("en", "ver_en", 2, EARLIER), ("en", "ver_other", 4, LATER)
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "language": "en"}
    reports.record(WORK, {**quote, "text_id": "ver_en"}, "aa" * 16)
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "bb" * 16)
    if why == "being edited":
        monkeypatch.setattr("workbench.review.Review.approved", lambda _, d, *__: d["id"] == second)
    else:
        get = outcome._get
        monkeypatch.setattr(outcome, "_get", lambda url: (503, {}) if url.endswith("ver_en") else get(url))

    def spots():
        found = spot(every=True)
        return {s["reason"]: s for s in found}

    now = spots()["words_wrong"]
    assert not now["destination"]["verified"] and "choices" not in now["destination"]
    assert close(text="ver_other", approval=4, now=now).status_code == 409
    whole = spots()["different_law"]
    assert not whole["destination"]["verified"] and close(now=whole).status_code == 409
    if why == "being edited":  # a person may say that the other text is right
        assert "also sent a text from before" in whole["destination"]["words"]
        assert close(text="ver_other", approval=4, now=whole).json() == {"closed": 1}
    else:
        assert "503" in whole["destination"]["words"] and "choices" not in whole["destination"]


def test_a_later_signature_on_the_same_words_is_a_persons_to_judge(editions, monkeypatch):
    """D09: approved again with not a word changed, and the report of a wrong word closed by itself."""
    public, both, reports, spot, close, store = editions
    first = both[0]["id"]
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "language": "en"}
    reports.record(WORK, {**quote, "text_id": "ver_en"}, "aa" * 16)
    public[first] = ("en", "ver_en", 2, LATER)
    rows = [signed(2), {**signed(2, EARLIER), "revision": 1}]
    monkeypatch.setattr(store, "approvals", lambda d: rows if d == first else [])
    assert "very words readers had" in spot()["destination"]["words"] and close().status_code == 409
    assert close(text="ver_en").json() == {"closed": 1}
    [event] = [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert event["detail"]["chosen"] is True


def test_a_text_the_site_lists_and_no_document_accounts_for_is_still_sent(editions, monkeypatch):
    """D09: what the reader was shown is on the record's own list, from a document that is not here."""
    from workbench import outcome

    public, both, reports, spot, close, _ = editions
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "language": "en"}
    reports.record(WORK, {**quote, "text_id": "ver_old"}, "aa" * 16)
    public[both[0]["id"]] = ("en", "ver_en", 2, LATER)
    get = outcome._get

    def with_old(url):
        code, answer = get(url)
        return code, {**answer, "texts": [*answer["texts"], {"id": "ver_old", "language": "en"}]}

    monkeypatch.setattr(outcome, "_get", with_old)
    assert "still sent the text it was reported on" in spot()["destination"]["words"]
    assert close(text="ver_en").status_code == 409


def test_a_report_is_not_closed_where_its_record_cannot_be_written(editions, monkeypatch):
    """D11: it closed first, and asking again closed nothing and wrote nothing."""
    public, both, reports, spot, close, store = editions
    reports.record(WORK, {"scope": "record", "reason": "different_law"}, "aa" * 16)
    public[both[1]["id"]] = ("fr", "ver_fr", 2, LATER)
    write = store.audit

    def broken(*_):
        raise RuntimeError("test: audit unavailable")

    monkeypatch.setattr(store, "audit", broken)
    with pytest.raises(RuntimeError):
        close()
    assert spot()["reports"] == 1
    monkeypatch.setattr(store, "audit", write)
    assert close().json() == {"closed": 1}
    [event] = [e for e in store.events() if e["action"] == "reader_reports_closed"]
    assert event["detail"]["text"] == "ver_fr" and event["detail"]["chosen"] is False


def test_a_report_later_than_the_approval_is_not_closed_by_it(editions):
    """APP-01: on the very text approved nothing has changed; of the whole record a person says so."""
    public, both, reports, spot, close, _ = editions
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "language": "en"}
    reports.record(WORK, {**quote, "text_id": "ver_en"}, "aa" * 16)
    public[both[0]["id"]] = ("en", "ver_en", 2, EARLIER)
    refused = close(text="ver_en")
    assert refused.status_code == 409 and "came after approval 2" in refused.json()["message"]
    assert "choices" not in spot()["destination"]
    public[both[0]["id"]] = ("en", "ver_new", 2, EARLIER)  # signed before, published since: another text
    assert close().json() == {"closed": 1}
    for reason, chosen in (("text_missing", "ver_new"), ("details_wrong", both[0]["id"])):
        reports.record(WORK, {"scope": "record", "reason": reason}, "aa" * 16)
        assert close().status_code == 409
        assert close(text=chosen).json() == {"closed": 1}


def test_a_report_of_a_text_no_longer_sent_that_names_no_language_waits_for_a_choice(editions):
    """APP-02: a French text's report closed on the English one."""
    public, both, reports, spot, close, _ = editions
    quote = {"scope": "quote", "reason": "words_wrong", "quote": "forty days", "text_id": "ver_gone"}
    reports.record(WORK, quote, "aa" * 16)
    public[both[0]["id"]] = ("en", "ver_en", 2, LATER)
    assert close().status_code == 409 and "does not say its language" in spot()["destination"]["words"]
    assert close(text="ver_en").json() == {"closed": 1}


def test_words_no_longer_in_the_reviewed_text_are_said_to_be_fixed_already(bench):
    _, app, reports = bench
    reports.record(
        WORK, {"scope": "quote", "reason": "words_wrong", "text_id": "t-1", "quote": "forty days"}, "aa" * 16
    )
    spot = browser(app, "reviewer@example.org").get(f"/api/reader-reports/{WORK}").json()["spots"][0]
    assert spot["where"] == {"document": DOCS[0]["id"], "page": None, "found": False}


def test_an_operator_without_the_reviewer_or_admin_role_sees_none(bench):
    _, app, reports = bench
    reports.record(WORK, {"scope": "record", "reason": "text_missing"}, "aa" * 16)
    approver = browser(app, "approver@example.org")
    assert approver.get("/api/me").json()["reader_reports"] is False
    assert approver.get("/api/reader-reports").status_code == 403
    assert approver.post("/api/reader-reports/close", json={"ids": [1], "state": "spam"}).status_code == 403


def test_the_answers_about_a_person_are_kept_shown_counted_and_exported(world):
    owner_store, admin, restricted, _ = world
    amina, _ = person(owner_store, "amina")
    person(owner_store, "bola")
    owner_store.set_about(amina, "legal_aid", "ng")
    for wrong in (("judge", None), (None, "Nigeria"), (None, "NG"), (5, None)):
        with pytest.raises(AccountError):
            owner_store.set_about(amina, *wrong)
    shown = admin.people("amina")["items"][0]
    assert (shown["describes"], shown["works_in"]) == ("legal_aid", "ng")
    totals = report(restricted, owner_store.namespace)["developers"]["about"]
    assert {(row["label"], row["count"]) for row in totals["describes"]} == {
        ("legal_aid", 1),
        ("not_said", 1),
    }
    assert {(row["label"], row["count"]) for row in totals["works_in"]} == {("ng", 1), ("not_said", 1)}
    exported = privacy.export_person(owner_store, amina)["person"]
    assert (exported["describes"], exported["works_in"]) == ("legal_aid", "ng")
    owner_store.set_about(amina, "", None)
    assert owner_store.person(amina)["describes"] is None


def test_the_console_takes_the_answers_at_welcome_and_later(console):
    _, fake, app = console
    browser_ = client(app)
    _, headers, _ = onboard(browser_, fake)
    assert browser_.get("/api/v1/me").json()["person"]["describes"] is None
    put = browser_.put("/api/v1/me/about", json={"describes": "business", "works_in": "ke"}, headers=headers)
    assert put.status_code == 204
    me = browser_.get("/api/v1/me").json()["person"]
    assert (me["describes"], me["works_in"]) == ("business", "ke")
    wrong = browser_.put("/api/v1/me/about", json={"describes": "spy"}, headers=headers)
    assert wrong.status_code == 400
    other = client(app)
    sign_in(other, fake, sub="google-oauth2|other", email="other@example.org", code="o")
    token = {"X-CSRF-Token": other.get("/api/v1/me").json()["csrf"]}
    other.post("/api/v1/me/policies", json={"versions": policies.current()}, headers=token)
    refused = other.post(
        "/api/v1/me/welcome",
        json={"display_name": "Other", "organisation_name": "Other", "describes": "spy"},
        headers=token,
    )
    assert refused.status_code == 400
    assert (
        other.get("/api/v1/me").json()["organisations"] == []
    )  # nothing made before the answers were checked
    made = other.post(
        "/api/v1/me/welcome",
        json={
            "display_name": "Other",
            "organisation_name": "Other",
            "describes": "student",
            "works_in": "gh",
        },
        headers=token,
    )
    assert made.status_code == 200
    assert other.get("/api/v1/me").json()["person"]["works_in"] == "gh"
