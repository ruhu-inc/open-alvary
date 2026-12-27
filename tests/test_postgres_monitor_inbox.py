"""The inbox a page at a time, catching up after a pause, the status email and what stands in the way of a
match (M11, SUB-03 to SUB-05)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_watches import (  # noqa: F401
    BASE,
    NIGERIA,
    Mailer,
    change,
    digests_at,
    grant,
    person,
    world,
)

from accounts.store import AccountError
from changes import cards, worker
from changes import watches as monitors

pytestmark = pytest.mark.postgres


def summaries(page):
    return [i["event"]["event_id"] for i in page["items"]]


def paused_since(accounts, watch_id, ago):
    with accounts.engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'watch')} SET paused_at = statement_timestamp()"
                " - make_interval(secs => :s) WHERE id = :w"
            ),
            {"s": ago.total_seconds(), "w": watch_id},
        )


def set_state(watches, owner, organisation, watch, state, **more):
    now = next(w for w in watches.listing(owner, organisation)["watches"] if w["id"] == watch["id"])
    return watches.update(
        owner, organisation, watch["id"], {"revision": now["revision"], "state": state, **more}, None
    )


def test_the_inbox_is_read_a_page_at_a_time_and_tells_each_change_once(world):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watches.create(owner, organisation, {"name": "One", "filters": NIGERIA})
    watches.create(owner, organisation, {"name": "Two", "filters": NIGERIA})
    for n in range(5):
        change(store, f"Change {n}.")
        worker.match(accounts)
    whole = watches.inbox(owner, organisation, BASE)
    assert len(whole["items"]) == 5 and whole["next"] is None
    pages, before = [], None
    while True:
        page = watches.inbox(owner, organisation, BASE, limit=2, before=before)
        pages.append(summaries(page))
        before = page["next"]
        if before is None:
            break
    assert [len(p) for p in pages] == [2, 2, 1]
    assert [e for p in pages for e in p] == summaries(whole)
    for bad in ("x", "2026-01-01T00:00:00~inb_x", "~"):
        with pytest.raises(AccountError):
            watches.inbox(owner, organisation, BASE, before=bad)


def test_a_resumed_monitor_catches_up_only_when_asked_and_for_seven_days_at_most(world, monkeypatch):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    quiet = watches.create(owner, organisation, {"name": "Quiet", "filters": NIGERIA})
    asked = watches.create(owner, organisation, {"name": "Asked", "filters": NIGERIA})
    worker.match(accounts)
    for w in (quiet, asked):
        set_state(watches, owner, organisation, w, "paused")
    change(store, "While paused.")
    assert worker.match(accounts) == 0
    set_state(watches, owner, organisation, quiet, "active")
    set_state(watches, owner, organisation, asked, "active", catch_up=True)
    shown = {w["name"]: w["catching_up"] for w in watches.listing(owner, organisation)["watches"]}
    assert shown == {"Quiet": False, "Asked": True}
    assert watches.inbox(owner, organisation, BASE)["delivery"]["catching_up"] == 1
    assert worker.match(accounts) == 1
    [item] = watches.inbox(owner, organisation, BASE)["items"]
    assert item["watch"]["id"] == asked["id"]
    assert not any(w["catching_up"] for w in watches.listing(owner, organisation)["watches"])
    assert worker.match(accounts) == 0  # told once
    # What was recorded before the window is not told, however long the pause.
    set_state(watches, owner, organisation, asked, "paused")
    change(store, "Too long ago.")
    worker.match(accounts)
    paused_since(accounts, asked["id"], timedelta(days=30))
    monkeypatch.setattr(monitors, "CATCH_UP", timedelta(0))
    set_state(watches, owner, organisation, asked, "active", catch_up=True)
    assert worker.match(accounts) == 0


def test_an_older_copy_of_a_change_is_not_told_again_on_a_later_page(world):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watches.create(owner, organisation, {"name": "Always", "filters": NIGERIA})
    late = watches.create(owner, organisation, {"name": "Late", "filters": NIGERIA})
    set_state(watches, owner, organisation, late, "paused")
    for n in range(3):
        change(store, f"Change {n}.")
        worker.match(accounts)
    # Caught up afterwards: its copies are the newest, and stand before the ones told first.
    set_state(watches, owner, organisation, late, "active", catch_up=True)
    assert worker.match(accounts) == 3
    seen, before = [], None
    for _ in range(4):
        page = watches.inbox(owner, organisation, BASE, limit=1, before=before)
        seen += summaries(page)
        before = page["next"]
        if before is None:
            break
    assert len(seen) == len(set(seen)) == 3
    listed = watches.listing(owner, organisation)
    assert listed["unread"] == 3 and {w["unread"] for w in listed["watches"]} == {3}


def test_a_catch_up_goes_on_where_a_run_stopped(world, monkeypatch):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watch = watches.create(owner, organisation, {"name": "Asked", "filters": NIGERIA})
    worker.match(accounts)
    set_state(watches, owner, organisation, watch, "paused")
    for n in range(4):
        change(store, f"Change {n}.")
    worker.match(accounts)
    set_state(watches, owner, organisation, watch, "active", catch_up=True)
    monkeypatch.setattr(worker, "BATCH", 1)
    monkeypatch.setattr(worker, "PER_RUN", 2)
    runs = 0
    while watches.listing(owner, organisation)["watches"][0]["catching_up"]:
        worker.match(accounts)
        runs += 1
        assert runs < 12
    assert runs > 1 and len(watches.inbox(owner, organisation, BASE)["items"]) == 4


def test_a_status_email_is_sent_only_to_who_asked_for_it(world):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    grant(accounts, organisation, "team")
    watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA, "email": "weekly"})
    worker.match(accounts)
    later = datetime.now(UTC) + timedelta(days=8)
    mailer = Mailer()
    assert watches.preferences(owner)["status_email"] is False
    assert digests_at(accounts, mailer, later) == 0 and mailer.sent == []
    assert watches.set_preferences(owner, {"status_email": True})["status_email"] is True
    assert digests_at(accounts, mailer, later + timedelta(days=7)) == 1
    [sent] = mailer.sent
    assert "no changes matched" in sent.subject and "does not mean that no law changed" in sent.text
    assert dict(sent.headers)["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    with pytest.raises(AccountError):
        watches.set_preferences(owner, {"status_email": "yes"})


def test_an_empty_inbox_says_when_matching_is_late_or_an_email_failed(world):  # noqa: F811
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    empty = watches.inbox(owner, organisation, BASE)
    assert empty["delivery"]["late"] is False  # no monitor yet, so nothing to be late with
    assert empty["coverage"]["wording"] == cards.UNCHECKED
    watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA})
    assert watches.inbox(owner, organisation, BASE)["delivery"]["late"] is True
    worker.match(accounts)
    current = watches.inbox(owner, organisation, BASE)["delivery"]
    assert current["late"] is False and current["matched_through"] and current["email"] is None
    with accounts.engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'matcher_checkpoint')} SET completed_through_at ="
                " completed_through_at - interval '2 hours'"
            )
        )
    assert watches.inbox(owner, organisation, BASE)["delivery"]["late"] is True
