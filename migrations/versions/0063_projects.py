"""Projects inside an organisation, the foundation (docs/architecture/projects-in-organisations-plan.md,
phase 3; owner, 2026-12-09).

accounts.project: an organisation's projects, each with a name, a state, and (for later phases) caps and
restrictions below the plan. Every organisation has exactly one default project, "Default": made here for
each organisation that exists (deleted ones included, archived with them) and, by a trigger, for each made
later. api_key, client_grant and usage_day gain project_id, filled here from the organisation's default,
and NOT NULL at once: a trigger fills it for any row written without one, so an image older than projects,
still serving while this runs, keeps writing keys, apps and usage as before. A credential's project is of
its own organisation, by a composite foreign key. A usage row whose credential is already purged goes to
its organisation's default.

policy.check_credential(jsonb) is replaced to read the credential's project within its organisation and
refuse the credential (invalid_credentials) when that project is missing or archived, and to return it
(id, caps, restrictions); signature, owner and grants stay. The gate's role reads accounts.project (granted
here where the role exists, and by provisioning bundle v0063 where it is made later); the logins reach the
table once rights/logins.py names it (the migrate job's last step).
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install, install_new, remove_new

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None

RESOURCE_HASH = "a64314de0c1f9fd469b9f782183b54ae72de999aa8e3274c56f5553e014b7c72"
GUARD_GRANTS = ("GRANT SELECT ON {{accounts}}.project TO {{role_guard}}",)


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    install_new(conn, ns, "v0063", RESOURCE_HASH, (), GUARD_GRANTS)
    install(conn, ns, "v0063", RESOURCE_HASH)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    project = ns.qualified(conn, "accounts", "project")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {project} WHERE NOT is_default)")):
        raise RuntimeError("Projects other than the defaults exist; a downgrade would lose them")
    if conn.scalar(
        text(
            f"SELECT EXISTS(SELECT 1 FROM {project} WHERE caps <> '{{}}'::jsonb OR restrictions <> '{{}}'::jsonb)"
        )
    ):
        raise RuntimeError("Projects carry limits or restrictions; a downgrade would lose them")
    for table in ("api_key", "client_grant"):
        qualified = ns.qualified(conn, "accounts", table)
        if conn.scalar(
            text(f"SELECT EXISTS(SELECT 1 FROM {qualified} WHERE revoked_reason = 'project_archived')")
        ):
            raise RuntimeError("Credentials were ended by archiving a project; a downgrade would lose why")
    install(conn, ns, "v0063", RESOURCE_HASH, downgrade=True)
    remove_new(conn, ns, "v0063", RESOURCE_HASH)
