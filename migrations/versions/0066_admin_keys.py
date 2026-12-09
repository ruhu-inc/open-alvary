"""Admin keys and the management API (docs/architecture/projects-in-organisations-plan.md 6.9, phase 8,
decision O2; owner, 2026-12-09).

accounts.admin_key: an organisation's admin keys, made by an owner, for at most 90 days, each with its own
actor (no person) so the audit log and the keys it makes name it. audit_event.actor_type gains 'admin_key'.
policy.check_admin_key(jsonb) checks a key without the service reading its hash, as check_credential does
for API keys; it runs as the guard, which reads admin_key and updates its last use (granted here where the
role exists, and by provisioning bundle v0066 where it is made later). The credential gate never sees
admin keys: they cannot read the corpus.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

RESOURCE_HASH = "97620732cff826bea2a9eaf40a58ce0751c2307ba9356d5ac2dc4e6ca9cb51fe"
# Fresh provisioning gets the same grants from rights/sql/provision/v0066.sql.
GUARD_GRANTS = (
    "GRANT SELECT, UPDATE (last_used_at) ON {{accounts}}.admin_key TO {{role_guard}}",
    "GRANT EXECUTE ON FUNCTION {{policy}}.check_admin_key(jsonb) TO {{role_serving}}",
)


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0066", RESOURCE_HASH, (), GUARD_GRANTS)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'admin_key')})")):
        raise RuntimeError("Admin keys exist; a downgrade would lose them")
    audit = ns.qualified(conn, "accounts", "audit_event")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {audit} WHERE actor_type = 'admin_key')")):
        raise RuntimeError("Admin keys acted; a downgrade would lose who did")
    remove_new(conn, ns, "v0066", RESOURCE_HASH)
