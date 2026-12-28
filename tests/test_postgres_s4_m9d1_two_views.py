"""S4 (M9d-1), one event, two views (GRF-11, GRF-T11) on PostgreSQL.

A link between two records ("A amends B") and the reviewed changes A made to B's words are two views of
the same reviewed facts. The record page's list ties them: a link says how many reviewed changes it
restates and which parts they reach. The tie is the reviewed event itself (its id), never a title, a
citation or a hash: a change that names its amending law only by citation is tied to nothing. It is
worked out from the reviewed rows at each read and never stored, so a correction, a replay or a missed
run cannot leave one view saying what the other no longer does. A link is its own reviewed fact: when
every change behind it goes, the link stays and the publishing run lists it for another look.
"""

import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_v1_text import WORK, publish_act

from api.site import create_site_app
from api.store import Store
from operations import legal_changes
from schema.models import Amendment, RightsRecord

pytestmark = pytest.mark.postgres
WHEN = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
LATER, OTHER = "ng-example-amendment-act-2024", "ng-other-act-2025"
UNITS = [
    {"kind": "heading", "text": "EXAMPLE ACT, 2023"},
    {"kind": "paragraph", "text": "1. The Fund shall lend to students.", "notes": ["Loans"]},
    {"kind": "paragraph", "text": "2. The levy is payable monthly.", "notes": ["Levy"]},
    {"kind": "paragraph", "text": "3. The Board reports each year.", "notes": ["Reports"]},
    {"kind": "paragraph", "text": "4. The Minister may make regulations.", "notes": ["Regulations"]},
]


@pytest.fixture
def store(pg_engine, monkeypatch):
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    migrate(pg_engine)
    return Store(pg_engine)


def link(newer, kind, older):
    return Amendment(
        id=f"link-{newer}-{kind}-{older}", source_id=newer, target_source_id=older, kind=kind,
        evidence_url=f"https://www.nass.gov.ng/{newer}.pdf", verified=True,
    )  # fmt: skip


def laws(store, *links, hidden=()):
    """The Example Act with its text, two later laws as records, and the links given."""
    publish_act(store, UNITS, effective_from=date(2023, 6, 12))
    corpus = store.load()
    first = next(s for s in corpus.sources if s.id == WORK)
    for work, title in ((LATER, "Example (Amendment) Act, 2024"), (OTHER, "Other Act, 2025")):
        corpus.sources.append(first.model_copy(update={"id": work, "title": title, "citation": title}))
        corpus.rights.append(
            RightsRecord(
                id=f"rights-{work}",
                source_id=work,
                metadata_public=work not in hidden,
                metadata_basis="Independently authored catalogue entry",
            )
        )
    corpus.amendments.extend(links)
    store.save(corpus)


def event(
    effect, locators=("sec_2",), *, by=LATER, of=WORK, date_from="2024-03-01", supersedes=None, **change
):
    body = {
        "type": "repealed" if effect == "repealed" else "amended", "affected_work": of, "asserting_work": by,
        "scope": "explicit_nodes" if locators else "whole", "locators": list(locators), "date_from": date_from,
        "precision": "day",
        "evidence": {"url": "https://www.nass.gov.ng/amendment-act-2024.pdf", "locator": None, "quote": None},
        "change": {"effect": effect, "asserting_citation": "Example (Amendment) Act, 2024",
                   "asserting_provision": "s. 3", **change},
    }  # fmt: skip
    if supersedes:
        body["supersedes"] = supersedes
    return f"evt_{uuid.uuid4()}", {
        "revision": 1, "status": "reviewed", "author": "a@example.org", "created_at": WHEN, "event": body
    }  # fmt: skip


def record(store, *items):
    report = legal_changes.publish(store.engine, dict(items), {}, {}, set(), answers={})
    assert not report["quarantined"], report
    return report


def listed(store, tmp_path, work, which="links"):
    site = TestClient(create_site_app(store, tmp_path))
    answer = site.get(f"/sources/{work}/relationships", params={"list": which})
    assert answer.status_code == 200, answer.text
    return {(i["kind"], i["source_id"]): i for i in answer.json()["items"]}


def test_a_link_says_which_reviewed_changes_it_restates_from_both_records(store, tmp_path):
    laws(store, link(LATER, "amends", WORK))
    one = event("substituted", ("sec_1", "sec_2", "sec_3"))  # one event, three provisions
    record(store, one)
    seen = listed(store, tmp_path, WORK)[("amended_by", LATER)]
    assert seen["effects"] == {
        "changes": 1, "whole": False, "parts": ["sec_1", "sec_2", "sec_3"], "dates_differ": False
    }  # fmt: skip
    assert "sec_4" not in seen["effects"]["parts"]  # the neighbouring provision is untouched
    # The same from the amending law's page, and on the record page's first read.
    assert listed(store, tmp_path, LATER)[("amends", WORK)]["effects"] == seen["effects"]
    whole = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/relationships").json()
    assert [i["effects"] for i in whole["items"] if i["kind"] == "amended_by"] == [seen["effects"]]
    assert one[0] not in str(whole)  # the event's id is a private key of the tie, never shown here
    # The developer API's link is as it was: the tie is the website's.
    from api.v1 import create_v1_app

    api = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/sources/{WORK}/relationships").json()
    assert api["items"] and all("effects" not in i for i in api["items"])


def test_a_correction_moves_both_views_once_however_often_it_is_replayed(store, tmp_path):
    laws(store, link(LATER, "amends", WORK))
    first = event("substituted", ("sec_1", "sec_2", "sec_3"))
    record(store, first)
    corrected = event("substituted", ("sec_1", "sec_2"), supersedes=first[0], date_from="2024-04-01")
    # The correction arrives without the run between (a missed notification), then twice more.
    for _ in range(3):
        report = record(store, first, corrected)
        seen = listed(store, tmp_path, WORK)[("amended_by", LATER)]["effects"]
        assert seen == {"changes": 1, "whole": False, "parts": ["sec_1", "sec_2"], "dates_differ": False}
        assert report["links_to_recheck"] == []
    site = TestClient(create_site_app(store, tmp_path))
    changes = site.get(f"/sources/{WORK}/legal-changes").json()
    assert changes["total"] == 1 and not changes["items"][0]["superseded_by"]  # as it now stands (AR25)
    # The history keeps the corrected change, marked superseded, never doubled.
    from api.v1 import create_v1_app

    api = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/sources/{WORK}/legal-changes").json()
    assert api["total"] == 2
    assert sorted(bool(c.get("superseded_by")) for c in api["items"]) == [False, True]


def test_when_every_change_behind_a_link_goes_the_link_stays_and_is_listed_for_another_look(store, tmp_path):
    laws(store, link(LATER, "amends", WORK), link(OTHER, "amends", WORK))
    mine, theirs = event("words_amended", ("sec_2",)), event("inserted", (), by=OTHER, inserted=["s. 2A"],
                                                             insert_after="sec_2")  # fmt: skip
    assert record(store, mine, theirs)["links_to_recheck"] == []
    report = record(store, theirs)  # the first event is no longer reviewed
    assert report["links_to_recheck"] == [
        {"link": f"link-{LATER}-amends-{WORK}", "source": LATER, "target": WORK, "reason": "no reviewed change is left behind it"}
    ]  # fmt: skip
    seen = listed(store, tmp_path, WORK)
    assert "effects" not in seen[("amended_by", LATER)]  # the link is its own reviewed fact and stays
    assert seen[("amended_by", OTHER)]["effects"] == {
        "changes": 1, "whole": False, "parts": ["sec_2"], "dates_differ": False
    }  # fmt: skip
    assert record(store, theirs)["links_to_recheck"] == []  # told once, not at every run after


def test_a_change_is_tied_only_through_its_reviewed_event_never_by_a_name(store, tmp_path):
    laws(store, link(LATER, "amends", WORK), link(OTHER, "repeals", WORK))
    by_citation = event("substituted", ("sec_1",), by=None)  # names its amending law by citation alone
    by_unheld = event("substituted", ("sec_3",), by="ng-not-in-the-catalogue-2024")
    record(store, by_citation, by_unheld)
    seen = listed(store, tmp_path, WORK)
    assert "effects" not in seen[("amended_by", LATER)] and "effects" not in seen[("repealed_by", OTHER)]


def test_a_repeal_of_a_part_is_behind_either_link_and_a_repeal_of_the_whole_only_behind_a_repeal(
    store, tmp_path
):
    laws(store, link(LATER, "amends", WORK), link(LATER, "repeals", WORK), link(OTHER, "amends", WORK))
    part = event("repealed", ("sec_4",))
    whole = event("repealed", (), by=OTHER, date_from="2025-01-01")
    record(store, part, whole)
    seen = listed(store, tmp_path, WORK)
    partial = {"changes": 1, "whole": False, "parts": ["sec_4"], "dates_differ": False}
    assert seen[("amended_by", LATER)]["effects"] == seen[("repealed_by", LATER)]["effects"] == partial
    assert "effects" not in seen[("amended_by", OTHER)]  # a whole repeal is no amendment of its words


def test_two_laws_that_amend_each_other_keep_their_own_changes(store, tmp_path):
    laws(store, link(LATER, "amends", WORK), link(WORK, "amends", LATER))
    record(store, event("substituted", ("sec_1",)))
    assert listed(store, tmp_path, WORK)[("amended_by", LATER)]["effects"]["changes"] == 1
    assert "effects" not in listed(store, tmp_path, WORK)[("amends", LATER)]
    assert "effects" not in listed(store, tmp_path, LATER)[("amended_by", WORK)]


def test_two_reviewed_dates_for_one_change_are_shown_as_differing_never_as_one(store, tmp_path):
    laws(store, link(LATER, "amends", WORK))
    record(store, event("substituted", ("sec_2",)), event("substituted", ("sec_2",), date_from="2024-09-01"))
    seen = listed(store, tmp_path, WORK)[("amended_by", LATER)]["effects"]
    assert seen == {"changes": 2, "whole": False, "parts": ["sec_2"], "dates_differ": True}


def test_a_link_to_a_record_out_of_public_view_shows_nothing_of_its_changes(store, tmp_path):
    laws(store, link(LATER, "amends", WORK), hidden=(LATER,))
    record(store, event("substituted", ("sec_2",)))
    assert listed(store, tmp_path, WORK) == {}
    page = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/relationships")
    assert page.json()["total"] == 0 and LATER not in page.text


def test_an_amendment_is_not_behind_a_link_that_says_repeals(store, tmp_path):
    laws(store, link(LATER, "repeals", WORK))
    record(store, event("substituted", ("sec_2",)))
    assert "effects" not in listed(store, tmp_path, WORK)[("repealed_by", LATER)]


def test_a_partial_repeal_and_two_dates_that_disagree_stay_in_their_own_parts(store, tmp_path):
    """GRF-T11: one provision repealed is not the law repealed, from either record; and two reviewed dates
    are both told, never one chosen."""
    laws(store, link(LATER, "amends", WORK), link(LATER, "cites", WORK), link(WORK, "cites", LATER))
    gone = event("repealed", ("sec_3",))
    one, other_date = event("substituted"), event("substituted", date_from="2025-01-01")
    record(store, gone, one, other_date)
    for work, kind in ((WORK, "amended_by"), (LATER, "amends")):
        links = listed(store, tmp_path, work)
        other = LATER if work == WORK else WORK
        assert links[(kind, other)]["effects"] == {
            "changes": 3, "whole": False, "parts": ["sec_2", "sec_3"], "dates_differ": True
        }  # fmt: skip
        # The two cite each other: a loop that is as it should be, read one step at a time.
        assert ("cites", other) in links and ("cited_by", other) in links
        assert not {"repeals", "repealed_by"} & {k for k, _ in links}
    changes = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{WORK}/legal-changes").json()
    assert sorted(c["effective_from"] for c in changes["items"]) == ["2024-03-01", "2024-03-01", "2025-01-01"]
    assert "sec_4" not in str(changes)


def test_when_an_id_turns_out_to_be_two_laws_nothing_is_told_of_the_wrong_one(store, tmp_path):
    """GRF-T11, an alias split: a workbench ID published as one law is found to be another. The change
    leaves the first, and is told of the second only once it is reviewed as that law's."""
    laws(store, link(LATER, "amends", WORK), link(LATER, "amends", OTHER))
    wrong = event("substituted", (), of="wb-example")

    def publish(aliases, *items):
        return legal_changes.publish(store.engine, dict(items), {}, aliases, set(), answers={})

    publish({"wb-example": WORK}, wrong)
    assert "effects" in listed(store, tmp_path, WORK)[("amended_by", LATER)]
    for _ in range(2):
        report = publish({"wb-example": OTHER}, wrong)
        assert [q["event_id"] for q in report["quarantined"]] == [wrong[0]]  # an event keeps its law
        for work in (WORK, OTHER):
            assert "effects" not in listed(store, tmp_path, work)[("amended_by", LATER)]
    right = event("substituted", (), of="wb-example")
    publish({"wb-example": OTHER}, right)
    assert "effects" in listed(store, tmp_path, OTHER)[("amended_by", LATER)]
    assert "effects" not in listed(store, tmp_path, WORK)[("amended_by", LATER)]
