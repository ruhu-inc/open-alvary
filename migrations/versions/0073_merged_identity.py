"""Every ID merged into another record, kept for good (AR09; D2 amended by the owner, 19 December 2026).

Under the v1 change feed a merged record is not published again as its own record, even with a fresh
approval: its subscribers were told it was merged and have no event that would undo that. The kept
record's former_ids says which IDs were merged into it, but a confidential withdrawal removes the ID from
there (python -m changes.admin withdraw-confidentially), so it cannot be the only proof. This table keeps
each merged ID with the record it first went into. It is private: only the publishing login reads it
and adds to it, and nothing in it is published. Rows are only added (api.store.Store.save, in the write that names the merge); the database
refuses any change or deletion of one.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def _names():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    quote = conn.dialect.identifier_preparer.quote_identifier
    return conn, ns, quote(ns.schema("corpus"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, corpus = _names()
    op.execute(
        f"""CREATE TABLE {corpus}.merged_identity (
    work_id text PRIMARY KEY CHECK (char_length(work_id) BETWEEN 1 AND 160),
    merged_into text NOT NULL CHECK (char_length(merged_into) BETWEEN 1 AND 160 AND merged_into <> work_id),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp()
)"""
    )
    op.execute(
        f"""CREATE FUNCTION {corpus}.merged_identity_kept() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    RAISE EXCEPTION 'a merged ID is kept for good' USING ERRCODE = 'check_violation';
END
$function$"""
    )
    op.execute(
        f"CREATE TRIGGER merged_identity_kept BEFORE UPDATE OR DELETE ON {corpus}.merged_identity"
        f" FOR EACH ROW EXECUTE FUNCTION {corpus}.merged_identity_kept()"
    )
    op.execute(
        f"CREATE TRIGGER merged_identity_not_truncated BEFORE TRUNCATE ON {corpus}.merged_identity"
        f" FOR EACH STATEMENT EXECUTE FUNCTION {corpus}.merged_identity_kept()"
    )
    # The merges already published: each ID a record's former_ids names.
    op.execute(
        f"""INSERT INTO {corpus}.merged_identity (work_id, merged_into)
SELECT former.work_id, min(sources.id)
FROM sources, jsonb_array_elements_text(coalesce(sources.payload::jsonb->'former_ids', '[]'::jsonb))
     AS former(work_id)
GROUP BY former.work_id
ON CONFLICT (work_id) DO NOTHING"""
    )
    guard = ns.role("guard")
    if conn.scalar(text("SELECT to_regrole(:role)"), {"role": guard}) is not None:
        quoted = conn.dialect.identifier_preparer.quote_identifier(guard)
        op.execute(f"GRANT SELECT ON {corpus}.merged_identity TO {quoted}")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, _, corpus = _names()
    # A merged ID is kept for good. The way back is open only while every one of them can be read again
    # from a record's former_ids, as the way forward reads them (W17): locked first, so none is added
    # between the check and the drop.
    op.execute(f"LOCK TABLE {corpus}.merged_identity, sources IN ACCESS EXCLUSIVE MODE")
    lost = conn.scalar(
        text(
            f"""SELECT count(*) FROM {corpus}.merged_identity m WHERE NOT EXISTS (
SELECT 1 FROM sources s WHERE coalesce(s.payload::jsonb->'former_ids', '[]'::jsonb) ? m.work_id)"""
        )
    )
    if lost:
        raise RuntimeError(
            f"{lost} merged IDs are kept only in corpus.merged_identity and would be lost: restore from a"
            " backup taken before the upgrade instead of downgrading"
        )
    op.execute(f"DROP TABLE {corpus}.merged_identity")
    op.execute(f"DROP FUNCTION {corpus}.merged_identity_kept()")
