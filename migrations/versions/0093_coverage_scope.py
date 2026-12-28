"""A coverage statement says what it covers and what it leaves out (S4 M9b, CL-10).

``state`` is ``complete`` or ``incomplete``: known gaps are recorded, never left to be assumed away.
``language`` limits the statement to one language's readers, ``since`` is the first day whose changes
were looked for, and ``exclusions`` are what was not checked, in words a reader is shown. An incomplete
statement names at least one. A record may now have one standing statement for each language."""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def _table():
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return None, None
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, ns.qualified(conn, "corpus", "coverage_attestation")


def upgrade():
    _, table = _table()
    if table:
        op.execute(
            f"ALTER TABLE {table}"
            " ADD COLUMN state text NOT NULL DEFAULT 'complete' CHECK (state IN ('complete', 'incomplete')),"
            " ADD COLUMN language text CHECK (char_length(language) BETWEEN 2 AND 35),"
            " ADD COLUMN since date,"
            " ADD COLUMN exclusions jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(exclusions) = 'array'),"
            " ADD CONSTRAINT coverage_period CHECK (since IS NULL OR since <= cutoff),"
            " ADD CONSTRAINT coverage_gaps CHECK (state = 'complete' OR jsonb_array_length(exclusions) > 0)"
        )


def downgrade():
    conn, table = _table()
    if table:
        said = "state <> 'complete' OR language IS NOT NULL OR since IS NOT NULL OR exclusions <> '[]'::jsonb"
        if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE {said})")):
            raise RuntimeError("Coverage statements exist; a downgrade would drop what they leave out")
        op.execute(
            f"ALTER TABLE {table} DROP CONSTRAINT coverage_gaps, DROP CONSTRAINT coverage_period,"
            " DROP COLUMN exclusions, DROP COLUMN since, DROP COLUMN language, DROP COLUMN state"
        )
