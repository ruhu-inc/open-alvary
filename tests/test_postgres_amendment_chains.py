"""Changes whose main law is missing, published and read (owner, 2027-01-01). Three made-up laws: the main
law, an earlier Act that put words into it, and a later Act that changes those words. Each may be missing."""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from test_amendment_chains import ACT as WB_EARLIER
from test_amendment_chains import REPLACED, TARGET, approve, main_law, people, propose
from test_editorial import world as world
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_legal_changes import WHEN, legal_events, rows
from test_postgres_legal_changes import store as store
from test_v1_text import publish_act

from api.v1 import create_v1_app
from operations import legal_changes

pytestmark = pytest.mark.postgres
MAIN, EARLIER, LATER = "ng-example-levies-act", "ng-example-levies-act-2019", "ng-example-levies-act-2024"
NAME = "Example Levies Act, Cap. 12"
NAMES = {
    MAIN: NAME,
    EARLIER: "Example Levies (Amendment) Act, 2019",
    LATER: "Example Levies (Amendment) Act, 2024",
}
TEXTS = {
    MAIN: ["1. This Act is about levies.", "2. The levy is payable monthly.", "3. Officers keep a book."],
    EARLIER: ["1. Section 2 of the principal Act is replaced.", "2. Section 3A is inserted after section 3."],
    LATER: ["1. Section 2 of the principal Act is amended.", "2. Section 3A(2) is replaced."],
}


def hold(store, *works):
    for work in works:
        units = [{"kind": "paragraph", "text": t} for t in [NAMES[work].upper(), *TEXTS[work]]]
        publish_act(store, units, work=work, title=NAMES[work], effective_from=date(2019, 4, 18))


def change(effect="words_amended", where="s. 2", put_in="sec_1", day="2024-02-06", **more):
    """A later Act's change to words the earlier Act put in, its main law named as cited."""
    event = {
        "type": "amended", "affected_work": None, "asserting_work": LATER, "scope": "explicit_nodes",
        "locators": [], "date_from": day, "precision": "day",
        "evidence": {"url": "https://example.org/levies-2024.pdf", "locator": "sec_1", "quote": None},
        "change": {"effect": effect, "asserting_citation": NAMES[LATER], "asserting_provision": "s. 1",
                   "affected_citation": NAME, "affected_provision": where, "amending_words": "Insert “serious”.",
                   "put_in_by": {"work": EARLIER, "locator": put_in, "provision": "s. " + put_in[-1]}, **more},
    }  # fmt: skip
    return f"evt_{uuid.uuid4()}", {"revision": 1, "status": "reviewed", "author": "a@example.org",
                                   "created_at": WHEN, "event": event}  # fmt: skip


def matched(item, **places):
    """The same change once its law is matched (workbench.law_links.resolved)."""
    key, head = item
    said = {k: v for k, v in head["event"]["change"].items() if k != "affected_provision"}
    if after := places.pop("insert_after", None):
        said["insert_after"] = after
    return key, {**head, "event": {**head["event"], "affected_work": MAIN, "change": said, **places}}


def publish(store, *items, held=(), **more):
    return legal_changes.publish(store.engine, dict(items), {}, {}, set(held), **more)


def read(store, tmp_path, work, **asked):
    answer = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(
        f"/sources/{work}/legal-changes", params=asked
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_change_to_a_law_not_here_is_told_on_the_earlier_act_and_names_it(store, tmp_path):
    hold(store, EARLIER, LATER)
    item = change()
    assert publish(store, item)["changes"]["added"] == 1
    assert legal_events(store) == {}  # no law here had it happen to its text
    page = read(store, tmp_path, EARLIER)
    (told,) = page["items"]
    assert (page["total"], page["total_direct"], page["total_on_words_put_in"]) == (1, 0, 1)
    assert (
        told["relation"] == "on_words_put_in" and told["amended_law"] == NAME and told["affected"] == "s. 2"
    )
    assert "amended_work_id" not in told and told["put_in_by_provision"] == "s. 1" and told["texts"] == []
    assert told["amending_work_id"] == LATER and told["amending_words"] == "Insert “serious”."
    assert read(store, tmp_path, EARLIER, locator="sec_2")["items"] == []
    # The earlier Act's own section did not change: a read of it is not qualified, and its summary says so.
    source = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/sources/{EARLIER}").json()
    assert "changes_summary" not in source and source["changes_to_words_put_in"] == 1


def test_a_change_is_one_row_on_both_laws_once_the_main_law_is_added(store, tmp_path):
    hold(store, EARLIER, LATER)
    item = change()
    publish(store, item)
    hold(store, MAIN)
    both = matched(item, locators=["sec_2"])
    report = publish(store, both, answers={item[0]: {}})
    assert report["changes"]["updated"] == 1 and set(rows(store)) == {item[0]} == set(legal_events(store))
    (away,) = read(store, tmp_path, EARLIER)["items"]
    (own,) = read(store, tmp_path, MAIN)["items"]
    assert away["event_id"] == own["event_id"] == item[0]
    assert (away["relation"], own["relation"]) == ("on_words_put_in", "direct")
    assert away["amended_work_id"] == MAIN and away["amended_law"] == NAME and away["affected"] == "s. 2"
    assert own["put_in_by_work_id"] == EARLIER and own["put_in_by_provision"] == "s. 1"
    assert "total_direct" not in read(store, tmp_path, MAIN)
    # The match undone: the same change, by its id, on the earlier Act alone. Its event is withdrawn elsewhere.
    publish(store, item)
    assert read(store, tmp_path, MAIN)["items"] == []
    assert [x["event_id"] for x in read(store, tmp_path, EARLIER)["items"]] == [item[0]]


@pytest.mark.parametrize("missing", [MAIN, EARLIER, LATER])
def test_each_law_missing_in_turn_and_added_later(store, tmp_path, missing):
    present = [w for w in (MAIN, EARLIER, LATER) if w != missing]
    hold(store, *present)
    item = change() if missing == MAIN else matched(change(), locators=["sec_2"])
    publish(store, item)
    if missing == EARLIER:
        (own,) = read(store, tmp_path, MAIN)["items"]
        assert "put_in_by_work_id" not in own  # an Act not public is not named
    else:
        (away,) = read(store, tmp_path, EARLIER)["items"]
        assert away["amending_work_id"] == (None if missing == LATER else LATER)
        assert away["amending_citation"] == NAMES[LATER]
    hold(store, missing)
    publish(store, matched(item, locators=["sec_2"]) if missing == MAIN else item)
    (own,), (away,) = read(store, tmp_path, MAIN)["items"], read(store, tmp_path, EARLIER)["items"]
    assert own["event_id"] == away["event_id"] and own["put_in_by_work_id"] == EARLIER
    assert own["amending_work_id"] == away["amending_work_id"] == LATER


def test_a_section_put_in_later_and_then_replaced_is_published_in_order(store, tmp_path):
    """Case 5: s. 3A(2) is in no text of the main law; a recorded change put s. 3A in."""
    hold(store, MAIN, EARLIER, LATER)
    put = matched(change("inserted", None, "sec_2", "2019-04-18", inserted=["s. 3A"]), insert_after="sec_3")
    put[1]["event"]["asserting_work"] = EARLIER
    put[1]["event"]["change"] |= {"asserting_citation": NAMES[EARLIER], "put_in_by": None}
    replaced = change("substituted", "s. 3A(2)", "sec_2")
    replaced[1]["event"]["affected_work"] = MAIN
    report = publish(store, put, replaced)
    assert report["quarantined"] == [] and report["changes"]["added"] == 2
    newest, oldest = read(store, tmp_path, MAIN)["items"]
    assert newest["affected"] == "s. 3A(2)" and oldest["inserted"] == ["s. 3A"]
    # A reader of s. 3, after which it stands, is told of both.
    assert len(read(store, tmp_path, MAIN, locator="sec_3")["items"]) == 2
    anchor = next(n.id for n in store.load().structure if n.locator == "sec_3")  # the main law's alone
    told = TestClient(create_v1_app(store, tmp_path, lambda: [])).get(f"/anchors/{anchor}").json()
    said = " ".join(c["statement"] for c in told["unapplied_changes"])
    assert "S. 3A(2) was substituted by" in said and "S. 3A was inserted after s. 3 by" in said


def test_a_main_law_held_and_not_public_is_named_and_a_withheld_one_is_not(store, tmp_path):
    hold(store, EARLIER, LATER)
    item = matched(change(), locators=["sec_2"])
    item[1]["event"]["change"].pop("affected_citation")
    publish(store, item, titles={MAIN: NAME})
    (told,) = read(store, tmp_path, EARLIER)["items"]
    assert told["amended_law"] == NAME and told["affected"] == "s. 2" and "amended_work_id" not in told
    report = publish(store, item, titles={MAIN: NAME}, unnamed={MAIN})
    assert report["held"] == 1 and rows(store) == {}


def test_a_typed_name_that_may_be_a_withheld_record_waits_for_a_person(store):
    hold(store, EARLIER, LATER)
    withheld = {"titles": {MAIN: "The Example Levies Act, 1991"}, "unnamed": {MAIN}}
    report = publish(store, change(), **withheld)
    assert rows(store) == {} and "a person checks it" in report["quarantined"][0]["reason"]


def test_a_withheld_earlier_act_has_no_row_and_is_not_named_by_the_main_law(store, tmp_path):
    hold(store, MAIN, EARLIER, LATER)
    assert publish(store, change(), held=[EARLIER])["waiting"] == 1
    publish(store, matched(change(), locators=["sec_2"]), held=[EARLIER])
    (own,) = read(store, tmp_path, MAIN)["items"]
    assert "put_in_by_work_id" not in own and "put_in_by_provision" not in own


def test_a_main_law_that_left_public_view_takes_its_change_with_it_at_once(store, tmp_path):
    hold(store, MAIN, EARLIER, LATER)
    publish(store, matched(change(), locators=["sec_2"]))
    corpus = store.load()
    rights = next(r for r in corpus.rights if r.source_id == MAIN)
    corpus.rights[corpus.rights.index(rights)] = rights.model_copy(update={"metadata_public": False})
    store.save(corpus)
    assert read(store, tmp_path, EARLIER)["items"] == []


def test_the_migration_refuses_to_lose_these_changes_and_undoes_cleanly_without_them(store, pg_engine):
    from alembic import command
    from alembic.config import Config

    def back():
        config = Config("alembic.ini")
        with pg_engine.begin() as conn:
            config.attributes["connection"] = conn
            command.downgrade(config, "0097")

    hold(store, EARLIER, LATER)
    publish(store, change())
    with pytest.raises(RuntimeError, match="would be lost"):
        back()
    publish(store)
    back()
    migrate(pg_engine)
    assert publish(store, change())["changes"]["added"] == 1


def test_the_page_lists_the_change_and_counts_no_edition_by_it(store, tmp_path):
    from api.site import create_site_app

    hold(store, EARLIER, LATER)
    publish(store, change())
    page = TestClient(create_site_app(store, tmp_path)).get(f"/sources/{EARLIER}/legal-changes").json()
    assert [i["relation"] for i in page["items"]] == ["on_words_put_in"] and page["version_summaries"] == []


def test_from_the_workbenchs_form_to_the_reader_and_back_when_a_match_is_undone(store, world, tmp_path):  # noqa: F811
    """One change through both halves: proposed and reviewed in the workbench, published, its law added and
    matched by two accounts, published again, then the match undone."""
    from operations.publish import publish_legal_changes

    reviewer, approver, _ = people(world)
    event_id = propose(reviewer, [REPLACED]).json()["added"][0]
    assert publish_legal_changes(world[0], store, [])["changes"]["added"] == 0  # a proposal is not told
    approve(approver)
    for work in (WB_EARLIER, TARGET):
        NAMES[work], TEXTS[work] = f"Example {work}", TEXTS[MAIN]
    hold(store, WB_EARLIER)
    assert publish_legal_changes(world[0], store, [])["changes"]["added"] == 1
    (told,) = read(store, tmp_path, WB_EARLIER)["items"]
    assert (
        told["event_id"] == event_id and told["relation"] == "on_words_put_in" and told["affected"] == "s. 2"
    )

    world = (world[0], main_law(tmp_path))  # the main law is added to the workbench, and is public
    hold(store, TARGET)
    reviewer, approver, _ = people(world)
    (law,) = reviewer.get("/api/law-links").json()["laws"]
    asked = {"key": law["key"], "action": "match", "expected_revision": 0, "document": TARGET}
    places = {event_id: {"locator": "sec_2"}}
    assert reviewer.post("/api/law-links", json=asked | {"sections": places}).is_success
    publish_legal_changes(world[0], store, [])
    assert read(store, tmp_path, TARGET)["items"] == []  # one account's match is not told
    done = approver.post("/api/law-links", json=asked | {"status": "reviewed", "expected_revision": 1})
    assert done.is_success, done.text
    publish_legal_changes(world[0], store, [])
    (own,), (away,) = (read(store, tmp_path, w)["items"] for w in (TARGET, WB_EARLIER))
    assert own["event_id"] == away["event_id"] == event_id and away["amended_work_id"] == TARGET
    assert own["texts"][0]["in_this_text"] == "unknown"  # asked of this text, and not answered yet

    undo = {"key": law["key"], "action": "undo", "expected_revision": 2, "comment": "another law"}
    assert approver.post("/api/law-links", json=undo).is_success
    publish_legal_changes(world[0], store, [])
    assert read(store, tmp_path, TARGET)["items"] == []
    assert [i["event_id"] for i in read(store, tmp_path, WB_EARLIER)["items"]] == [event_id]
