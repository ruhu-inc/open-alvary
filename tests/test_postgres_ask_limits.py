"""Concurrent requests use real, separate PostgreSQL connections and simulated model charges."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from test_ask import ASKED, Library, Model
from test_postgres import pg_engine as pg_engine
from test_postgres_accounts import grant, person
from test_postgres_assistant import ONE, joined
from test_postgres_assistant import accounts as accounts

from accounts.assistant import Allowance
from accounts.store import AccountError
from api.ask.service import Assistant

pytestmark = pytest.mark.postgres


def test_only_one_answer_can_finish_over_the_monthly_limit_across_instances(accounts):
    owner, org = person(accounts)
    grant(accounts, org)
    member = joined(accounts, owner, org, "second")
    usage = Allowance(accounts)
    usage.record(owner, org, ONE * 9.9)

    def start(person_id):
        try:
            return Assistant(Library(), Model(cost=ONE)).ask(
                person_id, ASKED | {"organisation": org}, Allowance(accounts)
            )
        except AccountError as e:
            assert e.status == 429
            return None

    with ThreadPoolExecutor(2) as pool:
        streams = [s for s in pool.map(start, [owner, member]) if s is not None]
    assert len(streams) == 1
    assert list(streams[0])
    assert usage.report(owner, org)["state"] == "used_up"


def test_daily_stop_counts_concurrent_and_failed_work_without_charging_members(accounts):
    a, org = person(accounts)
    grant(accounts, org)
    b, second = person(accounts, "second")
    grant(accounts, second)
    usage = Allowance(accounts)
    usage.record(a, org, 0.099)
    first = Assistant(Library(), Model(cost=0.005, end="refused"), daily_dollars=0.10)
    other = Assistant(Library(), Model(cost=ONE), daily_dollars=0.10)
    pending = first.ask(a, ASKED | {"organisation": org}, usage)
    with pytest.raises(AccountError) as busy:
        other.ask(b, ASKED | {"organisation": second}, Allowance(accounts))
    assert busy.value.status == 429
    assert json.loads(list(pending)[-1])["status"] == "refused"
    assert usage.spent_today() == pytest.approx(0.104)
    assert usage.report(a, org)["days"][-1]["messages"] == 1
    with pytest.raises(AccountError) as full:
        other.ask(b, ASKED | {"organisation": second}, Allowance(accounts))
    assert full.value.code == "daily_limit"


def test_an_answer_across_midnight_uses_the_month_it_started_in(accounts):
    a, org = person(accounts)
    grant(accounts, org)
    day = [date(2026, 12, 31)]
    usage = Allowance(accounts, lambda: day[0])
    stream = Assistant(Library(), Model(cost=ONE)).ask(a, ASKED | {"organisation": org}, usage)
    next(stream)
    day[0] = date(2027, 1, 1)
    list(stream)
    assert usage.spent_today() == 0 and usage.report(a, org)["used_percent"] == 0
    day[0] = date(2026, 12, 31)
    assert usage.spent_today() == ONE


def test_closing_a_stream_before_its_first_word_releases_the_allocation(accounts):
    a, org = person(accounts)
    grant(accounts, org)
    usage = Allowance(accounts)
    usage.record(a, org, 0.099)
    assistant = Assistant(Library(), Model(cost=ONE), daily_dollars=0.10)
    pending = assistant.ask(a, ASKED | {"organisation": org}, usage)
    pending.close()
    assert not assistant._busy
    stream = assistant.ask(a, ASKED | {"organisation": org}, usage)
    next(stream)
    stream.close()
    assert usage.spent_today() == pytest.approx(0.099)
    assert list(assistant.ask(a, ASKED | {"organisation": org}, usage))


def test_a_removed_member_and_paused_account_cannot_start_an_answer(accounts):
    owner, org = person(accounts)
    grant(accounts, org)
    member = joined(accounts, owner, org, "another")
    usage = Allowance(accounts)
    with accounts.engine.connect() as conn:
        member_id = accounts._membership(conn, member, org)["id"]
    accounts.remove_member(owner, org, member_id)
    writer = Model()
    assistant = Assistant(Library(), writer)
    with pytest.raises(AccountError) as former:
        assistant.ask(member, ASKED | {"organisation": org}, usage)
    assert former.value.status == 404
    accounts.revoke_access("operator", org, "Paused for test")
    with pytest.raises(AccountError) as paused:
        assistant.ask(owner, ASKED | {"organisation": org}, usage)
    assert paused.value.status == 403
    assert not writer.called and not assistant._busy
