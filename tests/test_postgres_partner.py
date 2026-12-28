"""Q10-T6 and Q10-T7: a partner's system and an organisation's connection, each taken through what goes wrong.

The partner's receiver is written as the webhook guide says to write one, and nothing else is assumed of it."""

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_api_v1 import _rpc26, grant, key
from test_postgres_api_v1 import api as api
from test_postgres_webhooks import BASE, Mailer, change, deliver, delivery, endpoint_with_monitor
from test_postgres_webhooks import world as world

from accounts.store import AccountError
from api.main import create_app
from changes import admin, worker
from changes.webhooks import verify_signature
from schema.models import Amendment

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "clients" / "python"))
import open_alvary_client as oa  # noqa: E402

pytestmark = pytest.mark.postgres
FOI, CBN = "ng-foi-act-2011", "ng-cbn-act-2007"


class Partner:
    """Checks each delivery, keeps the highest revision of each change, and applies a revision once."""

    def __init__(self, secret):
        self.secret, self.held, self.effects, self.seen = secret, {}, [], set()
        self.lose_the_answer = 0

    def receive(self, body, headers):
        signed = headers["Open-Alvary-Timestamp"], headers["Open-Alvary-Signature"]
        if not verify_signature(self.secret, body, *signed):
            return 401
        message = json.loads(body)
        if message["delivery_id"] in self.seen:
            return 204
        self.apply(message["event"])
        self.seen.add(message["delivery_id"])
        return 204

    def apply(self, event):
        change = event["feed_epoch"], event["event_id"]
        if event["event_revision"] > self.held.get(change, 0):
            self.held[change] = event["event_revision"]
            self.effects.append((event["event_id"], event["event_revision"]))

    def __call__(self, url, address, body, headers):
        status = self.receive(body, headers)
        if self.lose_the_answer:
            self.lose_the_answer -= 1
            raise ConnectionResetError("the connection closed before the answer")
        return status, {}, b""


@pytest.fixture
def partnership(world):
    created, monitor = endpoint_with_monitor(world)
    store, accounts, hooks, receiver, owner, organisation = world
    partner = Partner(created["secret"])
    hooks.sender.transport = partner
    feed = TestClient(create_app(store=store))
    return world, partner, created["endpoint"]["id"], feed


def test_a_change_applied_before_the_connection_dropped_has_one_effect(partnership):
    (store, accounts, hooks, *_), partner, _, _ = partnership
    change(store, "Applied, then the answer was lost.")
    worker.match(accounts)
    partner.lose_the_answer = 1
    deliver(accounts, hooks, Mailer(), BASE)
    first = delivery(accounts)
    assert first["state"] == "pending" and len(partner.effects) == 1  # we do not know it was applied
    deliver(accounts, hooks, Mailer(), BASE, now=first["next_attempt_at"])
    assert delivery(accounts)["state"] == "delivered" and len(partner.effects) == 1


def test_a_repeated_replayed_or_unsigned_notice_has_no_second_effect(partnership):
    (store, accounts, hooks, _, owner, organisation), partner, endpoint, _ = partnership
    sent = []
    hooks.sender.transport = lambda url, address, body, headers: (
        sent.append((body, headers)) or partner(url, address, body, headers)
    )
    change(store, "Told more than once.")
    worker.match(accounts)
    deliver(accounts, hooks, Mailer(), BASE)
    [(body, headers)] = sent
    assert partner.receive(body, headers) == 204  # the same delivery again
    hooks.replay(owner, organisation, endpoint, delivery(accounts)["id"])  # another delivery of it
    deliver(accounts, hooks, Mailer(), BASE)
    assert len(sent) == 2 and len(partner.effects) == 1
    changed = body + b" "
    wrong = {**headers, "Open-Alvary-Signature": "v1=" + "0" * 64}
    stale = {**headers, "Open-Alvary-Timestamp": str(int(headers["Open-Alvary-Timestamp"]) - 3600)}
    assert [partner.receive(*forged) for forged in ((changed, headers), (body, wrong), (body, stale))] == [
        401
    ] * 3
    assert len(partner.effects) == 1


def repeal(**more):
    return Amendment(
        id="link-made-up", source_id=FOI, target_source_id=CBN, kind="repeals",
        effective_date=date(2011, 5, 28), evidence_url="https://example.org/made-up-repeal", verified=True, **more,
    )  # fmt: skip


def edit(store, edited):
    corpus = store.load()
    edited(corpus)
    store.save(corpus)


def effects_of(feed, start):
    page = feed.get("/changes", params={"resume_token": start}).json()
    return [e for e in page["events"] if e["event_type"] == "legal_effect_recorded"]


def test_a_correction_that_arrives_first_is_not_undone_by_what_it_corrects(partnership):
    (store, *_), partner, _, feed = partnership
    start = feed.get("/changes", params={"start": "now"}).json()["resume_token"]
    edit(store, lambda c: c.amendments.append(repeal()))
    edit(store, lambda c: setattr(c.amendments[-1], "effective_date", date(2011, 6, 1)))
    recorded, corrected = effects_of(feed, start)
    assert recorded["event_id"] == corrected["event_id"] and corrected["event_revision"] == 2
    for event in (corrected, recorded, corrected):
        partner.apply(event)
    assert partner.effects == [(corrected["event_id"], 2)]


def test_an_expired_position_is_recovered_from_the_feed_without_what_is_no_longer_public(
    partnership, monkeypatch
):
    (store, accounts, hooks, *_), _, _, feed = partnership
    client = oa.Client("http://testserver", "k", transport=feed._transport)
    client.sync_changes()
    monkeypatch.setattr(admin, "engine_for", lambda: store.engine)
    assert admin.main(["withdraw-confidentially", "--work", CBN]) == 0
    assert admin.main(["new-epoch", "--reason", "Restore drill"]) == 0
    told = client.sync_changes()
    assert told.reset == "feed_reset"  # everything kept needs a check before it is used
    change(store, "After the restore.")
    assert client.sync_changes().events == 1  # and the feed is followed from its new start
    page = feed.get("/changes", params={"start": "earliest"})
    assert CBN not in feed.get("/changes").text and CBN not in page.text


def test_a_monitor_narrowed_or_access_ended_during_a_retry_sends_nothing_more_of_it(partnership):
    (store, accounts, hooks, _, _, organisation), partner, _, _ = partnership
    change(store, "Waiting to be retried.")
    worker.match(accounts)
    hooks.sender.transport = lambda *_: (500, {}, b"")
    deliver(accounts, hooks, Mailer(), BASE)
    waiting = delivery(accounts)
    assert waiting["state"] == "pending" and waiting["attempts"] == 1
    hidden = store.load()
    next(r for r in hidden.rights if r.source_id == FOI).metadata_public = False
    store.save(hidden)
    accounts.revoke_access("op", organisation, "Test")
    sent = []
    hooks.sender.transport = lambda url, address, body, headers: sent.append(body) or (200, {}, b"")
    deliver(accounts, hooks, Mailer(), BASE, now=waiting["next_attempt_at"])
    assert all(b"Waiting to be retried" not in body and FOI.encode() not in body for body in sent)
    with accounts.engine.connect() as conn:
        state = conn.scalar(
            text(f"SELECT state FROM {accounts._t(conn, 'webhook_delivery')} WHERE id = :d"),
            {"d": waiting["id"]},
        )
    assert state != "pending"


# --- Q10-T7 · the organisation's connection ----------------------------------------------------------


def second_organisation(accounts):
    signed = accounts.sign_in(
        issuer="https://login.example.test/", subject="email|b", method="email", email="b@example.org", label="b",
    )  # fmt: skip
    from accounts import policies

    accounts.accept_policies(signed["id"], dict(policies.CURRENT))
    return signed["id"], accounts.welcome(signed["id"], "Bola", "Bola")


def test_two_organisations_asking_the_same_each_get_their_own_answer_and_count(api):
    client, accounts, person, organisation = api
    other, elsewhere = second_organisation(accounts)
    grant(accounts, organisation)
    grant(accounts, elsewhere, scope={"jurisdictions": ["gh"]})
    ours, theirs = key(accounts, person, organisation), key(accounts, other, elsewhere)
    asked = {"q": "information"}
    for _ in range(2):  # and in turn: neither is given the other's answer, kept from the time before
        assert client.get("/api/v1/search", params=asked, headers=ours).json()["total"] >= 1
        assert client.get("/api/v1/search", params=asked, headers=theirs).json()["total"] == 0
    # Each sees its own use and its own keys, and neither can ask for the other's.
    assert [accounts.usage(*who)[0]["requests"] for who in ((person, organisation), (other, elsewhere))] == [
        2,
        2,
    ]
    with pytest.raises(AccountError):
        accounts.list_keys(other, organisation)


@pytest.mark.parametrize("surface", ["rest", "mcp"])
@pytest.mark.parametrize("ending", ["project-archived", "access-expired"])
def test_what_ends_while_an_answer_is_made_ends_that_answer(api, monkeypatch, surface, ending):
    from api.catalogue import LegacyCatalogue

    client, accounts, person, organisation = api
    grant(accounts, organisation)
    project = accounts.create_project(person, organisation, "Partner")
    made = accounts.create_key(person, organisation, kind="personal", name="partner", project_id=project)
    headers = {"Authorization": f"Bearer {made['secret']}"}

    def ask():
        if surface == "rest":
            return client.get(f"/api/v1/sources/{FOI}", headers=headers)
        params = {"name": "get_source", "arguments": {"source_id": FOI}}
        return _rpc26(client, "tools/call", params, headers=headers)

    before = ask()
    assert before.status_code == 200 and "Freedom of Information" in before.text
    real, done = LegacyCatalogue.source, []

    def end(*args, **kwargs):
        found = real(*args, **kwargs)
        if not done:
            done.append(True)
            if ending == "project-archived":
                accounts.archive_project(person, organisation, project, 1)
            else:
                accounts.revoke_access("op", organisation, "The grant ran out")
        return found

    monkeypatch.setattr(LegacyCatalogue, "source", end)
    overtaken = ask()
    assert done and overtaken.status_code in (401, 403)
    assert "Freedom of Information" not in overtaken.text
    support = overtaken.json().get("request_id") or overtaken.headers.get("x-request-id")
    assert support and overtaken.headers.get("x-request-id") == support


def test_throttled_then_cut_off_the_client_stops_and_says_so(api):
    """Its waits are what it was told to wait, it gives up in a bounded number of tries, and nothing it kept
    is passed off as checked."""

    class Clock:
        waits = []

        def now(self):
            return datetime.now(UTC)

        def sleep(self, seconds):
            self.waits.append(seconds)

    client, accounts, person, organisation = api
    grant(accounts, organisation, tier="tiny")
    secret = key(accounts, person, organisation)["Authorization"].removeprefix("Bearer ")
    asked = []

    import httpx

    class Counted(httpx.BaseTransport):
        cut = False

        def handle_request(self, request):
            asked.append(request.url.path)
            if self.cut:
                raise httpx.ConnectError("no route")
            return client._transport.handle_request(request)

    transport, clock = Counted(), Clock()
    partner = oa.Client("http://testserver/api/v1", secret, transport=transport, clock=clock)
    partner.sync_changes()
    partner.sync_changes()
    asked.clear()
    with pytest.raises(oa.RateLimited) as limited:
        partner.sync_changes()
    assert 1 <= len(asked) <= 3 and limited.value.retry_after >= 1
    assert all(wait >= 1 for wait in clock.waits)
    transport.cut = True
    asked.clear()
    with pytest.raises(oa.Unavailable):
        partner.sync_changes()
    assert len(asked) == 3


def test_an_administrator_finds_and_ends_the_connection_without_seeing_what_it_asked(api):
    client, accounts, person, organisation = api
    grant(accounts, organisation)
    used = accounts.create_key(person, organisation, kind="personal", name="partner server")
    accounts.create_key(person, organisation, kind="personal", name="spare")
    headers = {"Authorization": f"Bearer {used['secret']}"}
    question = "a private question about dismissal"
    assert client.get("/api/v1/search", params={"q": question}, headers=headers).status_code == 200
    listed = accounts.list_keys(person, organisation)
    [active] = [k for k in listed if k["last_used_at"]]
    assert active["name"] == "partner server"
    accounts.revoke_key(person, organisation, active["id"])
    assert client.get("/api/v1/search", params={"q": question}, headers=headers).status_code == 401
    seen = json.dumps(
        [accounts.list_keys(person, organisation), accounts.usage(person, organisation),
         accounts.audit_log(person, organisation)], default=str,
    )  # fmt: skip
    assert "dismissal" not in seen and used["secret"] not in seen
    with accounts.engine.connect() as conn:  # nor is it anywhere else an operator could read it
        schema = conn.scalar(text("SELECT current_schema()"))
        tables = conn.scalars(
            text("SELECT format('%I.%I', schemaname, tablename) FROM pg_tables WHERE schemaname LIKE :s"),
            {"s": f"{schema}%"},
        ).all()
        for table in tables:
            assert not conn.scalar(
                text(f"SELECT count(*) FROM {table} t WHERE t::text LIKE '%dismissal%'")
            ), table
