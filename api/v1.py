"""REST v1 (MAC-06): the read routes for entitled organisations, at https://api.<domain>/api/v1.

The same response shapes as today's read routes (API-01–06), behind the credential gate
(api.credentials). A plan's countries are read at its own limits and every other one at the Starter
rate (api.reach); a search or listing without a jurisdiction covers the plan's. Public without a
credential, and open to any origin without credentials: the OpenAPI document, the quota policy and
the tier catalogue. Data routes send no CORS headers: keys never belong in a browser (N18).

Releases with full text download only from /bulk, in the gate's bulk class: the organisation's access
must include bulk and the release's country must be within its plan (MAC-06; owner direction,
2026-10-19: bulk text for the sovereign tier only). Catalogue metadata releases stay keyless at
/downloads.

A record or text that was public and was withdrawn for a reason that may be told answers a keyed
caller 410 `withdrawn`, and `withdrawn` in /currentness; one withdrawn for a confidential reason, one
never public and one that never existed answer `unavailable` (owner decision, 2026-10-22;
changes.feed.Withdrawals). Without the gate's word that the caller is keyed, every one is `unavailable`.
"""

import hashlib
import re
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from api import courts, text_index
from api.admission import AdmissionUnavailable
from api.catalogue import (
    MAX_CITATION,
    MAX_OFFSET,
    InvalidSearch,
    LegacyCatalogue,
    SourceUnavailable,
    settled,
)
from api.credentials import NOT_INCLUDED, audience, problem
from api.emission import MAX_SINGLE_RESPONSE_BYTES, CheckedFileResponse, CheckedResponse, CheckedText
from api.openapi_docs import describe
from api.reach import EVERYWHERE, OutsidePlan, OutsidePlanLimited, Reach
from api.release_adapter import LegacyReleases, ReleaseMissing, ReleaseWithdrawn, holds_text
from api.repositories import LegacyRepository, PublicUnavailable, ResultTooLarge
from api.series import SeriesUnavailable
from api.store import Store, check_legacy_authority
from api.structure_guard import StructureGuard
from changes.feed import FeedError, Withdrawals
from changes.routes import create_router as create_changes_router
from changes.series import serving
from retrieval.check import Checker, MappingGap
from retrieval.pack import INCLUDE, Retriever
from retrieval.pack import Request as EvidenceRequest
from rights.lineage import restrictions
from schema.public import (
    LEGAL_STATUS,
    AnchorView,
    CheckPage,
    CheckRequest,
    CitationView,
    CourtRegisters,
    CourtRegisterView,
    CoverageView,
    EvidencePack,
    ExpressionPage,
    JurisdictionDetail,
    JurisdictionView,
    KeyView,
    LegalChangePage,
    PropositionAuthority,
    RelationKind,
    RightsHistory,
    RightsView,
    SearchPage,
    SeriesList,
    SeriesView,
    SourceDetail,
    SourceFindings,
    SourcePage,
    SourcePropositions,
    SourceRelationships,
    StructurePage,
    TextSearchPage,
    VersionPage,
)

PUBLIC_PATHS = frozenset({"/openapi.json", "/quota-policy", "/tiers"})
# Paths in another class of the credential gate: bulk downloads need a plan that includes bulk.
CLASSES = (("/bulk/", "bulk"),)
DocumentType = Literal[
    "constitution", "act", "regulation", "judgment", "gazette", "guidance", "treaty", "other"
]
# A BCP 47 language tag, such as en, fr or en-NG.
LANGUAGE = Query(None, min_length=2, max_length=35, pattern=r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")
PROPOSITION = (
    r"^prp_[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"  # operations.precedent
)
PLACE = re.compile(r"[a-z]{2}(?:-[a-z0-9]{1,12})?")  # a court register's jurisdiction (schema.record)
# What a keyed caller is told of a record or text withdrawn for a reason that may be told.
WITHDRAWN = {
    "source_id": "This record was public and has been withdrawn. Stop serving it and its texts.",
    "version_id": "This text was public and has been withdrawn. Stop serving copies of it.",
    "anchor_id": "The text this part is in was public and has been withdrawn. Stop serving copies of it.",
}
# A record merged into another that is public (DAT-01, D2 2026-12-06): told to every caller.
MERGED = {
    "source_id": "This record was merged into {kept}; use that record instead.",
    "version_id": "The record this text is in was merged into {kept}; use that record instead.",
    "anchor_id": "The record this part is in was merged into {kept}; use that record instead.",
}
ONE_JURISDICTION = (
    "scope=applicable needs exactly one jurisdiction: the country, or the place within one, whose applicable "
    "law you ask for."
)


def create_v1_app(
    store: Store,
    releases: Path,
    tiers: Callable[[], list[dict]],
    credentials: Callable[[str, str], dict | None] | None = None,
) -> FastAPI:
    """``credentials`` describes the credential the gate checked (accounts.store.Accounts.credential),
    for GET /key."""
    app = FastAPI(
        title="Open Alvary API",
        version="1.0.0",
        description=(
            "Read-only access to the published Open Alvary corpus for organisations with access. "
            "Send an API key or access token as `Authorization: Bearer <credential>`."
        ),
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json",
        # The document names its own absolute server (api.openapi_docs.describe): FastAPI would put the
        # mount path ("/api/v1") before it, which a client generated from a saved copy would call.
        root_path_in_servers=False,
    )

    app.add_middleware(StructureGuard)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        path = request.url.path.removeprefix(request.scope.get("root_path", ""))
        if path in PUBLIC_PATHS:
            response.headers["Access-Control-Allow-Origin"] = "*"
        return response

    def request_id(request: Request) -> str:
        return getattr(request.state, "request_id", "-")

    @app.exception_handler(OutsidePlanLimited)
    async def outside_plan(request, exception):
        return problem(
            "rate_limited", request_id(request), retry_after=exception.retry_after, detail=str(exception)
        )

    @app.exception_handler(OutsidePlan)
    async def not_in_plan(request, exception):
        # Outside the plan, or (phase 7) outside the key's project; counted as a refusal in usage.
        request.state.refusal = exception.code
        return problem(exception.code, request_id(request), detail=str(exception))

    # Every refusal is a problem document with a code from the errors page. An address that is no route
    # answers not_found_route, so a consumer can tell a missing route from a missing record (unavailable).
    @app.exception_handler(StarletteHTTPException)
    async def no_route(request, exception):
        if exception.status_code == 404:
            return problem("not_found_route", request_id(request))
        return await http_exception_handler(request, exception)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exception):
        first = exception.errors()[0] if exception.errors() else {}
        where = ".".join(str(part) for part in first.get("loc", ())[1:]) or "request"
        return problem(
            "invalid_input", request_id(request), detail=f"{where}: {first.get('msg', 'not valid')}."
        )

    def keyed(request: Request) -> bool:
        """Whether the credential gate admitted a key or token for this request."""
        return getattr(request.state, "access", None) is not None

    def withdrawn(request: Request) -> tuple[str, str | None] | None:
        """The path parameter naming a record, text or part this caller may be told was withdrawn
        (changes.feed.Withdrawals), with the public record it was merged into, if it was: a merge is told
        to every caller (D2, 2026-12-06), any other withdrawal only to a keyed one. None when there is
        none, or nothing may be told."""
        if store.engine.dialect.name != "postgresql":
            return None
        with store.engine.begin() as connection:
            check_legacy_authority(connection, write=False)
            told = Withdrawals(connection)
            for name, test in (
                ("source_id", told.record),
                ("version_id", told.version),
                ("anchor_id", told.anchor),
            ):
                if name not in request.path_params:
                    continue
                kept = told.merge(name, request.path_params[name])
                if kept is not None:
                    return name, kept
                if keyed(request) and test(request.path_params[name]):
                    return name, None
        return None

    @app.exception_handler(MappingGap)
    async def incompatible(request, exception):
        return problem("invalid_input", request_id(request), detail=str(exception))

    @app.exception_handler(SourceUnavailable)
    async def missing(request, exception):
        found = await run_in_threadpool(withdrawn, request)
        if found is not None:
            named, kept = found
            if kept is not None:
                return problem(
                    "withdrawn",
                    request_id(request),
                    detail=MERGED[named].format(kept=kept),
                    extra={"reason_code": "merged", "merged_into": kept},
                )
            return problem("withdrawn", request_id(request), detail=WITHDRAWN[named])
        return problem("unavailable", request_id(request))

    @app.exception_handler(SeriesUnavailable)
    async def no_series(request, exception):
        # One answer for a series that is unknown, proposed, a duplicate, or has no public record.
        return problem(
            "unavailable", request_id(request), detail="There is no such series, or it is not public."
        )

    @app.exception_handler(InvalidSearch)
    async def invalid_search(request, exception):
        return problem("invalid_input", request_id(request), detail=str(exception))

    @app.exception_handler(ResultTooLarge)
    async def too_large(request, exception):
        return problem("result_too_large", request_id(request))

    @app.exception_handler(FeedError)
    async def restart(request, exception):
        # A list whose continuation no longer holds (409 stale_cursor), in the change feed's own words
        # and shape. The feed's routes answer their refusals themselves and do not reach this.
        from changes.routes import problem as feed_problem

        return feed_problem(exception, request)

    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(PublicUnavailable)
    @app.exception_handler(TimeoutError)
    @app.exception_handler(AdmissionUnavailable)
    async def unavailable(request, exception):
        return problem("temporarily_unavailable", request_id(request))

    @contextmanager
    def session():
        with store.engine.begin() as connection:
            check_legacy_authority(connection, write=False)
            yield LegacyCatalogue(LegacyRepository(connection))

    def catalogue():
        with session() as service:
            yield service

    def reach(request: Request) -> Reach:
        return getattr(request.state, "access", {}).get("reach", EVERYWHERE)

    def within(request: Request, service: LegacyCatalogue, jurisdiction: str | None):
        """The jurisdiction filter for a list or search: one named jurisdiction (outside a paid plan, at
        the Starter rate; outside Starter's country, refused), or else the plan's."""
        plan = reach(request)
        if jurisdiction is not None:
            plan.admit(jurisdiction)
            return jurisdiction
        return plan.within(j.id for j in service.jurisdictions())

    def applicable(request: Request, service: LegacyCatalogue, jurisdiction, as_of, source_id, version_id):
        """An applicable-law scope (api.applicable), asked for with scope=applicable: the records of other
        jurisdictions it admits are read like any other jurisdiction's under the plan."""
        named = source_id or (service.repository.version_owner(version_id) if version_id else None)
        scope = service.applicable_scope(jurisdiction, as_of, named=named)
        reach(request).admit(*sorted(scope.jurisdictions))
        return scope

    def check_source(request: Request, service: LegacyCatalogue, source_id: str) -> SourceDetail:
        view = service.source(source_id)
        reach(request).admit(view.jurisdiction_id)
        return view

    @contextmanager
    def change_session():
        with store.engine.begin() as connection:
            check_legacy_authority(connection, write=False)
            yield connection

    # Changes are public: plan countries do not narrow them (changes-contracts.md).
    if store.engine.dialect.name == "postgresql":
        app.include_router(create_changes_router(change_session))

    @app.get("/quota-policy")
    def quota_policy():
        return {
            "enforcement": "organisation",
            "algorithm": "token_bucket",
            "grouping": "organisation",
            "bytes": {
                "allowance": "bytes_per_day",
                "algorithm": "token_bucket",
                "capacity": "one day's bytes_per_day",
                "refill": "bytes_per_day spread evenly over 24 hours",
                "counted": "response body bytes as sent, before compression",
            },
            "note": (
                "Each organisation's access tier sets its requests a minute, burst, concurrent requests and "
                "data a day (bytes_per_day; see /tiers), shared by every key and app of the organisation "
                "across REST, MCP and bulk downloads. One key or app may use at most half the organisation's "
                "concurrent requests. Data a day refills continuously: a response that would go over it is "
                "refused. A refused request answers 429 with Retry-After."
            ),
        }

    @app.get("/tiers")
    def tier_catalogue():
        return {"tiers": tiers()}

    # The calling key and the access it reads under (G13), so a server can warn before the key expires.
    # It passes the gate like any other read and counts as one; it names only the credential the gate
    # checked, never its secret.
    @app.get("/key")
    def calling_key(request: Request) -> KeyView:
        access = getattr(request.state, "access", None)
        if access is None:
            return problem("credential_required", request_id(request))
        found = credentials(access["organisation"], access["credential"]) if credentials else None
        if found is None:
            raise PublicUnavailable("The credential cannot be described")
        tier = access.get("tier") or {}
        return KeyView(
            **found,
            organisation_id=access["organisation"],
            entitlement={
                "tier": {
                    "id": tier.get("id"),
                    "includes": tier.get("includes") or (),
                    "allowance": tier.get("allowance") or {},
                },
                "scope": access.get("scope") or {},
                "ends_at": access.get("ends_at"),
            },
        )

    # Jurisdictions and their memberships are reference data: plan countries do not narrow them.
    @app.get("/jurisdictions")
    def jurisdictions(
        request: Request, as_of: date | None = None, service: LegacyCatalogue = Depends(catalogue)
    ) -> tuple[JurisdictionView, ...]:
        return service.jurisdictions(as_of=as_of or datetime.now(UTC).date())

    @app.get("/jurisdictions/{jurisdiction_id}")
    def jurisdiction(
        request: Request,
        jurisdiction_id: str,
        as_of: date | None = None,
        service: LegacyCatalogue = Depends(catalogue),
    ) -> JurisdictionDetail:
        return service.jurisdiction(jurisdiction_id, as_of or datetime.now(UTC).date())

    @app.get("/sources")
    def sources(
        request: Request,
        jurisdiction: str | None = None,
        access: Literal["all", "open", "metadata"] = "all",
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=MAX_OFFSET),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> SourcePage:
        return service.sources(
            jurisdiction=within(request, service, jurisdiction), limit=limit, offset=offset, access=access
        )

    @app.get("/sources/{source_id}")
    def source(
        request: Request, source_id: str, service: LegacyCatalogue = Depends(catalogue)
    ) -> SourceDetail:
        return check_source(request, service, source_id)

    @app.get("/sources/{source_id}/relationships")
    def relationships(
        request: Request,
        source_id: str,
        kind: RelationKind | None = None,
        locator: str | None = Query(None, max_length=300),
        limit: int = Query(25, ge=1, le=100),
        cursor: str | None = Query(None, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> SourceRelationships:
        check_source(request, service, source_id)
        asked = dict(
            kinds=[kind] if kind else None,
            limit=limit,
            cursor=cursor,
            locator=locator,
            audience=audience(request),
        )
        page = service.relationships(source_id, **asked)
        said = settled(page.model_dump(mode="json"))

        def recheck() -> bool:
            """Immediately before the first byte (GRF-11): the record, every link on the page, each
            linked record and the count are as they were read. A link withdrawn, a record gone from
            public view or a list that moved in between: nothing of this answer is sent."""
            try:
                with session() as fresh:
                    return settled(fresh.relationships(source_id, **asked).model_dump(mode="json")) == said
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        return checked(request, page.model_dump_json().encode(), recheck, None)

    @app.get("/sources/{source_id}/propositions")
    def source_propositions(
        request: Request, source_id: str, service: LegacyCatalogue = Depends(catalogue)
    ) -> SourcePropositions:
        check_source(request, service, source_id)
        page = service.propositions(source_id)
        said = page.model_dump(mode="json")

        def recheck() -> bool:
            try:
                with session() as fresh:
                    return fresh.propositions(source_id).model_dump(mode="json") == said
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        return checked(request, page.model_dump_json().encode(), recheck, None)

    def register_of(jurisdiction: str):
        """A jurisdiction's court register, or None where none is written or it does not load: the court
        relation is then unknown, never guessed."""
        try:
            register = courts.load(jurisdiction)
        except ValueError:
            return None
        return register if register.courts else None

    @app.get("/propositions/{proposition_id}")
    def proposition_authority(
        request: Request,
        proposition_id: str = PathParam(pattern=PROPOSITION),
        forum: str | None = Query(None, min_length=1, max_length=100),
        forum_jurisdiction: str | None = Query(None, max_length=40),
        matter: str | None = Query(None, min_length=1, max_length=100),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> PropositionAuthority:
        if forum_jurisdiction is not None and not PLACE.fullmatch(forum_jurisdiction):
            raise InvalidSearch("forum_jurisdiction: a place code, such as `ke`, `ng-la` or `aa-ohada`")
        if forum is None and (forum_jurisdiction or matter):
            raise InvalidSearch("forum: name the court that `forum_jurisdiction` or `matter` is about")
        check_source(request, service, service.proposition_decision(proposition_id))
        # The day asked about is today: a day in the past is not offered (the public date control is off).
        asked = dict(
            on=datetime.now(UTC).date(), forum=forum, forum_jurisdiction=forum_jurisdiction, matter=matter
        )
        page = service.proposition(proposition_id, register_of, **asked)
        said = page.model_dump(mode="json")

        def recheck() -> bool:
            try:
                with session() as fresh:
                    return (
                        fresh.proposition(proposition_id, register_of, **asked).model_dump(mode="json")
                        == said
                    )
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        return checked(request, page.model_dump_json().encode(), recheck, None)

    @app.get("/sources/{source_id}/treatment-findings")
    def treatment_findings(
        request: Request,
        source_id: str,
        limit: int = Query(25, ge=1, le=100),
        cursor: str | None = Query(None, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> SourceFindings:
        check_source(request, service, source_id)
        asked = dict(limit=limit, cursor=cursor, audience=audience(request))
        page = service.findings(source_id, **asked)
        said = settled(page.model_dump(mode="json"))

        def recheck() -> bool:
            """Immediately before the first byte (GRF-11): the record, each citation, each finding on it
            and each other record are as they were read, or nothing of this answer is sent."""
            try:
                with session() as fresh:
                    return settled(fresh.findings(source_id, **asked).model_dump(mode="json")) == said
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        return checked(request, page.model_dump_json().encode(), recheck, None)

    @app.get("/sources/{source_id}/legal-changes")
    def legal_changes(
        request: Request,
        source_id: str,
        locator: str | None = Query(None, max_length=300),
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = Query(None, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> LegalChangePage:
        check_source(request, service, source_id)
        asked = dict(locator=locator, limit=limit, cursor=cursor)
        page = service.legal_changes(source_id, **asked)
        said = settled(page.model_dump(mode="json"))

        def recheck() -> bool:
            """Immediately before the first byte (GRF-11): each change, and each record it names, is as it
            was read, or nothing of this answer is sent."""
            try:
                with session() as fresh:
                    return settled(fresh.legal_changes(source_id, **asked).model_dump(mode="json")) == said
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        return checked(request, page.model_dump_json().encode(), recheck, None)

    @app.get("/sources/{source_id}/expressions")
    def expressions(
        request: Request, source_id: str, service: LegacyCatalogue = Depends(catalogue)
    ) -> ExpressionPage:
        check_source(request, service, source_id)
        return service.expressions(source_id)

    @app.get("/sources/{source_id}/versions")
    def versions(
        request: Request,
        source_id: str,
        as_of: date | None = None,
        language: str | None = LANGUAGE,
        expression_id: str | None = Query(None, min_length=3, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> VersionPage:
        check_source(request, service, source_id)
        page = service.versions(
            source_id, as_of=as_of, language=language, expression=expression_id, editions=True
        )
        payload = page.model_dump_json().encode()
        if len(payload) > MAX_SINGLE_RESPONSE_BYTES:
            raise ResultTooLarge("This record's texts are larger than one response may be")
        served = {(v.id, v.content_hash, v.prior_version_id) for v in page.items}

        def recheck() -> bool:
            """Immediately before the first byte: every text read is still public (its rights record
            may have changed since it was read)."""
            try:
                with session() as fresh:
                    current = fresh.versions(source_id)
            except SourceUnavailable:
                return False
            return served <= {(v.id, v.content_hash, v.prior_version_id) for v in current.items}

        # The tag covers the whole answer: the texts, their structure and the rights record.
        return checked(request, payload, recheck, f'"{hashlib.sha256(payload).hexdigest()}"')

    # Conditional requests (BUD-01): a matching If-None-Match answers 304 with no body, after the same
    # eligibility check as a full answer; nothing is cacheable by intermediaries (no-store).
    def unchanged(request: Request, tag: str) -> bool:
        # The weak comparison If-None-Match uses (RFC 9110, 13.1.2): W/"x" and "x" match each other, so an
        # evidence pack's or a check's weak tag, sent back as it came, matches too.
        offered = {t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")}
        return "*" in offered or tag.removeprefix("W/") in offered

    def checked(request: Request, payload: bytes, recheck, tag: str | None, kind=CheckedResponse) -> Response:
        """``tag`` None: an answer that is no cache validator (a page of a list, with its cursor)."""
        if tag is not None and unchanged(request, tag):
            if not recheck():
                raise SourceUnavailable("No longer public")
            return Response(status_code=304, headers={"ETag": tag})

        def refusal(status: int, detail: str):
            changed = "The record changed while this answer was being sent. Request it again."
            return problem("temporarily_unavailable", request_id(request), detail=changed)

        response = kind(payload, recheck, refusal=refusal)
        if tag is not None:
            response.headers["ETag"] = tag
        return response

    def unapplied_header(response: Response, service: LegacyCatalogue, source, version) -> Response:
        """X-Unapplied-Changes: how many reviewed later changes this text does not include (Phase 2B)."""
        count = service.changes_not_in(source.id, version.id)
        if count:
            response.headers["X-Unapplied-Changes"] = str(count)
        return response

    def still_public(version_id: str, content_hash: str):
        def recheck() -> bool:
            try:
                with session() as fresh:
                    version, _, _ = fresh.version(version_id)
            except SourceUnavailable:
                return False
            return version.content_hash == content_hash

        return recheck

    @app.get("/versions/{version_id}/text")
    def version_text(request: Request, version_id: str, service: LegacyCatalogue = Depends(catalogue)):
        version, source, _ = service.version(version_id)
        reach(request).admit(source.jurisdiction_id)
        payload = version.canonical_text.encode()
        if len(payload) > MAX_SINGLE_RESPONSE_BYTES:
            raise ResultTooLarge("This text is larger than one response may be")
        recheck = still_public(version.id, version.content_hash)
        return unapplied_header(
            checked(request, payload, recheck, f'"{version.content_hash}"', kind=CheckedText),
            service,
            source,
            version,
        )

    @app.get("/versions/{version_id}/structure")
    def version_structure(
        request: Request,
        version_id: str,
        limit: int = Query(100, ge=1, le=500),
        cursor: str | None = Query(None, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> StructurePage:
        page = service.structure(version_id, limit=limit, cursor=cursor)
        _, source, _ = service.version(version_id)
        reach(request).admit(source.jurisdiction_id)
        payload = page.model_dump_json().encode()
        tag = f'"{hashlib.sha256(payload).hexdigest()}"'
        version, _, _ = service.version(version_id)
        return unapplied_header(
            checked(request, payload, still_public(page.version_id, page.content_hash), tag),
            service,
            source,
            version,
        )

    @app.get("/anchors/{anchor_id}")
    def anchor(
        request: Request,
        anchor_id: str,
        as_of: date | None = None,
        service: LegacyCatalogue = Depends(catalogue),
    ) -> AnchorView:
        view = service.anchor(anchor_id, as_of=as_of) if as_of else service.anchor(anchor_id)
        _, source, _ = service.version(view.version_id)
        reach(request).admit(source.jurisdiction_id)
        payload = view.model_dump_json().encode()
        tag = f'"{hashlib.sha256(payload).hexdigest()}"'
        return checked(request, payload, still_public(view.version_id, view.content_hash), tag)

    @app.get("/search")
    def search(
        request: Request,
        q: str = Query(min_length=1, max_length=200),
        jurisdiction: str | None = None,
        access: Literal["all", "open", "metadata"] = "all",
        limit: int = Query(25, ge=1, le=100),
        offset: int = Query(0, ge=0, le=MAX_OFFSET),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> SearchPage:
        return service.search(
            q, jurisdiction=within(request, service, jurisdiction), limit=limit, offset=offset, access=access
        )

    @app.get("/search/text")
    def search_text(
        request: Request,
        q: str = Query(min_length=1, max_length=2000),
        jurisdiction: str | None = None,
        language: str | None = LANGUAGE,
        kinds: list[DocumentType] = Query([], alias="type"),
        statuses: list[LEGAL_STATUS] = Query([], alias="status"),
        as_of: date | None = None,
        year_from: int | None = Query(None, ge=1800, le=2200),
        year_to: int | None = Query(None, ge=1800, le=2200),
        source_id: str | None = Query(None, min_length=1, max_length=160),
        version_id: str | None = Query(None, min_length=1, max_length=160),
        law: Literal["applicable"] | None = Query(None, alias="scope"),
        limit: int = Query(25, ge=1, le=100),
        cursor: str | None = Query(None, max_length=200),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> TextSearchPage:
        if law is not None and jurisdiction is None:
            raise InvalidSearch(ONE_JURISDICTION)
        covered = within(request, service, jurisdiction)
        widened = applicable(request, service, jurisdiction, as_of, source_id, version_id) if law else None
        filters = text_index.Filters(
            jurisdictions=None
            if covered is None
            else (covered,)
            if isinstance(covered, str)
            else tuple(sorted(covered)),
            language=language,
            types=tuple(kinds),
            statuses=tuple(statuses),
            as_of=as_of,
            year_from=year_from,
            year_to=year_to,
            source_id=source_id,
            version_id=version_id,
        )
        page = service.search_text(q, filters, limit=limit, cursor=cursor, scope=widened)
        payload = page.model_dump_json().encode()
        served = {(hit.version_id, hit.content_hash) for hit in page.items}

        def recheck() -> bool:
            """Immediately before the first byte: every text quoted is still public."""
            with session() as fresh:
                return all(fresh.readable(version_id) == content_hash for version_id, content_hash in served)

        return checked(request, payload, recheck, f'"{hashlib.sha256(payload).hexdigest()}"')

    @app.get("/retrieve")
    def retrieve(
        request: Request,
        q: str = Query(min_length=1, max_length=2000),
        jurisdictions: list[str] = Query([], alias="jurisdiction"),
        language: str | None = LANGUAGE,
        kinds: list[DocumentType] = Query([], alias="type"),
        statuses: list[LEGAL_STATUS] = Query([], alias="status"),
        as_of: date | None = None,
        year_from: int | None = Query(None, ge=1800, le=2200),
        year_to: int | None = Query(None, ge=1800, le=2200),
        source_id: str | None = Query(None, min_length=1, max_length=160),
        version_id: str | None = Query(None, min_length=1, max_length=160),
        law: Literal["applicable"] | None = Query(None, alias="scope"),
        max_units: int = Query(10, ge=1, le=25),
        max_evidence_bytes: int = Query(49_152, ge=4_096, le=262_144),
        include: list[Literal["context", "expansion", "ranking"]] = Query([]),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> EvidencePack:
        if len(jurisdictions) > 10 or any(not 2 <= len(j) <= 40 for j in jurisdictions):
            raise InvalidSearch("jurisdiction: at most 10, each 2 to 40 characters")
        if law is not None and len(set(jurisdictions)) != 1:
            raise InvalidSearch(ONE_JURISDICTION)
        if jurisdictions:
            plan = reach(request)
            for jurisdiction in jurisdictions:
                plan.admit(jurisdiction)
            scope = tuple(sorted(set(jurisdictions)))
        else:
            within_plan = within(request, service, None)
            scope = (
                None
                if within_plan is None
                else (within_plan,)
                if isinstance(within_plan, str)
                else tuple(sorted(within_plan))
            )
        filters = text_index.Filters(
            jurisdictions=scope,
            language=language,
            types=tuple(kinds),
            statuses=tuple(statuses),
            as_of=as_of,
            year_from=year_from,
            year_to=year_to,
            source_id=source_id,
            version_id=version_id,
        )
        widened = (
            applicable(request, service, jurisdictions[0], as_of, source_id, version_id) if law else None
        )
        pack = Retriever(service).retrieve(
            EvidenceRequest(
                query=q,
                filters=filters,
                max_units=max_units,
                max_evidence_bytes=max_evidence_bytes,
                include=frozenset(include) or INCLUDE,
                scope=widened,
            )
        )
        payload = pack.model_dump_json().encode()
        served = {(unit.version_id, unit.content_hash) for unit in pack.evidence}

        def recheck() -> bool:
            """Immediately before the first byte: every text quoted is still public."""
            with session() as fresh:
                return all(fresh.readable(version_id) == content_hash for version_id, content_hash in served)

        return checked(request, payload, recheck, f'W/"{hashlib.sha256(payload).hexdigest()}"')

    @app.post("/currentness")
    def currentness(
        request: Request, body: CheckRequest, service: LegacyCatalogue = Depends(catalogue)
    ) -> CheckPage:
        connection = service.repository.connection
        told = Withdrawals(connection) if connection.dialect.name == "postgresql" else None
        checker = Checker(
            service,
            withdrawn=told.item if told and keyed(request) else None,
            merged=told.merged_item if told else None,
        )
        page = checker.check(body.items)
        reach(request).admit(*sorted(checker.jurisdictions))
        payload = page.model_dump_json().encode()
        served = checker.served

        def recheck() -> bool:
            if restrictions() != checker.lineage:
                return False
            with session() as fresh:
                return all(fresh.readable(version_id) == content_hash for version_id, content_hash in served)

        return checked(request, payload, recheck, f'W/"{hashlib.sha256(payload).hexdigest()}"')

    @app.get("/citations/{citation:path}")
    def citations(
        request: Request,
        citation: str = PathParam(max_length=MAX_CITATION),
        as_of: date | None = None,
        language: str | None = LANGUAGE,
        service: LegacyCatalogue = Depends(catalogue),
    ) -> CitationView:
        view = service.citations(citation, as_of=as_of, language=language)
        reach(request).admit(*(m.jurisdiction_id for m in view.matches))
        return view

    @app.get("/coverage")
    def coverage(service: LegacyCatalogue = Depends(catalogue)) -> CoverageView:
        return service.coverage()

    # Court registers (CPR-04) are reference data written in the repository, not corpus records: no plan
    # narrows them. A register that fails to load is unavailable, never stale; an entry changed after its
    # review loads, and is served as unreviewed.
    @app.get("/courts")
    def court_registers() -> CourtRegisters:
        try:
            return CourtRegisters(registers=[courts.summary(r) for r in courts.written()])
        except ValueError as error:
            raise PublicUnavailable("A court register is unavailable") from error

    @app.get("/courts/{jurisdiction}")
    def court_register(jurisdiction: str) -> CourtRegisterView:
        if not PLACE.fullmatch(jurisdiction):
            raise InvalidSearch("jurisdiction: a place code, such as `ke`, `ng-la` or `aa-ohada`")
        try:
            return courts.public(courts.load(jurisdiction))
        except ValueError as error:
            raise PublicUnavailable("This court register is unavailable") from error

    # The series records were published in (M11b-02): reference data, as court registers are, so no plan
    # narrows them. Hidden while the collection filter is switched off (changes.series.serving).
    def series_served():
        if not serving():
            raise StarletteHTTPException(status_code=404)

    @app.get("/series")
    def series_of_a_place(
        jurisdiction: str = Query(min_length=2, max_length=40),
        service: LegacyCatalogue = Depends(catalogue),
    ) -> SeriesList:
        series_served()
        if not PLACE.fullmatch(jurisdiction):
            raise InvalidSearch("jurisdiction: a place code, such as `ke`, `ng-la` or `aa-ohada`")
        return service.series_of(jurisdiction)

    @app.get("/series/{series_id}")
    def one_series(
        series_id: str = PathParam(max_length=120), service: LegacyCatalogue = Depends(catalogue)
    ) -> SeriesView:
        series_served()
        return service.series(series_id)

    @app.get("/rights/{source_id}")
    def rights(request: Request, source_id: str, service: LegacyCatalogue = Depends(catalogue)) -> RightsView:
        check_source(request, service, source_id)
        return service.rights(source_id)

    @app.get("/rights/{source_id}/history")
    def rights_history(
        request: Request, source_id: str, service: LegacyCatalogue = Depends(catalogue)
    ) -> RightsHistory:
        check_source(request, service, source_id)
        return service.rights_history(source_id)

    def bulk(request: Request) -> bool:
        """Whether the organisation's access includes bulk; never without the gate's word for it."""
        tier = getattr(request.state, "access", {}).get("tier") or {}
        return "bulk" in (tier.get("includes") or ())

    @app.get("/releases")
    def release_listing(request: Request):
        # Metadata releases download from /downloads on either domain (as the website's listing says),
        # keyless. Releases with full text are listed only to organisations with bulk access, for the
        # countries of their plan, and download from /bulk.
        plan = reach(request)
        listing = []
        for manifest in LegacyReleases(store, releases, bulk_text=bulk(request)).listing():
            text = holds_text(manifest)
            if text and not plan.covers(manifest["jurisdiction"]):
                continue
            where = "/api/v1/bulk" if text else "/downloads"
            manifest["download_base"] = where + manifest["download_base"].removeprefix("/releases")
            listing.append(manifest)
        return listing

    @app.get("/bulk/{release_id}/{jurisdiction}/{mode}/{filename}")
    def bulk_file(request: Request, release_id: str, jurisdiction: str, mode: str, filename: str):
        if not bulk(request):
            return problem("entitlement_required", request_id(request), detail=NOT_INCLUDED["bulk"])
        if not reach(request).covers(jurisdiction):
            return problem("jurisdiction_not_included", request_id(request))
        files = LegacyReleases(store, releases, bulk_text=True)
        try:
            path = files.file(release_id, jurisdiction, mode, filename)
        except ReleaseMissing:
            return problem("unavailable", request_id(request))
        except ReleaseWithdrawn:
            return problem("withdrawn", request_id(request))

        def recheck() -> bool:
            """Immediately before the first byte: the release is still current (REL-01)."""
            try:
                files.file(release_id, jurisdiction, mode, filename)
            except (ReleaseMissing, ReleaseWithdrawn):
                return False
            return True

        def refusal(status: int, detail: str):
            return problem("withdrawn" if status == 410 else "temporarily_unavailable", request_id(request))

        return CheckedFileResponse(path, recheck, refusal, filename=filename)

    def openapi():
        if app.openapi_schema is None:
            generated = get_openapi(
                title=app.title, version=app.version, description=app.description, routes=app.routes
            )
            app.openapi_schema = describe(generated)
        return app.openapi_schema

    app.openapi = openapi
    return app
