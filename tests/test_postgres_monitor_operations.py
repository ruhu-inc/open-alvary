"""Running the monitors (M11): a fair share for each organisation, the switch that stops sending, the
worker's figures, and one meaning for a filter wherever it is asked."""

import io
import json
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import mcp_call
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
from api.main import create_app
from changes import metrics, webhooks, worker
from changes.feed import BODY_EVENTS, TYPES, Filters
from changes.record import namespace
from changes.watches import Watches

pytestmark = pytest.mark.postgres


def second_organisation(accounts, hooks):
    signed = accounts.sign_in(
        issuer="https://login.example.test/",
        subject="email|b",
        method="email",
        email="b@example.org",
        label="b",
    )
    accounts.accept_policies(signed["id"], dict(policies.CURRENT))
    organisation = accounts.welcome(signed["id"], "Bola", "Bola")
    plan(accounts, organisation, "developer")
    monitor = Watches(accounts).create(signed["id"], organisation, {"name": "Also", "filters": NIGERIA})
    hooks.create(signed["id"], organisation, {"url": URL + "/b", "watch_ids": [monitor["id"]]})
    return organisation


def test_one_organisations_burst_does_not_hold_up_anothers_deliveries(world, monkeypatch):  # noqa: F811
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    for n in range(4):
        change(store, f"Burst {n}.")
        worker.match(accounts)
    second_organisation(accounts, hooks)
    change(store, "For both.")
    worker.match(accounts)
    assert len(deliveries(accounts)) == 6
    now = datetime.now(UTC)
    # Room for two: the oldest of each organisation, not the two oldest of all.
    assert webhooks.deliver(accounts, hooks, Mailer(), BASE, now=now, limit=2)["delivered"] == 2
    sent = {d["endpoint_id"] for d in deliveries(accounts) if d["state"] == "delivered"}
    assert len(sent) == 2
    # Never more than its share of a run; the rest waits for the next.
    monkeypatch.setattr(webhooks, "DELIVERIES_PER_ORGANISATION", 3)
    assert webhooks.deliver(accounts, hooks, Mailer(), BASE, now=now)["delivered"] == 3
    assert webhooks.deliver(accounts, hooks, Mailer(), BASE, now=now)["delivered"] == 1


def test_sending_can_be_switched_off_and_the_inbox_stays_complete(world, monkeypatch):  # noqa: F811
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "While sending is off.")
    monkeypatch.setenv("ALVARY_CHANGES_DELIVERY", "off")
    monkeypatch.setattr(worker, "expire", lambda *a: 0)
    ran = worker.run(accounts, Mailer(), BASE, hooks)
    assert ran["matched"] == 1 and not {"digests", "webhooks", "paused"} & set(ran)
    assert receiver.deliveries() == [] and deliveries(accounts)[0]["state"] == "pending"
    assert len(Watches(accounts).inbox(owner, organisation, BASE)["items"]) == 1
    monkeypatch.setenv("ALVARY_CHANGES_DELIVERY", "on")
    assert worker.run(accounts, Mailer(), BASE, hooks)["webhooks"]["delivered"] == 1


def test_the_figures_say_how_far_behind_matching_is_and_name_nothing(world):  # noqa: F811
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    assert metrics.measure(accounts)["matcher_lag_seconds"] == 0  # quiet, not late
    change(store, "Words nobody should read in a log.")
    measured = metrics.measure(accounts)
    assert measured["events_24h"].get("metadata_corrected") == 1 and measured["webhook_queue"] == 0
    worker.match(accounts)
    out = io.StringIO()
    metrics.report(accounts, out)
    [line] = out.getvalue().splitlines()
    said = json.loads(line)
    assert (said["severity"], said["message"]) == ("INFO", "changes metrics")
    assert said["webhook_queue"] == 1 and said["webhooks_24h"] == {"pending": 1}
    for private in ("Words nobody", "Nigeria", "example.org", organisation, owner):
        assert private not in line


def test_matching_that_is_behind_is_a_warning(world, monkeypatch):  # noqa: F811
    endpoint_with_monitor(world)
    store, accounts, *_ = world
    change(store, "Not matched yet.")
    monkeypatch.setattr(metrics, "LAG_WARNING", timedelta(seconds=-1))
    out = io.StringIO()
    metrics.report(accounts, out)
    assert json.loads(out.getvalue())["severity"] == "WARNING"


def test_an_ai_tool_reads_changes_by_authority_as_the_feed_does(world):  # noqa: F811
    store, *_ = world
    change(store, "A correction under its authority.")
    client = TestClient(create_app(store=store))
    feed = client.get("/changes", params={"issuer": "ng-national-assembly"}).json()["events"]
    told = mcp_call(client, "list_changes", {"issuer": ["ng-national-assembly"]})["events"]
    assert told and [e["event_id"] for e in told] == [e["event_id"] for e in feed]
    assert mcp_call(client, "list_changes", {"issuer": ["ng-federal-government"]})["events"] == []


def test_a_filter_selects_the_same_changes_in_the_feed_and_in_a_monitor(world):  # noqa: F811
    """M11-T11: ten thousand made-up changes, and filters made up as freely, asked of the database as the
    feed asks and of each change as the matcher does."""
    store, *_ = world
    rng = random.Random(11)
    places, classes = (
        ["ng", "ng-la", "ng-kn", "gh", "rw", "aa-ecowas", "ngx"],
        ["act", "bill", "judgment", None],
    )
    languages, authorities = ["en", "fr", "rw", None], ["ng-one", "ng-two", "gh-one", None]
    words = ["Tax", "taxation", "Water Act", "C++ (Amendment)", "Édit", "a_b", "100%"]
    reasons = [None, "merged", "rights_changed", "privacy", "correction"]
    made = []
    for n in range(10_000):
        kind = rng.choice(TYPES)
        payload = {"title": rng.choice(words), "summary": rng.choice(words)}
        if kind in BODY_EVENTS:
            payload[BODY_EVENTS[kind]] = {"body": {"id": rng.choice(places)}}
        if kind == "withdrawal":
            payload["withdrawal"] = {"reason_code": rng.choice(reasons)}
        made.append(
            {
                "event_id": uuid.UUID(int=n + 1),
                "event_type": kind,
                "jurisdiction_id": rng.choice(places),
                "work_id": f"w-{rng.randrange(40)}",
                "version_id": rng.choice(["v1", None]),
                "document_class": rng.choice(classes),
                "language": rng.choice(languages),
                "issuer_id": rng.choice(authorities),
                "prev_issuer_id": rng.choice(authorities),
                "payload": payload,
            }
        )
    choices = {
        "jurisdiction": places, "class": classes[:3], "language": languages[:3], "type": list(TYPES),
        "work": [f"w-{n}" for n in range(40)], "issuer": authorities[:3],
    }  # fmt: skip
    with store.engine.begin() as conn:
        table = namespace(conn).qualified(conn, "changes", "change_event")
        columns = list(made[0])
        conn.execute(
            text(
                f"CREATE TEMP TABLE made_up ON COMMIT DROP AS SELECT {', '.join(columns)} FROM {table} LIMIT 0"
            )
        )
        values = ", ".join("CAST(:payload AS jsonb)" if c == "payload" else f":{c}" for c in columns)
        conn.execute(
            text(f"INSERT INTO made_up VALUES ({values})"),
            [row | {"payload": json.dumps(row["payload"])} for row in made],
        )
        selected = 0
        for _ in range(150):
            chosen = rng.sample(sorted(choices), rng.randrange(0, 4))
            values = {
                k: rng.sample(choices[k], rng.randrange(1, min(4, len(choices[k])) + 1)) for k in chosen
            }
            if rng.random() < 0.3:
                values["q"] = [rng.choice([*words, "act water", "tax"])]
            filters = Filters.parse(values)
            where, params = filters.sql()
            asked = {
                r["event_id"]
                for r in conn.execute(text(f"SELECT * FROM made_up e WHERE {where}"), params).mappings()
                if filters.keyword(dict(r))
            }
            matched = {row["event_id"] for row in made if filters.matches(row) is not None}
            assert asked == matched, (values, len(asked ^ matched))
            selected += len(matched)
        assert selected > 10_000  # the filters did select: this was not agreement about nothing
