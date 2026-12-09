"""Who may do what in an organisation (MAC-03), checked on the server for every action."""

ROLES = ("owner", "admin", "developer", "viewer")
# An admin key acts with this role (projects plan 6.9): it manages projects, their members, service keys and
# connected apps, and reads usage; never people of the organisation, billing, personal keys or the corpus.
ADMIN_KEY = "admin_key"
EVERYONE = frozenset(ROLES)
MANAGERS = frozenset({"owner", "admin"})
BUILDERS = frozenset({"owner", "admin", "developer"})

ALLOWED = {
    "organisation.read": EVERYONE | {ADMIN_KEY},
    "usage.read": EVERYONE | {ADMIN_KEY},
    "audit.read": MANAGERS,
    "organisation.update": MANAGERS,
    "member.invite": MANAGERS,  # inviting an owner: owners only (invite_roles)
    "member.change_role": MANAGERS,
    "member.remove": MANAGERS,
    "key.personal": BUILDERS,
    "key.service": MANAGERS | {ADMIN_KEY},
    "key.revoke_any": MANAGERS | {ADMIN_KEY},
    "client.connect": BUILDERS,
    "client.revoke_any": MANAGERS | {ADMIN_KEY},
    # Projects (projects plan): create, rename, archive. Project roles come in phase 5.
    "project.manage": MANAGERS | {ADMIN_KEY},
    # Admin keys (phase 8): owners make them; owners and admins see and revoke them.
    "admin_key.create": frozenset({"owner"}),
    "admin_key.read": MANAGERS,
    "admin_key.revoke": MANAGERS,
    "access.request": frozenset({"owner"}),
    "access.end": frozenset({"owner"}),
    "organisation.delete": frozenset({"owner"}),
    "ownership.transfer": frozenset({"owner"}),
}


def can(role: str | None, action: str) -> bool:
    return role in ALLOWED[action]


def invite_roles(role: str) -> tuple[str, ...]:
    """The roles a member may grant by invitation."""
    if role == "owner":
        return ROLES
    if role == "admin":
        return ("admin", "developer", "viewer")
    return ()


def may_change(actor_role: str, actor_is_target: bool, old: str, new: str) -> bool:
    """Role changes: owners change any; admins move people among admin, developer and viewer, not
    themselves; nobody raises their own role."""
    if actor_is_target and ROLES.index(new) < ROLES.index(old):
        return False
    if actor_role == "owner":
        return True
    return actor_role == "admin" and not actor_is_target and old != "owner" and new != "owner"


def may_remove(actor_role: str, actor_is_target: bool, target_role: str) -> bool:
    if actor_is_target:
        return True  # leaving; the database refuses the last owner
    if target_role == "owner":
        return actor_role == "owner"
    return actor_role in MANAGERS


# ---------- projects (projects plan, phase 5) ----------
# A person's role in a project: owners and admins of the organisation are admins of every project without
# being added; in the default project every member has the role matching their organisation role
# (developer, viewer); in any other project, the role they were added with, or none.
PROJECT_ROLES = ("project_admin", "developer", "viewer")
IN_PROJECT = frozenset(PROJECT_ROLES)
PROJECT_BUILDERS = frozenset({"project_admin", "developer"})
PROJECT_ADMINS = frozenset({"project_admin"})

PROJECT_ALLOWED = {
    "project.read": IN_PROJECT,
    "usage.read": IN_PROJECT,
    "key.read": IN_PROJECT,  # the project's keys, never their secrets
    "project.rename": PROJECT_ADMINS,
    "project.limits": PROJECT_ADMINS,
    "project.restrict": PROJECT_ADMINS,
    "project.member": PROJECT_ADMINS,
    "key.personal": PROJECT_BUILDERS,
    "key.service": PROJECT_ADMINS,
    "key.revoke_any": PROJECT_ADMINS,
    "client.connect": PROJECT_BUILDERS,
    "client.revoke_any": PROJECT_ADMINS,
}


def project_role(organisation_role: str, is_default: bool, added_as: str | None) -> str | None:
    if organisation_role in MANAGERS or organisation_role == ADMIN_KEY:
        return "project_admin"
    if is_default:
        return organisation_role if organisation_role in ("developer", "viewer") else None
    return added_as


def project_can(role: str | None, action: str) -> bool:
    return role in PROJECT_ALLOWED[action]
