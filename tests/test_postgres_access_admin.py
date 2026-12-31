"""MAC-11: operator access actions run under the workbench's own database role, which reads no
secrets, and every one is audited with its reason and evidence (accounts.access_admin)."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import NullPool
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_console import RecordingMailer

from accounts import keys, policies
from accounts.access_admin import AccessAdmin, Action, provision_role
from accounts.store import TIERS, AccountError, Accounts
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres
PEPPER = b"p" * 32
ISSUER = "https://login.example.test/"


@pytest.fixture
def world(pg_engine):
    migrate(pg_engine)
    with pg_engine.connect() as conn:
        namespace = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    owner_store = Accounts(pg_engine, namespace, key_pepper=PEPPER)
    owner_store.set_tiers(json.loads(TIERS.read_text()))
    role = "oa_" + sha256(namespace.base.encode()).hexdigest()[:12] + "_access"
    provision_role(pg_engine, role)
    restricted = create_engine(
        pg_engine.url,
        poolclass=NullPool,
        connect_args={"options": f"-csearch_path={namespace.base} -crole={role}"},
    )
    mailer = RecordingMailer()
    admin = AccessAdmin(Accounts(restricted, namespace, key_pepper=PEPPER), mailer, "https://site.test")
    try:
        yield owner_store, admin, restricted, mailer
    finally:
        restricted.dispose()
        with pg_engine.begin() as conn:
            conn.execute(text(f'DROP OWNED BY "{role}"'))
            conn.execute(text(f'DROP ROLE "{role}"'))


def person(accounts, name, organisation=None):
    signed = accounts.sign_in(
        issuer=ISSUER,
        subject=f"google-oauth2|{name}",
        method="google",
        email=f"{name}@example.org",
        label=name,
    )
    accounts.accept_policies(signed["id"], policies.current())
    own = accounts.welcome(signed["id"], name.title(), organisation or f"{name.title()} Org")
    return signed["id"], own


def check(accounts, key):
    return accounts.check_credential(
        {"kind": "key", "key_id": keys.parse(key), "secret_hash": keys.secret_hash(key, PEPPER).hex()}
    )


def act(reason="Checked", evidence=None):
    return Action("operator@example.org", reason, evidence)


def test_the_workbench_role_reads_no_secrets(world):
    owner_store, _, restricted, _ = world
    amina, own = person(owner_store, "amina")
    owner_store.create_key(amina, own, kind="personal", name="laptop")
    owner_store.create_session(amina, second_factor=False)
    with restricted.connect() as conn:
        ns = owner_store.namespace
        for column, table in (
            ("secret_hash", "api_key"),
            ("token_hash", "console_session"),
            ("csrf", "console_session"),
            ("subject", "identity"),
        ):
            with pytest.raises(ProgrammingError, match="permission denied"), conn.begin():
                conn.execute(text(f"SELECT {column} FROM {ns.qualified(conn, 'accounts', table)}"))
        with pytest.raises(ProgrammingError, match="permission denied"), conn.begin():
            conn.execute(text(f"DELETE FROM {ns.qualified(conn, 'accounts', 'audit_event')}"))


def test_an_operator_answers_a_request_grants_and_revokes_and_each_step_is_audited(world):
    owner_store, admin, _, mailer = world
    amina, own = person(owner_store, "amina")
    request = owner_store.request_access(
        amina,
        own,
        {
            "purpose": "Research",
            "expected_volume": "1,000 a day",
            "scope": {"jurisdictions": ["ng"]},
            "tier": "developer",
            "contact_name": "Amina",
            "contact_email": "amina@example.org",
        },
    )
    assert [r["id"] for r in admin.requests()] == [request]
    admin.decide(act("Which project?"), own, request, "needs_information")
    assert "Which project?" in mailer.sent[-1].text
    entitlement = admin.grant(act("Research use confirmed", "ticket 42"), own, request_id=request)
    assert entitlement.startswith("ent_") and admin.requests() == []
    view = admin.organisation(own)
    assert view["access"]["tier"]["id"] == "developer" and view["entitlements"][0]["scope"] == {
        "jurisdictions": ["ng"]
    }
    assert view["entitlements"][0]["reference"] == "ticket 42" and "secret_hash" not in json.dumps(
        view, default=str
    )
    admin.revoke(act("Terms breached", "report 7"), own)
    assert owner_store.access(own)["state"] != "active"
    log = admin.audit(organisation_id=own)
    assert [e["action"] for e in log[:3]] == [
        "entitlement.revoked",
        "entitlement.granted",
        "access.needs_information",
    ]
    assert all(e["actor"] == "operator@example.org" for e in log[:3])
    with pytest.raises(AccountError, match="reason"):
        Action("operator@example.org", " ")


def test_suspending_refuses_keys_and_ends_sessions_and_restoring_brings_keys_back(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina")
    key = owner_store.create_key(amina, own, kind="personal", name="laptop")["secret"]
    token, _ = owner_store.create_session(amina, second_factor=False)
    assert check(owner_store, key)["ok"]
    assert admin.set_organisation(act("Abuse report", "case 3"), own, "suspend") == "suspended"
    assert check(owner_store, key)["code"] == "organisation_suspended"
    assert admin.set_organisation(act("Resolved"), own, "restore") == "active"
    assert check(owner_store, key)["ok"]
    admin.set_person(act("Account takeover reported", "case 4"), amina, "suspend")
    assert not check(owner_store, key)["ok"] and owner_store.resume(token) is None
    with pytest.raises(AccountError) as again:
        admin.set_person(act("Twice"), amina, "suspend")
    assert again.value.code == "conflict"
    admin.set_person(act("Owner confirmed by phone"), amina, "restore")
    assert check(owner_store, key)["ok"]
    actions = [e["action"] for e in admin.audit(action="account.")]
    assert actions[:2] == ["account.restored", "account.suspended"]
    assert admin.audit(action="organisation.suspended")[0]["summary"] == {
        "reason": "Abuse report",
        "evidence": "case 3",
        "state": "suspended",
    }


def test_a_leaked_key_is_revoked_by_the_key_itself_without_storing_it(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina")
    key = owner_store.create_key(amina, own, kind="personal", name="laptop")["secret"]
    revoked = admin.revoke_credential(act("Found in a public repository", "https://example.org/leak"), key)
    assert revoked == {"kind": "key", "id": keys.parse(key), "organisation_id": own}
    assert not check(owner_store, key)["ok"]
    entry = admin.audit(action="key.revoked")[0]
    assert entry["target_id"] == keys.parse(key) and key not in json.dumps(entry, default=str)
    with pytest.raises(AccountError) as twice:
        admin.revoke_credential(act("Again"), keys.parse(key))
    assert twice.value.code == "not_found"
    with pytest.raises(AccountError):
        admin.revoke_credential(act("Unknown"), "not-a-credential")


def test_an_operator_revokes_a_leaked_admin_key_and_sees_the_organisations_admin_keys(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina")
    made = owner_store.create_admin_key(amina, own, "provisioning")
    listed = admin.organisation(own)["admin_keys"]
    assert [k["name"] for k in listed] == ["provisioning"] and "secret_hash" not in listed[0]
    revoked = admin.revoke_credential(act("Found in a public repository"), made["secret"])
    assert revoked == {"kind": "admin_key", "id": made["id"].removeprefix("adk_"), "organisation_id": own}
    with pytest.raises(AccountError):
        owner_store.admin_caller(made["secret"])
    entry = admin.audit(action="admin_key.revoked")[0]
    assert entry["target_id"] == made["id"] and made["secret"] not in json.dumps(entry, default=str)
    with pytest.raises(AccountError) as twice:
        admin.revoke_credential(act("Again"), made["id"])
    assert twice.value.code == "not_found"


def test_an_owner_is_restored_only_where_no_active_person_owns_it_and_with_evidence(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina")
    bola, _ = person(owner_store, "bola")
    # Starter has one seat: a member is invited on Team (teams-and-seats §6).
    owner_store.grant_access(
        "op", own, tier="team", scope={"jurisdictions": ["ng"]}, source="manual", ends_at=None, reason="Test"
    )
    invitation = owner_store.invite(amina, own, "bola@example.org", "developer")
    owner_store.accept_invitation(bola, invitation)
    bolas = next(m["id"] for m in admin.organisation(own)["members"] if m["person_id"] == bola)
    with pytest.raises(AccountError) as owned:
        admin.restore_owner(act("Asked", "letter"), own, bolas)
    assert owned.value.code == "conflict"
    admin.set_person(act("Left the company, cannot sign in", "email from HR"), amina, "suspend")
    with pytest.raises(AccountError, match="evidence"):
        admin.restore_owner(act("No evidence"), own, bolas)
    admin.restore_owner(act("Director's letter checked", "letter 2026-10-16"), own, bolas)
    roles = {m["person_id"]: m["role"] for m in admin.organisation(own)["members"]}
    assert roles[bola] == "owner"
    assert admin.audit(action="ownership.restored")[0]["summary"]["previous_role"] == "developer"


def test_operators_find_organisations_by_name_email_or_id(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina", "Kigali Law Clinic")
    assert [o["id"] for o in admin.search("amina@example.org")] == [own]
    assert [o["id"] for o in admin.search("law clinic")] == [own]
    assert [o["id"] for o in admin.search(own)] == [own]
    assert admin.search("%") == [] and admin.search("zz-nothing") == []


def test_operators_list_every_organisation_newest_first_a_page_at_a_time(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina", "Kigali Law Clinic")
    others = [person(owner_store, f"person{i}")[1] for i in range(4)]
    company = owner_store.create_organisation(amina, "Abuja Chambers", "company", "ng")
    first = admin.organisations(limit=3)
    assert first["total"] == 6 and len(first["items"]) == 3 and first["next"]
    assert first["items"][0]["id"] == company
    second = admin.organisations(before=first["next"], limit=3)
    assert not second["next"]
    listed = [o["id"] for o in first["items"] + second["items"]]
    assert listed == [company, *reversed(others), own]
    newest = first["items"][0]
    assert (newest["name"], newest["kind"], newest["country"], newest["state"]) == (
        "Abuja Chambers",
        "company",
        "NG",
        "active",
    )
    assert newest["owners"] == ["amina@example.org"] and newest["plan"] == "Starter"
    # A search, a revoked plan and a deleted organisation.
    assert [o["id"] for o in admin.organisations("kigali")["items"]] == [own]
    assert {o["id"] for o in admin.organisations("amina@example.org")["items"]} == {own, company}
    assert admin.organisations("a") == {"total": 0, "items": [], "next": None}
    admin.revoke(act(), own)
    assert admin.organisations("kigali")["items"][0]["plan"] is None
    owner_store.delete_organisation(amina, company)
    assert admin.organisations("abuja")["total"] == 0 and admin.organisations()["total"] == 5


def test_operators_list_everyone_with_an_account_and_their_organisations(world):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina", "Kigali Law Clinic")
    grace, _ = person(owner_store, "grace", "Grace Org")
    unfinished = owner_store.sign_in(
        issuer=ISSUER, subject="google-oauth2|new", method="google", email="new@example.org", label="new"
    )["id"]
    everyone = admin.people()
    assert everyone["total"] == 3 and [p["id"] for p in everyone["items"]] == [unfinished, grace, amina]
    assert everyone["items"][0]["organisations"] == []  # signed in, never finished the welcome
    assert everyone["items"][2]["organisations"] == [
        {"id": own, "name": "Kigali Law Clinic", "role": "owner"}
    ]
    assert everyone["items"][2]["email"] == "amina@example.org"
    assert everyone["items"][2]["display_name"] == "Amina"
    first = admin.people(limit=2)
    assert [p["id"] for p in admin.people(before=first["next"], limit=2)["items"]] == [amina]
    assert [p["id"] for p in admin.people("AMINA@")["items"]] == [amina]
    assert [p["id"] for p in admin.people("grace")["items"]] == [grace]
    assert admin.people(amina)["items"][0]["id"] == amina
    assert admin.people("100%")["total"] == 0  # the mark is searched for, not a wildcard
    with pytest.raises(AccountError):
        admin.people(before="not-a-place")


def test_the_role_signs_in_with_its_password_and_refuses_an_unsafe_one(pg_engine):
    migrate(pg_engine)
    with pg_engine.connect() as conn:
        base = PolicyNamespace(conn.scalar(text("SELECT current_schema()"))).base
    role = "oa_" + sha256(base.encode()).hexdigest()[:12] + "_login"
    password = "A" * 20 + "b" * 20
    with pytest.raises(ValueError):
        provision_role(pg_engine, role, "short'; DROP ROLE x; --")
    provision_role(pg_engine, role, password)
    try:
        signed = create_engine(
            pg_engine.url.set(username=role, password=password),
            poolclass=NullPool,
            connect_args={"options": f"-csearch_path={base}"},
        )
        with signed.connect() as conn:
            assert conn.scalar(text("SELECT current_user")) == role
            with pytest.raises(ProgrammingError, match="permission denied"):
                conn.execute(text(f"SELECT secret_hash FROM {base}_accounts.api_key"))
        signed.dispose()
    finally:
        with pg_engine.begin() as conn:
            conn.execute(text(f'DROP OWNED BY "{role}"'))
            conn.execute(text(f'DROP ROLE "{role}"'))


def test_operators_pin_and_unpin_verified_publishers_and_the_label_follows(world):
    owner_store, admin, _, _ = world
    claude = "https://claude.ai/oauth/mcp-oauth-client-metadata"
    assert owner_store.verified_client(claude) == ("Claude", "Anthropic")  # certified hosts, seeded
    tool = "https://tools.example.org/oauth/client.json"
    assert owner_store.verified_client(tool) is None
    with pytest.raises(AccountError):
        admin.pin(act("Reviewed"), "http://tools.example.org/client.json", "Tool", "Example")
    admin.pin(act("Metadata reviewed", "review notes 12"), tool, "Example Tool", "Example Ltd")
    assert owner_store.verified_client(tool) == ("Example Tool", "Example Ltd")
    admin.unpin(act("Publisher changed hands"), tool)
    assert owner_store.verified_client(tool) is None
    with pytest.raises(AccountError) as again:
        admin.unpin(act("Twice"), tool)
    assert again.value.code == "not_found"
    admin.pin(act("Reviewed again"), tool, "Example Tool", "Example Ltd")  # pinned again, same row
    listed = {c["client_id"]: c for c in admin.verified_clients()}
    assert listed[tool]["pinned_by"] == "operator@example.org" and listed[tool]["unpinned_at"] is None
    assert [e["action"] for e in admin.audit(action="client.")][:3] == [
        "client.pinned",
        "client.unpinned",
        "client.pinned",
    ]


def test_owners_are_told_of_new_terms_once_each_and_at_least_30_days_ahead(world, monkeypatch):
    owner_store, admin, _, _ = world
    amina, own = person(owner_store, "amina")
    second = owner_store.create_organisation(amina, "Amina Two")
    _, bola_org = person(owner_store, "bola")
    version = next(iter(policies.CHANGES))
    today = datetime.now(UTC).date()
    soon, later = today + timedelta(days=10), today + timedelta(days=policies.NOTICE_DAYS)
    with pytest.raises(AccountError, match="The website says"):  # never a day the site does not show
        admin.terms_notice(act("New terms"), policies.NEW, policies.TAKES_EFFECT + timedelta(days=1))
    monkeypatch.setattr(policies, "NEW", "2099-01-01")  # the days below are this test's own
    with pytest.raises(AccountError, match="at least 30 days"):
        admin.terms_notice(act("New terms"), version, soon)
    with pytest.raises(AccountError, match="no CHANGES"):
        admin.terms_notice(act("New terms"), "2000-01-01", later)
    counted = admin.terms_notice(act("New terms"), version, later, dry_run=True)
    assert (counted["owners"], counted["organisations"]) == (2, 3) and admin.mailer.sent == []

    class FailsForBola(RecordingMailer):
        def send(self, message):
            super().send(message)
            return message.to != "bola@example.org"

    admin.mailer = FailsForBola()
    told = admin.terms_notice(act("Owner approved"), version, later)
    assert (told["sent"], told["failed"]) == (1, 1)
    assert sorted(m.to for m in admin.mailer.sent) == ["amina@example.org", "bola@example.org"]
    notice = admin.mailer.sent[0] if admin.mailer.sent[0].to == "amina@example.org" else admin.mailer.sent[1]
    assert version in notice.text and "https://site.test/terms/next" in notice.text

    admin.mailer = RecordingMailer()  # the next run tells only the owner whose mail failed
    again = admin.terms_notice(act("Owner approved"), version, later)
    assert (again["owners"], again["sent"]) == (1, 1)
    assert [m.to for m in admin.mailer.sent] == ["bola@example.org"]
    assert admin.terms_notice(act("Owner approved"), version, later)["owners"] == 0
    events = admin.audit(action="terms.")
    assert sorted(e["organisation_id"] for e in events) == sorted([own, second, bola_org])
    assert {e["summary"]["version"] for e in events} == {version}
    sooner = admin.terms_notice(act("Court order"), version, soon, sooner=True, dry_run=True)
    assert sooner["owners"] == 0
