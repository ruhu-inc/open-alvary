"""Projects inside an organisation, the foundation (projects plan, phase 3): every organisation has a
default project; keys, connected apps and usage belong to a project of their own organisation; the key
check returns the project and refuses a credential whose project is missing or archived."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_postgres_accounts import (
    CLAUDE,
    ISSUER,
    PEPPER,
    TIER,
    check,
    check_key,
    grant,
    grant_token,
    person,
)

from accounts import keys, privacy
from accounts.ids import PATTERN, new_id
from accounts.store import AccountError, Accounts
from rights.database import PolicyNamespace

pytestmark = pytest.mark.postgres


@pytest.fixture
def accounts(pg_engine):
    migrate(pg_engine)
    return store_for(pg_engine)


def store_for(engine):
    with engine.connect() as conn:
        ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    store = Accounts(engine, ns, key_pepper=PEPPER)
    store.set_tiers([TIER])
    return store


def run(accounts, statement, **params):
    with accounts.engine.begin() as conn:
        names = {
            k: accounts.namespace.qualified(conn, "accounts", k)
            for k in (
                "project",
                "api_key",
                "client_grant",
                "usage_day",
                "organisation",
                "membership",
                "audit_event",
                "admin_key",
            )
        }
        return conn.execute(text(statement.format(**names)), params)


def default_project(accounts, organisation):
    return run(
        accounts, "SELECT id FROM {project} WHERE organisation_id = :o AND is_default", o=organisation
    ).scalar_one()


def add_project(accounts, organisation, name="Production"):
    project = new_id("prj")
    run(
        accounts,
        "INSERT INTO {project} (id, organisation_id, name) VALUES (:id, :o, :n)",
        id=project,
        o=organisation,
        n=name,
    )
    return project


def test_project_ids_have_their_own_prefix():
    assert PATTERN.fullmatch(new_id("prj"))


def test_every_organisation_has_one_default_project_and_its_credentials_land_there(accounts):
    owner, organisation = person(accounts)
    second = accounts.create_organisation(owner, "Second")
    grant(accounts, organisation)
    projects = run(
        accounts, "SELECT organisation_id, name, state FROM {project} WHERE is_default ORDER BY name"
    ).all()
    assert sorted(p.organisation_id for p in projects) == sorted([organisation, second])
    assert {(p.name, p.state) for p in projects} == {("Default", "active")}
    with pytest.raises(DBAPIError):  # one default each
        run(
            accounts,
            "INSERT INTO {project} (id, organisation_id, name, is_default) VALUES (:id, :o, 'Two', true)",
            id=new_id("prj"),
            o=organisation,
        )

    key = accounts.create_key(owner, organisation, kind="service", name="server")
    app = accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE)
    default = default_project(accounts, organisation)
    assert run(accounts, "SELECT project_id FROM {api_key}").scalar_one() == default
    assert run(accounts, "SELECT project_id FROM {client_grant}").scalar_one() == default

    checked = check_key(accounts, key["secret"])
    assert checked["ok"] and checked["project"]["id"] == default
    assert check(accounts, grant_token(app))["project"]["id"] == default
    accounts.record_usage(
        {"organisation": organisation, "credential": checked["credential"], "class": "rest"}
    )
    assert run(accounts, "SELECT project_id FROM {usage_day}").scalar_one() == default


def test_a_credential_cannot_point_at_another_organisations_project(accounts):
    owner, organisation = person(accounts)
    _, other = person(accounts, "other")
    grant(accounts, organisation)
    key = accounts.create_key(owner, organisation, kind="service", name="server")
    elsewhere = default_project(accounts, other)
    with pytest.raises(DBAPIError):
        run(
            accounts,
            "UPDATE {api_key} SET project_id = :p WHERE key_id = :k",
            p=elsewhere,
            k=key["id"].removeprefix("key_"),
        )
    with pytest.raises(AccountError) as refused:
        accounts.create_key(owner, organisation, kind="service", name="x", project_id=elsewhere)
    assert refused.value.code == "not_found"


def test_a_key_in_an_archived_project_is_refused_and_cannot_be_rotated(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = add_project(accounts, organisation)
    key = accounts.create_key(owner, organisation, kind="service", name="server", project_id=production)
    assert check_key(accounts, key["secret"])["project"]["id"] == production

    rotated = accounts.rotate_key(owner, organisation, key["id"], overlap_hours=1)
    assert check_key(accounts, rotated["secret"])["project"]["id"] == production  # rotation keeps it

    run(
        accounts,
        "UPDATE {project} SET state = 'archived', archived_at = now() WHERE id = :p",
        p=production,
    )
    assert check_key(accounts, rotated["secret"])["code"] == "invalid_credentials"  # fails closed
    with pytest.raises(AccountError) as refused:
        accounts.rotate_key(owner, organisation, rotated["id"])
    assert refused.value.code == "project_archived"
    with pytest.raises(AccountError):
        accounts.create_key(owner, organisation, kind="service", name="late", project_id=production)


def test_deleting_an_organisation_archives_its_projects(accounts):
    owner, organisation = person(accounts)
    second = accounts.create_organisation(owner, "Second")
    add_project(accounts, second)
    accounts.delete_organisation(owner, second)
    states = run(accounts, "SELECT state FROM {project} WHERE organisation_id = :o", o=second).scalars().all()
    assert states == ["archived", "archived"]
    assert (
        run(accounts, "SELECT state FROM {project} WHERE organisation_id = :o", o=organisation).scalar_one()
        == "active"
    )


def test_the_calling_key_names_its_project_and_exports_include_projects(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    key = accounts.create_key(owner, organisation, kind="personal", name="laptop")
    described = accounts.credential(organisation, key["id"])
    assert described["project_id"] == default_project(accounts, organisation)
    assert described["project_name"] == "Default"
    app = accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE)
    assert accounts.credential(organisation, app)["project_name"] == "Default"

    mine = privacy.export_person(accounts, owner)
    assert mine["personal_keys"][0]["project_id"] == described["project_id"]
    assert mine["connected_apps"][0]["project_id"] == described["project_id"]
    theirs = privacy.export_organisation(accounts, owner, organisation)
    assert [p["name"] for p in theirs["projects"]] == ["Default"]
    assert theirs["keys"][0]["project_id"] == described["project_id"]


@pytest.mark.fresh_migrations
def test_migration_gives_every_organisation_a_default_and_fills_every_credential_and_usage_row(pg_engine):
    migrate(pg_engine, "0062")
    before = store_for(pg_engine)
    # The old schema predates the instance check. Keep it active after upgrade.
    from unittest.mock import patch

    with patch.object(before, "_require_instance", return_value=None):
        owner, organisation = person(before)
    grant(before, organisation)
    # A key as the code before projects writes it: no project.
    made = keys.generate()
    key = {"id": made.public_id, "secret": made.secret}
    with pg_engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {before.namespace.qualified(conn, 'accounts', 'api_key')} (key_id, kind,"
                " organisation_id, created_by, name, secret_hash, last_four, expires_at)"
                " VALUES (:k, 'service', :o, 'act_test', 'server', :h, :f, now() + interval '30 days')"
            ),
            {
                "k": made.key_id,
                "o": organisation,
                "h": keys.secret_hash(made.secret, PEPPER),
                "f": made.last_four,
            },
        )
    # A connected app, likewise.
    app = new_id("grt")
    with pg_engine.begin() as conn:
        membership = conn.scalar(
            text(
                f"SELECT id FROM {before.namespace.qualified(conn, 'accounts', 'membership')}"
                " WHERE organisation_id = :o"
            ),
            {"o": organisation},
        )
        conn.execute(
            text(
                f"INSERT INTO {before.namespace.qualified(conn, 'accounts', 'client_grant')} (id,"
                " organisation_id, person_id, membership_id, client_id, client_name, client_label, client_host,"
                " resource) VALUES (:g, :o, :p, :m, :cid, 'Claude', 'verified_publisher', 'claude.ai', 'mcp')"
            ),
            {"g": app, "o": organisation, "p": owner, "m": membership, "cid": CLAUDE["client_id"]},
        )
    deleted = before.create_organisation(owner, "Gone")
    with pg_engine.begin() as conn:  # deleted as the code before projects did: softly
        conn.execute(
            text(
                f"UPDATE {before.namespace.qualified(conn, 'accounts', 'organisation')}"
                " SET state = 'deleted', deleted_at = now() WHERE id = :o"
            ),
            {"o": deleted},
        )
    with pg_engine.begin() as conn:
        usage = before.namespace.qualified(conn, "accounts", "usage_day")
        for credential in (
            "key_" + key["id"].removeprefix("key_"),
            app,
            "key_" + "0" * 32,
        ):  # the last: purged
            conn.execute(
                text(
                    f"INSERT INTO {usage} (organisation_id, day, credential, class, requests)"
                    " VALUES (:o, current_date, :c, 'rest', 1)"
                ),
                {"o": organisation, "c": credential},
            )
    migrate(pg_engine)
    after = store_for(pg_engine)
    default = default_project(after, organisation)
    assert run(after, "SELECT DISTINCT project_id FROM {api_key}").scalars().all() == [default]
    assert run(after, "SELECT DISTINCT project_id FROM {client_grant}").scalars().all() == [default]
    assert run(after, "SELECT DISTINCT project_id FROM {usage_day}").scalars().all() == [default]
    assert (
        run(after, "SELECT state FROM {project} WHERE organisation_id = :o", o=deleted).scalar_one()
        == "archived"
    )
    assert check_key(after, key["secret"])["project"]["id"] == default
    assert ISSUER  # the grant still checks, through the same identity
    assert check(after, grant_token(app))["ok"]


# ---------- phase 4: managing projects ----------
def test_owners_create_rename_and_archive_projects_and_archiving_ends_their_credentials(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    made = accounts.create_project(owner, organisation, "  Production  ")
    projects = accounts.list_projects(owner, organisation)
    assert [(p["name"], p["is_default"], p["state"]) for p in projects] == [
        ("Default", True, "active"),
        ("Production", False, "active"),
    ]
    with pytest.raises(AccountError) as taken:
        accounts.create_project(owner, organisation, "production")  # names differ by more than case
    assert taken.value.code == "name_taken"
    with pytest.raises(AccountError):
        accounts.create_project(owner, organisation, "x" * 81)

    revision = projects[1]["revision"]
    with pytest.raises(AccountError) as stale:
        accounts.rename_project(owner, organisation, made, revision + 1, "Live")
    assert stale.value.code == "revision_conflict"
    accounts.rename_project(owner, organisation, made, revision, "Live")
    default = projects[0]
    accounts.rename_project(owner, organisation, default["id"], default["revision"], "Testing")
    with pytest.raises(AccountError) as kept:
        accounts.archive_project(owner, organisation, default["id"], default["revision"] + 1)
    assert kept.value.code == "default_project"

    key = accounts.create_key(owner, organisation, kind="service", name="server", project_id=made)
    elsewhere = accounts.create_key(owner, organisation, kind="service", name="other")
    app = accounts.create_grant(owner, organisation, resource="mcp", project_id=made, **CLAUDE)
    assert [k["id"] for k in accounts.list_keys(owner, organisation, made)] == [key["id"]]
    assert [g["id"] for g in accounts.list_grants(owner, organisation, made)] == [app]
    counted = {p["id"]: (p["keys"], p["apps"]) for p in accounts.list_projects(owner, organisation)}
    assert counted[made] == (1, 1)

    live = next(p for p in accounts.list_projects(owner, organisation) if p["id"] == made)
    assert accounts.archive_project(owner, organisation, made, live["revision"]) == {"keys": 1, "apps": 1}
    assert check_key(accounts, key["secret"])["code"] == "invalid_credentials"
    assert not check(accounts, grant_token(app))["ok"]
    assert check_key(accounts, elsewhere["secret"])["ok"]  # other projects are untouched
    reasons = (
        run(accounts, "SELECT revoked_reason FROM {api_key} WHERE project_id = :p", p=made).scalars().all()
    )
    assert reasons == ["project_archived"]
    with pytest.raises(AccountError) as archived:
        accounts.rename_project(owner, organisation, made, live["revision"] + 1, "Again")
    assert archived.value.code == "project_archived"
    accounts.create_project(owner, organisation, "Live")  # the archived one's name is free again


def test_only_owners_and_admins_manage_projects_and_other_organisations_projects_are_not_found(accounts):
    owner, organisation = person(accounts)
    other_owner, other = person(accounts, "other")
    with pytest.raises(AccountError) as outsider:
        accounts.create_project(other_owner, organisation, "Mine")
    assert outsider.value.code == "not_found"
    theirs = default_project(accounts, other)
    with pytest.raises(AccountError) as hidden:
        accounts.rename_project(owner, organisation, theirs, 1, "Taken")
    assert hidden.value.code == "not_found"
    dev, _ = person(accounts, "dev")
    accounts.accept_invitation(dev, accounts.invite(owner, organisation, "dev@example.org", "developer"))
    with pytest.raises(AccountError) as role:
        accounts.create_project(dev, organisation, "Production")
    assert role.value.code == "role_forbidden"
    assert [p["name"] for p in accounts.list_projects(dev, organisation)] == ["Default"]  # members see them


def test_approving_an_app_into_another_project_moves_it(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    first = accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE)
    assert accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE) == first  # same place: kept
    moved = accounts.create_grant(owner, organisation, resource="mcp", project_id=production, **CLAUDE)
    assert moved != first
    assert accounts.live_connection(owner, CLAUDE["client_id"])["project_name"] == "Production"
    reason = run(accounts, "SELECT revoked_reason FROM {client_grant} WHERE id = :g", g=first).scalar_one()
    assert reason == "replaced"
    usage = accounts.usage(owner, organisation, project_id=production)
    assert usage == []


# ---------- phase 5: project members and roles ----------
def join(accounts, owner, organisation, name, role):
    who, _ = person(accounts, name)
    accounts.accept_invitation(who, accounts.invite(owner, organisation, f"{name}@example.org", role))
    membership = run(
        accounts,
        "SELECT m.id FROM {membership} m WHERE m.person_id = :p AND m.organisation_id = :o",
        p=who,
        o=organisation,
    ).scalar_one()
    return who, membership


def test_a_project_is_seen_and_used_only_by_its_members_with_their_role(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    dev, dev_member = join(accounts, owner, organisation, "dev", "developer")
    viewer, viewer_member = join(accounts, owner, organisation, "viewer", "viewer")
    lead, lead_member = join(accounts, owner, organisation, "lead", "developer")

    # Not added: the project is not there for them.
    assert [p["name"] for p in accounts.list_projects(dev, organisation)] == ["Default"]
    with pytest.raises(AccountError) as hidden:
        accounts.create_key(dev, organisation, kind="personal", name="x", project_id=production)
    assert hidden.value.code == "not_found"
    with pytest.raises(AccountError):
        accounts.list_keys(dev, organisation, production)

    accounts.set_project_member(owner, organisation, production, dev_member, "developer")
    accounts.set_project_member(owner, organisation, production, viewer_member, "viewer")
    accounts.set_project_member(owner, organisation, production, lead_member, "project_admin")
    assert {p["name"]: p["role"] for p in accounts.list_projects(dev, organisation)} == {
        "Default": "developer",
        "Production": "developer",
    }
    assert {p["name"]: p["role"] for p in accounts.list_projects(owner, organisation)}["Production"] == (
        "project_admin"
    )

    mine = accounts.create_key(dev, organisation, kind="personal", name="dev", project_id=production)
    assert check_key(accounts, mine["secret"])["ok"]
    with pytest.raises(AccountError) as service:
        accounts.create_key(dev, organisation, kind="service", name="s", project_id=production)
    assert service.value.code == "role_forbidden"
    with pytest.raises(AccountError) as looker:
        accounts.create_key(viewer, organisation, kind="personal", name="v", project_id=production)
    assert looker.value.code == "role_forbidden"
    assert [k["name"] for k in accounts.list_keys(viewer, organisation, production)] == ["dev"]

    # A project admin who is a developer of the organisation: shared keys, renaming, members, revoking.
    shared = accounts.create_key(lead, organisation, kind="service", name="server", project_id=production)
    assert check_key(accounts, shared["secret"])["ok"]
    revision = next(p for p in accounts.list_projects(lead, organisation) if p["id"] == production)[
        "revision"
    ]
    accounts.rename_project(lead, organisation, production, revision, "Live")
    with pytest.raises(AccountError) as archive:
        accounts.archive_project(lead, organisation, production, revision + 1)
    assert archive.value.code == "role_forbidden"  # creating and archiving stay with owners and admins
    with pytest.raises(AccountError):
        accounts.create_key(lead, organisation, kind="service", name="elsewhere")  # Default: a developer
    with pytest.raises(AccountError):
        accounts.revoke_key(viewer, organisation, mine["id"])
    accounts.rotate_key(lead, organisation, shared["id"])

    members = {m["display_name"]: m for m in accounts.project_members(lead, organisation, production)}
    assert {n: (m["role"], m["added"]) for n, m in members.items()} == {
        "Amina": ("project_admin", False),
        "Dev": ("developer", True),
        "Viewer": ("viewer", True),
        "Lead": ("project_admin", True),
    }
    assert members["Dev"]["email"] == "dev@example.org"
    assert all(m["email"] is None for m in accounts.project_members(dev, organisation, production))
    with pytest.raises(AccountError) as default:
        accounts.set_project_member(
            owner, organisation, default_project(accounts, organisation), dev_member, "viewer"
        )
    assert default.value.code == "default_project"
    owner_member = run(
        accounts,
        "SELECT id FROM {membership} WHERE person_id = :p AND organisation_id = :o",
        p=owner,
        o=organisation,
    ).scalar_one()
    with pytest.raises(AccountError) as already:
        accounts.set_project_member(lead, organisation, production, owner_member, "viewer")
    assert already.value.code == "already_project_admin"
    with pytest.raises(AccountError):
        accounts.set_project_member(dev, organisation, production, viewer_member, "developer")  # not an admin


def test_leaving_a_project_or_becoming_its_viewer_revokes_your_keys_and_apps_there(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    dev, dev_member = join(accounts, owner, organisation, "dev", "developer")
    accounts.set_project_member(owner, organisation, production, dev_member, "developer")
    there = accounts.create_key(dev, organisation, kind="personal", name="there", project_id=production)
    here = accounts.create_key(dev, organisation, kind="personal", name="here")  # the default project
    app = accounts.create_grant(dev, organisation, resource="mcp", project_id=production, **CLAUDE)
    shared = accounts.create_key(owner, organisation, kind="service", name="server", project_id=production)

    accounts.set_project_member(owner, organisation, production, dev_member, "viewer")
    reasons = dict(run(accounts, "SELECT name, revoked_reason FROM {api_key}").all())
    assert reasons == {"there": "removed_from_project", "here": None, "server": None}
    assert run(accounts, "SELECT revoked_reason FROM {client_grant} WHERE id = :g", g=app).scalar_one() == (
        "removed_from_project"
    )
    assert check_key(accounts, here["secret"])["ok"] and check_key(accounts, shared["secret"])["ok"]
    assert check_key(accounts, there["secret"])["code"] == "invalid_credentials"

    accounts.set_project_member(owner, organisation, production, dev_member, "developer")
    again = accounts.create_key(dev, organisation, kind="personal", name="again", project_id=production)
    accounts.remove_project_member(dev, organisation, production, dev_member)  # leaving, themselves
    assert check_key(accounts, again["secret"])["code"] == "invalid_credentials"
    assert [p["name"] for p in accounts.list_projects(dev, organisation)] == ["Default"]


def test_an_admin_lowered_to_developer_is_paused_in_projects_they_were_not_added_to(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    admin, admin_member = join(accounts, owner, organisation, "admin", "admin")
    key = accounts.create_key(admin, organisation, kind="personal", name="admin's", project_id=production)
    assert check_key(accounts, key["secret"])["ok"]
    accounts.change_role(owner, organisation, admin_member, "developer")
    assert check_key(accounts, key["secret"])["code"] == "invalid_credentials"  # paused, not revoked
    assert run(accounts, "SELECT revoked_at FROM {api_key} WHERE name = 'admin''s'").scalar_one() is None
    accounts.set_project_member(owner, organisation, production, admin_member, "developer")
    assert check_key(accounts, key["secret"])["ok"]
    # Leaving the organisation is still 'member_left', not 'removed_from_project'.
    accounts.remove_member(owner, organisation, admin_member)
    assert run(accounts, "SELECT revoked_reason FROM {api_key} WHERE name = 'admin''s'").scalar_one() == (
        "member_left"
    )


# ---------- phase 6: a project's own limits ----------
def test_a_projects_admins_set_its_limits_up_to_the_plans_and_the_key_check_returns_them(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)  # TIER: 120 a minute, burst 60, 8 at once, 1 GB a day
    production = accounts.create_project(owner, organisation, "Production")
    dev, dev_member = join(accounts, owner, organisation, "dev", "developer")
    lead, lead_member = join(accounts, owner, organisation, "lead", "developer")
    accounts.set_project_member(owner, organisation, production, dev_member, "developer")
    accounts.set_project_member(owner, organisation, production, lead_member, "project_admin")

    def revision():
        return next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)[
            "revision"
        ]

    view = accounts.set_project_limits(
        lead, organisation, production, revision(), {"requests_per_minute": 100, "bytes_per_day": 1_000_000}
    )
    assert view["requests_per_minute"] == {"value": 100, "from": "project", "plan": 120}
    assert view["burst"] == {
        "value": 60,
        "from": "plan",
        "plan": 60,
    }  # the smaller of the plan's and the rate
    assert view["concurrency"] == {"value": 8, "from": "plan", "plan": 8}
    listed = next(p for p in accounts.list_projects(dev, organisation) if p["id"] == production)
    assert listed["caps"] == {"requests_per_minute": 100, "bytes_per_day": 1_000_000}
    assert listed["limits"] == view

    for caps, message in (
        ({"requests_per_minute": 5000}, "at most the plan's 120"),
        ({"burst": 0}, "at least 1"),
        ({"burst": 1.5}, "at least 1"),
        ({"speed": 3}, "Unknown limit"),
    ):
        with pytest.raises(AccountError) as wrong:
            accounts.set_project_limits(lead, organisation, production, revision(), caps)
        assert wrong.value.code == "invalid_input" and message in wrong.value.message
    with pytest.raises(AccountError) as stale:
        accounts.set_project_limits(lead, organisation, production, revision() - 1, {})
    assert stale.value.code == "revision_conflict"
    with pytest.raises(AccountError) as developer:
        accounts.set_project_limits(dev, organisation, production, revision(), {})
    assert developer.value.code == "role_forbidden"

    key = accounts.create_key(dev, organisation, kind="personal", name="dev", project_id=production)
    project = check_key(accounts, key["secret"])["project"]
    assert project["id"] == production and project["caps"] == {
        "requests_per_minute": 100,
        "bytes_per_day": 1_000_000,
    }

    # The default project can have limits too; clearing them sends an empty object.
    default = default_project(accounts, organisation)
    default_revision = next(p for p in accounts.list_projects(owner, organisation) if p["is_default"])[
        "revision"
    ]
    accounts.set_project_limits(owner, organisation, default, default_revision, {"concurrency": 3})
    accounts.set_project_limits(owner, organisation, production, revision(), {})
    assert next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)["caps"] == {}
    actions = (
        run(
            accounts,
            "SELECT action FROM {audit_event} WHERE action = 'project.limits_changed' ORDER BY at",
        )
        .scalars()
        .all()
    )
    assert actions == ["project.limits_changed"] * 3


def test_a_cap_left_above_a_lowered_plan_stays_stored_and_the_plan_applies(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    revision = next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)[
        "revision"
    ]
    accounts.set_project_limits(owner, organisation, production, revision, {"concurrency": 6})
    # As if the plan were lowered: the stored cap is now above it.
    run(
        accounts,
        "UPDATE {project} SET caps = CAST(:c AS jsonb) WHERE id = :p",
        c='{"concurrency": 900}',
        p=production,
    )
    listed = next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)
    assert listed["limits"]["concurrency"] == {"value": 8, "from": "plan", "plan": 8}
    # Sending it back unchanged with another limit is not refused because of it.
    accounts.set_project_limits(
        owner, organisation, production, listed["revision"], {"concurrency": 900, "burst": 10}
    )
    assert run(accounts, "SELECT caps FROM {project} WHERE id = :p", p=production).scalar_one() == {
        "concurrency": 900,
        "burst": 10,
    }


# ---------- phase 7: a project's and a key's own restrictions ----------
def test_a_key_restricted_to_classes_and_networks_keeps_them_on_rotation_and_the_check_returns_them(accounts):
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    made = accounts.create_key(
        owner,
        organisation,
        kind="service",
        name="server",
        classes=["mcp"],
        networks="203.0.113.7, 2001:db8::/32",
    )
    returned = check_key(accounts, made["secret"])["key"]
    assert returned == {"classes": ["mcp"], "networks": ["203.0.113.7/32", "2001:db8::/32"]}
    [listed] = accounts.list_keys(owner, organisation)
    assert listed["classes"] == ["mcp"] and listed["networks"] == ["203.0.113.7/32", "2001:db8::/32"]
    described = accounts.credential(organisation, made["id"])
    assert described["classes"] == ["mcp"] and described["networks"] == ["203.0.113.7/32", "2001:db8::/32"]
    rotated = accounts.rotate_key(owner, organisation, made["id"])
    assert check_key(accounts, rotated["secret"])["key"] == returned

    plain = accounts.create_key(owner, organisation, kind="service", name="plain", classes=["rest", "mcp"])
    # Both kept as given, so a plan with bulk reading refuses this key bulk (review 2026-12-09).
    assert check_key(accounts, plain["secret"])["key"] == {"classes": ["rest", "mcp"], "networks": None}
    unrestricted = accounts.create_key(owner, organisation, kind="service", name="unrestricted")
    assert check_key(accounts, unrestricted["secret"])["key"] == {"classes": None, "networks": None}
    for classes, networks, message in (
        ([], None, "at least one kind"),
        (["bulk"], None, "Unknown kind"),
        (None, "not-an-address", "not an address"),
        (None, "0.0.0.0/0", "every address"),
        (None, [f"10.0.{i}.0/24" for i in range(11)], "at most 10"),
    ):
        with pytest.raises(AccountError) as wrong:
            accounts.create_key(
                owner, organisation, kind="service", name="x", classes=classes, networks=networks
            )
        assert wrong.value.code == "invalid_input" and message in wrong.value.message
    app = accounts.create_grant(owner, organisation, resource="mcp", **CLAUDE)
    assert check(accounts, grant_token(app))["key"] is None  # a connected app has neither


def test_a_projects_admins_restrict_it_within_the_plan(accounts):
    owner, organisation = person(accounts)
    accounts.grant_access(
        "op-test",
        organisation,
        tier="pilot",
        scope={"jurisdictions": ["ng", "gh"]},
        source="manual",
        ends_at=None,
        reason="Pilot",
    )
    production = accounts.create_project(owner, organisation, "Production")

    def revision():
        return next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)[
            "revision"
        ]

    kept = accounts.set_project_restrictions(
        owner,
        organisation,
        production,
        revision(),
        {"classes": ["rest"], "jurisdictions": ["NG"], "withdrawals": "not_told", "anchor_text_bytes": 4096},
    )
    assert kept == {
        "classes": ["rest"],
        "jurisdictions": ["ng"],
        "withdrawals": "not_told",
        "anchor_text_bytes": 4096,
    }
    listed = next(p for p in accounts.list_projects(owner, organisation) if p["id"] == production)
    assert listed["restrictions"] == kept
    key = accounts.create_key(owner, organisation, kind="service", name="s", project_id=production)
    assert check_key(accounts, key["secret"])["project"]["restrictions"] == kept

    for sent, message in (
        ({"jurisdictions": ["ke"]}, "Outside the plan's jurisdictions: ke"),
        ({"jurisdictions": ["xx"]}, "Unknown jurisdiction"),
        ({"jurisdictions": []}, "at least one jurisdiction"),
        ({"classes": ["bulk"]}, "doesn't include bulk"),
        ({"withdrawals": "told"}, "not_told"),
        ({"anchor_text_bytes": 10}, "at least 1,024"),
        ({"speed": 1}, "Unknown restriction"),
    ):
        with pytest.raises(AccountError) as wrong:
            accounts.set_project_restrictions(owner, organisation, production, revision(), sent)
        assert wrong.value.code == "invalid_input" and message in wrong.value.message, sent
    # Every class the plan includes is no restriction at all.
    plan_classes = list(accounts.access(organisation)["tier"]["includes"])
    assert (
        accounts.set_project_restrictions(
            owner, organisation, production, revision(), {"classes": plan_classes}
        )
        == {}
    )
    accounts.set_project_restrictions(owner, organisation, production, revision(), {"classes": ["rest"]})
    dev, dev_member = join(accounts, owner, organisation, "dev", "developer")
    accounts.set_project_member(owner, organisation, production, dev_member, "project_admin")
    # A project admin who is a developer of the organisation sets them too.
    accounts.set_project_restrictions(
        dev, organisation, production, revision(), {"classes": ["rest"], "withdrawals": "not_told"}
    )
    actions = run(
        accounts, "SELECT count(*) FROM {audit_event} WHERE action = 'project.restrictions_changed'"
    ).scalar_one()
    assert actions == 4


def test_deleting_a_key_revokes_it_first_and_takes_it_off_the_list_but_keeps_its_row(accounts):
    """Owner, 2026-12-14: "delete api key like in Google AI Studio … revoke before delete"."""
    owner, organisation = person(accounts)
    grant(accounts, organisation)
    production = accounts.create_project(owner, organisation, "Production")
    dev, dev_member = join(accounts, owner, organisation, "dev", "developer")
    viewer, viewer_member = join(accounts, owner, organisation, "viewer", "viewer")
    accounts.set_project_member(owner, organisation, production, dev_member, "developer")
    accounts.set_project_member(owner, organisation, production, viewer_member, "viewer")
    working = accounts.create_key(dev, organisation, kind="personal", name="working", project_id=production)
    revoked = accounts.create_key(dev, organisation, kind="personal", name="revoked", project_id=production)
    shared = accounts.create_key(owner, organisation, kind="service", name="server", project_id=production)
    accounts.revoke_key(dev, organisation, revoked["id"])

    # Only its holder or an admin of its project; a viewer and another developer are told it isn't there.
    for who, key in ((viewer, working), (dev, shared)):
        with pytest.raises(AccountError) as refused:
            accounts.delete_key(who, organisation, key["id"])
        assert refused.value.code == "not_found"

    # A working key is revoked first; a revoked one only leaves the list. A revoked key stays listed until then.
    assert {k["name"]: k["state"] for k in accounts.list_keys(dev, organisation, production)} == {
        "working": "active",
        "revoked": "revoked",
        "server": "active",
    }
    accounts.delete_key(dev, organisation, working["id"])
    accounts.delete_key(dev, organisation, revoked["id"])
    accounts.delete_key(owner, organisation, shared["id"])  # an admin, for a shared key
    assert accounts.list_keys(owner, organisation, production) == []
    for key in (working, revoked, shared):
        assert check_key(accounts, key["secret"])["code"] == "invalid_credentials"
    with pytest.raises(AccountError) as again:
        accounts.delete_key(dev, organisation, working["id"])
    assert again.value.code == "not_found"

    rows = run(
        accounts,
        "SELECT name, revoked_reason, deleted_at IS NOT NULL FROM {api_key} WHERE organisation_id = :o"
        " ORDER BY name",
        o=organisation,
    ).all()
    assert [tuple(r) for r in rows] == [
        ("revoked", "holder", True),
        ("server", "administrator", True),
        ("working", "holder", True),
    ]
    actions = run(
        accounts,
        "SELECT action, count(*) FROM {audit_event} WHERE organisation_id = :o AND action LIKE 'key.%'"
        " GROUP BY action ORDER BY action",
        o=organisation,
    ).all()
    # Three made; the one revoked before, and the two revoked by deleting; three deleted.
    assert [tuple(r) for r in actions] == [("key.created", 3), ("key.deleted", 3), ("key.revoked", 3)]
