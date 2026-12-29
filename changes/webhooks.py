"""Webhooks (SUB C3, changes-contracts.md): signed deliveries of monitor matches to developers'
own HTTPS endpoints.

Network safety: an endpoint's host is resolved at every attempt, and every address it resolves to
must be public; the connection goes to the vetted address while TLS still checks the hostname, so a
second lookup cannot steer it elsewhere. Redirects are never followed. Deliveries come from the
worker. A verification or a test, which someone waits for in the console, is sent from threads the
console keeps for it (api.console), never those that serve corpus reads or the website, and a test
has a shorter deadline and an hourly limit.

Signing: HMAC-SHA256 over "<timestamp>.<exact body bytes>" with the endpoint's secret, sent as
Open-Alvary-Signature: v1=<hex> (one per current key during a rotation) with Open-Alvary-Key,
Open-Alvary-Timestamp and Open-Alvary-Delivery. Secrets are stored sealed (AES-256-GCM) because
HMAC needs them back; each is shown once.
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpcore
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import text

from accounts import mail
from accounts.ids import new_id, valid
from accounts.store import AccountError, Accounts
from changes import series
from changes.feed import OPT_IN, Feed, _Visibility, keyword_stands
from changes.limits import (
    BUDGET,
    DELIVERIES_PER_ORGANISATION,
    DELIVERIES_PER_RUN,
    FAILING_AFTER,
    MAX_ANSWER,
    MAX_BODY,
    ORGANISATION_SECONDS,
    OVERLAP,
    PAUSE_AFTER,
    REPLAYS_PER_HOUR,
    RETRIES,
    TERMINAL,
    TEST_TIMEOUT,
    TESTS_PER_ENDPOINT,
    TESTS_PER_ORGANISATION,
    TIMEOUT,
    VERIFY_PER_HOUR,
)
from changes.watches import current_match, hears_withdrawals, plan_limits

log = logging.getLogger("open_alvary.webhooks")
# Tests sent over a rolling hour, counted from the audit log so every instance sees the same (Webhooks.test).
USER_AGENT = "Open-Alvary-Webhooks/1"
BLOCKED_NAMES = ("localhost", ".localhost", ".local", ".internal", ".home.arpa")
NOT_PUBLIC_V6 = tuple(ipaddress.ip_network(net) for net in ("64:ff9b::/96", "64:ff9b:1::/48", "fec0::/10"))


# ---------- sealed secrets ----------
class Sealer:
    def __init__(self, keys: dict[str, bytes], current: str):
        if current not in keys or any(len(k) != 32 for k in keys.values()):
            raise ValueError("Webhook keys must be 32 bytes and include the current key")
        self.keys, self.current = keys, current

    @classmethod
    def from_environment(cls) -> "Sealer | None":
        """Shared keys from ALVARY_WEBHOOK_KEYS. A development process uses a fixed local key; a
        persistent deployment without keys has webhooks off (secrets must outlive the process)."""
        raw = os.getenv("ALVARY_WEBHOOK_KEYS")
        if raw:
            keys = {kid: base64.b64decode(value) for kid, value in json.loads(raw).items()}
            return cls(keys, os.environ["ALVARY_WEBHOOK_KEY_ID"])
        if os.getenv("ALVARY_RUNTIME_MODE") == "persistent":
            return None
        log.warning("ALVARY_WEBHOOK_KEYS is not set: using the development key")
        return cls({"dev": hashlib.sha256(b"open-alvary development webhook key").digest()}, "dev")

    def seal(self, secret: str) -> str:
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(self.keys[self.current]).encrypt(nonce, secret.encode(), b"webhook-secret")
        return self.current + "." + base64.urlsafe_b64encode(nonce + sealed).decode()

    def open(self, value: str) -> str:
        kid, _, data = value.partition(".")
        raw = base64.urlsafe_b64decode(data)
        try:
            return AESGCM(self.keys[kid]).decrypt(raw[:12], raw[12:], b"webhook-secret").decode()
        except (KeyError, InvalidTag) as error:
            raise RuntimeError("A webhook secret cannot be opened with the configured keys") from error


# ---------- addresses ----------
class Refused(ValueError):
    pass


def check_url(url) -> str:
    """An endpoint URL anyone may register: HTTPS on 443, a public host, no credentials."""
    if not isinstance(url, str) or not 9 <= len(url) <= 2000:
        raise Refused("Give an HTTPS URL of up to 2,000 characters.")
    try:
        parts = urlsplit(url.strip())
        port = parts.port  # a port that is no number is refused here, not an error later (KW-M11-02)
    except ValueError:
        raise Refused("Give an HTTPS URL of up to 2,000 characters.") from None
    # A name ending in a dot is the same name (`localhost.`).
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or not host:
        raise Refused("Webhooks are delivered over HTTPS only.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise Refused("The URL must not contain a user name or password.")
    if parts.fragment:
        raise Refused("The URL must not have a fragment (#).")
    if port not in (None, 443):
        raise Refused("Webhooks are delivered to port 443.")
    if host in BLOCKED_NAMES or host.endswith(BLOCKED_NAMES[1:]):
        raise Refused("That address is not reachable from the internet.")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
        # An IPv4 address written short, as one number or in hex (`127.1`, `2130706433`, `0x7f.1`) is
        # read as an address when it is connected to: refused here as delivery refuses it (KW-M11-04).
        if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}", host):
            raise Refused("Give the endpoint's host by name.") from None
    if literal is not None and not public(str(literal)):
        raise Refused("That address is not reachable from the internet.")
    # Only the port is dropped: ":443" may also end an IPv6 address inside its brackets (KW-M11-01).
    netloc = parts.netloc[: -len(":443")] if port == 443 else parts.netloc
    return parts._replace(netloc=netloc, fragment="").geturl()


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # An address that only reaches another one (NAT64), or a site-local one no longer assigned, is not
    # a public endpoint (KW-M11-05).
    if ip.version == 6 and any(ip in net for net in NOT_PUBLIC_V6):
        return False
    return ip.is_global and not ip.is_multicast


def resolve(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})


@dataclass
class Outcome:
    status: int | None
    body: bytes = b""
    retry_after: int | None = None
    error: str | None = None
    aborted: bool = False


class _Pinned(httpcore.SyncBackend):
    """Connects to the vetted address; TLS (SNI and certificate) still uses the URL's hostname."""

    def __init__(self, address: str):
        super().__init__()
        self.address = address

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(self.address, port, timeout, local_address, socket_options)


def _send(url: str, address: str, body: bytes, headers: dict) -> tuple[int, dict, bytes]:
    pool = httpcore.ConnectionPool(network_backend=_Pinned(address), retries=0, max_connections=1)
    try:
        with pool.stream(
            "POST",
            url,
            headers=list(headers.items()),
            content=body,
            extensions={"timeout": {"connect": TIMEOUT, "read": TIMEOUT, "write": TIMEOUT, "pool": TIMEOUT}},
        ) as response:
            answer = b""
            for chunk in response.iter_stream():
                answer += chunk
                if len(answer) > MAX_ANSWER:
                    break
            # Header bytes are Latin-1 on the wire (RFC 9110): any byte decodes, so no answer can fail here.
            return (
                response.status,
                {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in response.headers},
                answer[:MAX_ANSWER],
            )
    finally:
        pool.close()


def _within(limit: float, work, *args):
    """Run one delivery with a deadline on the whole of it. A late attempt is abandoned to its own
    per-phase timeouts in a daemon thread (it ends on its own and its answer is ignored)."""
    outcome: dict = {}

    def run():
        try:
            outcome["value"] = work(*args)
        except BaseException as error:  # handed back to the caller
            outcome["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(limit)
    if thread.is_alive():
        raise TimeoutError
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def retry_after_seconds(value: str | None, now: datetime | None = None) -> int | None:
    """Retry-After as RFC 9110 writes it: a run of ASCII digits, or an HTTP date. Anything else is
    ignored, never an error."""
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0, math.ceil((when - (now or datetime.now(UTC))).total_seconds()))


class Sender:
    """POSTs to an endpoint after vetting every address its host resolves to, at each attempt."""

    def __init__(self, resolver: Callable[[str], list[str]] = resolve, transport=_send):
        self.resolver, self.transport = resolver, transport

    def post(
        self,
        url: str,
        body: bytes,
        headers: dict,
        limit: float | None = None,
        *,
        before_send: Callable[[], bool] | None = None,
    ) -> Outcome:
        """``limit``: seconds for the whole attempt, the name lookup included; TIMEOUT when not given.
        Each vetted address is tried in turn until one takes the connection. When ``before_send`` is
        given, it runs after DNS resolution and again before each address attempt; returning False
        stops before any bytes are written. Whatever the endpoint or the network does, the answer is
        an Outcome: nothing it sends can raise here."""
        limit = TIMEOUT if limit is None else limit
        deadline = time.monotonic() + limit
        host = urlsplit(url).hostname or ""
        try:
            check_url(url)
            addresses = _within(limit, self.resolver, host)
        except Refused as refused:
            return Outcome(None, error=str(refused))
        except TimeoutError:
            return Outcome(None, error=f"The host name could not be resolved within {int(limit)} seconds.")
        except OSError:
            return Outcome(None, error="The host name could not be resolved.")
        if not addresses or not all(public(a) for a in addresses):
            return Outcome(None, error="That address is not reachable from the internet.")
        refused = Outcome(None, error="The connection was refused or could not be made.")
        for address in addresses:
            if before_send is not None and not before_send():
                return Outcome(None, error="Delivery was no longer authorised before sending.", aborted=True)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return Outcome(None, error=f"No answer within {int(limit)} seconds.")
            try:
                status, answer_headers, answer = _within(
                    remaining, self.transport, url, address, body, headers
                )
            except (httpcore.ConnectError, ConnectionError):
                continue  # nothing was sent to this address: the next may take it
            except (httpcore.TimeoutException, TimeoutError):
                return Outcome(None, error=f"No answer within {int(limit)} seconds.")
            except (httpcore.NetworkError, httpcore.ProtocolError, OSError):
                return Outcome(None, error="The connection failed (network or TLS).")
            except Exception:
                log.warning("An endpoint's answer could not be read", exc_info=True)
                return Outcome(None, error="The endpoint's answer could not be read.")
            return Outcome(status, answer, retry_after_seconds(answer_headers.get("retry-after")))
        return refused


# ---------- signing ----------
def signature_headers(
    body: bytes, keys: list[tuple[str, str]], delivery_id: str, timestamp: int | None = None
) -> dict:
    stamp = int(timestamp if timestamp is not None else time.time())
    signed = f"{stamp}.".encode() + body
    return {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Open-Alvary-Delivery": delivery_id,
        "Open-Alvary-Timestamp": str(stamp),
        "Open-Alvary-Key": ",".join(kid for kid, _ in keys),
        "Open-Alvary-Signature": ",".join(
            "v1=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest() for _, secret in keys
        ),
    }


def verify_signature(secret: str, body: bytes, timestamp: str, signature: str, tolerance: int = 300) -> bool:
    """What a receiver does (published in the developer docs): constant-time, with a time window."""
    if abs(time.time() - int(timestamp)) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return any(
        hmac.compare_digest(expected, part.strip().removeprefix("v1=")) for part in signature.split(",")
    )


def svix_valid(secret: str | None, headers, body: bytes, tolerance: int = 300) -> bool:
    """Inbound events signed the Svix way (Resend): base64 HMAC-SHA256 of "id.timestamp.body" with
    the base64 key after "whsec_", one or more "v1,<signature>" values, within five minutes."""
    if not secret or not secret.startswith("whsec_"):
        return False
    ident, stamp, given = headers.get("svix-id"), headers.get("svix-timestamp"), headers.get("svix-signature")
    if (
        not ident
        or not stamp
        or not given
        or not re.fullmatch(r"[0-9]{1,12}", stamp)
        or abs(time.time() - int(stamp)) > tolerance
    ):
        return False
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except ValueError:
        return False
    expected = base64.b64encode(
        hmac.new(key, f"{ident}.{stamp}.".encode() + body, hashlib.sha256).digest()
    ).decode()
    return any(
        hmac.compare_digest(expected, part.split(",", 1)[1])
        for part in given.split()
        if part.startswith("v1,")
    )


def _envelope(kind: str, delivery_id: str, **fields) -> bytes:
    body = {
        "type": kind,
        "payload_version": 1,
        "delivery_id": delivery_id,
        "attempted_at": _now_text(),
    } | fields
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def _now_text():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


# ---------- endpoints (console) ----------
MANAGERS = ("owner", "admin")


WITHDRAWAL_REQUIRED = (
    "A webhook must hear of withdrawals, so that a copy you keep can be taken down. One of these monitors"
    " lists kinds of change without “Withdrawn”. Add it to that monitor, or choose another monitor."
)
REFERENCES_NOT_LISTED = (
    "One of those monitors does not list reviewed references among its kinds of change. Add them to the"
    " monitor first."
)
ADDRESS_FIRST = (
    "Change the address first. Then allow reviewed references for the new address: consent given for one"
    " address is never carried to another."
)
# Said where someone allows it: what they are agreeing to send, and what undoes it.
REFERENCE_CONSENT = (
    "Reviewed references say that one record cites another, and name both. Allowing them here sends this"
    " monitor's references to this address. It applies to this monitor and this address as they are now:"
    " editing the monitor, changing the address, or detaching the monitor ends it, and it is asked again."
)
PRIVATE_DELIVERY = (
    "This was sent for a private monitor of another member, or one since deleted. Only the member whose"
    " monitor it is can replay it."
)
PAUSED = (
    "Changes from a monitor that leaves out withdrawals are not sent to this endpoint. Add “Withdrawn”"
    " to that monitor's kinds of change, or choose another monitor here. Nothing else changed."
)


class Webhooks:
    def __init__(self, accounts: Accounts, sender: Sender | None = None, sealer: Sealer | None = None):
        self.accounts, self.engine = accounts, accounts.engine
        self.sender = sender or Sender()
        self._sealer = sealer

    @property
    def sealer(self) -> Sealer:
        if self._sealer is None:
            self._sealer = Sealer.from_environment()
        if self._sealer is None:
            raise AccountError(
                "temporarily_unavailable", 503, "Webhooks are not configured on this server yet."
            )
        return self._sealer

    def _t(self, conn, name):
        return self.accounts._t(conn, name)

    def _membership(self, conn, person_id, organisation_id, lock=False):
        membership = self.accounts._membership(conn, person_id, organisation_id, lock=lock)
        if membership["role"] not in (*MANAGERS, "developer"):
            raise AccountError("role_forbidden", 403, "Owners, admins and developers manage webhooks.")
        return membership

    def _endpoint(self, conn, person_id, organisation_id, endpoint_id, *, lock=False):
        self.accounts._require_instance(conn)
        membership = self._membership(conn, person_id, organisation_id)
        if not valid(endpoint_id, "whe"):
            raise AccountError("not_found", 404, "No such webhook endpoint.")
        row = (
            conn.execute(
                text(
                    f"SELECT * FROM {self._t(conn, 'webhook_endpoint')} WHERE id = :e AND organisation_id = :o"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"e": endpoint_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        if row is None or (membership["role"] not in MANAGERS and row["created_by"] != person_id):
            raise AccountError("not_found", 404, "No such webhook endpoint.")
        return dict(row)

    def _view(self, conn, row, person_id) -> dict:
        keys = conn.execute(
            text(
                f"SELECT kid, created_at, retires_at FROM {self._t(conn, 'webhook_key')} WHERE endpoint_id = :e"
                " ORDER BY created_at"
            ),
            {"e": row["id"]},
        ).mappings()
        watches = conn.execute(
            text(
                f"SELECT x.watch_id, x.paused_at, (w.filters -> 'type') ?| CAST(:kinds AS text[]) AS lists,"
                " (w.owner_person_id = :p OR w.visibility = 'organisation') AS seen"
                f" FROM {self._t(conn, 'webhook_endpoint_watch')} x"
                f" JOIN {self._t(conn, 'watch')} w ON w.id = x.watch_id WHERE x.endpoint_id = :e ORDER BY 1"
            ),
            {"e": row["id"], "kinds": list(OPT_IN), "p": person_id},
        ).all()
        # Another member's private monitor is counted, and not named (KF-ORG-05).
        hidden = sum(not w.seen for w in watches)
        watches = [w for w in watches if w.seen]
        paused = [w.watch_id for w in watches if w.paused_at is not None]
        allowed = {watch for watch, _ in _consents(conn, self.accounts, row["id"])}
        last = (
            conn.execute(
                text(
                    f"SELECT state, last_status, created_at FROM {self._t(conn, 'webhook_delivery')}"
                    " WHERE endpoint_id = :e ORDER BY created_at DESC LIMIT 1"
                ),
                {"e": row["id"]},
            )
            .mappings()
            .first()
        )
        return {
            "id": row["id"],
            "revision": row["revision"],
            "url": row["url"],
            "description": row["description"],
            "state": row["state"],
            "watch_ids": [w.watch_id for w in watches],
            "private_watches": hidden,
            # Monitors whose matches are not sent here until their owner acts, and what to do.
            "paused_watch_ids": paused,
            "notice": PAUSED if paused else None,
            # Reviewed references: the attached monitors that list them, and those among them whose
            # references this address may receive now (allowed for the monitor and the address as they are).
            "reference_candidate_ids": [w.watch_id for w in watches if w.lists],
            "reference_watch_ids": sorted(w.watch_id for w in watches if w.lists and w.watch_id in allowed),
            "reference_consent": REFERENCE_CONSENT,
            "signing_keys": [dict(k) for k in keys],
            "failure": {
                "consecutive_failures": row["consecutive_failures"],
                "first_failure_at": row["first_failure_at"],
                "last_error": row["last_error"],
            },
            "last_delivery": dict(last) if last else None,
            "mine": row["created_by"] == person_id,
            "created_at": row["created_at"],
            "verified_at": row["verified_at"],
        }

    def listing(self, person_id: str, organisation_id: str) -> dict:
        with self.engine.connect() as conn:
            membership = self._membership(conn, person_id, organisation_id)
            rows = conn.execute(
                text(
                    f"SELECT * FROM {self._t(conn, 'webhook_endpoint')} WHERE organisation_id = :o"
                    + ("" if membership["role"] in MANAGERS else " AND created_by = :p")
                    + " ORDER BY created_at"
                ),
                {"o": organisation_id, "p": person_id},
            ).mappings()
            endpoints = [self._view(conn, dict(r), person_id) for r in rows]
            used = conn.scalar(
                text(f"SELECT count(*) FROM {self._t(conn, 'webhook_endpoint')} WHERE organisation_id = :o"),
                {"o": organisation_id},
            )
            allowed = self._allowance(conn, organisation_id)
            return {"endpoints": endpoints, "limit": allowed, "used": used}

    def _allowance(self, conn, organisation_id) -> int:
        access = self.accounts.access(organisation_id, conn)
        if plan_limits(access)["watches"] == 0:
            return 0
        return int(((access.get("tier") or {}).get("allowance") or {}).get("webhook_endpoints", 0))

    def _watch_ids(self, conn, person_id, organisation_id, watch_ids) -> list[str]:
        if not isinstance(watch_ids, list) or not watch_ids or len(watch_ids) > 50:
            raise AccountError("invalid_input", 400, "Choose the monitors this endpoint receives.")
        found = dict(
            conn.execute(
                text(
                    f"SELECT id, filters FROM {self._t(conn, 'watch')} WHERE id = ANY(:ids)"
                    " AND organisation_id = :o AND (owner_person_id = :p OR visibility = 'organisation')"
                    # Held until this write ends: an edit that drops withdrawals at the same moment
                    # waits, and is then refused for the endpoint this write attached (KW-M11-03).
                    " ORDER BY id FOR SHARE"
                ),
                {"ids": [w for w in watch_ids if isinstance(w, str)], "o": organisation_id, "p": person_id},
            ).all()
        )
        if set(found) != set(watch_ids):
            raise AccountError("invalid_input", 400, "One of those monitors isn't available.")
        if not all(hears_withdrawals(filters) for filters in found.values()):
            raise AccountError("withdrawal_required", 409, WITHDRAWAL_REQUIRED)
        return sorted(found)

    def create(self, person_id: str, organisation_id: str, data: dict, context=None) -> dict:
        try:
            url = check_url(data.get("url"))
        except Refused as refused:
            raise AccountError("invalid_input", 400, str(refused)) from None
        description = " ".join(str(data.get("description") or "").split())[:200] or None
        secret = "whsec_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        sealed = self.sealer.seal(secret)
        with self.engine.begin() as conn:
            self._membership(conn, person_id, organisation_id, lock=True)
            allowed = self._allowance(conn, organisation_id)
            used = conn.scalar(
                text(f"SELECT count(*) FROM {self._t(conn, 'webhook_endpoint')} WHERE organisation_id = :o"),
                {"o": organisation_id},
            )
            if used >= allowed:
                raise AccountError(
                    "limit_reached",
                    409,
                    "Webhooks come with paid plans. See Plan and limits."
                    if not allowed
                    else f"Your plan includes {allowed} webhook endpoints.",
                )
            watches = self._watch_ids(conn, person_id, organisation_id, data.get("watch_ids"))
            endpoint_id = new_id("whe")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'webhook_endpoint')} (id, organisation_id, created_by, url, description)"
                    " VALUES (:id, :o, :p, :url, :d)"
                ),
                {"id": endpoint_id, "o": organisation_id, "p": person_id, "url": url, "d": description},
            )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'webhook_key')} (endpoint_id, kid, secret_sealed) VALUES (:e, '1', :s)"
                ),
                {"e": endpoint_id, "s": sealed},
            )
            self._attach(conn, person_id, endpoint_id, watches)
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "webhook.created",
                organisation=organisation_id,
                target=("webhook_endpoint", endpoint_id),
                context=context,
            )
        verification = self.verify(person_id, organisation_id, endpoint_id)
        return {
            "endpoint": verification["endpoint"],
            "secret": secret,
            "verification": verification["result"],
        }

    def _attach(self, conn, person_id, endpoint_id, watches) -> bool:
        """Attach these monitors and no others, of those this person can see: another member's private
        monitor on the endpoint is not theirs to take off, or to be told of. One that stays attached keeps its row, and with it its
        consent and its generation; one detached and attached again is a new attachment, without consent.
        One paused at the cutover is attached anew, as choosing it again always did. Says whether anything
        changed: the endpoint's revision then moves on (F19)."""
        table = self._t(conn, "webhook_endpoint_watch")
        changed = conn.execute(
            text(
                f"DELETE FROM {table} WHERE endpoint_id = :e AND (watch_id <> ALL(:keep) OR paused_at IS NOT NULL)"
                f" AND watch_id IN (SELECT id FROM {self._t(conn, 'watch')} WHERE owner_person_id = :p"
                " OR visibility = 'organisation')"
            ),
            {"e": endpoint_id, "keep": list(watches), "p": person_id},
        ).rowcount
        for watch_id in watches:
            changed += conn.execute(
                text(
                    f"INSERT INTO {table} (endpoint_id, watch_id) VALUES (:e, :w)"
                    " ON CONFLICT (endpoint_id, watch_id) DO NOTHING"
                ),
                {"e": endpoint_id, "w": watch_id},
            ).rowcount
        return bool(changed)

    def _consent(self, conn, person_id, organisation_id, row, wanted) -> bool:
        """Allow these attached monitors' reviewed references to this address, and no others'. A consent
        that stands is left as it is; one given now is bound to the address and the monitor as they are,
        under a generation of its own; one taken back gets a new generation too, so nothing queued under
        it is sent if it is given again. Says whether anything changed (F19)."""
        if not isinstance(wanted, list) or not all(isinstance(w, str) for w in wanted) or len(wanted) > 50:
            raise AccountError(
                "invalid_input", 400, "Choose the monitors whose references this endpoint receives."
            )
        table = self._t(conn, "webhook_endpoint_watch")
        attached = {
            r.watch_id: r
            for r in conn.execute(
                text(
                    f"SELECT x.watch_id, x.allow_reference_events, w.revision, w.filters,"
                    " (w.owner_person_id = :p OR w.visibility = 'organisation') AS mine"
                    f" FROM {table} x JOIN {self._t(conn, 'watch')} w ON w.id = x.watch_id"
                    " WHERE x.endpoint_id = :e AND w.organisation_id = :o FOR UPDATE OF x"
                ),
                {"e": row["id"], "o": organisation_id, "p": person_id},
            )
        }
        if not set(wanted) <= {watch for watch, r in attached.items() if r.mine}:
            raise AccountError("invalid_input", 400, "One of those monitors isn't attached to this endpoint.")
        if not all(set((attached[w].filters or {}).get("type") or ()) & set(OPT_IN) for w in wanted):
            raise AccountError("references_not_listed", 409, REFERENCES_NOT_LISTED)
        standing = {watch for watch, _ in _consents(conn, self.accounts, row["id"])}
        changed = False
        for watch_id, held in attached.items():
            if watch_id in wanted and watch_id not in standing:
                changed = True
                conn.execute(
                    text(
                        f"UPDATE {table} SET allow_reference_events = true, consent_generation = DEFAULT,"
                        " consented_url_revision = :u, consented_url_hash = :h, consented_watch_revision = :r"
                        " WHERE endpoint_id = :e AND watch_id = :w"
                    ),
                    {"u": row["url_revision"], "h": url_hash(row["url"]), "r": held.revision,
                     "e": row["id"], "w": watch_id},
                )  # fmt: skip
            # A colleague's private monitor is not shown to this person, so its consent is not theirs to
            # take back by leaving it out (KR-ORG-01).
            elif watch_id not in wanted and held.allow_reference_events and held.mine:
                changed = True
                conn.execute(text(_WITHDRAW_CONSENT.format(table=table) + " AND watch_id = :w"),
                             {"e": row["id"], "w": watch_id})  # fmt: skip
        return changed

    def update(self, person_id, organisation_id, endpoint_id, data, context=None) -> dict:
        reverify = False
        with self.engine.begin() as conn:
            row = self._endpoint(conn, person_id, organisation_id, endpoint_id, lock=True)
            if data.get("revision") is not None and data["revision"] != row["revision"]:
                raise AccountError(
                    "revision_conflict", 409, "This endpoint changed meanwhile. Reload and try again."
                )
            changes, moved_on = {}, False
            if "url" in data:
                try:
                    url = check_url(data["url"])
                except Refused as refused:
                    raise AccountError("invalid_input", 400, str(refused)) from None
                if url != row["url"]:
                    if "reference_watch_ids" in data:
                        raise AccountError("invalid_input", 400, ADDRESS_FIRST)
                    changes |= {"url": url, "state": "pending_verification", "verified_at": None}
                    reverify = True
                    # Consent was given for the address it named: none of it reaches another, whether or
                    # not that one is verified. Only this raises url_revision.
                    conn.execute(
                        text(_WITHDRAW_CONSENT.format(table=self._t(conn, "webhook_endpoint_watch"))),
                        {"e": endpoint_id},
                    )
            if "description" in data:
                changes["description"] = " ".join(str(data["description"] or "").split())[:200] or None
            if "watch_ids" in data:
                chosen = self._watch_ids(conn, person_id, organisation_id, data["watch_ids"])
                moved_on = self._attach(conn, person_id, endpoint_id, chosen)
            if "reference_watch_ids" in data:
                consent = self._consent(conn, person_id, organisation_id, row, data["reference_watch_ids"])
                moved_on = consent or moved_on
            # What it receives and may be sent is part of it: a tab opened before may not write over that,
            # or delete it, unseen (F19).
            if changes or moved_on:
                assignments = "".join(f"{k} = :{k}, " for k in changes)
                moved = ", url_revision = url_revision + 1" if "url" in changes else ""
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'webhook_endpoint')} SET {assignments}revision = revision + 1{moved}"
                        ", updated_at = statement_timestamp() WHERE id = :id"
                    ),
                    changes | {"id": endpoint_id},
                )
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "webhook.updated",
                organisation=organisation_id,
                target=("webhook_endpoint", endpoint_id),
                context=context,
            )
        if reverify:
            return self.verify(person_id, organisation_id, endpoint_id)["endpoint"]
        return self.get(person_id, organisation_id, endpoint_id)

    def get(self, person_id, organisation_id, endpoint_id) -> dict:
        with self.engine.connect() as conn:
            return self._view(conn, self._endpoint(conn, person_id, organisation_id, endpoint_id), person_id)

    def delete(self, person_id, organisation_id, endpoint_id, context=None, *, revision=None) -> None:
        """``revision``: the one the person confirmed; one changed since is not what they agreed to (R12)."""
        with self.engine.begin() as conn:
            row = self._endpoint(conn, person_id, organisation_id, endpoint_id, lock=True)
            if revision not in (None, row["revision"]):
                raise AccountError(
                    "revision_conflict",
                    409,
                    "This endpoint changed since you opened this. Look at it again before you delete it.",
                )
            conn.execute(
                text(f"DELETE FROM {self._t(conn, 'webhook_endpoint')} WHERE id = :e"), {"e": endpoint_id}
            )
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "webhook.deleted",
                organisation=organisation_id,
                target=("webhook_endpoint", endpoint_id),
                context=context,
            )

    def rotate(self, person_id, organisation_id, endpoint_id, context=None) -> dict:
        """A new secret, shown once; the old one keeps signing for 24 hours beside it."""
        secret = "whsec_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        sealed = self.sealer.seal(secret)
        with self.engine.begin() as conn:
            self._endpoint(conn, person_id, organisation_id, endpoint_id, lock=True)
            keys = self._t(conn, "webhook_key")
            conn.execute(
                text(f"DELETE FROM {keys} WHERE endpoint_id = :e AND retires_at IS NOT NULL"),
                {"e": endpoint_id},
            )
            kid = conn.scalar(
                text(f"SELECT max(kid::int) FROM {keys} WHERE endpoint_id = :e"), {"e": endpoint_id}
            )
            conn.execute(
                text(f"UPDATE {keys} SET retires_at = :r WHERE endpoint_id = :e AND retires_at IS NULL"),
                {"e": endpoint_id, "r": datetime.now(UTC) + OVERLAP},
            )
            conn.execute(
                text(f"INSERT INTO {keys} (endpoint_id, kid, secret_sealed) VALUES (:e, :k, :s)"),
                {"e": endpoint_id, "k": str((kid or 0) + 1), "s": sealed},
            )
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "webhook.rotated",
                organisation=organisation_id,
                target=("webhook_endpoint", endpoint_id),
                context=context,
            )
            return {
                "endpoint": self._view(
                    conn, self._endpoint(conn, person_id, organisation_id, endpoint_id), person_id
                ),
                "secret": secret,
            }

    def _keys(self, conn, endpoint_id) -> list[tuple[str, str]]:
        rows = conn.execute(
            text(
                f"SELECT kid, secret_sealed FROM {self._t(conn, 'webhook_key')} WHERE endpoint_id = :e"
                " AND (retires_at IS NULL OR retires_at > statement_timestamp()) ORDER BY kid::int DESC"
            ),
            {"e": endpoint_id},
        ).all()
        return [(kid, self.sealer.open(sealed)) for kid, sealed in rows]

    def _limited(self, conn, row, column_start, column_count, per_hour, message):
        now = datetime.now(UTC)
        start, count = row[column_start], row[column_count]
        if start is None or now - start > timedelta(hours=1):
            start, count = now, 0
        if count >= per_hour:
            raise AccountError("rate_limited", 429, message)
        conn.execute(
            text(
                f"UPDATE {self._t(conn, 'webhook_endpoint')} SET {column_start} = :s, {column_count} = :c WHERE id = :e"
            ),
            {"s": start, "c": count + 1, "e": row["id"]},
        )

    def verify(self, person_id, organisation_id, endpoint_id) -> dict:
        """The challenge handshake: the endpoint must answer 2xx with the same challenge."""
        with self.engine.begin() as conn:
            row = self._endpoint(conn, person_id, organisation_id, endpoint_id, lock=True)
            self._limited(
                conn,
                row,
                "verification_window_start",
                "verification_attempts",
                VERIFY_PER_HOUR,
                "Up to 5 verification attempts an hour. Try again later.",
            )
            keys = self._keys(conn, endpoint_id)
        challenge = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        delivery = "verification"
        body = _envelope("endpoint.verification", delivery, endpoint_id=endpoint_id, challenge=challenge)
        outcome = self.sender.post(row["url"], body, signature_headers(body, keys, delivery))
        answered = None
        if outcome.status is not None and 200 <= outcome.status < 300:
            try:
                answered = json.loads(outcome.body).get("challenge")
            except (ValueError, AttributeError):
                answered = None
        ok = answered == challenge
        if ok:
            error = None
        elif outcome.status is not None and 200 <= outcome.status < 300:
            error = 'The endpoint answered, but its body was not {"challenge": "<the challenge we sent>"}.'
        else:
            error = outcome.error or _status_error(outcome.status)
        with self.engine.begin() as conn:
            if ok:
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'webhook_endpoint')} SET state = 'active', verified_at ="
                        " statement_timestamp(), consecutive_failures = 0, first_failure_at = NULL, last_error = NULL,"
                        " revision = revision + 1 WHERE id = :e"
                    ),
                    {"e": endpoint_id},
                )
            else:
                conn.execute(
                    text(f"UPDATE {self._t(conn, 'webhook_endpoint')} SET last_error = :err WHERE id = :e"),
                    {"e": endpoint_id, "err": error[:300]},
                )
            view = self._view(conn, self._endpoint(conn, person_id, organisation_id, endpoint_id), person_id)
        return {"endpoint": view, "result": {"verified": ok, "status": outcome.status, "error": error}}

    def test(self, person_id, organisation_id, endpoint_id, context=None) -> dict:
        """A signed endpoint.test event, sent now within TEST_TIMEOUT; nothing is retried. Each is in the
        organisation's audit log, which is what the limits count, so every instance sees the same."""
        with self.engine.begin() as conn:
            row = self._endpoint(conn, person_id, organisation_id, endpoint_id)
            self._within_test_limits(conn, organisation_id, endpoint_id)
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "webhook.tested",
                organisation=organisation_id,
                target=("webhook_endpoint", endpoint_id),
                context=context,
            )
            keys = self._keys(conn, endpoint_id)
        delivery = "test_" + secrets.token_hex(8)
        body = _envelope("endpoint.test", delivery, endpoint_id=endpoint_id)
        outcome = self.sender.post(row["url"], body, signature_headers(body, keys, delivery), TEST_TIMEOUT)
        ok = outcome.status is not None and 200 <= outcome.status < 300
        return {
            "delivered": ok,
            "status": outcome.status,
            "error": None if ok else (outcome.error or _status_error(outcome.status)),
        }

    def _within_test_limits(self, conn, organisation_id, endpoint_id) -> None:
        """Refuses a test beyond TESTS_PER_ENDPOINT to this endpoint, or TESTS_PER_ORGANISATION from its
        organisation, over a rolling hour; Retry-After says when room returns. The lock settles the count
        between requests that arrive together, on any instance."""
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"webhook-test:{organisation_id}"},
        )
        sent = conn.execute(
            text(
                f"SELECT target_id, EXTRACT(EPOCH FROM at + interval '1 hour' - statement_timestamp()) AS frees_in"
                f" FROM {self._t(conn, 'audit_event')} WHERE organisation_id = :o AND action = 'webhook.tested'"
                " AND at > statement_timestamp() - interval '1 hour'"
            ),
            {"o": organisation_id},
        ).all()
        waits = []
        for counted, limit in (
            ([r for r in sent if r.target_id == endpoint_id], TESTS_PER_ENDPOINT),
            (sent, TESTS_PER_ORGANISATION),
        ):
            if len(counted) >= limit:
                # Room returns once enough of the oldest have left the window.
                waits.append(sorted(float(r.frees_in) for r in counted)[len(counted) - limit])
        if waits:
            wait = max(1, math.ceil(max(waits)))
            minutes = math.ceil(wait / 60)
            raise AccountError(
                "rate_limited",
                429,
                f"Up to {TESTS_PER_ENDPOINT} tests an hour to an endpoint, and {TESTS_PER_ORGANISATION} from an"
                f" organisation. Try again in about {minutes} minute{'' if minutes == 1 else 's'}.",
                retry_after=wait,
            )

    def deliveries(self, person_id, organisation_id, endpoint_id) -> dict:
        with self.engine.connect() as conn:
            self._endpoint(conn, person_id, organisation_id, endpoint_id)
            events = self.accounts.namespace.qualified(conn, "changes", "change_event")
            rows = conn.execute(
                text(
                    f"SELECT d.id, d.event_id, d.event_revision, d.state, d.attempts, d.last_status, d.last_error,"
                    f" d.replay_of, d.created_at, d.finished_at, d.next_attempt_at, e.event_type, {self._seen(conn)} AS seen"
                    f" FROM {self._t(conn, 'webhook_delivery')} d LEFT JOIN {events} e ON e.event_id = d.event_id"
                    " AND e.event_revision = d.event_revision WHERE d.endpoint_id = :e ORDER BY d.created_at DESC LIMIT 50"
                ),
                {"e": endpoint_id, "p": person_id},
            ).mappings()
            shown = [dict(r) | {"event_id": str(r["event_id"])} for r in rows]
            for r in shown:
                # What a colleague's private monitor matched is not this person's to know: that something
                # was sent, and how it went, is (F14).
                r["private"] = not r.pop("seen")
                if r["private"]:
                    r |= {"event_id": None, "event_revision": None, "event_type": None}
            return {"deliveries": shown}

    def _seen(self, conn) -> str:
        """Whether the person asking (:p) can see one of the monitors a delivery (d) is from."""
        return (
            f"EXISTS (SELECT 1 FROM {self._t(conn, 'watch')} w WHERE w.id = ANY(d.watch_ids)"
            " AND (w.owner_person_id = :p OR w.visibility = 'organisation'))"
        )

    def replay(self, person_id, organisation_id, endpoint_id, delivery_id) -> dict:
        """A new delivery of the same event; current eligibility applies when it is sent."""
        with self.engine.begin() as conn:
            row = self._endpoint(conn, person_id, organisation_id, endpoint_id, lock=True)
            if not valid(delivery_id, "whd"):
                raise AccountError("not_found", 404, "No such delivery.")
            original = (
                conn.execute(
                    text(
                        f"SELECT d.*, {self._seen(conn)} AS seen FROM {self._t(conn, 'webhook_delivery')} d"
                        " WHERE d.id = :d AND d.endpoint_id = :e"
                    ),
                    {"d": delivery_id, "e": endpoint_id, "p": person_id},
                )
                .mappings()
                .first()
            )
            if original is None:
                raise AccountError("not_found", 404, "No such delivery.")
            if not original["seen"]:
                raise AccountError("role_forbidden", 403, PRIVATE_DELIVERY)
            self._limited(
                conn, row, "replay_window_start", "replays", REPLAYS_PER_HOUR, "Up to 10 replays an hour."
            )
            replay_id = new_id("whd")
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'webhook_delivery')} (id, endpoint_id, event_id, event_revision,"
                    " watch_ids, replay_of, contributors) VALUES (:id, :e, :ev, :v, :w, :of, CAST(:c AS jsonb))"
                ),
                {
                    # A replay is sent under the consents the first delivery was queued under, if they
                    # still stand when it is sent: it never gives one.
                    "c": None if original["contributors"] is None else json.dumps(original["contributors"]),
                    "id": replay_id,
                    "e": endpoint_id,
                    "ev": original["event_id"],
                    "v": original["event_revision"],
                    "w": original["watch_ids"],
                    "of": delivery_id,
                },
            )
            return {"id": replay_id}


def _status_error(status, fallback="The endpoint did not accept the delivery.") -> str:
    if status is None:
        return fallback
    if 300 <= status < 400:
        return f"Redirects are not followed (HTTP {status})."
    return f"The endpoint answered HTTP {status}."


# ---------- the worker's delivery step ----------
def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


_WITHDRAW_CONSENT = (
    "UPDATE {table} SET allow_reference_events = false, consent_generation = DEFAULT,"
    " consented_url_revision = NULL, consented_url_hash = NULL, consented_watch_revision = NULL"
    " WHERE endpoint_id = :e AND allow_reference_events"
)


def _consents(conn, accounts: Accounts, endpoint_id: str | None = None) -> dict[tuple[str, str], dict]:
    """(monitor, endpoint) -> the consent under which that monitor's reviewed references may go to that
    endpoint now: given, for the address as it is and the monitor as it is, by an attachment that is not
    paused, within one organisation. What it returns is recorded with a delivery, and compared again
    before every attempt."""
    rows = conn.execute(
        text(
            "SELECT x.watch_id, x.endpoint_id, x.consent_generation, w.revision AS watch_revision,"
            f" e.url_revision FROM {accounts._t(conn, 'webhook_endpoint_watch')} x"
            f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = x.endpoint_id"
            f" JOIN {accounts._t(conn, 'watch')} w ON w.id = x.watch_id"
            " WHERE x.allow_reference_events AND x.paused_at IS NULL AND w.organisation_id = e.organisation_id"
            " AND x.consented_url_revision = e.url_revision AND x.consented_watch_revision = w.revision"
            " AND x.consented_url_hash = encode(sha256(convert_to(e.url, 'UTF8')), 'hex')"
            + ("" if endpoint_id is None else " AND x.endpoint_id = :e")
        ),
        {} if endpoint_id is None else {"e": endpoint_id},
    )
    return {
        (r.watch_id, r.endpoint_id): {
            "watch_id": r.watch_id,
            "watch_revision": r.watch_revision,
            "consent_generation": r.consent_generation,
            "url_revision": r.url_revision,
        }
        for r in rows
    }


def reference_consents(conn, accounts: Accounts) -> dict[tuple[str, str], dict]:
    """Every consent that stands now, for the matcher (enqueue)."""
    return _consents(conn, accounts)


def _surviving(conn, accounts: Accounts, row: dict) -> list[str]:
    """The monitors recorded with a reference's delivery whose consent is still the one it was queued
    under: the same generation, for the same address and the same monitor. One detached, edited, or
    consented anew since is not among them, whatever it allows now."""
    standing = _consents(conn, accounts, row["endpoint_id"])
    return sorted(
        c["watch_id"]
        for c in row.get("contributors") or []
        if standing.get((c.get("watch_id"), row["endpoint_id"])) == c
    )


def _standing(
    conn, accounts: Accounts, event, watch_ids: list[str], shown: dict | None = None, *, endpoint=None
) -> list[str]:
    """Check the original match and current authority together, including at the network handoff.

    An ordinary delivery belongs to one attachment and address. A new attachment cannot
    revive an old match. Reference deliveries also need their original consent generation.
    """
    if not watch_ids:
        return []
    join, binding = "", ""
    if endpoint is not None:
        join = (
            f" JOIN {accounts._t(conn, 'webhook_endpoint_watch')} x ON x.watch_id = w.id"
            " AND x.endpoint_id = :endpoint AND x.paused_at IS NULL"
            f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = x.endpoint_id"
            " AND e.organisation_id = w.organisation_id"
        )
        if event["event_type"] not in OPT_IN:
            binding = (
                " AND i.match_reasons -> 'attachments' -> e.id ="
                " jsonb_build_array(x.attachment_id, e.url_revision)"
            )
    rows = conn.execute(
        text(
            f"SELECT w.id, w.filters, w.start_revision, i.match_reasons FROM {accounts._t(conn, 'watch')} w"
            f" JOIN {accounts._t(conn, 'inbox_item')} i ON i.watch_id = w.id"
            f"{join} WHERE w.id = ANY(:w) AND i.event_id = :e AND i.event_revision = :v"
            " AND w.state = 'active' AND (w.visibility = 'organisation' OR EXISTS (SELECT 1 FROM"
            f" {accounts._t(conn, 'membership')} m WHERE m.organisation_id = w.organisation_id"
            " AND m.person_id = w.owner_person_id))" + binding
        ),
        {"w": list(watch_ids), "e": event["event_id"], "v": event["event_revision"], "endpoint": endpoint},
    )
    allowed = {
        r.id
        for r in rows
        if current_match(event, r.start_revision)
        and series.stands(conn, event, r.filters, r.match_reasons)
        and (shown is None or keyword_stands(shown, r.match_reasons))
    }
    return [w for w in watch_ids if w in allowed]


def enqueue(
    conn,
    accounts: Accounts,
    watch_id: str,
    event: dict,
    endpoints: dict[str, dict[str, list]],
    consents: dict[tuple[str, str], dict] | None = None,
) -> None:
    """Called by the matcher for each match: one delivery per endpoint per event revision. A reviewed
    reference goes only to an endpoint the matching monitor's consent covers (``consents``), and its
    delivery records that consent, so it can be checked again when it is sent."""
    reference = event["event_type"] in OPT_IN
    for endpoint_id in endpoints.get(watch_id, {}):
        contributor = (consents or {}).get((watch_id, endpoint_id)) if reference else None
        if reference and contributor is None:
            continue
        conn.execute(
            text(
                f"INSERT INTO {accounts._t(conn, 'webhook_delivery')} AS d (id, endpoint_id, event_id, event_revision,"
                " watch_ids, contributors) VALUES (:id, :e, :ev, :v, ARRAY[:w], CAST(:c AS jsonb))"
                " ON CONFLICT (endpoint_id, event_id, event_revision)"
                " WHERE replay_of IS NULL DO UPDATE SET watch_ids = ARRAY(SELECT DISTINCT unnest(d.watch_ids ||"
                " EXCLUDED.watch_ids) ORDER BY 1), contributors = CASE WHEN EXCLUDED.contributors IS NULL"
                " THEN d.contributors ELSE (SELECT jsonb_agg(DISTINCT c) FROM jsonb_array_elements("
                "coalesce(d.contributors, '[]'::jsonb) || EXCLUDED.contributors) c) END"
            ),
            {
                "id": new_id("whd"),
                "e": endpoint_id,
                "ev": event["event_id"],
                "v": event["event_revision"],
                "w": watch_id,
                "c": json.dumps([contributor]) if contributor else None,
            },
        )


# The organisation states in which monitors match, mail and deliver: not while it is suspended or deleted
# (findings 2026-11-16, item 9). An organisation without an owner keeps them for its members.
MONITORING = "('active', 'ownerless')"


def attached(conn, accounts: Accounts) -> dict[str, dict[str, list]]:
    """For each monitor, remember the attachment and address that received each match."""
    found: dict[str, dict[str, list]] = {}
    rows = conn.execute(
        text(
            f"SELECT w.watch_id, w.endpoint_id, w.attachment_id, e.url_revision FROM {accounts._t(conn, 'webhook_endpoint_watch')} w"
            f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = w.endpoint_id"
            f" JOIN {accounts._t(conn, 'organisation')} o ON o.id = e.organisation_id"
            f" WHERE e.state IN ('active', 'failing') AND o.state IN {MONITORING} AND w.paused_at IS NULL"
        )
    )
    for watch_id, endpoint_id, attachment, revision in rows:
        found.setdefault(watch_id, {})[endpoint_id] = [str(attachment), revision]
    return found


# Seconds the delivery step may spend sending in one run of the worker (whose job is stopped at 280 s,
# deployment/gcp-terraform/env/jobs.tf): room is left for the steps after it. A delivery not reached
# in time goes back to the queue for the next run.


def deliver(
    accounts: Accounts,
    hooks: Webhooks,
    mailer,
    base: str,
    now: datetime | None = None,
    limit: int = DELIVERIES_PER_RUN,
    budget: float = BUDGET,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Attempt due deliveries. Each is claimed in a short transaction, sent outside it, then
    recorded, so a slow endpoint holds no database locks. Organisations take turns: each one's oldest due
    delivery goes before any one's second, and none has more than its share of a run (M11). One delivery that fails in any way is
    recorded against it and the rest go on; once the time budget is spent, the rest wait."""
    if now is None:  # by the clock that said when each is due: this machine's may be a moment behind it
        with accounts.engine.connect() as conn:
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    started = clock()
    counts = {"delivered": 0, "failed": 0, "withheld": 0, "abandoned": 0}
    with accounts.engine.begin() as conn:
        table = accounts._t(conn, "webhook_delivery")
        accounts._require_instance(conn)
        counts["abandoned"] = conn.execute(
            text(
                f"UPDATE {table} SET state = 'abandoned', finished_at = :now WHERE state = 'pending'"
                " AND created_at < :cut"
            ),
            {"now": now, "cut": now - TERMINAL},
        ).rowcount
        claimed = (
            conn.execute(
                text(
                    # RETURNING keeps no order, so the turns are read back and sorted: sent in any other
                    # order, one organisation's burst could use the whole window (C13).
                    f"WITH due AS (SELECT d.id, q.turn, d.next_attempt_at AS at FROM {table} d JOIN (SELECT w.id,"
                    " row_number() OVER (PARTITION BY x.organisation_id ORDER BY w.next_attempt_at, w.id) AS turn"
                    f" FROM {table} w JOIN {accounts._t(conn, 'webhook_endpoint')} x ON x.id = w.endpoint_id"
                    " WHERE w.state = 'pending' AND w.next_attempt_at <= :now"
                    " AND x.state IN ('active', 'failing')) q ON q.id = d.id AND q.turn <= :share"
                    f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = d.endpoint_id"
                    f" JOIN {accounts._t(conn, 'organisation')} o ON o.id = e.organisation_id"
                    " WHERE d.state = 'pending' AND d.next_attempt_at <= :now AND e.state IN ('active', 'failing')"
                    # Held while its organisation is suspended or deleted (item 9); in time, abandoned.
                    f" AND o.state IN {MONITORING} ORDER BY q.turn, d.next_attempt_at, d.id"
                    " LIMIT :n FOR UPDATE OF d SKIP LOCKED), leased AS ("
                    f"UPDATE {table} t SET next_attempt_at = :lease FROM due WHERE t.id = due.id"
                    " RETURNING t.id, t.endpoint_id, due.turn, due.at) SELECT l.id, l.at, e.organisation_id FROM leased l"
                    f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = l.endpoint_id ORDER BY turn, at, l.id"
                ),
                {
                    "now": now,
                    "lease": now + timedelta(minutes=15),
                    "n": limit,
                    "share": DELIVERIES_PER_ORGANISATION,
                },
            )
        ).all()
    waiting, spent, last = [], {}, None
    for at, (delivery_id, _, organisation) in enumerate(claimed):
        tick = clock()
        if last is not None:  # what the one before took, of its organisation's time
            spent[last[0]] = spent.get(last[0], 0) + tick - last[1]
        last = None
        if tick - started > budget - TIMEOUT:
            waiting += claimed[at:]
            break
        if spent.get(organisation, 0) >= ORGANISATION_SECONDS:
            waiting.append(claimed[at])
            continue
        last = (organisation, tick)
        try:
            result = _attempt(accounts, hooks, mailer, base, delivery_id, now)
        except Exception as exc:
            if isinstance(exc, AccountError) and exc.code == "temporarily_unavailable":
                raise
            log.exception("Delivery %s failed in the worker", delivery_id)
            result = _attempt_failed(accounts, delivery_id, now)
        counts[result] = counts.get(result, 0) + 1
    if waiting:
        _release(accounts, waiting, now)
        counts["deferred"] = counts.get("deferred", 0) + len(waiting)
    return counts


def _release(accounts, waiting, now) -> None:
    """Deliveries claimed but not reached in this run: due again when they were, so the next run takes them
    in the same order, among those this run did not claim too (KR-ORG-04, KT-AP-02b)."""
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'webhook_delivery')} t SET next_attempt_at = o.due"
                " FROM unnest(CAST(:ids AS text[]), CAST(:due AS timestamptz[])) AS o(id, due)"
                " WHERE t.id = o.id AND t.state = 'pending' AND t.next_attempt_at=:lease"
            ),
            {
                "ids": [w.id for w in waiting],
                "due": [w.at for w in waiting],
                "lease": now + timedelta(minutes=15),
            },
        )


def _attempt_failed(accounts, delivery_id, now) -> str:
    """An attempt the worker itself could not complete counts as an attempt, so a delivery that always
    fails this way is retried on the usual schedule and then abandoned, not tried for ever."""
    try:
        with accounts.engine.begin() as conn:
            accounts._require_instance(conn)
            row = (
                conn.execute(
                    text(
                        f"UPDATE {accounts._t(conn, 'webhook_delivery')} SET attempts = attempts + 1,"
                        " last_error = :err WHERE id = :d AND state = 'pending' AND next_attempt_at=:lease RETURNING attempts, created_at"
                    ),
                    {
                        "d": delivery_id,
                        "lease": now + timedelta(minutes=15),
                        "err": "The delivery could not be completed; it will be tried again.",
                    },
                )
                .mappings()
                .first()
            )
            if row is None:
                return "failed"
            if row["attempts"] > len(RETRIES) or now - row["created_at"] >= TERMINAL:
                conn.execute(
                    text(
                        f"UPDATE {accounts._t(conn, 'webhook_delivery')} SET state = 'abandoned', finished_at = :now"
                        " WHERE id = :d"
                    ),
                    {"d": delivery_id, "now": now},
                )
                return "abandoned"
            conn.execute(
                text(
                    f"UPDATE {accounts._t(conn, 'webhook_delivery')} SET next_attempt_at = :next WHERE id = :d"
                ),
                {"d": delivery_id, "next": now + timedelta(seconds=RETRIES[row["attempts"] - 1])},
            )
    except Exception:
        log.exception("Delivery %s could not be recorded as failed", delivery_id)
    return "failed"


def send_notice(mailer, message, allowed: Callable[[], bool]) -> bool:
    """Revalidate a recipient right before handoff and before any mailer retry."""
    if not allowed():
        return False
    return bool(mailer.send(message, before_send=allowed))


def _attempt(accounts, hooks, mailer, base, delivery_id, now) -> str:
    with accounts.engine.connect() as conn:
        accounts._require_instance(conn)
        found = (
            conn.execute(
                text(
                    f"SELECT d.*, e.url, e.organisation_id, e.created_by, e.revision AS endpoint_revision FROM {accounts._t(conn, 'webhook_delivery')} d"
                    f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id = d.endpoint_id WHERE d.id = :d"
                ),
                {"d": delivery_id},
            )
            .mappings()
            .first()
        )
        if found is None:
            return "deferred"
        row = dict(found)
        events = accounts.namespace.qualified(conn, "changes", "change_event")
        source = (
            conn.execute(
                text(f"SELECT * FROM {events} WHERE event_id = :e AND event_revision = :v"),
                {"e": row["event_id"], "v": row["event_revision"]},
            )
            .mappings()
            .first()
        )
        # A keyed organisation's endpoint is told of withdrawals what a keyed caller is.
        keyed = accounts.keyed(row["organisation_id"], conn) if source else False
        event = (
            Feed(conn, None, base, keyed=keyed).project(dict(source), _Visibility(conn)) if source else None
        )
        keys = hooks._keys(conn, row["endpoint_id"]) if event else []
        # A reviewed reference names only the monitors whose consent is still the one it was queued under.
        reference = bool(source) and source["event_type"] in OPT_IN
        watch_ids = _surviving(conn, accounts, row) if reference else row["watch_ids"]
        if event is not None:
            watch_ids = _standing(conn, accounts, source, watch_ids, event, endpoint=row["endpoint_id"])
    if event is None or not watch_ids:
        # No longer public (SUB-06 reauthorisation), or no monitor's consent still covers it: nothing is sent.
        _finish(accounts, delivery_id, "withheld", None, None, now)
        return "withheld"
    body = _envelope("change", delivery_id, watch_ids=watch_ids, event=event)
    if len(body) > MAX_BODY:
        slim = {
            k: event[k] for k in ("event_id", "event_revision", "event_type", "feed_epoch", "committed_at")
        }
        body = _envelope("change", delivery_id, watch_ids=watch_ids, event=slim, truncated=True)
    headers = signature_headers(body, keys, delivery_id)

    # A batch lease is not permission to send. Recheck after projection/signing,
    # after DNS resolution, and before each address attempt, without holding a DB lock over I/O.
    def authorize_send() -> str:
        with accounts.engine.connect() as conn:
            accounts._require_instance(conn)
            current_source = (
                conn.execute(
                    text(f"SELECT * FROM {events} WHERE event_id = :e AND event_revision = :v"),
                    {"e": row["event_id"], "v": row["event_revision"]},
                )
                .mappings()
                .first()
            )
            current_keyed = accounts.keyed(row["organisation_id"], conn) if current_source else False
            current_event = (
                Feed(conn, None, base, keyed=current_keyed).project(dict(current_source), _Visibility(conn))
                if current_source
                else None
            )
            if current_event is None:
                return "withheld"
            current = _surviving(conn, accounts, row) if reference else row["watch_ids"]
            standing = _standing(
                conn, accounts, current_source, current, current_event, endpoint=row["endpoint_id"]
            )
            if standing != watch_ids:
                # Rebuild a changed body on the next attempt. No contributor left means no delivery.
                return "deferred" if standing else "withheld"
            if (
                not keys
                or hooks._keys(conn, row["endpoint_id"]) != keys
                or current_keyed != keyed
                or current_event != event
            ):
                return "deferred"
            allowed = conn.scalar(
                text(
                    f"SELECT 1 FROM {accounts._t(conn, 'webhook_delivery')} d"
                    f" JOIN {accounts._t(conn, 'webhook_endpoint')} e ON e.id=d.endpoint_id"
                    f" JOIN {accounts._t(conn, 'organisation')} o ON o.id=e.organisation_id"
                    " WHERE d.id=:id AND d.state='pending' AND d.next_attempt_at=:lease"
                    " AND e.id=:endpoint_id AND e.url=:url AND e.revision=:endpoint_revision"
                    " AND e.state IN ('active','failing') AND o.id=:organisation_id"
                    f" AND o.state IN {MONITORING}"
                ),
                {**row, "lease": now + timedelta(minutes=15)},
            )
            return "ok" if allowed else "deferred"

    verdict = authorize_send()
    if verdict == "withheld":
        _finish(accounts, delivery_id, "withheld", None, None, now)
        return "withheld"
    if verdict != "ok":
        return "deferred"

    aborted = {"verdict": None}

    def before_send() -> bool:
        current = authorize_send()
        if current != "ok":
            aborted["verdict"] = current
            return False
        return True

    outcome = hooks.sender.post(row["url"], body, headers, before_send=before_send)
    if getattr(outcome, "aborted", False):
        if aborted["verdict"] == "withheld":
            _finish(accounts, delivery_id, "withheld", None, None, now)
            return "withheld"
        return "deferred"
    attempts = row["attempts"] + 1
    status = outcome.status
    if status is not None and 200 <= status < 300:
        if not _finish(accounts, delivery_id, "delivered", status, None, now, attempts):
            return "deferred"
        _endpoint_succeeded(accounts, row)
        return "delivered"
    error = outcome.error or _status_error(status)
    if status == 410:
        if not _finish(
            accounts,
            delivery_id,
            "rejected",
            status,
            "The endpoint answered 410 Gone: it was disabled.",
            now,
            attempts,
        ):
            return "deferred"
        _endpoint_state(accounts, mailer, base, row, "disabled", "answered 410 Gone")
        return "failed"
    if status is not None and 400 <= status < 500 and status != 429:
        if not _finish(accounts, delivery_id, "rejected", status, error, now, attempts):
            return "deferred"
        _endpoint_failed(accounts, mailer, base, row, error, now)
        return "failed"
    if attempts > len(RETRIES) or now - row["created_at"] >= TERMINAL:
        if not _finish(accounts, delivery_id, "abandoned", status, error, now, attempts):
            return "deferred"
    else:
        delay = RETRIES[attempts - 1]
        if status == 429 and outcome.retry_after:
            delay = max(delay, min(outcome.retry_after, RETRIES[-1]))
        with accounts.engine.begin() as conn:
            accounts._require_instance(conn)
            if not conn.execute(
                text(
                    f"UPDATE {accounts._t(conn, 'webhook_delivery')} SET attempts = :a, last_status = :s, last_error = :err,"
                    " next_attempt_at = :next WHERE id = :d AND state='pending' AND next_attempt_at=:lease"
                ),
                {
                    "lease": now + timedelta(minutes=15),
                    "a": attempts,
                    "s": status,
                    "err": error[:300],
                    "next": now + timedelta(seconds=delay),
                    "d": delivery_id,
                },
            ).rowcount:
                return "deferred"
    _endpoint_failed(accounts, mailer, base, row, error, now)
    return "failed"


def _finish(accounts, delivery_id, state, status, error, now, attempts=None):
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        return conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'webhook_delivery')} SET state = :st, last_status = :s, last_error = :err,"
                " finished_at = :now, attempts = coalesce(:a, attempts) WHERE id = :d"
                " AND state='pending' AND next_attempt_at=:lease"
            ),
            {
                "st": state,
                "lease": now + timedelta(minutes=15),
                "s": status,
                "err": error and error[:300],
                "now": now,
                "a": attempts,
                "d": delivery_id,
            },
        ).rowcount


def _endpoint_succeeded(accounts, row):
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'webhook_endpoint')} SET consecutive_failures = 0, first_failure_at = NULL,"
                " last_error = NULL, state = 'active' WHERE id = :endpoint_id"
                " AND state IN ('active','failing') AND revision=:endpoint_revision"
            ),
            row,
        )


def _endpoint_failed(accounts, mailer, base, row, error, now):
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        updated = (
            conn.execute(
                text(
                    f"UPDATE {accounts._t(conn, 'webhook_endpoint')} SET consecutive_failures = consecutive_failures + 1,"
                    " first_failure_at = coalesce(first_failure_at, :now), last_error = :err WHERE id = :endpoint_id"
                    " AND revision=:endpoint_revision AND state IN ('active','failing')"
                    " RETURNING state, consecutive_failures, first_failure_at"
                ),
                {**row, "now": now, "err": error[:300]},
            )
            .mappings()
            .first()
        )
    if not updated:
        return
    if updated["consecutive_failures"] >= PAUSE_AFTER or now - updated["first_failure_at"] >= TERMINAL:
        _endpoint_state(accounts, mailer, base, row, "paused", "kept failing")
    elif updated["consecutive_failures"] >= FAILING_AFTER and updated["state"] == "active":
        with accounts.engine.begin() as conn:
            accounts._require_instance(conn)
            conn.execute(
                text(
                    f"UPDATE {accounts._t(conn, 'webhook_endpoint')} SET state = 'failing'"
                    " WHERE id=:endpoint_id AND state='active' AND revision=:endpoint_revision"
                    " AND consecutive_failures >= :threshold"
                ),
                {**row, "threshold": FAILING_AFTER},
            )


def _endpoint_state(accounts, mailer, base, row, state, why):
    with accounts.engine.begin() as conn:
        accounts._require_instance(conn)
        if not conn.execute(
            text(
                f"UPDATE {accounts._t(conn, 'webhook_endpoint')} SET state = :s, revision = revision + 1,"
                " updated_at = statement_timestamp() WHERE id = :endpoint_id"
                " AND revision=:endpoint_revision AND state IN ('active','failing')"
            ),
            {**row, "s": state},
        ).rowcount:
            return
        accounts._audit(
            conn,
            ("system", "webhooks"),
            f"webhook.{state}",
            organisation=row["organisation_id"],
            target=("webhook_endpoint", row["endpoint_id"]),
        )
    notice = accounts.notice_recipients(row["organisation_id"])
    for to in notice["to"]:
        message = mail.webhook_stopped(to, notice["organisation"], row["url"], state, why, base)
        send_notice(
            mailer,
            message,
            lambda addr=to: notice_allowed(
                accounts,
                row["organisation_id"],
                addr,
                endpoint=(row["endpoint_id"], row["endpoint_revision"] + 1, state),
            ),
        )


def notice_allowed(accounts, organisation, address, *, endpoint=None):
    """Revalidate each recipient separately after composing, just before handoff."""
    with accounts.engine.connect() as conn:
        accounts._require_instance(conn)
        if endpoint:
            endpoint_id, revision, state = endpoint
            if not conn.scalar(
                text(
                    f"SELECT 1 FROM {accounts._t(conn, 'webhook_endpoint')}"
                    " WHERE id=:e AND revision=:r AND state=:s AND organisation_id=:o"
                ),
                {"e": endpoint_id, "r": revision, "s": state, "o": organisation},
            ):
                return False
        return bool(
            conn.scalar(
                text(
                    f"SELECT 1 FROM {accounts._t(conn, 'membership')} m"
                    f" JOIN {accounts._t(conn, 'person')} p ON p.id=m.person_id"
                    f" JOIN {accounts._t(conn, 'organisation')} o ON o.id=m.organisation_id"
                    " WHERE m.role='owner' AND p.state='active' AND p.email=:email"
                    f" AND o.id=:org AND o.state IN {MONITORING}"
                ),
                {"org": organisation, "email": address},
            )
        )
