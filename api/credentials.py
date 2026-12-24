"""The credential gate for machine access (MAC-05–07): REST v1 and MCP share it.

Every request carries one bearer credential in the Authorization header: an API key
(`oa_live_…`) or an access token from the identity provider whose audience is exactly this
resource. The gate checks it, and the organisation's access, through the accounts schema's narrow
check; admits the request against the organisation's allowance; checks the credential again just
before the response starts, so a change committed meanwhile (a revoked key, a removed member, a
lapsed or narrowed access) stops it; reserves the response's bytes against the organisation's data a
day; and counts the request and its bytes for the organisation.

Data a day (MAC F11) is a byte bucket in the BUD ledger (rights.bytes, migration 0017): it holds one
day's bytes_per_day and refills continuously over 24 hours, shared by every key and app across REST
and MCP. A response's bytes (its Content-Length, or the single-response maximum when it has none) are
reserved before its first byte and settled with what was sent; a response that would go over is
refused with 429 and the seconds until enough has refilled.

Refusals use MAC-06's codes at the HTTP boundary, as RFC 9457 problem details. Only a missing or
invalid credential carries a WWW-Authenticate challenge (and insufficient_scope); a 403 never sends
anyone through sign-in again for something sign-in cannot change (N09).
"""

import asyncio
import base64
import ipaddress
import json
import logging
import math
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl

import httpx
from anyio import to_thread
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.responses import JSONResponse

from accounts import keys, limits
from api.admission import AdmissionStore, AdmissionUnavailable, client_address, network_group, pseudonym
from api.bodylimit import TooLarge as BodyTooLarge
from api.bodylimit import mcp_too_large_response
from api.emission import MAX_SINGLE_RESPONSE_BYTES
from api.reach import OutsidePlanLimited, Reach, project_reach, starter_only
from rights.bytes import ByteLedger, LedgerConflict, LedgerUnavailable, Scope

MAX_FAILED_KEYS = 120  # wrong keys an address may try in a minute on one instance
MAX_FAILING_ADDRESSES = 10_000  # how many it remembers; about 2 MB at most
FAILED_KEY_WINDOW_SECONDS = 60
# Hosts that carry many people's connections on one address (machine-access.md, Anthropic's range):
# one person's wrong key must not hold the rest back.
NEVER_HELD_BACK = (ipaddress.ip_network("160.79.104.0/21"),)
SCOPE = "corpus:read"
GRANT_CLAIM = "https://open.alvary.ai/grant"
STATUS = {
    "invalid_input": 400,
    "unavailable": 404,
    "not_found_route": 404,
    "withdrawn": 410,
    "result_too_large": 413,
    "request_too_large": 413,
    "credential_not_accepted": 400,
    "credential_required": 401,
    "invalid_credentials": 401,
    "insufficient_scope": 403,
    "entitlement_required": 403,
    "entitlement_lapsed": 403,
    "seat_limit_exceeded": 403,
    "jurisdiction_not_included": 403,
    # A project's and a key's own restrictions (projects plan, phase 7).
    "project_class_excluded": 403,
    "key_class_excluded": 403,
    "network_not_allowed": 403,
    "admin_key_not_for_reading": 403,
    "outside_project": 403,
    "account_inactive": 403,
    "organisation_suspended": 403,
    "rate_limited": 429,
    "temporarily_unavailable": 503,
    "capacity_exhausted": 503,
}
# Some hosts show only the message, so each says what to do.
DETAIL = {
    "credential_required": "Send an API key or access token: Authorization: Bearer <credential>.",
    "invalid_credentials": "This key or token is unknown, revoked or expired. Create a new key in the console.",
    "insufficient_scope": "This token does not allow reading the corpus. Connect the app again.",
    "entitlement_required": "Your organisation has no access yet. Request access in the console.",
    "entitlement_lapsed": "Your organisation's access has ended. Renew it in the console.",
    "seat_limit_exceeded": "Your organisation has more members than its plan allows. An owner can change the plan or remove members in the console.",
    "jurisdiction_not_included": "That jurisdiction is outside your plan. An owner can change the plan or its "
    "jurisdictions in the console.",
    "project_class_excluded": "This key's project doesn't allow this kind of request. A project admin can change "
    "its restrictions under Projects in the console.",
    "key_class_excluded": "This key is restricted to another kind of request (REST or MCP). Create a key "
    "without that restriction in the console.",
    "admin_key_not_for_reading": "This is an admin key: it manages the organisation and never reads the law."
    " Use an API key to read.",
    "network_not_allowed": "This key may only be used from the networks it was created for. Use it from one of "
    "them, or create a key for this one in the console.",
    "outside_project": "That jurisdiction is outside this key's project. A project admin can change the "
    "project's jurisdictions under Projects in the console.",
    "account_inactive": "This account is suspended or closed.",
    "organisation_suspended": "This organisation is suspended.",
    "rate_limited": "Too many requests. Wait for the time in Retry-After.",
    "bytes_per_day": "Your organisation's data a day is used up for now. Wait for the time in Retry-After, "
    "or keep a local copy and refresh it from the change feed.",
    # A project's own caps (projects plan, phase 6); the refusal names the project by its id.
    "project_rate": "Too many requests for this key's project: its own limit, set in the console, is reached.",
    "project_bytes_per_day": "This key's project has used up its own data a day for now (a limit set in the "
    "console). Wait for the time in Retry-After, or keep a local copy and refresh it from the change feed.",
    "temporarily_unavailable": "Access cannot be checked right now. Try again shortly.",
    "credential_not_accepted": "Send the key in the Authorization header, never in the address.",
    "unavailable": "There is no such record, or it is not public.",
    "not_found_route": "There is no such route. Every route is listed at https://open.alvary.ai/docs/api.",
    "withdrawn": "This release was withdrawn and is no longer served. Use the latest release.",
    "result_too_large": "The answer would be larger than one response may be.",
}


# What a refusal says when the plan does not include the class asked for.
NOT_INCLUDED = {
    "bulk": "Your organisation's access does not include bulk releases with full text. They are granted "
    "by agreement: write to the address on https://open.alvary.ai/docs/plans.",
}
NOT_INCLUDED_DEFAULT = "Your organisation's plan does not include this. See the console."


def class_refusal(result: dict, resource_class: str) -> tuple[str, str] | None:
    """Whether the plan, the credential's project and the key itself allow this class of request, in that
    order (projects plan, 6.7 step 2); the code and detail of the first that does not. Run on entry and
    again before the first byte (F10)."""
    if resource_class not in (result.get("tier") or {}).get("includes", []):
        return "entitlement_required", NOT_INCLUDED.get(resource_class, NOT_INCLUDED_DEFAULT)
    allowed = ((result.get("project") or {}).get("restrictions") or {}).get("classes")
    if isinstance(allowed, list) and resource_class not in allowed:
        return "project_class_excluded", DETAIL["project_class_excluded"]
    own = (result.get("key") or {}).get("classes")
    if isinstance(own, list) and resource_class not in own:
        return "key_class_excluded", DETAIL["key_class_excluded"]
    return None


def settings(result: dict) -> dict:
    """What a credential's MCP reads are told: the plan's settings, narrowed by its project's (phase 7). A
    project can hide withdrawn records' names and lower the largest part returned, never the reverse."""
    allowance = (result.get("tier") or {}).get("allowance") or {}
    restrictions = (result.get("project") or {}).get("restrictions") or {}
    not_told = "not_told" in (allowance.get("withdrawals"), restrictions.get("withdrawals"))
    sizes = [
        v
        for v in (allowance.get("anchor_text_bytes"), restrictions.get("anchor_text_bytes"))
        if isinstance(v, int) and not isinstance(v, bool) and v > 0
    ]
    return {
        "withdrawals": "not_told" if not_told else None,
        "anchor_text_bytes": min(sizes) if sizes else None,
    }


# MCP carries the same codes as a JSON-RPC error (agent-access application numbers), at the same
# HTTP status, so a host starts sign-in on the 401 exactly as for REST.
MCP_NUMBERS = {400: -32600, 401: 10001, 403: 10002, 413: 10005, 429: 10003, 503: 10004}
DAY_MINUTES = 24 * 60


def _length(message: dict) -> int | None:
    """A response's size from its start message: 0 for one without a body, its Content-Length when it
    has one, else None."""
    status = message.get("status", 200)
    if status < 200 or status in (204, 304):
        return 0
    for name, value in message.get("headers", []):
        if name.lower() == b"content-length":
            try:
                return max(0, int(value))
            except ValueError:
                return None
    return None


def _stamp(message: dict, headers: list[tuple[bytes, bytes]]) -> dict:
    """A response's start message with these headers added, each only where the answer has not set it
    already (a refusal from the app carries its own request ID)."""
    present = {name.lower() for name, _ in message.get("headers", [])}
    extra = [(name, value) for name, value in headers if name not in present]
    return {**message, "headers": [*message.get("headers", []), *extra]} if extra else message


def _stamped(send, headers: list[tuple[bytes, bytes]]):
    async def stamped(message):
        await send(_stamp(message, headers) if message["type"] == "http.response.start" else message)

    return stamped


def jsonrpc_problem(
    code: str,
    request_id: str,
    *,
    detail: str | None = None,
    challenge: str | None = None,
    retry_after: int | None = None,
    rpc_id: str | int | None = None,
    extra: dict | None = None,
) -> JSONResponse:
    status = STATUS[code]
    safe_id = rpc_id if isinstance(rpc_id, (str, int)) and not isinstance(rpc_id, bool) else None
    data = {
        **(extra or {}),
        "code": code,
        "retryable": status in (429, 503),
        "request_id": request_id,
        "schema_version": "1",
    }
    headers = {"Cache-Control": "no-store", "X-Request-ID": request_id}
    if challenge:
        headers["WWW-Authenticate"] = challenge
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
        data["retry_after_seconds"] = retry_after
    message = detail or (
        "Too many requests." if code == "rate_limited" else DETAIL.get(code, "Request refused.")
    )
    if code == "rate_limited":
        if retry_after is not None:
            unit = "second" if retry_after == 1 else "seconds"
            retry_clause = f"Retry after {retry_after} {unit}."
        else:
            retry_clause = "Retry shortly."
        message = f"{message} {retry_clause} Usage help: https://open.alvary.ai/docs/errors#rate_limited"
    body = {
        "jsonrpc": "2.0",
        "id": safe_id,
        "error": {"code": MCP_NUMBERS[status], "message": message, "data": data},
    }
    return JSONResponse(body, status_code=status, headers=headers)


def audience(request) -> str:
    """Who a continuation was issued to: the caller's organisation, or "" where no credential is used.
    A cursor is honoured only for the audience it was sealed for (API-02 addendum, M9d-1)."""
    access = getattr(request.state, "access", None) or {}
    organisation = access.get("organisation")
    if isinstance(organisation, dict):
        organisation = organisation.get("id")
    return str(organisation or "")


def problem(
    code: str,
    request_id: str,
    *,
    detail: str | None = None,
    challenge: str | None = None,
    retry_after: int | None = None,
    extra: dict | None = None,
) -> JSONResponse:
    status = STATUS[code]
    body = {
        "type": f"https://open.alvary.ai/docs/errors#{code}",
        "title": "Request refused",
        "status": status,
        "detail": detail or DETAIL.get(code, "Request refused."),
        "code": code,
        "retryable": status in (429, 503),
        "request_id": request_id,
        **(extra or {}),  # extension members, such as a merged record's (interface-budgets)
    }
    headers = {"Cache-Control": "no-store", "X-Request-ID": request_id}
    if challenge:
        headers["WWW-Authenticate"] = challenge
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
        body["retry_after_seconds"] = retry_after
    return JSONResponse(body, status_code=status, headers=headers, media_type="application/problem+json")


class TokenVerifier:
    """RS256 access tokens from the identity provider, checked against its published keys."""

    def __init__(self, issuer: str, client: httpx.Client | None = None, jwks_uri: str | None = None):
        self.issuer = issuer
        self.http = client or httpx.Client(timeout=10)
        self.jwks_uri = jwks_uri or issuer + ".well-known/jwks.json"
        self._keys: dict = {}
        self._fetched = 0.0

    def _signing_keys(self, refresh: bool = False) -> dict:
        if refresh and time.time() - self._fetched < 30:
            return self._keys  # an unknown key ID refreshes at most every 30 seconds
        if refresh or not self._keys or time.time() - self._fetched > 3600:
            response = self.http.get(self.jwks_uri)
            response.raise_for_status()
            self._keys = {
                k["kid"]: rsa.RSAPublicNumbers(_int(k["e"]), _int(k["n"])).public_key()
                for k in response.json().get("keys", [])
                if k.get("kty") == "RSA" and k.get("kid")
            }
            self._fetched = time.time()
        return self._keys

    def verify(self, token: str, resource: str) -> dict:
        """The token's claims; ValueError if invalid, PermissionError if it lacks corpus:read."""
        try:
            head, body, signature = token.split(".")
            header, claims = json.loads(_b64(head)), json.loads(_b64(body))
        except ValueError as error:
            raise ValueError("not a token") from error
        if header.get("alg") != "RS256":
            raise ValueError("unexpected algorithm")
        key = self._signing_keys().get(header.get("kid")) or self._signing_keys(refresh=True).get(
            header.get("kid")
        )
        if key is None:
            raise ValueError("unknown signing key")
        try:
            key.verify(_b64(signature), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature as error:
            raise ValueError("bad signature") from error
        audience = claims.get("aud")
        now = time.time()
        if claims.get("iss") != self.issuer or resource not in (
            audience if isinstance(audience, list) else [audience]
        ):
            raise ValueError("wrong issuer or audience")
        if float(claims.get("exp", 0)) < now - 30 or float(claims.get("nbf", 0)) > now + 30:
            raise ValueError("expired")
        if SCOPE not in str(claims.get("scope", "")).split():
            raise PermissionError("insufficient scope")
        return claims


def _b64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _int(value: str) -> int:
    return int.from_bytes(_b64(value), "big")


class FailedKeys:
    """Wrong API keys by address, so a flood of made-up keys stops costing the database a check each.

    Past the limit in a minute, that address's keys are refused unchecked until the minute is out, a
    right key from the same address too. Only keys: a made-up token fails its signature without the
    database. Per instance and in memory: a keyed hash of the network group, under a secret made at
    start, gone once its minute is out. The gate calls this on its event loop only, so there is no lock.
    """

    def __init__(
        self,
        limit: int = MAX_FAILED_KEYS,
        max_addresses: int = MAX_FAILING_ADDRESSES,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limit, self.max_addresses, self.clock = limit, max_addresses, clock
        self._secret = secrets.token_bytes(32)
        self._seen: dict[str, tuple[float, int]] = {}  # oldest minute first

    def _forget_finished(self, now: float) -> None:
        while self._seen:
            oldest = next(iter(self._seen))
            if self._seen[oldest][0] + FAILED_KEY_WINDOW_SECONDS > now:
                return
            del self._seen[oldest]

    def wait(self, group: str) -> int:
        """Seconds until this address's keys are looked at again; 0 if they are now."""
        now = self.clock()
        self._forget_finished(now)
        started, failures = self._seen.get(pseudonym(self._secret, group), (now, 0))
        return math.ceil(started + FAILED_KEY_WINDOW_SECONDS - now) if failures >= self.limit else 0

    def failed(self, group: str) -> None:
        now = self.clock()
        self._forget_finished(now)
        name = pseudonym(self._secret, group)
        if name in self._seen:
            started, failures = self._seen[name]
            self._seen[name] = (started, failures + 1)
            return
        if len(self._seen) >= self.max_addresses:
            del self._seen[next(iter(self._seen))]
        self._seen[name] = (now, 1)


@dataclass(frozen=True)
class DiscoverControl:
    capacity: int = 30
    refill_per_minute: int = 60
    concurrency: int = 4
    lease_seconds: int = 10
    shared_capacity: int = 300
    shared_refill_per_minute: int = 600
    shared_concurrency: int = 20
    hmac_secret: bytes | None = None


@dataclass(frozen=True)
class GateConfig:
    resource: str  # exact resource URL, the token audience
    resource_class: str  # "rest" or "mcp": the tier must include it; usage is counted under it
    grant_resource: str  # "api" or "mcp", as consent records it
    metadata_url: str  # this resource's protected-resource metadata (RFC 9728)
    public_paths: frozenset[str] = frozenset()
    # Paths of another class, by prefix: (("/bulk/", "bulk"),) makes bulk downloads need a tier that
    # includes bulk, and counts them as bulk.
    classes: tuple[tuple[str, str], ...] = ()
    global_concurrency: int = 512
    lease_seconds: int = 60
    jsonrpc: bool = False  # MCP: refusals as JSON-RPC errors
    # Requests outside a plan's jurisdictions also draw on this, the Starter rate (api.reach).
    outside_per_minute: int = 60
    outside_burst: int = 30
    trusted_proxies: int = 0  # as the admission class has it: which X-Forwarded-For entry is the caller
    discover_control: DiscoverControl | None = None


async def _bounded_sync(fn, *args, deadline: float | None):
    if deadline is None:
        return await to_thread.run_sync(fn, *args)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("The request deadline was reached.")
    return await asyncio.wait_for(to_thread.run_sync(fn, *args), timeout=remaining)


class CredentialGate:
    def __init__(
        self,
        app,
        *,
        config: GateConfig,
        check: Callable[[dict], dict],
        record_usage: Callable[[dict], None],
        admission: AdmissionStore | None,
        verifier: TokenVerifier | None,
        key_pepper: bytes | None = None,
        ledger: ByteLedger | None = None,
        failed_keys: FailedKeys | None = None,
    ):
        self.app, self.config = app, config
        self.failed_keys = failed_keys or FailedKeys()
        self.check, self.record_usage, self.admission, self.verifier = (
            check,
            record_usage,
            admission,
            verifier,
        )
        self.ledger = ledger
        self.pepper = key_pepper
        self.challenge = f'Bearer resource_metadata="{config.metadata_url}", scope="{SCOPE}"'
        self._discover_secret = (
            config.discover_control.hmac_secret or secrets.token_bytes(32)
            if config.discover_control is not None
            else None
        )

    def _refuse(
        self, code: str, request_id: str, *, rpc_id: str | int | None = None, **kwargs
    ) -> JSONResponse:
        if code == "credential_required":
            kwargs["challenge"] = self.challenge
        elif code == "invalid_credentials":
            kwargs["challenge"] = self.challenge + ', error="invalid_token"'
        elif code == "insufficient_scope":
            kwargs["challenge"] = (
                f'Bearer error="insufficient_scope", scope="{SCOPE}", resource_metadata="{self.config.metadata_url}"'
            )
        if self.config.jsonrpc:
            return jsonrpc_problem(code, request_id, rpc_id=rpc_id, **kwargs)
        return problem(code, request_id, **kwargs)

    def credential_request(self, token: str) -> dict:
        """What to ask the accounts check for this bearer value; raises ValueError/PermissionError."""
        if token.startswith(keys.PREFIX):
            key_id = keys.parse(token)
            if key_id is None:
                raise ValueError("malformed key")
            return {
                "kind": "key",
                "key_id": key_id,
                "secret_hash": keys.secret_hash(token, self.pepper).hex(),
            }
        if self.verifier is None:
            raise ValueError("tokens are not accepted here yet")
        claims = self.verifier.verify(token, self.config.resource)
        return {
            "kind": "grant",
            "grant_id": str(claims.get(GRANT_CLAIM, "")),
            "resource": self.config.grant_resource,
            "issuer": claims["iss"],
            "subject": str(claims.get("sub", "")),
        }

    def _from_networks(self, scope, networks) -> bool:
        """Whether the client address the edge reports lies in one of a key's networks."""
        peer = scope["client"][0] if scope.get("client") else None
        address = client_address(scope.get("headers", []), peer, self.config.trusted_proxies)
        try:
            found = ipaddress.ip_address(address) if address else None
        except ValueError:
            return False
        if found is None:
            return False
        for network in networks:
            try:
                if found in ipaddress.ip_network(network, strict=False):
                    return True
            except ValueError:
                continue
        return False

    def _caller_group(self, scope) -> str | None:
        """The network group wrong keys are counted against; None for an address never held back."""
        peer = scope["client"][0] if scope.get("client") else None
        address = client_address(scope.get("headers", []), peer, self.config.trusted_proxies)
        try:
            if address is None or any(ipaddress.ip_address(address) in net for net in NEVER_HELD_BACK):
                return None
            return network_group(address)
        except ValueError:
            return None

    def _discover_group(self, scope) -> tuple[str, str | None]:
        """Classify peer address for unauthenticated server/discover control-reserve admission."""
        peer = scope["client"][0] if scope.get("client") else None
        address = client_address(scope.get("headers", []), peer, self.config.trusted_proxies)
        if address is None:
            return ("unknown", None)
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return ("unknown", None)
        if any(parsed in net for net in NEVER_HELD_BACK):
            return ("shared", None)
        return ("group", network_group(address))

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and path.startswith(root):
            path = path[len(root) :] or "/"
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = uuid.uuid4().hex[:16]
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state.setdefault("request_started", time.monotonic())

        def req_deadline() -> float | None:
            deadline = state.get("tool_deadline")
            if self.config.jsonrpc:
                ceiling = state["request_started"] + 10.0
                return min(deadline, ceiling) if deadline is not None else ceiling
            return deadline

        if path in self.config.public_paths or scope.get("method") == "OPTIONS":
            # Public answers need no credential, and carry a request ID like every other answer.
            return await self.app(scope, receive, _stamped(send, [(b"x-request-id", request_id.encode())]))
        # A credential in the address: a parameter named as a key or a token (api_key, key, access_token,
        # token and the like), but not the change feed's own resume_token, which is no credential.
        query = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        names = {name.lower() for name, _ in query} - {"resume_token"}
        if any(name.endswith(("key", "token")) for name in names):
            return await self._refuse("credential_not_accepted", request_id)(scope, receive, send)
        if (
            scope.get("method") == "POST"
            and (path == "/mcp" or scope.get("path") == "/mcp")
            and self.config.jsonrpc
            and self.config.discover_control is not None
            and any(
                k.lower() == b"mcp-method" and v.decode("latin-1").strip() == "server/discover"
                for k, v in scope.get("headers", [])
            )
        ):
            chunks: list[bytes] = []
            try:
                while True:
                    message = await receive()
                    if message["type"] == "http.request":
                        chunks.append(message.get("body", b""))
                        if not message.get("more_body", False):
                            break
                    elif message["type"] == "http.disconnect":
                        break
            except BodyTooLarge as exc:
                return await mcp_too_large_response(request_id, exc.limit)(scope, receive, send)
            raw_body = b"".join(chunks)
            replayed = False

            async def replay_receive():
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": raw_body, "more_body": False}
                return {"type": "http.request", "body": b"", "more_body": False}

            try:
                parsed_body = json.loads(raw_body)
            except ValueError:
                parsed_body = None

            if isinstance(parsed_body, dict) and parsed_body.get("method") == "server/discover":
                raw_rpc_id = parsed_body.get("id")
                rpc_id = (
                    raw_rpc_id
                    if isinstance(raw_rpc_id, (str, int)) and not isinstance(raw_rpc_id, bool)
                    else None
                )
                stamped_send = _stamped(send, [(b"x-request-id", request_id.encode())])
                if self.admission is None:
                    return await self.app(scope, replay_receive, stamped_send)
                control = self.config.discover_control
                kind, group = self._discover_group(scope)
                if kind == "group":
                    assert group is not None and self._discover_secret is not None
                    discover_key = f"discover:{pseudonym(self._discover_secret, group).replace(':', '-')}"
                    capacity, refill, conc = control.capacity, control.refill_per_minute, control.concurrency
                elif kind == "shared":
                    discover_key = "discover:shared"
                    capacity, refill, conc = (
                        control.shared_capacity,
                        control.shared_refill_per_minute,
                        control.shared_concurrency,
                    )
                else:
                    discover_key = "discover:unknown"
                    capacity, refill, conc = control.capacity, control.refill_per_minute, control.concurrency
                admit_request = {
                    "buckets": [{"key": discover_key, "capacity": capacity, "refill_per_minute": refill}],
                    "concurrency": [
                        {"key": discover_key, "limit": conc},
                        {"key": "global:api", "limit": self.config.global_concurrency},
                    ],
                    "lease_seconds": control.lease_seconds,
                }
                try:
                    decision = await to_thread.run_sync(self.admission.admit, admit_request)
                except AdmissionUnavailable:
                    return await self._refuse("temporarily_unavailable", request_id, rpc_id=rpc_id)(
                        scope, replay_receive, send
                    )
                if not decision["admitted"]:
                    return await self._refuse(
                        "rate_limited",
                        request_id,
                        retry_after=int(decision["retry_after"]),
                        rpc_id=rpc_id,
                    )(scope, replay_receive, send)
                discover_lease = decision["lease_id"]
                try:
                    await self.app(scope, replay_receive, stamped_send)
                finally:
                    try:
                        await to_thread.run_sync(self.admission.release, discover_lease)
                    except AdmissionUnavailable:
                        pass
                return
            receive = replay_receive
        authorization = [
            v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"authorization"
        ]
        if not authorization:
            return await self._refuse("credential_required", request_id)(scope, receive, send)
        scheme, _, token = authorization[0].partition(" ")
        if len(authorization) > 1 or scheme.lower() != "bearer" or not token.strip():
            return await self._refuse("invalid_credentials", request_id)(scope, receive, send)
        token = token.strip()
        # An admin key manages an organisation (api.admin) and is never looked at here (projects plan 6.9).
        if token.startswith(keys.ADMIN_PREFIX):
            return await self._refuse("admin_key_not_for_reading", request_id)(scope, receive, send)
        caller = self._caller_group(scope) if token.startswith(keys.PREFIX) else None
        if caller is not None and (wait := self.failed_keys.wait(caller)):
            return await self._refuse("rate_limited", request_id, retry_after=wait)(scope, receive, send)
        try:
            asked = await _bounded_sync(self.credential_request, token, deadline=req_deadline())
            result = await _bounded_sync(self.check, asked, deadline=req_deadline())
        except PermissionError:
            return await self._refuse("insufficient_scope", request_id)(scope, receive, send)
        except (ValueError, KeyError):
            return await self._refuse("invalid_credentials", request_id)(scope, receive, send)
        except TimeoutError:
            return await self._refuse("temporarily_unavailable", request_id, rpc_id=state.get("jsonrpc_id"))(
                scope, receive, send
            )
        except Exception:
            logging.getLogger("open_alvary.credentials").exception("credential check failed")
            return await self._refuse("temporarily_unavailable", request_id)(scope, receive, send)
        if not result.get("ok"):
            if caller is not None and result.get("code", "invalid_credentials") == "invalid_credentials":
                self.failed_keys.failed(caller)
            return await self._refuse(result.get("code", "invalid_credentials"), request_id)(
                scope, receive, send
            )
        organisation, credential = result["organisation"], result["credential"]
        resource_class = next(
            (name for prefix, name in self.config.classes if path.startswith(prefix)),
            self.config.resource_class,
        )
        usage = {"organisation": organisation, "credential": credential, "class": resource_class}
        # Where a key may be used from (projects plan, 6.5): the client address the edge reports, as
        # failed keys are counted against.
        networks = (result.get("key") or {}).get("networks")
        if networks and not self._from_networks(scope, networks):
            await self._count({**usage, "refusal": "network_not_allowed"})
            return await self._refuse("network_not_allowed", request_id)(scope, receive, send)
        if (refused := class_refusal(result, resource_class)) is not None:
            code, detail = refused
            if code != "entitlement_required":
                await self._count({**usage, "refusal": code})
            return await self._refuse(code, request_id, detail=detail)(scope, receive, send)
        lease = None
        stamped = [(b"x-request-id", request_id.encode())]
        plan = limits.Plan.of((result.get("tier") or {}).get("allowance"))
        # The credential's project and its own caps, narrowed by the plan (projects plan, phase 6).
        project = result.get("project") or {}
        project_id = project.get("id")
        capped = limits.effective(plan, project.get("caps")) if project_id else limits.effective(plan, None)
        project_key = "prj:" + project_id.removeprefix("prj_") if project_id else None
        if self.admission is not None:
            rate, burst, concurrency = plan.rate, plan.burst, plan.concurrency
            credential_key = (
                credential.replace("key_", "key:", 1)
                if credential.startswith("key_")
                else ("grant:" + credential.removeprefix("grt_"))
            )
            bucket_key = "org:" + organisation.removeprefix("org_")
            buckets = [{"key": bucket_key, "capacity": burst, "refill_per_minute": rate}]
            gates = [{"key": bucket_key, "limit": concurrency}]
            if capped.admits:
                buckets.append(
                    {"key": project_key, "capacity": capped.burst, "refill_per_minute": capped.rate}
                )
            if capped.concurrency is not None:
                gates.append({"key": project_key, "limit": capped.concurrency})
            own = min(concurrency, capped.concurrency or concurrency)
            admit = {
                "buckets": buckets,
                "concurrency": gates
                + [
                    {"key": credential_key, "limit": max(1, math.ceil(own / 2))},
                    {"key": "global:api", "limit": self.config.global_concurrency},
                ],
                "lease_seconds": self.config.lease_seconds,
            }
            import threading

            admit_timed_out = threading.Event()

            def admit_checked():
                dec = self.admission.admit(admit)
                if admit_timed_out.is_set() and dec.get("admitted") and dec.get("lease_id"):
                    try:
                        self.admission.release(dec["lease_id"])
                    except AdmissionUnavailable:
                        pass
                return dec

            try:
                decision = await _bounded_sync(admit_checked, deadline=req_deadline())
            except TimeoutError:
                admit_timed_out.set()
                return await self._refuse(
                    "temporarily_unavailable", request_id, rpc_id=state.get("jsonrpc_id")
                )(scope, receive, send)
            except AdmissionUnavailable:
                return await self._refuse("temporarily_unavailable", request_id)(scope, receive, send)
            if not decision["admitted"]:
                await self._count({**usage, "refusal": "rate_limited"})
                # Only the project's limit refused: say so, naming the project by its id.
                blocked = {str(b) for b in decision.get("blocked") or ()}
                own_only = project_key is not None and blocked and blocked <= {project_key}
                return await self._refuse(
                    "rate_limited",
                    request_id,
                    retry_after=int(decision["retry_after"]),
                    **(
                        {
                            "detail": DETAIL["project_rate"],
                            "extra": {"limit": "project", "project_id": project_id},
                        }
                        if own_only
                        else {}
                    ),
                )(scope, receive, send)
            lease = decision["lease_id"]
            # The organisation's request allowance, as the website's data path states its own
            # (api.admission): the burst over the time it takes to refill, and what is left of it now;
            # and the project's beside it, when it caps its rate.
            policies, states = [], []
            for name, key, size, refill in (
                ("organisation", bucket_key, burst, rate),
                ("project", project_key if capped.admits else None, capped.burst, capped.rate),
            ):
                bucket = (decision.get("buckets") or {}).get(key) if key else None
                if bucket is not None:
                    window = math.ceil(60 * size / refill)
                    policies.append(f'"{name}";q={size};w={window}')
                    states.append(f'"{name}";r={int(bucket["remaining"])};t={int(bucket["reset"])}')
            if policies:
                stamped += [
                    (b"ratelimit-policy", ", ".join(policies).encode()),
                    (b"ratelimit", ", ".join(states).encode()),
                ]
        scope["state"]["access"] = {
            "organisation": organisation,
            "credential": credential,
            "scope": result.get("scope") or {},
            "tier": result.get("tier"),
            "ends_at": result.get("ends_at"),
            # The credential's project (projects plan): its id, caps and restrictions, for later phases.
            "project": result.get("project"),
            # Outside its countries a paid plan draws on the Starter rate; Starter is refused (api.reach).
            # A project with jurisdictions of its own narrows them, and refuses the rest (phase 7).
            "reach": project_reach(result)
            or Reach.of(
                result.get("scope"),
                starter_only(result.get("scope"))
                if (result.get("tier") or {}).get("id") == "starter"
                else lambda: self._outside(organisation),
            ),
            # The plan's MCP settings narrowed by the project's (phase 7).
            "settings": settings(result),
        }
        sent = {"bytes": 0, "refused": None, "status": 0, "reservation": None, "reserved": 0}
        daily = plan.bytes_per_day
        # A tier without bytes_per_day has no data a day to enforce; every published tier has one. A
        # project that caps its own adds a second scope (projects plan, phase 6).
        bytes_scopes = []
        if self.ledger is not None:
            if daily > 0:
                bytes_scopes.append(
                    Scope("org:" + organisation.removeprefix("org_"), daily, daily / DAY_MINUTES)
                )
            if capped.bytes_per_day:
                project_daily = capped.bytes_per_day
                bytes_scopes.append(Scope(project_key, project_daily, project_daily / DAY_MINUTES))

        async def refuse_inside(code: str, **kwargs):
            sent["refused"] = code
            await self._refuse(
                code,
                request_id,
                rpc_id=scope["state"].get("jsonrpc_id"),
                **kwargs,
            )(scope, receive, send)

        async def reserve(message, deadline: float | None = None) -> bool:
            """Reserve the response's bytes before its first byte; False when it was refused instead."""
            amount = _length(message)
            amount = MAX_SINGLE_RESPONSE_BYTES if amount is None else amount
            if not bytes_scopes or amount == 0:
                return True
            try:
                held = await _bounded_sync(
                    lambda: self.ledger.reserve(
                        uuid.uuid4(), amount, bytes_scopes, self.config.lease_seconds
                    ),
                    deadline=deadline,
                )
            except (LedgerUnavailable, LedgerConflict, TimeoutError):
                await refuse_inside("temporarily_unavailable")
                return False
            if not held.reserved:
                retry = max(1, int(held.retry_after or 1))
                if project_key is not None and set(held.blocked) == {project_key}:
                    await refuse_inside(
                        "rate_limited",
                        retry_after=retry,
                        detail=DETAIL["project_bytes_per_day"],
                        extra={"limit": "project", "project_id": project_id},
                    )
                else:
                    await refuse_inside("rate_limited", retry_after=retry, detail=DETAIL["bytes_per_day"])
                return False
            sent["reservation"], sent["reserved"] = held.reservation_id, amount
            try:
                started = await _bounded_sync(
                    self.ledger.begin_emission, held.reservation_id, deadline=deadline
                )
            except (LedgerUnavailable, LedgerConflict, TimeoutError):
                started = False
            if not started:
                await refuse_inside("temporarily_unavailable")
                return False
            sent["emitting"] = True
            return True

        async def still_authorised():
            # A successful check can still have narrower scope, classes or settings.
            again = await to_thread.run_sync(self.check, asked)
            return bool(again.get("ok")) and class_refusal(again, resource_class) is None and again == result

        async def guarded(message):
            if message["type"] == "http.response.start":
                deadline = req_deadline()
                # The second check (F10): stop the response if access changed during the request.
                try:
                    again = await _bounded_sync(self.check, asked, deadline=deadline)
                except Exception:
                    again = {"ok": False, "code": "temporarily_unavailable"}
                if not again.get("ok"):
                    await refuse_inside(again.get("code", "invalid_credentials"))
                    return
                if (refused := class_refusal(again, resource_class)) is not None:
                    await refuse_inside(refused[0], detail=refused[1])
                    return
                if again != result:
                    await refuse_inside("temporarily_unavailable")
                    return
                if not await reserve(message, deadline=deadline):
                    return
                scope["state"]["final_access_check"] = still_authorised
                sent["status"] = message["status"]
                message = _stamp(message, stamped)
            elif message["type"] == "http.response.body":
                if sent["refused"] or scope["state"].get("transport_refused"):
                    if scope["state"].get("transport_refused") and not sent["refused"]:
                        sent["refused"] = scope["state"].get("refusal") or "temporarily_unavailable"
                    return
                sent["bytes"] += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, guarded)
        finally:
            if scope["state"].get("transport_refused"):
                sent["refused"] = scope["state"].get("refusal") or "temporarily_unavailable"
                sent["bytes"] = 0
            if sent["reservation"] is not None:
                await self._settle(sent)
            if lease is not None:
                try:
                    await to_thread.run_sync(self.admission.release, lease)
                except AdmissionUnavailable:
                    pass  # the lease expires on its own
            # A route's own refusal: over a limit (429), or one it names (v1: outside Starter's country).
            refusal = (
                sent["refused"]
                or scope["state"].get("refusal")
                or ("rate_limited" if sent["status"] == 429 else None)
            )
            await self._count({**usage, **({"refusal": refusal} if refusal else {"bytes": sent["bytes"]})})

    def _outside(self, organisation: str) -> None:
        """Admit one request outside the plan's countries at the Starter rate (called from a worker
        thread by the route); raises OutsidePlanLimited, or AdmissionUnavailable."""
        if self.admission is None:
            return
        decision = self.admission.admit(
            {
                "buckets": [
                    {
                        "key": "outside:" + organisation.removeprefix("org_"),
                        "capacity": self.config.outside_burst,
                        "refill_per_minute": self.config.outside_per_minute,
                    }
                ],
                "concurrency": [],
                "lease_seconds": self.config.lease_seconds,
            }
        )
        if not decision["admitted"]:
            raise OutsidePlanLimited(int(decision["retry_after"]))

    async def _settle(self, sent: dict) -> None:
        """Settle a reservation with the bytes handed to transport. A reservation refused before its
        first byte (begin_emission failed) is unsent and released. One already emitting whose body an
        outer transport guard refused settles at zero: none of its bytes reached transport."""
        reservation = sent["reservation"]
        try:
            if sent["refused"] and not sent["bytes"]:
                if sent.get("emitting"):
                    await to_thread.run_sync(self.ledger.settle, reservation, 0, "refused:0")
                else:
                    await to_thread.run_sync(self.ledger.release, reservation)
                return
            used = min(sent["bytes"], sent["reserved"])
            await to_thread.run_sync(self.ledger.settle, reservation, used, f"sent:{used}")
        except (LedgerUnavailable, LedgerConflict):
            # The reservation stays charged; the maintenance reconciler settles it conservatively.
            logging.getLogger("open_alvary.credentials").warning("byte reservation not settled")

    async def _count(self, entry: dict) -> None:
        try:
            await to_thread.run_sync(self.record_usage, entry)
        except Exception:
            logging.getLogger("open_alvary.credentials").warning("usage not recorded")
