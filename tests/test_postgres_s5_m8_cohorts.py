"""S5 (M8, AR04, Q13-T3): one cohort is switched, and reversed, on its own. Local rehearsal on an
invented two-language statute; nothing here is a release rehearsal or a load proof.

A cohort is a reviewed definition of two accounts that pins exact versions. Its pointer moves only at
the generation the caller saw, once per release however often the release is replayed. Reversing it
restores nothing shared, changes no ID and brings back nothing withheld: a source withdrawn while one
language is reversed is denied in that language and in its neighbour that stays, and unrelated work
stays open.
"""

import json

import pytest
from pydantic import ValidationError
from test_dated_reading import URL, A
from test_dated_reading import editions as editions  # noqa: F401
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_v1_text import WORK

from api.catalogue import LegacyCatalogue
from api.repositories import LegacyRepository
from api.site import opened
from api.store import Store
from operations import cohorts
from operations.cohorts import CohortFile, compare_destinations, observed, reverse, stage, switch
from operations.dated_reviews import Refused

SITE_OPENED = opened
pytestmark = pytest.mark.postgres
PEOPLE = {"proposed_by": "Test Reviewer", "approved_by": "Test Approver"}
EN, FR, OTHER = (f"coh_00000000-0000-4000-8000-{n:012d}" for n in (1, 2, 3))
OPEN = {"capability": "dated_passages", "interface": "site"}


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


@pytest.fixture
def world(store, editions):
    """The fixture's English and French editions of one statute (one shared source), its later English
    text, and an unrelated law."""
    client, reviews = editions
    pins = {r.reference + ":" + r.selected.language: r.selected for r in reviews}
    amending = next(r.requires[0] for r in reviews if r.requires)
    return client, {
        "en": pins["first:en"],
        "fr": pins["first:fr"],
        "later": pins["later:en"],
        "other": amending,
    }


def member(pin):
    return {
        "work": pin.work,
        "language": pin.language,
        "version": pin.version,
        "content_hash": pin.content_hash,
    }


def cohort(cohort_id, *pins, revision=1, **values):
    return {
        "id": cohort_id, "revision": revision, "family": "ng-acts", "language": pins[0].language,
        "edition": "original", "rule_revision": "ng-federal-act-1", "data_generation": "collections-test",
        "members": [member(p) for p in pins], **OPEN, **PEOPLE, **values,
    }  # fmt: skip


def put(store, *entries):
    return stage(store.engine, CohortFile.model_validate({"cohorts": list(entries)}))


def is_open(store, pin, **asked):
    with store.engine.connect() as conn:
        service = LegacyCatalogue(LegacyRepository(conn))
        return cohorts.enabled(service, **(OPEN | {"version": pin.version} | asked))


def pointer(store, cohort_id):
    return cohorts.evidence(store.engine, cohort_id)["pointer"]


def identities(store):
    """Every issued identity and its bytes, as the catalogue holds them."""
    corpus = store.load()
    return sorted((v.id, v.source_id, v.language, v.content_hash) for v in corpus.versions)


def withdraw(store, work, public=False):
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == work).metadata_public = public
    store.save(corpus)


def go(store, cohort_id, generation, release, revision=1):
    return switch(store.engine, cohort_id, revision=revision, release=release, expected_generation=generation,
                  by="Release Lead")  # fmt: skip


def back(store, cohort_id, generation, release):
    return reverse(
        store.engine, cohort_id, release=release, expected_generation=generation, by="Release Lead"
    )


def test_a_cohort_is_a_definition_of_two_accounts_written_once(store, world):
    _, pin = world
    with pytest.raises(ValidationError, match="not the account that reviewed"):
        CohortFile.model_validate({"cohorts": [cohort(EN, pin["en"], approved_by=" test reviewer")]})
    with pytest.raises(ValidationError, match="one language"):
        CohortFile.model_validate({"cohorts": [cohort(EN, pin["en"], pin["fr"])]})
    with pytest.raises(ValidationError, match="pinned once"):
        CohortFile.model_validate({"cohorts": [cohort(EN, pin["en"], pin["en"])]})
    with pytest.raises(ValidationError):
        CohortFile.model_validate({"cohorts": [cohort(EN, pin["en"], interface="everywhere")]})
    assert put(store, cohort(EN, pin["en"])) == {"added": 1, "unchanged": 0}
    assert put(store, cohort(EN, pin["en"])) == {"added": 0, "unchanged": 1}
    with pytest.raises(Refused, match="not edited"):
        put(store, cohort(EN, pin["en"], edition="consolidated"))
    with pytest.raises(Refused, match="next revision is 2"):
        put(store, cohort(EN, pin["en"], revision=3))
    # Staging puts nothing in use.
    assert pointer(store, EN) is None and not is_open(store, pin["en"])


@pytest.mark.parametrize("rehearsal", [1, 2])
def test_one_cohort_is_switched_and_reversed_and_its_neighbour_stays(store, world, rehearsal):
    _, pin = world
    put(store, cohort(EN, pin["en"]), cohort(FR, pin["fr"]))
    before = identities(store)
    assert go(store, EN, 0, f"rel-{rehearsal}-a") | {"definition_hash": ""} == {
        "cohort": EN, "revision": 1, "state": "active", "generation": 1, "members": 1, "definition_hash": "",
        "replayed": False,
    }  # fmt: skip
    assert is_open(store, pin["en"]) and not is_open(store, pin["fr"])
    go(store, FR, 0, f"rel-{rehearsal}-a")
    assert is_open(store, pin["fr"])
    # Open for what it names, and nothing else.
    assert not is_open(store, pin["en"], interface="api")
    assert not is_open(store, pin["en"], capability="coverage_statements")
    assert not is_open(store, pin["later"])
    # The fence: a caller who read an older pointer moves nothing.
    with pytest.raises(Refused, match="is at generation 1, not 0"):
        go(store, EN, 0, f"rel-{rehearsal}-b")
    with pytest.raises(Refused, match="is at generation 1, not 2"):
        back(store, EN, 2, f"rel-{rehearsal}-b")
    # One cohort reversed: the other is as it was, and nothing issued has changed.
    assert back(store, EN, 1, f"rel-{rehearsal}-b") == {
        "cohort": EN, "revision": 1, "state": "reversed", "generation": 2, "withheld": 0, "replayed": False,
    }  # fmt: skip
    assert not is_open(store, pin["en"]) and is_open(store, pin["fr"])
    assert pointer(store, FR) == {"revision": 1, "state": "active", "generation": 1}
    assert identities(store) == before
    with pytest.raises(Refused, match="not in use"):
        back(store, EN, 2, f"rel-{rehearsal}-c")
    # Forward again is a new switch, at the generation the reversal left.
    assert go(store, EN, 2, f"rel-{rehearsal}-c")["generation"] == 3 and is_open(store, pin["en"])
    log = cohorts.evidence(store.engine, EN)["log"]
    assert [(e["generation"], e["action"], e["release"][-1]) for e in log] == [
        (1, "switch", "a"), (2, "reverse", "b"), (3, "switch", "c"),
    ]  # fmt: skip
    assert log[1]["before"] == {"revision": 1, "state": "active", "generation": 1}


def test_a_shared_source_withdrawn_during_a_reversal_is_denied_in_both_languages(store, world):
    """M8: revert one language while its neighbour stays current, and withdraw their shared source
    during the reversal. Both enforce the denial, issued targets are kept, unrelated work stays."""
    _, pin = world
    put(store, cohort(EN, pin["en"]), cohort(FR, pin["fr"]), cohort(OTHER, pin["other"]))
    put(store, cohort(EN, pin["en"], pin["later"], revision=2, edition="consolidated"))
    for cohort_id in (EN, FR, OTHER):
        go(store, cohort_id, 0, "rel-1")
    go(store, EN, 1, "rel-2", revision=2)
    assert all(is_open(store, pin[k]) for k in ("en", "later", "fr", "other"))
    before = identities(store)

    withdraw(store, WORK)  # the source both languages share leaves public view
    with pytest.raises(Refused) as refused:  # no switch onto what is withheld, and which is not said
        go(store, FR, 1, "rel-3")
    assert pin["fr"].version not in str(refused.value) and WORK not in str(refused.value)
    result = back(store, EN, 2, "rel-3")  # the reversal is not refused: it only takes away
    assert (result["revision"], result["state"], result["withheld"]) == (1, "active", 1)
    # Denied in the language reversed and in the neighbour that stays; neither pointer says otherwise.
    assert not any(is_open(store, pin[k]) for k in ("en", "later", "fr"))
    assert pointer(store, FR) == {"revision": 1, "state": "active", "generation": 1}
    assert is_open(store, pin["other"])  # unrelated work stays available
    assert identities(store) == before  # issued targets kept: nothing was restored or renumbered
    with pytest.raises(Refused, match="reversed already"):  # one switch is taken back once
        back(store, EN, 3, "rel-4")
    # The cohort's own state revives nothing: only the rights decision coming back does, and then only
    # what the pointers name now (the later text was reversed away).
    withdraw(store, WORK, public=True)
    assert is_open(store, pin["en"]) and is_open(store, pin["fr"]) and not is_open(store, pin["later"])


def test_a_cohort_approved_under_other_rules_is_not_switched_on(store, world):
    _, pin = world
    put(store, cohort(EN, pin["en"], rule_revision="ng-federal-act-0"))
    with pytest.raises(Refused, match="ng-federal-act-0 are not the rules"):
        go(store, EN, 0, "rel-1")
    assert pointer(store, EN) is None and not is_open(store, pin["en"])
    put(store, cohort(EN, pin["en"], revision=2))  # approved again, under the rules in use
    assert go(store, EN, 0, "rel-1", revision=2)["generation"] == 1 and is_open(store, pin["en"])


def test_the_site_opens_dated_wording_and_coverage_for_one_language_and_closes_them_again(
    store, world, monkeypatch
):
    """AR04 on the interface: with the code's own switches on, nothing opens until a cohort is in use, and
    then for the editions it pins. Its neighbour, and what it does not pin, stay as they were."""
    client, pin = world
    monkeypatch.setattr("api.site.opened", SITE_OPENED)  # the site's own rule, not the fixture's
    monkeypatch.setattr("api.site.COVERAGE_STATEMENTS", True)
    site = client()

    def dated(language, day="2025-06-30"):
        return site.get(URL + "/text", params={"language": language, "as_of": day}).status_code

    def offered(pinned):
        body = site.get(URL + "/text", params={"version": pinned.version}).json()
        return body.get("dated_passages", False), body.get("coverage_statements", False)

    def compared():
        days = {"language": "en", "from": "2025-06-30", "to": "2025-11-01"}
        return site.get(URL + "/comparison", params=days)

    def coverage():
        return set(site.get(URL + "/legal-changes").json().get("coverage", {}))

    quoted = {"version": pin["en"].version, "anchor": pin["en"].anchor, "as_of": "2025-06-30"}
    assert (dated("en"), dated("fr"), compared().status_code) == (404, 404, 404)
    refused = site.get(URL + "/text", params={"language": "en", "as_of": "2030-01-01"})
    assert refused.status_code == 404 and "reason_code" not in refused.json()  # closed: no question told
    assert offered(pin["en"]) == (False, False) and coverage() == set()
    assert site.get(URL + "/passage", params=quoted).status_code == 404

    put(store, cohort(EN, pin["en"]), cohort(OTHER, pin["en"], capability="coverage_statements"))
    go(store, EN, 0, "rel-1")
    go(store, OTHER, 0, "rel-1")
    assert (dated("en"), dated("fr")) == (200, 404)
    assert offered(pin["en"]) == (True, True) and offered(pin["fr"]) == (False, False)
    assert coverage() == {"en"} and site.get(URL + "/passage", params=quoted).status_code == 200
    # The October edition is not in it: no wording for November, and one side only of a comparison.
    assert dated("en", "2025-11-01") == 404
    assert [side is None for side in compared().json()["sides"]] == [False, True]
    assert pin["later"].version not in compared().text

    put(store, cohort(EN, pin["en"], pin["later"], revision=2, edition="consolidated"))
    go(store, EN, 1, "rel-2", revision=2)
    assert dated("en", "2025-11-01") == 200 and compared().json()["verified"] is True
    back(store, EN, 2, "rel-3")
    assert dated("en", "2025-11-01") == 404 and dated("en") == 200
    withdraw(store, WORK)
    assert (dated("en"), dated("fr")) == (404, 404)


def test_a_version_whose_bytes_are_not_the_pinned_ones_is_not_opened(store, world):
    _, pin = world
    wrong = member(pin["en"]) | {"content_hash": "0" * 64}
    put(store, cohort(EN, pin["en"]) | {"members": [wrong]})
    with pytest.raises(Refused, match="not available as approved"):
        go(store, EN, 0, "rel-1")
    assert pointer(store, EN) is None
    with pytest.raises(Refused, match="revision 2 is not recorded"):
        go(store, EN, 0, "rel-1", revision=2)
    with pytest.raises(Refused, match="Name the release"):
        switch(store.engine, EN, revision=1, release=" ", expected_generation=0, by="Release Lead")
    with pytest.raises(Refused, match="Name the release"):
        reverse(store.engine, EN, release="rel-1", expected_generation=0, by=" ")


def test_an_interrupted_switch_restarts_replays_and_reverses_without_repeating(store, world, monkeypatch):
    """Q13-T3: interrupt twice, restart, replay the same release and reverse one cohort: unchanged IDs,
    kept history, no revived access, no repeated side effect."""
    _, pin = world
    put(store, cohort(EN, pin["en"]), cohort(FR, pin["fr"]))
    go(store, FR, 0, "rel-1")
    before, real, calls = identities(store), cohorts._log, []

    def interrupted(*args):
        calls.append(args)
        if len(calls) <= 2:
            raise ConnectionError("the run stopped here")
        return real(*args)

    monkeypatch.setattr(cohorts, "_log", interrupted)
    for _ in range(2):
        with pytest.raises(ConnectionError):
            go(store, EN, 0, "rel-1")
        assert pointer(store, EN) is None and not is_open(store, pin["en"])  # nothing half done
    assert go(store, EN, 0, "rel-1")["replayed"] is False
    again = go(store, EN, 0, "rel-1")  # the same release, replayed with the pointer it first saw
    assert again["replayed"] is True and again["generation"] == 1
    with pytest.raises(Refused, match="already moved"):
        go(store, EN, 1, "rel-1", revision=2)
    assert len(calls) == 3 and pointer(store, EN)["generation"] == 1
    assert back(store, EN, 1, "rel-2")["replayed"] is False
    assert back(store, EN, 1, "rel-2")["replayed"] is True  # replayed: reversed once
    assert pointer(store, EN) == {"revision": 1, "state": "reversed", "generation": 2}
    assert [e["action"] for e in cohorts.evidence(store.engine, EN)["log"]] == ["switch", "reverse"]
    assert identities(store) == before and not is_open(store, pin["en"]) and is_open(store, pin["fr"])


def test_what_is_served_after_a_switch_and_its_reversal_is_what_was_served_before(store, world):
    """Served destinations: the cohort tables are read by no public surface, so a switch and its
    reversal change no served answer, and a withheld record stays refused throughout."""
    client, pin = world
    put(store, cohort(EN, pin["en"]))
    withdraw(store, A)
    probes = {
        "record": URL, "text": URL + "/text", "changes": URL + "/legal-changes", "pinned": URL + "/text?language=fr",
        "denied": f"/sources/{A}", "unknown": "/sources/no-such-record",
    }  # fmt: skip

    def served():
        c = client()
        return {name: observed(c.get(path)) for name, path in probes.items()}

    first = served()
    assert first["record"]["status"] == 200 and first["record"]["ids"] and first["denied"]["status"] >= 400
    go(store, EN, 0, "rel-1")
    assert compare_destinations(first, served()) == {"passes": True, "blocking": [], "changed": [], "same": 6}
    back(store, EN, 1, "rel-2")
    assert compare_destinations(first, served())["passes"]
    withdraw(store, A, public=True)  # a denial lifted between two readings is never passed over
    assert compare_destinations(first, served())["blocking"] == [{"probe": "denied", "why": "access revived"}]


def test_a_comparison_refuses_revived_access_and_changed_identifiers():
    ok, gone = {"status": 200, "ids": ["id=a"], "body": "1"}, {"status": 410, "ids": [], "body": "2"}
    same = {"a": ok, "b": gone}
    assert compare_destinations(same, dict(same))["passes"]

    def why(after, **named):
        return [b["why"] for b in compare_destinations(same, after, **named)["blocking"]]

    assert why({"a": ok, "b": ok}) == ["access revived"]
    assert why({"a": ok, "b": ok}, expected=["b"]) == [
        "access revived"
    ]  # a changed answer is not an opened one
    assert compare_destinations(same, {"a": ok, "b": ok}, opens=["b"]) == {
        "passes": True, "blocking": [], "changed": ["b"], "same": 1,
    }  # fmt: skip
    renumbered = ok | {"ids": ["id=b"]}
    assert why({"a": renumbered, "b": gone}) == ["identifiers changed"]
    assert why({"a": renumbered, "b": gone}, expected=["a"]) == ["identifiers changed"]  # never expected
    assert why({"a": ok}) == ["no answer"]
    assert why({"a": gone, "b": gone}) == ["lost"]
    reworded = ok | {"body": "3"}
    assert why({"a": reworded, "b": gone}) == ["changed"]
    assert compare_destinations(same, {"a": reworded, "b": gone}, expected=["a"])["changed"] == ["a"]
    assert why({"a": ok, "b": gone, "c": ok}) == ["not compared"]
    # A refusal is its status: another body is the same refusal, another status is not.
    assert compare_destinations(same, {"a": ok, "b": gone | {"body": "9"}})["same"] == 2
    assert why({"a": ok, "b": gone | {"status": 404}}) == ["lost"]


def test_an_operator_records_switches_and_reverses_one_cohort_from_the_command_line(
    store, world, tmp_path, monkeypatch, capsys
):
    _, pin = world
    monkeypatch.setattr("api.store.engine_for", lambda *a, **k: store.engine)
    file = tmp_path / "cohort.json"
    file.write_text(json.dumps({"cohorts": [cohort(EN, pin["en"])]}))

    def run(*argv):
        code = cohorts.main(list(argv))
        said = capsys.readouterr()
        return code, json.loads(said.out) if code == 0 else said.err

    assert run("show", EN) == (1, f"Refused: {EN} is not recorded\n")
    assert run("stage", str(file)) == (0, {"added": 1, "unchanged": 0})
    code, shown = run("show", EN)
    assert code == 0 and shown["pointer"] is None and not is_open(store, pin["en"])
    act = (EN, "--release", "r1", "--by", "Release Lead", "--generation")
    code, moved = run("switch", *act, "0", "--revision", "1")
    assert code == 0 and moved["generation"] == 1 and is_open(store, pin["en"])
    code, why = run("reverse", *act, "0")  # a pointer the operator did not look at
    assert code == 1 and "at generation 1, not 0" in why and is_open(store, pin["en"])
    code, _ = run("reverse", *act, "1")
    assert code == 0 and not is_open(store, pin["en"])
    assert [e["action"] for e in run("show", EN)[1]["log"]] == ["switch", "reverse"]
