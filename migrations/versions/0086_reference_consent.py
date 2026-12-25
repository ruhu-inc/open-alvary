"""A webhook receives a monitor's reviewed references only on that monitor's own consent (M11b-04).

A reference tells an endpoint that one record cites another. Listing references on a monitor sends
them to its inbox and its email; an endpoint the monitor is attached to receives them only when someone
allows it for that monitor and that address. The consent is kept on the attachment with what it was
given for: the address (``webhook_endpoint.url_revision``, which only a change of address raises, and
the address's hash) and the monitor as it then was (``consented_watch_revision``). Each attachment and
each consent has a generation of its own (``consent_generation``), so a delivery queued under one
consent is never sent under a later one. A delivery of a reference names the monitors that contributed
to it, each with what its consent was (``webhook_delivery.contributors``), and they are checked again
before every attempt. Nothing is allowed by this revision: every attachment starts without consent.
"""

from alembic import op
from sqlalchemy import text

from rights.database import PolicyNamespace

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def schema():
    conn = op.get_bind()
    ns = PolicyNamespace(conn.scalar(text("SELECT current_schema()")))
    return conn, ns, conn.dialect.identifier_preparer.quote_identifier(ns.schema("accounts"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    _, _, a = schema()
    op.execute(
        f"ALTER TABLE {a}.webhook_endpoint ADD COLUMN url_revision integer NOT NULL DEFAULT 1"
        " CHECK (url_revision >= 1);"
        f" ALTER TABLE {a}.webhook_endpoint_watch"
        " ADD COLUMN consent_generation bigint GENERATED ALWAYS AS IDENTITY,"
        " ADD COLUMN allow_reference_events boolean NOT NULL DEFAULT false,"
        " ADD COLUMN consented_url_revision integer CHECK (consented_url_revision >= 1),"
        " ADD COLUMN consented_url_hash text CHECK (consented_url_hash ~ '^[0-9a-f]{64}$'),"
        " ADD COLUMN consented_watch_revision integer,"
        " ADD CONSTRAINT webhook_endpoint_watch_consent CHECK (allow_reference_events ="
        " (consented_url_revision IS NOT NULL) AND allow_reference_events = (consented_url_hash IS NOT NULL)"
        " AND allow_reference_events = (consented_watch_revision IS NOT NULL));"
        f" CREATE UNIQUE INDEX webhook_endpoint_watch_generation ON {a}.webhook_endpoint_watch"
        " (consent_generation);"
        f" ALTER TABLE {a}.webhook_delivery ADD COLUMN contributors jsonb"
        " CHECK (jsonb_typeof(contributors) = 'array')"
    )


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    conn, _, a = schema()
    if conn.scalar(
        text(
            f"SELECT EXISTS(SELECT 1 FROM {a}.webhook_endpoint_watch WHERE allow_reference_events)"
            f" OR EXISTS(SELECT 1 FROM {a}.webhook_delivery WHERE contributors IS NOT NULL)"
        )
    ):
        raise RuntimeError(
            "Consents to send references, or deliveries made under them, exist; turn reference events off"
            " (CHANGES_REFERENCE_EVENTS=off) instead of downgrading"
        )
    op.execute(
        f"ALTER TABLE {a}.webhook_delivery DROP COLUMN contributors;"
        f" DROP INDEX {a}.webhook_endpoint_watch_generation;"
        f" ALTER TABLE {a}.webhook_endpoint_watch DROP CONSTRAINT webhook_endpoint_watch_consent,"
        " DROP COLUMN consented_watch_revision, DROP COLUMN consented_url_hash,"
        " DROP COLUMN consented_url_revision, DROP COLUMN allow_reference_events,"
        " DROP COLUMN consent_generation;"
        f" ALTER TABLE {a}.webhook_endpoint DROP COLUMN url_revision"
    )
