"""Account-side recovery in the fenced maintenance transaction. Never contact providers.

An old backup cannot prove that an omitted grant, recipient or credential is current.
Keep access disabled until re-established. The publisher and delivery workers must stay
stopped throughout recovery. Preserve original closure dates for the privacy purge.
"""

from sqlalchemy import text

from accounts.privacy import CLOSED_KEPT, remove_preferences
from accounts.store import Accounts


def overdue(conn, namespace):
    """Use the same inclusive UTC deadline as purge, including provider failures."""
    people = namespace.qualified(conn, "accounts", "person")
    return conn.scalar(
        text(f"""SELECT EXISTS(SELECT FROM {people} WHERE state='closed'
        AND (closed_at IS NULL OR closed_at <= statement_timestamp() - :retention))"""),
        {"retention": CLOSED_KEPT},
    )


def restrict(conn, namespace, events):
    accounts = Accounts(conn.engine, namespace)

    def t(name):
        return accounts._t(conn, name)

    def matching(table):
        return f"encode(sha256(convert_to('{table}/'||id,'UTF8')),'hex')=:subject"

    entries = [e for e in events if e.revision_domain == "account"]
    # Only replay a deletion when proven. A general restriction is not evidence
    # of deletion. Keep all unresolved organisations suspended.
    for event in entries:
        if event.affected[0] == "organisation.deleted":
            organisation = conn.scalar(
                text(
                    f"SELECT id FROM {t('organisation')} WHERE state<>'deleted' AND {matching('organisation')}"
                ),
                {"subject": event.affected[1]},
            )
            if organisation:
                accounts._delete_organisation(conn, organisation, ("system", "restore"))
                conn.execute(
                    text(f"UPDATE {t('organisation')} SET deleted_at=:stamp WHERE id=:id"),
                    {"stamp": event.occurred_at, "id": organisation},
                )
    for event in entries:
        if event.affected[0] == "person.closed":
            closed = conn.scalar(
                text(f"""UPDATE {t("person")}
                SET state='closed',closed_at=:closed,revision=revision+1
                WHERE {matching("person")} AND (closed_at IS NULL OR closed_at>:closed) RETURNING id"""),
                {"closed": event.occurred_at, "subject": event.affected[1]},
            )
            if closed:
                remove_preferences(conn, accounts, closed)
    # No evidence of a closure does not establish continued access. An operator
    # can reverse an ordinary suspension, but only reconciliation may lift a hold.
    holds = namespace.qualified(conn, "policy", "account_recovery_hold")
    for name in ("person", "organisation"):
        conn.execute(
            text(
                f"UPDATE {t(name)} SET state='suspended',revision=revision+1 WHERE state IN ('active','ownerless')"
            )
        )
        conn.execute(
            text(f"""INSERT INTO {holds}(subject)
            SELECT sha256(convert_to('{name}/'||id,'UTF8')) FROM {t(name)}
            WHERE state='suspended' ON CONFLICT DO NOTHING""")
        )
    for name in ("api_key", "admin_key", "client_grant"):
        conn.execute(
            text(
                f"UPDATE {t(name)} SET revoked_at=statement_timestamp(),revoked_reason='operator' WHERE revoked_at IS NULL"
            )
        )
    conn.execute(
        text(f"UPDATE {t('console_session')} SET revoked_at=statement_timestamp() WHERE revoked_at IS NULL")
    )
    conn.execute(text(f"DELETE FROM {t('sign_in_flow')}"))
    conn.execute(
        text(
            f"UPDATE {t('invitation')} SET state='void',ended_at=statement_timestamp() WHERE state='pending'"
        )
    )
    conn.execute(text(f"UPDATE {t('webhook_endpoint')} SET state='disabled' WHERE state<>'disabled'"))
    conn.execute(text(f"DELETE FROM {t('webhook_key')}"))
    conn.execute(
        text(f"""UPDATE {t("webhook_delivery")}
         SET state='abandoned',finished_at=statement_timestamp() WHERE state='pending'""")
    )
    # Every monitor stays paused until its owner resumes it, from then on: one paused after the backup
    # was taken cannot start again by itself, and none matches when its organisation is let back in.
    conn.execute(
        text(
            f"UPDATE {t('watch')} SET state='paused',paused_at=statement_timestamp(),revision=revision+1"
            " WHERE state='active'"
        )
    )
    conn.execute(text(f"UPDATE {t('watch_member')} SET email='off' WHERE email<>'off'"))
    conn.execute(
        text(f"""INSERT INTO {t("notification_pref")}(person_id,email_on)
        SELECT id,false FROM {t("person")} WHERE state<>'closed' ON CONFLICT(person_id)
        DO UPDATE SET email_on=false WHERE notification_pref.email_on""")
    )
    return {"mode": "restricted", "external_effects": "fenced", "previous_credentials": "revoked"}
