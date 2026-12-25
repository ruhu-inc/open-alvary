"""M11a (M11-T5a, the guard): a webhook is attached only to a monitor that hears of withdrawals, and an
attachment made before the rule is paused on its own, with nothing widened."""

import json

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_webhooks import BASE, NIGERIA, URL, Mailer, change, plan
from test_postgres_webhooks import world as world

from accounts.store import AccountError
from changes import worker
from changes.watches import KEEPS_WITHDRAWALS, KINDS, NO_WITHDRAWALS, WEBHOOK_PAUSED, Watches, parse_filters
from changes.webhooks import PAUSED, WITHDRAWAL_REQUIRED, deliver

pytestmark = pytest.mark.postgres
NO_WITHDRAWAL = NIGERIA | {"type": ["metadata_corrected"]}
WITH_WITHDRAWAL = NIGERIA | {"type": ["metadata_corrected", "withdrawal"]}


def test_a_webhook_is_refused_on_a_monitor_that_leaves_out_withdrawals(world):
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    watches = Watches(accounts)
    silent = watches.create(owner, organisation, {"name": "No withdrawals", "filters": NO_WITHDRAWAL})
    every = watches.create(owner, organisation, {"name": "Every kind", "filters": NIGERIA})
    named = watches.create(owner, organisation, {"name": "Named", "filters": WITH_WITHDRAWAL})
    for chosen in ([silent["id"]], [every["id"], silent["id"]]):
        with pytest.raises(AccountError) as refused:
            hooks.create(owner, organisation, {"url": URL, "watch_ids": chosen})
        assert (refused.value.code, refused.value.message) == ("withdrawal_required", WITHDRAWAL_REQUIRED)
    assert hooks.listing(owner, organisation)["used"] == 0 and receiver.requests == []
    created = hooks.create(owner, organisation, {"url": URL, "watch_ids": [every["id"], named["id"]]})
    endpoint = created["endpoint"]
    assert endpoint["paused_watch_ids"] == [] and endpoint["notice"] is None
    with pytest.raises(AccountError) as moved:
        hooks.update(owner, organisation, endpoint["id"], {"watch_ids": [silent["id"]]})
    assert moved.value.code == "withdrawal_required"
    assert hooks.get(owner, organisation, endpoint["id"])["watch_ids"] == sorted([every["id"], named["id"]])


def test_a_monitor_with_a_webhook_cannot_drop_withdrawals_and_one_without_is_told_what_it_misses(world):
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    watches = Watches(accounts)
    monitor = watches.create(owner, organisation, {"name": "Nigeria", "filters": WITH_WITHDRAWAL})
    endpoint = hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor["id"]]})["endpoint"]
    with pytest.raises(AccountError) as refused:
        watches.update(owner, organisation, monitor["id"], {"filters": NO_WITHDRAWAL})
    assert (refused.value.code, refused.value.message) == ("withdrawal_required", KEEPS_WITHDRAWALS)
    [kept] = watches.listing(owner, organisation)["watches"]
    assert kept["filters"]["type"] == ["metadata_corrected", "withdrawal"] and kept["notices"] == []
    # No kinds listed means every kind there is now, written out; other edits are as free as before.
    widened = watches.update(owner, organisation, monitor["id"], {"filters": NIGERIA})["filters"]["type"]
    assert widened == list(KINDS) and "withdrawal" in widened and "reference_recorded" not in widened
    assert watches.update(owner, organisation, monitor["id"], {"name": "Renamed"})["name"] == "Renamed"
    # Detached, the monitor may leave withdrawals out; its preview says what that means.
    hooks.delete(owner, organisation, endpoint["id"])
    assert watches.update(owner, organisation, monitor["id"], {"filters": NO_WITHDRAWAL})["filters"][
        "type"
    ] == ["metadata_corrected"]
    assert watches.preview(owner, organisation, NO_WITHDRAWAL, BASE)["withdrawal_notice"] == NO_WITHDRAWALS
    assert watches.preview(owner, organisation, WITH_WITHDRAWAL, BASE)["withdrawal_notice"] is None
    assert watches.preview(owner, organisation, NIGERIA, BASE)["withdrawal_notice"] is None


def attachments(accounts):
    with accounts.engine.connect() as conn:
        table = accounts._t(conn, "webhook_endpoint_watch")
        return {
            (r.endpoint_id, r.watch_id): r.paused_reason for r in conn.execute(text(f"SELECT * FROM {table}"))
        }


@pytest.fixture
def cutover(world):
    """Two endpoints made before the rule: one on a monitor that leaves out withdrawals, one not."""
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "team")
    watches = Watches(accounts)
    silent = watches.create(owner, organisation, {"name": "No withdrawals", "filters": NIGERIA})
    sound = watches.create(owner, organisation, {"name": "Every kind", "filters": NIGERIA})
    first = hooks.create(owner, organisation, {"url": URL, "watch_ids": [silent["id"], sound["id"]]})
    named = watches.create(owner, organisation, {"name": "Named", "filters": WITH_WITHDRAWAL})
    second = hooks.create(owner, organisation, {"url": URL + "/2", "watch_ids": [sound["id"], named["id"]]})
    config, before = Config("alembic.ini"), parse_filters(NO_WITHDRAWAL)
    with accounts.engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0082")
        # As it could be saved before the rule.
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'watch')} SET filters = CAST(:f AS jsonb), filter_hash = :h"
                " WHERE id = :w"
            ),
            {"f": json.dumps(before.canonical()), "h": before.hash(), "w": silent["id"]},
        )
        command.upgrade(config, "head")
    return world, watches, silent, sound, first["endpoint"], second["endpoint"], named


def test_the_cutover_pauses_only_the_attachment_that_leaves_out_withdrawals(cutover):
    world, watches, silent, sound, first, second, named = cutover
    store, accounts, hooks, receiver, owner, organisation = world
    assert attachments(accounts) == {
        (first["id"], silent["id"]): "withdrawal_required",
        (first["id"], sound["id"]): None,
        (second["id"], sound["id"]): None,
        (second["id"], named["id"]): None,  # it lists kinds, withdrawals among them
    }
    # Nothing was widened, and each side is told what to do.
    listed = {w["id"]: w for w in watches.listing(owner, organisation)["watches"]}
    assert listed[silent["id"]]["filters"]["type"] == ["metadata_corrected"]
    assert listed[silent["id"]]["notices"] == [WEBHOOK_PAUSED] and listed[sound["id"]]["notices"] == []
    shown = hooks.get(owner, organisation, first["id"])
    assert shown["paused_watch_ids"] == [silent["id"]] and shown["notice"] == PAUSED
    assert shown["state"] == "active" and shown["watch_ids"] == sorted([silent["id"], sound["id"]])
    assert hooks.get(owner, organisation, second["id"])["notice"] is None
    # The paused monitor still fills its inbox; only the sound one reaches the endpoints.
    worker.match(accounts)
    change(store, "After the cutover.")
    assert worker.match(accounts) == 3
    deliver(accounts, hooks, Mailer(), BASE)
    sent = [json.loads(body) for body, _ in receiver.requests if json.loads(body)["type"] == "change"]
    assert sorted(d["watch_ids"] for d in sent) == sorted([[sound["id"]], sorted([sound["id"], named["id"]])])
    assert len(watches.inbox(owner, organisation, BASE, watch_id=silent["id"])["items"]) == 1


@pytest.mark.parametrize("remedy", ["add withdrawals", "list no kinds", "choose another monitor"])
def test_the_owners_remedy_resumes_a_paused_attachment(cutover, remedy):
    world, watches, silent, sound, first, second, named = cutover
    store, accounts, hooks, receiver, owner, organisation = world
    # An edit that still leaves withdrawals out changes nothing about the pause.
    watches.update(owner, organisation, silent["id"], {"filters": NO_WITHDRAWAL | {"q": "access"}})
    assert attachments(accounts)[(first["id"], silent["id"])] == "withdrawal_required"
    if remedy == "choose another monitor":
        hooks.update(owner, organisation, first["id"], {"watch_ids": [sound["id"]]})
        assert attachments(accounts) == {
            (first["id"], sound["id"]): None,
            (second["id"], sound["id"]): None,
            (second["id"], named["id"]): None,
        }
    else:
        filters = WITH_WITHDRAWAL if remedy == "add withdrawals" else NIGERIA
        watches.update(owner, organisation, silent["id"], {"filters": filters})
        assert attachments(accounts)[(first["id"], silent["id"])] is None
        assert watches.listing(owner, organisation)["watches"][0]["notices"] == []
    assert hooks.get(owner, organisation, first["id"])["notice"] is None
    # The pause cannot be brought back by reattaching the monitor as it was.
    if remedy == "choose another monitor":
        with pytest.raises(AccountError) as refused:
            hooks.update(owner, organisation, first["id"], {"watch_ids": [silent["id"]]})
        assert refused.value.code == "withdrawal_required"


def test_the_guards_revision_goes_back_and_forward(pg_engine):
    migrate(pg_engine)
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0082")
        command.upgrade(config, "head")
        command.downgrade(config, "0082")
        command.upgrade(config, "head")
