"""Each citation's and treatment's words name the version they were taken from (S1 Slice 2 Phase C, AR21).

Migration 0052 tied the words to the content hash of the citing text. Two versions can have the same
words, so a twin kept them served after the very version they were taken from was withdrawn by name.
source_version_id records that version; the words are served only while it is public. Rows recorded
before this have none, and keep the hash rule until they are published again.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def corpus():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn.dialect.identifier_preparer.quote_identifier(ns.schema("corpus"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    schema = corpus()
    for table in ("citation", "judicial_treatment"):
        op.execute(
            f"ALTER TABLE {schema}.{table} ADD COLUMN source_version_id text"
            " CHECK (char_length(source_version_id) BETWEEN 1 AND 160)"
        )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    schema = corpus()
    conn = op.get_bind()
    # Which version a quote was taken from cannot be worked out again once dropped (W17).
    for table in ("citation", "judicial_treatment"):
        op.execute(f"LOCK TABLE {schema}.{table} IN ACCESS EXCLUSIVE MODE")
        bound = conn.scalar(
            text(f"SELECT count(*) FROM {schema}.{table} WHERE source_version_id IS NOT NULL")
        )
        if bound:
            raise RuntimeError(
                f"{bound} rows of corpus.{table} name the version their quote is from, which would be lost:"
                " restore from a backup taken before the upgrade instead of downgrading"
            )
    for table in ("citation", "judicial_treatment"):
        op.execute(f"ALTER TABLE {schema}.{table} DROP COLUMN source_version_id")
