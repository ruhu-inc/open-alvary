"""Reader reports, and who a console account says it is (owner, 2026-12-05).

accounts.reader_report holds what readers point at on a public record: the whole record, a part of its text
or words in it, with a reason from a fixed list. It holds no address and nothing typed: the words are checked
against the published text before they are written, and the network is a keyed one-way code that changes
every day and is cleared the next day. Closed reports are deleted 90 days after closing. The website writes
only through policy.record_report(jsonb), which applies the limits (5 spots on one record and 10 reports from
one network a day, 1,000 a day from everyone) and can neither read a report nor change one; the workbench's
Access role reads them, without the network code, and closes them (accounts.access_admin).

accounts.site_ticket_key holds the key the website signs its short-lived page tickets with, made on first use
through policy.site_ticket_key(bytea).

accounts.person gains describes and works_in: what best describes the person and the country they mainly work
in, both optional, shown only as totals.

The logins reach the new table and functions once rights/logins.py names them (the migrate job's last step).
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace
from rights.sql_resources import install_new, remove_new

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

RESOURCE_HASH = "625a7d02dd657b26210a366a3c6e4e1ea9b584bc782b484fd4373ee652f21a37"
# Fresh provisioning gets the same grants from rights/sql/provision/v0060.sql.
GUARD_GRANTS = (
    "GRANT SELECT,INSERT,UPDATE,DELETE ON {{accounts}}.reader_report, {{accounts}}.site_ticket_key TO {{role_guard}}",
    "GRANT EXECUTE ON FUNCTION {{policy}}.record_report(jsonb) TO {{role_serving}}",
    "GRANT EXECUTE ON FUNCTION {{policy}}.site_ticket_key(bytea) TO {{role_serving}}",
)


def namespace():
    return PolicyNamespace(op.get_bind().scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    install_new(op.get_bind(), namespace(), "v0060", RESOURCE_HASH, (), GUARD_GRANTS)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns = op.get_bind(), namespace()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {ns.qualified(conn, 'accounts', 'reader_report')})")):
        raise RuntimeError("Reader reports exist; a downgrade would delete them")
    person = ns.qualified(conn, "accounts", "person")
    if conn.scalar(
        text(f"SELECT EXISTS(SELECT 1 FROM {person} WHERE describes IS NOT NULL OR works_in IS NOT NULL)")
    ):
        raise RuntimeError("People have said what describes them; a downgrade would lose it")
    remove_new(conn, ns, "v0060", RESOURCE_HASH)
