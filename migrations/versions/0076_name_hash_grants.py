"""Every rights record names the versions it grants (S1 Slice 2 Phase D, AR21): a hash alone grants none.

rights.policy.decide now requires a version's own entry in approved_versions. A record stored before
versions were named granted by its hashes; this names, once, the verified versions of its work whose
hash it grants and whose own verification is complete (verifier and time recorded), as
rights.policy.served_by_hash names them; the record's own eligibility is still decided at every read.
That is what it served, so nothing comes down and nothing new opens. A version added
later with the same words is not named, so it is not served until a publishing run grants it.
approved_versions is never served and is not a field a rights revision is of, so no change is announced.
Downgrade leaves the names: code before this reads them as the same grant.
"""

from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

BACKFILL = """
UPDATE rights r
SET payload = (r.payload::jsonb || jsonb_build_object('approved_versions', named.ids))::json
FROM (
    SELECT r2.source_id, jsonb_agg(v.id ORDER BY v.id COLLATE "C") AS ids
    FROM rights r2
    JOIN versions v ON v.source_id = r2.source_id
    WHERE coalesce(jsonb_array_length(r2.payload::jsonb -> 'approved_versions'), 0) = 0
      AND (r2.payload::jsonb -> 'approved_content_hashes') ? (v.payload::jsonb ->> 'content_hash')
      AND v.payload::jsonb ->> 'verification_status' = 'verified'
      AND coalesce(v.payload::jsonb ->> 'content_verifier', '') <> ''
      AND v.payload::jsonb ->> 'content_verified_at' IS NOT NULL
    GROUP BY r2.source_id
) named
WHERE r.source_id = named.source_id
"""


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(BACKFILL)


def downgrade():
    pass
