"""Account operations on the accounts schema (MAC-03–05, MAC-13), one transaction each.

Every change checks the caller's role in that transaction, writes an audit entry, and leaves the
invariants the database itself guards (last owner, access periods, append-only logs) to it.
"""

import hashlib
import json
import math
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

from accounts import keys, limits, policies, restrictions, roles
from accounts.ids import new_id, valid
from rights.database import PolicyNamespace

TIERS = Path(__file__).with_name("tiers.json")
TEAM_PLANS = ("small-team", "team")  # sold to several people: the organisation takes the team's name


def listed_plans() -> list[dict]:
    """The plans in accounts/tiers.json that people may see and ask for: published, with a listing
    action. Plans granted only by agreement (pilot, partner, sovereign) are never listed."""
    return [
        t for t in json.loads(TIERS.read_text()) if t.get("published") and t.get("listing", {}).get("action")
    ]


COUNTRY = re.compile(r"^[a-z]{2}$")  # a plan's countries: ISO 3166-1 alpha-2, lower case
# What best describes a person, if they choose to say (migration 0060); shown only as totals.
DESCRIBES = (
    "legal_aid",
    "lawyer",
    "business",
    "government",
    "journalist_civil_society",
    "researcher",
    "student",
    "developer",
    "other",
    "prefer_not_to_say",
)
NOT_SAYING = "prefer_not_to_say"


def about_answers(describes: object, works_in: object) -> tuple[str | None, str | None]:
    """The two optional answers as stored, or AccountError: an empty answer is none."""
    describes, works_in = describes or None, works_in or None
    if describes is not None and describes not in DESCRIBES:
        raise AccountError("invalid_input", 400, "Choose one of the descriptions offered.")
    if (
        works_in is not None
        and works_in != NOT_SAYING
        and not (isinstance(works_in, str) and COUNTRY.match(works_in))
    ):
        raise AccountError("invalid_input", 400, "Choose a country from the list.")
    return describes, works_in


COUNTRY_CHANGE_DAYS = 30
# How long an organisation over its plan's seats keeps every credential working (teams-and-seats §5.3).
SEAT_GRACE_DAYS = 7
# A Stripe subscription that may still charge or be charged: deleting its organisation cancels it first.
LIVE_SUBSCRIPTION = "('active','past_due','unpaid','incomplete','trialing','paused')"


SESSION_DAYS = 30
IDLE_DAYS = 7
ORGANISATIONS_PER_PERSON = 5
PERSONAL_KEYS_PER_MEMBER = 10
# Admin keys (projects plan 6.9): at most this many work at once in an organisation.
ADMIN_KEYS_PER_ORGANISATION = 5
# How the store knows an admin key's caller: "adk_" and the key's ID, given only by admin_caller after the
# key has been checked. Never a person's ID, which starts "acc_".
ADMIN_CALLER = "adk_"
SERVICE_KEYS_PER_ORGANISATION = 20
# Active projects per organisation (archived ones do not count).
PROJECTS_PER_ORGANISATION = 100
# Mail a request can send to someone else, over a rolling day (Accounts._within_mail_limits).
INVITATIONS_PER_ORGANISATION = 30
REQUESTS_PER_ORGANISATION = 3
MAILS_PER_CREATOR = 40
MAILS_PER_ADDRESS = 5
KINDS = ("individual", "company", "academic", "non_profit", "government", "other")


class AccountError(Exception):
    """A refusal the console shows: a stable code, an HTTP status and what to do."""

    def __init__(self, code: str, status: int, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.code, self.status, self.message, self.retry_after = code, status, message, retry_after


@dataclass(frozen=True)
class Context:
    """Where a change came from, for the audit log (truncated, never a full address)."""

    network_prefix: str | None = None
    client_family: str | None = None
    request_id: str | None = None


EMAIL_LOCAL = re.compile(r"[^\s@<>\"(),:;\[\]\\]{1,64}")
EMAIL_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z0-9-]{2,63}")


def canonical_email(value: str) -> str:
    """ACS-02: trim; IDNA and lower-case the domain; keep the local part exactly. One plain address
    only: mail goes to what this returns, and an invitation repeats it to the person it reaches."""
    value = (value or "").strip()
    local, at, domain = value.rpartition("@")
    if not at or not EMAIL_LOCAL.fullmatch(local) or not local.isprintable():
        raise AccountError("invalid_input", 400, "Enter a valid email address.")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise AccountError("invalid_input", 400, "Enter a valid email address.") from error
    if len(domain) > 253 or not EMAIL_DOMAIN.fullmatch(domain):
        raise AccountError("invalid_input", 400, "Enter a valid email address.")
    return f"{local}@{domain}"


def mailbox(email: str) -> str:
    """The mailbox an address reaches, for counting what goes to it: letter case and a +tag make no new
    one, nor do dots or the older domain name at the provider that ignores them."""
    local, _, domain = email.lower().rpartition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        return local.replace(".", "") + "@gmail.com"
    return f"{local}@{domain}"


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _sqlstate(error: DBAPIError) -> tuple[str | None, str]:
    orig = getattr(error, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(orig, "sqlstate", None), (getattr(diag, "message_primary", None) or str(orig))


class Accounts:
    def __init__(self, engine: Engine, namespace: PolicyNamespace, key_pepper: bytes | None = None):
        self.engine = engine
        self.namespace = namespace
        self._pepper = key_pepper

    # ---------- plumbing ----------
    def _t(self, conn: Connection, name: str) -> str:
        return self.namespace.qualified(conn, "accounts", name)

    def _fn(self, conn: Connection, name: str) -> str:
        return self.namespace.qualified(conn, "policy", name)

    def _audit(
        self,
        conn: Connection,
        actor: tuple[str, str],
        action: str,
        *,
        organisation: str | None = None,
        target: tuple[str, str] | None = None,
        summary: dict | None = None,
        context: Context | None = None,
    ) -> None:
        context = context or Context()
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'audit_event')} (id, actor_type, actor_ref, organisation_id,"
                " action, target_type, target_id, summary, network_prefix, client_family, request_id)"
                " VALUES (:id, :actor_type, :actor_ref, :organisation, :action, :target_type, :target_id,"
                " CAST(:summary AS jsonb), :network, :client, :request)"
            ),
            {
                "id": new_id("evt"),
                "actor_type": actor[0],
                "actor_ref": actor[1],
                "organisation": organisation,
                "action": action,
                "target_type": target[0] if target else None,
                "target_id": target[1] if target else None,
                "summary": json.dumps(summary or {}),
                "network": context.network_prefix,
                "client": context.client_family,
                "request": context.request_id,
            },
        )

    def _actor(self, conn: Connection, person_id: str) -> tuple[str, str]:
        if person_id.startswith(ADMIN_CALLER):
            ref = conn.scalar(
                text(f"SELECT actor_id FROM {self._t(conn, 'admin_key')} WHERE key_id = :k"),
                {"k": person_id.removeprefix(ADMIN_CALLER)},
            )
            return ("admin_key", ref)
        ref = conn.scalar(
            text(f"SELECT id FROM {self._t(conn, 'actor')} WHERE person_id = :p"), {"p": person_id}
        )
        return ("person", ref)

    def _membership(self, conn: Connection, person_id: str, organisation_id: str, *, lock=False) -> dict:
        """The caller's place in the organisation: a member's membership, or for an admin key's caller
        ("adk_" and its key ID, from admin_caller) a membership of no one with the admin key's role."""
        if person_id.startswith(ADMIN_CALLER):
            return self._admin_membership(conn, person_id.removeprefix(ADMIN_CALLER), organisation_id, lock)
        row = (
            conn.execute(
                text(
                    f"SELECT m.id, m.role, o.state AS organisation_state FROM {self._t(conn, 'membership')} m"
                    f" JOIN {self._t(conn, 'organisation')} o ON o.id = m.organisation_id"
                    " WHERE m.person_id = :p AND m.organisation_id = :o AND o.state <> 'deleted'"
                    + (" FOR UPDATE OF o" if lock else "")
                ),
                {"p": person_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            # Same answer whether the organisation exists or not.
            raise AccountError("not_found", 404, "No such organisation, or you are not a member.")
        return dict(row)

    def _admin_membership(self, conn: Connection, key_id: str, organisation_id: str, lock: bool) -> dict:
        row = (
            conn.execute(
                text(
                    f"SELECT o.state AS organisation_state FROM {self._t(conn, 'admin_key')} k"
                    f" JOIN {self._t(conn, 'organisation')} o ON o.id = k.organisation_id"
                    " WHERE k.key_id = :k AND k.organisation_id = :o AND o.state <> 'deleted'"
                    " AND k.revoked_at IS NULL AND k.expires_at > statement_timestamp()"
                    + (" FOR UPDATE OF o" if lock else "")
                ),
                {"k": key_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AccountError(
                "not_found", 404, "No such organisation, or this key is not one of its admin keys."
            )
        return {"id": None, "role": roles.ADMIN_KEY, "organisation_state": row["organisation_state"]}

    def _require(self, membership: dict, action: str) -> None:
        if not roles.can(membership["role"], action):
            raise AccountError("role_forbidden", 403, "Your role in this organisation does not allow this.")

    def _within_mail_limits(
        self, conn: Connection, person_id: str, organisation_id: str, address: str, kind: str, allowed: int
    ) -> None:
        """Refuses an invitation or access request that would send too much mail over a rolling day:
        ``allowed`` of this kind from the organisation, MAILS_PER_CREATOR from all the organisations this
        person created, MAILS_PER_ADDRESS to one mailbox from anywhere. The counts come from the rows
        themselves, which revoking, withdrawing or deleting an organisation leaves in place for longer
        than the window, so no new record of an address is kept. The caller holds the organisation's
        row; these locks settle the counts that cross organisations."""
        box = mailbox(address)
        for key in (f"mail-person:{person_id}", f"mail-address:{box}"):
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})
        sent = conn.execute(
            text(
                "SELECT s.kind, s.address, s.organisation_id, o.created_by,"
                " EXTRACT(EPOCH FROM s.at + interval '1 day' - statement_timestamp()) AS frees_in FROM ("
                "SELECT 'invitation' AS kind, email AS address, organisation_id, created_at AS at"
                f" FROM {self._t(conn, 'invitation')}"
                " WHERE created_at > statement_timestamp() - interval '1 day' UNION ALL"
                " SELECT 'request', contact_email, organisation_id, created_at"
                f" FROM {self._t(conn, 'access_request')}"
                " WHERE created_at > statement_timestamp() - interval '1 day'"
                f") s JOIN {self._t(conn, 'organisation')} o ON o.id = s.organisation_id"
            )
        ).all()
        waits = []
        for counted, limit in (
            ([r for r in sent if r.organisation_id == organisation_id and r.kind == kind], allowed),
            ([r for r in sent if r.created_by == person_id], max(MAILS_PER_CREATOR, allowed)),
            ([r for r in sent if mailbox(r.address) == box], MAILS_PER_ADDRESS),
        ):
            if len(counted) >= limit:
                # Room returns once enough of the oldest have left the window.
                waits.append(sorted(float(r.frees_in) for r in counted)[len(counted) - limit])
        if waits:
            wait = max(1, math.ceil(max(waits)))
            hours = math.ceil(wait / 3600)
            raise AccountError(
                "rate_limited",
                429,
                f"Too many emails have gone out for this recently. Try again in about {hours}"
                f" hour{'' if hours == 1 else 's'}, or contact us if you need more.",
                retry_after=wait,
            )

    def access(self, organisation_id: str, conn: Connection | None = None) -> dict:
        if conn is None:
            with self.engine.connect() as conn:
                return self.access(organisation_id, conn)
        access = conn.scalar(text(f"SELECT {self._fn(conn, 'accounts_access')}(:o)"), {"o": organisation_id})
        if access and access.get("tier"):
            access["tier"]["name"] = conn.scalar(
                text(f"SELECT name FROM {self._t(conn, 'tier')} WHERE id = :t"), {"t": access["tier"]["id"]}
            )
            allowance = access["tier"]["allowance"]
            if access.get("starter") and allowance.get("jurisdictions") is not None:
                # Starter holds no grant, so its one country is the organisation's own choice, or the
                # plan's default until an owner chooses: the same scope policy.check_credential gives
                # the runtime. ``chosen`` says which, for the console.
                country = conn.scalar(
                    text(f"SELECT starter_country FROM {self._t(conn, 'organisation')} WHERE id = :o"),
                    {"o": organisation_id},
                )
                access["chosen"] = country is not None
                country = country or allowance.get("default_jurisdiction")
                access["scope"] = {"jurisdictions": [country] if country else []}
        return access

    def keyed(self, organisation_id: str, conn: Connection) -> bool:
        """Whether the organisation could call the API with a key now, as check_credential tests an
        organisation: not suspended or deleted, with access whose tier includes REST or MCP (every
        organisation has Starter unless its access was revoked). Its monitors' inbox, digests and webhook
        deliveries are told of withdrawals what a keyed caller is (changes.feed.Withdrawals; owner
        decision, 2026-10-22)."""
        state = conn.scalar(
            text(f"SELECT state FROM {self._t(conn, 'organisation')} WHERE id = :o"), {"o": organisation_id}
        )
        if state is None or state in ("suspended", "deleted"):
            return False
        access = self.access(organisation_id, conn) or {}
        includes = (access.get("tier") or {}).get("includes") or []
        return access.get("state") == "active" and bool({"rest", "mcp"} & set(includes))

    # ---------- the runtime's view ----------
    def _permitted(self, conn):
        return bool(conn.scalar(text(f"SELECT {self._fn(conn, 'accounts_permitted')}()")))

    def _require_instance(self, conn):
        if not self._permitted(conn):
            raise AccountError("temporarily_unavailable", 503, "Account access is paused during recovery.")

    def check_credential(self, request: dict) -> dict:
        """The narrow database check (check_credential): organisation, credential, tier and scope."""
        with self.engine.begin() as conn:
            if not self._permitted(conn):
                return {"ok": False, "code": "temporarily_unavailable"}
            return conn.scalar(
                text(f"SELECT {self._fn(conn, 'check_credential')}(CAST(:r AS jsonb))"),
                {"r": json.dumps(request)},
            )

    def record_usage(self, entry: dict) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(f"SELECT {self._fn(conn, 'record_usage')}(CAST(:e AS jsonb))"), {"e": json.dumps(entry)}
            )

    def credential(self, organisation_id: str, credential: str) -> dict | None:
        """The credential the gate has just checked, as REST v1's GET /key describes it: an API key's ID,
        kind, name, creation, expiry and whether a rotation replaced it, or a connected app's grant. Only
        that credential, read within its own organisation; never a secret or a hash."""
        with self.engine.connect() as conn:
            if credential.startswith("key_"):
                keys_table = self._t(conn, "api_key")
                row = conn.execute(
                    text(
                        f"SELECT 'key_' || k.key_id AS id, k.kind, k.name, k.created_at, k.expires_at,"
                        f" EXISTS (SELECT 1 FROM {keys_table} n WHERE n.organisation_id = k.organisation_id"
                        f" AND n.rotated_from = k.key_id) AS replaced, k.project_id, p.name AS project_name,"
                        " k.classes, k.networks::text[] AS networks"
                        f" FROM {keys_table} k JOIN {self._t(conn, 'project')} p ON p.id = k.project_id"
                        " AND p.organisation_id = k.organisation_id"
                        " WHERE k.key_id = :k AND k.organisation_id = :o"
                    ),
                    {"k": credential.removeprefix("key_"), "o": organisation_id},
                )
            else:
                row = conn.execute(
                    text(
                        "SELECT g.id, 'app' AS kind, g.client_name AS name, g.created_at,"
                        " NULL::timestamptz AS expires_at, false AS replaced, g.project_id, p.name AS project_name,"
                        " NULL::text[] AS classes, NULL::text[] AS networks"
                        f" FROM {self._t(conn, 'client_grant')} g JOIN {self._t(conn, 'project')} p"
                        " ON p.id = g.project_id AND p.organisation_id = g.organisation_id"
                        " WHERE g.id = :g AND g.organisation_id = :o"
                    ),
                    {"g": credential, "o": organisation_id},
                )
            found = row.mappings().first()
            return dict(found) if found else None

    # ---------- who to tell ----------
    def notice_recipients(self, organisation_id: str, request_id: str | None = None) -> dict:
        """The organisation's name and who hears about its access: the request's contact, else its owners."""
        with self.engine.connect() as conn:
            name = conn.scalar(
                text(f"SELECT name FROM {self._t(conn, 'organisation')} WHERE id = :o"),
                {"o": organisation_id},
            )
            contact = (
                conn.scalar(
                    text(
                        f"SELECT contact_email FROM {self._t(conn, 'access_request')} WHERE id = :r AND organisation_id = :o"
                    ),
                    {"r": request_id, "o": organisation_id},
                )
                if request_id
                else None
            )
            owners = conn.scalars(
                text(
                    f"SELECT p.email FROM {self._t(conn, 'membership')} m JOIN {self._t(conn, 'person')} p"
                    " ON p.id = m.person_id WHERE m.organisation_id = :o AND m.role = 'owner' AND p.state = 'active'"
                ),
                {"o": organisation_id},
            ).all()
        return {"organisation": name, "to": [contact] if contact else sorted(set(owners))}

    def invitation_notice(self, invitation_id: str) -> dict:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        f"SELECT i.email, i.role, o.name AS organisation, coalesce(a.display_name, 'A member') AS inviter"
                        f" FROM {self._t(conn, 'invitation')} i JOIN {self._t(conn, 'organisation')} o"
                        f" ON o.id = i.organisation_id JOIN {self._t(conn, 'membership')} m ON m.id = i.invited_by"
                        f" LEFT JOIN {self._t(conn, 'actor')} a ON a.person_id = m.person_id WHERE i.id = :i"
                    ),
                    {"i": invitation_id},
                )
                .mappings()
                .one()
            )
            return dict(row)

    # ---------- people and sign-in ----------
    def sign_in(
        self, *, issuer: str, subject: str, method: str, email: str, label: str, context=None
    ) -> dict:
        """The person for a provider identity, created at its first sign-in. Never matched by email
        (MAC-08): an email already used by another account is refused, not linked."""
        email = canonical_email(email)
        with self.engine.begin() as conn:
            self._require_instance(conn)
            person = (
                conn.execute(
                    text(
                        f"SELECT p.id, p.state, i.id AS identity FROM {self._t(conn, 'identity')} i"
                        f" JOIN {self._t(conn, 'person')} p ON p.id = i.person_id"
                        " WHERE i.issuer = :issuer AND i.subject = :subject"
                    ),
                    {"issuer": issuer, "subject": subject},
                )
                .mappings()
                .first()
            )
            if person is not None:
                if person["state"] != "active":
                    raise AccountError("account_inactive", 403, "This account is suspended or closed.")
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'identity')} SET last_used_at = statement_timestamp() WHERE id = :i"
                    ),
                    {"i": person["identity"]},
                )
                self._audit(
                    conn,
                    self._actor(conn, person["id"]),
                    "session.signed_in",
                    context=context,
                    summary={"method": method},
                )
                return {"id": person["id"], "created": False}
            taken = conn.scalar(
                text(
                    f"SELECT EXISTS(SELECT 1 FROM {self._t(conn, 'person')} WHERE email = :e AND state <> 'closed')"
                ),
                {"e": email},
            )
            if taken:
                raise AccountError(
                    "email_in_use",
                    409,
                    "An account already uses this email. Sign in the way you did before, then add this"
                    " sign-in method under Security.",
                )
            person_id, actor_id = new_id("acc"), new_id("act")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'person')} (id, email, email_verified_at)"
                    " VALUES (:id, :email, statement_timestamp())"
                ),
                {"id": person_id, "email": email},
            )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'actor')} (id, person_id, display_name) VALUES (:a, :p, :n)"
                ),
                {"a": actor_id, "p": person_id, "n": email},
            )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'identity')} (id, person_id, method, issuer, subject, label,"
                    " last_used_at) VALUES (:id, :p, :m, :issuer, :subject, :label, statement_timestamp())"
                ),
                {
                    "id": new_id("idn"),
                    "p": person_id,
                    "m": method,
                    "issuer": issuer,
                    "subject": subject,
                    "label": label[:320],
                },
            )
            self._audit(
                conn, ("person", actor_id), "account.created", context=context, summary={"method": method}
            )
            return {"id": person_id, "created": True}

    def link_identity(self, person_id: str, *, issuer, subject, method, label, context=None) -> bool:
        """Adds a sign-in method to this person; whether it was new to them."""
        with self.engine.begin() as conn:
            owner = conn.scalar(
                text(f"SELECT person_id FROM {self._t(conn, 'identity')} WHERE issuer = :i AND subject = :s"),
                {"i": issuer, "s": subject},
            )
            if owner == person_id:
                return False
            if owner is not None:
                raise AccountError("identity_in_use", 409, "That sign-in already belongs to another account.")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'identity')} (id, person_id, method, issuer, subject, label)"
                    " VALUES (:id, :p, :m, :i, :s, :l)"
                ),
                {
                    "id": new_id("idn"),
                    "p": person_id,
                    "m": method,
                    "i": issuer,
                    "s": subject,
                    "l": label[:320],
                },
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "identity.linked",
                context=context,
                summary={"method": method},
            )
            return True

    def person_for_identity(self, issuer: str, subject: str) -> str | None:
        with self.engine.connect() as conn:
            return conn.scalar(
                text(f"SELECT person_id FROM {self._t(conn, 'identity')} WHERE issuer = :i AND subject = :s"),
                {"i": issuer, "s": subject},
            )

    def linked_before(self, person_id: str, issuer: str, subject: str, moment: datetime) -> bool:
        """Whether this identity was already this person's sign-in method at that moment."""
        with self.engine.connect() as conn:
            return conn.scalar(
                text(
                    f"SELECT EXISTS(SELECT 1 FROM {self._t(conn, 'identity')} WHERE issuer = :i AND subject = :s"
                    " AND person_id = :p AND linked_at < :moment)"
                ),
                {"i": issuer, "s": subject, "p": person_id, "moment": moment},
            )

    def identities(self, person_id: str) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT id, method, label, linked_at, last_used_at FROM {self._t(conn, 'identity')}"
                    " WHERE person_id = :p ORDER BY linked_at"
                ),
                {"p": person_id},
            )
            return [dict(r) for r in rows.mappings()]

    def unlink_identity(self, person_id: str, identity_id: str, context=None) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(f"SELECT id FROM {self._t(conn, 'person')} WHERE id = :p FOR UPDATE"), {"p": person_id}
            )
            count = conn.scalar(
                text(f"SELECT count(*) FROM {self._t(conn, 'identity')} WHERE person_id = :p"),
                {"p": person_id},
            )
            if count <= 1:
                raise AccountError("last_identity", 409, "Keep at least one way to sign in.")
            method = conn.scalar(
                text(
                    f"DELETE FROM {self._t(conn, 'identity')} WHERE id = :i AND person_id = :p RETURNING method"
                ),
                {"i": identity_id, "p": person_id},
            )
            if method is None:
                raise AccountError("not_found", 404, "No such sign-in method.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "identity.unlinked",
                context=context,
                summary={"method": method},
            )

    def person(self, person_id: str) -> dict:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        f"SELECT id, revision, email, display_name, describes, works_in, state, second_factor,"
                        f" created_at FROM {self._t(conn, 'person')} WHERE id = :p"
                    ),
                    {"p": person_id},
                )
                .mappings()
                .one()
            )
            accepted = conn.execute(
                text(
                    f"SELECT document, version FROM {self._t(conn, 'policy_acceptance')} WHERE person_id = :p"
                ),
                {"p": person_id},
            ).all()
        accepted = {(d, v) for d, v in accepted}
        person = dict(row)
        person["policies_pending"] = [d for d, v in policies.current().items() if (d, v) not in accepted]
        return person

    def accept_policies(self, person_id: str, versions: dict, context=None) -> None:
        if versions != policies.current():
            raise AccountError(
                "policy_changed", 409, "The terms changed while you were reading. Review them again."
            )
        with self.engine.begin() as conn:
            for document, version in versions.items():
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'policy_acceptance')} (person_id, document, version)"
                        " VALUES (:p, :d, :v) ON CONFLICT DO NOTHING"
                    ),
                    {"p": person_id, "d": document, "v": version},
                )
            self._audit(
                conn, self._actor(conn, person_id), "policy.accepted", context=context, summary=versions
            )

    def update_profile(self, person_id: str, display_name: str, context=None) -> None:
        name = " ".join((display_name or "").split())
        if not 1 <= len(name) <= 100:
            raise AccountError("invalid_input", 400, "Enter a name of 1 to 100 characters.")
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'person')} SET display_name = :n, revision = revision + 1,"
                    " updated_at = statement_timestamp() WHERE id = :p"
                ),
                {"n": name, "p": person_id},
            )
            conn.execute(
                text(f"UPDATE {self._t(conn, 'actor')} SET display_name = :n WHERE person_id = :p"),
                {"n": name, "p": person_id},
            )

    def set_about(self, person_id: str, describes: str | None, works_in: str | None) -> None:
        """What best describes the person and the country they mainly work in: both optional, and an empty
        answer clears one. Kept on the person only, counted only as totals (accounts.traffic)."""
        describes, works_in = about_answers(describes, works_in)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'person')} SET describes = :d, works_in = :w, revision = revision + 1,"
                    " updated_at = statement_timestamp() WHERE id = :p"
                ),
                {"d": describes, "w": works_in, "p": person_id},
            )

    def welcome(self, person_id: str, display_name: str, organisation_name: str, context=None) -> str:
        return self.first_organisation(person_id, display_name, organisation_name, context)[0]

    def first_organisation(
        self, person_id: str, display_name: str, organisation_name: str, context=None
    ) -> tuple[str, bool]:
        """First sign-in: name the person and make their own organisation (once, never recreated).
        Gives the organisation and whether this call made it."""
        if self.person(person_id)["policies_pending"]:
            raise AccountError(
                "policy_required", 409, "Accept the terms of service and privacy notice first."
            )
        self.update_profile(person_id, display_name, context)
        with self.engine.begin() as conn:
            existing = conn.scalar(
                text(f"SELECT id FROM {self._t(conn, 'organisation')} WHERE personal_of = :p"),
                {"p": person_id},
            )
            if existing:
                return existing, False
            made = self._create_organisation(
                conn, person_id, organisation_name, "individual", None, True, context
            )
            return made, True

    def _create_organisation(self, conn, person_id, name, kind, country, personal, context) -> str:
        name = " ".join((name or "").split())
        if not 1 <= len(name) <= 120:
            raise AccountError("invalid_input", 400, "Enter an organisation name of 1 to 120 characters.")
        if kind not in KINDS or (country is not None and not (len(country) == 2 and country.isalpha())):
            raise AccountError(
                "invalid_input", 400, "Choose an organisation type and country from the lists."
            )
        conn.execute(
            text(f"SELECT id FROM {self._t(conn, 'person')} WHERE id = :p FOR UPDATE"), {"p": person_id}
        )
        made = conn.scalar(
            text(
                f"SELECT count(*) FROM {self._t(conn, 'organisation')} WHERE created_by = :p AND state <> 'deleted'"
            ),
            {"p": person_id},
        )
        if made >= ORGANISATIONS_PER_PERSON:
            raise AccountError("limit_reached", 409, "You can create up to 5 organisations. Ask us for more.")
        organisation_id = new_id("org")
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'organisation')} (id, name, kind, country, personal_of, created_by)"
                " VALUES (:id, :name, :kind, :country, :personal, :p)"
            ),
            {
                "id": organisation_id,
                "name": name,
                "kind": kind,
                "country": country and country.upper(),
                "personal": person_id if personal else None,
                "p": person_id,
            },
        )
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'membership')} (id, organisation_id, person_id, role)"
                " VALUES (:id, :o, :p, 'owner')"
            ),
            {"id": new_id("mem"), "o": organisation_id, "p": person_id},
        )
        self._audit(
            conn,
            self._actor(conn, person_id),
            "organisation.created",
            organisation=organisation_id,
            target=("organisation", organisation_id),
            context=context,
        )
        return organisation_id

    def create_organisation(self, person_id, name, kind="other", country=None, context=None) -> str:
        with self.engine.begin() as conn:
            return self._create_organisation(conn, person_id, name, kind, country, False, context)

    # ---------- console sessions and sign-in flows ----------
    def create_session(
        self,
        person_id: str,
        *,
        second_factor: bool,
        client_family=None,
        network_prefix=None,
        authenticated_at: datetime | None = None,
    ) -> tuple[str, str]:
        """``authenticated_at``: when the person really signed in, if that was before now."""
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        signed_in = "LEAST(CAST(:at AS timestamptz), statement_timestamp())"
        with self.engine.begin() as conn:
            self._require_instance(conn)
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'console_session')} (token_hash, person_id, csrf, expires_at,"
                    " authenticated_at, second_factor_at, client_family, network_prefix) VALUES (:h, :p, :c,"
                    f" statement_timestamp() + interval '{SESSION_DAYS} days', {signed_in},"
                    f" CASE WHEN :mfa THEN {signed_in} END, :client, :network)"
                ),
                {
                    "h": token_hash(token),
                    "p": person_id,
                    "c": csrf,
                    "at": authenticated_at,
                    "mfa": second_factor,
                    "client": client_family,
                    "network": network_prefix,
                },
            )
        return token, csrf

    def resume(self, token: str) -> dict | None:
        """The live session for a cookie, or None; idle sessions end after 7 days."""
        if not token or len(token) > 100:
            return None
        with self.engine.begin() as conn:
            if not self._permitted(conn):
                return None
            row = (
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'console_session')} s SET last_seen_at = statement_timestamp()"
                        f" FROM {self._t(conn, 'person')} p WHERE s.token_hash = :h AND p.id = s.person_id"
                        " AND s.revoked_at IS NULL AND s.expires_at > statement_timestamp()"
                        f" AND s.last_seen_at > statement_timestamp() - interval '{IDLE_DAYS} days'"
                        " AND p.state = 'active'"
                        " RETURNING s.person_id, s.csrf, s.authenticated_at, s.second_factor_at,"
                        " statement_timestamp() AS now"
                    ),
                    {"h": token_hash(token)},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def refresh_session(self, token: str, *, second_factor: bool) -> None:
        """A fresh sign-in in the same session (MAC-08): the 10-minute window starts again."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'console_session')} SET authenticated_at = statement_timestamp(),"
                    " second_factor_at = CASE WHEN :mfa THEN statement_timestamp() ELSE second_factor_at END"
                    " WHERE token_hash = :h AND revoked_at IS NULL"
                ),
                {"h": token_hash(token), "mfa": second_factor},
            )

    def end_session(self, token: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'console_session')} SET revoked_at = statement_timestamp()"
                    " WHERE token_hash = :h AND revoked_at IS NULL"
                ),
                {"h": token_hash(token or "")},
            )

    def sign_in_failed(
        self, code: str, purpose: str, person_id: str | None = None, method: str | None = None, context=None
    ) -> None:
        """MAC-13.7: a sign-in that failed after a real start (a live, single-use flow), so stray
        requests cannot fill the log. The email tried is never recorded; the person is, when the
        identity was already theirs."""
        with self.engine.begin() as conn:
            ref = person_id and conn.scalar(
                text(f"SELECT id FROM {self._t(conn, 'actor')} WHERE person_id = :p"), {"p": person_id}
            )
            self._audit(
                conn,
                ("system", "sign-in"),
                "session.sign_in_failed",
                target=("actor", ref) if ref else None,
                summary={"code": code[:40], "purpose": purpose, **({"method": method} if method else {})},
                context=context,
            )

    def end_all_sessions(self, person_id: str, context=None) -> None:
        """Every console session of the person, and every app they connected in any organisation: the
        credential check refuses a revoked grant at its next request, whatever tokens the app still holds.
        Keys are not sessions and stay."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'console_session')} SET revoked_at = statement_timestamp()"
                    " WHERE person_id = :p AND revoked_at IS NULL"
                ),
                {"p": person_id},
            )
            disconnected = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'client_grant')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = 'person' WHERE person_id = :p AND revoked_at IS NULL"
                ),
                {"p": person_id},
            ).rowcount
            self._audit(
                conn,
                self._actor(conn, person_id),
                "session.ended_everywhere",
                summary={"apps_disconnected": disconnected},
                context=context,
            )

    def sessions(self, person_id: str) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT created_at, last_seen_at, client_family, network_prefix, encode(token_hash, 'hex')"
                    f" AS ref FROM {self._t(conn, 'console_session')} WHERE person_id = :p AND revoked_at IS NULL"
                    " AND expires_at > statement_timestamp() ORDER BY last_seen_at DESC LIMIT 20"
                ),
                {"p": person_id},
            )
            return [dict(r) | {"ref": r["ref"][:12]} for r in rows.mappings()]

    def begin_flow(self, purpose: str, return_to: str, session: str | None = None) -> dict:
        state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        with self.engine.begin() as conn:
            conn.execute(
                text(f"DELETE FROM {self._t(conn, 'sign_in_flow')} WHERE expires_at < statement_timestamp()")
            )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'sign_in_flow')} (state_hash, browser_hash, nonce, verifier,"
                    " purpose, session_hash, return_to) VALUES (:s, :b, :n, :v, :purpose, :session, :r)"
                ),
                {
                    "s": token_hash(state),
                    "b": token_hash(browser),
                    "n": nonce,
                    "v": verifier,
                    "purpose": purpose,
                    "session": token_hash(session) if session else None,
                    "r": return_to,
                },
            )
        return {"state": state, "browser": browser, "nonce": nonce, "verifier": verifier}

    def take_flow(self, state: str, browser: str) -> dict | None:
        """The flow this browser started, once, within 10 minutes."""
        with self.engine.begin() as conn:
            if not self._permitted(conn):
                return None
            row = (
                conn.execute(
                    text(
                        f"DELETE FROM {self._t(conn, 'sign_in_flow')} WHERE state_hash = :s"
                        " RETURNING browser_hash, nonce, verifier, purpose, session_hash, return_to, created_at,"
                        " expires_at > statement_timestamp() AS live"
                    ),
                    {"s": token_hash(state or "")},
                )
                .mappings()
                .first()
            )
        if (
            row is None
            or not row["live"]
            or not secrets.compare_digest(bytes(row["browser_hash"]), token_hash(browser or ""))
        ):
            return None
        return dict(row)

    # ---------- organisations ----------
    def organisations(self, person_id: str) -> list[dict]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        f"SELECT o.id, o.name, o.kind, o.country, o.website, o.state, o.personal_of IS NOT NULL AS"
                        f" personal, m.role, m.id AS membership FROM {self._t(conn, 'membership')} m"
                        f" JOIN {self._t(conn, 'organisation')} o ON o.id = m.organisation_id"
                        " WHERE m.person_id = :p AND o.state <> 'deleted' ORDER BY o.personal_of IS NULL, o.name"
                    ),
                    {"p": person_id},
                )
                .mappings()
                .all()
            )
            return [
                dict(r) | {"access": self.access(r["id"], conn), "seats": self._seats_shown(conn, r["id"])}
                for r in rows
            ]

    def _seats_shown(self, conn: Connection, organisation_id: str) -> dict:
        """What every member is shown of the seats: enough to say why a credential may be refused."""
        seats = self._seat_usage(conn, organisation_id)
        return {k: seats[k] for k in ("active", "limit", "over_limit", "grace_until")}

    def organisation(self, person_id: str, organisation_id: str) -> dict:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            row = (
                conn.execute(
                    text(
                        f"SELECT id, revision, name, kind, country, website, state, personal_of IS NOT NULL AS"
                        f" personal, created_at, updated_at FROM {self._t(conn, 'organisation')} WHERE id = :o"
                    ),
                    {"o": organisation_id},
                )
                .mappings()
                .one()
            )
            result = dict(row) | {
                "role": membership["role"],
                "access": self.access(organisation_id, conn),
                "seats": self._seats_shown(conn, organisation_id),
            }
            if roles.can(membership["role"], "audit.read"):
                result["counts"] = dict(
                    conn.execute(
                        text(
                            f"SELECT (SELECT count(*) FROM {self._t(conn, 'membership')} WHERE organisation_id = :o)"
                            f" AS members, (SELECT count(*) FROM {self._t(conn, 'invitation')}"
                            " WHERE organisation_id = :o AND state = 'pending') AS pending_invitations"
                        ),
                        {"o": organisation_id},
                    )
                    .mappings()
                    .one()
                )
            return result

    def update_organisation(
        self, person_id, organisation_id, revision: int, changes: dict, context=None
    ) -> None:
        allowed = {"name", "kind", "country", "website"}
        if not changes or set(changes) - allowed:
            raise AccountError("invalid_input", 400, "Only name, type, country and website can change.")
        if "name" in changes:
            changes["name"] = " ".join((changes["name"] or "").split())
            if not 1 <= len(changes["name"]) <= 120:
                raise AccountError("invalid_input", 400, "Enter an organisation name of 1 to 120 characters.")
        if "kind" in changes and changes["kind"] not in KINDS:
            raise AccountError("invalid_input", 400, "Choose an organisation type from the list.")
        if changes.get("country") and not (len(changes["country"]) == 2 and changes["country"].isalpha()):
            raise AccountError("invalid_input", 400, "Choose a country from the list.")
        if changes.get("website") and not str(changes["website"]).startswith("https://"):
            raise AccountError("invalid_input", 400, "The website must start with https://.")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "organisation.update")
            sets = ", ".join(f"{k} = :{k}" for k in changes)
            # Naming a personal organisation that is on a team plan makes it a team's (teams-and-seats §3, Path B).
            if (
                "name" in changes
                and (self.access(organisation_id, conn).get("tier") or {}).get("id") in TEAM_PLANS
            ):
                sets += ", personal_of = NULL"
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'organisation')} SET {sets}, revision = revision + 1,"
                    " updated_at = statement_timestamp() WHERE id = :o AND revision = :rev"
                ),
                {
                    **{k: (v.upper() if k == "country" and v else v or None) for k, v in changes.items()},
                    "o": organisation_id,
                    "rev": revision,
                },
            ).rowcount
            if not done:
                raise AccountError(
                    "revision_conflict", 409, "Someone else changed this. Reload and try again."
                )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "organisation.updated",
                organisation=organisation_id,
                target=("organisation", organisation_id),
                summary={"fields": sorted(changes)},
                context=context,
            )

    # ---------- access ----------
    def access_details(self, person_id: str, organisation_id: str) -> dict:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            owner = membership["role"] == "owner"
            history = (
                conn.execute(
                    text(
                        f"SELECT e.id, e.tier_id, t.name AS tier_name, e.source, e.scope, e.starts_at, e.ends_at,"
                        f" e.state, e.reason FROM {self._t(conn, 'entitlement')} e JOIN {self._t(conn, 'tier')} t"
                        " ON t.id = e.tier_id WHERE e.organisation_id = :o ORDER BY e.starts_at DESC LIMIT 20"
                    ),
                    {"o": organisation_id},
                )
                .mappings()
                .all()
            )
            requests = (
                conn.execute(
                    text(
                        f"SELECT id, revision, purpose, expected_volume, scope_requested, reduced, tier_requested, contact_name,"
                        f" contact_email, state, decision, renewable_after, created_at, updated_at"
                        f" FROM {self._t(conn, 'access_request')} WHERE organisation_id = :o"
                        " ORDER BY created_at DESC LIMIT 10"
                    ),
                    {"o": organisation_id},
                )
                .mappings()
                .all()
            )
            current = self.current_entitlement(conn, organisation_id)
            return {
                "current": self.access(organisation_id, conn),
                "source": current["source"] if current else None,
                "country_change_after": self._country_change_after(conn, organisation_id),
                "free_country_change": self._free_country_change(conn, organisation_id),
                "history": [dict(h) | ({} if owner else {"reason": None}) for h in history],
                "requests": [dict(r) for r in requests] if owner else [],
            }

    def request_access(self, person_id: str, organisation_id: str, request: dict, context=None) -> str:
        purpose = (request.get("purpose") or "").strip()
        volume = (request.get("expected_volume") or "").strip()
        scope = request.get("scope") or {"all": True}
        if not 1 <= len(purpose) <= 2000 or not 1 <= len(volume) <= 1000:
            raise AccountError(
                "invalid_input", 400, "Describe your use (up to 2,000 characters) and expected volume."
            )
        if scope != {"all": True} and not (
            isinstance(scope.get("jurisdictions"), list)
            and 1 <= len(scope["jurisdictions"]) <= 100
            and set(scope) == {"jurisdictions"}
            and all(isinstance(j, str) and j.isalnum() and len(j) <= 16 for j in scope["jurisdictions"])
        ):
            raise AccountError("invalid_input", 400, "Choose all jurisdictions or a list of them.")
        contact_name = " ".join((request.get("contact_name") or "").split())
        contact_email = canonical_email(request.get("contact_email") or "")
        if not 1 <= len(contact_name) <= 100:
            raise AccountError("invalid_input", 400, "Enter a contact name.")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "access.request")
            blocked = conn.scalar(
                text(
                    f"SELECT max(renewable_after) FROM {self._t(conn, 'access_request')} WHERE organisation_id = :o"
                    " AND state = 'declined' AND renewable_after > statement_timestamp()"
                ),
                {"o": organisation_id},
            )
            if blocked and not request.get("new_information"):
                raise AccountError(
                    "renewal_too_soon",
                    409,
                    f"You can ask again after {blocked:%-d %B %Y}, or sooner if you have new information.",
                )
            plan = request.get("tier")
            if plan is not None and not (
                isinstance(plan, str)
                and conn.scalar(
                    text(f"SELECT published FROM {self._t(conn, 'tier')} WHERE id = :t AND id <> 'starter'"),
                    {"t": plan},
                )
            ):
                raise AccountError("invalid_input", 400, "Choose one of the published plans.")
            if plan is not None:
                scope = self._plan_scope(conn, plan, scope)
            self._within_mail_limits(
                conn, person_id, organisation_id, contact_email, "request", REQUESTS_PER_ORGANISATION
            )
            request_id = new_id("wrq")
            try:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'access_request')} (id, organisation_id, purpose,"
                        " expected_volume, scope_requested, reduced, contact_name, contact_email, created_by,"
                        " tier_requested) VALUES (:id, :o, :purpose, :volume, CAST(:scope AS jsonb), :reduced,"
                        " :name, :email, :by, :plan)"
                    ),
                    {
                        "plan": plan,
                        "id": request_id,
                        "o": organisation_id,
                        "purpose": purpose,
                        "volume": volume,
                        "scope": json.dumps(scope),
                        "reduced": bool(request.get("reduced")),
                        "name": contact_name,
                        "email": contact_email,
                        "by": membership["id"],
                    },
                )
            except DBAPIError as error:
                if _sqlstate(error)[0] == "23505":
                    raise AccountError(
                        "request_open", 409, "This organisation already has a request open."
                    ) from None
                raise
            self._audit(
                conn,
                self._actor(conn, person_id),
                "access.requested",
                organisation=organisation_id,
                target=("access_request", request_id),
                summary={"reduced": bool(request.get("reduced")), "plan": plan},
                context=context,
            )
            return request_id

    def withdraw_request(self, person_id, organisation_id, request_id, context=None) -> None:
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "access.request")
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'access_request')} SET state = 'withdrawn', revision = revision + 1,"
                    " updated_at = statement_timestamp() WHERE id = :r AND organisation_id = :o"
                    " AND state IN ('submitted','needs_information')"
                ),
                {"r": request_id, "o": organisation_id},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No open request to withdraw.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "access.withdrawn",
                organisation=organisation_id,
                target=("access_request", request_id),
                context=context,
            )

    def end_access(self, person_id, organisation_id, context=None) -> None:
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "access.end")
            current = self.access(organisation_id, conn)
            if current["state"] != "active" or not current.get("entitlement"):
                raise AccountError(
                    "entitlement_inactive", 409, "There is no granted access to end; starter access stays."
                )
            if self.current_entitlement(conn, organisation_id)["source"] == "payment":
                # Paid access ends in Stripe, so that billing and access never part (stripe-billing §6.4).
                raise AccountError(
                    "managed_by_billing",
                    409,
                    "This plan is paid by subscription. Cancel it under Manage billing; you keep the plan"
                    " until the end of the period you paid for.",
                )
            self._change_entitlement(
                conn,
                current["entitlement"],
                "ended",
                self._actor(conn, person_id),
                "Ended by an owner",
                context,
            )
            self._sync_seat_grace(conn, organisation_id)

    def current_entitlement(self, conn: Connection, organisation_id: str) -> dict | None:
        """The grant behind the organisation's access now (None on Starter), as accounts_access picks it."""
        row = (
            conn.execute(
                text(
                    f"SELECT id, tier_id, source, scope, reference, seats, ends_at FROM {self._t(conn, 'entitlement')}"
                    " WHERE organisation_id = :o AND state IN ('scheduled','active')"
                    " AND starts_at <= statement_timestamp()"
                    " AND (ends_at IS NULL OR ends_at > statement_timestamp())"
                    " ORDER BY starts_at DESC LIMIT 1"
                ),
                {"o": organisation_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _change_entitlement(self, conn, entitlement_id, to_state, actor, reason, context) -> None:
        old = (
            conn.execute(
                text(
                    f"SELECT organisation_id, state FROM {self._t(conn, 'entitlement')} WHERE id = :e FOR UPDATE"
                ),
                {"e": entitlement_id},
            )
            .mappings()
            .one()
        )
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'entitlement')} SET state = :s, ends_at = CASE WHEN ends_at IS NULL"
                " OR ends_at > statement_timestamp() THEN statement_timestamp() ELSE ends_at END,"
                " revision = revision + 1, updated_at = statement_timestamp() WHERE id = :e"
            ),
            {"s": to_state, "e": entitlement_id},
        )
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'entitlement_event')} (entitlement_id, actor_type, actor_ref,"
                " from_state, to_state, reason) VALUES (:e, :t, :r, :f, :to, :reason)"
            ),
            {
                "e": entitlement_id,
                "t": actor[0],
                "r": actor[1],
                "f": old["state"],
                "to": to_state,
                "reason": reason,
            },
        )
        self._audit(
            conn,
            actor,
            "entitlement." + to_state,
            organisation=old["organisation_id"],
            target=("entitlement", entitlement_id),
            summary={"reason": reason},
            context=context,
        )

    # ---------- operator (MAC-11) ----------
    def grant_access(
        self,
        operator: str,
        organisation_id: str,
        *,
        tier: str,
        scope: dict,
        source: str,
        ends_at: datetime | None,
        reason: str,
        reference: str | None = None,
        request_id: str | None = None,
        seats: int | None = None,
        context=None,
    ) -> str:
        """Grant (or change) an organisation's access from now; the current access ends in the same
        transaction, so the periods never overlap and nothing is reset (MAC-04). ``seats`` overrides the
        plan's members for a contract (Enterprise, partners): teams-and-seats §5.1."""
        if source not in ("waiver", "manual") or not reason.strip():
            raise AccountError("invalid_input", 400, "A waiver or manual grant needs a reason.")
        if seats is not None and (
            isinstance(seats, bool) or not isinstance(seats, int) or not 1 <= seats <= 100000
        ):
            raise AccountError("invalid_input", 400, "Seats must be a whole number from 1 to 100,000.")
        actor = ("operator", operator)
        with self.engine.begin() as conn:
            found = conn.scalar(
                text(
                    f"SELECT id FROM {self._t(conn, 'organisation')} WHERE id = :o"
                    " AND state IN ('active','ownerless') FOR UPDATE"
                ),
                {"o": organisation_id},
            )
            if found is None:
                raise AccountError("not_found", 404, "No active organisation with that ID.")
            scope = self._plan_scope(conn, tier, scope, request=False)
            current = self.access(organisation_id, conn)
            if current["state"] == "active" and current.get("entitlement"):  # starter has nothing to end
                self._change_entitlement(
                    conn, current["entitlement"], "ended", actor, "Replaced by a new grant", context
                )
            entitlement_id = self._start_entitlement(
                conn, organisation_id, tier, source, scope, ends_at, reference, reason, actor, seats
            )
            if request_id:
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'access_request')} SET state = 'granted', revision = revision + 1,"
                        " decision = CAST(:d AS jsonb), updated_at = statement_timestamp()"
                        " WHERE id = :r AND organisation_id = :o AND state IN ('submitted','needs_information')"
                    ),
                    {
                        "r": request_id,
                        "o": organisation_id,
                        "d": json.dumps(
                            {
                                "tier": tier,
                                "scope": scope,
                                "ends_at": ends_at and ends_at.isoformat(),
                                "reason": reason,
                            }
                        ),
                    },
                )
            self._audit(
                conn,
                actor,
                "entitlement.granted",
                organisation=organisation_id,
                target=("entitlement", entitlement_id),
                summary={"tier": tier, "scope": scope, "source": source}
                | ({"seats": seats} if seats is not None else {}),
                context=context,
            )
            self._sync_seat_grace(conn, organisation_id)
            return entitlement_id

    def _start_entitlement(
        self, conn, organisation_id, tier, source, scope, ends_at, reference, reason, actor, seats=None
    ):
        entitlement_id = new_id("ent")
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'entitlement')} (id, organisation_id, tier_id, source, scope,"
                " starts_at, ends_at, state, reference, reason, seats) VALUES (:id, :o, :tier, :source,"
                " CAST(:scope AS jsonb), statement_timestamp(), :ends, 'active', :ref, :reason, :seats)"
            ),
            {
                "id": entitlement_id,
                "o": organisation_id,
                "tier": tier,
                "source": source,
                "scope": json.dumps(scope),
                "ends": ends_at,
                "ref": reference,
                "reason": reason,
                "seats": seats,
            },
        )
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'entitlement_event')} (entitlement_id, actor_type, actor_ref,"
                " to_state, reason) VALUES (:e, :t, :r, 'active', :reason)"
            ),
            {"e": entitlement_id, "t": actor[0], "r": actor[1], "reason": reason},
        )
        chosen = scope.get("jurisdictions") if isinstance(scope, dict) else None
        if chosen:
            # When this plan ends, Starter continues in one of its countries: the one Starter had if the
            # plan keeps it, else the plan's first.
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'organisation')} SET starter_country = :first WHERE id = :o"
                    " AND (starter_country IS NULL OR starter_country <> ALL(:chosen))"
                ),
                {"o": organisation_id, "first": sorted(chosen)[0], "chosen": list(chosen)},
            )
        return entitlement_id

    def _plan_scope(self, conn, tier: str, scope: dict, request: bool = True) -> dict:
        """The scope a plan allows. A plan with a number of countries (Starter, Pro, Small team, Team) covers 1 to that
        many, chosen by the organisation; each country includes everything under it, and the
        continent's and regional bodies' law is within every plan (api.reach). A plan without a number
        covers every country: a request for it asks for all; an operator may still grant it narrower."""
        row = (
            conn.execute(
                text(
                    f"SELECT name, (allowance->>'jurisdictions')::int AS countries FROM {self._t(conn, 'tier')}"
                    " WHERE id = :t"
                ),
                {"t": tier},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AccountError("invalid_input", 400, "No such plan.")
        if row["countries"] is None:
            return {"all": True} if request else scope
        chosen = (
            scope.get("jurisdictions")
            if isinstance(scope, dict) and set(scope) == {"jurisdictions"}
            else None
        )
        if not (
            isinstance(chosen, list)
            and 1 <= len(chosen) <= row["countries"]
            and all(isinstance(c, str) and COUNTRY.match(c) for c in chosen)
            and len(set(chosen)) == len(chosen)
        ):
            raise AccountError(
                "invalid_input",
                400,
                f"{row['name']} covers 1 jurisdiction: choose one."
                if row["countries"] == 1
                else f"{row['name']} covers up to {row['countries']} jurisdictions: choose 1 to {row['countries']}.",
            )
        return {"jurisdictions": sorted(chosen)}

    def _country_change_after(self, conn, organisation_id: str) -> datetime | None:
        """When an owner may next change the plan's countries; None when they may now. Only changes since
        the latest switch of paid plan count (billing.plan_changed): the first change after a switch is
        free, and starts a new 30 days (stripe-billing §6.6)."""
        audit = self._t(conn, "audit_event")
        return conn.scalar(
            text(
                f"SELECT max(at) + make_interval(days => {COUNTRY_CHANGE_DAYS}) FROM {audit}"
                " WHERE organisation_id = :o AND action = 'access.countries_changed'"
                f" AND at > coalesce((SELECT max(at) FROM {audit} WHERE organisation_id = :o"
                " AND action = 'billing.plan_changed'), '-infinity')"
                f" HAVING max(at) + make_interval(days => {COUNTRY_CHANGE_DAYS}) > statement_timestamp()"
            ),
            {"o": organisation_id},
        )

    def _free_country_change(self, conn, organisation_id: str) -> bool:
        """Whether the plan switched since the countries last changed: that change is free (§6.6)."""
        audit = self._t(conn, "audit_event")
        return bool(
            conn.scalar(
                text(
                    f"SELECT max(at) FILTER (WHERE action = 'billing.plan_changed') > coalesce(max(at) FILTER"
                    f" (WHERE action = 'access.countries_changed'), '-infinity') FROM {audit}"
                    " WHERE organisation_id = :o AND action IN ('billing.plan_changed', 'access.countries_changed')"
                ),
                {"o": organisation_id},
            )
        )

    def change_countries(self, person_id: str, organisation_id: str, countries: list, context=None) -> None:
        """An owner chooses or swaps the plan's countries, at most once every 30 days. Starter begins on
        the plan's default (allowance.default_jurisdiction), so its first change is free like any plan's;
        with no default, the first choice is free too. On a paid plan the current access
        ends and the same plan continues with the new countries, so the history shows both; Starter holds
        no grant, so its one country is the organisation's own (starter_country)."""
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "access.request")
            current = self.access(organisation_id, conn)
            if current["state"] != "active":
                raise AccountError("entitlement_inactive", 409, "Your organisation has no active plan.")
            if current["tier"]["allowance"].get("jurisdictions") is None:
                raise AccountError("invalid_input", 400, "Your plan covers every jurisdiction.")
            scope = self._plan_scope(conn, current["tier"]["id"], {"jurisdictions": countries})
            before = current["scope"].get("jurisdictions") or []
            if scope["jurisdictions"] == sorted(before):
                raise AccountError("invalid_input", 400, "Those are your jurisdictions already.")
            after = self._country_change_after(conn, organisation_id) if before else None
            if after is not None:
                raise AccountError(
                    "change_too_soon",
                    409,
                    f"You can change jurisdictions once a month: next from {after:%-d %B %Y}.",
                )
            actor = self._actor(conn, person_id)
            if current.get("entitlement"):
                old = (
                    conn.execute(
                        text(
                            f"SELECT tier_id, source, ends_at, reference, seats FROM {self._t(conn, 'entitlement')}"
                            " WHERE id = :e"
                        ),
                        {"e": current["entitlement"]},
                    )
                    .mappings()
                    .one()
                )
                self._change_entitlement(
                    conn, current["entitlement"], "ended", actor, "Jurisdictions changed", context
                )
                target = self._start_entitlement(
                    conn,
                    organisation_id,
                    old["tier_id"],
                    old["source"],
                    scope,
                    old["ends_at"],
                    old["reference"],
                    "Jurisdictions changed by an owner",
                    actor,
                    old["seats"],
                )
            else:
                conn.execute(
                    text(f"UPDATE {self._t(conn, 'organisation')} SET starter_country = :c WHERE id = :o"),
                    {"o": organisation_id, "c": scope["jurisdictions"][0]},
                )
                target = None
            self._audit(
                conn,
                actor,
                # The first choice on Starter is not a change: the 30 days count from the first change.
                "access.countries_changed" if before else "access.country_chosen",
                organisation=organisation_id,
                target=("entitlement", target) if target else ("organisation", organisation_id),
                summary={"from": before or None, "to": scope["jurisdictions"]},
                context=context,
            )

    def decide_request(self, operator, organisation_id, request_id, decision: str, reason: str, context=None):
        """Decline a request (with a reason; renewable after 30 days) or ask for more information."""
        if decision not in ("declined", "needs_information") or not reason.strip():
            raise AccountError("invalid_input", 400, "Decline or ask for information, with a reason.")
        with self.engine.begin() as conn:
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'access_request')} SET state = :s, revision = revision + 1,"
                    " decision = CAST(:d AS jsonb), updated_at = statement_timestamp(),"
                    " renewable_after = CASE WHEN :s = 'declined' THEN statement_timestamp() + interval '30 days'"
                    " END WHERE id = :r AND organisation_id = :o AND state IN ('submitted','needs_information')"
                ),
                {"s": decision, "d": json.dumps({"reason": reason}), "r": request_id, "o": organisation_id},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No open request with that ID.")
            self._audit(
                conn,
                ("operator", operator),
                "access." + decision,
                organisation=organisation_id,
                target=("access_request", request_id),
                context=context,
            )

    def revoke_access(self, operator, organisation_id, reason, context=None) -> None:
        """Stop an organisation's machine access. Starter access has no grant to revoke, so a revoked
        marker is recorded: the database's access check then gives it nothing until a new grant."""
        with self.engine.begin() as conn:
            current = self.access(organisation_id, conn)
            if current["state"] != "active":
                raise AccountError("entitlement_inactive", 409, "There is no active access to revoke.")
            if current.get("entitlement"):
                self._change_entitlement(
                    conn, current["entitlement"], "revoked", ("operator", operator), reason, context
                )
                self._sync_seat_grace(conn, organisation_id)
                return
            marker = new_id("ent")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'entitlement')} (id, organisation_id, tier_id, source, scope,"
                    " starts_at, ends_at, state, reason) VALUES (:id, :o, 'starter', 'manual', '{\"all\": true}',"
                    " statement_timestamp(), statement_timestamp() + interval '1 microsecond', 'revoked', :reason)"
                ),
                {"id": marker, "o": organisation_id, "reason": reason},
            )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'entitlement_event')} (entitlement_id, actor_type, actor_ref,"
                    " to_state, reason) VALUES (:e, 'operator', :r, 'revoked', :reason)"
                ),
                {"e": marker, "r": operator, "reason": reason},
            )
            self._audit(
                conn,
                ("operator", operator),
                "entitlement.revoked",
                organisation=organisation_id,
                target=("entitlement", marker),
                summary={"reason": reason, "starter": True},
                context=context,
            )
            self._sync_seat_grace(conn, organisation_id)

    def open_requests(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT r.id, r.organisation_id, o.name AS organisation, o.kind, o.country, r.purpose,"
                    f" r.expected_volume, r.scope_requested, r.reduced, r.tier_requested, r.contact_name, r.contact_email, r.state,"
                    f" r.created_at FROM {self._t(conn, 'access_request')} r JOIN {self._t(conn, 'organisation')} o"
                    " ON o.id = r.organisation_id WHERE r.state IN ('submitted','needs_information')"
                    " ORDER BY r.created_at"
                )
            )
            return [dict(r) for r in rows.mappings()]

    def set_tiers(self, tiers: list[dict]) -> None:
        """Bring the tier catalogue in line with accounts/tiers.json (seed); tiers are never deleted."""
        with self.engine.begin() as conn:
            for tier in tiers:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'tier')} (id, name, description, includes, allowance, published)"
                        " VALUES (:id, :name, :description, :includes, CAST(:allowance AS jsonb), :published)"
                        " ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description,"
                        " includes = EXCLUDED.includes, allowance = EXCLUDED.allowance,"
                        f" published = EXCLUDED.published, revision = {self._t(conn, 'tier')}.revision + 1"
                        f" WHERE ({self._t(conn, 'tier')}.name, {self._t(conn, 'tier')}.description,"
                        f" {self._t(conn, 'tier')}.includes, {self._t(conn, 'tier')}.allowance,"
                        f" {self._t(conn, 'tier')}.published) IS DISTINCT FROM (EXCLUDED.name,"
                        " EXCLUDED.description, EXCLUDED.includes, EXCLUDED.allowance, EXCLUDED.published)"
                    ),
                    {
                        **{k: tier[k] for k in ("id", "name", "description", "published")},
                        "allowance": json.dumps(tier["allowance"]),
                        "includes": list(tier["includes"]),
                    },
                )

    def tiers(self, published_only=True) -> list[dict]:
        """The plans, in the order people compare them, with how each is shown (accounts/tiers.json)."""
        listings = {t["id"]: t.get("listing", {}) for t in json.loads(TIERS.read_text())}
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT id, name, description, includes, allowance FROM {self._t(conn, 'tier')}"
                    + (" WHERE published" if published_only else "")
                )
            )
            tiers = [dict(r) | {"listing": listings.get(r["id"], {})} for r in rows.mappings()]
        return sorted(tiers, key=lambda t: (t["listing"].get("order", 99), t["id"]))

    # ---------- API keys ----------
    def create_key(
        self,
        person_id: str,
        organisation_id: str,
        *,
        kind: str,
        name: str,
        days: int = keys.DEFAULT_DAYS,
        project_id: str | None = None,
        classes: list[str] | None = None,
        networks: list[str] | str | None = None,
        context=None,
    ) -> dict:
        """A new key, its secret returned once. Needs active access and a role that may hold it. It
        belongs to ``project_id``, an active project of the organisation, or else to its default. It may be
        restricted to ``classes`` (rest, mcp) and client ``networks``; neither is widened later."""
        try:
            classes, networks = restrictions.key_classes(classes), restrictions.key_networks(networks)
        except ValueError as error:
            raise AccountError("invalid_input", 400, str(error)) from None
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            return self._create_key(
                conn,
                person_id,
                organisation_id,
                membership,
                kind,
                name,
                days,
                context,
                project_id=project_id,
                classes=classes,
                networks=networks,
            )

    def _active_project(self, conn, organisation_id: str, project_id: str) -> None:
        """Refuse a project that is not this organisation's, or is archived; it stays as it is until the
        caller's transaction ends."""
        state = conn.scalar(
            text(
                f"SELECT state FROM {self._t(conn, 'project')} WHERE id = :p AND organisation_id = :o FOR SHARE"
            ),
            {"p": project_id, "o": organisation_id},
        )
        if state is None:
            raise AccountError("not_found", 404, "No such project in this organisation.")
        if state != "active":
            raise AccountError(
                "project_archived", 409, "This project is archived: its keys can't be made or rotated."
            )

    def _create_key(
        self,
        conn,
        person_id,
        organisation_id,
        membership,
        kind,
        name,
        days,
        context,
        *,
        replacing=False,
        project_id=None,
        classes=None,
        networks=None,
    ) -> dict:
        """``replacing``: a rotation's new key, which takes the old key's place and so is never refused
        by the cap (owner, 2026-10-21). ``project_id``: None puts it in the organisation's default
        project (the database's trigger)."""
        name = " ".join(name.split()) if isinstance(name, str) else ""
        if kind not in ("personal", "service") or not 1 <= len(name) <= 80:
            raise AccountError("invalid_input", 400, "Give the key a name of 1 to 80 characters.")
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= keys.MAX_DAYS:
            raise AccountError("invalid_input", 400, "Keys last between 1 and 365 days.")
        # The project's role decides (projects plan, phase 5): a project the member has no role in is not
        # found, and an archived one is refused.
        if kind == "personal" and membership["id"] is None:
            raise AccountError("role_forbidden", 403, "An admin key makes only service keys.")
        project_id = self._resolve_project(conn, organisation_id, project_id)
        self._active_project(conn, organisation_id, project_id)
        self._project_require(
            conn,
            membership,
            organisation_id,
            project_id,
            "key.personal" if kind == "personal" else "key.service",
        )
        if self.access(organisation_id, conn)["state"] != "active":
            raise AccountError(
                "entitlement_inactive", 409, "Keys can be created only while the organisation has access."
            )
        limit = PERSONAL_KEYS_PER_MEMBER if kind == "personal" else SERVICE_KEYS_PER_ORGANISATION
        # A key that has been rotated and still works its overlap is outside the cap: its replacement
        # holds the place.
        if not replacing and limit <= conn.scalar(
            text(
                f"SELECT count(*) FROM {self._t(conn, 'api_key')} k WHERE k.organisation_id = :o AND k.kind = :k"
                " AND k.revoked_at IS NULL AND k.expires_at > statement_timestamp()"
                + (" AND k.holder_membership = :m" if kind == "personal" else "")
                + f" AND NOT EXISTS (SELECT 1 FROM {self._t(conn, 'api_key')} n"
                " WHERE n.organisation_id = k.organisation_id AND n.rotated_from = k.key_id)"
            ),
            {"o": organisation_id, "k": kind, "m": membership["id"]},
        ):
            raise AccountError("limit_reached", 409, f"You can have up to {limit} active keys of this kind.")
        new = keys.generate()
        actor = self._actor(conn, person_id)
        row = (
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'api_key')} (key_id, kind, organisation_id, holder_membership,"
                    " holder_person, created_by, name, secret_hash, last_four, expires_at, project_id, classes,"
                    " networks) VALUES (:id, :kind, :o, :m, :p, :by, :name, :hash, :four,"
                    " statement_timestamp() + make_interval(days => :days), :project, CAST(:classes AS text[]),"
                    " CAST(:networks AS cidr[]))"
                    " RETURNING created_at, expires_at, project_id"
                ),
                {
                    "id": new.key_id,
                    "kind": kind,
                    "o": organisation_id,
                    "m": membership["id"] if kind == "personal" else None,
                    "p": person_id if kind == "personal" else None,
                    "by": actor[1],
                    "name": name,
                    "hash": keys.secret_hash(new.secret, self._pepper),
                    "four": new.last_four,
                    "days": days,
                    "project": project_id,
                    "classes": classes,
                    "networks": networks,
                },
            )
            .mappings()
            .one()
        )
        self._audit(
            conn,
            actor,
            "key.created",
            organisation=organisation_id,
            target=("key", new.public_id),
            summary={"kind": kind, "days": days, "project": row["project_id"]}
            | ({"classes": classes} if classes else {})
            | ({"networks": len(networks)} if networks else {}),
            context=context,
        )
        return {"id": new.public_id, "kind": kind, "name": name, "secret": new.secret, **dict(row)}

    # ---------- admin keys (projects plan 6.9, phase 8) ----------
    def create_admin_key(
        self, person_id: str, organisation_id: str, name: str, days: int = keys.ADMIN_MAX_DAYS, context=None
    ) -> dict:
        """A new admin key, its secret returned once. Owners only; at most 5 at once; 1 to 90 days. It has
        its own actor, so what it does is told apart from what people do."""
        name = " ".join((name or "").split()) if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80:
            raise AccountError("invalid_input", 400, "Give the admin key a name of 1 to 80 characters.")
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= keys.ADMIN_MAX_DAYS:
            raise AccountError("invalid_input", 400, "Admin keys last between 1 and 90 days.")
        if person_id.startswith(ADMIN_CALLER):
            raise AccountError("role_forbidden", 403, "An admin key can't make admin keys.")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            if not roles.can(membership["role"], "admin_key.create"):
                raise AccountError("role_forbidden", 403, "Only owners make admin keys.")
            working = conn.scalar(
                text(
                    f"SELECT count(*) FROM {self._t(conn, 'admin_key')} WHERE organisation_id = :o"
                    " AND revoked_at IS NULL AND expires_at > statement_timestamp()"
                ),
                {"o": organisation_id},
            )
            if working >= ADMIN_KEYS_PER_ORGANISATION:
                raise AccountError(
                    "limit_reached",
                    409,
                    f"An organisation can have up to {ADMIN_KEYS_PER_ORGANISATION} admin keys. Revoke one first.",
                )
            new = keys.generate_admin()
            owner = self._actor(conn, person_id)
            actor_id = new_id("act")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'actor')} (id, person_id, display_name) VALUES (:id, NULL, :n)"
                ),
                {"id": actor_id, "n": f"Admin key: {name}"},
            )
            row = (
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'admin_key')} (key_id, organisation_id, actor_id, name,"
                        " secret_hash, last_four, created_by, expires_at) VALUES (:id, :o, :actor, :name, :hash,"
                        " :four, :by, statement_timestamp() + make_interval(days => :days))"
                        " RETURNING created_at, expires_at"
                    ),
                    {
                        "id": new.key_id,
                        "o": organisation_id,
                        "actor": actor_id,
                        "name": name,
                        "hash": keys.secret_hash(new.secret, self._pepper),
                        "four": new.last_four,
                        "by": owner[1],
                        "days": days,
                    },
                )
                .mappings()
                .one()
            )
            public_id = ADMIN_CALLER + new.key_id
            self._audit(
                conn,
                owner,
                "admin_key.created",
                organisation=organisation_id,
                target=("admin_key", public_id),
                summary={"days": days},
                context=context,
            )
            return {"id": public_id, "name": name, "secret": new.secret, **dict(row)}

    def list_admin_keys(self, person_id: str, organisation_id: str) -> list[dict]:
        """Owners and admins see the organisation's admin keys, never their secrets."""
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            if not roles.can(membership["role"], "admin_key.read"):
                raise AccountError("role_forbidden", 403, "Owners and admins see admin keys.")
            rows = conn.execute(
                text(
                    f"SELECT :prefix || k.key_id AS id, k.name, k.last_four, k.created_at, k.expires_at,"
                    " k.last_used_at, k.revoked_at, k.revoked_reason, a.display_name AS created_by,"
                    " CASE WHEN k.revoked_at IS NOT NULL THEN 'revoked' WHEN k.expires_at <= statement_timestamp()"
                    f" THEN 'expired' ELSE 'active' END AS state FROM {self._t(conn, 'admin_key')} k"
                    f" LEFT JOIN {self._t(conn, 'actor')} a ON a.id = k.created_by"
                    " WHERE k.organisation_id = :o AND k.deleted_at IS NULL ORDER BY k.created_at DESC LIMIT 100"
                ),
                {"o": organisation_id, "prefix": ADMIN_CALLER},
            )
            return [dict(r) for r in rows.mappings()]

    def revoke_admin_key(self, person_id: str, organisation_id: str, public_id: str, context=None) -> None:
        """Owners and admins; it stops at its next request. Revoking only removes access (MAC-03)."""
        key_id = public_id.removeprefix(ADMIN_CALLER)
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            if not roles.can(membership["role"], "admin_key.revoke"):
                raise AccountError("role_forbidden", 403, "Owners and admins revoke admin keys.")
            actor = self._actor(conn, person_id)
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'admin_key')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = 'owner', revoked_by = :by"
                    " WHERE key_id = :k AND organisation_id = :o AND revoked_at IS NULL"
                ),
                {"k": key_id, "o": organisation_id, "by": actor[1]},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No such working admin key.")
            self._audit(
                conn,
                actor,
                "admin_key.revoked",
                organisation=organisation_id,
                target=("admin_key", ADMIN_CALLER + key_id),
                context=context,
            )

    def delete_admin_key(self, person_id: str, organisation_id: str, public_id: str, context=None) -> None:
        """Owners and admins (owner, 2026-12-14): a working key is revoked first, then the key leaves the list.
        Its row stays, revoked, for the audit log under its name."""
        key_id = public_id.removeprefix(ADMIN_CALLER)
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            if not roles.can(membership["role"], "admin_key.revoke"):
                raise AccountError("role_forbidden", 403, "Owners and admins delete admin keys.")
            actor = self._actor(conn, person_id)
            working = conn.execute(
                text(
                    f"SELECT revoked_at IS NULL FROM {self._t(conn, 'admin_key')}"
                    " WHERE key_id = :k AND organisation_id = :o AND deleted_at IS NULL FOR UPDATE"
                ),
                {"k": key_id, "o": organisation_id},
            ).scalar()
            if working is None:
                raise AccountError("not_found", 404, "No such admin key.")
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'admin_key')} SET deleted_at = statement_timestamp(),"
                    " revoked_at = coalesce(revoked_at, statement_timestamp()),"
                    " revoked_reason = coalesce(revoked_reason, 'owner'), revoked_by = coalesce(revoked_by, :by)"
                    " WHERE key_id = :k AND organisation_id = :o"
                ),
                {"k": key_id, "o": organisation_id, "by": actor[1]},
            )
            target = ("admin_key", ADMIN_CALLER + key_id)
            if working:
                self._audit(
                    conn,
                    actor,
                    "admin_key.revoked",
                    organisation=organisation_id,
                    target=target,
                    context=context,
                )
            self._audit(
                conn, actor, "admin_key.deleted", organisation=organisation_id, target=target, context=context
            )

    def admin_caller(self, presented: str) -> dict:
        """Checks an admin key (policy.check_admin_key; the service never reads its hash). Returns
        {"caller": the store's ID for it, "organisation_id", "name", "expires_at"}; refuses one that is
        malformed, unknown, wrong, revoked or expired (invalid_credentials, 401), or whose organisation is
        suspended or deleted (organisation_inactive, 403)."""
        key_id = keys.parse_admin(presented)
        if key_id is None:
            raise AccountError("invalid_credentials", 401, "This admin key is not valid.")
        with self.engine.begin() as conn:
            self._require_instance(conn)
            answer = conn.scalar(
                text(f"SELECT {self._fn(conn, 'check_admin_key')}(CAST(:r AS jsonb))"),
                {
                    "r": json.dumps(
                        {"key_id": key_id, "secret_hash": keys.secret_hash(presented, self._pepper).hex()}
                    )
                },
            )
        if not answer.get("ok"):
            if answer.get("code") == "organisation_inactive":
                raise AccountError("organisation_inactive", 403, "This organisation is suspended or deleted.")
            raise AccountError("invalid_credentials", 401, "This admin key is not valid.")
        return {
            "caller": ADMIN_CALLER + answer["key_id"],
            "organisation_id": answer["organisation_id"],
            "name": answer["name"],
            "expires_at": answer["expires_at"],
        }

    def list_keys(self, person_id: str, organisation_id: str, project_id: str | None = None) -> list[dict]:
        """``project_id``: only that project's keys; None, those of every project this member has a role in.
        Everyone in a project sees its keys (never their secrets)."""
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            mine = self._project_roles(conn, membership, organisation_id)
            if project_id is not None and project_id not in mine:
                raise AccountError("not_found", 404, "No such project in this organisation.")
            visible = [project_id] if project_id else list(mine)
            rows = conn.execute(
                text(
                    f"SELECT 'key_' || k.key_id AS id, k.kind, k.name, k.last_four, k.project_id, k.classes,"
                    " k.networks::text[] AS networks, k.created_at, k.expires_at,"
                    " k.last_used_at, k.revoked_at, k.revoked_reason, a.display_name AS created_by,"
                    " coalesce(k.holder_membership = :m, false) AS mine,"
                    f" EXISTS (SELECT 1 FROM {self._t(conn, 'api_key')} n WHERE n.organisation_id = k.organisation_id"
                    " AND n.rotated_from = k.key_id) AS replaced,"
                    " CASE WHEN k.revoked_at IS NOT NULL THEN 'revoked' WHEN k.expires_at <= statement_timestamp()"
                    f" THEN 'expired' ELSE 'active' END AS state FROM {self._t(conn, 'api_key')} k"
                    f" LEFT JOIN {self._t(conn, 'actor')} a ON a.id = k.created_by WHERE k.organisation_id = :o"
                    " AND k.project_id = ANY(:visible) AND k.deleted_at IS NULL ORDER BY k.created_at DESC LIMIT 200"
                ),
                {"o": organisation_id, "m": membership["id"], "visible": visible},
            )
            return [dict(r) for r in rows.mappings()]

    def revoke_key(self, person_id: str, organisation_id: str, public_id: str, context=None) -> None:
        """Revoking only removes access, so it needs no fresh sign-in (MAC-03)."""
        key_id = public_id.removeprefix("key_")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            # Its holder, or an admin of its project.
            admin = [
                p
                for p, role in self._project_roles(conn, membership, organisation_id).items()
                if roles.project_can(role, "key.revoke_any")
            ]
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'api_key')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = CASE WHEN holder_membership = :m THEN 'holder' ELSE 'administrator' END"
                    " WHERE key_id = :k AND organisation_id = :o AND revoked_at IS NULL"
                    " AND (holder_membership = :m OR project_id = ANY(:admin))"
                ),
                {"k": key_id, "o": organisation_id, "m": membership["id"], "admin": admin},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No such active key that you may revoke.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "key.revoked",
                organisation=organisation_id,
                target=("key", public_id),
                context=context,
            )

    def delete_key(self, person_id: str, organisation_id: str, public_id: str, context=None) -> None:
        """Its holder, or an admin of its project, as for revoking (owner, 2026-12-14: "like in Google AI Studio,
        revoke before delete"). A working key is revoked first; then the key leaves the list. Its row stays,
        revoked, so the audit log, its usage and a rotated key's predecessor still name it."""
        key_id = public_id.removeprefix("key_")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            admin = [
                p
                for p, role in self._project_roles(conn, membership, organisation_id).items()
                if roles.project_can(role, "key.revoke_any")
            ]
            working = conn.execute(
                text(
                    f"SELECT revoked_at IS NULL FROM {self._t(conn, 'api_key')}"
                    " WHERE key_id = :k AND organisation_id = :o AND deleted_at IS NULL"
                    " AND (holder_membership = :m OR project_id = ANY(:admin)) FOR UPDATE"
                ),
                {"k": key_id, "o": organisation_id, "m": membership["id"], "admin": admin},
            ).scalar()
            if working is None:
                raise AccountError("not_found", 404, "No such key that you may delete.")
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'api_key')} SET deleted_at = statement_timestamp(),"
                    " revoked_at = coalesce(revoked_at, statement_timestamp()), revoked_reason = coalesce("
                    "revoked_reason, CASE WHEN holder_membership = :m THEN 'holder' ELSE 'administrator' END)"
                    " WHERE key_id = :k AND organisation_id = :o"
                ),
                {"k": key_id, "o": organisation_id, "m": membership["id"]},
            )
            actor = self._actor(conn, person_id)
            if working:
                self._audit(
                    conn,
                    actor,
                    "key.revoked",
                    organisation=organisation_id,
                    target=("key", public_id),
                    context=context,
                )
            self._audit(
                conn,
                actor,
                "key.deleted",
                organisation=organisation_id,
                target=("key", public_id),
                context=context,
            )

    def key_project(self, organisation_id: str, public_id: str) -> str | None:
        """The project of an organisation's key, or None for a key it doesn't have. Says nothing more:
        whether the caller may act on the key is decided by the action itself."""
        with self.engine.connect() as conn:
            return conn.execute(
                text(
                    f"SELECT project_id FROM {self._t(conn, 'api_key')} WHERE key_id = :k AND organisation_id = :o"
                ),
                {"k": public_id.removeprefix("key_"), "o": organisation_id},
            ).scalar()

    def rotate_key(
        self, person_id: str, organisation_id: str, public_id: str, overlap_hours: int = 24, context=None
    ) -> dict:
        """A new key with the same name and kind, in the old one's place, so no cap ever refuses it (owner,
        2026-10-21). The old key keeps working for at most 24 hours outside the cap, or stops at once with
        no overlap (after a leak). A key has at most one predecessor still working: rotating it again
        during that overlap ends the predecessor now, and a key already replaced is not rotated again."""
        if (
            not isinstance(overlap_hours, int)
            or isinstance(overlap_hours, bool)
            or not 0 <= overlap_hours <= 24
        ):
            raise AccountError("invalid_input", 400, "The old key may keep working for 0 to 24 hours.")
        key_id = public_id.removeprefix("key_")
        with self.engine.begin() as conn:
            # The organisation's row is locked, so rotations and new keys in it take turns and each sees
            # the replacements made before it.
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            old = (
                conn.execute(
                    text(
                        f"SELECT kind, name, holder_membership, rotated_from, project_id, classes,"
                        " networks::text[] AS networks, expires_at - created_at AS life,"
                        f" EXISTS (SELECT 1 FROM {self._t(conn, 'api_key')} n WHERE n.organisation_id = :o"
                        f" AND n.rotated_from = :k) AS replaced FROM {self._t(conn, 'api_key')}"
                        " WHERE key_id = :k AND organisation_id = :o AND revoked_at IS NULL"
                        " AND expires_at > statement_timestamp() FOR UPDATE"
                    ),
                    {"k": key_id, "o": organisation_id},
                )
                .mappings()
                .first()
            )
            mine = (
                old is not None
                and membership["id"] is not None
                and old["holder_membership"] == membership["id"]
            )
            admin = old is not None and roles.project_can(
                self._project_roles(conn, membership, organisation_id).get(old["project_id"]),
                "key.revoke_any",
            )
            if old is None or not (mine or admin):
                raise AccountError("not_found", 404, "No such active key that you may rotate.")
            if old["kind"] == "personal" and not mine:
                raise AccountError("role_forbidden", 403, "Only its holder can rotate a personal key.")
            if old["replaced"]:
                raise AccountError(
                    "already_rotated",
                    409,
                    "This key has already been replaced: rotate or revoke its replacement.",
                )
            new = self._create_key(
                conn,
                person_id,
                organisation_id,
                membership,
                old["kind"],
                old["name"],
                max(1, min(keys.MAX_DAYS, old["life"].days)),
                context,
                replacing=True,
                # A replacement stays in its key's project, and only while that project is active, with
                # its restrictions (phase 7).
                project_id=old["project_id"],
                classes=old["classes"],
                networks=old["networks"],
            )
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'api_key')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = 'rotated' WHERE key_id = :k"
                    if overlap_hours == 0
                    else f"UPDATE {self._t(conn, 'api_key')} SET expires_at = least(expires_at,"
                    " statement_timestamp() + make_interval(hours => :h)) WHERE key_id = :k"
                ),
                {"k": key_id, "h": overlap_hours},
            )
            conn.execute(
                text(f"UPDATE {self._t(conn, 'api_key')} SET rotated_from = :old WHERE key_id = :new"),
                {"old": key_id, "new": new["id"].removeprefix("key_")},
            )
            # The key this one replaced, if still in its overlap, stops now: a key's place never holds
            # more than one key outside the cap.
            ended = old["rotated_from"] and conn.scalar(
                text(
                    f"UPDATE {self._t(conn, 'api_key')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = 'rotated' WHERE key_id = :p AND organisation_id = :o"
                    " AND revoked_at IS NULL AND expires_at > statement_timestamp() RETURNING 'key_' || key_id"
                ),
                {"p": old["rotated_from"], "o": organisation_id},
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "key.rotated",
                organisation=organisation_id,
                target=("key", public_id),
                summary={
                    "replacement": new["id"],
                    "overlap_hours": overlap_hours,
                    "project": old["project_id"],
                }
                | ({"ended_predecessor": ended} if ended else {}),
                context=context,
            )
            return new

    # ---------- projects (projects plan, phase 4) ----------
    def _project_name(self, name) -> str:
        name = " ".join(str(name or "").split())
        if not 1 <= len(name) <= 80:
            raise AccountError("invalid_input", 400, "Enter a project name of 1 to 80 characters.")
        return name

    def _project_row(self, conn, organisation_id: str, project_id: str, *, lock=False) -> dict:
        row = (
            conn.execute(
                text(
                    f"SELECT id, name, is_default, state, revision, caps, restrictions FROM {self._t(conn, 'project')}"
                    " WHERE id = :p AND organisation_id = :o" + (" FOR UPDATE" if lock else "")
                ),
                {"p": project_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AccountError("not_found", 404, "No such project in this organisation.")
        return dict(row)

    def _name_taken(self, error: DBAPIError) -> None:
        if _sqlstate(error)[0] == "23505":
            raise AccountError(
                "name_taken", 409, "Another active project in this organisation has that name."
            ) from None
        raise error

    def _project_roles(self, conn, membership: dict, organisation_id: str) -> dict[str, str]:
        """{project id: this member's role in it} for every project where they have one, archived ones
        included (roles.project_role)."""
        rows = conn.execute(
            text(
                f"SELECT p.id, p.is_default, pm.role FROM {self._t(conn, 'project')} p"
                f" LEFT JOIN {self._t(conn, 'project_member')} pm ON pm.project_id = p.id AND pm.membership_id = :m"
                " WHERE p.organisation_id = :o"
            ),
            {"m": membership["id"], "o": organisation_id},
        )
        found = {r.id: roles.project_role(membership["role"], r.is_default, r.role) for r in rows}
        return {project: role for project, role in found.items() if role}

    def _resolve_project(self, conn, organisation_id: str, project_id: str | None) -> str:
        """The project given, or the organisation's default."""
        if project_id is not None:
            return project_id
        return conn.scalar(
            text(f"SELECT id FROM {self._t(conn, 'project')} WHERE organisation_id = :o AND is_default"),
            {"o": organisation_id},
        )

    def _project_require(self, conn, membership, organisation_id, project_id, action) -> str:
        """This member's role in the project, if it allows ``action``. A project they have no role in is
        answered as one that does not exist."""
        role = self._project_roles(conn, membership, organisation_id).get(project_id)
        if role is None:
            raise AccountError("not_found", 404, "No such project in this organisation.")
        if not roles.project_can(role, action):
            raise AccountError("role_forbidden", 403, "Your role in this project does not allow this.")
        return role

    def project_role(self, person_id: str, organisation_id: str, project_id: str | None) -> str | None:
        """A person's role in a project (None: the default), or None where they have none."""
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            project_id = self._resolve_project(conn, organisation_id, project_id)
            return self._project_roles(conn, membership, organisation_id).get(project_id)

    def list_projects(self, person_id: str, organisation_id: str) -> list[dict]:
        """The projects this member has a role in (owners and admins: all of them), the default first, then
        active by name, then archived; with their role and how many keys and connected apps work in each."""
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            mine = self._project_roles(conn, membership, organisation_id)
            rows = conn.execute(
                text(
                    "SELECT p.id, p.name, p.is_default, p.state, p.revision, p.created_at, p.archived_at, p.caps,"
                    " p.restrictions,"
                    f" (SELECT count(*) FROM {self._t(conn, 'api_key')} k WHERE k.project_id = p.id"
                    " AND k.revoked_at IS NULL AND k.expires_at > statement_timestamp()) AS keys,"
                    f" (SELECT count(*) FROM {self._t(conn, 'client_grant')} g WHERE g.project_id = p.id"
                    " AND g.revoked_at IS NULL) AS apps"
                    f" FROM {self._t(conn, 'project')} p WHERE p.organisation_id = :o AND p.id = ANY(:mine)"
                    " ORDER BY p.is_default DESC, p.state = 'archived', lower(p.name), p.created_at"
                ),
                {"o": organisation_id, "mine": list(mine)},
            )
            plan = self._plan_limits(conn, organisation_id)
            return [
                dict(r)
                | {
                    "role": mine[r["id"]],
                    "caps": limits.stored(r["caps"]),
                    # What applies now: the project's caps narrowed by the plan (projects plan, phase 6).
                    "limits": self._limits_view(plan, r["caps"]),
                    "restrictions": restrictions.stored(r["restrictions"]),
                }
                for r in rows.mappings()
            ]

    def _plan_limits(self, conn, organisation_id: str) -> limits.Plan | None:
        """The organisation's plan limits; None without access (nothing is admitted then)."""
        access = self.access(organisation_id, conn) or {}
        if access.get("state") != "active" or not access.get("tier"):
            return None
        return limits.Plan.of(access["tier"].get("allowance"))

    @staticmethod
    def _limits_view(plan: limits.Plan | None, caps) -> dict:
        """Each limit as it applies to the project now: its own cap where that is lower than the plan,
        else the plan's (``from``: which), or None where neither sets one."""
        stored = limits.stored(caps)
        if plan is None:
            return {
                name: {"value": stored.get(name), "from": "project" if name in stored else None}
                for name in limits.CAPS
            }
        now = limits.effective(plan, stored)
        values = {
            "requests_per_minute": now.rate,
            "burst": now.burst,
            "concurrency": now.concurrency,
            "bytes_per_day": now.bytes_per_day,
        }
        view = {}
        for name in limits.CAPS:
            ceiling = plan.ceiling(name)
            own = values[name]
            if own is not None and (ceiling is None or own < ceiling):
                view[name] = {"value": own, "from": "project", "plan": ceiling}
            else:
                view[name] = {"value": ceiling, "from": "plan" if ceiling else None, "plan": ceiling}
        return view

    def set_project_restrictions(
        self, person_id: str, organisation_id: str, project_id: str, revision: int, sent, context=None
    ) -> dict:
        """The project's admins narrow what its keys and apps may do (accounts.restrictions): the kinds of
        request, the jurisdictions, hiding withdrawn records' names, a smaller largest part. Each only
        narrows the plan; an empty object lifts them all."""
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._project_require(conn, membership, organisation_id, project_id, "project.restrict")
            project = self._project_row(conn, organisation_id, project_id, lock=True)
            if project["state"] != "active":
                raise AccountError("project_archived", 409, "This project is archived and can't be changed.")
            if project["revision"] != revision:
                raise AccountError(
                    "revision_conflict", 409, "Someone else changed this. Reload and try again."
                )
            access = self.access(organisation_id, conn) or {}
            active = access.get("state") == "active" and access.get("tier")
            tier = access.get("tier") or {}
            part = (tier.get("allowance") or {}).get("anchor_text_bytes")
            try:
                after = restrictions.project(
                    sent,
                    access.get("scope") if active else {"all": True},
                    list(tier.get("includes") or []) if active else None,
                    part if isinstance(part, int) and not isinstance(part, bool) and part > 0 else None,
                )
            except ValueError as error:
                raise AccountError("invalid_input", 400, str(error)) from None
            before = restrictions.stored(project["restrictions"])
            if after == before:
                return after
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'project')} SET restrictions = CAST(:r AS jsonb),"
                    " revision = revision + 1 WHERE id = :p AND organisation_id = :o"
                ),
                {"r": json.dumps(after), "p": project_id, "o": organisation_id},
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "project.restrictions_changed",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"from": before, "to": after},
                context=context,
            )
            return after

    def set_project_limits(
        self, person_id: str, organisation_id: str, project_id: str, revision: int, caps, context=None
    ) -> dict:
        """The project's admins set its own caps: requests a minute, burst, requests at once and data a
        day, each up to the plan's; none leaves the organisation's alone. Ceilings, never reservations:
        the organisation's limits always apply too. The default project can have them as well."""
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._project_require(conn, membership, organisation_id, project_id, "project.limits")
            project = self._project_row(conn, organisation_id, project_id, lock=True)
            if project["state"] != "active":
                raise AccountError("project_archived", 409, "This project is archived and can't be changed.")
            if project["revision"] != revision:
                raise AccountError(
                    "revision_conflict", 409, "Someone else changed this. Reload and try again."
                )
            plan = self._plan_limits(conn, organisation_id)
            before = limits.stored(project["caps"])
            try:
                if not isinstance(caps, dict):
                    raise ValueError("Send the limits as an object.")
                # A cap left above a lowered plan stays as it is when it is sent back unchanged.
                kept = {n: v for n, v in caps.items() if v is not None and before.get(n) == v}
                after = limits.check({n: v for n, v in caps.items() if n not in kept}, plan)
                after.update(kept)
            except ValueError as error:
                raise AccountError("invalid_input", 400, str(error)) from None
            if after == before:
                return self._limits_view(plan, after)
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'project')} SET caps = CAST(:c AS jsonb), revision = revision + 1"
                    " WHERE id = :p AND organisation_id = :o"
                ),
                {"c": json.dumps(after), "p": project_id, "o": organisation_id},
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "project.limits_changed",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"from": before, "to": after},
                context=context,
            )
            return self._limits_view(plan, after)

    def create_project(self, person_id: str, organisation_id: str, name, context=None) -> str:
        """Owners and admins. A new project is empty: keys and apps are made in it, never moved to it."""
        name = self._project_name(name)
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "project.manage")
            active = conn.scalar(
                text(
                    f"SELECT count(*) FROM {self._t(conn, 'project')} WHERE organisation_id = :o"
                    " AND state = 'active'"
                ),
                {"o": organisation_id},
            )
            if active >= PROJECTS_PER_ORGANISATION:
                raise AccountError(
                    "limit_reached",
                    409,
                    f"An organisation can have up to {PROJECTS_PER_ORGANISATION} active projects.",
                )
            actor = self._actor(conn, person_id)
            project_id = new_id("prj")
            try:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'project')} (id, organisation_id, name, created_by)"
                        " VALUES (:id, :o, :n, :by)"
                    ),
                    {"id": project_id, "o": organisation_id, "n": name, "by": actor[1]},
                )
            except DBAPIError as error:
                self._name_taken(error)
            self._audit(
                conn,
                actor,
                "project.created",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"name": name},
                context=context,
            )
            return project_id

    def rename_project(
        self, person_id: str, organisation_id: str, project_id: str, revision: int, name, context=None
    ) -> None:
        """The project's admins (owners and admins of the organisation among them); the default project
        can be renamed too (it stays the default)."""
        name = self._project_name(name)
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._project_require(conn, membership, organisation_id, project_id, "project.rename")
            project = self._project_row(conn, organisation_id, project_id, lock=True)
            if project["state"] != "active":
                raise AccountError("project_archived", 409, "This project is archived and can't be changed.")
            if project["revision"] != revision:
                raise AccountError(
                    "revision_conflict", 409, "Someone else changed this. Reload and try again."
                )
            try:
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'project')} SET name = :n, revision = revision + 1"
                        " WHERE id = :p AND organisation_id = :o"
                    ),
                    {"n": name, "p": project_id, "o": organisation_id},
                )
            except DBAPIError as error:
                self._name_taken(error)
            self._audit(
                conn,
                self._actor(conn, person_id),
                "project.renamed",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"from": project["name"], "to": name},
                context=context,
            )

    def archive_project(
        self, person_id: str, organisation_id: str, project_id: str, revision: int, context=None
    ) -> dict:
        """Owners and admins. Every key and connected app in the project stops at once
        ('project_archived'); its usage stays for reports. The default project is never archived, and an
        archived project is not brought back (as OpenAI's are not): make a new one."""
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "project.manage")
            project = self._project_row(conn, organisation_id, project_id, lock=True)
            if project["is_default"]:
                raise AccountError(
                    "default_project", 409, "The default project can't be archived. Rename it instead."
                )
            if project["state"] != "active":
                raise AccountError("project_archived", 409, "This project is already archived.")
            if project["revision"] != revision:
                raise AccountError(
                    "revision_conflict", 409, "Someone else changed this. Reload and try again."
                )
            ended = {}
            for table, kind in (("api_key", "keys"), ("client_grant", "apps")):
                ended[kind] = conn.execute(
                    text(
                        f"UPDATE {self._t(conn, table)} SET revoked_at = statement_timestamp(),"
                        " revoked_reason = 'project_archived' WHERE project_id = :p AND organisation_id = :o"
                        " AND revoked_at IS NULL"
                    ),
                    {"p": project_id, "o": organisation_id},
                ).rowcount
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'project')} SET state = 'archived',"
                    " archived_at = statement_timestamp(), revision = revision + 1"
                    " WHERE id = :p AND organisation_id = :o"
                ),
                {"p": project_id, "o": organisation_id},
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "project.archived",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"name": project["name"], "keys_ended": ended["keys"], "apps_ended": ended["apps"]},
                context=context,
            )
            return ended

    # ---------- project members (projects plan, phase 5) ----------
    def project_members(self, person_id: str, organisation_id: str, project_id: str) -> list[dict]:
        """Who has a role in the project, and which: owners and admins of the organisation (its admins,
        without being added), then those added (or, in the default project, every member). Emails are
        shown to the project's admins only, as Members shows them to the organisation's managers; never to an
        admin key, which sees no one's email (projects plan, phase 8)."""
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            role = self._project_require(conn, membership, organisation_id, project_id, "project.read")
            project = self._project_row(conn, organisation_id, project_id)
            rows = conn.execute(
                text(
                    f"SELECT m.id AS membership_id, m.role AS organisation_role, pm.role AS added_as,"
                    f" p.display_name, CASE WHEN :admin THEN p.email END AS email, m.person_id = :p AS you"
                    f" FROM {self._t(conn, 'membership')} m JOIN {self._t(conn, 'person')} p ON p.id = m.person_id"
                    f" LEFT JOIN {self._t(conn, 'project_member')} pm ON pm.membership_id = m.id"
                    " AND pm.project_id = :project WHERE m.organisation_id = :o"
                    " ORDER BY array_position(ARRAY['owner','admin','developer','viewer'], m.role), p.display_name"
                ),
                {
                    "o": organisation_id,
                    "project": project_id,
                    "p": person_id,
                    "admin": role == "project_admin" and membership["role"] != roles.ADMIN_KEY,
                },
            ).mappings()
            found = []
            for r in rows:
                effective = roles.project_role(r["organisation_role"], project["is_default"], r["added_as"])
                if effective:
                    found.append(
                        {
                            "membership_id": r["membership_id"],
                            "display_name": r["display_name"],
                            "email": r["email"],
                            "you": r["you"],
                            "organisation_role": r["organisation_role"],
                            "role": effective,
                            # Owners, admins and (in the default project) everyone hold their role from the
                            # organisation; only the others are added and removed here.
                            "added": r["added_as"] is not None
                            and not project["is_default"]
                            and r["organisation_role"] not in roles.MANAGERS,
                        }
                    )
            return found

    def _project_member_target(self, conn, membership, organisation_id, project_id, member_id):
        """The project (active, not the default) and the member, for a change by one of its admins."""
        self._project_require(conn, membership, organisation_id, project_id, "project.member")
        project = self._project_row(conn, organisation_id, project_id, lock=True)
        if project["state"] != "active":
            raise AccountError("project_archived", 409, "This project is archived and can't be changed.")
        if project["is_default"]:
            raise AccountError(
                "default_project",
                409,
                "Everyone in the organisation is in the default project, with their organisation role."
                " Change it under Members.",
            )
        target = (
            conn.execute(
                text(
                    f"SELECT id, role FROM {self._t(conn, 'membership')} WHERE id = :m AND organisation_id = :o"
                    " FOR UPDATE"
                ),
                {"m": member_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        if target is None:
            raise AccountError("not_found", 404, "No such member of this organisation.")
        if target["role"] in roles.MANAGERS:
            raise AccountError(
                "already_project_admin",
                409,
                "Owners and admins of the organisation are admins of every project already.",
            )
        return project, dict(target)

    def set_project_member(
        self, person_id: str, organisation_id: str, project_id: str, member_id: str, role: str, context=None
    ) -> None:
        """A project's admins add a member of the organisation to it, or change their role there. Making
        someone its viewer revokes their own keys and connected apps in it (the database's trigger)."""
        if role not in roles.PROJECT_ROLES:
            raise AccountError("invalid_input", 400, "Choose project admin, developer or viewer.")
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._project_member_target(conn, membership, organisation_id, project_id, member_id)
            if member_id == membership["id"]:
                raise AccountError("role_forbidden", 403, "Another admin of the project changes your role.")
            table = self._t(conn, "project_member")
            before = conn.scalar(
                text(f"SELECT role FROM {table} WHERE project_id = :p AND membership_id = :m FOR UPDATE"),
                {"p": project_id, "m": member_id},
            )
            if before == role:
                return
            actor = self._actor(conn, person_id)
            conn.execute(
                text(
                    f"INSERT INTO {table} (project_id, organisation_id, membership_id, role, added_by)"
                    " VALUES (:p, :o, :m, :r, :by) ON CONFLICT (project_id, membership_id)"
                    " DO UPDATE SET role = EXCLUDED.role, updated_at = statement_timestamp()"
                ),
                {"p": project_id, "o": organisation_id, "m": member_id, "r": role, "by": actor[1]},
            )
            self._audit(
                conn,
                actor,
                "project.member_added" if before is None else "project.member_role_changed",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"membership": member_id, "role": role} | ({"from": before} if before else {}),
                context=context,
            )

    def remove_project_member(
        self, person_id: str, organisation_id: str, project_id: str, member_id: str, context=None
    ) -> None:
        """A project's admins remove someone from it, or a person leaves it. Their own keys and connected
        apps in it are revoked ('removed_from_project', the database's trigger); the project's shared keys
        stay."""
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            if member_id != membership["id"]:
                self._project_member_target(conn, membership, organisation_id, project_id, member_id)
            done = conn.execute(
                text(
                    f"DELETE FROM {self._t(conn, 'project_member')} WHERE project_id = :p AND membership_id = :m"
                    " AND organisation_id = :o RETURNING role"
                ),
                {"p": project_id, "m": member_id, "o": organisation_id},
            ).scalar()
            if done is None:
                raise AccountError("not_found", 404, "That person isn't a member of this project.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "project.member_removed",
                organisation=organisation_id,
                target=("project", project_id),
                summary={"membership": member_id, "role": done},
                context=context,
            )

    # ---------- connected apps ----------
    def verified_client(self, client_id: str) -> tuple[str, str] | None:
        """(name, publisher) of a tool pinned as a verified publisher, or None."""
        if not client_id.startswith("https://"):
            return None
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    f"SELECT name, publisher FROM {self._t(conn, 'verified_client')}"
                    " WHERE client_id = :c AND unpinned_at IS NULL"
                ),
                {"c": client_id},
            ).first()
        return (row.name, row.publisher) if row else None

    def use_handoff(self, handoff_id: str) -> bool:
        """Records an app-approval hand-off as used: True the first time, False ever after (MAC-07; a
        hand-off lives ten minutes, its record a day)."""
        with self.engine.begin() as conn:
            table = self._t(conn, "consent_handoff")
            conn.execute(
                text(f"DELETE FROM {table} WHERE used_at < statement_timestamp() - interval '1 day'")
            )
            first = conn.execute(
                text(f"INSERT INTO {table} (id) VALUES (:id) ON CONFLICT (id) DO NOTHING RETURNING id"),
                {"id": handoff_id},
            ).first()
            return first is not None

    def create_grant(
        self,
        person_id: str,
        organisation_id: str,
        *,
        client_id: str,
        client_name: str,
        client_label: str,
        client_host: str | None,
        resource: str,
        project_id: str | None = None,
        context=None,
    ) -> str:
        """``project_id``: an active project of the organisation; None, its default.

        One live grant per person per app (MAC-07). The sign-in provider keeps one {org, grant} per
        person per app and stamps it on every token renewal, so a second live grant would let an older
        session's renewal carry this one. Approving the app again for the same organisation and resource
        keeps the grant already held; approving it anywhere else ends that grant ('replaced')."""
        with self.engine.begin() as conn:
            # The person first, as elsewhere: two approvals of one app in two organisations run in turn.
            conn.execute(
                text(f"SELECT id FROM {self._t(conn, 'person')} WHERE id = :p FOR UPDATE"), {"p": person_id}
            )
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            project_id = self._resolve_project(conn, organisation_id, project_id)
            self._active_project(conn, organisation_id, project_id)
            self._project_require(conn, membership, organisation_id, project_id, "client.connect")
            if self.access(organisation_id, conn)["state"] != "active":
                raise AccountError(
                    "entitlement_inactive",
                    409,
                    "Apps can be connected only while the organisation has access.",
                )
            grants = self._t(conn, "client_grant")
            live = (
                conn.execute(
                    text(
                        f"SELECT id, organisation_id, project_id, resource, client_name FROM {grants}"
                        " WHERE person_id = :p AND client_id = :cid AND revoked_at IS NULL"
                    ),
                    {"p": person_id, "cid": client_id},
                )
                .mappings()
                .all()
            )
            for held in live:
                if (
                    held["organisation_id"] == organisation_id
                    and held["project_id"] == project_id
                    and held["resource"] == resource
                ):
                    return held["id"]
            for held in live:
                conn.execute(
                    text(
                        f"UPDATE {grants} SET revoked_at = statement_timestamp(), revoked_reason = 'replaced'"
                        " WHERE id = :g"
                    ),
                    {"g": held["id"]},
                )
                # Recorded where the app was: that organisation's managers see it leave, and why.
                self._audit(
                    conn,
                    self._actor(conn, person_id),
                    "client.revoked",
                    organisation=held["organisation_id"],
                    target=("grant", held["id"]),
                    summary={
                        "client": held["client_name"],
                        "resource": held["resource"],
                        "reason": "replaced",
                    },
                    context=context,
                )
            grant_id = new_id("grt")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'client_grant')} (id, organisation_id, person_id, membership_id,"
                    " client_id, client_name, client_label, client_host, resource, project_id)"
                    " VALUES (:id, :o, :p, :m, :cid, :name, :label, :host, :resource, :project)"
                ),
                {
                    "id": grant_id,
                    "o": organisation_id,
                    "p": person_id,
                    "m": membership["id"],
                    "cid": client_id,
                    "name": client_name[:200],
                    "label": client_label,
                    "host": client_host,
                    "resource": resource,
                    "project": project_id,
                },
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "client.connected",
                organisation=organisation_id,
                target=("grant", grant_id),
                summary={"client": client_name[:200], "resource": resource, "project": project_id},
                context=context,
            )
            return grant_id

    def live_connection(self, person_id: str, client_id: str) -> dict | None:
        """Where a person's app is connected now, if anywhere: its organisation and resource. Approving the
        app elsewhere moves it (create_grant), and the approval page says so."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT g.organisation_id, o.name AS organisation_name, g.project_id,"
                        " p.name AS project_name, g.resource"
                        f" FROM {self._t(conn, 'client_grant')} g JOIN {self._t(conn, 'organisation')} o"
                        f" ON o.id = g.organisation_id JOIN {self._t(conn, 'project')} p ON p.id = g.project_id"
                        " WHERE g.person_id = :p AND g.client_id = :cid AND g.revoked_at IS NULL"
                    ),
                    {"p": person_id, "cid": client_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def list_grants(self, person_id: str, organisation_id: str, project_id: str | None = None) -> list[dict]:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            # A project's admins see every app connected in it; anyone else, their own.
            mine = self._project_roles(conn, membership, organisation_id)
            if project_id is not None and project_id not in mine:
                raise AccountError("not_found", 404, "No such project in this organisation.")
            visible = [project_id] if project_id else list(mine)
            admin = [p for p in visible if roles.project_can(mine[p], "client.revoke_any")]
            rows = conn.execute(
                text(
                    f"SELECT g.id, g.client_name, g.client_label, g.client_host, g.resource, g.project_id, g.created_at,"
                    " g.last_used_at, g.revoked_at, coalesce(g.membership_id = :m, false) AS mine, a.display_name AS person"
                    f" FROM {self._t(conn, 'client_grant')} g LEFT JOIN {self._t(conn, 'actor')} a"
                    " ON a.person_id = g.person_id WHERE g.organisation_id = :o AND g.project_id = ANY(:visible)"
                    " AND (g.membership_id = :m OR g.project_id = ANY(:admin))"
                    " ORDER BY g.revoked_at IS NOT NULL, g.created_at DESC LIMIT 200"
                ),
                {"o": organisation_id, "m": membership["id"], "visible": visible, "admin": admin},
            )
            return [dict(r) for r in rows.mappings()]

    def revoke_grant(self, person_id: str, organisation_id: str, grant_id: str, context=None) -> None:
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            admin = [
                p
                for p, role in self._project_roles(conn, membership, organisation_id).items()
                if roles.project_can(role, "client.revoke_any")
            ]
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'client_grant')} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = CASE WHEN membership_id = :m THEN 'person' ELSE 'administrator' END"
                    " WHERE id = :g AND organisation_id = :o AND revoked_at IS NULL"
                    " AND (membership_id = :m OR project_id = ANY(:admin))"
                ),
                {"g": grant_id, "o": organisation_id, "m": membership["id"], "admin": admin},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No such connected app that you may disconnect.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "client.revoked",
                organisation=organisation_id,
                target=("grant", grant_id),
                context=context,
            )

    # ---------- members ----------
    def _seat_usage(self, conn: Connection, organisation_id: str) -> dict:
        """The organisation's seats (teams-and-seats §5.1): members, pending invitations and the limit its
        access allows now, by policy.organisation_seat_limit, the rule the credential check also uses."""
        row = (
            conn.execute(
                text(
                    f"SELECT (SELECT count(*) FROM {self._t(conn, 'membership')} WHERE organisation_id = :o) AS active,"
                    f" (SELECT count(*) FROM {self._t(conn, 'invitation')} WHERE organisation_id = :o"
                    " AND state = 'pending' AND expires_at > statement_timestamp()) AS pending,"
                    f" {self._fn(conn, 'organisation_seat_limit')}(:o) AS seat_limit, invitation_limit,"
                    f" seat_grace_until FROM {self._t(conn, 'organisation')} WHERE id = :o"
                ),
                {"o": organisation_id},
            )
            .mappings()
            .one()
        )
        active, pending, limit = row["active"], row["pending"], row["seat_limit"]
        used = active + pending
        return {
            "active": active,
            "pending": pending,
            "used": used,
            "limit": limit,
            "remaining": max(0, limit - used),
            "over_limit": active > limit,
            "can_invite": limit > 1 and used < limit and pending < row["invitation_limit"],
            "grace_until": row["seat_grace_until"],
            "invitation_limit": row["invitation_limit"],
        }

    def _sync_seat_grace(
        self, conn: Connection, organisation_id: str, *, grace_days: int = SEAT_GRACE_DAYS, actor=None
    ) -> datetime | None:
        """After anything that changes the members or the access (teams-and-seats §5.3): an organisation
        within its seats has no grace; one over them gets one, started now, unless it has one already. So a
        later second downgrade gets a fresh period, never an old timer. Nobody is removed. Locks the
        organisation's row; gives the grace's end, or None."""
        row = (
            conn.execute(
                text(
                    f"SELECT seat_grace_until FROM {self._t(conn, 'organisation')} WHERE id = :o FOR UPDATE"
                ),
                {"o": organisation_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        # Members and seats only: the jobs login, which runs this daily, reads no invitation's address.
        seats = (
            conn.execute(
                text(
                    f"SELECT (SELECT count(*) FROM {self._t(conn, 'membership')} WHERE organisation_id = :o) AS active,"
                    f" {self._fn(conn, 'organisation_seat_limit')}(:o) AS seat_limit"
                ),
                {"o": organisation_id},
            )
            .mappings()
            .one()
        )
        seats = {
            "active": seats["active"],
            "limit": seats["seat_limit"],
            "over_limit": seats["active"] > seats["seat_limit"],
        }
        before = row["seat_grace_until"]
        if not seats["over_limit"]:
            if before is None:
                return None
            after = None
        elif before is not None:
            return before
        else:
            after = conn.scalar(
                text("SELECT statement_timestamp() + make_interval(days => :d)"), {"d": grace_days}
            )
        conn.execute(
            text(f"UPDATE {self._t(conn, 'organisation')} SET seat_grace_until = :g WHERE id = :o"),
            {"g": after, "o": organisation_id},
        )
        self._audit(
            conn,
            actor or ("system", "seats"),
            "seats.grace_started" if after else "seats.grace_ended",
            organisation=organisation_id,
            target=("organisation", organisation_id),
            summary={"members": seats["active"], "seats": seats["limit"]}
            | ({"until": after.isoformat()} if after else {}),
        )
        return after

    def members(self, person_id: str, organisation_id: str) -> dict:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            managers = roles.can(membership["role"], "audit.read")
            seats = self._seat_usage(conn, organisation_id)
            rows = (
                conn.execute(
                    text(
                        f"SELECT m.id, m.role, m.joined_at, p.display_name, p.second_factor,"
                        f" CASE WHEN :managers THEN p.email END AS email, m.person_id = :p AS you"
                        f" FROM {self._t(conn, 'membership')} m JOIN {self._t(conn, 'person')} p ON p.id = m.person_id"
                        " WHERE m.organisation_id = :o ORDER BY array_position(ARRAY['owner','admin','developer',"
                        "'viewer'], m.role), p.display_name"
                    ),
                    {"o": organisation_id, "p": person_id, "managers": managers},
                )
                .mappings()
                .all()
            )
            invitations = (
                conn.execute(
                    text(
                        f"SELECT id, email, role, created_at, expires_at FROM {self._t(conn, 'invitation')}"
                        " WHERE organisation_id = :o AND state = 'pending' AND expires_at > statement_timestamp()"
                        " ORDER BY created_at"
                    ),
                    {"o": organisation_id},
                )
                .mappings()
                .all()
                if managers
                else []
            )
            return {
                "members": [dict(r) for r in rows],
                "invitations": [dict(i) for i in invitations],
                "invite_roles": list(roles.invite_roles(membership["role"])),
                "seats": {k: v for k, v in seats.items() if k != "invitation_limit"},
            }

    def invite(self, person_id: str, organisation_id: str, email: str, role: str, context=None) -> str:
        email = canonical_email(email)
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            if role not in roles.invite_roles(membership["role"]):
                raise AccountError("role_forbidden", 403, "Your role cannot invite someone with that role.")
            already_member = conn.scalar(
                text(
                    f"SELECT EXISTS(SELECT 1 FROM {self._t(conn, 'membership')} m"
                    f" JOIN {self._t(conn, 'person')} p ON p.id = m.person_id"
                    " WHERE m.organisation_id = :o AND p.email = :e)"
                ),
                {"o": organisation_id, "e": email},
            )
            if already_member:
                raise AccountError("already_member", 409, "That person is already a member.")
            seats = self._seat_usage(conn, organisation_id)
            if seats["limit"] <= 1:
                raise AccountError(
                    "plan_single_seat",
                    403,
                    "Your current plan includes 1 seat. Upgrade to Small team or Team to invite members.",
                )
            if seats["used"] >= seats["limit"] or seats["pending"] >= seats["invitation_limit"]:
                raise AccountError(
                    "limit_reached",
                    409,
                    f"This organisation has reached its seat or invitation limit"
                    f" ({seats['active']} active, {seats['pending']} pending of {seats['limit']}).",
                )
            self._within_mail_limits(
                conn,
                person_id,
                organisation_id,
                email,
                "invitation",
                # An organisation the operator gave more invitations (MAC-03) may send them in a day.
                max(INVITATIONS_PER_ORGANISATION, seats["invitation_limit"]),
            )
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'invitation')} SET state = 'expired', ended_at = statement_timestamp()"
                    " WHERE organisation_id = :o AND email = :e AND state = 'pending'"
                    " AND expires_at <= statement_timestamp()"
                ),
                {"o": organisation_id, "e": email},
            )
            invitation_id = new_id("inv")
            try:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'invitation')} (id, organisation_id, email, role, invited_by)"
                        " VALUES (:id, :o, :e, :r, :by)"
                    ),
                    {
                        "id": invitation_id,
                        "o": organisation_id,
                        "e": email,
                        "r": role,
                        "by": membership["id"],
                    },
                )
            except DBAPIError as error:
                if _sqlstate(error)[0] == "23505":
                    raise AccountError(
                        "already_invited", 409, "That email already has a pending invitation."
                    ) from None
                raise
            self._audit(
                conn,
                self._actor(conn, person_id),
                "member.invited",
                organisation=organisation_id,
                target=("invitation", invitation_id),
                summary={"role": role},
                context=context,
            )
            return invitation_id

    def revoke_invitation(self, person_id, organisation_id, invitation_id, context=None) -> None:
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            self._require(membership, "member.invite")
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'invitation')} SET state = 'revoked', ended_at = statement_timestamp()"
                    " WHERE id = :i AND organisation_id = :o AND state = 'pending'"
                ),
                {"i": invitation_id, "o": organisation_id},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No such pending invitation.")
            self._audit(
                conn,
                self._actor(conn, person_id),
                "member.invitation_revoked",
                organisation=organisation_id,
                target=("invitation", invitation_id),
                context=context,
            )

    def invitations_for(self, person_id: str) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT i.id, i.role, i.expires_at, o.name AS organisation FROM {self._t(conn, 'invitation')} i"
                    f" JOIN {self._t(conn, 'organisation')} o ON o.id = i.organisation_id"
                    f" JOIN {self._t(conn, 'person')} p ON p.email = i.email WHERE p.id = :p"
                    " AND p.email_verified_at IS NOT NULL AND i.state = 'pending'"
                    " AND i.expires_at > statement_timestamp() AND o.state IN ('active','ownerless')"
                ),
                {"p": person_id},
            )
            return [dict(r) for r in rows.mappings()]

    def accept_invitation(self, person_id: str, invitation_id: str, context=None) -> str:
        """Accepted only by the person signed in with the invited, verified email."""
        with self.engine.begin() as conn:
            invitation = (
                conn.execute(
                    text(
                        f"SELECT i.id, i.organisation_id, i.role FROM {self._t(conn, 'invitation')} i"
                        f" JOIN {self._t(conn, 'person')} p ON p.email = i.email WHERE i.id = :i AND p.id = :p"
                        " AND p.email_verified_at IS NOT NULL AND i.state = 'pending'"
                        " AND i.expires_at > statement_timestamp() FOR UPDATE OF i"
                    ),
                    {"i": invitation_id, "p": person_id},
                )
                .mappings()
                .first()
            )
            if invitation is None:
                raise AccountError(
                    "invitation_invalid", 410, "This invitation has expired, was revoked or is not yours."
                )
            conn.execute(
                text(f"SELECT id FROM {self._t(conn, 'organisation')} WHERE id = :o FOR UPDATE"),
                {"o": invitation["organisation_id"]},
            )
            seats = self._seat_usage(conn, invitation["organisation_id"])
            if seats["active"] >= seats["limit"]:
                raise AccountError(
                    "limit_reached",
                    409,
                    "This team has reached its seat limit. Ask an owner to free a seat or upgrade.",
                )
            membership_id = new_id("mem")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'membership')} (id, organisation_id, person_id, role)"
                    " VALUES (:id, :o, :p, :r) ON CONFLICT (organisation_id, person_id) DO NOTHING"
                ),
                {
                    "id": membership_id,
                    "o": invitation["organisation_id"],
                    "p": person_id,
                    "r": invitation["role"],
                },
            )
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'invitation')} SET state = 'accepted', ended_at = statement_timestamp()"
                    " WHERE id = :i"
                ),
                {"i": invitation_id},
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "member.joined",
                organisation=invitation["organisation_id"],
                target=("membership", membership_id),
                summary={"role": invitation["role"]},
                context=context,
            )
            return invitation["organisation_id"]

    def change_role(self, person_id, organisation_id, membership_id, role, context=None) -> None:
        if role not in roles.ROLES:
            raise AccountError("invalid_input", 400, "Choose owner, admin, developer or viewer.")
        with self.engine.begin() as conn:
            actor = self._membership(conn, person_id, organisation_id, lock=True)
            target = (
                conn.execute(
                    text(
                        f"SELECT id, role FROM {self._t(conn, 'membership')} WHERE id = :m AND organisation_id = :o"
                    ),
                    {"m": membership_id, "o": organisation_id},
                )
                .mappings()
                .first()
            )
            if target is None:
                raise AccountError("not_found", 404, "No such member.")
            if not roles.may_change(actor["role"], target["id"] == actor["id"], target["role"], role):
                raise AccountError("role_forbidden", 403, "Your role cannot make that change.")
            self._db(
                conn,
                lambda: conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'membership')} SET role = :r, revision = revision + 1,"
                        " updated_at = statement_timestamp() WHERE id = :m"
                    ),
                    {"r": role, "m": membership_id},
                ),
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "member.role_changed",
                organisation=organisation_id,
                target=("membership", membership_id),
                summary={"from": target["role"], "to": role},
                context=context,
            )
            self._sync_seat_grace(conn, organisation_id)

    def remove_member(self, person_id, organisation_id, membership_id, context=None) -> None:
        """Removal, or leaving when the membership is the caller's own. Their personal keys and
        connected apps are revoked in the same transaction (database trigger)."""
        with self.engine.begin() as conn:
            actor = self._membership(conn, person_id, organisation_id, lock=True)
            target = (
                conn.execute(
                    text(
                        f"SELECT id, role FROM {self._t(conn, 'membership')} WHERE id = :m AND organisation_id = :o"
                    ),
                    {"m": membership_id, "o": organisation_id},
                )
                .mappings()
                .first()
            )
            if target is None:
                raise AccountError("not_found", 404, "No such member.")
            if not roles.may_remove(actor["role"], target["id"] == actor["id"], target["role"]):
                raise AccountError("role_forbidden", 403, "Your role cannot remove that member.")
            self._db(
                conn,
                lambda: conn.execute(
                    text(f"DELETE FROM {self._t(conn, 'membership')} WHERE id = :m"), {"m": membership_id}
                ),
            )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "member.left" if target["id"] == actor["id"] else "member.removed",
                organisation=organisation_id,
                target=("membership", membership_id),
                context=context,
            )
            # A member fewer may bring the organisation back within its seats: the grace ends at once.
            self._sync_seat_grace(conn, organisation_id)

    def transfer_ownership(self, person_id, organisation_id, membership_id, keep_owner: bool, context=None):
        with self.engine.begin() as conn:
            actor = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(actor, "ownership.transfer")
            if membership_id == actor["id"]:
                raise AccountError("invalid_input", 400, "Choose another member.")
            done = conn.execute(
                text(
                    f"UPDATE {self._t(conn, 'membership')} SET role = 'owner', revision = revision + 1,"
                    " updated_at = statement_timestamp() WHERE id = :m AND organisation_id = :o"
                ),
                {"m": membership_id, "o": organisation_id},
            ).rowcount
            if not done:
                raise AccountError("not_found", 404, "No such member.")
            if not keep_owner:
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'membership')} SET role = 'admin', revision = revision + 1,"
                        " updated_at = statement_timestamp() WHERE id = :m"
                    ),
                    {"m": actor["id"]},
                )
            self._audit(
                conn,
                self._actor(conn, person_id),
                "ownership.transferred",
                organisation=organisation_id,
                target=("membership", membership_id),
                summary={"kept_owner": keep_owner},
                context=context,
            )

    def delete_organisation(self, person_id, organisation_id, context=None, billing=None) -> None:
        """Owner only: every key and app is revoked at once and the access ends (MAC-03). ``billing``
        (accounts.billing.Billing) cancels any subscription in Stripe first, outside the transaction."""
        if billing is not None:
            with self.engine.connect() as conn:
                self._require(self._membership(conn, person_id, organisation_id), "organisation.delete")
            billing.cancel_for_deletion([organisation_id])
        with self.engine.begin() as conn:
            membership = self._membership(conn, person_id, organisation_id, lock=True)
            self._require(membership, "organisation.delete")
            self._delete_organisation(conn, organisation_id, self._actor(conn, person_id), context)

    def _delete_organisation(self, conn, organisation_id, actor, context=None) -> None:
        """The deletion itself, in the caller's transaction (also used when an account closes). Any live
        Stripe subscription is cancelled first, outside it (accounts.billing.Billing.cancel_for_deletion):
        a deleted organisation is never left paying, so one still live here refuses the deletion."""
        live = conn.scalar(
            text(
                f"SELECT count(*) FROM {self._t(conn, 'billing_subscription')} WHERE organisation_id = :o"
                f" AND status IN {LIVE_SUBSCRIPTION}"
            ),
            {"o": organisation_id},
        )
        if live:
            raise AccountError(
                "billing_unavailable",
                503,
                "We couldn't cancel this organisation's subscription with Stripe, so nothing was deleted."
                " Try again in a few minutes.",
            )
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'billing_customer')} SET billing_email = NULL,"
                " open_checkout_session_id = NULL, open_checkout_key = NULL, updated_at = statement_timestamp()"
                " WHERE organisation_id = :o"
            ),
            {"o": organisation_id},
        )
        current = self.access(organisation_id, conn)
        if current["state"] == "active" and current.get("entitlement"):
            self._change_entitlement(
                conn, current["entitlement"], "ended", actor, "Organisation deleted", context
            )
        for table in ("api_key", "client_grant", "admin_key"):
            conn.execute(
                text(
                    f"UPDATE {self._t(conn, table)} SET revoked_at = statement_timestamp(),"
                    " revoked_reason = 'organisation_deleted' WHERE organisation_id = :o AND revoked_at IS NULL"
                ),
                {"o": organisation_id},
            )
        # The organisation is kept (deleted softly), so nothing cascades: its projects are archived here.
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'project')} SET state = 'archived', archived_at = statement_timestamp(),"
                " revision = revision + 1 WHERE organisation_id = :o AND state = 'active'"
            ),
            {"o": organisation_id},
        )
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'organisation')} SET state = 'deleted', deleted_at = statement_timestamp(),"
                " revision = revision + 1 WHERE id = :o"
            ),
            {"o": organisation_id},
        )
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'invitation')} SET state = 'void', ended_at = statement_timestamp()"
                " WHERE organisation_id = :o AND state = 'pending'"
            ),
            {"o": organisation_id},
        )
        conn.execute(
            text(f"DELETE FROM {self._t(conn, 'membership')} WHERE organisation_id = :o"),
            {"o": organisation_id},
        )
        self._audit(
            conn,
            actor,
            "organisation.deleted",
            organisation=organisation_id,
            target=("organisation", organisation_id),
            context=context,
        )

    # ---------- usage and audit ----------
    def usage(
        self, person_id: str, organisation_id: str, days: int = 30, project_id: str | None = None
    ) -> list[dict]:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            # The projects this member has a role in (projects plan, phase 5).
            mine = self._project_roles(conn, membership, organisation_id)
            if project_id is not None and project_id not in mine:
                raise AccountError("not_found", 404, "No such project in this organisation.")
            visible = [project_id] if project_id else list(mine)
            rows = conn.execute(
                text(
                    "SELECT day, credential, project_id, class, requests, bytes, refusals"
                    f" FROM {self._t(conn, 'usage_day')}"
                    " WHERE organisation_id = :o AND day > (statement_timestamp() AT TIME ZONE 'UTC')::date - :d"
                    " AND project_id = ANY(:visible) ORDER BY day, credential, class"
                ),
                {"o": organisation_id, "d": max(1, min(days, 366)), "visible": visible},
            )
            return [dict(r) for r in rows.mappings()]

    def audit_log(self, person_id: str, organisation_id: str, limit: int = 100, before: int | None = None):
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            self._require(membership, "audit.read")
            rows = conn.execute(
                text(
                    f"SELECT e.seq, e.id, e.at, e.actor_type, coalesce(a.display_name, CASE e.actor_type WHEN"
                    " 'operator' THEN 'OpenAlvary' WHEN 'system' THEN CASE WHEN e.actor_ref LIKE 'stripe:%'"
                    " THEN 'Stripe billing' ELSE 'System' END WHEN 'admin_key' THEN 'Admin key' ELSE 'Former member' END)"
                    " AS actor, e.action, e.target_type, e.target_id, e.summary, e.network_prefix,"
                    f" e.client_family FROM {self._t(conn, 'audit_event')} e LEFT JOIN {self._t(conn, 'actor')} a"
                    " ON a.id = e.actor_ref AND e.actor_type IN ('person', 'admin_key') WHERE e.organisation_id = :o"
                    + (" AND e.seq < :before" if before else "")
                    + " ORDER BY e.seq DESC LIMIT :n"
                ),
                {"o": organisation_id, "before": before, "n": max(1, min(limit, 500))},
            )
            return [dict(r) for r in rows.mappings()]

    def _db(self, conn, statement):
        """Run a statement whose refusal the database decides (last owner), as an AccountError."""
        try:
            with conn.begin_nested():
                return statement()
        except DBAPIError as error:
            state, message = _sqlstate(error)
            if state == "P0001" and message == "last_owner":
                raise AccountError(
                    "last_owner",
                    409,
                    "An organisation needs an owner. Transfer ownership or delete it first.",
                ) from None
            raise


def valid_organisation(value: str) -> bool:
    return valid(value, "org")
