"""Keep a confidential denial for an appearance brought across by a merge.

A reviewer withdrawal has its own revision. An operator's hold on the origin
does not, and can recur at different points in the log. Both cut off old routes
by occurrence. The existing unique index still deduplicates review decisions.
Only the two end coordinates of an open gap or filter pause can be updated.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def _schema():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn.dialect.identifier_preparer.quote_identifier(ns.schema("changes"))


def _guard(c, *, original):
    test = (
        "OLD.kind <> 'start'"
        if original
        else ("OLD.kind IN ('filter_off', 'recording_gap') AND NEW.reason IS NOT DISTINCT FROM OLD.reason")
    )
    op.execute(f"""
CREATE OR REPLACE FUNCTION {c}.series_record_kept() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog'
AS $function$
BEGIN
    IF TG_TABLE_NAME = 'series_window' AND TG_OP = 'UPDATE' THEN
        IF {test} AND OLD.to_revision IS NULL AND NEW.to_revision IS NOT NULL
            AND (NEW.window_id, NEW.kind, NEW.from_revision, NEW.from_at)
                = (OLD.window_id, OLD.kind, OLD.from_revision, OLD.from_at) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'append_only' USING ERRCODE = '42501';
END
$function$;
""")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    c = _schema()
    op.execute(
        f"ALTER TABLE {c}.series_denial DROP CONSTRAINT series_denial_check1,"
        " ADD CONSTRAINT series_denial_origin CHECK (occurrence_revision IS NULL OR occurrence_id IS NOT NULL)"
    )
    _guard(c, original=False)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    c = _schema()
    op.execute(f"LOCK TABLE {c}.series_denial IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        text(
            f"SELECT EXISTS(SELECT 1 FROM {c}.series_denial WHERE occurrence_id IS NOT NULL AND occurrence_revision IS NULL)"
        )
    ):
        raise RuntimeError("Keep 0090 while a hold protects an appearance on a merged record.")
    op.execute(
        f"ALTER TABLE {c}.series_denial DROP CONSTRAINT series_denial_origin,"
        " ADD CONSTRAINT series_denial_check1 CHECK ((occurrence_id IS NULL) = (occurrence_revision IS NULL))"
    )
    _guard(c, original=True)
