"""Each catalogue key column says what its row's payload says (S2 M7 step 5, AR22).

A catalogue row's payload is its one authoritative representation; its id and relation columns
(api.store.RELATIONS) are copies kept for keys, foreign keys and indexes. Store.save writes both from the
payload. A bounded read (Store.load_works, and the recheck under the work locks) finds a work's rows by
those columns, so a writer that changed one without the other would hide a row from it, or show it under
another work. The database now refuses a row whose columns and payload disagree, a payload missing one
of them included (a NULL is not a match).

A merged ID's record (corpus.merged_identity.merged_into) must be a record in the catalogue: the write
that names a merge stores that record first (api.store.Store.save). Catalogue rows are never deleted.

Each constraint is added NOT VALID and then validated, so existing rows are checked with a light lock; a
row that disagrees stops the upgrade and changes nothing.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None

# As api.store.RELATIONS, which this must not import: a migration keeps the shape it was written for.
RELATIONS = {
    "languages": (),
    "jurisdictions": (),
    "authorities": ("jurisdiction_id",),
    "sources": ("jurisdiction_id", "authority_id", "language"),
    "rights": ("source_id",),
    "versions": ("source_id", "language"),
    "structure": ("source_id", "version_id"),
    "citations": ("source_id",),
    "amendments": ("source_id", "target_source_id"),
    "translations": ("source_version_id", "translated_version_id", "language"),
}


def _names():
    conn = op.get_bind()
    quote = conn.dialect.identifier_preparer.quote_identifier
    schema = conn.scalar(text("SELECT current_schema()"))
    return quote(schema), quote(PolicyNamespace(schema).schema("corpus"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    base, corpus = _names()
    for table, keys in RELATIONS.items():
        rule = " AND ".join(f"{key} IS NOT DISTINCT FROM payload ->> '{key}'" for key in ("id", *keys))
        name = f"{table}_keys_match_payload"
        op.execute(f"ALTER TABLE {base}.{table} ADD CONSTRAINT {name} CHECK ({rule}) NOT VALID")
        op.execute(f"ALTER TABLE {base}.{table} VALIDATE CONSTRAINT {name}")
    op.execute(
        f"ALTER TABLE {corpus}.merged_identity ADD CONSTRAINT merged_identity_into_a_record"
        f" FOREIGN KEY (merged_into) REFERENCES {base}.sources (id) NOT VALID"
    )
    op.execute(f"ALTER TABLE {corpus}.merged_identity VALIDATE CONSTRAINT merged_identity_into_a_record")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    base, corpus = _names()
    op.execute(f"ALTER TABLE {corpus}.merged_identity DROP CONSTRAINT merged_identity_into_a_record")
    for table in RELATIONS:
        op.execute(f"ALTER TABLE {base}.{table} DROP CONSTRAINT {table}_keys_match_payload")
