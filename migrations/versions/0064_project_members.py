"""Project members and roles (docs/architecture/projects-in-organisations-plan.md, phase 5; owner,
2026-12-09).

accounts.project_member: a person's role in a project other than the default (project_admin, developer,
viewer), of the same organisation as the project and the membership (composite foreign keys). Owners and
admins of the organisation are admins of every project without a row; in the default project every member
has the role matching their organisation role. Removing someone from a project, or making them its viewer,
revokes their own keys and connected apps in it ('removed_from_project'), by trigger.

policy.check_credential(jsonb) is replaced so a person's own key or connected app works only while they may
make one in its project; signature, owner and grants stay. The gate's role reads project_member (granted
here where the role exists, and by provisioning bundle v0064 where it is made later).
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install, install_new, remove_new

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None

RESOURCE_HASH = "df148d7fa9619061514cde74725787e6e56fafe2f728dc260ec15499301ea3cc"
GUARD_GRANTS = ("GRANT SELECT ON {{accounts}}.project_member TO {{role_guard}}",)


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    install_new(conn, ns, "v0064", RESOURCE_HASH, (), GUARD_GRANTS)
    install(conn, ns, "v0064", RESOURCE_HASH)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'project_member')})")):
        raise RuntimeError("Project members exist; a downgrade would lose them")
    for table in ("api_key", "client_grant"):
        qualified = ns.qualified(conn, "accounts", table)
        if conn.scalar(
            text(f"SELECT EXISTS(SELECT 1 FROM {qualified} WHERE revoked_reason = 'removed_from_project')")
        ):
            raise RuntimeError("Credentials were ended by leaving a project; a downgrade would lose why")
    install(conn, ns, "v0064", RESOURCE_HASH, downgrade=True)
    remove_new(conn, ns, "v0064", RESOURCE_HASH)
