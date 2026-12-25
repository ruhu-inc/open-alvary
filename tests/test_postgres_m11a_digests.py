"""M11a (M11-T4): a digest window is claimed, written down, then sent. A crash at any point neither sends
it twice nor leaves it open for ever, and a window that may have been sent is sent again only as the same
email under the same key."""

from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_watches import BASE, NIGERIA, change, grant, person
from test_postgres_watches import world as world

from accounts.store import AccountError
from changes import worker
from changes.digests import HORIZON, MAX_ATTEMPTS, Digests
from changes.webhooks import Sealer

pytestmark = pytest.mark.postgres
SEALER = Sealer({"k": b"k" * 32}, "k")


class Crash(RuntimeError):
    pass


class Provider:
    """The mail provider as the worker meets it: it takes one message per idempotency key, however often
    that key is sent, and the worker may die just after it has."""

    def __init__(self):
        self.calls, self.accepted = [], {}
        self.crash = self.answer = self.before = None

    def deliver(self, message, *, before_send=None, idempotency_key=None):
        if self.before:
            self.before()
        if before_send is not None and not before_send():
            return "stopped"
        self.calls.append((idempotency_key, message))
        if self.answer:
            return self.answer
        self.accepted.setdefault(idempotency_key, message)
        if self.crash:
            self.crash = None
            raise Crash
        return "accepted"


def windows(accounts):
    with accounts.engine.connect() as conn:
        table = accounts._t(conn, "digest")
        return [
            dict(r) for r in conn.execute(text(f"SELECT * FROM {table} ORDER BY window_start")).mappings()
        ]


def alter(accounts, assignments, **values):
    with accounts.engine.begin() as conn:
        conn.execute(text(f"UPDATE {accounts._t(conn, 'digest')} SET {assignments}"), values)


def lapse(accounts):
    """The holder of every claim has run out of time."""
    alter(accounts, "attempt_lease_until = statement_timestamp() - interval '1 second'")


def links(accounts):
    with accounts.engine.connect() as conn:
        return conn.scalar(text(f"SELECT count(*) FROM {accounts._t(conn, 'unsubscribe_token')}"))


@pytest.fixture
def due(world):
    """One person with a weekly digest and two matched changes, the window due at ``later``."""
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watch = watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA, "email": "weekly"})
    worker.match(accounts)
    change(store, "One.")
    change(store, "Two.", work="ng-constitution-1999")
    later = datetime.now(UTC) + timedelta(days=8)
    assert worker.match(accounts, now=later) == 2
    return world, owner, organisation, watch, later


def run(accounts, provider, later, sealer=SEALER):
    return worker.digests(accounts, provider, BASE, now=later, sealer=sealer)


def crashed_after_acceptance(due):
    """The provider took the email and the worker died before saying so."""
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()
    provider.crash = True
    with pytest.raises(Crash):
        run(accounts, provider, later)
    [held] = windows(accounts)
    assert (held["outcome"], held["handoff_state"], held["attempts"]) == ("claimed", "prepared", 1)
    assert held["request_fingerprint"] and len(held["event_ids"]) == 2 and held["request_sealed"]
    assert len(provider.calls) == 1
    lapse(accounts)
    return provider


def test_a_window_waits_until_matching_has_completed_through_its_end(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA, "email": "weekly"})
    worker.match(accounts)
    change(store, "One.")
    assert worker.match(accounts) == 1  # completed through now, not through the window's end
    later, provider = datetime.now(UTC) + timedelta(days=8), Provider()
    assert run(accounts, provider, later) == 0 and windows(accounts) == [] and provider.calls == []

    # A matching pass that began before the window closed is still writing when the digest runs.
    with accounts.engine.connect() as held:
        writing = held.begin()
        held.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:matcher', 0))"))
        held.execute(
            text(f"UPDATE {accounts._t(held, 'matcher_checkpoint')} SET completed_through_at = :t"),
            {"t": later},
        )
        assert run(accounts, provider, later) == 0 and windows(accounts) == []  # not until it commits
        writing.commit()
    assert run(accounts, provider, later) == 1
    [window] = windows(accounts)
    assert (window["outcome"], window["event_count"], window["handoff_state"]) == ("sent", 1, "prepared")
    assert window["request_sealed"] is None and window["window_end"] <= later
    assert run(accounts, provider, later) == 0 and len(provider.calls) == 1  # once
    # A week with nothing in it closes too, once an idle pass has completed through it.
    week = later + timedelta(days=7)
    assert run(accounts, provider, week) == 0 and len(windows(accounts)) == 1
    assert worker.match(accounts, now=week) == 0
    assert run(accounts, provider, week) == 0
    assert [w["outcome"] for w in windows(accounts)] == ["sent", "empty"] and len(provider.calls) == 1
    # A pass that began earlier never moves the mark back.
    worker.match(accounts, now=later)
    with accounts.engine.connect() as conn:
        mark = conn.scalar(
            text(f"SELECT completed_through_at FROM {accounts._t(conn, 'matcher_checkpoint')}")
        )
    assert mark == week


def test_a_pass_that_stops_at_its_limit_has_not_completed(world, monkeypatch):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA, "email": "weekly"})
    worker.match(accounts)
    change(store, "One.")
    change(store, "Two.")
    monkeypatch.setattr(worker, "BATCH", 1)
    monkeypatch.setattr(worker, "PER_RUN", 1)
    later, provider = datetime.now(UTC) + timedelta(days=8), Provider()
    assert worker.match(accounts, now=later) == 1  # one of two: work is left
    assert run(accounts, provider, later) == 0 and windows(accounts) == []
    monkeypatch.setattr(worker, "PER_RUN", 10)
    assert worker.match(accounts, now=later) == 1
    assert run(accounts, provider, later) == 1 and windows(accounts)[0]["event_count"] == 2


def test_each_recipient_gets_what_they_may_have_and_only_those_who_take_email(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    grant(accounts, organisation, "team")
    shared = watches.create(
        owner,
        organisation,
        {"name": "Ours", "filters": NIGERIA, "visibility": "organisation", "email": "weekly"},
    )
    people = {}
    for name in ("chidi", "bola", "dayo"):
        people[name], _ = person(accounts, name)
        accounts.accept_invitation(
            people[name], accounts.invite(owner, organisation, f"{name}@example.org", "developer")
        )
        watches.set_email(people[name], organisation, shared["id"], "weekly")
    worker.match(accounts)
    change(store, "Stays public.")
    change(store, "Withdrawn before the digest.", work="ng-constitution-1999")
    corpus = store.load()
    next(r for r in corpus.rights if r.source_id == "ng-constitution-1999").metadata_public = False
    store.save(corpus)
    watches.mail_event("bounce", ["bola@example.org"])  # a permanent bounce
    watches.set_preferences(people["dayo"], {"email_on": False})
    later, provider = datetime.now(UTC) + timedelta(days=8), Provider()
    worker.match(accounts, now=later)
    assert run(accounts, provider, later) == 2
    assert sorted(m.to for _, m in provider.calls) == ["amina@example.org", "chidi@example.org"]
    for _, message in provider.calls:
        # The withdrawn record's own change is gone; the notice of a withdrawal names nothing.
        assert "Freedom of Information" in message.text and "Constitution" not in message.text
        assert "2 changes" in message.subject
    assert len({key for key, _ in provider.calls}) == 2  # each window its own key
    outcomes = {w["person_id"]: (w["outcome"], w["handoff_state"]) for w in windows(accounts)}
    assert outcomes[people["bola"]] == outcomes[people["dayo"]] == ("suppressed", "unattempted")
    assert outcomes[owner] == outcomes[people["chidi"]] == ("sent", "prepared")
    counts = {w["event_count"] for w in windows(accounts)}
    assert len(counts) == 1 and counts != {0}  # the same permitted changes for all four


def test_a_crash_before_anything_was_written_down_starts_again(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    digests = Digests(accounts, Provider(), BASE, SEALER)
    claim = digests.claim(owner, "weekly", *digests.window(owner, "weekly", later))
    assert claim["outcome"] == "claimed" and claim["attempts"] == 1  # and the worker dies here
    provider = Provider()
    assert run(accounts, provider, later) == 0 and provider.calls == []  # its holder still has time
    lapse(accounts)
    assert run(accounts, provider, later) == 1
    [window] = windows(accounts)
    assert (window["outcome"], window["attempts"], window["event_count"]) == ("sent", 2, 2)
    assert len(provider.calls) == 1 and provider.calls[0][0] == f"digest/{window['id']}"


def test_a_crash_after_the_provider_took_it_sends_the_same_email_under_the_same_key(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    assert run(accounts, provider, later) == 1
    [window] = windows(accounts)
    assert (window["outcome"], window["attempts"], window["request_sealed"]) == ("sent", 2, None)
    # Two calls to the provider, one message taken: the second was the first again.
    (key, first), (again_key, again) = provider.calls
    assert key == again_key == f"digest/{window['id']}" and first == again
    assert len(provider.accepted) == 1
    assert links(accounts) == 2  # one for the monitor, one for all: none made for the second send
    token = dict(again.headers)["List-Unsubscribe"].strip("<>").rsplit("/", 1)[1]
    assert watches.describe_unsubscribe(token)["scope"] == "all"


@pytest.mark.parametrize("attempts", [1, MAX_ATTEMPTS - 1, MAX_ATTEMPTS])
@pytest.mark.parametrize(
    "loss",
    [
        "no key to open the links",
        "the links are gone",
        "the links are not links",
        "the fingerprint is gone",
        "written down by halves",
    ],
)
def test_what_cannot_be_made_again_is_not_sent_again(due, loss, attempts):
    """With attempts left, on the last one, and with none: uncertain, and nothing more is sent."""
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    sealer = SEALER
    if loss == "no key to open the links":
        sealer = Sealer({"other": b"o" * 32}, "other")
    elif loss == "the links are gone":
        alter(accounts, "request_sealed = NULL")
    elif loss == "the links are not links":
        alter(accounts, "request_sealed = :s", s=SEALER.seal("5"))
    elif loss == "the fingerprint is gone":
        alter(accounts, "request_fingerprint = NULL")
    else:
        alter(accounts, "handoff_state = 'unattempted'")  # yet a fingerprint is there
    alter(accounts, "attempts = :n", n=attempts)
    assert run(accounts, provider, later, sealer) == 0
    [window] = windows(accounts)
    assert window["outcome"] == "uncertain" and window["request_sealed"] is None
    assert len(provider.calls) == 1  # the one before the crash
    # The inbox still has every match, and the next window starts where this one ended.
    assert len(watches.inbox(owner, organisation, BASE)["items"]) == 2
    assert Digests(accounts, provider, BASE, SEALER).window(owner, "weekly", later) is None


@pytest.mark.parametrize(
    "drift",
    [
        "address",
        "monitor name",
        "a change withdrawn",
        "email turned off",
        "organisation suspended",
        "every change",
    ],
)
def test_an_email_that_would_now_differ_is_never_sent_under_the_old_key(due, drift):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    expected = "uncertain"
    if drift == "address":
        with accounts.engine.begin() as conn:
            conn.execute(text(f"UPDATE {accounts._t(conn, 'person')} SET email = 'new@example.org'"))
    elif drift == "monitor name":
        watches.update(owner, organisation, watch["id"], {"name": "Renamed"})
    elif drift == "a change withdrawn":
        corpus = store.load()
        next(r for r in corpus.rights if r.source_id == "ng-constitution-1999").metadata_public = False
        store.save(corpus)
    elif drift == "email turned off":
        watches.set_preferences(owner, {"email_on": False})
        expected = "suppressed"
    elif drift == "organisation suspended":
        with accounts.engine.begin() as conn:
            conn.execute(text(f"UPDATE {accounts._t(conn, 'organisation')} SET state = 'suspended'"))
        expected = "suppressed"
    else:
        watches.update(owner, organisation, watch["id"], {"state": "paused"})
        expected = "suppressed"
    assert Digests(accounts, provider, BASE, SEALER).recover() == [expected]
    [window] = windows(accounts)
    assert window["outcome"] == expected and len(provider.calls) == 1 and len(provider.accepted) == 1


def test_a_worker_that_lost_its_claim_sends_nothing_more(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    digests = Digests(accounts, Provider(), BASE, SEALER)
    # Lost before anything was written down: nothing is kept, not even the links made for it.
    claim = digests.claim(owner, "weekly", *digests.window(owner, "weekly", later))
    alter(accounts, "claim_token = gen_random_uuid()")
    assert digests.attempt(claim) == "lost" and digests.mailer.calls == [] and links(accounts) == 0
    [window] = windows(accounts)
    assert (window["outcome"], window["handoff_state"], window["event_ids"]) == (
        "claimed",
        "unattempted",
        None,
    )
    # Lost between writing it down and the send, and again before a retry inside the mailer.
    lapse(accounts)
    for stolen_at in (1, 2):
        asked = []

        def steal(asked=asked, stolen_at=stolen_at):
            asked.append(1)
            if len(asked) == stolen_at:
                alter(accounts, "claim_token = gen_random_uuid()")

        class Retrying(Provider):
            def deliver(self, message, *, before_send=None, idempotency_key=None):
                for _ in range(3):  # as the real mailer retries a failure on the provider's side
                    answer = super().deliver(
                        message, before_send=before_send, idempotency_key=idempotency_key
                    )
                    if answer != "unknown":
                        return answer
                return "unknown"

        provider = Retrying()
        provider.before, provider.answer = steal, "unknown"
        alter(accounts, "handoff_state = 'unattempted', request_fingerprint = NULL, event_ids = NULL,"
              " request_sealed = NULL, attempts = 1")  # fmt: skip
        lapse(accounts)
        assert Digests(accounts, provider, BASE, SEALER).recover() == ["lost"]
        assert len(provider.calls) == stolen_at - 1  # none after the claim was lost
        assert windows(accounts)[0]["outcome"] == "claimed"  # left to whoever holds it now
        lapse(accounts)


def test_only_one_worker_takes_up_a_claim_left_behind(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    second = Digests(accounts, provider, BASE, SEALER)
    seen = []
    provider.before = lambda: seen.append(second.recover())  # another worker arrives mid-send
    assert Digests(accounts, provider, BASE, SEALER).recover() == ["sent"]
    assert seen == [[]] and len(provider.calls) == 2 and len(provider.accepted) == 1
    assert windows(accounts)[0]["attempts"] == 2


def test_past_the_time_the_provider_keeps_a_key_it_is_not_sent_again(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    alter(accounts, "claimed_at = statement_timestamp() - :age", age=HORIZON + timedelta(minutes=1))
    assert run(accounts, provider, later) == 0
    assert windows(accounts)[0]["outcome"] == "uncertain" and len(provider.calls) == 1


def test_just_inside_that_time_the_same_email_goes_again(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = crashed_after_acceptance(due)
    alter(accounts, "claimed_at = statement_timestamp() - :age", age=HORIZON - timedelta(minutes=5))
    assert run(accounts, provider, later) == 1 and len(provider.accepted) == 1


@pytest.mark.parametrize("written_down", [False, True])
def test_a_claim_with_no_attempts_left_is_closed_and_none_is_left_open(due, written_down):
    (store, accounts, watches), owner, organisation, watch, later = due
    if written_down:
        provider = crashed_after_acceptance(due)
    else:
        provider = Provider()
        digests = Digests(accounts, provider, BASE, SEALER)
        digests.claim(owner, "weekly", *digests.window(owner, "weekly", later))
    alter(accounts, "attempts = :n, attempt_lease_until = statement_timestamp() + interval '5 minutes'",
          n=MAX_ATTEMPTS)  # fmt: skip
    assert run(accounts, provider, later) == 0  # its holder still has time
    assert windows(accounts)[0]["outcome"] == "claimed"
    lapse(accounts)
    assert run(accounts, provider, later) == 0
    [window] = windows(accounts)
    # Failed only on proof that nothing was handed over.
    assert window["outcome"] == ("uncertain" if written_down else "failed")
    assert window["request_sealed"] is None and len(provider.calls) == int(written_down)


@pytest.mark.parametrize("attempts", [1, MAX_ATTEMPTS])
@pytest.mark.parametrize("left", ["request_sealed", "event_ids"])
def test_a_claim_with_part_of_a_request_written_down_is_uncertain_at_either_limit(due, attempts, left):
    """W15: a claim marked unattempted that still holds a sealed request, or the changes it listed, and
    no fingerprint. Something may have been handed over: it is never called failed, and nothing is sent."""
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()
    digests = Digests(accounts, provider, BASE, SEALER)
    digests.claim(owner, "weekly", *digests.window(owner, "weekly", later))
    value = "'sealed-by-a-run-that-stopped'" if left == "request_sealed" else "'[]'::jsonb"
    alter(accounts, f"{left} = {value}, attempts = :n", n=attempts)
    lapse(accounts)
    assert run(accounts, provider, later) == 0
    [window] = windows(accounts)
    assert window["outcome"] == "uncertain" and window["request_sealed"] is None
    assert provider.calls == []


def test_what_the_provider_says_decides_how_a_window_ends(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()
    provider.answer = "unknown"  # a timeout: it may have arrived
    assert run(accounts, provider, later) == 0
    [window] = windows(accounts)
    assert (window["outcome"], window["handoff_state"]) == ("claimed", "prepared")
    lapse(accounts)
    assert run(accounts, provider, later) == 0 and windows(accounts)[0]["attempts"] == 2
    assert provider.calls[0] == provider.calls[1]  # the same email under the same key
    lapse(accounts)
    provider.answer = "refused"
    assert run(accounts, provider, later) == 0
    assert windows(accounts)[0]["outcome"] == "failed" and len(provider.calls) == 3


def test_a_restore_fence_stops_a_send_and_leaves_the_claim(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()

    def fence():
        with accounts.engine.begin() as conn:
            instance = accounts.namespace.qualified(conn, "policy", "account_instance")
            conn.execute(text(f"UPDATE {instance} SET database_oid = 0"))

    provider.before = fence
    with pytest.raises(AccountError, match="paused"):
        run(accounts, provider, later)
    assert provider.calls == []
    [window] = windows(accounts)
    assert (window["outcome"], window["handoff_state"]) == ("claimed", "prepared")
    with pytest.raises(AccountError, match="paused"):
        run(accounts, provider, later)
    assert provider.calls == []


@pytest.fixture
def no_series_recording(monkeypatch):
    """With recording by series on, migration 0087 is in use after the first write and refuses the way back first."""
    monkeypatch.setenv("CHANGES_COLLECTION_RECORDING", "off")


def test_the_digest_revision_goes_back_before_use_and_not_after(no_series_recording, due):
    (store, accounts, watches), owner, organisation, watch, later = due
    config = Config("alembic.ini")
    with accounts.engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0083")
        command.upgrade(config, "head")
    worker.match(accounts, now=later)
    provider = crashed_after_acceptance(due)
    with accounts.engine.begin() as conn:
        config.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="claimed or closed as uncertain"):
            command.downgrade(config, "0083")
    assert run(accounts, provider, later) == 1
    assert len(windows(accounts)[0]["event_ids"]) == 2


def test_the_first_pass_of_all_and_a_new_epoch_count_as_completed_or_not(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    watches.create(owner, organisation, {"name": "Nigeria", "filters": NIGERIA, "email": "weekly"})
    later, provider = datetime.now(UTC) + timedelta(days=8), Provider()
    assert worker.match(accounts, now=later) == 0  # the first pass there ever was: it starts at the end
    assert run(accounts, provider, later) == 0
    assert [w["outcome"] for w in windows(accounts)] == ["empty"]
    # Matching completed in another epoch of the feed says nothing of this one.
    week = later + timedelta(days=7)
    worker.match(accounts, now=week)
    with accounts.engine.begin() as conn:
        conn.execute(text(f"UPDATE {accounts._t(conn, 'matcher_checkpoint')} SET epoch = gen_random_uuid()"))
    digests = Digests(accounts, provider, BASE, SEALER)
    assert digests.claim(owner, "weekly", *digests.window(owner, "weekly", week)) is None
    assert len(windows(accounts)) == 1


def test_a_window_has_one_claim_and_a_claim_taken_over_is_no_longer_the_first_holder_s(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()
    first = Digests(accounts, provider, BASE, SEALER)
    window = first.window(owner, "weekly", later)
    claim = first.claim(owner, "weekly", *window)
    assert claim and first.claim(owner, "weekly", *window) is None  # one row, one holder
    assert windows(accounts)[0]["claim_token"] == claim["claim_token"]
    # Its time runs out and another worker takes the claim up; its email's fate is not known yet.
    lapse(accounts)
    provider.answer = "unknown"
    assert Digests(accounts, provider, BASE, SEALER).recover() == ["claimed"]
    [now] = windows(accounts)
    assert now["claim_token"] != claim["claim_token"] and now["attempts"] == 2 and len(provider.calls) == 1
    # The first holder wakes: it may neither send nor close what it no longer holds.
    provider.answer = None
    assert first.attempt(dict(now, claim_token=claim["claim_token"])) == "lost"
    with accounts.engine.begin() as conn:
        assert first._close(conn, claim, "failed", 0) == "lost"
    assert len(provider.calls) == 1 and windows(accounts)[0]["outcome"] == "claimed"


def test_an_email_that_changes_between_the_check_and_the_send_is_stopped_at_the_send(due):
    (store, accounts, watches), owner, organisation, watch, later = due
    provider = Provider()
    renamed = []

    def rename():
        if not renamed:
            renamed.append(watches.update(owner, organisation, watch["id"], {"name": "Renamed"}))

    provider.before = rename  # after it was written down, before the provider is called
    assert run(accounts, provider, later) == 0 and provider.calls == []
    [window] = windows(accounts)
    assert (window["outcome"], window["handoff_state"], window["request_sealed"]) == (
        "uncertain",
        "prepared",
        None,
    )
