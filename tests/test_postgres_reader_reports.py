"""Reader reports and citation counts against the database (api.reports, migration 0060).

A report is taken only from the record page (its ticket, a person's browser) and only with words that are in
the text the reader had; one network is limited per record and per day; nothing of the address is kept and
the day's network code is gone the next day; the website's login can write reports only through the function
and read none; the workbench's role reads them without the code and closes them."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_traffic import capability_roles as capability_roles
from test_postgres_traffic import rows, total
from test_traffic import CHROME
from test_v1_text import UNITS, WORK, publish_act

from accounts import privacy
from accounts.access_admin import provision_role
from accounts.store import Accounts
from api.reports import Reports, page_anchor
from api.service import create_service
from api.store import Store
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres
BROWSER = {"user-agent": CHROME, "sec-fetch-site": "same-origin"}


@pytest.fixture
def namespace(pg_engine):
    migrate(pg_engine)
    with pg_engine.connect() as connection:
        return PolicyNamespace(connection.scalar(text("SELECT current_schema()")))


@pytest.fixture
def site(pg_engine, namespace, monkeypatch, tmp_path):
    for name in ("ALVARY_ACCOUNTS", "ALVARY_ADMISSION_CONFIG", "ALVARY_SITE_ADMISSION_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALVARY_TRAFFIC_COUNTS", "1")
    monkeypatch.setenv("PUBLIC_DOMAIN", "open.example.test")
    store = Store(pg_engine)
    publish_act(store, UNITS)
    frontend = tmp_path / "site"
    frontend.mkdir()
    (frontend / "index.html").write_text("<html></html>")
    with TestClient(create_service(store=store, frontend=frontend), client=("203.0.113.7", 50000)) as client:
        yield client


def opened(client) -> tuple[str, dict]:
    """The record page as a reader's browser loads it: its ticket and its text."""
    page = client.get(f"/site/v1/sources/{WORK}", headers=BROWSER)
    assert page.status_code == 200
    return page.headers["x-report-ticket"], client.get(
        f"/site/v1/sources/{WORK}/text", headers=BROWSER
    ).json()


def send(client, report: dict, headers=BROWSER, source=WORK):
    return client.post(f"/site/v1/sources/{source}/reports", json=report, headers=headers)


def test_a_report_on_words_in_the_text_is_taken_once(site, pg_engine, namespace):
    ticket, answer = opened(site)
    text_id = answer["text"]["id"]
    anchor = next(page_anchor(node) for node in answer["nodes"] if node.get("id") and node.get("locator"))
    words = {"ticket": ticket, "scope": "quote", "reason": "words_wrong", "text_id": text_id}
    assert send(site, {**words, "quote": "The  Fund shall\nlend", "anchor": anchor}).json() == {
        "outcome": "taken"
    }
    assert send(site, {**words, "quote": "The Fund shall lend", "anchor": anchor}).json() == {
        "outcome": "repeat"
    }
    refused = send(site, {**words, "quote": "My landlord owes me money"})
    assert refused.status_code == 403 and refused.json()["code"] == "report_refused"
    part = {
        "ticket": ticket,
        "scope": "part",
        "reason": "layout_broken",
        "text_id": text_id,
        "anchor": anchor,
    }
    assert send(site, part).json() == {"outcome": "taken"}
    unknown = {**part, "anchor": "no-such-anchor"}
    assert send(site, unknown).status_code == 403
    whole = {"ticket": ticket, "scope": "record", "reason": "text_missing"}
    assert send(site, whole).json() == {"outcome": "taken"}
    found = rows(
        pg_engine, namespace, "reader_report", "scope, anchor, quote, reason, language, nth_on_record"
    )
    assert sorted(found, key=str) == sorted(
        [
            ("quote", anchor, "The Fund shall lend", "words_wrong", "en", 1),
            ("part", anchor, None, "layout_broken", "en", 2),
            ("record", None, None, "text_missing", None, 3),
        ],
        key=str,
    )
    site.__exit__(None, None, None)  # leaving flushes the counts
    assert total(pg_engine, namespace, "reports", "taken") == 3
    assert total(pg_engine, namespace, "reports", "networks") == 1
    assert total(pg_engine, namespace, "reports", "repeat") == 1
    assert total(pg_engine, namespace, "reports", "not_in_text") == 2
    assert total(pg_engine, namespace, "reports.reason", "words_wrong") == 1


def test_only_the_record_page_may_report(site, pg_engine, namespace):
    ticket, answer = opened(site)
    whole = {"ticket": ticket, "scope": "record", "reason": "details_wrong"}
    assert send(site, whole, headers={"user-agent": CHROME}).status_code == 403  # not from the page
    assert send(site, whole, headers={**BROWSER, "user-agent": "python-httpx/0.27"}).status_code == 403
    assert send(site, {**whole, "ticket": None}).status_code == 403
    stale = Reports(pg_engine, namespace).ticket(WORK, now=datetime.now(UTC).timestamp() - 3 * 3600)
    assert send(site, {**whole, "ticket": stale}).status_code == 403
    assert send(site, {**whole, "ticket": ticket}, source="ng-other-act").status_code in (403, 404)
    assert send(site, {**whole, "ticket": ticket, "note": "anything typed"}).status_code == 400
    assert send(site, {**whole, "ticket": ticket, "reason": "words_wrong"}).status_code == 400
    assert send(site, {**whole, "ticket": ticket, "changed_by": "ng-no-such-act"}).status_code == 400
    status = {**whole, "ticket": ticket, "reason": "status_wrong", "changed_by": "ng-no-such-act"}
    assert send(site, status).status_code == 400
    big = {**whole, "ticket": ticket, "scope": "quote", "reason": "words_wrong", "quote": "x" * 3000}
    assert send(site, big).status_code == 400
    assert rows(pg_engine, namespace, "reader_report") == []
    assert (
        site.post(f"/site/v1/sources/{WORK}/reports", json=whole, headers={"authorization": "x"}).status_code
        == 400
    )


def test_one_network_is_limited_on_a_record_and_in_a_day(site, pg_engine, namespace):
    ticket, answer = opened(site)
    text_id = answer["text"]["id"]
    quotes = ["The Fund", "shall lend", "to students", "A loan", "is repaid", "after study"]
    outcomes = [
        send(
            site,
            {"ticket": ticket, "scope": "quote", "reason": "words_wrong", "text_id": text_id, "quote": q},
        )
        .json()
        .get("outcome")
        for q in quotes
    ]
    assert outcomes == ["taken"] * 5 + ["over_limit"]


def test_the_days_network_code_goes_and_closed_reports_after_90_days(site, pg_engine, namespace):
    ticket, _ = opened(site)
    assert send(site, {"ticket": ticket, "scope": "record", "reason": "text_missing"}).status_code == 202
    assert rows(pg_engine, namespace, "reader_report", "network IS NOT NULL") == [(True,)]
    with pg_engine.begin() as connection:
        table = namespace.qualified(connection, "accounts", "reader_report")
        connection.execute(text(f"UPDATE {table} SET day = day - 1"))
    accounts = Accounts(pg_engine, namespace)
    done = privacy.purge(accounts)
    assert done["report_networks"] == 1
    assert rows(pg_engine, namespace, "reader_report", "network IS NOT NULL, first_today") == [(False, True)]
    with pg_engine.begin() as connection:
        table = namespace.qualified(connection, "accounts", "reader_report")
        connection.execute(
            text(f"UPDATE {table} SET state = 'fixed', closed_by = 'r@example.org', closed_at = :at"),
            {"at": datetime.now(UTC) - timedelta(days=91)},
        )
    assert privacy.purge(accounts)["reader_reports"] == 1
    assert rows(pg_engine, namespace, "reader_report") == []


def test_the_serving_role_writes_only_through_the_function(pg_engine, namespace, capability_roles):
    serving = capability_roles["serving"]
    with pg_engine.begin() as connection:
        connection.execute(text(f'SET LOCAL ROLE "{serving}"'))
        function = namespace.qualified(connection, "policy", "record_report")
        report = '{"source_id": "x-1", "scope": "record", "reason": "text_missing"}'
        assert (
            connection.scalar(text(f"SELECT {function}(CAST(:r AS jsonb))"), {"r": report}) == "taken_first"
        )
    for statement in (
        "SELECT * FROM {t}",
        "UPDATE {t} SET state = 'spam'",
        "INSERT INTO {t} (source_id, scope, reason) VALUES ('x-1', 'record', 'text_missing')",
    ):
        with pytest.raises(DBAPIError), pg_engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{serving}"'))
            table = namespace.qualified(connection, "accounts", "reader_report")
            connection.execute(text(statement.format(t=table)))


def test_the_workbench_role_reads_reports_without_the_code_and_closes_them(pg_engine, namespace):
    reports = Reports(pg_engine, namespace)
    assert reports.record(WORK, {"scope": "record", "reason": "text_missing"}, "00" * 16) == "taken_first"
    role = "open_alvary_test_access_reports"
    provision_role(pg_engine, role)
    try:
        with pg_engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            table = namespace.qualified(connection, "accounts", "reader_report")
            assert connection.execute(text(f"SELECT source_id, reason FROM {table}")).all() == [
                (WORK, "text_missing")
            ]
            connection.execute(
                text(f"UPDATE {table} SET state = 'fixed', closed_by = 'r@example.org', closed_at = now()")
            )
        with pytest.raises(DBAPIError), pg_engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text(f"SELECT network FROM {table}"))
        with pytest.raises(DBAPIError), pg_engine.begin() as connection:
            connection.execute(text(f'SET LOCAL ROLE "{role}"'))
            connection.execute(text(f"UPDATE {table} SET quote = 'typed'"))
    finally:
        with pg_engine.begin() as connection:
            connection.execute(text(f'DROP OWNED BY "{role}"'))
            connection.execute(text(f'DROP ROLE "{role}"'))


def test_a_copied_citation_is_counted_and_a_program_is_not(site, pg_engine, namespace):
    assert site.post(f"/site/v1/sources/{WORK}/cited", headers=BROWSER).status_code == 204
    assert site.post(f"/site/v1/sources/{WORK}/cited").status_code == 204  # a program: on the bots line
    assert site.post("/site/v1/sources/ng-no-such-act/cited", headers=BROWSER).status_code == 404
    site.__exit__(None, None, None)
    assert total(pg_engine, namespace, "citations", "copied") == 1
    assert total(pg_engine, namespace, "citations.jurisdiction", "ng") == 1
