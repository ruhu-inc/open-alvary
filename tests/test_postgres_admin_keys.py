"""Admin keys and the management API (projects plan 6.9, phase 8): an owner makes an organisation's admin
keys (at most 5, at most 90 days); one manages projects, their members, service keys and connected apps, and
reads usage, with the console's rules and audit; it never reads the corpus."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_postgres import pg_engine as pg_engine
from test_postgres_accounts import CLAUDE, grant, person
from test_postgres_projects import accounts as accounts  # noqa: F401  (the fixture)
from test_postgres_projects import join, run

from accounts import privacy
from accounts.store import AccountError
from api.admin import create_admin_app
from api.credentials import FailedKeys

pytestmark = pytest.mark.postgres


def management(accounts, failed_keys=None):
    parent = FastAPI()
    parent.mount("/api/v1/organisations", create_admin_app(accounts, failed_keys=failed_keys))
    return TestClient(
        parent, base_url="https://open.example.test/api/v1/organisations", client=("203.0.113.5", 50000)
    )


def bearer(secret):
    return {"Authorization": f"Bearer {secret}"}


def test_only_owners_make_admin_keys_at_most_five_for_at_most_90_days(accounts):
    owner, organisation = person(accounts)
    admin, _ = join(accounts, owner, organisation, "ade", "admin")
    developer, _ = join(accounts, owner, organisation, "dev", "developer")
    for who in (admin, developer):
        with pytest.raises(AccountError) as refused:
            accounts.create_admin_key(who, organisation, "ci")
        assert refused.value.code == "role_forbidden"
    with pytest.raises(AccountError) as refused:
        accounts.create_admin_key(owner, organisation, "ci", days=91)
    assert refused.value.code == "invalid_input"

    made = [accounts.create_admin_key(owner, organisation, f"ci {n}") for n in range(5)]
    assert all(k["secret"].startswith("oa_admin_") and k["id"].startswith("adk_") for k in made)
    with pytest.raises(AccountError) as refused:
        accounts.create_admin_key(owner, organisation, "sixth")
    assert refused.value.code == "limit_reached"

    # Admins see and revoke them; developers don't see them; the list never holds a secret.
    listed = accounts.list_admin_keys(admin, organisation)
    assert len(listed) == 5 and all("secret" not in k for k in listed)
    assert {k["created_by"] for k in listed} == {"Amina"}
    with pytest.raises(AccountError):
        accounts.list_admin_keys(developer, organisation)
    accounts.revoke_admin_key(admin, organisation, made[0]["id"])
    accounts.create_admin_key(owner, organisation, "sixth")  # a place is free again
    with pytest.raises(AccountError) as refused:
        accounts.admin_caller(made[0]["secret"])
    assert refused.value.code == "invalid_credentials"
    actions = run(
        accounts,
        "SELECT action FROM {audit_event} WHERE organisation_id = :o AND action LIKE 'admin_key.%' ORDER BY seq",
        o=organisation,
    ).scalars()
    assert list(actions) == ["admin_key.created"] * 5 + ["admin_key.revoked", "admin_key.created"]


def test_an_admin_key_manages_projects_keys_members_and_apps_and_is_named_in_the_audit(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    _, dana = join(accounts, owner, organisation, "dana", "developer")
    admin_key = accounts.create_admin_key(owner, organisation, "provisioning")
    api = management(accounts)
    auth = bearer(admin_key["secret"])

    shown = api.get(f"/{organisation}", headers=auth)
    assert shown.status_code == 200 and shown.json()["id"] == organisation
    members = api.get(f"/{organisation}/members", headers=auth).json()["members"]
    assert {m["role"] for m in members} == {"owner", "developer"} and all("email" not in m for m in members)

    made = api.post(f"/{organisation}/projects", json={"name": "Production"}, headers=auth)
    assert made.status_code == 201
    project = made.json()["id"]
    projects = api.get(f"/{organisation}/projects", headers=auth).json()["projects"]
    assert {p["name"] for p in projects} == {"Default", "Production"}
    assert {p["role"] for p in projects} == {"project_admin"}

    assert (
        api.put(
            f"/{organisation}/projects/{project}/members/{dana}", json={"role": "developer"}, headers=auth
        ).status_code
        == 204
    )
    in_project = api.get(f"/{organisation}/projects/{project}/members", headers=auth).json()["members"]
    assert dana in {m["membership_id"] for m in in_project}
    # No one's email reaches an admin key, here or in the default project (review 2026-12-09).
    assert all("email" not in m for m in in_project)
    default = next(p["id"] for p in accounts.list_projects(owner, organisation) if p["is_default"])
    assert all(m["email"] is None for m in accounts.project_members(admin_key["id"], organisation, default))
    assert all(m["email"] for m in accounts.project_members(owner, organisation, default))

    key = api.post(f"/{organisation}/keys", json={"name": "server", "project_id": project}, headers=auth)
    assert key.status_code == 201 and key.json()["kind"] == "service"
    assert key.json()["secret"].startswith("oa_live_")
    personal = api.post(f"/{organisation}/keys", json={"name": "mine", "kind": "personal"}, headers=auth)
    assert personal.status_code == 403 and personal.json()["error"]["code"] == "role_forbidden"
    for wrong in ({"name": 12345}, {"name": "x", "days": True}, {"name": "x", "days": "30"}):
        refused = api.post(f"/{organisation}/keys", json={**wrong, "project_id": project}, headers=auth)
        assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_input", wrong
    with pytest.raises(AccountError):  # nor through the store
        accounts.create_key(admin_key["id"], organisation, kind="personal", name="mine")
    listed = api.get(f"/{organisation}/keys", params={"project": project}, headers=auth).json()["keys"]
    assert [(k["name"], k["created_by"]) for k in listed] == [("server", "Admin key: provisioning")]
    for wrong in (False, True, "1"):
        refused = api.post(
            f"/{organisation}/keys/{key.json()['id']}/rotate", json={"overlap_hours": wrong}, headers=auth
        )
        assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_input", wrong
    rotated = api.post(
        f"/{organisation}/keys/{key.json()['id']}/rotate", json={"overlap_hours": 0}, headers=auth
    )
    assert rotated.status_code == 201
    assert api.post(f"/{organisation}/keys/{rotated.json()['id']}/revoke", headers=auth).status_code == 204

    # A person's connected app: the admin key lists and revokes it, and can't connect one.
    app = accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE)
    clients = api.get(f"/{organisation}/clients", headers=auth).json()["clients"]
    assert [c["id"] for c in clients] == [app]
    assert clients[0]["mine"] is False
    assert api.post(f"/{organisation}/clients/{app}/revoke", headers=auth).status_code == 204
    assert api.get(f"/{organisation}/usage", headers=auth).status_code == 200

    revision = next(
        p["revision"]
        for p in api.get(f"/{organisation}/projects", headers=auth).json()["projects"]
        if p["id"] == project
    )
    archived = api.post(
        f"/{organisation}/projects/{project}/archive", json={"revision": revision}, headers=auth
    )
    assert archived.status_code == 200, archived.json()

    actors = run(
        accounts,
        "SELECT DISTINCT actor_type FROM {audit_event} WHERE organisation_id = :o"
        " AND action IN ('project.created','key.created','key.revoked','client.revoked','project.archived',"
        "'project.member_added')",
        o=organisation,
    ).scalars()
    assert set(actors) == {"admin_key"}
    # Named by the key in the console's audit log, the organisation's export and the workbench.
    logged = accounts.audit_log(owner, organisation)
    assert {e["actor"] for e in logged if e["actor_type"] == "admin_key"} == {"Admin key: provisioning"}
    exported = privacy.export_organisation(accounts, owner, organisation)["audit_log"]
    assert {e["actor"] for e in exported if e["actor_type"] == "admin_key"} == {"Admin key: provisioning"}


def test_the_management_api_refuses_other_credentials_and_organisations(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    _, other = person(accounts, "bola")
    admin_key = accounts.create_admin_key(owner, organisation, "ci")
    api_key = accounts.create_key(owner, organisation, kind="service", name="server")
    api = management(accounts)

    missing = api.get(f"/{organisation}/projects")
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "credential_required"
    assert "Bearer" in missing.headers["WWW-Authenticate"]
    reading = api.get(f"/{organisation}/projects", headers=bearer(api_key["secret"]))
    assert reading.status_code == 403 and reading.json()["error"]["code"] == "admin_key_required"
    wrong = api.get(f"/{organisation}/projects", headers=bearer(admin_key["secret"][:-4] + "AAAA"))
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_credentials"
    elsewhere = api.get(f"/{other}/projects", headers=bearer(admin_key["secret"]))
    assert elsewhere.status_code == 404
    # Nothing outside the management routes, and admin keys don't make admin keys.
    assert api.post(
        f"/{organisation}/admin-keys", json={"name": "x"}, headers=bearer(admin_key["secret"])
    ).status_code in (404, 405)
    with pytest.raises(AccountError):
        accounts.create_admin_key(admin_key["id"], organisation, "more")
    with pytest.raises(AccountError):  # nor people's business
        accounts.audit_log(admin_key["id"], organisation)


def test_wrong_admin_keys_are_held_back_by_address(accounts):
    owner, organisation = person(accounts)
    admin_key = accounts.create_admin_key(owner, organisation, "ci")
    api = management(accounts, FailedKeys(limit=3))
    wrong = bearer("oa_admin_" + "0" * 32 + "_" + "A" * 43)
    codes = [api.get(f"/{organisation}/projects", headers=wrong).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    held = api.get(f"/{organisation}/projects", headers=bearer(admin_key["secret"]))
    assert held.status_code == 429 and held.headers["Retry-After"]


def test_deleting_the_organisation_ends_its_admin_keys(accounts):
    owner, organisation = person(accounts)
    second = accounts.create_organisation(owner, "Second")
    made = accounts.create_admin_key(owner, second, "ci")
    assert accounts.admin_caller(made["secret"])["organisation_id"] == second
    accounts.delete_organisation(owner, second)
    with pytest.raises(AccountError):
        accounts.admin_caller(made["secret"])
    reason = run(accounts, "SELECT revoked_reason FROM {admin_key} WHERE organisation_id = :o", o=second)
    assert reason.scalar_one() == "organisation_deleted"


def test_deleting_an_admin_key_revokes_it_first_and_takes_it_off_the_list(accounts):
    """Owner, 2026-12-14: delete, as in Google AI Studio, revoking first."""
    owner, organisation = person(accounts)
    admin, _ = join(accounts, owner, organisation, "ade", "admin")
    developer, _ = join(accounts, owner, organisation, "dev", "developer")
    working = accounts.create_admin_key(owner, organisation, "ci")
    revoked = accounts.create_admin_key(owner, organisation, "old")
    accounts.revoke_admin_key(owner, organisation, revoked["id"])
    with pytest.raises(AccountError) as refused:
        accounts.delete_admin_key(developer, organisation, working["id"])
    assert refused.value.code == "role_forbidden"

    accounts.delete_admin_key(admin, organisation, working["id"])
    assert [k["name"] for k in accounts.list_admin_keys(owner, organisation)] == ["old"]
    accounts.delete_admin_key(owner, organisation, revoked["id"])
    assert accounts.list_admin_keys(owner, organisation) == []
    with pytest.raises(AccountError) as gone:
        accounts.admin_caller(working["secret"])
    assert gone.value.code == "invalid_credentials"
    with pytest.raises(AccountError) as again:
        accounts.delete_admin_key(owner, organisation, working["id"])
    assert again.value.code == "not_found"
    actions = run(
        accounts,
        "SELECT action FROM {audit_event} WHERE organisation_id = :o AND action LIKE 'admin_key.%' ORDER BY seq",
        o=organisation,
    ).scalars()
    assert list(actions) == ["admin_key.created"] * 2 + [
        "admin_key.revoked",
        "admin_key.revoked",
        "admin_key.deleted",
        "admin_key.deleted",
    ]
