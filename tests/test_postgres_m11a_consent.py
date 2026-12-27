"""M11a (M11-T2, and the cards and coverage where they are served): a catalogue search becomes a monitor
only after the person has read what the monitor keeps, drops and matches; and its words stay out of logs."""

import logging
import unicodedata
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_watches import BASE, Mailer, change, digests_at, grant, person
from test_postgres_watches import world as world

from accounts.store import AccountError
from changes import cards, worker
from changes.watches import KEYWORD_LIMIT, KINDS, SEARCH_MATCHING, SEARCH_STARTS, from_search

pytestmark = pytest.mark.postgres


def refused(work):
    with pytest.raises(AccountError) as error:
        work()
    return error.value


def test_a_search_becomes_filters_and_what_a_monitor_cannot_keep_is_named_and_kept_nowhere(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    change(store, "Access to public records.")
    search = {
        "q": "Freedom Information",
        "jurisdiction": "ng",
        "type": "act",
        "year": "2011",
        "access": "open",
    }
    found = watches.convert(owner, organisation, search, BASE)
    assert found["filters"] == {
        "jurisdiction": ["ng"],
        "work": [],
        "type": list(KINDS),
        "class": ["act"],
        "language": [],
        "q": "Freedom Information",
    }  # fmt: skip  (the kinds are written out: a kind added later is not added to it)
    assert found["dropped"] == [
        {"filter": "year", "label": "Year", "value": "2011"},
        {"filter": "access", "label": "Text", "value": "open"},
    ]
    assert (found["matching"], found["starts"], found["keyword_limit"]) == (
        SEARCH_MATCHING,
        SEARCH_STARTS,
        200,
    )
    assert [e["work"]["id"] for e in found["events"]] == ["ng-foi-act-2011"]
    assert found["coverage"]["wording"] == cards.POSITIVE
    assert [s["id"] for s in found["coverage"]["status"]] == ["ng"]
    # Saved as shown: the monitor holds what was kept, and the year and the text filter are nowhere.
    saved = watches.create(owner, organisation, {"name": "FOI", "filters": found["filters"]})
    assert saved["filters"] == found["filters"]
    with accounts.engine.connect() as conn:
        stored = conn.execute(
            text(f"SELECT CAST(filters AS text) FROM {accounts._t(conn, 'watch')}")
        ).scalar()
        audit = " ".join(
            str(row) for row in conn.execute(text(f"SELECT * FROM {accounts._t(conn, 'audit_event')}"))
        )
    assert "2011" not in stored and "year" not in stored and "access" not in stored
    assert "Freedom Information" not in audit


def test_a_monitor_matches_fewer_words_than_a_search_and_says_so(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    change(store, "Access to public records.")
    # Words in the record's title or citation, or in the change's summary, match: whole words only.
    for words, matched in (
        ("freedom", True),
        ("FREEDOM information", True),
        ("information act", True),
        ("free", False),  # not a whole word
        ("freedom ibirego", False),  # every word must be there, whatever its language
        ("whistleblower", False),  # a word a full-text search could find in the body only
    ):
        found = watches.convert(owner, organisation, {"q": words, "jurisdiction": "ng"}, BASE)
        assert bool(found["events"]) == matched, words
        assert found["coverage"]["wording"] == (cards.POSITIVE if matched else cards.UNCHECKED)
        assert found["matching"] == SEARCH_MATCHING
    # Accents: one spelling however it was typed.
    typed = unicodedata.normalize("NFD", "Liberté d'accès")
    assert watches.convert(owner, organisation, {"q": typed}, BASE)["filters"]["q"] == "Liberté d'accès"


def test_nothing_is_cut_to_fit_and_a_search_with_nothing_to_keep_is_refused(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    exact = "a" * KEYWORD_LIMIT
    assert watches.convert(owner, organisation, {"q": exact}, BASE)["filters"]["q"] == exact
    long = refused(lambda: watches.convert(owner, organisation, {"q": exact + "b"}, BASE))
    assert (long.code, long.status) == ("keyword_too_long", 400) and "nothing is cut off" in long.message
    for search in ({"year": "2011"}, {"access": "open", "status": "in_force"}, {"q": "   "}, {}):
        empty = refused(lambda search=search: watches.convert(owner, organisation, search, BASE))
        assert empty.code == "nothing_to_monitor"
    for search in (None, [], {"q": 5}, {"sort": "newest", "q": "x"}, {"jurisdiction": ["ng"]}):
        assert refused(lambda search=search: from_search(search)).code == "invalid_input"
    # What a monitor could never match is refused as any monitor's filters are.
    assert refused(lambda: watches.convert(owner, organisation, {"jurisdiction": "ke"}, BASE)).code == (
        "invalid_filter"
    )
    with accounts.engine.connect() as conn:
        assert conn.scalar(text(f"SELECT count(*) FROM {accounts._t(conn, 'watch')}")) == 0


def test_a_monitor_starts_when_it_is_saved_not_when_it_was_previewed(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    worker.match(accounts)
    found = watches.convert(owner, organisation, {"q": "freedom", "jurisdiction": "ng"}, BASE)
    change(store, "Changed between the preview and the save.")
    saved = watches.create(owner, organisation, {"name": "FOI", "filters": found["filters"]})
    assert worker.match(accounts) == 0  # recorded before the monitor started
    assert watches.inbox(owner, organisation, BASE)["items"] == []
    change(store, "Changed after the save.")
    assert worker.match(accounts) == 1
    inbox = watches.inbox(owner, organisation, BASE)
    [item] = inbox["items"]
    assert item["watch"]["id"] == saved["id"] and item["event"]["summary"]
    # Each match carries its card, and the inbox says what its list may be taken to mean.
    assert item["event"]["card"] == cards.card({k: v for k, v in item["event"].items() if k != "card"})
    assert item["event"]["card"]["dates"][0]["label"] == "Recorded by Open Alvary"
    assert inbox["coverage"]["wording"] == cards.POSITIVE
    assert {s["state"] for s in inbox["coverage"]["status"]} == {"unavailable"}


def test_a_member_who_left_can_neither_preview_nor_save(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    grant(accounts, organisation, "team")
    colleague, _ = person(accounts, "chidi")
    accounts.accept_invitation(
        colleague, accounts.invite(owner, organisation, "chidi@example.org", "developer")
    )
    found = watches.convert(colleague, organisation, {"q": "freedom"}, BASE)
    members = {m["display_name"]: m["id"] for m in accounts.members(owner, organisation)["members"]}
    accounts.remove_member(owner, organisation, members["Chidi"])
    assert refused(lambda: watches.convert(colleague, organisation, {"q": "freedom"}, BASE)).status in (
        403,
        404,
    )
    assert refused(
        lambda: watches.create(colleague, organisation, {"name": "Mine", "filters": found["filters"]})
    ).status in (403, 404)


def test_a_monitor_s_words_and_name_stay_out_of_logs_and_out_of_the_email_s_subject(world, caplog):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    caplog.set_level(logging.DEBUG)
    worker.match(accounts)
    found = watches.convert(owner, organisation, {"q": "Freedom", "jurisdiction": "ng", "year": "2011"}, BASE)
    watches.create(
        owner, organisation, {"name": "Whistleblower matter", "filters": found["filters"], "email": "weekly"}
    )
    change(store, "A new summary.")
    assert worker.match(accounts) == 1
    mailer = Mailer()
    assert digests_at(accounts, mailer, datetime.now(UTC) + timedelta(days=8)) == 1
    [message] = mailer.sent
    assert "Whistleblower" not in message.subject and "Freedom" not in message.subject
    assert "Whistleblower matter" in message.text  # in the email itself, which only its reader sees
    refused(lambda: watches.convert(owner, organisation, {"q": "Privileged " * 30}, BASE))
    logged = caplog.text
    assert "Whistleblower" not in logged and "Privileged" not in logged
    assert "Freedom" not in logged and "2011" not in logged


def test_the_website_s_changes_carry_cards_and_the_api_s_do_not(world, tmp_path):
    store, accounts, watches = world
    change(store, "A new summary.")
    from api.main import create_app
    from api.site import create_site_app

    # The site's own app is served under /site/v1 (api.service mounts it there).
    site = TestClient(create_site_app(store, tmp_path)).get("/changes/recent").json()["events"]
    api = TestClient(create_app(store=store)).get("/changes/recent").json()["events"]
    assert site and len(site) == len(api)
    assert all("card" not in event for event in api)
    assert [{k: v for k, v in e.items() if k != "card"} for e in site] == api
    corrected = next(e for e in site if e["event_type"] == "metadata_corrected")
    assert corrected["card"]["lines"] == [{"label": "Fields corrected", "value": "Summary"}]
    assert "A new summary." not in str(corrected["card"])
