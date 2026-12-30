"""Where a monitor starts, whose turn it is, and what one member or organisation may see of another's
(the reviews of 28 December 2026: C12, C13, KF-ORG-01 to 05)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_monitor_operations import second_organisation
from test_postgres_webhooks import (  # noqa: F401
    BASE,
    NIGERIA,
    URL,
    Mailer,
    change,
    deliveries,
    endpoint_with_monitor,
    plan,
    world,
)

from accounts import policies
from accounts.store import AccountError
from changes import webhooks, worker
from changes.watches import Watches

pytestmark = pytest.mark.postgres
OTHER = {"jurisdiction": ["ng"], "type": ["metadata_corrected"]}


def colleague(accounts, owner, organisation, name="chidi"):
    signed = accounts.sign_in(
        issuer="https://login.example.test/", subject=f"email|{name}", method="email",
        email=f"{name}@example.org", label=name,
    )  # fmt: skip
    accounts.accept_policies(signed["id"], dict(policies.CURRENT))
    accounts.accept_invitation(
        signed["id"], accounts.invite(owner, organisation, f"{name}@example.org", "admin")
    )
    return signed["id"]


def current(watches, person, organisation, watch):
    return next(w for w in watches.listing(person, organisation)["watches"] if w["id"] == watch["id"])


def test_filters_changed_as_a_monitor_resumes_are_not_told_of_the_pause(world):  # noqa: F811
    """C12: asked for alone, new filters start now; asked for with a catch-up they were matched against
    what was recorded while the monitor was paused under the old ones."""
    store, accounts, _, _, owner, organisation = world
    watches = Watches(accounts)
    watch = watches.create(owner, organisation, {"name": "One", "filters": NIGERIA})
    worker.match(accounts)
    paused = current(watches, owner, organisation, watch)
    watches.update(
        owner, organisation, watch["id"], {"revision": paused["revision"], "state": "paused"}, None
    )
    change(store, "While paused.")
    worker.match(accounts)
    again = current(watches, owner, organisation, watch)
    watches.update(
        owner, organisation, watch["id"],
        {"revision": again["revision"], "state": "active", "catch_up": True, "filters": OTHER}, None,
    )  # fmt: skip
    worker.match(accounts)
    assert watches.inbox(owner, organisation, BASE)["items"] == []
    change(store, "After it.")
    worker.match(accounts)
    assert len(watches.inbox(owner, organisation, BASE)["items"]) == 1


def test_deliveries_go_in_turns_between_organisations_whatever_order_the_rows_come_back_in(world):  # noqa: F811
    """C13: the first sends of a run are one of each organisation's, not one organisation's burst."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, _ = world
    for n in range(6):
        change(store, f"Burst {n}.")
        worker.match(accounts)
    second_organisation(accounts, hooks)
    change(store, "For both.")
    worker.match(accounts)
    receiver.requests.clear()
    to = []
    real = hooks.sender.transport
    hooks.sender.transport = lambda url, *rest: (to.append(url), real(url, *rest))[1]
    # By the database's clock, which said when each is due, and in no time: a busy machine defers some.
    webhooks.deliver(accounts, hooks, Mailer(), BASE, clock=lambda: 0.0)
    assert len(to) == 8 and set(to[:2]) == {URL, URL + "/b"}


def test_a_monitor_made_private_leaves_another_members_endpoint(world):  # noqa: F811
    """KF-ORG-01 and 05."""
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "team")
    member = colleague(accounts, owner, organisation)
    watches = Watches(accounts)
    shared = watches.create(
        owner, organisation, {"name": "Ours", "filters": NIGERIA, "visibility": "organisation"}
    )
    theirs = hooks.create(member, organisation, {"url": URL, "watch_ids": [shared["id"]]})["endpoint"]
    mine = hooks.create(owner, organisation, {"url": URL + "/mine", "watch_ids": [shared["id"]]})["endpoint"]
    worker.match(accounts)
    now = current(watches, owner, organisation, shared)
    made = watches.update(
        owner, organisation, shared["id"], {"revision": now["revision"], "visibility": "private"}, None
    )
    assert made["detached_webhooks"] == 1
    change(store, "Private now.")
    worker.match(accounts)
    webhooks.deliver(accounts, hooks, Mailer(), BASE, now=datetime.now(UTC))
    assert {d["endpoint_id"] for d in deliveries(accounts)} == {mine["id"]}
    assert hooks.get(member, organisation, theirs["id"])["watch_ids"] == []
    seen = hooks.get(member, organisation, mine["id"])
    assert (seen["watch_ids"], seen["private_watches"]) == ([], 1) and shared["id"] not in str(seen)
    # And an edit by someone who cannot see it does not take it off.
    own = watches.create(member, organisation, {"name": "Chidi's", "filters": NIGERIA})
    hooks.update(member, organisation, mine["id"], {"watch_ids": [own["id"]]})
    assert hooks.get(owner, organisation, mine["id"])["watch_ids"] == [shared["id"]]


def test_one_organisation_reaches_none_of_anothers_endpoints(world):  # noqa: F811
    """KF-ORG-02: every action on an endpoint, asked by the manager of another organisation."""
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, _, owner, organisation = world
    other = second_organisation(accounts, hooks)
    with accounts.engine.connect() as conn:
        stranger = conn.scalar(
            text(f"SELECT person_id FROM {accounts._t(conn, 'membership')} WHERE organisation_id = :o"),
            {"o": other},
        )
    endpoint = created["endpoint"]["id"]
    change(store, "Queued.")
    worker.match(accounts)
    queued = next(d["id"] for d in deliveries(accounts) if d["endpoint_id"] == endpoint)
    before = hooks.get(owner, organisation, endpoint)
    for where in (other, organisation):  # through their own organisation, and through this one
        for act in (
            lambda o: hooks.get(stranger, o, endpoint),
            lambda o: hooks.update(stranger, o, endpoint, {"description": "Mine"}),
            lambda o: hooks.rotate(stranger, o, endpoint),
            lambda o: hooks.verify(stranger, o, endpoint),
            lambda o: hooks.test(stranger, o, endpoint),
            lambda o: hooks.deliveries(stranger, o, endpoint),
            lambda o: hooks.replay(stranger, o, endpoint, queued),
            lambda o: hooks.delete(stranger, o, endpoint),
        ):
            with pytest.raises(AccountError) as refused:
                act(where)
            assert refused.value.status in (403, 404)
    assert hooks.get(owner, organisation, endpoint) == before
    assert endpoint not in str(hooks.listing(stranger, other))


def test_the_inbox_and_its_email_notice_belong_to_one_organisation(world):  # noqa: F811
    """KF-ORG-03 and 04."""
    store, accounts, _, _, owner, organisation = world
    plan(accounts, organisation, "team")
    watches = Watches(accounts)
    watch = watches.create(owner, organisation, {"name": "One", "filters": NIGERIA, "email": "weekly"})
    member = colleague(accounts, owner, organisation)
    elsewhere = accounts.welcome(member, "Chidi", "Chidi")
    watches.create(member, elsewhere, {"name": "Two", "filters": NIGERIA})
    worker.match(accounts)
    change(store, "One change for both.")
    worker.match(accounts)
    [item] = watches.inbox(owner, organisation, BASE)["items"]
    assert item["watch"]["id"] == watch["id"]
    watches.mark_read(member, elsewhere, [item["id"]])  # another organisation's item
    assert watches.listing(member, elsewhere)["unread"] == 1
    now = datetime.now(UTC)
    with accounts.engine.begin() as conn:
        for number, person in enumerate((owner, member), 1):
            conn.execute(
                text(
                    f"INSERT INTO {accounts._t(conn, 'digest')} (id, person_id, cadence, window_start,"
                    " window_end, event_count, outcome) VALUES (:id, :p, 'weekly', :s, :e, 1, 'failed')"
                ),
                {"id": f"dig_{number:026d}", "p": person, "s": now - timedelta(days=7), "e": now},
            )
    assert watches.inbox(owner, organisation, BASE)["delivery"]["email"]["outcome"] == "failed"
    # Chidi has no monitor in this organisation that sends email: another's failure is not told of here.
    assert watches.inbox(member, elsewhere, BASE)["delivery"]["email"] is None
    # Nor once it has one, made since: nothing of this organisation was in that email (R11).
    watches.create(member, elsewhere, {"name": "New", "filters": NIGERIA, "email": "weekly"})
    assert watches.inbox(member, elsewhere, BASE)["delivery"]["email"] is None
