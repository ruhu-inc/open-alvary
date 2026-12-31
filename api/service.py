"""The public service (MAC-02, activation A): one process for everything the website's origin serves.

    /site/v1/...    the website's own data path (api.site), admitted in the "site" class
    /downloads/...  public release files without full text, rechecked on every response
    /api/v1/...     REST v1 for organisations with access (api.v1), behind the credential gate;
                    releases with full text only at /api/v1/bulk/..., for access that includes bulk
    /mcp            MCP for organisations with access, behind the same gate
                    (these three only with ALVARY_ACCOUNTS=1: activation B, PostgreSQL)
    /api/...        the legacy anonymous API, unchanged until activation B; its release-file route
                    now redirects to /downloads
    /console/...    the developer console and its API (api.console)
    /healthz        the catalogue authority answers: startup and readiness probes, the uptime check
    /livez          the process answers, without the database: the platforms' liveness probes
    /               the built website, where a frontend directory is given (Vercel, Cloud Run with
                    ALVARY_FRONTEND, local)

With ALVARY_TRAFFIC_COUNTS=1 the website and its data path add to the day's totals (api.traffic).

Every response carries the website's security headers, which Vercel and nginx used to add, so the
service can stand alone behind the load balancer (MAC-12). With ALVARY_FRONT_DOOR_ID set (Azure), a
request without that Front Door profile's ID is refused (403 ``wrong_address``), /healthz and /livez
aside.

Admission is all or nothing: when the API's allowance is configured, the website's own class must be
configured too (``ALVARY_SITE_ADMISSION_CONFIG``), or the service refuses to start.

Two database logins (rights.logins, MAC-12). With ALVARY_CATALOGUE_DATABASE_URL set, every route that
serves the catalogue reads it through that URL's login, which can reach no account: the website's data path,
the downloads, the sitemaps, /healthz, the old anonymous API, and REST v1 and MCP once a credential has passed.
So does all an anonymous request writes, each through its own function: admission, the byte allowance on
texts and traffic counts. DATABASE_URL's login keeps the console, its inbox's reading of the change log
included, and the keyed API's credential gate: the credential check, usage, and the organisations' admission
and bytes. Each login has a pool of its own, the website's admission class sizing the catalogue's and the
API's the other; together they must fit the database's budget, or the service refuses to start. Without the
setting, one login serves everything.
"""

import json
import mimetypes
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from accounts.store import TIERS, Accounts
from api.admin import create_admin_app
from api.admission import AdmissionConfig, AdmissionStore, AdmissionUnavailable
from api.ask.service import Assistant
from api.bodylimit import BodyLimit, TooLarge, mcp_too_large_response
from api.catalogue import LegacyCatalogue
from api.console import ConsoleConfig, Provider, create_console_app
from api.credentials import CredentialGate, DiscoverControl, FailedKeys, GateConfig, TokenVerifier
from api.law_check import LawCheckMCP, cloud_example, enable_call_log
from api.main import create_app
from api.mcp import create_router as create_mcp_router
from api.mcp import normalize_host
from api.reports import Reports
from api.repositories import LegacyRepository, PublicUnavailable
from api.security_txt import security_txt
from api.site import create_downloads_app, create_site_app, create_sitemap_app
from api.store import ROOT, Store, check_legacy_authority, engine_for
from api.structure_guard import StructureGuard, current_deadline
from api.traffic import Traffic, page_kind
from api.v1 import CLASSES as V1_CLASSES
from api.v1 import PUBLIC_PATHS as V1_PUBLIC
from api.v1 import create_v1_app
from rights.bytes import ByteLedger
from rights.database import PolicyNamespace

PROBES = ("/healthz", "/livez")  # what the platforms' probes ask for, past the edge check
BASE_SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
DEFAULT_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
# Law check's page. Google's reCAPTCHA (script and frame) is allowed for Firebase App Check, which
# protects the preset examples answered by Gemini in the cloud; the page loads it only after the
# visitor chooses that (runtime/device-model.js, hybrid mode).
RECAPTCHA_SCRIPTS = "https://www.google.com/recaptcha/ https://www.gstatic.com/recaptcha/"
RECAPTCHA_FRAMES = "https://www.google.com/recaptcha/ https://recaptcha.google.com/recaptcha/"
AGENTS_CSP = (
    f"default-src 'self'; script-src 'self' {RECAPTCHA_SCRIPTS}; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    f"font-src 'self'; connect-src 'self' https:; frame-src {RECAPTCHA_FRAMES}; worker-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
AGENTS_BRIDGE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self' https:; frame-src 'none'; worker-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'"
)
SANDBOX_WORKER_CSP = "default-src 'none'; script-src blob:; connect-src 'none'; worker-src 'none'"
# The two modules another site needs to show and verify a receipt (the card and the verifier): a module
# imported from another origin is fetched with CORS, so these two, and no other script, say any origin.
AGENTS_SHARED_MODULES = frozenset({"/agents/receipt-card.js", "/agents/receipt.js"})
SECURITY_HEADERS = {
    **BASE_SECURITY_HEADERS,
    "Content-Security-Policy": DEFAULT_CSP,
}


def _csp_for_path(path: str) -> str:
    if path == "/agents/runtime/sandbox-worker.js":
        return SANDBOX_WORKER_CSP
    if path == "/agents/bridge" or path.startswith("/agents/bridge/"):
        return AGENTS_BRIDGE_CSP
    if path == "/agents" or path.startswith("/agents/"):
        return AGENTS_CSP
    return DEFAULT_CSP


def create_service(
    store: Store | None = None,
    releases: Path | None = None,
    frontend: Path | None = None,
    *,
    catalogue: Store | None = None,
) -> FastAPI:
    """``store`` is the console's and the credential gate's; ``catalogue``, every read of the catalogue and all
    an anonymous request writes. Given only ``store``, it serves both."""
    admission = AdmissionConfig.from_environment()
    site_admission = AdmissionConfig.from_environment("ALVARY_SITE_ADMISSION_CONFIG")
    if admission is not None and site_admission is None:
        raise ValueError(
            "The website's data path needs its own admission class (ALVARY_SITE_ADMISSION_CONFIG)"
        )
    if store is None:
        store, own = _stores(admission, site_admission)
        catalogue = catalogue or own
    catalogue = catalogue or store
    release_root = releases or ROOT / "releases"
    traffic = Traffic.from_environment(catalogue.engine, site_admission)
    reports = Reports.from_environment(
        catalogue.engine, site_admission.trusted_proxies if site_admission else 0
    )

    @asynccontextmanager
    async def lifespan(_):
        yield
        if traffic is not None:  # what has gathered since the last round, as the instance stops
            await to_thread.run_sync(traffic.flush)

    service = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    # Behind Azure Front Door (deployment/azure), a request that did not come through its profile is
    # refused, so the service's own address is no way around the edge's rules. The platform's probes
    # reach /healthz and /livez directly.
    edge = os.getenv("ALVARY_FRONT_DOOR_ID")
    if edge:

        @service.middleware("http")
        async def through_the_edge(request: Request, call_next):
            if request.url.path not in PROBES and request.headers.get("x-azure-fdid") != edge:
                return JSONResponse(
                    {
                        "type": "https://open.alvary.ai/docs/errors#wrong_address",
                        "title": "Request refused",
                        "status": 403,
                        "detail": "Requests reach OpenAlvary at open.alvary.ai and api.open.alvary.ai.",
                        "code": "wrong_address",
                    },
                    status_code=403,
                    media_type="application/problem+json",
                    headers={"Cache-Control": "no-store"},
                )
            return await call_next(request)

    # Every answer carries these, website pages included: Referrer-Policy keeps a page's address, such as
    # a search's ?q=, from reaching the sites it links to (owner, 2026-10-21).
    @service.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        for name, value in BASE_SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        response.headers.setdefault("Content-Security-Policy", _csp_for_path(path))
        if path.startswith("/agents/") and path.endswith(".json"):
            response.headers.setdefault("Access-Control-Allow-Origin", "*")
            response.headers["Cache-Control"] = "max-age=300"
        elif path in AGENTS_SHARED_MODULES:
            response.headers.setdefault("Access-Control-Allow-Origin", "*")
        return response

    @service.exception_handler(Exception)
    async def failed(request: Request, exception: Exception):
        # An unhandled error is answered outside every middleware, so this answer adds them itself.
        return PlainTextResponse("Internal Server Error", status_code=500, headers=SECURITY_HEADERS)

    # Liveness: the process answers, and nothing more. It takes no database connection, so a database that
    # is down or has none to spare does not get instances restarted that would serve again as soon as it
    # recovers; /healthz, which reads it, is the signal for startup, readiness and the uptime check.
    @service.get("/livez", include_in_schema=False)
    async def live():
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @service.get("/healthz", include_in_schema=False)
    def health():
        try:
            with catalogue.engine.connect() as connection:
                connection.execute(text("SELECT id FROM sources LIMIT 1"))
        except SQLAlchemyError:
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    # The approved dated reviews in use (M9b). Read only while the public date control is on (QD05).
    dated_reviews = None
    if catalogue.engine.dialect.name == "postgresql":
        from operations.dated_reviews import stored

        dated_reviews = stored(catalogue.engine)
    service.mount(
        "/site/v1",
        create_site_app(
            catalogue, release_root, site_admission, traffic, reports, dated_reviews=dated_reviews
        ),
    )
    service.mount("/downloads", create_downloads_app(catalogue, release_root, site_admission, traffic))
    accounts_on = store.engine.dialect.name == "postgresql" and os.getenv("ALVARY_ACCOUNTS") == "1"
    domain = os.getenv("PUBLIC_DOMAIN")
    api_origin = os.getenv("ALVARY_API_ORIGIN", "https://api.open.alvary.ai").rstrip("/")
    site_origin = (os.getenv("ALVARY_SITE_ORIGIN") or (f"https://{domain}" if domain else "")).rstrip(
        "/"
    ) or None
    mcp_gate = None
    if accounts_on:
        # Activation B (MAC-15): accounts, the console, REST v1 and MCP go live together, only when
        # switched on, and need the accounts schema (PostgreSQL only).
        with store.engine.connect() as connection:
            namespace = PolicyNamespace(connection.scalar(text("SELECT current_schema()")))
        accounts = Accounts(store.engine, namespace)
        config = ConsoleConfig.from_environment()
        resource = api_origin + "/api/v1"
        metadata = api_origin + "/.well-known/oauth-protected-resource/api/v1"
        v1 = create_v1_app(
            catalogue,
            release_root,
            lambda: accounts.tiers(published_only=True),
            credentials=accounts.credential,
        )
        # Outside a plan's countries, requests also run at the Starter rate (api.reach).
        starter = next(t for t in json.loads(TIERS.read_text()) if t["id"] == "starter")["allowance"]
        outside = {
            "outside_per_minute": starter["requests_per_minute"],
            "outside_burst": starter.get("burst", starter["requests_per_minute"]),
        }
        # REST and MCP are one door for wrong keys: an address held back at one is held back at the other.
        failed_keys = FailedKeys()
        trusted_proxies = site_admission.trusted_proxies if site_admission else 0
        # The management API (projects plan 6.9): admin keys only, ahead of the keyed API, which never
        # sees them. It reads no law.
        service.mount(
            "/api/v1/organisations",
            create_admin_app(accounts, trusted_proxies=trusted_proxies, failed_keys=failed_keys),
        )
        service.mount(
            "/api/v1",
            CredentialGate(
                v1,
                config=GateConfig(
                    resource,
                    "rest",
                    "api",
                    metadata,
                    public_paths=V1_PUBLIC,
                    classes=V1_CLASSES,
                    trusted_proxies=trusted_proxies,
                    **outside,
                ),
                check=accounts.check_credential,
                record_usage=accounts.record_usage,
                admission=AdmissionStore(store.engine, namespace),
                ledger=ByteLedger(store.engine, namespace),
                verifier=TokenVerifier(config.issuer) if config else None,
                failed_keys=failed_keys,
            ),
        )

        mcp_resource = api_origin + "/mcp"
        mcp_metadata = api_origin + "/.well-known/oauth-protected-resource/mcp"
        mcp = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        @mcp.exception_handler(TooLarge)
        async def mcp_too_large(request: Request, exc: TooLarge):
            request_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:16]
            return mcp_too_large_response(request_id, exc.limit)

        @contextmanager
        def catalogue_session():
            deadline = current_deadline()
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("The request deadline was reached.")
            with catalogue.engine.begin() as connection:
                if connection.dialect.name == "postgresql":
                    if deadline is not None:
                        remaining_ms = int((deadline - time.monotonic()) * 1000)
                        if remaining_ms <= 0:
                            raise TimeoutError("The request deadline was reached.")
                        timeout_ms = max(1, min(remaining_ms, 10_000))
                        connection.execute(text(f"SET LOCAL statement_timeout = '{timeout_ms}ms'"))
                    else:
                        connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                check_legacy_authority(connection, write=False)
                yield LegacyCatalogue(LegacyRepository(connection))

        def reach(request: Request):
            return request.state.access["reach"]

        raw_allowed_origins = os.getenv("ALVARY_MCP_ALLOWED_ORIGINS")
        raw_allowed_hosts = os.getenv("ALVARY_MCP_ALLOWED_HOSTS")
        origins_configured = "PUBLIC_DOMAIN" in os.environ or "ALVARY_API_ORIGIN" in os.environ
        if raw_allowed_origins:
            allowed_origins: frozenset[str] | None = frozenset(
                v.strip().lower().rstrip("/") for v in raw_allowed_origins.split(",") if v.strip()
            )
        elif origins_configured:
            allowed_origins = frozenset(o.lower() for o in (api_origin, site_origin) if o)
        else:
            allowed_origins = None
        if raw_allowed_hosts:
            allowed_hosts: frozenset[str] | None = frozenset(
                normalize_host(v) for v in raw_allowed_hosts.split(",") if v.strip()
            )
        elif origins_configured:
            allowed_hosts = frozenset(
                normalize_host(urlsplit(o).netloc) for o in (api_origin, site_origin) if o
            )
        else:
            allowed_hosts = None

        mcp.add_middleware(StructureGuard)
        mcp.include_router(
            create_mcp_router(
                catalogue_session,
                (SQLAlchemyError, ValidationError, PublicUnavailable, AdmissionUnavailable),
                reach,
                allowed_origins=allowed_origins,
                allowed_hosts=allowed_hosts,
                front_door_id=edge,
            )
        )
        mcp_gate = CredentialGate(
            mcp,
            config=GateConfig(
                mcp_resource,
                "mcp",
                "mcp",
                mcp_metadata,
                jsonrpc=True,
                trusted_proxies=trusted_proxies,
                discover_control=DiscoverControl(
                    hmac_secret=(site_admission.hmac_secret if site_admission else secrets.token_bytes(32))
                ),
                **outside,
            ),
            check=accounts.check_credential,
            record_usage=accounts.record_usage,
            admission=AdmissionStore(store.engine, namespace),
            ledger=ByteLedger(store.engine, namespace),
            verifier=TokenVerifier(config.issuer) if config else None,
            failed_keys=failed_keys,
        )

        async def mcp_method_not_allowed(request: Request):
            return PlainTextResponse("Method Not Allowed", status_code=405, headers={"Allow": "POST"})

        service.router.routes.append(
            Route(
                "/mcp",
                mcp_gate,
                methods=["POST"],
            )
        )
        service.router.routes.append(
            Route(
                "/mcp",
                mcp_method_not_allowed,
                methods=["GET", "DELETE", "PUT", "PATCH"],
            )
        )

        def published_countries() -> list[dict]:
            with catalogue_session() as service:
                return service.countries()

        def resource_metadata(resource_url: str, documentation: str) -> JSONResponse:
            # RFC 9728: which authorisation server issues tokens for this resource, and for what.
            body = {
                "resource": resource_url,
                "authorization_servers": [config.issuer.rstrip("/")] if config else [],
                "scopes_supported": ["corpus:read"],
                "bearer_methods_supported": ["header"],
                "resource_documentation": documentation,
            }
            return JSONResponse(
                body, headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "max-age=300"}
            )

        service.add_api_route(
            "/.well-known/oauth-protected-resource/api/v1",
            lambda: resource_metadata(resource, "https://open.alvary.ai/docs"),
            include_in_schema=False,
        )
        for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
            # The bare path too: some MCP hosts look there first.
            service.add_api_route(
                path,
                lambda: resource_metadata(mcp_resource, "https://open.alvary.ai/docs/ai-tools"),
                include_in_schema=False,
            )

        service.add_api_route(
            "/console", lambda: RedirectResponse("/console/", status_code=308), include_in_schema=False
        )
        service.mount(
            "/console",
            create_console_app(
                accounts,
                Provider(config) if config else None,
                frontend=frontend,
                trusted_proxies=site_admission.trusted_proxies if site_admission else 0,
                dev_login=os.getenv("ALVARY_CONSOLE_DEV_LOGIN") == "1",
                consent_secret=os.environ["ALVARY_CONSENT_SECRET"].encode()
                if os.getenv("ALVARY_CONSENT_SECRET")
                else None,
                countries=published_countries,
                assistant=Assistant.from_environment(catalogue),
            ),
        )
    agents_admission = AdmissionConfig.from_environment("ALVARY_AGENTS_ADMISSION_CONFIG")
    agents_admission_store = None
    if agents_admission is not None and catalogue.engine.dialect.name == "postgresql":
        with catalogue.engine.connect() as connection:
            agents_namespace = PolicyNamespace(connection.scalar(text("SELECT current_schema()")))
        agents_admission_store = AdmissionStore(catalogue.engine, agents_namespace)
    enable_call_log()
    service.router.routes.append(Route("/agents/cloud-example", cloud_example, methods=["GET"]))
    service.router.routes.append(
        Route(
            "/agents/mcp",
            LawCheckMCP(
                mcp_gate,
                admission_config=agents_admission,
                admission_store=agents_admission_store,
                require_admission=True,
            ),
            methods=["GET", "POST", "OPTIONS", "DELETE"],
        )
    )

    @service.get("/.well-known/open-alvary-receipt-keys.json", include_in_schema=False)
    def receipt_keys():
        from api.receipts import load_jwks_from_env

        return JSONResponse(
            load_jwks_from_env(),
            headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "max-age=300"},
        )

    anonymous = create_app(catalogue, release_root, downloads_path="/downloads")
    if accounts_on:
        close_anonymous(anonymous, api_origin)
    service.mount("/api", anonymous)

    @service.get("/robots.txt", include_in_schema=False)
    def robots(request: Request):
        return PlainTextResponse(
            "User-agent: *\nDisallow: /site/\nDisallow: /api/\nAllow: /\n"
            f"Sitemap: {_origin(request)}/sitemap.xml\n"
        )

    @service.get("/.well-known/security.txt", include_in_schema=False)
    def security_contact(request: Request):
        # The API's domain reaches this same service only once activation B is live.
        return PlainTextResponse(
            security_txt(_origin(request), api_origin if accounts_on else None),
            headers={"Cache-Control": "max-age=3600"},
        )

    sitemaps = create_sitemap_app(catalogue, (*STATIC_PAGES, *docs_pages(frontend)), _origin, site_admission)
    service.router.routes += [
        Route(path, sitemaps, methods=["GET"]) for path in ("/sitemap.xml", "/sitemap-{number}.xml")
    ]

    def docs_mcp_redirect(request: Request):
        return RedirectResponse(f"{site_origin or _origin(request)}/docs/ai-tools", status_code=308)

    for path in ("/docs/mcp", "/docs/mcp/"):
        service.add_api_route(path, docs_mcp_redirect, methods=["GET"], include_in_schema=False)

    if frontend is not None:
        # The API's own host serves the API: a website address asked of it goes to the website's host.
        api_host = urlsplit(api_origin).hostname
        elsewhere = (api_host, f"https://{domain}") if api_host and domain and api_host != domain else None
        website = WebsiteFiles(
            directory=frontend, html=True, check_dir=False, traffic=traffic, elsewhere=elsewhere
        )
        service.mount("/", website, name="website")
    # Outermost of the service's own layers: no route reads more of a body than its limit.
    service.add_middleware(StructureGuard, transport=True)
    service.add_middleware(BodyLimit)
    return service


def _stores(admission: AdmissionConfig | None, site: AdmissionConfig | None) -> tuple[Store, Store]:
    """The console's store and the catalogue's: one and the same until ALVARY_CATALOGUE_DATABASE_URL names a
    login of the catalogue's own. Two logins are two pools, and the database's budget (P <= C - R - O) must
    hold for both together, so with admission configured each class sizes one and their sum must fit."""
    separate = os.getenv("ALVARY_CATALOGUE_DATABASE_URL")
    if not separate:
        pool = max(c.instance_pool_size for c in (admission, site) if c) if site else None
        store = Store(engine_for(pool_size=pool))
        return store, store
    if admission is None and site is not None:
        raise ValueError("Two logins need both admission classes, to size a pool each")
    if admission is not None and site is not None:
        room = min(c.db_connections - c.operator_reserve - c.other_workers for c in (admission, site))
        if admission.public_pool_size + site.public_pool_size > room:
            raise ValueError("The API's and the website's pools together exceed the database budget")
    return (
        Store(engine_for(pool_size=admission.instance_pool_size if admission else None)),
        Store(engine_for(separate, pool_size=site.instance_pool_size if site else None)),
    )


def docs_pages(frontend: Path | None) -> list[str]:
    """The documentation's pages, as the website's build lists them (web/docs-files.ts)."""
    listed = frontend / "docs" / "index.json" if frontend is not None else None
    if listed is None or not listed.is_file():
        return []
    return [p for p in json.loads(listed.read_text()) if isinstance(p, str) and p.startswith("/docs")]


STATIC_PAGES = (
    "/",
    "/browse",
    "/coverage",
    "/changes",
    "/governance",
    "/releases",
    "/developers",
    "/pricing",
    "/connect",
    "/agents/",
    "/about",
    "/privacy",
    "/privacy/next",
    "/terms",
    "/terms/next",
    "/plan-terms",
    "/acceptable-use",
    "/acceptable-use/next",
    "/security",
)


def close_anonymous(app, api_origin: str) -> None:
    """Activation B closes the anonymous API (MAC-02): every old route answers 410 Gone with where to
    go instead. The change feed stays anonymous (SUB C1), with the app's own admission and headers."""
    keep = ("/changes", "/change-coverage")

    def kept(route) -> bool:
        # Included routers can sit here as nested objects without a path of their own.
        inner = getattr(getattr(route, "original_router", route), "routes", [])
        paths = [getattr(route, "path", None)] + [getattr(r, "path", None) for r in inner]
        return any(isinstance(p, str) and p.startswith(keep) for p in paths)

    app.router.routes = [r for r in app.router.routes if kept(r)]

    @app.api_route(
        "/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False
    )
    def gone(path: str):
        target = (
            f"{api_origin}/mcp"
            if path.rstrip("/") == "mcp"
            else f"{api_origin}/api/v1/openapi.json"
            if path == "openapi.json"
            else f"{api_origin}/api/v1"
        )
        return JSONResponse(
            {
                "type": "https://open.alvary.ai/docs/errors#gone",
                "title": "Gone",
                "status": 410,
                "detail": "The anonymous API has closed. Use the API with a key or a connected app, see the developer"
                " pages, or follow the change feed, which stays open at /api/changes.",
                "code": "gone",
                "successor": target,
                "developers": "https://open.alvary.ai/docs",
            },
            status_code=410,
            media_type="application/problem+json",
            headers={"Link": f'<{target}>; rel="successor-version"'},
        )


def _origin(request: Request) -> str:
    domain = os.getenv("PUBLIC_DOMAIN")
    return f"https://{domain}" if domain else str(request.base_url).rstrip("/")


# The slim image's MIME table lacks these: without them, pictures opened on their own download
# instead of showing, and Markdown would not be text.
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/x-icon", ".ico")
mimetypes.add_type("text/markdown", ".md")

# Brand icons stay directly reachable on the API host (HTTP 200, no 308 redirect) so MCP clients and
# favicon resolvers for api.open.alvary.ai show OpenAlvary's mark instead of falling back to alvary.ai.
API_HOST_ICONS = frozenset(
    {"favicon.ico", "favicon.svg", "favicon-32.png", "apple-touch-icon.png", "icon-192.png", "icon-512.png"}
)


class WebsiteFiles(StaticFiles):
    """The built website with real page addresses: any path that is not a file (/browse,
    /sources/<id>) answers with the website's page, which reads the address itself. An address that
    is none of the website's pages (api.traffic.page_kind) gets that page too, to say so, but as 404,
    so search engines and link checkers do not take it for a page (findings 2026-11-16, item 20).
    Fingerprinted files under /assets are cached for a year; the page itself is revalidated on every
    visit. ``elsewhere`` is (a host, the website's origin): asked on that host (the API's), a website
    address is sent to the same address on the website's origin."""

    def __init__(
        self, *, traffic: Traffic | None = None, elsewhere: tuple[str, str] | None = None, **options
    ):
        super().__init__(**options)
        self.traffic = traffic
        self.elsewhere = elsewhere

    async def get_response(self, path: str, scope):
        if self.elsewhere is not None and path not in API_HOST_ICONS:
            host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
            if host.rsplit(":", 1)[0].lower() == self.elsewhere[0]:
                query = scope.get("query_string", b"").decode("latin-1")
                address = "/" + ("" if path == "." else path) + (f"?{query}" if query else "")
                return RedirectResponse(self.elsewhere[1] + address, status_code=308)
        page = "." not in path.rsplit("/", 1)[-1]
        is_agents = path == "agents" or path.startswith("agents/")
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as error:
            if error.status_code != 404 or not page or is_agents:
                raise
            response = await super().get_response("index.html", scope)
        if response.status_code == 404 and page and not is_agents:
            response = await super().get_response("index.html", scope)
        if page and path != "." and not is_agents and page_kind(path) is None and response.status_code == 200:
            response.status_code = 404  # the website's own not-found page, said as one
        if is_agents and path.endswith(".json"):
            response.headers["Cache-Control"] = "max-age=300"
        else:
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            )
        # An address that is no page still counts, as a bot (api.traffic: people do not open such addresses).
        if self.traffic is not None and (page or path == ".") and response.status_code in (200, 304, 404):
            self.traffic.arrival(scope, "" if path == "." else path)
        return response


app = create_service(frontend=Path(os.environ["ALVARY_FRONTEND"]) if os.getenv("ALVARY_FRONTEND") else None)
