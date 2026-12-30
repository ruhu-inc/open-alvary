"""The assistant's monthly allowance in the database: shared by an organisation, checked, and never told to others."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_accounts import TIER, grant, person
from test_postgres_projects import store_for

from accounts import privacy
from accounts.assistant import TYPICAL, Allowance
from accounts.store import AccountError

pytestmark = pytest.mark.postgres
ONE = TYPICAL / 1e6  # a typical message, in dollars


@pytest.fixture
def accounts(pg_engine):
    migrate(pg_engine)
    store = store_for(pg_engine)
    store.set_tiers([TIER | {"allowance": TIER["allowance"] | {"ai_messages": 10, "members": 5}}])
    return store


def joined(accounts, owner, organisation, name, role="developer"):
    who, _ = person(accounts, name)
    invitation = accounts.invite(owner, organisation, f"{name}@example.org", role)
    accounts.accept_invitation(who, invitation)
    return who


def test_an_organisation_shares_one_allowance_and_it_starts_again_each_month(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    other = joined(accounts, owner, organisation, "second")
    today = [date(2027, 1, 30)]
    ask = Allowance(accounts, lambda: today[0])
    assert ask.record(owner, organisation, 4 * ONE)["used_percent"] == 40
    assert ask.record(other, organisation, 5.5 * ONE)["about_left"] == 0
    assert ask.check(owner, organisation) == organisation  # under the limit: the next answer is finished
    ask.record(owner, organisation, 2 * ONE)
    with pytest.raises(AccountError) as refused:
        ask.check(other, organisation)
    assert refused.value.code == "allowance_used" and "1 February" in refused.value.message
    today[0] += timedelta(days=2)
    assert ask.check(other, organisation) and ask.of_person(owner)[0]["usage"]["used_percent"] == 0


def test_the_days_spending_is_added_up_over_every_organisation(accounts):
    today = [date(2027, 1, 30)]
    ask = Allowance(accounts, lambda: today[0])
    assert ask.spent_today() == 0
    for name in ("first", "second"):
        owner, organisation = person(accounts, name)
        ask.record(owner, organisation, 0.25)
    assert ask.spent_today() == 0.5
    today[0] += timedelta(days=1)
    assert ask.spent_today() == 0


def test_no_one_uses_an_organisation_they_are_not_in(accounts):
    _, organisation = person(accounts)
    stranger, _ = person(accounts, "stranger")
    ask = Allowance(accounts)
    for call in (ask.check, ask.report):
        with pytest.raises(AccountError) as refused:
            call(stranger, organisation)
        assert refused.value.status == 404
    with pytest.raises(AccountError):
        ask.check(stranger, None)


def test_only_managers_see_how_much_each_member_used(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    member = joined(accounts, owner, organisation, "second")
    ask = Allowance(accounts)
    ask.record(owner, organisation, ONE)
    ask.record(member, organisation, ONE)
    ask.record(member, organisation, 2 * ONE)
    told = ask.report(owner, organisation)
    assert [(m["messages"], m["share_percent"]) for m in told["members"]] == [(2, 75), (1, 25)]
    assert told["days"][-1]["messages"] == 3 and "cost" not in str(told)
    assert ask.report(member, organisation)["members"] is None
    assert privacy.export_organisation(accounts, owner, organisation)["assistant_usage"][0]["messages"] == 3
    mine = privacy.export_person(accounts, member)["assistant_usage"]
    assert [(m["organisation_id"], m["messages"]) for m in mine] == [(organisation, 2)] and mine[0]["day"]


def test_a_failure_to_count_does_not_spoil_the_answer_and_old_days_are_deleted(accounts):
    owner, organisation = person(accounts)
    Allowance(accounts, lambda: date(2020, 1, 1)).record(owner, organisation, ONE)
    assert privacy.purge(accounts)["ask_usage_days"] == 1
    with accounts.engine.begin() as conn:
        conn.execute(text(f"DROP TABLE {accounts._t(conn, 'ask_usage_day')}"))
    assert Allowance(accounts).record(owner, organisation, ONE) is None
