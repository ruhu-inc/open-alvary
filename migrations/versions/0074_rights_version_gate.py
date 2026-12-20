"""The versions a rights record grants, kept as a gate column like the rest (S1 Slice 2 Phase B, AR21).

Migration 0045 keeps what rights.policy.decide reads in generated columns, so the catalogue's counts, its
"has a text" flags and its searches answer from the indexes without reading payloads. A rights record now
names the exact versions it grants (schema.models.RightsRecord.approved_versions). This keeps that list as
gate_granted, so those answers hold each version to its own entry, as decide does: a record that names
its versions grants no other version with the same words. Null where a record names none yet, which then
grants by hash as before.
"""

from alembic import op
from sqlalchemy import text

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def base():
    conn = op.get_bind()
    return conn.dialect.identifier_preparer.quote_identifier(conn.scalar(text("SELECT current_schema()")))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    schema = base()
    op.execute(
        f"ALTER TABLE {schema}.rights ADD COLUMN gate_granted text"
        " GENERATED ALWAYS AS (payload ->> 'approved_versions') STORED"
    )
    op.execute(f"ANALYZE {schema}.rights")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"ALTER TABLE {base()}.rights DROP COLUMN gate_granted")
