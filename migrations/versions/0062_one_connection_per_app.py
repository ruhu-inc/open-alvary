"""A person holds one live grant per app, across organisations and resources (MAC-07).

The sign-in provider keeps one {org, grant} per person per app and stamps it on every token renewal,
since a renewal cannot show the approval page (deployment/auth0/post_login.js). 0051 allowed one live
grant per organisation and resource, so a person who connected the same app to two organisations held
two: an older session's renewal then carried the newer grant, that is, the other organisation's access.
Connecting an app again now ends the earlier grant (accounts/store.py, create_grant), and the database
refuses a second live one.

Grants that are already duplicates are revoked as 'replaced'. The one kept is the one the provider most
likely holds: approving again returned an older grant (0051), so the newest is not always it; the one
used or made last is kept.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

UPGRADE = """
UPDATE {a}.client_grant SET revoked_at = statement_timestamp(), revoked_reason = 'replaced'
WHERE revoked_at IS NULL AND id NOT IN (
    SELECT DISTINCT ON (person_id, client_id) id FROM {a}.client_grant
    WHERE revoked_at IS NULL
    ORDER BY person_id, client_id, GREATEST(created_at, COALESCE(last_used_at, created_at)) DESC, id DESC
);
DROP INDEX {a}.client_grant_one_active;
CREATE UNIQUE INDEX client_grant_one_active ON {a}.client_grant (person_id, client_id) WHERE revoked_at IS NULL;
"""

# Grants revoked by the upgrade stay revoked: their tokens are no longer the ones the provider holds.
DOWNGRADE = """
DROP INDEX {a}.client_grant_one_active;
CREATE UNIQUE INDEX client_grant_one_active ON {a}.client_grant (person_id, organisation_id, client_id, resource)
    WHERE revoked_at IS NULL;
"""


def schema():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn.dialect.identifier_preparer.quote_identifier(ns.schema("accounts"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(UPGRADE.format(a=schema()))


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(DOWNGRADE.format(a=schema()))
