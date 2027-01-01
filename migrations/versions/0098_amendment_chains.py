"""A change to a law that is not here, and the earlier Act that put the changed words in.

A later Act often changes words an earlier Act put into a main law. The main law may have no record, and its
text may not have the section, because the earlier Act added it. ``corpus.legal_change`` now keeps the law
changed by its name as cited (``affected_citation``) where it has no public record, the section as cited
(``affected_provision``) where no public text has it, and the earlier Act and its section that put the words
in (``put_in_by_*``), so the change is also told on that Act's own record. Rows written before have none.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None

COLUMNS = {
    "affected_citation": 300,
    "affected_provision": 80,
    "put_in_by_work": 160,
    "put_in_by_locator": 200,
    "put_in_by_provision": 80,
}
PLACED = {
    "legal_change_placed": "effect = 'inserted' OR scope = 'whole' OR cardinality(locators) > 0{more}",
    "legal_change_inserted": "effect <> 'inserted' OR (cardinality(inserted) > 0 AND (insert_after IS NOT NULL{more}))",
}
BEFORE = ("legal_change_check", "legal_change_check1")  # as 0061 left them unnamed, in its order


def table():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, f"{conn.dialect.identifier_preparer.quote_identifier(ns.schema('corpus'))}.legal_change"


def drop_placed(conn, changes):
    """Take away the two checks on where a change is, whatever they are called."""
    found = conn.execute(
        text(
            "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t) AND contype = 'c'"
            " AND pg_get_constraintdef(oid) LIKE '%cardinality(%'"
        ),
        {"t": changes},
    ).scalars()
    for name in list(found):
        op.execute(f'ALTER TABLE {changes} DROP CONSTRAINT "{name}"')


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, changes = table()
    for name, most in COLUMNS.items():
        op.execute(
            f"ALTER TABLE {changes} ADD COLUMN {name} text CHECK (char_length({name}) BETWEEN 1 AND {most})"
        )
    op.execute(f"ALTER TABLE {changes} ALTER COLUMN affected_work DROP NOT NULL")
    drop_placed(conn, changes)
    for name, rule in PLACED.items():
        rule = rule.format(more=" OR affected_provision IS NOT NULL")
        op.execute(f"ALTER TABLE {changes} ADD CONSTRAINT {name} CHECK ({rule})")
    op.execute(
        f"ALTER TABLE {changes} ADD CONSTRAINT legal_change_named CHECK (affected_work IS NOT NULL"
        " OR (affected_citation IS NOT NULL AND put_in_by_work IS NOT NULL AND cardinality(locators) = 0))"
    )
    op.execute(
        f"ALTER TABLE {changes} ADD CONSTRAINT legal_change_put_in CHECK"
        " ((put_in_by_work IS NULL) = (put_in_by_locator IS NULL))"
    )
    op.execute(f"CREATE INDEX legal_change_put_in_by ON {changes} (put_in_by_work)")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, changes = table()
    used = " OR ".join(f"{name} IS NOT NULL" for name in COLUMNS)
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {changes} WHERE affected_work IS NULL OR {used})")):
        raise RuntimeError("Changes to laws not held, or to words put in by an earlier Act, would be lost.")
    op.execute(f"ALTER TABLE {changes} DROP CONSTRAINT legal_change_named")
    op.execute(f"ALTER TABLE {changes} DROP CONSTRAINT legal_change_put_in")
    drop_placed(conn, changes)
    for name in COLUMNS:
        op.execute(f"ALTER TABLE {changes} DROP COLUMN {name}")
    for name, rule in zip(BEFORE, PLACED.values(), strict=True):
        op.execute(f"ALTER TABLE {changes} ADD CONSTRAINT {name} CHECK ({rule.format(more='')})")
    op.execute(f"ALTER TABLE {changes} ALTER COLUMN affected_work SET NOT NULL")
