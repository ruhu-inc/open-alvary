"""M11b-04 (M11-T7, the destination part): a webhook receives a monitor's reviewed references only on
that monitor's own consent, for that address, and a delivery is sent only under the consent it was
queued under. Listing references on a monitor sends them to its inbox and its email, and nowhere else.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_m11b_references import CBN, CONSTITUTION, FOI, refer, unrefer
from test_postgres_monitor_boundaries import colleague
from test_postgres_watches import digests_at, person
from test_postgres_webhooks import BASE, NIGERIA, URL, Mailer, change, plan
from test_postgres_webhooks import world as world

from accounts.store import AccountError
from changes import webhooks, worker
from changes.watches import KINDS, Watches
from changes.webhooks import ADDRESS_FIRST, REFERENCE_CONSENT, REFERENCES_NOT_LISTED, deliver
from schema.models import Amendment

pytestmark = pytest.mark.postgres
OTHER = "https://other.example.org/hook"
WITH_REFERENCES = NIGERIA | {"type": [*KINDS, "reference_recorded"]}


@pytest.fixture
def two(world):
    """Two monitors that list references, both attached to one endpoint; neither consented."""
    store, accounts, hooks, receiver, owner, organisation = world
    plan(accounts, organisation, "developer")
    watches = Watches(accounts)
    first = watches.create(owner, organisation, {"name": "First", "filters": WITH_REFERENCES})["id"]
    second = watches.create(owner, organisation, {"name": "Second", "filters": WITH_REFERENCES})["id"]
    endpoint = hooks.create(owner, organisation, {"url": URL, "watch_ids": [first, second]})["endpoint"]["id"]
    worker.match(accounts)
    return world, watches, endpoint, first, second


def allow(two, *monitors, **more):
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, _, _ = two
    return hooks.update(owner, organisation, endpoint, {"reference_watch_ids": list(monitors)} | more)


def sent(receiver, kind="reference_recorded"):
    return [payload for payload, _ in receiver.deliveries() if payload["event"]["event_type"] == kind]


def rows(accounts, table, where="true"):
    with accounts.engine.connect() as conn:
        found = conn.execute(text(f"SELECT * FROM {accounts._t(conn, table)} WHERE {where}")).mappings()
        return [dict(r) for r in found]


def references(accounts):
    return [r for r in rows(accounts, "webhook_delivery") if r["contributors"] is not None]


def generations(accounts):
    return {r["watch_id"]: r["consent_generation"] for r in rows(accounts, "webhook_endpoint_watch")}


def test_listing_references_on_a_monitor_sends_them_to_no_webhook(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    shown = hooks.get(owner, organisation, endpoint)
    assert shown["reference_candidate_ids"] == sorted([first, second]) and shown["reference_watch_ids"] == []
    assert shown["reference_consent"] == REFERENCE_CONSENT and "asked again" in REFERENCE_CONSENT
    refer(store, FOI, CONSTITUTION)
    change(store, "An ordinary change.")
    assert worker.match(accounts) == 4  # both monitors, both changes: the inbox has them all
    shown = watches.inbox(owner, organisation, BASE)["items"]  # each once, naming the other monitor
    assert sorted(i["event"]["event_type"] for i in shown) == ["metadata_corrected", "reference_recorded"]
    assert all(len(i["also"]) == 1 for i in shown)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    assert [p["event"]["event_type"] for p, _ in receiver.deliveries()] == ["metadata_corrected"]
    assert references(accounts) == []  # the reference was never queued for it
    # A monitor that does not list references has nothing to allow, nor has one not attached.
    plain = watches.create(owner, organisation, {"name": "Plain", "filters": NIGERIA})["id"]
    loose = watches.create(owner, organisation, {"name": "Loose", "filters": WITH_REFERENCES})["id"]
    hooks.update(owner, organisation, endpoint, {"watch_ids": [first, second, plain]})
    with pytest.raises(AccountError) as unlisted:
        allow(two, plain)
    assert (unlisted.value.code, unlisted.value.message) == ("references_not_listed", REFERENCES_NOT_LISTED)
    for wrong in ([loose], ["wat_unknown"], "all", [1]):
        with pytest.raises(AccountError) as refused:
            hooks.update(owner, organisation, endpoint, {"reference_watch_ids": wrong})
        assert refused.value.code == "invalid_input"
    assert hooks.get(owner, organisation, endpoint)["reference_candidate_ids"] == sorted([first, second])
    assert not [r for r in rows(accounts, "webhook_endpoint_watch") if r["allow_reference_events"]]


def test_a_consented_monitors_reference_is_delivered_and_only_its_own(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    assert allow(two, first)["reference_watch_ids"] == [first]
    [held] = rows(accounts, "webhook_endpoint_watch", "allow_reference_events")
    assert (held["watch_id"], held["consented_url_revision"], held["consented_url_hash"]) == (
        first,
        1,
        webhooks.url_hash(URL),
    )
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    [queued] = references(accounts)
    assert queued["watch_ids"] == [first]  # the second monitor matched too, and is no part of it
    [contributor] = queued["contributors"]
    assert contributor == {
        "watch_id": first,
        "watch_revision": held["consented_watch_revision"],
        "consent_generation": held["consent_generation"],
        "url_revision": 1,
    }
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [payload] = sent(receiver)
    assert payload["watch_ids"] == [first] and payload["event"]["reference"]["by"]["id"] == FOI
    assert payload["event"]["treatment"] is None and "treatment" not in json.dumps(
        payload["event"]["reference"]
    )
    # Its withdrawal goes the same way; consent taken back, nothing more does.
    unrefer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    assert sent(receiver)[-1]["event"]["reference"]["review_state"] == "withdrawn"
    assert allow(two)["reference_watch_ids"] == []
    refer(store, CBN, CONSTITUTION)
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 0 and len(sent(receiver)) == 2


def test_consent_for_one_address_never_reaches_another(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first, second)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    assert len(references(accounts)) == 1  # queued for the first address
    # Consent cannot ride along with a change of address.
    with pytest.raises(AccountError) as together:
        allow(two, first, url=OTHER)
    assert (together.value.code, together.value.message) == ("invalid_input", ADDRESS_FIRST)
    moved = hooks.update(owner, organisation, endpoint, {"url": OTHER})
    assert (moved["url"], moved["state"]) == (OTHER, "active")  # the new address answered its challenge
    assert moved["reference_watch_ids"] == [] and moved["reference_candidate_ids"] == sorted([first, second])
    [endpoint_row] = rows(accounts, "webhook_endpoint")
    assert endpoint_row["url_revision"] == 2
    assert not [r for r in rows(accounts, "webhook_endpoint_watch") if r["allow_reference_events"]]
    assert deliver(accounts, hooks, Mailer(), BASE) == {
        "delivered": 0,
        "failed": 0,
        "withheld": 1,
        "abandoned": 0,
    }
    assert sent(receiver) == []
    # A description edit, a pause and a rotation are not a change of address.
    hooks.update(owner, organisation, endpoint, {"description": "Renamed"})
    hooks.rotate(owner, organisation, endpoint)
    assert rows(accounts, "webhook_endpoint")[0]["url_revision"] == 2
    # Allowed again for the new address, what is recorded from now on goes there.
    assert allow(two, first)["reference_watch_ids"] == [first]
    refer(store, CBN, CONSTITUTION)
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [payload] = sent(receiver)
    assert payload["watch_ids"] == [first] and payload["event"]["reference"]["by"]["id"] == CBN
    # Back to the first address: the consent given for it long ago does not come back with it.
    back = hooks.update(owner, organisation, endpoint, {"url": URL})
    assert back["reference_watch_ids"] == [] and rows(accounts, "webhook_endpoint")[0]["url_revision"] == 3


@pytest.mark.parametrize("envelope", ["full", "minimal", "retry"])
def test_a_monitor_consented_anew_does_not_revive_what_was_queued_under_the_old_consent(
    two, envelope, monkeypatch
):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first, second)
    before = generations(accounts)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    [queued] = references(accounts)
    assert queued["watch_ids"] == sorted([first, second]) and len(queued["contributors"]) == 2
    # The first monitor is detached, attached again and allowed again, at the same address, before the
    # delivery is sent.
    hooks.update(owner, organisation, endpoint, {"watch_ids": [second]})
    hooks.update(owner, organisation, endpoint, {"watch_ids": [first, second]})
    assert allow(two, first, second)["reference_watch_ids"] == sorted([first, second])
    after = generations(accounts)
    assert after[second] == before[second] and after[first] > max(before.values())
    now = datetime.now(UTC)
    if envelope == "minimal":
        monkeypatch.setattr(webhooks, "MAX_BODY", 400)
    if envelope == "retry":
        receiver.answers.append((500, {}))
        assert deliver(accounts, hooks, Mailer(), BASE, now=now)["failed"] == 1
        now += timedelta(hours=1)
    assert deliver(accounts, hooks, Mailer(), BASE, now=now)["delivered"] == 1
    envelopes = sent(receiver) if envelope != "minimal" else [p for p, _ in receiver.deliveries()]
    assert len(envelopes) == (2 if envelope == "retry" else 1)
    assert all(payload["watch_ids"] == [second] for payload in envelopes)  # never the first monitor
    assert all(payload.get("truncated", False) == (envelope == "minimal") for payload in envelopes)
    # What is recorded after the new consent goes to both.
    refer(store, CBN, CONSTITUTION)
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE, now=now + timedelta(minutes=1))["delivered"] == 1
    assert [p for p, _ in receiver.deliveries()][-1]["watch_ids"] == sorted([first, second])


def test_a_monitor_allowed_after_the_match_is_no_part_of_it_and_with_none_left_nothing_is_sent(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, second)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    allow(two, first, second)  # the first monitor is allowed only now
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    assert [payload["watch_ids"] for payload in sent(receiver)] == [[second]]
    # Every contributing consent gone before it is sent: suppressed whole.
    refer(store, CBN, CONSTITUTION)
    worker.match(accounts)
    allow(two)
    allow(two, first, second)
    assert deliver(accounts, hooks, Mailer(), BASE)["withheld"] == 1 and len(sent(receiver)) == 1
    assert [r["state"] for r in references(accounts)] == ["delivered", "withheld"]


def test_a_consent_that_ends_while_the_delivery_is_on_its_way_is_honoured(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first, second)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    resolve, ended = hooks.sender.resolver, []

    def ending(host):
        # After the body was made and signed, and before anything is sent.
        if not ended:
            ended.append(allow(two, second))
        return resolve(host)

    hooks.sender.resolver = ending
    now = datetime.now(UTC) + timedelta(seconds=1)  # whichever clock is ahead
    assert deliver(accounts, hooks, Mailer(), BASE, now=now).get("deferred") == 1
    assert sent(receiver) == [] and references(accounts)[0]["state"] == "pending"
    # The next attempt names the monitor that is left, alone.
    assert deliver(accounts, hooks, Mailer(), BASE, now=now + timedelta(minutes=16))["delivered"] == 1
    assert [payload["watch_ids"] for payload in sent(receiver)] == [[second]]


def test_every_consent_ended_while_it_is_on_its_way_and_nothing_is_sent(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first)
    refer(store, FOI, CONSTITUTION)
    change(store, "An ordinary change.")
    worker.match(accounts)
    # Consent is recorded with a reference's delivery, and with no other.
    ordinary = [r for r in rows(accounts, "webhook_delivery") if r["contributors"] is None]
    assert len(ordinary) == 1 and len(references(accounts)) == 1
    resolve, ended = hooks.sender.resolver, []

    def ending(host):
        if not ended:
            ended.append(allow(two))
        return resolve(host)

    hooks.sender.resolver = ending
    counts = deliver(accounts, hooks, Mailer(), BASE)
    assert (counts["delivered"], counts["withheld"]) == (1, 1) and sent(receiver) == []
    assert references(accounts)[0]["state"] == "withheld"


@pytest.mark.parametrize(
    "behind",
    [
        "UPDATE {endpoint} SET url = 'https://elsewhere.example.org/hook'",
        "UPDATE {endpoint} SET url_revision = url_revision + 1",
        "UPDATE {watch} SET revision = revision + 1",
    ],
)
def test_a_consent_stands_only_for_the_address_and_the_monitor_it_names(two, behind):
    """Whatever else changes them: the consent is compared with the address and the monitor as they
    are, not trusted because nothing was seen to take it back."""
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    with accounts.engine.begin() as conn:
        tables = {
            "endpoint": accounts._t(conn, "webhook_endpoint"),
            "watch": accounts._t(conn, "watch"),
        }
        conn.execute(text(behind.format(**tables)))
        assert webhooks.reference_consents(conn, accounts) == {}
    refer(store, CBN, CONSTITUTION)
    worker.match(accounts)
    assert len(references(accounts)) == 1  # nothing more is queued
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 0 and sent(receiver) == []


def test_an_edit_of_the_monitor_ends_its_consent(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first, second)
    before = generations(accounts)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    watches.update(owner, organisation, first, {"name": "First, renamed"})
    assert hooks.get(owner, organisation, endpoint)["reference_watch_ids"] == [second]
    after = generations(accounts)
    assert after[first] != before[first] and after[second] == before[second]
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    assert [payload["watch_ids"] for payload in sent(receiver)] == [[second]]
    # A monitor that stops listing references is no candidate any more.
    watches.update(owner, organisation, second, {"filters": NIGERIA})
    shown = hooks.get(owner, organisation, endpoint)
    assert (shown["reference_candidate_ids"], shown["reference_watch_ids"]) == ([first], [])


def test_saving_again_keeps_each_standing_consent_as_it_is(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first, second)
    before = generations(accounts)
    allow(two, first, second)
    hooks.update(owner, organisation, endpoint, {"watch_ids": [first, second], "description": "Same"})
    assert generations(accounts) == before
    third = watches.create(owner, organisation, {"name": "Third", "filters": WITH_REFERENCES})["id"]
    hooks.update(owner, organisation, endpoint, {"watch_ids": [first, second, third]})
    after = generations(accounts)
    assert {w: after[w] for w in (first, second)} == before and after[third] > max(before.values())
    assert hooks.get(owner, organisation, endpoint)["reference_watch_ids"] == sorted([first, second])
    allow(two, first)
    assert generations(accounts)[first] == before[first] and generations(accounts)[second] != before[second]


def test_a_colleagues_private_monitor_keeps_its_consent_when_another_member_saves(two):
    """KR-ORG-01: the other member is shown neither the monitor nor its consent, so leaves both alone."""
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    plan(accounts, organisation, "team")
    member = colleague(accounts, owner, organisation)
    with accounts.engine.begin() as conn:
        conn.execute(
            text(f"UPDATE {accounts._t(conn, 'watch')} SET visibility = 'organisation' WHERE id = :w"),
            {"w": second},
        )
    allow(two, first, second)
    before = generations(accounts)
    seen = hooks.get(member, organisation, endpoint)
    assert first not in str(seen) and seen["reference_watch_ids"] == [second]
    hooks.update(member, organisation, endpoint, {"reference_watch_ids": []})
    after = generations(accounts)
    assert after[first] == before[first] and after[second] != before[second]
    assert hooks.get(owner, organisation, endpoint)["reference_watch_ids"] == [first]


def test_what_an_endpoint_receives_is_part_of_what_an_old_tab_may_not_overwrite(two):
    """F19: a consent, and which monitors are attached, changed and the revision did not."""
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, first, second = two

    def update(revision, **data):
        return hooks.update(owner, organisation, endpoint, data | {"revision": revision})["revision"]

    opened = hooks.get(owner, organisation, endpoint)["revision"]
    after = update(opened, reference_watch_ids=[first])
    assert after == opened + 1
    for stale in ({"reference_watch_ids": [second]}, {"watch_ids": [first]}, {"description": "Old"}):
        with pytest.raises(AccountError) as refused:
            update(opened, **stale)
        assert refused.value.code == "revision_conflict"
    detached = update(after, watch_ids=[first])
    assert detached == after + 1
    with pytest.raises(AccountError) as refused:
        hooks.delete(owner, organisation, endpoint, revision=after)
    assert refused.value.code == "revision_conflict"
    assert update(detached, watch_ids=[first], reference_watch_ids=[first]) == detached  # nothing changed
    assert update(detached, reference_watch_ids=[]) == detached + 1  # and taking consent back is a change
    assert hooks.get(owner, organisation, endpoint)["reference_watch_ids"] == []


def test_what_a_private_monitor_matched_is_not_shown_to_another_member(two):
    """F14, KR-ORG-02: the deliveries named the event, and any manager could have it sent again."""
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, first, second = two
    plan(accounts, organisation, "team")
    member = colleague(accounts, owner, organisation)
    change(store, "An ordinary change.")
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [mine] = hooks.deliveries(owner, organisation, endpoint)["deliveries"]
    [theirs] = hooks.deliveries(member, organisation, endpoint)["deliveries"]
    assert not mine["private"] and mine["event_id"] and mine["event_type"]
    assert theirs["private"] and theirs["state"] == "delivered" and theirs["id"] == mine["id"]
    assert (theirs["event_id"], theirs["event_revision"], theirs["event_type"]) == (None, None, None)
    with pytest.raises(AccountError) as refused:
        hooks.replay(member, organisation, endpoint, theirs["id"])
    assert refused.value.code == "role_forbidden" and "private monitor" in str(refused.value)
    with accounts.engine.begin() as conn:  # one of the monitors it is from is everyone's: so is the event
        conn.execute(
            text(f"UPDATE {accounts._t(conn, 'watch')} SET visibility = 'organisation' WHERE id = :w"),
            {"w": second},
        )
    [shown] = hooks.deliveries(member, organisation, endpoint)["deliveries"]
    assert shown["event_id"] == mine["event_id"] and hooks.replay(member, organisation, endpoint, shown["id"])


def test_a_replay_is_sent_only_under_the_consent_the_first_delivery_had(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    allow(two, first)
    refer(store, FOI, CONSTITUTION)
    worker.match(accounts)
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [original] = references(accounts)
    hooks.replay(owner, organisation, endpoint, original["id"])
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    assert [payload["watch_ids"] for payload in sent(receiver)] == [[first], [first]]
    # Consent taken back and given again: a replay does not give it for what went before.
    allow(two)
    allow(two, first)
    hooks.replay(owner, organisation, endpoint, original["id"])
    assert deliver(accounts, hooks, Mailer(), BASE)["withheld"] == 1 and len(sent(receiver)) == 2


def test_many_references_are_one_digest_for_a_member_with_email_and_none_for_one_without(two):
    (store, accounts, hooks, receiver, owner, organisation), watches, endpoint, first, second = two
    other, other_organisation = person(accounts, "bola")
    plan(accounts, other_organisation, "developer")
    quiet = watches.create(
        other, other_organisation, {"name": "No email", "filters": WITH_REFERENCES, "email": "off"}
    )
    only = NIGERIA | {"type": ["reference_recorded", "withdrawal"]}
    first = watches.create(owner, organisation, {"name": "References", "filters": only, "email": "weekly"})[
        "id"
    ]
    worker.match(accounts)
    # 500 public records, each citing the Constitution: 500 references on one record.
    corpus = store.load()
    model = next(s for s in corpus.sources if s.id == FOI)
    rights = next(r for r in corpus.rights if r.source_id == FOI)
    for n in range(500):
        work = f"ng-citing-{n:03d}"
        corpus.sources.append(model.model_copy(update={"id": work, "title": f"Citing Act {n:03d}"}))
        corpus.rights.append(rights.model_copy(update={"id": f"rights-{work}", "source_id": work}))
    store.save(corpus)
    worker.match(accounts)
    corpus = store.load()
    for n in range(500):
        work = f"ng-citing-{n:03d}"
        corpus.amendments.append(
            Amendment(
                id=f"link-{work}-cites",
                source_id=work,
                target_source_id=CONSTITUTION,
                kind="cites",
                evidence_url="https://example.org/cited",
                verified=True,
            )  # fmt: skip
        )
    store.save(corpus)
    later = datetime.now(UTC) + timedelta(days=8)
    mailer = Mailer()
    digests_at(accounts, mailer, later)
    inbox = watches.inbox(owner, organisation, BASE, watch_id=first, limit=1000)["items"]
    assert len([i for i in inbox if i["event"]["event_type"] == "reference_recorded"]) == 500
    assert (
        len(watches.inbox(other, other_organisation, BASE, watch_id=quiet["id"], limit=1000)["items"]) >= 500
    )
    [message] = mailer.sent
    assert message.to == "a@example.org" and "500 changes" in message.subject
    assert message.text.count("Reviewed reference to") == 50  # the rest are counted, not listed
    assert "No assessment of judicial treatment." in message.text and "treatment_recorded" not in message.text
    # No webhook was allowed: none of the 500 was queued for the endpoint.
    assert references(accounts) == []


def test_the_revision_goes_back_only_before_a_consent_is_given(pg_engine, world):
    store, accounts, hooks, receiver, owner, organisation = world
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0085")
        command.upgrade(config, "head")
    plan(accounts, organisation, "developer")
    monitor = Watches(accounts).create(owner, organisation, {"name": "M", "filters": WITH_REFERENCES})["id"]
    endpoint = hooks.create(owner, organisation, {"url": URL, "watch_ids": [monitor]})["endpoint"]["id"]
    hooks.update(owner, organisation, endpoint, {"reference_watch_ids": [monitor]})
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="CHANGES_REFERENCE_EVENTS=off"):
            command.downgrade(config, "0085")
    # An attachment made before this revision has no consent, and a generation of its own.
    migrate(pg_engine)
    assert len(set(generations(accounts).values())) == len(generations(accounts))


@pytest.mark.parametrize("lost", ["detached", "reattached", "paused", "missing match", "monitor paused"])
def test_ordinary_shared_delivery_names_only_remaining_authorised_monitors(two, lost):
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, first, second = two
    change(store, "Two ordinary matches.")
    assert worker.match(accounts) == 2
    if lost in {"detached", "reattached"}:
        hooks.update(owner, organisation, endpoint, {"watch_ids": [second]})
        if lost == "reattached":
            hooks.update(owner, organisation, endpoint, {"watch_ids": [first, second]})
    else:
        with accounts.engine.begin() as conn:
            statement = {
                "paused": f"UPDATE {accounts._t(conn, 'webhook_endpoint_watch')} SET paused_at=now(),"
                " paused_reason='withdrawal_required' WHERE watch_id=:w",
                "monitor paused": f"UPDATE {accounts._t(conn, 'watch')} SET state='paused' WHERE id=:w",
                "missing match": f"DELETE FROM {accounts._t(conn, 'inbox_item')} WHERE watch_id=:w",
            }[lost]
            conn.execute(text(statement), {"w": first})
    assert deliver(accounts, hooks, Mailer(), BASE)["delivered"] == 1
    [payload] = sent(receiver, "metadata_corrected")
    assert payload["watch_ids"] == [second]


def test_ordinary_delivery_losing_all_contributors_during_resolution_sends_nothing(two):
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, first, second = two
    change(store, "An ordinary match.")
    worker.match(accounts)

    def resolve(host):
        with accounts.engine.begin() as conn:
            conn.execute(text(f"DELETE FROM {accounts._t(conn, 'webhook_endpoint_watch')}"))
        return ["93.184.216.34"]

    hooks.sender.resolver = resolve
    assert deliver(accounts, hooks, Mailer(), BASE)["withheld"] == 1
    assert not receiver.deliveries()


def test_an_ordinary_change_queued_for_one_address_cannot_follow_it_to_another(two):
    (store, accounts, hooks, receiver, owner, organisation), _, endpoint, first, second = two
    change(store, "Bound to the original address.")
    worker.match(accounts)
    hooks.update(owner, organisation, endpoint, {"url": OTHER})
    assert deliver(accounts, hooks, Mailer(), BASE)["withheld"] == 1
    assert not receiver.deliveries()
