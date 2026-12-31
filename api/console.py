"""The developer console's back end (MAC-08, MAC-10), on the website's origin under /console.

    /console/auth/start      begin a sign-in, fresh sign-in or second factor at the provider
    /console/auth/callback   finish it, or a link, in the browser that started it, within 10 minutes
    /console/auth/sign-out   end this session
    /console/api/v1/...      the console API (machine-access-contracts, "Console endpoints")
    /console/...             the console's page, which reads the address itself

Sign-in is OpenID Connect (authorization code with PKCE, confidential client) against the identity
provider (Auth0, D1). The ID token comes straight from the provider's token endpoint over TLS, so
its claims are checked without a local signature check (OpenID Connect Core 3.1.3.7), as the
workbench does. People are found by the provider's issuer and subject, never by email.

Sessions are random tokens kept hashed in the accounts schema; the cookie is HttpOnly, Secure
outside loopback, SameSite=Lax (the provider's redirect back is a cross-site navigation) and
limited to /console. Every change needs the session's CSRF token and, when the browser sends one,
our own Origin. Changes to the person (sign-in methods, every session, export, closing the account)
need a sign-in within the last 10 minutes (MAC-08); organisation changes ask only the role (the owner,
2026-12-09: as Anthropic's console). Those times come only from signing in with a method the person already had, by when the provider says it really
happened. Adding a method is itself a sensitive action, started as a change (POST
/console/api/v1/me/identities/link), and records nothing about the session (F08).

A development sign-in exists for a local trial only: it must be switched on explicitly
(ALVARY_CONSOLE_DEV_LOGIN=1) and answers only on a loopback address from a loopback client.
"""

import base64
import functools
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from anyio import CancelScope, CapacityLimiter, to_thread
from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from accounts import billing as billing_module
from accounts import mail, policies, privacy, roles
from accounts.assistant import Allowance, public_usage
from accounts.store import AccountError, Accounts, Context, about_answers
from api.admission import client_address
from api.ask.service import JURISDICTIONS, Assistant
from changes.routes import site_origin
from changes.watches import Watches
from changes.webhooks import Webhooks, svix_valid

SESSION_COOKIE = "oa_console"
FLOW_COOKIE = "oa_console_flow"
FRESH = timedelta(minutes=10)
PROVIDER_SESSION_SECONDS = 30 * 86400  # the longest the provider remembers a sign-in
CLOCK_SKEW_SECONDS = 60
REGISTRATION_EMAILS_AN_HOUR = 30
ENDPOINT_SENDS = 4  # verifications and tests to developers' endpoints at once, on threads of their own
NOT_JSON = object()  # a request body that is not JSON at all
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
RETURN = re.compile(r"^/(?:console(/[A-Za-z0-9/_?=&%.-]*)?|ask)$")
LINKED = "/console/security"  # where adding a sign-in method comes back to
EMAIL = re.compile(r"[^\s@<>\"']{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}")
# Provider connections offered at launch (D24); Microsoft waits for its MAC-16 check.
CONNECTIONS = {"google": "google-oauth2", "email": "email"}
METHODS = {"google-oauth2": "google", "email": "email"}
MFA_POLICY = "http://schemas.openid.net/pape/policies/2007/06/multi-factor"
DEV_ISSUER = "https://dev-login.invalid/"


@dataclass(frozen=True)
class ConsoleConfig:
    issuer: str  # with its trailing slash, as the provider writes it in tokens
    client_id: str
    client_secret: str
    base_url: str

    @classmethod
    def from_environment(cls) -> "ConsoleConfig | None":
        client = os.environ.get("ALVARY_CONSOLE_CLIENT_ID")
        if not client:
            return None
        return cls(
            issuer=os.environ["ALVARY_CONSOLE_ISSUER"].rstrip("/") + "/",
            client_id=client,
            client_secret=os.environ["ALVARY_CONSOLE_CLIENT_SECRET"],
            base_url=os.environ["ALVARY_CONSOLE_BASE_URL"].rstrip("/"),
        )

    @property
    def redirect_uri(self) -> str:
        return f"{self.base_url}/console/auth/callback"


class Provider:
    def __init__(self, config: ConsoleConfig, client: httpx.Client | None = None):
        self.config = config
        self.http = client or httpx.Client(timeout=15)
        self._discovery: dict | None = None

    def discovery(self) -> dict:
        if self._discovery is None:
            response = self.http.get(f"{self.config.issuer}.well-known/openid-configuration")
            response.raise_for_status()
            self._discovery = response.json()
        return self._discovery

    def logout_url(self) -> str:
        """Where signing out sends the browser: the provider's logout (Auth0's /v2/logout) ends the
        provider's own session too, so "Continue as …" no longer hands the next person on this computer
        the account, and it comes back to the console's sign-in page, an address the console application
        lists as an allowed logout URL (deployment/auth0/configure.py). It does not end a session the person
        has with Google or another identity provider behind it."""
        query = {"client_id": self.config.client_id, "returnTo": f"{self.config.base_url}/console/sign-in"}
        return f"{self.config.issuer}v2/logout?{urlencode(query)}"

    def authorize_url(
        self, flow: dict, purpose: str, method: str | None, login_hint: str | None = None
    ) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).rstrip(b"=")
        query = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": "openid email profile",
            "state": flow["state"],
            "nonce": flow["nonce"],
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
        }
        if method:
            query["connection"] = CONNECTIONS[method]
        if login_hint:
            query["login_hint"] = login_hint  # "Continue as …": the provider pre-fills the account
        if purpose == "sign_in":
            query["max_age"] = str(PROVIDER_SESSION_SECONDS)  # the ID token then says when it happened
        else:
            query["prompt"] = "login"  # a fresh sign-in, never the provider's remembered session
            query["max_age"] = "0"  # the same, in the form that makes the ID token say when it happened
        if purpose == "second_factor":
            query["acr_values"] = MFA_POLICY
        return f"{self.discovery()['authorization_endpoint']}?{urlencode(query)}"

    def finish(self, code: str, flow: dict) -> dict:
        """Exchange the code; the checked ID token claims."""
        response = self.http.post(
            self.discovery()["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.config.redirect_uri,
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "code_verifier": flow["verifier"],
            },
        )
        if response.status_code != 200:
            raise AccountError("sign_in_refused", 401, "The sign-in service refused the sign-in. Try again.")
        claims = _claims(response.json().get("id_token", ""))
        audience = claims.get("aud")
        if (
            claims.get("iss") != self.config.issuer
            or self.config.client_id not in (audience if isinstance(audience, list) else [audience])
            or float(claims.get("exp", 0)) < time.time()
            or claims.get("nonce") != flow["nonce"]
            or not claims.get("sub")
        ):
            raise AccountError("sign_in_refused", 401, "The sign-in could not be verified. Try again.")
        # The request above went to the provider through the browser, so what it asked is checked here:
        # a flow that asked for a fresh sign-in comes back with one made since it began.
        if (
            flow["purpose"] != "sign_in"
            and signed_in_at(claims) < flow["created_at"].timestamp() - CLOCK_SKEW_SECONDS
        ):
            raise AccountError("sign_in_refused", 401, "The sign-in could not be verified. Try again.")
        return claims


def signed_in_at(claims: dict) -> float:
    """When the person really signed in at the provider (auth_time), or 0 if the token doesn't say."""
    moment = claims.get("auth_time")
    return float(moment) if isinstance(moment, int | float) and not isinstance(moment, bool) else 0.0


def _claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        raise AccountError("sign_in_refused", 401, "The sign-in could not be verified. Try again.") from error


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_hs256(payload: dict, secret: bytes) -> str:
    head = _b64e(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64e(json.dumps(payload).encode())
    return f"{head}.{body}.{_b64e(hmac.new(secret, f'{head}.{body}'.encode(), hashlib.sha256).digest())}"


def verify_hs256(token: str, secret: bytes) -> dict | None:
    """The payload of a token signed with the shared secret and not expired, or None."""
    try:
        head, body, signature = token.split(".")
        header = json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        given = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
    except ValueError:
        return None
    expected = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    if header.get("alg") != "HS256" or not hmac.compare_digest(expected, given):
        return None
    if not isinstance(payload, dict) or float(payload.get("exp", 0)) < time.time():
        return None
    return payload


def is_loopback(request: Request) -> bool:
    host = (request.url.hostname or "").lower()
    client = request.client.host if request.client else ""
    return host in LOOPBACK and client in LOOPBACK | {"testclient"}


def network_prefix(address: str | None) -> str | None:
    """IPv4 /24 or IPv6 /48: enough to recognise a network in the audit log, never a person's address."""
    try:
        parsed = ipaddress.ip_address(address or "")
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is None:
            return str(ipaddress.ip_network(f"{parsed}/48", strict=False))
        parsed = parsed.ipv4_mapped
    return str(ipaddress.ip_network(f"{parsed}/24", strict=False))


def client_family(user_agent: str) -> str:
    ua = user_agent or ""
    for marker, family in (
        ("Edg/", "Edge"),
        ("Firefox/", "Firefox"),
        ("Chrome/", "Chrome"),
        ("Safari/", "Safari"),
        ("curl/", "curl"),
    ):
        if marker in ua:
            return family
    return "Other"


class AnswerStream(StreamingResponse):
    """An answer sent as it is written. When the reader stops it or leaves, the server only drops what it was
    sending; this ends the answer there and then, so that no more is paid for and what it used is counted."""

    def __init__(self, events, **kwargs):
        super().__init__(events, **kwargs)
        self.events = events

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await to_thread.run_sync(self.events.close)


def create_console_app(
    accounts: Accounts,
    provider: Provider | None,
    *,
    frontend: Path | None = None,
    trusted_proxies: int = 0,
    dev_login: bool = False,
    consent_secret: bytes | None = None,
    mailer: mail.Mailer | None = None,
    countries: Callable[[], list[dict]] | None = None,
    billing: billing_module.Billing | None = None,
    assistant: Assistant | None = None,
) -> FastAPI:
    """``consent_secret`` is shared with the provider's post-login step, which signs the hand-off
    to the approval page and verifies our answer (MAC-07). ``countries`` lists the countries with
    published material, to choose a plan's countries from. ``billing`` is Stripe's (accounts.billing),
    from the environment when not given: off until STRIPE_SECRET_KEY is set. ``assistant`` answers /ask, off
    until ALVARY_ASK is."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    base_url = provider.config.base_url if provider else None
    mailer = mailer or mail.Mailer.from_environment()
    site = base_url or "https://open.alvary.ai"
    operator_email = os.getenv("ALVARY_OPERATOR_EMAIL", "hello@ruhu.ai")
    billing = billing or billing_module.from_environment(
        accounts, lambda what, details: mailer.send(mail.billing_alert(operator_email, what, details))
    )
    registrations = mail.Allowance(REGISTRATION_EMAILS_AN_HOUR)

    def later(response: Response, *messages: mail.Message) -> Response:
        """Send after the response: the change is committed, and nothing waits for the mail."""
        tasks = BackgroundTasks()
        for message in messages:
            tasks.add_task(mailer.send, message)
        response.background = tasks
        return response

    def registered(response: Response, kind: str, country: str | None) -> Response:
        """Tell the operator that a new organisation has registered (within the hour's allowance)."""
        if not registrations.take():
            return response
        return later(response, mail.registration_for_operator(operator_email, kind, country))

    def context(request: Request) -> Context:
        peer = request.client.host if request.client else None
        address = client_address(list(request.scope.get("headers", [])), peer, trusted_proxies)
        return Context(
            network_prefix(address),
            client_family(request.headers.get("user-agent", "")),
            request.state.request_id,
        )

    def secure(request: Request) -> bool:
        return not is_loopback(request)

    def set_session(response: Response, request: Request, token: str) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=30 * 86400,
            path="/console",
            httponly=True,
            secure=secure(request),
            samesite="lax",
        )

    def error(request: Request, status: int, code: str, message: str, **extra) -> JSONResponse:
        body = {"error": {"code": code, "message": message, "request_id": request.state.request_id, **extra}}
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:16]
        response = await call_next(request)
        path = request.url.path.removeprefix(request.scope.get("root_path", ""))
        if path.startswith(("/api/", "/auth/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(AccountError)
    async def account_error(request: Request, exc: AccountError):
        if exc.retry_after is None:
            return error(request, exc.status, exc.code, exc.message)
        answer = error(request, exc.status, exc.code, exc.message, retry_after_seconds=exc.retry_after)
        answer.headers["Retry-After"] = str(exc.retry_after)
        return answer

    # ---------- sign-in ----------
    @app.get("/auth/start")
    def start(
        request: Request,
        purpose: str = "sign_in",
        method: str | None = None,
        return_to: str = "/console",
        login_hint: str | None = None,
    ):
        # A link is not started here: a top-level GET can come from any site (link_method).
        if purpose not in ("sign_in", "reauthenticate", "second_factor") or (
            method is not None and method not in CONNECTIONS
        ):
            return RedirectResponse("/console/sign-in?error=invalid", status_code=303)
        if not RETURN.match(return_to) or len(return_to) > 500:
            return_to = "/console"
        session = request.cookies.get(SESSION_COOKIE)
        if purpose != "sign_in" and not accounts.resume(session or ""):
            return RedirectResponse("/console/sign-in?error=signed_out", status_code=303)
        if provider is None:
            if dev_login and is_loopback(request):
                query = urlencode({"purpose": purpose, "return_to": return_to})
                return RedirectResponse(f"/console/auth/dev?{query}", status_code=303)
            return RedirectResponse("/console/sign-in?error=unavailable", status_code=303)
        flow = accounts.begin_flow(purpose, return_to, session if purpose != "sign_in" else None)
        response = RedirectResponse(
            provider.authorize_url(
                flow, purpose, method, login_hint if login_hint and EMAIL.fullmatch(login_hint) else None
            ),
            status_code=303,
        )
        set_flow(response, request, flow)
        return response

    def set_flow(response: Response, request: Request, flow: dict) -> None:
        response.set_cookie(
            FLOW_COOKIE,
            flow["browser"],
            max_age=600,
            path="/console/auth",
            httponly=True,
            secure=secure(request),
            samesite="lax",
        )

    @app.get("/auth/callback")
    def callback(request: Request, state: str = "", code: str = ""):
        if provider is None:
            return RedirectResponse("/console/sign-in?error=unavailable", status_code=303)
        flow = accounts.take_flow(state, request.cookies.get(FLOW_COOKIE, ""))
        if flow is None:
            return _back(request, "expired")
        if request.query_params.get("error") or not code:
            reason = re.sub(r"[^a-z_]", "", str(request.query_params.get("error", "")).lower())[:40]
            failed(request, flow, reason or "cancelled")
            return _back(request, "cancelled")
        claims: dict = {}
        method = None
        try:
            claims = provider.finish(code, flow)
            connection = claims["sub"].split("|", 1)[0]
            method = METHODS.get(connection)
            if (
                method is None
                or claims.get("email_verified") not in (True, "true")
                or not claims.get("email")
            ):
                raise AccountError("method_not_supported", 403, "Sign in with Google or an email code.")
            mfa = "mfa" in (claims.get("amr") or [])
            return _complete(
                request,
                flow,
                provider.config.issuer,
                claims["sub"],
                method,
                claims["email"],
                mfa,
                signed_in_at(claims),
            )
        except AccountError as refused:
            failed(request, flow, refused.code, claims.get("sub"), method)
            return _back(request, refused.code)

    def failed(request, flow, code: str, subject: str | None = None, method: str | None = None) -> None:
        person = accounts.person_for_identity(provider.config.issuer, subject) if subject else None
        accounts.sign_in_failed(code, flow["purpose"], person, method, context(request))

    def _complete(request, flow, issuer, subject, method, email, mfa, signed_at) -> Response:
        ctx = context(request)
        notices: list[mail.Message] = []
        purpose = flow["purpose"]
        if purpose == "sign_in":
            signed = accounts.sign_in(
                issuer=issuer, subject=subject, method=method, email=email, label=email, context=ctx
            )
            # A session is as fresh as the sign-in behind it. The provider may answer from a sign-in it
            # remembers, which keeps its age here and, once older than the window, no second factor.
            token, _ = accounts.create_session(
                signed["id"],
                second_factor=mfa and time.time() - signed_at <= FRESH.total_seconds(),
                authenticated_at=datetime.fromtimestamp(signed_at, UTC),
                client_family=ctx.client_family,
                network_prefix=ctx.network_prefix,
            )
            person = accounts.person(signed["id"])
            needs_welcome = person["policies_pending"] or not accounts.organisations(signed["id"])
            # Someone who came to ask a question goes back to it once their account is set up.
            welcome = "/console/welcome" + ("?return_to=%2Fask" if flow["return_to"] == "/ask" else "")
            response = RedirectResponse(welcome if needs_welcome else flow["return_to"], status_code=303)
            set_session(response, request, token)
        else:
            token = request.cookies.get(SESSION_COOKIE, "")
            session = accounts.resume(token)
            if (
                session is None
                or flow["session_hash"] is None
                or bytes(flow["session_hash"]) != hashlib.sha256(token.encode()).digest()
            ):
                raise AccountError("signed_out", 401, "Your session ended. Sign in again.")
            if purpose == "link":
                # A method being added proves nothing about who holds this session: the session's
                # times stay as they are.
                if accounts.link_identity(
                    session["person_id"],
                    issuer=issuer,
                    subject=subject,
                    method=method,
                    label=email,
                    context=ctx,
                ):
                    notices.append(
                        mail.sign_in_changed(
                            accounts.person(session["person_id"])["email"], True, method, site
                        )
                    )
            else:
                if not accounts.linked_before(session["person_id"], issuer, subject, flow["created_at"]):
                    raise AccountError(
                        "wrong_account", 403, "That is a different account. Use the one you signed in with."
                    )
                if purpose == "second_factor" and not mfa:
                    raise AccountError("second_factor_required", 403, "The second factor was not completed.")
                accounts.refresh_session(token, second_factor=mfa)
            response = RedirectResponse(flow["return_to"], status_code=303)
        response.delete_cookie(FLOW_COOKIE, path="/console/auth")
        return later(response, *notices)

    def _back(request: Request, code: str) -> Response:
        response = RedirectResponse(f"/console/sign-in?error={code}", status_code=303)
        response.delete_cookie(FLOW_COOKIE, path="/console/auth")
        return response

    @app.get("/auth/dev")
    def dev(
        request: Request, purpose: str = "sign_in", return_to: str = "/console", email: str = "", mfa: int = 0
    ):
        """Local trial only: a sign-in without the provider, refused anywhere but loopback."""
        if not (dev_login and is_loopback(request)):
            return Response(status_code=404)
        if not email:
            safe_return = escape(return_to if RETURN.match(return_to) else "/console")
            return Response(
                "<!doctype html><title>Development sign-in</title><form>"
                f'<input type="hidden" name="purpose" value="{escape(purpose)}">'
                f'<input type="hidden" name="return_to" value="{safe_return}">'
                '<p><label>Email <input name="email" type="email" required></label></p>'
                '<p><label><input name="mfa" type="checkbox" value="1"> Second factor</label></p>'
                "<button>Sign in</button></form>",
                media_type="text/html",
                headers={"Content-Security-Policy": "default-src 'none'; form-action 'self'"},
            )
        flow = {
            "purpose": purpose if purpose in ("sign_in", "reauthenticate", "second_factor") else "sign_in",
            "return_to": return_to if RETURN.match(return_to) else "/console",
            "created_at": datetime.now(UTC),
        }
        if flow["purpose"] != "sign_in":
            token = request.cookies.get(SESSION_COOKIE, "")
            flow["session_hash"] = hashlib.sha256(token.encode()).digest()
        try:
            return _complete(
                request, flow, DEV_ISSUER, "dev|" + email.lower(), "email", email, bool(mfa), time.time()
            )
        except AccountError as refused:
            return _back(request, refused.code)

    @app.post("/auth/sign-out")
    def sign_out(request: Request):
        guard(request, write=True)
        accounts.end_session(request.cookies.get(SESSION_COOKIE, ""))
        # Then the provider's session (findings 2026-11-16, item 10); with no provider, the sign-in page.
        response = JSONResponse({"next": provider.logout_url() if provider else "/console/sign-in"})
        response.delete_cookie(SESSION_COOKIE, path="/console")
        return response

    # ---------- session checks ----------
    def guard(request: Request, *, write: bool = False) -> dict:
        session = accounts.resume(request.cookies.get(SESSION_COOKIE, ""))
        if session is None:
            raise AccountError("credential_required", 401, "Sign in to continue.")
        if write:
            origin = request.headers.get("origin")
            if origin and base_url and origin != base_url and not is_loopback(request):
                raise AccountError("forbidden_origin", 403, "This request came from another site.")
            sent = request.headers.get("x-csrf-token", "")
            if not secrets.compare_digest(sent.encode(), session["csrf"].encode()):
                raise AccountError("csrf_failed", 403, "Reload the page and try again.")
        return session

    def fresh(session: dict) -> None:
        """MAC-08, for changes to the person (sign-in methods, every session, export, closing the account): a
        sign-in within 10 minutes. Organisation changes ask nothing more than being signed in with the role
        (the owner, 2026-12-09: as Anthropic's console; keys, members, projects, webhooks and billing)."""
        if session["now"] - session["authenticated_at"] > FRESH:
            raise AccountError("reauthentication_required", 401, "Sign in again to confirm it's you.")

    # A request's JSON is read on the event loop (json_sent), and the handler then runs on a worker thread:
    # every handler here talks to the database, and one that did so on the event loop held up every other
    # request of the process while it waited (findings, 2026-11-19). The body is judged (body) where the
    # handler asks, after its session checks, as when it was read there.
    async def json_sent(request: Request) -> object:
        try:
            return await request.json()
        except ValueError:
            return NOT_JSON

    def body(sent: object) -> dict:
        if sent is NOT_JSON or not isinstance(sent, dict):
            raise AccountError("invalid_input", 400, "Send a JSON object.")
        return sent

    def expected(request: Request) -> int:
        """The revision a change was made from (If-Match: "3"), so that one made meanwhile is never lost."""
        given = re.fullmatch(r'"([1-9][0-9]{0,8})"', request.headers.get("if-match", ""))
        if not given:
            raise AccountError(
                "precondition_required", 428, "Send the revision you are changing in If-Match."
            )
        return int(given[1])

    # ---------- you ----------
    @app.get("/api/v1/me")
    def me(request: Request):
        session = guard(request)
        person_id = session["person_id"]
        person = accounts.person(person_id)
        return {
            "person": {
                k: person[k]
                for k in (
                    "id",
                    "email",
                    "display_name",
                    "describes",
                    "works_in",
                    "second_factor",
                    "created_at",
                )
            },
            "policies": {
                "pending": person["policies_pending"],
                "current": policies.CURRENT,
                "paths": policies.PATHS,
            },
            "organisations": accounts.organisations(person_id),
            "invitations": accounts.invitations_for(person_id),
            "csrf": session["csrf"],
            "fresh_until": session["authenticated_at"] + FRESH,
            "second_factor_until": session["second_factor_at"] and session["second_factor_at"] + FRESH,
            "dev_login": provider is None and dev_login,
        }

    @app.patch("/api/v1/me")
    def update_me(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        accounts.update_profile(session["person_id"], body(sent).get("display_name", ""), context(request))
        return Response(status_code=204)

    @app.put("/api/v1/me/about")
    def about_me(request: Request, sent: object = Depends(json_sent)):
        """What best describes the person and the country they mainly work in, both optional."""
        session = guard(request, write=True)
        data = body(sent)
        accounts.set_about(session["person_id"], data.get("describes"), data.get("works_in"))
        return Response(status_code=204)

    @app.post("/api/v1/me/policies")
    def accept(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        accounts.accept_policies(session["person_id"], body(sent).get("versions") or {}, context(request))
        return Response(status_code=204)

    @app.post("/api/v1/me/welcome")
    def welcome(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        about = about_answers(data.get("describes"), data.get("works_in"))  # refused before anything is made
        organisation, made = accounts.first_organisation(
            session["person_id"],
            data.get("display_name", ""),
            data.get("organisation_name", ""),
            context(request),
        )
        if any(about):
            accounts.set_about(session["person_id"], *about)
        answer = JSONResponse({"organisation": organisation})
        return registered(answer, "individual", None) if made else answer

    @app.get("/api/v1/me/identities")
    def identities(request: Request):
        return {"identities": accounts.identities(guard(request)["person_id"])}

    @app.post("/api/v1/me/identities/link")
    def link_method(request: Request, sent: object = Depends(json_sent)):
        """F08: start adding a sign-in method, bound to this session; where the browser goes next. It is a
        change, with the session's CSRF token and our own Origin, so no other site can start one. It asks
        what a sensitive change asks, as a new method can answer for every organisation of the person, and
        a session that is not fresh gets the same refusal: the page steps up, then asks again."""
        session = guard(request, write=True)
        method = body(sent).get("method")
        if not isinstance(method, str) or method not in CONNECTIONS:
            raise AccountError("invalid_input", 400, "Choose Google or an email code.")
        fresh(session)
        if provider is None:
            if dev_login and is_loopback(request):
                query = urlencode({"purpose": "link", "return_to": LINKED})
                return {"redirect": f"/console/auth/dev?{query}"}
            raise AccountError("unavailable", 503, "Sign-in isn't available right now. Try again later.")
        flow = accounts.begin_flow("link", LINKED, request.cookies.get(SESSION_COOKIE))
        response = JSONResponse({"redirect": provider.authorize_url(flow, "link", method)})
        set_flow(response, request, flow)
        return response

    @app.delete("/api/v1/me/identities/{identity_id}")
    def unlink(request: Request, identity_id: str):
        session = guard(request, write=True)
        fresh(session)
        method = next(
            (i["method"] for i in accounts.identities(session["person_id"]) if i["id"] == identity_id), ""
        )
        accounts.unlink_identity(session["person_id"], identity_id, context(request))
        return later(
            Response(status_code=204),
            mail.sign_in_changed(accounts.person(session["person_id"])["email"], False, method, site),
        )

    @app.get("/api/v1/me/sessions")
    def sessions(request: Request):
        return {"sessions": accounts.sessions(guard(request)["person_id"])}

    @app.post("/api/v1/me/sessions/revoke-all")
    def revoke_all(request: Request):
        session = guard(request, write=True)
        # It ends every session of the person, this one too: a cookie taken from one browser must not sign
        # the person out of the others, so it asks what any change to the person asks.
        fresh(session)
        accounts.end_all_sessions(session["person_id"], context(request))
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, path="/console")
        return response

    # ---------- your data: export and deletion (MAC-14) ----------
    def attachment(data: dict, name: str) -> Response:
        # A download can list the days Ask was used. Counts and model fees stay in the ledger.
        if "assistant_usage" in data:
            data["assistant_usage"] = [
                {key: row[key] for key in ("organisation_id", "day") if key in row}
                for row in data["assistant_usage"]
            ]
        return Response(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{name}-{time.strftime("%Y-%m-%d")}.json"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/v1/me/export")
    def export_me(request: Request):
        session = guard(request, write=True)
        fresh(session)
        return attachment(privacy.export_person(accounts, session["person_id"]), "open-alvary-account")

    @app.get("/api/v1/me/deletion")
    def deletion_check(request: Request):
        return privacy.deletion_check(accounts, guard(request)["person_id"])

    @app.post("/api/v1/me/delete")
    def delete_me(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        # Closing an account also deletes the organisations where the person is the only member.
        fresh(session)
        me = accounts.person(session["person_id"])
        if str(data.get("confirm", "")).strip().lower() != me["email"].lower():
            return error(request, 400, "invalid_input", "Type your email address to confirm.")
        closed = privacy.close_account(accounts, session["person_id"], context(request), billing)
        response = later(
            JSONResponse({"deleted": True}),
            mail.account_deleted(closed["email"], [o["name"] for o in closed["deleted_organisations"]], site),
        )
        response.delete_cookie(SESSION_COOKIE, path="/console")
        return response

    @app.post("/api/v1/organisations/{organisation_id}/export")
    def export_organisation(request: Request, organisation_id: str):
        session = guard(request, write=True)
        return attachment(
            privacy.export_organisation(accounts, session["person_id"], organisation_id),
            "open-alvary-organisation",
        )

    # ---------- organisations ----------
    @app.post("/api/v1/organisations")
    def create_organisation(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        organisation = accounts.create_organisation(
            session["person_id"],
            data.get("name", ""),
            data.get("kind", "other"),
            data.get("country"),
            context(request),
        )
        answer = JSONResponse({"id": organisation}, status_code=201)
        return registered(answer, data.get("kind", "other"), data.get("country"))

    @app.get("/api/v1/organisations/{organisation_id}")
    def organisation(request: Request, organisation_id: str):
        return accounts.organisation(guard(request)["person_id"], organisation_id)

    @app.patch("/api/v1/organisations/{organisation_id}")
    def update_organisation(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        accounts.update_organisation(
            session["person_id"], organisation_id, expected(request), data, context(request)
        )
        return Response(status_code=204)

    @app.delete("/api/v1/organisations/{organisation_id}")
    def delete_organisation(request: Request, organisation_id: str):
        session = guard(request, write=True)
        accounts.delete_organisation(session["person_id"], organisation_id, context(request), billing)
        return Response(status_code=204)

    # ---------- access ----------
    @app.get("/api/v1/organisations/{organisation_id}/access")
    def access(request: Request, organisation_id: str):
        return accounts.access_details(guard(request)["person_id"], organisation_id)

    @app.post("/api/v1/organisations/{organisation_id}/access-requests")
    def request_access(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        request_id = accounts.request_access(session["person_id"], organisation_id, data, context(request))
        notice = accounts.notice_recipients(organisation_id, request_id)
        plan = next((t["name"] for t in accounts.tiers() if t["id"] == data.get("tier")), None)
        return later(
            JSONResponse({"id": request_id}, status_code=201),
            *(mail.request_received(to, notice["organisation"], site, plan) for to in notice["to"]),
            mail.request_for_operator(
                operator_email, notice["organisation"], bool(data.get("reduced")), site, plan
            ),
        )

    @app.post("/api/v1/organisations/{organisation_id}/access-requests/{request_id}/withdraw")
    def withdraw(request: Request, organisation_id: str, request_id: str):
        session = guard(request, write=True)
        accounts.withdraw_request(session["person_id"], organisation_id, request_id, context(request))
        return Response(status_code=204)

    @app.post("/api/v1/organisations/{organisation_id}/access/end")
    def end_access(request: Request, organisation_id: str):
        session = guard(request, write=True)
        accounts.end_access(session["person_id"], organisation_id, context(request))
        return Response(status_code=204)

    @app.post("/api/v1/organisations/{organisation_id}/access/countries")
    def change_countries(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        accounts.change_countries(
            session["person_id"], organisation_id, data.get("jurisdictions"), context(request)
        )
        return Response(status_code=204)

    # ---------- paying for a plan (stripe-billing §5) ----------
    @app.get("/api/v1/organisations/{organisation_id}/billing")
    def billing_status(request: Request, organisation_id: str):
        return billing.status(guard(request)["person_id"], organisation_id)

    @app.get("/api/v1/organisations/{organisation_id}/billing/prices")
    def billing_prices(request: Request, organisation_id: str):
        return billing.prices(guard(request)["person_id"], organisation_id)

    @app.post("/api/v1/organisations/{organisation_id}/billing/checkout")
    def billing_checkout(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        return billing.start_checkout(
            session["person_id"], organisation_id, data, site=site, context=context(request)
        )

    @app.post("/api/v1/organisations/{organisation_id}/billing/portal")
    def billing_portal(request: Request, organisation_id: str):
        session = guard(request, write=True)
        return billing.open_portal(session["person_id"], organisation_id, site=site)

    @app.post("/api/v1/organisations/{organisation_id}/billing/invoice")
    def billing_invoice(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        sent_invoice = billing.request_invoice(
            session["person_id"], organisation_id, data, context=context(request)
        )
        return JSONResponse(jsonable_encoder(sent_invoice), status_code=201)

    @app.post("/api/v1/organisations/{organisation_id}/billing/invoice/cancel")
    def billing_invoice_cancel(request: Request, organisation_id: str):
        session = guard(request, write=True)
        billing.cancel_invoice(session["person_id"], organisation_id, context=context(request))
        return Response(status_code=204)

    async def raw_sent(request: Request) -> bytes:
        return await request.body()

    @app.post("/billing/webhooks/stripe")
    def stripe_webhook(request: Request, raw: bytes = Depends(raw_sent)):
        """Stripe's, signed: no cookie, no CSRF token (stripe-billing §5, §6)."""
        status, answer = billing.handle_webhook(raw, request.headers.get("stripe-signature", ""))
        return JSONResponse(answer, status_code=status)

    @app.get("/api/v1/tiers")
    def tiers(request: Request):
        guard(request)
        # The published plans only: plans granted by agreement (pilot, partner, sovereign) are never
        # listed; an organisation holding one sees its name with its access.
        return {"tiers": accounts.tiers(published_only=True)}

    @app.get("/api/v1/countries")
    def country_list(request: Request):
        guard(request)
        return {"countries": countries() if countries else []}

    # ---------- projects (projects plan, phase 4) ----------
    @app.get("/api/v1/organisations/{organisation_id}/projects")
    def list_projects(request: Request, organisation_id: str):
        return {"projects": accounts.list_projects(guard(request)["person_id"], organisation_id)}

    @app.post("/api/v1/organisations/{organisation_id}/projects")
    def create_project(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        made = accounts.create_project(
            session["person_id"], organisation_id, data.get("name"), context(request)
        )
        return JSONResponse({"id": made}, status_code=201)

    @app.patch("/api/v1/organisations/{organisation_id}/projects/{project_id}")
    def rename_project(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        data = body(sent)
        if set(data) != {"name"}:
            raise AccountError("invalid_input", 400, "Only a project's name can change here.")
        accounts.rename_project(
            session["person_id"],
            organisation_id,
            project_id,
            expected(request),
            data["name"],
            context(request),
        )
        return Response(status_code=204)

    @app.put("/api/v1/organisations/{organisation_id}/projects/{project_id}/restrictions")
    def set_project_restrictions(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        data = body(sent)
        if set(data) != {"restrictions"}:
            raise AccountError("invalid_input", 400, "Send the project's restrictions as restrictions.")
        return {
            "restrictions": accounts.set_project_restrictions(
                session["person_id"],
                organisation_id,
                project_id,
                expected(request),
                data["restrictions"],
                context(request),
            )
        }

    @app.put("/api/v1/organisations/{organisation_id}/projects/{project_id}/limits")
    def set_project_limits(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        data = body(sent)
        if set(data) != {"caps"}:
            raise AccountError("invalid_input", 400, "Send the project's limits as caps.")
        return {
            "limits": accounts.set_project_limits(
                session["person_id"],
                organisation_id,
                project_id,
                expected(request),
                data["caps"],
                context(request),
            )
        }

    @app.post("/api/v1/organisations/{organisation_id}/projects/{project_id}/archive")
    def archive_project(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        body(sent)
        return accounts.archive_project(
            session["person_id"], organisation_id, project_id, expected(request), context(request)
        )

    # ---------- project members (projects plan, phase 5) ----------
    member_path = "/api/v1/organisations/{organisation_id}/projects/{project_id}/members"

    @app.get(member_path)
    def project_members(request: Request, organisation_id: str, project_id: str):
        return {"members": accounts.project_members(guard(request)["person_id"], organisation_id, project_id)}

    @app.put(member_path + "/{membership_id}")
    def set_project_member(
        request: Request,
        organisation_id: str,
        project_id: str,
        membership_id: str,
        sent: object = Depends(json_sent),
    ):
        session = guard(request, write=True)
        data = body(sent)
        accounts.set_project_member(
            session["person_id"],
            organisation_id,
            project_id,
            membership_id,
            data.get("role"),
            context(request),
        )
        return Response(status_code=204)

    @app.delete(member_path + "/{membership_id}")
    def remove_project_member(request: Request, organisation_id: str, project_id: str, membership_id: str):
        session = guard(request, write=True)
        accounts.remove_project_member(
            session["person_id"], organisation_id, project_id, membership_id, context(request)
        )
        return Response(status_code=204)

    # ---------- keys ----------
    @app.get("/api/v1/organisations/{organisation_id}/keys")
    def list_keys(request: Request, organisation_id: str, project: str | None = None):
        return {"keys": accounts.list_keys(guard(request)["person_id"], organisation_id, project)}

    @app.post("/api/v1/organisations/{organisation_id}/keys")
    def create_key(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        created = accounts.create_key(
            session["person_id"],
            organisation_id,
            kind=data.get("kind", "personal"),
            name=data.get("name", ""),
            days=data.get("days", 90),
            project_id=data.get("project_id") or None,
            classes=data.get("classes"),
            networks=data.get("networks"),
            context=context(request),
        )
        return JSONResponse(json.loads(json.dumps(created, default=str)), status_code=201)

    @app.post("/api/v1/organisations/{organisation_id}/keys/{key_id}/rotate")
    def rotate_key(request: Request, organisation_id: str, key_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        created = accounts.rotate_key(
            session["person_id"],
            organisation_id,
            key_id,
            overlap_hours=data.get("overlap_hours", 24),
            context=context(request),
        )
        return JSONResponse(json.loads(json.dumps(created, default=str)), status_code=201)

    @app.post("/api/v1/organisations/{organisation_id}/keys/{key_id}/revoke")
    def revoke_key(request: Request, organisation_id: str, key_id: str):
        session = guard(request, write=True)
        accounts.revoke_key(session["person_id"], organisation_id, key_id, context(request))
        return Response(status_code=204)

    # Delete (owner, 2026-12-14): revokes a working key first, then takes it off the list.
    @app.delete("/api/v1/organisations/{organisation_id}/keys/{key_id}")
    def delete_key(request: Request, organisation_id: str, key_id: str):
        session = guard(request, write=True)
        accounts.delete_key(session["person_id"], organisation_id, key_id, context(request))
        return Response(status_code=204)

    # ---------- admin keys (projects plan 6.9, phase 8) ----------
    @app.get("/api/v1/organisations/{organisation_id}/admin-keys")
    def list_admin_keys(request: Request, organisation_id: str):
        return {"admin_keys": accounts.list_admin_keys(guard(request)["person_id"], organisation_id)}

    @app.post("/api/v1/organisations/{organisation_id}/admin-keys")
    def create_admin_key(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        # It manages the whole organisation's projects and keys: owners only.
        session = guard(request, write=True)
        data = body(sent)
        created = accounts.create_admin_key(
            session["person_id"],
            organisation_id,
            data.get("name", ""),
            data.get("days", 90),
            context(request),
        )
        return JSONResponse(json.loads(json.dumps(created, default=str)), status_code=201)

    @app.post("/api/v1/organisations/{organisation_id}/admin-keys/{key_id}/revoke")
    def revoke_admin_key(request: Request, organisation_id: str, key_id: str):
        session = guard(request, write=True)
        accounts.revoke_admin_key(session["person_id"], organisation_id, key_id, context(request))
        return Response(status_code=204)

    @app.delete("/api/v1/organisations/{organisation_id}/admin-keys/{key_id}")
    def delete_admin_key(request: Request, organisation_id: str, key_id: str):
        session = guard(request, write=True)
        accounts.delete_admin_key(session["person_id"], organisation_id, key_id, context(request))
        return Response(status_code=204)

    # ---------- connected apps ----------
    @app.get("/api/v1/organisations/{organisation_id}/clients")
    def clients(request: Request, organisation_id: str, project: str | None = None):
        return {"clients": accounts.list_grants(guard(request)["person_id"], organisation_id, project)}

    @app.post("/api/v1/organisations/{organisation_id}/clients/{grant_id}/revoke")
    def revoke_client(request: Request, organisation_id: str, grant_id: str):
        session = guard(request, write=True)
        accounts.revoke_grant(session["person_id"], organisation_id, grant_id, context(request))
        return Response(status_code=204)

    # ---------- members ----------
    @app.get("/api/v1/organisations/{organisation_id}/members")
    def members(request: Request, organisation_id: str):
        return accounts.members(guard(request)["person_id"], organisation_id)

    @app.post("/api/v1/organisations/{organisation_id}/invitations")
    def invite(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        invitation = accounts.invite(
            session["person_id"],
            organisation_id,
            data.get("email", ""),
            data.get("role", ""),
            context(request),
        )
        sent = accounts.invitation_notice(invitation)
        return later(
            JSONResponse({"id": invitation}, status_code=201),
            mail.invitation(sent["email"], sent["organisation"], sent["inviter"], sent["role"], site),
        )

    @app.delete("/api/v1/organisations/{organisation_id}/invitations/{invitation_id}")
    def revoke_invitation(request: Request, organisation_id: str, invitation_id: str):
        session = guard(request, write=True)
        accounts.revoke_invitation(session["person_id"], organisation_id, invitation_id, context(request))
        return Response(status_code=204)

    @app.post("/api/v1/invitations/{invitation_id}/accept")
    def accept_invitation(request: Request, invitation_id: str):
        session = guard(request, write=True)
        return {
            "organisation": accounts.accept_invitation(session["person_id"], invitation_id, context(request))
        }

    @app.patch("/api/v1/organisations/{organisation_id}/members/{membership_id}")
    def change_role(
        request: Request, organisation_id: str, membership_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        data = body(sent)
        accounts.change_role(
            session["person_id"], organisation_id, membership_id, data.get("role", ""), context(request)
        )
        return Response(status_code=204)

    @app.delete("/api/v1/organisations/{organisation_id}/members/{membership_id}")
    def remove_member(request: Request, organisation_id: str, membership_id: str):
        session = guard(request, write=True)
        accounts.remove_member(session["person_id"], organisation_id, membership_id, context(request))
        return Response(status_code=204)

    @app.post("/api/v1/organisations/{organisation_id}/transfer-ownership")
    def transfer(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        accounts.transfer_ownership(
            session["person_id"],
            organisation_id,
            data.get("member_id", ""),
            bool(data.get("keep_owner")),
            context(request),
        )
        return Response(status_code=204)

    # ---------- usage and audit ----------
    @app.get("/api/v1/organisations/{organisation_id}/usage")
    def usage(request: Request, organisation_id: str, days: int = 30, project: str | None = None):
        return {"days": accounts.usage(guard(request)["person_id"], organisation_id, days, project)}

    @app.get("/api/v1/organisations/{organisation_id}/audit")
    def audit(request: Request, organisation_id: str, before: int | None = None):
        return {"events": accounts.audit_log(guard(request)["person_id"], organisation_id, before=before)}

    # ---------- approving an app (MAC-07) ----------
    def hand_off(token: str) -> dict:
        """The provider's signed hand-off: who signed in, which app, for which resource. The console's
        own answer is signed with the same secret, so it is told apart (its issuer is the console, and
        it carries the decision) and refused here; a hand-off without its one-use ID is refused too."""
        if consent_secret is None or provider is None:
            raise AccountError("unavailable", 503, "Connecting apps isn't available right now.")
        payload = verify_hs256(token, consent_secret)
        if (
            payload is None
            or not payload.get("sub")
            or payload.get("iss") == provider.config.base_url
            or "decision" in payload
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", str(payload.get("hid") or ""))
        ):
            raise AccountError(
                "consent_expired", 400, "This approval link has expired. Start again from your app."
            )
        return payload

    def app_label(payload: dict) -> dict:
        client_id = str(payload.get("client_id") or "")
        # Tools an operator reviewed and pinned by their client metadata document's address (MAC-07,
        # MAC-11): verified publishers. Any other https client ID is "from <host>"; the rest unverified.
        name, publisher = accounts.verified_client(client_id) or (None, None)
        host = urlsplit(client_id).hostname if client_id.startswith("https://") else None
        returns = urlsplit(str(payload.get("redirect_uri") or "")).hostname or ""
        return {
            "client_id": client_id,
            "name": name or str(payload.get("client_name") or "This app")[:200],
            "label": "verified_publisher" if publisher else "from_host" if host else "unverified",
            "publisher": publisher,
            "host": host,
            "returns_to": returns,
            "loopback": returns in ("localhost", "127.0.0.1", "::1"),
            "resource": "mcp" if str(payload.get("resource", "")).rstrip("/").endswith("/mcp") else "api",
        }

    def eligible(person_id: str, resource: str) -> list[dict]:
        wanted = "mcp" if resource == "mcp" else "rest"
        result = []
        for organisation in accounts.organisations(person_id):
            access = organisation["access"]
            reason = None
            # The active projects where this person may connect apps (projects plan, phase 5), and whose
            # own classes, if any, include what the app asks for (phase 7).
            usable = [
                p
                for p in accounts.list_projects(person_id, organisation["id"])
                if p["state"] == "active" and roles.project_can(p["role"], "client.connect")
            ]
            projects = [
                {"id": p["id"], "name": p["name"], "is_default": p["is_default"]}
                for p in usable
                if wanted in (p["restrictions"].get("classes") or [wanted])
            ]
            if not usable:
                reason = "Your role here doesn't allow connecting apps"
            elif not projects:
                reason = "None of your projects here allows this kind of app"
            elif access["state"] != "active":
                reason = "No access yet"
            elif wanted not in (access.get("tier") or {}).get("includes", []):
                reason = "Its plan doesn't include this"
            result.append(
                {
                    "id": organisation["id"],
                    "name": organisation["name"],
                    "eligible": reason is None,
                    "reason": reason,
                    # The active projects the app may be connected to, the default first.
                    "projects": projects if reason is None else [],
                }
            )
        return result

    @app.get("/oauth/api/session")
    def consent_session(session_token: str = ""):
        payload = hand_off(session_token)
        person_id = accounts.person_for_identity(provider.config.issuer, payload["sub"])
        person = accounts.person(person_id) if person_id else None
        client = app_label(payload)
        return {
            "client": client,
            "email": payload.get("email") or "",
            "account": person is not None,
            "policies_pending": bool(person and person["policies_pending"]),
            "organisations": eligible(person_id, client["resource"])
            if person and not person["policies_pending"]
            else [],
            # One live connection per app (MAC-07): approving it elsewhere moves it from here.
            "connected": accounts.live_connection(person_id, client["client_id"] or client["name"])
            if person and not person["policies_pending"]
            else None,
        }

    @app.post("/oauth/api/decision")
    def consent_decision(request: Request, sent: object = Depends(json_sent)):
        data = body(sent)
        payload = hand_off(str(data.get("session_token") or ""))
        state = str(data.get("state") or "")
        if not re.fullmatch(r"[A-Za-z0-9._~-]{1,2048}", state):
            raise AccountError(
                "invalid_input", 400, "This approval link is incomplete. Start again from your app."
            )
        person_id = accounts.person_for_identity(provider.config.issuer, payload["sub"])
        person = accounts.person(person_id) if person_id else None
        if person and person["policies_pending"]:
            raise AccountError(
                "policies_pending",
                409,
                "Accept the updated terms in the console first, then start again from your app.",
            )
        client = app_label(payload)
        decision, organisation, grant = "deny", None, None
        allow = data.get("decision") == "allow" and person_id
        chosen = str(data.get("organisation") or "")
        project = data.get("project") or None
        found = next(
            (o for o in eligible(person_id, client["resource"]) if o["id"] == chosen and o["eligible"]), None
        )
        if allow and found is None:
            raise AccountError(
                "organisation_not_eligible",
                409,
                "Choose an organisation with access where you may connect apps.",
            )
        if allow and project is None:
            # No project named: the default one, and only if the app may be connected there.
            project = next((p["id"] for p in found["projects"] if p["is_default"]), None)
            if project is None:
                raise AccountError("project_not_eligible", 409, "Choose a project for this app.")
        if allow and not any(p["id"] == project for p in found["projects"]):
            raise AccountError("project_not_eligible", 409, "Choose an active project of that organisation.")
        # Each hand-off decides once: a second use of the same link is refused, as an expired one is.
        if not accounts.use_handoff(str(payload["hid"])):
            raise AccountError(
                "consent_expired", 400, "This approval link has already been used. Start again from your app."
            )
        if allow:
            grant = accounts.create_grant(
                person_id,
                chosen,
                client_id=client["client_id"] or client["name"],
                client_name=client["name"],
                client_label=client["label"],
                client_host=client["host"],
                resource=client["resource"],
                project_id=project,
                context=context(request),
            )
            decision, organisation = "allow", chosen
        now = int(time.time())
        answer = sign_hs256(
            {
                "sub": payload["sub"],
                "iss": provider.config.base_url,
                "iat": now,
                "exp": now + 120,
                "state": state,
                "decision": decision,
                "org": organisation,
                "grant": grant,
                # No second factor is asked after this page (the owner, 2026-12-09: as Anthropic's console).
                "mfa": False,
            },
            consent_secret,
        )
        return {
            "redirect": f"{provider.config.issuer}continue?{urlencode({'state': state, 'consent_token': answer})}"
        }

    # ---------- watches, inbox and digest email (SUB C2) ----------
    watches = Watches(accounts)
    watch_path = "/api/v1/organisations/{organisation_id}/watches"

    @app.get(watch_path)
    def list_watches(request: Request, organisation_id: str):
        return watches.listing(guard(request)["person_id"], organisation_id)

    @app.post(watch_path)
    def create_watch(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        created = watches.create(session["person_id"], organisation_id, body(sent), context(request))
        return JSONResponse(jsonable_encoder(created), status_code=201)

    @app.post(watch_path + "/preview")
    def preview_watch(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        return watches.preview(
            session["person_id"], organisation_id, data.get("filters"), site_origin(request)
        )

    # Several monitors made together (M11b-03): what can be, what these would take, and all or none.
    pack_path = "/api/v1/organisations/{organisation_id}/watch-packs"

    @app.get(pack_path)
    def list_watch_packs(request: Request, organisation_id: str):
        return watches.packs(guard(request)["person_id"], organisation_id)

    @app.post(pack_path + "/preview")
    def preview_watch_pack(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        return watches.pack_preview(session["person_id"], organisation_id, body(sent))

    @app.post(pack_path)
    def create_watch_pack(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        created = watches.pack_create(session["person_id"], organisation_id, body(sent), context(request))
        return JSONResponse(jsonable_encoder(created), status_code=201)

    @app.post(watch_path + "/from-search")
    def watch_from_search(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        """A catalogue search as a monitor, to read before saving. The search travels in the body: its
        words are never in a path or a query string."""
        session = guard(request, write=True)
        return watches.convert(
            session["person_id"], organisation_id, body(sent).get("search"), site_origin(request)
        )

    @app.patch(watch_path + "/{watch_id}")
    def update_watch(
        request: Request, organisation_id: str, watch_id: str, sent: object = Depends(json_sent)
    ):
        session = guard(request, write=True)
        data = body(sent)
        data["revision"] = expected(request)
        return watches.update(session["person_id"], organisation_id, watch_id, data, context(request))

    @app.post(watch_path + "/{watch_id}/email")
    def watch_email(request: Request, organisation_id: str, watch_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        watches.set_email(session["person_id"], organisation_id, watch_id, data.get("email"))
        return Response(status_code=204)

    @app.delete(watch_path + "/{watch_id}")
    def delete_watch(request: Request, organisation_id: str, watch_id: str):
        session = guard(request, write=True)
        watches.delete(
            session["person_id"], organisation_id, watch_id, context(request), revision=expected(request)
        )
        return Response(status_code=204)

    @app.get("/api/v1/organisations/{organisation_id}/inbox")
    def inbox(
        request: Request,
        organisation_id: str,
        watch: str | None = None,
        unread: bool = False,
        before: str | None = None,
    ):
        session = guard(request)
        return watches.inbox(
            session["person_id"],
            organisation_id,
            site_origin(request),
            watch_id=watch,
            unread=unread,
            before=before,
        )

    @app.post("/api/v1/organisations/{organisation_id}/inbox/read")
    def inbox_read(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        data = body(sent)
        watches.mark_read(session["person_id"], organisation_id, data.get("ids"))
        return Response(status_code=204)

    @app.get("/api/v1/me/notifications")
    def notifications(request: Request):
        return watches.preferences(guard(request)["person_id"])

    @app.patch("/api/v1/me/notifications")
    def set_notifications(request: Request, sent: object = Depends(json_sent)):
        session = guard(request, write=True)
        return watches.set_preferences(session["person_id"], body(sent))

    # The link in each digest: GET describes (link scanners open links), POST unsubscribes; the
    # token is the credential, so neither needs a session (RFC 8058 one-click).
    @app.get("/api/v1/unsubscribe/{token}")
    def describe_unsubscribe(token: str):
        return watches.describe_unsubscribe(token)

    @app.post("/unsubscribe/{token}")
    def unsubscribe(token: str):
        return watches.unsubscribe(token)

    # ---------- webhooks (SUB C3) ----------
    hooks = Webhooks(accounts)
    hook_path = "/api/v1/organisations/{organisation_id}/webhooks"
    sending = CapacityLimiter(ENDPOINT_SENDS)

    async def to_endpoint(work, *args):
        """What sends to a developer's endpoint while someone waits (a verification, a test), on threads of
        its own: a slow or silent endpoint never holds a thread that serves the website, nor the event loop."""
        return await to_thread.run_sync(work, *args, limiter=sending)

    @app.get(hook_path)
    def list_webhooks(request: Request, organisation_id: str):
        return hooks.listing(guard(request)["person_id"], organisation_id)

    # These four wait on a developer's endpoint, on threads of its own (to_endpoint), so they stay on the
    # event loop; what they ask of the database first runs on a worker thread as every other handler's does.
    @app.post(hook_path)
    async def create_webhook(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        def checked():
            session = guard(request, write=True)
            data = body(sent)
            return session, data

        session, data = await to_thread.run_sync(checked)
        created = await to_endpoint(
            hooks.create, session["person_id"], organisation_id, data, context(request)
        )
        return JSONResponse(jsonable_encoder(created), status_code=201, headers={"Cache-Control": "no-store"})

    @app.patch(hook_path + "/{endpoint_id}")
    async def update_webhook(
        request: Request, organisation_id: str, endpoint_id: str, sent: object = Depends(json_sent)
    ):
        def checked():
            session = guard(request, write=True)
            data = body(sent)
            return session["person_id"], data | {"revision": expected(request)}

        person, data = await to_thread.run_sync(checked)
        return await to_endpoint(hooks.update, person, organisation_id, endpoint_id, data, context(request))

    @app.delete(hook_path + "/{endpoint_id}")
    def delete_webhook(request: Request, organisation_id: str, endpoint_id: str):
        session = guard(request, write=True)
        hooks.delete(
            session["person_id"], organisation_id, endpoint_id, context(request), revision=expected(request)
        )
        return Response(status_code=204)

    @app.post(hook_path + "/{endpoint_id}/rotate")
    def rotate_webhook(request: Request, organisation_id: str, endpoint_id: str):
        session = guard(request, write=True)
        rotated = hooks.rotate(session["person_id"], organisation_id, endpoint_id, context(request))
        return JSONResponse(jsonable_encoder(rotated), headers={"Cache-Control": "no-store"})

    @app.post(hook_path + "/{endpoint_id}/verify")
    async def verify_webhook(request: Request, organisation_id: str, endpoint_id: str):
        session = await to_thread.run_sync(functools.partial(guard, request, write=True))
        return await to_endpoint(hooks.verify, session["person_id"], organisation_id, endpoint_id)

    @app.post(hook_path + "/{endpoint_id}/test")
    async def test_webhook(request: Request, organisation_id: str, endpoint_id: str):
        session = await to_thread.run_sync(functools.partial(guard, request, write=True))
        return await to_endpoint(
            hooks.test, session["person_id"], organisation_id, endpoint_id, context(request)
        )

    @app.get(hook_path + "/{endpoint_id}/deliveries")
    def webhook_deliveries(request: Request, organisation_id: str, endpoint_id: str):
        return hooks.deliveries(guard(request)["person_id"], organisation_id, endpoint_id)

    @app.post(hook_path + "/{endpoint_id}/deliveries/{delivery_id}/replay")
    def replay_webhook(request: Request, organisation_id: str, endpoint_id: str, delivery_id: str):
        session = guard(request, write=True)
        return hooks.replay(session["person_id"], organisation_id, endpoint_id, delivery_id)

    # Resend reports bounces and complaints here (Svix-signed; RESEND_WEBHOOK_SECRET).
    @app.post("/mail-events")
    async def mail_events(request: Request):
        raw = await request.body()
        if len(raw) > 65536 or not svix_valid(os.getenv("RESEND_WEBHOOK_SECRET"), request.headers, raw):
            return Response(status_code=401)
        try:
            event = json.loads(raw)
        except ValueError:
            return Response(status_code=400)
        data = event.get("data") if isinstance(event, dict) else None
        to = (data or {}).get("to") or []
        to = [to] if isinstance(to, str) else to
        if (
            event.get("type") == "email.bounced"
            and ((data or {}).get("bounce") or {}).get("type") != "Transient"
        ):
            await to_thread.run_sync(watches.mail_event, "bounce", to)
        elif event.get("type") == "email.complained":
            await to_thread.run_sync(watches.mail_event, "complaint", to)
        return Response(status_code=204)

    # ---------- the assistant (/ask) ----------
    allowance = Allowance(accounts)

    def offered() -> None:
        # Before the session is asked for: the public pages offer Ask only where this is not the answer.
        if assistant is None:
            raise AccountError("not_available", 404, "Ask is not available here yet.")

    def may_ask(session: dict) -> None:
        person = accounts.person(session["person_id"])
        # Ask rests on the terms and the privacy notice that cover it: nobody uses it before accepting them.
        if person["policies_pending"] or ("display_name" in person and not person["display_name"]):
            raise AccountError("setup_needed", 403, "Finish setting up your account first.")

    @contextmanager
    def asking(request: Request, *, write=False):
        offered()
        try:
            session = guard(request, write=write)
            may_ask(session)
            yield session
        except SQLAlchemyError:
            raise AccountError(
                "unavailable", 503, "Ask could not reach the database. Please try again."
            ) from None

    async def ask_body(request: Request):
        # Bound the body before parsing, including requests without Content-Length.
        offered()
        data = bytearray()
        async for block in request.stream():
            if len(data) + len(block) > 512 * 1024:
                raise AccountError("too_large", 413, "The conversation is too long. Start a new one.")
            data.extend(block)
        try:
            return json.loads(data)
        except (ValueError, RecursionError):
            return NOT_JSON

    @app.get("/api/v1/ask")
    def ask_state(request: Request):
        with asking(request) as session:
            organisations = allowance.of_person(session["person_id"])
            # Use the largest remaining allowance as the default without sending its size.
            organisations.sort(key=lambda o: (o["usage"]["state"] == "used_up", -o["usage"]["about_left"]))
            return {
                "csrf": session["csrf"],
                "conversation_scope": hashlib.sha256(("ask:" + session["csrf"]).encode()).hexdigest(),
                "jurisdictions": [{"id": k, "name": v} for k, v in JURISDICTIONS.items()],
                "organisations": [o | {"usage": public_usage(o["usage"])} for o in organisations],
            }

    @app.post("/api/v1/ask")
    def ask(request: Request, sent: object = Depends(ask_body)):
        with asking(request, write=True) as session:
            return AnswerStream(
                assistant.ask(session["person_id"], body(sent), allowance),
                media_type="application/x-ndjson",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )

    @app.get("/api/v1/organisations/{organisation_id}/ai-usage")
    def ai_usage(request: Request, organisation_id: str):
        with asking(request) as session:
            return public_usage(allowance.report(session["person_id"], organisation_id))

    # Declared last: every console API route above wins over this.
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE", "PUT"])
    def unknown(request: Request, rest: str):
        return error(request, 404, "not_found", "No such console route.")

    # ---------- the console page ----------
    @app.get("/{path:path}")
    def page(path: str):
        if frontend is None or not (frontend / "console.html").is_file():
            return Response("The console is not built.", status_code=404, media_type="text/plain")
        return FileResponse(frontend / "console.html", headers={"Cache-Control": "no-cache"})

    return app
