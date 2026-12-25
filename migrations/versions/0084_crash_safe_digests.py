"""A digest email is claimed, written down and then sent, so a crash neither sends it twice nor loses
its window without a word (M11a, crash-safe digests).

``matcher_checkpoint.completed_through_at``: the start of the last matching pass that reached the end
of the change log. A digest window is claimed only once matching has completed through its end, so a
match still being written when the window closes is never left out of both that digest and the next.

``digest`` gains the claim: who holds it and until when (``claim_token``, ``attempt_lease_until``), how
many times it was taken up (``attempts``), whether the email was written down before any send
(``handoff_state``, ``request_fingerprint``, ``event_ids``), and the sealed links needed to send the same
email again (``request_sealed``, removed when the window closes). A window ends as ``sent``, ``failed``
(proved never handed to the provider), ``suppressed``, ``empty`` or ``uncertain`` (it may have been
handed over and cannot be sent again safely: the inbox is the record).
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None

OUTCOMES = ("claimed", "empty", "sent", "failed", "suppressed", "uncertain")
BEFORE = ("empty", "sent", "failed", "suppressed")


def schema():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, ns, conn.dialect.identifier_preparer.quote_identifier(ns.schema("accounts"))


def _outcomes(conn, ns, a, allowed) -> None:
    [name] = conn.scalars(
        text(
            "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'"
            " AND pg_get_constraintdef(oid) LIKE '%outcome%'"
        ),
        {"t": ns.qualified(conn, "accounts", "digest")},
    ).all()
    listed = ", ".join(f"'{o}'" for o in allowed)
    op.execute(
        f"ALTER TABLE {a}.digest DROP CONSTRAINT {name};"
        f" ALTER TABLE {a}.digest ADD CONSTRAINT {name} CHECK (outcome IN ({listed}))"
    )


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, a = schema()
    op.execute(f"ALTER TABLE {a}.matcher_checkpoint ADD COLUMN completed_through_at timestamptz")
    _outcomes(conn, ns, a, OUTCOMES)
    op.execute(
        f"ALTER TABLE {a}.digest"
        " ADD COLUMN handoff_state text NOT NULL DEFAULT 'unattempted'"
        " CHECK (handoff_state IN ('unattempted', 'prepared')),"
        " ADD COLUMN claimed_at timestamptz, ADD COLUMN attempt_lease_until timestamptz,"
        " ADD COLUMN claim_token uuid, ADD COLUMN attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),"
        " ADD COLUMN event_ids jsonb CHECK (event_ids IS NULL OR jsonb_typeof(event_ids) = 'array'),"
        " ADD COLUMN request_fingerprint text CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),"
        " ADD COLUMN request_sealed text CHECK (char_length(request_sealed) <= 20000),"
        " ADD CONSTRAINT digest_claim CHECK (outcome <> 'claimed' OR (claimed_at IS NOT NULL"
        " AND attempt_lease_until IS NOT NULL AND claim_token IS NOT NULL AND attempts >= 1));"
        f" CREATE INDEX digest_claimed ON {a}.digest (attempt_lease_until) WHERE outcome = 'claimed'"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, ns, a = schema()
    digest = ns.qualified(conn, "accounts", "digest")
    if conn.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {digest} WHERE outcome IN ('claimed', 'uncertain'))")):
        raise RuntimeError(
            "Digest windows are claimed or closed as uncertain; the earlier form cannot say so"
        )
    op.execute(
        f"DROP INDEX {a}.digest_claimed; ALTER TABLE {a}.digest DROP CONSTRAINT digest_claim,"
        " DROP COLUMN request_sealed, DROP COLUMN request_fingerprint, DROP COLUMN event_ids,"
        " DROP COLUMN attempts, DROP COLUMN claim_token, DROP COLUMN attempt_lease_until,"
        " DROP COLUMN claimed_at, DROP COLUMN handoff_state"
    )
    _outcomes(conn, ns, a, BEFORE)
    op.execute(f"ALTER TABLE {a}.matcher_checkpoint DROP COLUMN completed_through_at")
