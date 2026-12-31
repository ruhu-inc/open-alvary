"""SUB C3: webhook endpoints, the challenge handshake, signed deliveries, retries, pausing,
withholding, replay and rotation (changes-contracts.md)."""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine

from accounts import policies
from accounts.ids import new_id
from accounts.store import TIERS, AccountError, Accounts
from api.store import Store, seed
from changes import webhooks, worker
from changes.watches import Watches
from changes.webhooks import (
    RETRIES,
    TESTS_PER_ENDPOINT,
    TESTS_PER_ORGANISATION,
    Sealer,
    Sender,
    Webhooks,
    deliver,
    verify_signature,
)
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres
BASE = "https://open.example.org"
URL = "https://hooks.example.org/open-alvary"
NIGERIA = {"jurisdiction": ["ng"]}


class Endpoint:
    """A fake receiver: answers the challenge, then whatever the test scripts."""

    def __init__(self):
        self.requests, self.answers = [], []

    def __call__(self, url, address, body, headers):
        self.requests.append((body, headers))
        payload = json.loads(body)
        if payload["type"] == "endpoint.verification":
            return 200, {}, json.dumps({"challenge": payload["challenge"]}).encode()
        status, extra = self.answers.pop(0) if self.answers else (200, {})
        return status, extra, b"ok"

    def deliveries(self):
        return [(json.loads(b), h) for b, h in self.requests if json.loads(b)["type"] == "change"]


class Mailer:
    def __init__(self):
        self.sent = []

    def send(self, message, *, before_send=None):
        if before_send is not None and not before_send():
            return False
        self.sent.append(message)
        return True

    def deliver(self, message, *, before_send=None, idempotency_key=None):
        if before_send is not None and not before_send():
            return "stopped"
        self.sent.append(message)
        return "accepted"


@pytest.fixture
def world(pg_engine):
    migrate(pg_engine)
    store = Store(pg_engine)
    seed(store)
    with pg_engine.connect() as conn:
        accounts = Accounts(pg_engine, PolicyNamespace(conn.scalar(text("SELECT current_schema()"))))
    accounts.set_tiers(json.loads(TIERS.read_text()))
    signed = accounts.sign_in(
        issuer="https://login.example.test/",
        subject="email|a",
        method="email",
        email="a@example.org",
        label="a",
    )
    accounts.accept_policies(signed["id"], dict(policies.CURRENT))
    organisation = accounts.welcome(signed["id"], "Amina", "Amina")
    receiver = Endpoint()
    hooks = Webhooks(
        accounts,
        Sender(resolver=lambda host: ["93.184.216.34"], transport=receiver),
        Sealer({"k": b"k" * 32}, "k"),
    )
    return store, accounts, hooks, receiver, signed["id"], organisation


def plan(accounts, organisation, tier):
    accounts.grant_access(
        "op",
        organisation,
        tier=tier,
        scope={"jurisdictions": ["ng"]},
        source="manual",
        ends_at=None,
        reason="Test",
    )


def change(store, summary):
    corpus = store.load()
    next(s for s in corpus.sources if s.id == "ng-foi-act-2011").summary = summary
    store.save(corpus)


def endpoint_with_monitor(world):
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    monitor = Watches(accounts).create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA})
    created = hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor["id"]]})
    worker.match(accounts)  # starts the matcher at the current end
    return created, monitor


def delivery(accounts):
    with accounts.engine.connect() as conn:
        return dict(
            conn.execute(
                text(f"SELECT * FROM {accounts._t(conn, 'webhook_delivery')} ORDER BY created_at DESC")
            )
            .mappings()
            .first()
        )


def test_webhooks_come_with_paid_plans(world):
    store, accounts, hooks, receiver, owner, organisation = world
    monitor = Watches(accounts).create(owner, organisation, {"name": "N", "filters": NIGERIA})
    with pytest.raises(AccountError) as starter:
        hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor["id"]]})
    assert starter.value.code == "limit_reached" and "paid plans" in starter.value.message


def test_the_handshake_activates_an_endpoint_and_its_secret_is_shown_once(world):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    assert created["verification"]["verified"] and created["endpoint"]["state"] == "active"
    secret = created["secret"]
    assert secret.startswith("whsec_")
    listed = hooks.listing(owner, organisation)
    assert secret not in json.dumps(listed, default=str) and listed["used"] == 1 and listed["limit"] == 1
    with accounts.engine.connect() as conn:
        sealed = conn.scalar(text(f"SELECT secret_sealed FROM {accounts._t(conn, 'webhook_key')}"))
    assert secret not in sealed
    # The handshake itself is signed with the secret.
    body, headers = receiver.requests[0]
    assert verify_signature(secret, body, headers["Open-Alvary-Timestamp"], headers["Open-Alvary-Signature"])


def test_an_endpoint_that_does_not_echo_stays_unverified(world):
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    monitor = Watches(accounts).create(owner, organisation, {"name": "N", "filters": NIGERIA})
    hooks.sender.transport = lambda *a: (200, {}, b'{"challenge": "wrong"}')
    created = hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor["id"]]})
    assert created["endpoint"]["state"] == "pending_verification"
    assert not created["verification"]["verified"] and "challenge" in created["verification"]["error"]


def test_unreconciled_instance_cannot_claim_or_send_a_queued_delivery(world):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Pending delivery.")
    worker.match(accounts)
    before = delivery(accounts)
    requests = list(receiver.requests)
    with accounts.engine.begin() as conn:
        instance = accounts.namespace.qualified(conn, "policy", "account_instance")
        assert conn.execute(text(f"UPDATE {instance} SET database_oid = 0")).rowcount == 1
    for task in (
        lambda: deliver(accounts, hooks, Mailer(), BASE),
        lambda: hooks.test(owner, organisation, created["endpoint"]["id"]),
        lambda: hooks.verify(owner, organisation, created["endpoint"]["id"]),
        lambda: worker.run(accounts, Mailer(), BASE, hooks),
    ):
        with pytest.raises(AccountError) as error:
            task()
        assert (error.value.code, error.value.status) == ("temporarily_unavailable", 503)
    assert delivery(accounts) == before
    assert receiver.requests == requests


def test_a_match_is_delivered_signed_once(world):
    created, monitor = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Delivered.")
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [(payload, headers)] = receiver.deliveries()
    assert payload["watch_ids"] == [monitor["id"]] and payload["event"]["changed_fields"] == ["summary"]
    assert headers["Open-Alvary-Delivery"] == payload["delivery_id"]
    body = next(b for b, h in receiver.requests if h is headers)
    assert verify_signature(
        created["secret"], body, headers["Open-Alvary-Timestamp"], headers["Open-Alvary-Signature"]
    )
    assert delivery(accounts)["state"] == "delivered"
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 0  # nothing twice


def test_a_suspended_organisations_queued_delivery_waits_and_goes_once_it_is_restored(world):
    """Findings 2026-11-16, item 9: a suspended organisation's endpoints received deliveries."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Queued.")
    worker.match(accounts)  # queued before the suspension

    def organisation_state(state):
        with accounts.engine.begin() as conn:
            conn.execute(
                text(f"UPDATE {accounts._t(conn, 'organisation')} SET state = :s WHERE id = :o"),
                {"s": state, "o": organisation},
            )

    organisation_state("suspended")
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 0 and receiver.deliveries() == []
    assert delivery(accounts)["state"] == "pending"
    organisation_state("active")
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1


def test_failures_retry_on_schedule_and_rejections_stop(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Retry me.")
    worker.match(accounts)
    now = datetime.now(UTC) + timedelta(seconds=1)  # whichever clock is ahead
    receiver.answers = [(500, {})]
    deliver(accounts, hooks, Mailer(), BASE, now=now)
    first = delivery(accounts)
    assert first["state"] == "pending" and first["attempts"] == 1
    assert abs((first["next_attempt_at"] - now).total_seconds() - RETRIES[0]) < 2
    receiver.answers = [(429, {"retry-after": "900"})]
    deliver(accounts, hooks, Mailer(), BASE, now=first["next_attempt_at"])
    second = delivery(accounts)
    assert (second["next_attempt_at"] - first["next_attempt_at"]).total_seconds() >= 900
    receiver.answers = [(302, {})]
    deliver(accounts, hooks, Mailer(), BASE, now=second["next_attempt_at"])
    assert "Redirects are not followed" in delivery(accounts)["last_error"]
    receiver.answers = [(404, {})]
    deliver(accounts, hooks, Mailer(), BASE, now=delivery(accounts)["next_attempt_at"])
    assert delivery(accounts)["state"] == "rejected"


def test_a_delivery_is_abandoned_after_24_hours(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Too late.")
    worker.match(accounts)
    deliver(accounts, hooks, Mailer(), BASE, now=datetime.now(UTC) + timedelta(hours=25))
    assert delivery(accounts)["state"] == "abandoned"


def test_410_disables_and_repeated_failure_pauses_with_an_email(world):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Gone.")
    worker.match(accounts)
    mailer = Mailer()
    receiver.answers = [(410, {})]
    deliver(accounts, hooks, mailer, BASE)
    assert hooks.get(owner, organisation, created["endpoint"]["id"])["state"] == "disabled"
    assert "disabled" in mailer.sent[0].subject
    hooks.verify(owner, organisation, created["endpoint"]["id"])  # the owner fixes it and verifies
    with accounts.engine.begin() as conn:
        conn.execute(text(f"UPDATE {accounts._t(conn, 'webhook_endpoint')} SET consecutive_failures = 19"))
    change(store, "Failing.")
    worker.match(accounts)
    receiver.answers = [(503, {})]
    deliver(accounts, hooks, mailer, BASE)
    assert hooks.get(owner, organisation, created["endpoint"]["id"])["state"] == "paused"
    assert "paused" in mailer.sent[-1].subject


def test_a_record_withdrawn_before_delivery_is_withheld(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Then withdrawn.")
    worker.match(accounts)
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == "ng-foi-act-2011").metadata_public = False
    store.save(corpus)
    counts = deliver(accounts, hooks, Mailer(), BASE)
    assert counts["withheld"] >= 1 and all(
        p["event"]["work"] is None or p["event"]["work"]["id"] != "ng-foi-act-2011"
        for p, _ in receiver.deliveries()
    )


def test_replay_and_rotation(world):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Replay me.")
    worker.match(accounts)
    deliver(accounts, hooks, Mailer(), BASE)
    original = delivery(accounts)
    rotated = hooks.rotate(owner, organisation, created["endpoint"]["id"])
    assert len(rotated["endpoint"]["signing_keys"]) == 2 and rotated["secret"] != created["secret"]
    replay = hooks.replay(owner, organisation, created["endpoint"]["id"], original["id"])
    deliver(accounts, hooks, Mailer(), BASE)
    payload, headers = receiver.deliveries()[-1]
    assert payload["delivery_id"] == replay["id"] != original["id"]
    assert payload["event"]["event_id"] == str(original["event_id"])
    body = [b for b, h in receiver.requests if h is headers][0]
    for secret in (created["secret"], rotated["secret"]):  # both sign during the overlap
        assert verify_signature(
            secret, body, headers["Open-Alvary-Timestamp"], headers["Open-Alvary-Signature"]
        )
    for _ in range(9):
        hooks.replay(owner, organisation, created["endpoint"]["id"], original["id"])
    with pytest.raises(AccountError) as limited:
        hooks.replay(owner, organisation, created["endpoint"]["id"], original["id"])
    assert limited.value.code == "rate_limited"


def test_a_keyed_organisations_endpoint_is_told_of_a_withdrawal_by_its_ids_only(world, monkeypatch):
    from changes import admin

    endpoint_with_monitor(world)  # a Developer plan: the organisation could call the API with a key
    store, accounts, hooks, receiver, owner, organisation = world
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == "ng-foi-act-2011").metadata_public = False
    store.save(corpus)  # its rights record changed: a reason that may be told
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", "ng-cbn-act-2007"]) == 0  # never told
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 2
    sent = [p["event"] for p, _ in receiver.deliveries() if p["event"]["event_type"] == "withdrawal"]
    [told] = [e for e in sent if e["work"]]
    assert told["work"]["id"] == "ng-foi-act-2011" and told["work"]["title"] is None
    assert told["work"]["url"] is None and told["withdrawal"]["action"] == "stop_serving"
    [unnamed] = [e for e in sent if not e["work"]]
    assert unnamed["withdrawal"]["scope_disclosure"] == "revalidate_releases"
    # Once the organisation has no access, a replay of the same delivery names nothing.
    with accounts.engine.connect() as conn:
        original = conn.scalar(
            text(f"SELECT id FROM {accounts._t(conn, 'webhook_delivery')} WHERE event_id = :e"),
            {"e": told["event_id"]},
        )
    endpoint = hooks.listing(owner, organisation)["endpoints"][0]["id"]
    accounts.revoke_access("op", organisation, "Test")
    hooks.replay(owner, organisation, endpoint, original)
    deliver(accounts, hooks, Mailer(), BASE)
    payload, _ = receiver.deliveries()[-1]
    assert payload["event"]["event_type"] == "withdrawal" and payload["event"]["work"] is None


def sent_tests(receiver):
    return [b for b, _ in receiver.requests if json.loads(b)["type"] == "endpoint.test"]


def test_tests_are_limited_per_endpoint_and_per_organisation_on_every_instance(world):
    """A test makes us send a request to an address the account chose: so many an hour to one endpoint, so
    many from one organisation, counted in the database, so a second instance sees what the first sent."""
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "enterprise")
    monitor = Watches(accounts).create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA})
    endpoints = [
        hooks.create(owner, organisation, {"url": f"{URL}/{n}", "watch_ids": [monitor["id"]]})["endpoint"][
            "id"
        ]
        for n in range(3)
    ]
    other = Webhooks(
        accounts, Sender(resolver=lambda host: ["93.184.216.34"], transport=receiver), hooks.sealer
    )
    for n in range(TESTS_PER_ENDPOINT):
        assert (hooks if n % 2 else other).test(owner, organisation, endpoints[0])["delivered"]
    for instance in (hooks, other):
        with pytest.raises(AccountError) as limited:
            instance.test(owner, organisation, endpoints[0])
        assert limited.value.code == "rate_limited" and limited.value.status == 429
        assert 3500 < limited.value.retry_after <= 3600
    assert len(sent_tests(receiver)) == TESTS_PER_ENDPOINT  # nothing sent when refused
    # The organisation's other endpoints have the rest of its hour.
    for _ in range(TESTS_PER_ORGANISATION - TESTS_PER_ENDPOINT):
        assert hooks.test(owner, organisation, endpoints[1])["delivered"]
    with pytest.raises(AccountError) as limited:
        hooks.test(owner, organisation, endpoints[2])
    assert limited.value.code == "rate_limited" and "organisation" in limited.value.message
    assert len(sent_tests(receiver)) == TESTS_PER_ORGANISATION
    with accounts.engine.connect() as conn:
        audited = conn.scalar(
            text(
                f"SELECT count(*) FROM {accounts._t(conn, 'audit_event')} WHERE action = 'webhook.tested'"
                " AND organisation_id = :o"
            ),
            {"o": organisation},
        )
    assert audited == TESTS_PER_ORGANISATION


def test_tests_sent_over_an_hour_ago_leave_room(world):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    endpoint = created["endpoint"]["id"]
    with accounts.engine.begin() as conn:
        actor = accounts._actor(conn, owner)
        for _ in range(TESTS_PER_ORGANISATION):
            conn.execute(
                text(
                    f"INSERT INTO {accounts._t(conn, 'audit_event')} (id, at, actor_type, actor_ref,"
                    " organisation_id, action, target_type, target_id) VALUES (:id, statement_timestamp()"
                    " - interval '61 minutes', 'person', :a, :o, 'webhook.tested', 'webhook_endpoint', :e)"
                ),
                {"id": new_id("evt"), "a": actor[1], "o": organisation, "e": endpoint},
            )
    assert hooks.test(owner, organisation, endpoint)["delivered"]


def test_a_test_gives_up_on_a_silent_endpoint_well_before_a_delivery_would(world, monkeypatch):
    created, _ = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    monkeypatch.setattr(webhooks, "TEST_TIMEOUT", 2.0)
    hooks.sender.transport = lambda *a: time.sleep(8)
    started = time.monotonic()
    answer = hooks.test(owner, organisation, created["endpoint"]["id"])
    assert time.monotonic() - started < 4
    assert not answer["delivered"] and answer["error"] == "No answer within 2 seconds."


def deliveries(accounts):
    with accounts.engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT * FROM {accounts._t(conn, 'webhook_delivery')} ORDER BY created_at")
        ).mappings()
        return [dict(r) for r in rows]


def test_one_delivery_that_fails_in_the_worker_is_recorded_and_the_rest_go_on(world, monkeypatch):
    """Consolidated findings item 6: one bad delivery used to stop the step, every 15 minutes for a day."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    for summary in ("First.", "Second.", "Third."):
        change(store, summary)
    worker.match(accounts)
    first = deliveries(accounts)[0]["id"]
    real = webhooks._attempt

    def poisoned(accounts_, hooks_, mailer, base, delivery_id, now):
        if delivery_id == first:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        return real(accounts_, hooks_, mailer, base, delivery_id, now)

    monkeypatch.setattr(webhooks, "_attempt", poisoned)
    now = datetime.now(UTC) + timedelta(seconds=1)  # whichever clock is ahead
    counts = deliver(accounts, hooks, Mailer(), BASE, now=now)
    assert counts["delivered"] == 2 and counts["failed"] == 1
    bad = next(d for d in deliveries(accounts) if d["id"] == first)
    assert bad["state"] == "pending" and bad["attempts"] == 1 and "tried again" in bad["last_error"]
    assert abs((bad["next_attempt_at"] - now).total_seconds() - RETRIES[0]) < 2
    for _ in range(len(RETRIES)):  # always failing, it is abandoned on the usual schedule
        deliver(
            accounts,
            hooks,
            Mailer(),
            BASE,
            now=next(d for d in deliveries(accounts) if d["id"] == first)["next_attempt_at"],
        )
    assert next(d for d in deliveries(accounts) if d["id"] == first)["state"] == "abandoned"


def test_deliveries_not_reached_within_the_time_budget_wait_for_the_next_run(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    for summary in ("One.", "Two.", "Three."):
        change(store, summary)
    worker.match(accounts)
    ticks = iter([0.0, 0.0, 200.0, 200.0, 200.0])  # the first delivery takes the whole budget
    now = datetime.now(UTC) + timedelta(seconds=1)  # whichever clock is ahead
    counts = deliver(accounts, hooks, Mailer(), BASE, now=now, budget=100.0, clock=lambda: next(ticks))
    assert counts["delivered"] == 1 and counts["deferred"] == 2
    waiting = [d for d in deliveries(accounts) if d["state"] == "pending"]
    assert len(waiting) == 2 and all(d["attempts"] == 0 for d in waiting)
    assert all(d["next_attempt_at"] == d["created_at"] for d in waiting)  # due when they were
    assert deliver(accounts, hooks, Mailer(), BASE, now=now)["delivered"] == 2


def test_deliveries_put_back_keep_their_order(world):
    """KR-ORG-04: the runs after a busy one sent an endpoint its changes in no order."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    for n in range(8):
        change(store, f"Change {n}.")
        worker.match(accounts)
    queued = [str(d["event_id"]) for d in sorted(deliveries(accounts), key=lambda d: d["created_at"])]
    now = datetime.now(UTC) + timedelta(seconds=1)  # whichever clock is ahead
    for _ in range(4):
        ticks = iter([0.0, 0.0, 0.0, *[200.0] * 9])  # two sent, and the rest put back
        deliver(accounts, hooks, Mailer(), BASE, now=now, budget=100.0, clock=lambda: next(ticks))  # noqa: B023
    assert [p["event"]["event_id"] for p, _ in receiver.deliveries()] == queued and len(queued) == 8


def test_deliveries_put_back_go_before_those_beyond_the_share(world, monkeypatch):
    """KT-AP-02b: those a run had not claimed were older, and went first."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    monkeypatch.setattr(webhooks, "DELIVERIES_PER_ORGANISATION", 3)
    for n in range(6):
        change(store, f"Change {n}.")
        worker.match(accounts)
    queued = [str(d["event_id"]) for d in sorted(deliveries(accounts), key=lambda d: d["created_at"])]
    now = datetime.now(UTC) + timedelta(seconds=1)
    ticks = iter([0.0, 0.0, *[200.0] * 9])  # one sent, two put back
    deliver(accounts, hooks, Mailer(), BASE, now=now, budget=100.0, clock=lambda: next(ticks))
    for _ in range(3):
        deliver(accounts, hooks, Mailer(), BASE, now=now)
    assert [p["event"]["event_id"] for p, _ in receiver.deliveries()] == queued and len(queued) == 6


def test_silent_endpoints_use_only_their_organisations_share_of_a_run(world):
    """KR-ORG-03: 50 deliveries of ten seconds each took three runs' whole time."""
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    for n in range(8):
        change(store, f"Change {n}.")
        worker.match(accounts)
    seconds = iter(range(0, 1000, 10))  # each delivery takes ten
    now = datetime.now(UTC) + timedelta(seconds=1)
    counts = deliver(accounts, hooks, Mailer(), BASE, now=now, clock=lambda: next(seconds))
    assert counts["delivered"] == webhooks.ORGANISATION_SECONDS / 10 and counts["deferred"] == 3
    assert deliver(accounts, hooks, Mailer(), BASE, now=now)["delivered"] == 3


@pytest.mark.parametrize("failure", [RuntimeError("mail down"), AccountError("not_found", 404, "Gone")])
def test_a_failing_worker_step_does_not_stop_the_others_and_the_run_still_fails(world, monkeypatch, failure):
    store, accounts, hooks, receiver, owner, organisation = world
    ran = []
    monkeypatch.setattr(worker, "digests", lambda *a: (_ for _ in ()).throw(failure))
    monkeypatch.setattr(worker, "enforce_limits", lambda *a: ran.append("limits") or 0)
    monkeypatch.setattr(worker, "purge", lambda *a: ran.append("purge") or 0)
    with pytest.raises(worker.StepsFailed, match="digests"):
        worker.run(accounts, Mailer(), BASE, hooks)
    assert ran == ["limits", "purge"]


@pytest.mark.parametrize("restriction", ["paused", "disabled", "suspended", "abandoned"])
def test_revocation_after_lease_before_handoff(world, monkeypatch, restriction):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Queued before decision")
    worker.match(accounts)
    original = webhooks.signature_headers

    def revoke(*args):
        with accounts.engine.begin() as db:
            table = {"suspended": "organisation", "abandoned": "webhook_delivery"}.get(
                restriction, "webhook_endpoint"
            )
            db.execute(text(f"UPDATE {accounts._t(db, table)} SET state=:s"), {"s": restriction})
        return original(*args)

    monkeypatch.setattr(webhooks, "signature_headers", revoke)
    counts = deliver(accounts, hooks, Mailer(), BASE)
    assert counts["deferred"] == 1 and receiver.deliveries() == []
    assert delivery(accounts)["attempts"] == 0


def test_stale_endpoint_failure_does_not_overwrite_owner_decision(world, monkeypatch):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Queued before owner decision")
    worker.match(accounts)
    original = hooks.sender.post

    def pause(*args, **kwargs):
        with accounts.engine.begin() as db:
            db.execute(
                text(f"UPDATE {accounts._t(db, 'webhook_endpoint')} SET state='paused',revision=revision+1")
            )
        kwargs.pop("before_send", None)
        return original(*args, **kwargs)

    monkeypatch.setattr(hooks.sender, "post", pause)
    receiver.answers = [(410, {})]
    mailer = Mailer()
    deliver(accounts, hooks, mailer, BASE)
    with accounts.engine.connect() as db:
        assert db.scalar(text(f"SELECT state FROM {accounts._t(db, 'webhook_endpoint')}")) == "paused"
    assert not mailer.sent


def test_wrong_instance_cannot_record_expiry(world):
    from sqlalchemy import select, update

    from api.store import tables

    store, accounts, hooks, receiver, _, org = world
    work = "ng-foi-act-2011"
    rights = tables["rights"]
    with accounts.engine.begin() as db:
        instance = accounts.namespace.qualified(db, "policy", "account_instance")
        published = accounts.namespace.qualified(db, "changes", "published_state")
        state = text(f"SELECT * FROM {published} WHERE work_id=:w")
        before = db.execute(state, {"w": work}).one()
        previous = db.scalar(text(f"SELECT database_oid FROM {instance}"))
        payload = db.scalar(select(rights.c.payload).where(rights.c.source_id == work))
        payload["expires_at"] = "2020-01-01T00:00:00+00:00"
        db.execute(update(rights).where(rights.c.source_id == work).values(payload=payload))
        db.execute(text(f"UPDATE {instance} SET database_oid=0"))
    with pytest.raises(AccountError, match="paused"):
        worker.run(accounts, Mailer(), BASE, hooks)
    with accounts.engine.begin() as db:
        assert db.execute(state, {"w": work}).one() == before
        db.execute(text(f"UPDATE {instance} SET database_oid=:oid"), {"oid": previous})
    worker.expire(accounts)
    with accounts.engine.connect() as db:
        assert db.execute(state, {"w": work}).one() != before


@pytest.mark.parametrize("status", [200, 410, 503])
def test_lost_delivery_lease_cannot_change_new_attempt(world, monkeypatch, status):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, _ = world
    change(store, "One delivery")
    worker.match(accounts)
    original = hooks.sender.post

    def reclaim(*args, **kwargs):
        with accounts.engine.begin() as db:
            db.execute(
                text(
                    f"UPDATE {accounts._t(db, 'webhook_delivery')} SET next_attempt_at=next_attempt_at+interval '1 hour'"
                )
            )
        kwargs.pop("before_send", None)
        return original(*args, **kwargs)

    monkeypatch.setattr(hooks.sender, "post", reclaim)
    receiver.answers = [(status, {})]
    assert deliver(accounts, hooks, Mailer(), BASE)["deferred"] == 1
    assert delivery(accounts)["attempts"] == 0
    with accounts.engine.connect() as db:
        assert db.scalar(text(f"SELECT state FROM {accounts._t(db, 'webhook_endpoint')}")) == "active"


@pytest.mark.parametrize("empty", [False, True])
def test_physical_restore_fences_expiry_even_before_first_account(world, empty):
    from pathlib import Path

    _, accounts, *_ = world
    script = Path("deployment/pitr_restore_inner.sh").read_text()
    block = next(
        line.strip().strip('"') for line in script.splitlines() if line.strip().startswith('"DO ')
    ).replace(chr(92) + "$", "$")
    with accounts.engine.begin() as db:
        gate = accounts.namespace.qualified(db, "policy", "account_instance")
        if empty:
            db.execute(text(f"DELETE FROM {gate}"))
        for table in ("instance_binding", "account_instance"):
            block = block.replace("policy." + table, accounts.namespace.qualified(db, "policy", table))
        db.exec_driver_sql(block)
        assert db.scalar(text(f"SELECT database_oid FROM {gate}")) == 0
    with pytest.raises(AccountError, match="paused"):
        worker.expire(accounts)


def test_suspension_during_dns_resolution_sends_zero_webhook_payloads(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Suspended during DNS")
    worker.match(accounts)

    def resolving_and_suspending(host):
        with accounts.engine.begin() as db:
            db.execute(
                text(f"UPDATE {accounts._t(db, 'organisation')} SET state='suspended' WHERE id=:o"),
                {"o": org},
            )
        return ["93.184.216.34"]

    hooks.sender.resolver = resolving_and_suspending
    result = deliver(accounts, hooks, Mailer(), BASE)
    assert result.get("deferred") == 1
    assert not receiver.deliveries()
    assert delivery(accounts)["attempts"] == 0


def test_revocation_after_first_address_connect_failure_blocks_second_address(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Revoked between addresses")
    worker.match(accounts)

    tried_addresses = []

    def two_address_transport(url, address, body, headers):
        tried_addresses.append(address)
        if address == "93.184.216.34":
            with accounts.engine.begin() as db:
                db.execute(
                    text(
                        f"UPDATE {accounts._t(db, 'webhook_endpoint')} SET state='disabled', revision=revision+1"
                    )
                )
            raise ConnectionRefusedError("first address down")
        return receiver(url, address, body, headers)

    hooks.sender = Sender(
        resolver=lambda host: ["93.184.216.34", "93.184.216.35"], transport=two_address_transport
    )
    result = deliver(accounts, hooks, Mailer(), BASE)
    assert result.get("deferred") == 1
    assert tried_addresses == ["93.184.216.34"]
    assert not receiver.deliveries()


def test_deleted_endpoint_after_selection_defers_cleanly_without_failure(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Deleted endpoint")
    worker.match(accounts)
    row_id = delivery(accounts)["id"]
    with accounts.engine.begin() as db:
        db.execute(text(f"DELETE FROM {accounts._t(db, 'webhook_endpoint')}"))
    # Direct attempt after endpoint deletion must return "deferred", not raise NoResultFound.
    assert webhooks._attempt(accounts, hooks, Mailer(), BASE, row_id, datetime.now(UTC)) == "deferred"
    assert not receiver.deliveries()


def test_newly_confidential_event_during_dns_is_marked_withheld(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Becomes confidential")
    worker.match(accounts)

    def resolve_and_withdraw_confidentially(host):
        corpus = store.load()
        next(r for r in corpus.rights if r.source_id == "ng-foi-act-2011").metadata_public = False
        store.save(corpus)
        return ["93.184.216.34"]

    hooks.sender.resolver = resolve_and_withdraw_confidentially
    result = deliver(accounts, hooks, Mailer(), BASE)
    assert result.get("withheld") == 1
    assert not receiver.deliveries()
    assert delivery(accounts)["state"] == "withheld"


def test_late_200_after_endpoint_disabled_records_delivered_without_reviving_endpoint(world):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    change(store, "Late 200 after disable")
    worker.match(accounts)

    def transport_disabling_midflight(url, address, body, headers):
        with accounts.engine.begin() as db:
            db.execute(
                text(
                    f"UPDATE {accounts._t(db, 'webhook_endpoint')} SET state='disabled', revision=revision+1"
                )
            )
        return receiver(url, address, body, headers)

    hooks.sender = Sender(resolver=lambda host: ["93.184.216.34"], transport=transport_disabling_midflight)
    result = deliver(accounts, hooks, Mailer(), BASE)
    assert result.get("delivered") == 1
    assert delivery(accounts)["state"] == "delivered"
    with accounts.engine.connect() as db:
        assert db.scalar(text(f"SELECT state FROM {accounts._t(db, 'webhook_endpoint')}")) == "disabled"


def test_endpoint_failing_second_transaction_respects_instance_fence(world, monkeypatch):
    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, _, org = world
    with accounts.engine.begin() as db:
        row = dict(
            db.execute(
                text(
                    f"SELECT id AS endpoint_id, url, organisation_id, revision AS endpoint_revision"
                    f" FROM {accounts._t(db, 'webhook_endpoint')}"
                )
            )
            .mappings()
            .one()
        )
        # Pre-seed consecutive_failures to FAILING_AFTER - 1 so the first UPDATE crosses the threshold.
        db.execute(
            text(f"UPDATE {accounts._t(db, 'webhook_endpoint')} SET consecutive_failures=:c WHERE id=:e"),
            {"c": webhooks.FAILING_AFTER - 1, "e": row["endpoint_id"]},
        )

    calls = {"n": 0}
    real_require = accounts._require_instance

    def fence_on_second_tx(conn):
        calls["n"] += 1
        if calls["n"] == 2:
            raise AccountError(503, "temporarily_unavailable", "Account service paused for recovery.")
        return real_require(conn)

    monkeypatch.setattr(accounts, "_require_instance", fence_on_second_tx)
    with pytest.raises(AccountError, match="paused"):
        webhooks._endpoint_failed(accounts, Mailer(), BASE, row, "503", datetime.now(UTC))
    with accounts.engine.connect() as db:
        assert db.scalar(text(f"SELECT state FROM {accounts._t(db, 'webhook_endpoint')}")) == "active"


def test_two_owner_notice_mail_skips_owner_suspended_after_composition_and_retry(world):
    from accounts import mail as mail_mod

    endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner1, org = world
    second = accounts.sign_in(
        issuer="https://login.example.test/",
        subject="email|b",
        method="email",
        email="b@example.org",
        label="b",
    )
    accounts.accept_policies(second["id"], dict(policies.CURRENT))
    with accounts.engine.begin() as db:
        db.execute(
            text(
                f"INSERT INTO {accounts._t(db, 'membership')} (id, organisation_id, person_id, role)"
                " VALUES (:id, :o, :p, 'owner')"
            ),
            {"id": new_id("mem"), "o": org, "p": second["id"]},
        )
        row = dict(
            db.execute(
                text(
                    f"SELECT id AS endpoint_id, url, organisation_id, revision AS endpoint_revision"
                    f" FROM {accounts._t(db, 'webhook_endpoint')}"
                )
            )
            .mappings()
            .one()
        )

    delivered_to: list[str] = []

    class RetryingClient:
        def __init__(self):
            self.attempts: dict[str, int] = {}

        def post(self, url, *, json, headers):
            addr = json["to"][0]
            self.attempts[addr] = self.attempts.get(addr, 0) + 1
            if addr == "b@example.org" and self.attempts[addr] == 1:
                # Suspend b@example.org during the retry backoff before attempt 2!
                with accounts.engine.begin() as db:
                    db.execute(
                        text(f"UPDATE {accounts._t(db, 'person')} SET state='suspended' WHERE id=:p"),
                        {"p": second["id"]},
                    )
                return type("Resp", (), {"status_code": 503})()
            delivered_to.append(addr)
            return type("Resp", (), {"status_code": 200})()

    real_mailer = mail_mod.Mailer(
        "test-key", "no-reply@example.org", "help@example.org", client=RetryingClient()
    )
    webhooks._endpoint_state(accounts, real_mailer, BASE, row, "disabled", "answered 410 Gone")
    assert delivered_to == ["a@example.org"]


@pytest.mark.parametrize("other", [False, True])
def test_changed_filters_end_queued_dispatch_but_keep_inbox_history(world, other):
    from test_postgres_series_publishing import GAZETTE, appearance, export, run

    from changes import digests

    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    run(store, export(appearance(1, "ng-foi-act-2011")))
    watches = Watches(accounts)
    selected = {"collection": [GAZETTE], "q": "information"}
    monitor = watches.create(owner, organisation, {"name": "A", "filters": selected, "email": "weekly"})
    ids = [monitor["id"]]
    if other:
        ids.append(
            watches.create(owner, organisation, {"name": "B", "filters": NIGERIA, "email": "weekly"})["id"]
        )
    hooks.create(owner, organisation, {"url": URL, "watch_ids": ids})
    worker.match(accounts)
    change(store, "Information published.")
    assert worker.match(accounts) == len(ids)
    window = {
        "person_id": owner,
        "cadence": "weekly",
        "window_start": datetime.now(UTC) - timedelta(days=1),
        "window_end": datetime.now(UTC) + timedelta(days=1),
    }

    def groups():
        with accounts.engine.connect() as conn:
            return digests.prepare(accounts, watches, conn, BASE, window).groups

    assert groups()[0][0] == ids[0]
    watches.update(owner, organisation, ids[0], {"name": "A renamed", "filters": {"q": "unrelated"}})
    assert len(watches.inbox(owner, organisation, BASE, watch_id=ids[0])["items"]) == 1
    if other:
        # Returning to identical filters starts a fresh interval, too.
        watches.update(owner, organisation, ids[0], {"filters": selected})
    prepared = groups()
    deliver(accounts, hooks, Mailer(), BASE)
    assert [p["watch_ids"] for p, _ in receiver.deliveries()] == ([ids[1:]] if other else [])
    assert [group[0] for group in prepared] == ids[1:]
    if other:
        assert "also_matched" not in prepared[0][2][0]
    else:
        assert delivery(accounts)["state"] == "withheld"


def test_filter_edit_between_delivery_attempts_stops_the_retry(world):
    _, monitor = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    change(store, "Retry only while authorised.")
    worker.match(accounts)
    receiver.answers = [(500, {})]
    deliver(accounts, hooks, Mailer(), BASE)
    pending = delivery(accounts)
    assert pending["state"] == "pending"
    Watches(accounts).update(owner, organisation, monitor["id"], {"filters": {"q": "unrelated"}})
    deliver(accounts, hooks, Mailer(), BASE, now=pending["next_attempt_at"])
    assert len(receiver.deliveries()) == 1
    assert delivery(accounts)["state"] == "withheld"


def test_filter_change_keeps_the_notice_addressed_to_everyone(world, monkeypatch):
    from changes import admin

    _, monitor = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", "ng-cbn-act-2007"]) == 0
    assert worker.match(accounts) == 1
    Watches(accounts).update(owner, organisation, monitor["id"], {"filters": {"q": "unrelated"}})
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [(payload, _)] = receiver.deliveries()
    assert payload["event"]["event_type"] == "withdrawal"
    assert payload["event"]["work"] is None
