"""The management API (docs/architecture/projects-in-organisations-plan.md 6.9, phase 8; decision O2).

An organisation's admin key (``oa_admin_…``, made by an owner in the console) manages its projects, their
members, service keys and connected apps, and reads its usage, at /api/v1/organisations/{id}/…, with the same
rules and audit as the console. It never reads the corpus: the credential gate does not know it, and this app
serves nothing else. Mounted ahead of the keyed API, at /api/v1/organisations.

A wrong admin key counts against its address as a wrong API key does (api.credentials.FailedKeys), so a flood
of made-up keys stops costing the database a check each.
"""

import json
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response

from accounts.store import AccountError, Accounts, Context
from api.admission import client_address, network_group
from api.console import client_family, network_prefix
from api.credentials import FailedKeys

NOT_JSON = object()


def create_admin_app(accounts: Accounts, *, trusted_proxies: int = 0, failed_keys: FailedKeys | None = None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    failed_keys = failed_keys or FailedKeys()

    def error(request: Request, status: int, code: str, message: str, headers=None) -> JSONResponse:
        body = {"error": {"code": code, "message": message, "request_id": request.state.request_id}}
        return JSONResponse(
            body, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})}
        )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:16]
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(AccountError)
    async def account_error(request: Request, exc: AccountError):
        headers = {}
        if exc.status == 401:
            headers["WWW-Authenticate"] = 'Bearer realm="Open Alvary management API"'
        if exc.retry_after is not None:
            headers["Retry-After"] = str(exc.retry_after)
        return error(request, exc.status, exc.code, exc.message, headers)

    def address(request: Request) -> str | None:
        peer = request.client.host if request.client else None
        return client_address(list(request.scope.get("headers", [])), peer, trusted_proxies)

    def context(request: Request) -> Context:
        return Context(
            network_prefix(address(request)),
            client_family(request.headers.get("user-agent", "")),
            request.state.request_id,
        )

    def caller(request: Request, organisation_id: str) -> str:
        """The store's ID for the admin key sent, if it is one of this organisation's and works."""
        sent = request.headers.get("authorization", "")
        scheme, _, presented = sent.partition(" ")
        if scheme.lower() != "bearer" or not presented.strip():
            raise AccountError(
                "credential_required", 401, "Send an admin key: Authorization: Bearer oa_admin_…."
            )
        presented = presented.strip()
        if presented.startswith("oa_live_"):
            raise AccountError(
                "admin_key_required",
                403,
                "This is an API key, which reads the law. Managing an organisation needs an admin key.",
            )
        try:
            group = network_group(address(request) or "")
        except ValueError:
            group = None  # no address to hold back (a test client, a local socket)
        if group is not None and (wait := failed_keys.wait(group)):
            raise AccountError(
                "too_many_failed_keys", 429, "Too many wrong keys from this network. Wait a minute.", wait
            )
        try:
            found = accounts.admin_caller(presented)
        except AccountError as refused:
            if refused.code == "invalid_credentials" and group is not None:
                failed_keys.failed(group)
            raise
        if found["organisation_id"] != organisation_id:
            # Same answer as an organisation that does not exist.
            raise AccountError(
                "not_found", 404, "No such organisation, or this key is not one of its admin keys."
            )
        return found["caller"]

    async def json_sent(request: Request) -> object:
        try:
            return await request.json()
        except ValueError:
            return NOT_JSON

    def body(sent: object) -> dict:
        if sent is NOT_JSON or not isinstance(sent, dict):
            raise AccountError("invalid_input", 400, "Send a JSON object.")
        return sent

    def revision_of(data: dict) -> int:
        revision = data.get("revision")
        if not isinstance(revision, int) or isinstance(revision, bool):
            raise AccountError("precondition_required", 428, "Send the revision you are changing.")
        return revision

    def plain(value) -> JSONResponse:
        return JSONResponse(json.loads(json.dumps(value, default=str)))

    # ---------- the organisation ----------
    @app.get("/{organisation_id}")
    def organisation(request: Request, organisation_id: str):
        found = accounts.organisation(caller(request, organisation_id), organisation_id)
        return plain({k: found[k] for k in ("id", "name", "kind", "state", "access")})

    @app.get("/{organisation_id}/members")
    def members(request: Request, organisation_id: str):
        """Who is in the organisation (names and roles, no emails), to add them to projects."""
        found = accounts.members(caller(request, organisation_id), organisation_id)
        shown = ("id", "role", "joined_at", "display_name")
        return plain({"members": [{k: m[k] for k in shown} for m in found["members"]]})

    # ---------- projects ----------
    @app.get("/{organisation_id}/projects")
    def list_projects(request: Request, organisation_id: str):
        return plain({"projects": accounts.list_projects(caller(request, organisation_id), organisation_id)})

    @app.post("/{organisation_id}/projects")
    def create_project(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        who, data = caller(request, organisation_id), body(sent)
        made = accounts.create_project(who, organisation_id, data.get("name"), context(request))
        return JSONResponse({"id": made}, status_code=201)

    @app.patch("/{organisation_id}/projects/{project_id}")
    def rename_project(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        who, data = caller(request, organisation_id), body(sent)
        if set(data) - {"name", "revision"} or "name" not in data:
            raise AccountError("invalid_input", 400, "Only a project's name can change here.")
        accounts.rename_project(
            who, organisation_id, project_id, revision_of(data), data["name"], context(request)
        )
        return Response(status_code=204)

    @app.post("/{organisation_id}/projects/{project_id}/archive")
    def archive_project(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        who, data = caller(request, organisation_id), body(sent)
        return plain(
            accounts.archive_project(who, organisation_id, project_id, revision_of(data), context(request))
        )

    @app.put("/{organisation_id}/projects/{project_id}/limits")
    def set_limits(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        who, data = caller(request, organisation_id), body(sent)
        if set(data) - {"caps", "revision"} or "caps" not in data:
            raise AccountError("invalid_input", 400, "Send the project's limits as caps, with its revision.")
        limits = accounts.set_project_limits(
            who, organisation_id, project_id, revision_of(data), data["caps"], context(request)
        )
        return plain({"limits": limits})

    @app.put("/{organisation_id}/projects/{project_id}/restrictions")
    def set_restrictions(
        request: Request, organisation_id: str, project_id: str, sent: object = Depends(json_sent)
    ):
        who, data = caller(request, organisation_id), body(sent)
        if set(data) - {"restrictions", "revision"} or "restrictions" not in data:
            raise AccountError(
                "invalid_input", 400, "Send the project's restrictions as restrictions, with its revision."
            )
        restrictions = accounts.set_project_restrictions(
            who, organisation_id, project_id, revision_of(data), data["restrictions"], context(request)
        )
        return plain({"restrictions": restrictions})

    member_path = "/{organisation_id}/projects/{project_id}/members"

    @app.get(member_path)
    def project_members(request: Request, organisation_id: str, project_id: str):
        who = caller(request, organisation_id)
        found = accounts.project_members(who, organisation_id, project_id)
        # No emails here either (the store gives an admin key none; this keeps it so).
        return plain({"members": [{k: v for k, v in m.items() if k != "email"} for m in found]})

    @app.put(member_path + "/{membership_id}")
    def set_project_member(
        request: Request,
        organisation_id: str,
        project_id: str,
        membership_id: str,
        sent: object = Depends(json_sent),
    ):
        who, data = caller(request, organisation_id), body(sent)
        accounts.set_project_member(
            who, organisation_id, project_id, membership_id, data.get("role"), context(request)
        )
        return Response(status_code=204)

    @app.delete(member_path + "/{membership_id}")
    def remove_project_member(request: Request, organisation_id: str, project_id: str, membership_id: str):
        who = caller(request, organisation_id)
        accounts.remove_project_member(who, organisation_id, project_id, membership_id, context(request))
        return Response(status_code=204)

    # ---------- keys: service keys only ----------
    @app.get("/{organisation_id}/keys")
    def list_keys(request: Request, organisation_id: str, project: str | None = None):
        return plain({"keys": accounts.list_keys(caller(request, organisation_id), organisation_id, project)})

    @app.post("/{organisation_id}/keys")
    def create_key(request: Request, organisation_id: str, sent: object = Depends(json_sent)):
        who, data = caller(request, organisation_id), body(sent)
        if data.get("kind", "service") != "service":
            raise AccountError("role_forbidden", 403, "An admin key makes only service keys.")
        created = accounts.create_key(
            who,
            organisation_id,
            kind="service",
            name=data.get("name", ""),
            days=data.get("days", 90),
            project_id=data.get("project_id") or None,
            classes=data.get("classes"),
            networks=data.get("networks"),
            context=context(request),
        )
        return JSONResponse(json.loads(json.dumps(created, default=str)), status_code=201)

    @app.post("/{organisation_id}/keys/{key_id}/rotate")
    def rotate_key(request: Request, organisation_id: str, key_id: str, sent: object = Depends(json_sent)):
        who, data = caller(request, organisation_id), body(sent)
        created = accounts.rotate_key(
            who,
            organisation_id,
            key_id,
            overlap_hours=data.get("overlap_hours", 24),
            context=context(request),
        )
        return JSONResponse(json.loads(json.dumps(created, default=str)), status_code=201)

    @app.post("/{organisation_id}/keys/{key_id}/revoke")
    def revoke_key(request: Request, organisation_id: str, key_id: str):
        accounts.revoke_key(caller(request, organisation_id), organisation_id, key_id, context(request))
        return Response(status_code=204)

    # ---------- connected apps: list and revoke ----------
    @app.get("/{organisation_id}/clients")
    def clients(request: Request, organisation_id: str, project: str | None = None):
        return plain(
            {"clients": accounts.list_grants(caller(request, organisation_id), organisation_id, project)}
        )

    @app.post("/{organisation_id}/clients/{grant_id}/revoke")
    def revoke_client(request: Request, organisation_id: str, grant_id: str):
        accounts.revoke_grant(caller(request, organisation_id), organisation_id, grant_id, context(request))
        return Response(status_code=204)

    # ---------- usage ----------
    @app.get("/{organisation_id}/usage")
    def usage(request: Request, organisation_id: str, days: int = 30, project: str | None = None):
        who = caller(request, organisation_id)
        return plain({"days": accounts.usage(who, organisation_id, days, project)})

    return app
