"""The amending law's own words, kept with each change it makes to another law.

Most amending laws are not records here, so a reader told that a section was replaced could not read what
replaced it. ``corpus.legal_change.amending_words`` holds the words a reviewer took from the amending law's
text: public, unlike ``evidence_quote``, which stays the reviewer's note of where the change is stated.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None

MOST = 20_000  # operations.legal_changes.MOST_WORDS


def table():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, f"{conn.dialect.identifier_preparer.quote_identifier(ns.schema('corpus'))}.legal_change"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    _, changes = table()
    op.execute(
        f"ALTER TABLE {changes} ADD COLUMN amending_words text"
        f" CHECK (char_length(amending_words) BETWEEN 1 AND {MOST})"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, changes = table()
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {changes} WHERE amending_words IS NOT NULL)")):
        raise RuntimeError("Amending words are recorded; they would be lost.")
    op.execute(f"ALTER TABLE {changes} DROP COLUMN amending_words")
