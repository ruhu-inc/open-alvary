"""The end-to-end correction exercise of GRF-11: a reviewed overruling is disputed, and at the same moment a
paragraph it rests on leaves the public text. Every way of reading it stops telling the conclusion and the
paragraph at the next answer, and still does after a repeated notice, an old cursor, a lost projection and a
restored earlier state; the judgments themselves stay readable; and one new approval brings back one outcome."""

import copy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_citations import CITED, CITING, CITING_UNITS, published
from test_mcp import rpc
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_s4_m9c_scoped import FOUR, OVERRULES_P, finding, put, stage_cases

from api.main import create_app
from api.site import create_site_app
from api.v1 import create_v1_app
from changes.record import namespace

pytestmark = pytest.mark.postgres
WORDS = "That decision is overruled."  # paragraph 3 of the later judgment


@pytest.fixture
def exercise(store, tmp_path):  # noqa: F811
    stage_cases(store)
    put(store, *FOUR)
    return store, tmp_path


def surfaces(store, folder):
    """What each way of reading the two judgments answers now, each from a service just started."""
    api = TestClient(create_v1_app(store, folder, lambda: []))
    site = TestClient(create_site_app(store, folder))
    main = TestClient(create_app(store, folder))

    def call(name, **arguments):
        answer = rpc(main, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
        assert not answer.get("isError"), answer
        return str(answer)

    out = {}
    for work in (CITED, CITING):
        out[f"api findings {work}"] = api.get(f"/sources/{work}/treatment-findings")
        out[f"api links {work}"] = api.get(f"/sources/{work}/relationships")
        out[f"api decided {work}"] = api.get(f"/sources/{work}/propositions")
        out[f"tool parts {work}"] = call("list_expressions", source_id=work)
        out[f"page {work}"] = site.get(f"/sources/{work}/case-law")
        out[f"text {work}"] = site.get(f"/sources/{work}/text")
        out[f"links {work}"] = site.get(f"/sources/{work}/relationships")
        out[f"tool {work}"] = call("get_relationships", source_id=work)
    out["search"] = site.get("/search", params={"q": '"decision is overruled"'})
    out["tool search"] = call("search_text", query="decision is overruled")
    out["changes"] = api.get("/changes")
    answers = {}
    for name, answer in out.items():
        assert isinstance(answer, str) or answer.status_code == 200, (name, answer.text)
        answers[name] = answer if isinstance(answer, str) else answer.text
    return answers


def telling(found, words):
    return sorted(name for name, body in found.items() if words in body)


def without_the_paragraph(store):
    """The later judgment published again with paragraph 3's words taken out."""
    units = copy.deepcopy(CITING_UNITS)

    def take_out(items):
        for unit in items:
            if isinstance(unit, list):
                take_out(unit)
            elif WORDS in unit.get("text", ""):
                unit["text"] = unit["text"].replace(WORDS, "[Words withheld.]")

    take_out(units)
    published(store, CITING, "Adeyemi v. Example Bank", "[2024] NGSC 7", "judgment", units)


def test_a_disputed_overruling_whose_paragraph_is_withheld_is_told_nowhere_and_does_not_come_back(exercise):
    store, folder = exercise
    before = surfaces(store, folder)
    assert {f"api findings {CITED}", f"page {CITED}"} <= set(telling(before, '"overrules"'))
    assert f"text {CITING}" in telling(before, WORDS)
    api = TestClient(create_v1_app(store, folder, lambda: []))
    place = api.get("/changes").json()["resume_token"]
    kept = api.get(f"/sources/{CITED}/treatment-findings")

    disputed = finding(OVERRULES_P, treatment="overrules", direction="negative", quote=WORDS, revision=2,
                       review_state="contested")  # fmt: skip
    put(store, disputed)
    without_the_paragraph(store)

    def holds():
        now = surfaces(store, folder)
        assert telling(now, '"overrules"') == [] and telling(now, WORDS) == [], telling(now, WORDS)
        # The judgments and the link between them stay: a dispute about a conclusion removes no source.
        assert "[Words withheld.]" in now[f"text {CITING}"] and CITING in now[f"links {CITED}"]
        [item] = api.get(f"/sources/{CITED}/treatment-findings").json()["items"]
        [open_] = [u for u in item["unresolved"] if u["id"] == OVERRULES_P]
        assert open_["state"] == "contested" and not {"treatment", "direction"} & set(open_)

    holds()
    # A copy kept from before is not confirmed as still good, and an old place in the feed tells no more.
    tag = kept.headers.get("etag")
    if tag:
        again = api.get(f"/sources/{CITED}/treatment-findings", headers={"If-None-Match": tag})
        assert again.status_code == 200
    since = api.get("/changes", params={"resume_token": place})
    assert since.status_code == 200 and WORDS not in since.text and '"overrules"' not in since.text
    # The same notice twice more, and the first approval again: recorded once, and nothing goes back.
    first = finding(OVERRULES_P, treatment="overrules", direction="negative", quote=WORDS)
    for item in (disputed, disputed, first):
        assert put(store, item) == {"added": 0, "unchanged": 1}
    holds()

    # The review is done again on what the paragraph now says: one outcome, however often it is told.
    decided = finding(
        OVERRULES_P, treatment="doubts", direction="negative", quote="[Words withheld.]", revision=3
    )
    for _ in range(3):
        put(store, decided)
    [item] = api.get(f"/sources/{CITED}/treatment-findings").json()["items"]
    [now] = [t for t in item["treatments"] if t["id"] == OVERRULES_P]
    assert (now["treatment"], now["revision"]) == ("doubts", 3)
    assert not [u for u in item["unresolved"] if u["id"] == OVERRULES_P]
    assert telling(surfaces(store, folder), '"overrules"') == []


def test_a_catalogue_restored_from_before_the_restriction_opens_only_after_it_is_applied_again(exercise):
    """The state from before is put back whole, as a restore does. What stops the old words is that the
    denial is applied again before anything opens (tests/test_postgres_drills.py runs that order on a real
    backup); applied again here, it leaves nothing of the dispute undone."""
    store, folder = exercise
    disputed = finding(OVERRULES_P, treatment="overrules", direction="negative", quote=WORDS, revision=2,
                       review_state="contested")  # fmt: skip
    with store.engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", "treatment_assertion")
    put(store, disputed)
    without_the_paragraph(store)
    with store.engine.begin() as conn:  # the findings as they were backed up: without the dispute
        conn.execute(
            text(f"DELETE FROM {table} WHERE assertion_id = :a AND revision = 2"), {"a": OVERRULES_P}
        )
    now = surfaces(store, folder)
    # Even so, the finding rests on words that are not there, so it is not told as a conclusion.
    assert telling(now, '"overrules"') == [] and telling(now, WORDS) == []
    put(store, disputed)
    assert telling(surfaces(store, folder), '"overrules"') == []
