"""M2 transaction capture against the real account writers, disposable databases only.

The business transaction never calls the independent store. Pending rows deny access.
A trusted maintenance connection drains committed rows, in allocator order.
"""

import re

from sqlalchemy import text

from .continuity import Closed, digest

# Event authority, action, opaque key, condition on update and optional insert.
# Session credentials are deliberately excluded. Revoke all sessions for that principal.
WATCH = {
    "person": ("account", "close", "id", "NEW.state <> 'active' OR NEW.email IS DISTINCT FROM OLD.email"),
    "organisation": ("account", "close", "id", "NEW.state='deleted'"),
    "membership": ("account", "remove_role", "id", "OLD.role IS DISTINCT FROM NEW.role"),
    "console_session": ("account", "revoke_key", "person_id", "NEW.revoked_at IS NOT NULL"),
    "api_key": ("account", "revoke_key", "key_id", "NEW.revoked_at IS NOT NULL"),
    "admin_key": ("account", "revoke_key", "key_id", "NEW.revoked_at IS NOT NULL"),
    "client_grant": ("account", "revoke_key", "id", "NEW.revoked_at IS NOT NULL"),
    "notification_pref": ("subscription", "opt_out", "person_id", "NOT NEW.email_on"),
    "watch_member": ("subscription", "opt_out", "person_id || '/' || @.watch_id", "NEW.email='off'"),
    "watch": ("subscription", "suppress", "id", "false"),
    "webhook_endpoint": (
        "subscription",
        "suppress",
        "id",
        "NEW.state IN ('paused','disabled','failing') OR NEW.url IS DISTINCT FROM OLD.url",
    ),
    "webhook_key": ("subscription", "suppress", "endpoint_id || '/' || @.kid", "NEW.retires_at IS NOT NULL"),
}


def scope(accounts, conn):
    if not re.fullmatch(
        "oa_([0-9a-f]{32}|restore_[0-9a-f]{16})_test", conn.scalar(text("SELECT current_database()"))
    ):
        raise Closed("Only an isolated test database is supported")
    return accounts._t(conn, "continuity_outbox"), accounts._t(conn, "continuity_floor")


def install(accounts):
    with accounts.engine.begin() as conn:
        queue, floor = scope(accounts, conn)
        conn.execute(
            text(f"CREATE TABLE {floor}(singleton boolean PRIMARY KEY CHECK(singleton), rev bigint NOT NULL)")
        )
        conn.execute(text(f"INSERT INTO {floor} VALUES (true,0)"))
        conn.execute(
            text(f"""CREATE TABLE {queue}(
           revision bigint PRIMARY KEY, operation uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(),
           authority text NOT NULL, action text NOT NULL, subject text NOT NULL,
           sequence bigint, seal text, closed_at timestamptz, CHECK ((sequence IS NULL)=(seal IS NULL)))""")
        )
        for table, (domain, action, column, guard) in WATCH.items():
            function = accounts._t(conn, "capture_" + table)

            def key(row, column=column):
                return row + "." + column.replace("@", row)

            closed = "COALESCE(NEW.closed_at,OLD.closed_at)" if table == "person" else "NULL"
            insert = table in {"notification_pref", "watch_member"}
            conn.execute(
                text(f"""CREATE FUNCTION {function}() RETURNS trigger
             LANGUAGE plpgsql SET search_path TO pg_catalog AS $$
             DECLARE allocated bigint; ref text;
             BEGIN
               IF TG_OP='DELETE' THEN ref := {key("OLD")};
               ELSIF {guard} THEN ref := {key("NEW")};
               ELSE RETURN NULL; END IF;
               UPDATE {floor} SET rev=rev+1 RETURNING rev INTO allocated;
               INSERT INTO {queue}(revision,authority,action,subject,closed_at)
               VALUES (allocated,'{domain}','{action}',encode(sha256(convert_to('{table}/'||ref,'UTF8')),'hex'),{closed});
               RETURN NULL;
             END $$""")
            )
            conn.execute(
                text(f"""CREATE TRIGGER capture_denial AFTER UPDATE OR DELETE
                 {"OR INSERT" if insert else ""} ON {accounts._t(conn, table)}
                 FOR EACH ROW EXECUTE FUNCTION {function}()""")
            )


def drain(accounts, log, *, after_append=None):
    # Only one dispatcher. This separate lock never blocks the account revision row.
    with accounts.engine.begin() as conn:
        queue, _ = scope(accounts, conn)
        conn.execute(text("SELECT pg_advisory_xact_lock(15112026)"))
        rows = conn.execute(text(f"SELECT * FROM {queue} WHERE seal IS NULL ORDER BY revision")).all()
        for row in rows:
            receipt = log.append(
                str(row.operation),
                "deny",
                domain=row.authority,
                subject=row.subject,
                action=row.action,
                allocated=row.revision,
                closed_at=row.closed_at.isoformat() if row.closed_at else None,
            )
            if after_append:
                after_append()
            conn.execute(
                text(f"UPDATE {queue} SET sequence=:seq, seal=:seal WHERE revision=:rev"),
                {"seq": receipt[1], "seal": receipt[2], "rev": row.revision},
            )
        return len(rows)


def reconcile(accounts, log, witness):
    """Offline restore check. A pending receipt needs reconciliation even at a high watermark."""
    with accounts.engine.begin() as conn:
        queue, floor = scope(accounts, conn)
        local = conn.scalar(text(f"SELECT rev FROM {floor} FOR UPDATE"))
        rows = conn.execute(text(f"SELECT * FROM {queue} ORDER BY revision")).all()
        p = log.snapshot()
        if p.head != witness or local != p.floors.get("account", 0) or len(rows) != local:
            raise Closed("Continuity gap")
        for index, row in enumerate(rows, 1):
            op = str(row.operation)
            expected = digest(
                [
                    op,
                    {
                        "kind": "deny",
                        "domain": row.authority,
                        "subject": row.subject,
                        "action": row.action,
                        "allocated": row.revision,
                        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
                    },
                ]
            )
            if row.revision != index or p.receipts.get(op) != (expected, row.sequence, row.seal):
                raise Closed("Missing denial receipt")
        return p


def fence_restored_clone(accounts, log, witness):
    """Offline reset only. Never infer an active grant or permission to send.

    Reconstitute missing outbox receipts from independently committed allocations.
    New restrictions are themselves journaled. A failed drain leaves pending rows.
    """
    import json

    with log.transaction() as db:
        p = log.read(db)
        recovered = []
        for op, body in db.execute("SELECT op,body FROM decisions ORDER BY seq"):
            entry = json.loads(body)
            if entry["kind"] == "deny" and entry["domain"] in ("account", "subscription"):
                recovered.append((op, entry))
        if p.head != witness or len(recovered) != p.floors.get("account", 0):
            raise Closed("Wrong witness")
    with accounts.engine.begin() as conn:
        queue, floor = scope(accounts, conn)
        if not conn.scalar(text("SELECT current_database()")).startswith("oa_restore_"):
            raise Closed("Restore clone required")
        local = conn.scalar(text(f"SELECT rev FROM {floor} FOR UPDATE"))
        if local > len(recovered):
            raise Closed("Unresolved local denial")
        for i, (op, entry) in enumerate(recovered, 1):
            if entry.get("allocated") != i:
                raise Closed("Unknown authority")
            _, sequence, seal = p.receipts[op]
            if i <= local:
                existing = conn.execute(
                    text(f"SELECT * FROM {queue} WHERE revision=:i"), {"i": i}
                ).one_or_none()
                if (
                    not existing
                    or str(existing.operation) != op
                    or existing.seal != seal
                    or existing.sequence != sequence
                ):
                    raise Closed("Pending or mismatched receipt")
                continue
            conn.execute(
                text(f"INSERT INTO {queue} VALUES (:i,:op,:domain,:action,:subject,:seq,:seal,:closed)"),
                dict(
                    i=i,
                    op=op,
                    domain=entry["domain"],
                    action=entry["action"],
                    subject=entry["subject"],
                    seq=sequence,
                    seal=seal,
                    closed=entry["closed_at"],
                ),
            )
        conn.execute(text(f"UPDATE {floor} SET rev=:n"), {"n": len(recovered)})

        def t(name):
            return accounts._t(conn, name)

        # Apply independently evidenced organisation closures before closing the
        # last owner. The normal deletion path still refuses unsettled billing.
        for _, entry in recovered:
            if entry["action"] == "close":
                organisation = conn.scalar(
                    text(f"""SELECT id FROM {t("organisation")}
                  WHERE state <> 'deleted' AND encode(sha256(convert_to('organisation/'||id,'UTF8')),'hex')=:subject"""),
                    {"subject": entry["subject"]},
                )
                if organisation:
                    accounts._delete_organisation(conn, organisation, ("system", "recovery"))
        for _, entry in recovered:
            if entry["closed_at"]:
                conn.execute(
                    text(f"""UPDATE {t("person")}
                  SET state='closed',closed_at=:original,revision=revision+1
                  WHERE encode(sha256(convert_to('person/'||id,'UTF8')),'hex')=:subject
                  AND (closed_at IS NULL OR closed_at>:original)"""),
                    {"original": entry["closed_at"], "subject": entry["subject"]},
                )
        for name in ("person", "organisation"):
            conn.execute(
                text(f"UPDATE {t(name)} SET state='suspended',revision=revision+1 WHERE state='active'")
            )
        for name in ("api_key", "client_grant", "admin_key"):
            conn.execute(
                text(
                    f"UPDATE {t(name)} SET revoked_at=statement_timestamp(),revoked_reason='operator' WHERE revoked_at IS NULL"
                )
            )
        conn.execute(
            text(
                f"UPDATE {t('console_session')} SET revoked_at=statement_timestamp() WHERE revoked_at IS NULL"
            )
        )
        conn.execute(text(f"UPDATE {t('webhook_endpoint')} SET state='disabled' WHERE state<>'disabled'"))
        conn.execute(text(f"DELETE FROM {t('webhook_key')}"))
        conn.execute(text(f"UPDATE {t('watch_member')} SET email='off' WHERE email<>'off'"))
        conn.execute(
            text(
                f"INSERT INTO {t('notification_pref')}(person_id,email_on) SELECT id,false FROM {t('person')} ON CONFLICT(person_id) DO UPDATE SET email_on=false WHERE notification_pref.email_on"
            )
        )
    drain(accounts, log)
    return reconcile(accounts, log, log.snapshot().head)
