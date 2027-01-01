"""The website's own data path (MAC-01): what the public pages show, and nothing more.

Served at /site/v1 on the website's origin, and the public release files at /downloads. Anonymous by
design: a request carrying credentials is refused, so the path cannot become an API by accident.
Catalogue search and browse return pages of 20, pages 1–25 per query. A record can continue its
relationships in pages of 20 with a site cursor. Its case-law view pages its citations the same way.
A series list requires a jurisdiction and returns up to 500 public series. A series detail names
the publication and its public relations. These routes take no page size or export option. The
site change feed has its own continuation rules. Every response is ``no-store``, so a withdrawal
or permission change takes effect on the next request, and no CORS headers are sent. Errors are RFC
9457 problem details carrying the MAC-06 codes. Admission is the ACS-05 machinery in its own
``site`` class (``ALVARY_SITE_ADMISSION_CONFIG``), separate from any API allowance.

This path makes bulk copying slow and visible; it cannot make it impossible, since whatever a page
shows can be read by a program behaving like a browser.
"""

import hashlib
import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from api import courts, disclosure, reader
from api.admission import AdmissionConfig, AdmissionMiddleware, AdmissionStore
from api.catalogue import (
    FACETS,
    SEEN_WITH_EFFECTS,
    SORTS,
    InvalidSearch,
    LegacyCatalogue,
    SourceUnavailable,
    settled,
)
from api.emission import CheckedFileResponse, CheckedResponse
from api.project import project_info
from api.public_stats import PublicStats
from api.release_adapter import BULK_ELSEWHERE, BulkRequired, LegacyReleases, ReleaseMissing, ReleaseWithdrawn
from api.reports import LANGUAGE, Refused, Reports, checked, in_text
from api.repositories import EDGE_ORDER, LegacyRepository, PublicUnavailable, ResultTooLarge
from api.series import SeriesUnavailable
from api.store import Store, check_legacy_authority
from api.structure_guard import StructureGuard
from api.traffic import Traffic, automated
from changes.feed import FeedError
from changes.routes import create_router as create_changes_router
from changes.series import serving as series_served
from operations.precedent import PROPOSITION_ID
from rights import structure_holds
from rights.bytes import ByteLedger, Scope
from rights.database import PolicyNamespace

PAGE_SIZE = 20
# What sitemaps.org allows one file to list and one index to name. Its other limit, 50 MB, is out of reach:
# this many of the longest addresses the IDs and a host name allow come to 38.5 MB (tests/test_site.py).
MAX_SITEMAP_URLS = 50_000
MAX_SITEMAPS = 50_000
SITEMAP_RETRY_SECONDS = 5
SITEMAP_REST_PER_WALK_SECOND = 49  # so walks take at most 2% of an instance's time
MAX_PAGES = 25
MAX_REPORT_BYTES = 2048  # a reader report: up to 300 characters of words and a few names
ACCESS = {"all", "open", "metadata"}
# No public date selector before the dated-wording decision (QD05): the record page asks for the source
# edition only. The dated read stays in the API and MCP, where it is documented.
# Even then it opens only for the editions an approved cohort in use pins (operations.cohorts, AR04), so it
# is switched on, and back off, one language and edition at a time.
DATED_PASSAGES = False
# Whether "Changes to this law" says if the record's changes were checked (Q04-T5). Off: without it an
# empty list is told as it is today, with no statement either way.
# Opened by cohort too, as the dated control is.
COVERAGE_STATEMENTS = False
QUOTE_PROVISIONS = os.environ.get("ALVARY_QUOTE_PROVISIONS", "on") == "on"
FILTER_VALUE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,63}")
TEXT_ASKED = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}")  # an ID, as the schema bounds one


def opened(service, capability: str):
    """The editions one capability is open for on this site now: an approved cohort's, and no other."""
    from operations.cohorts import Opened

    return Opened(service, capability, "site")


TITLES = {
    "invalid_input": "The request is not valid",
    "beyond_bounds": "Past the end of what this page shows",
    "credential_not_accepted": "The website's data path takes no credentials",
    "unavailable": "Not available",
    "withdrawn": "Withdrawn",
    "result_too_large": "Too large for one page",
    "temporarily_unavailable": "Temporarily unavailable",
    "rate_limited": "Too many requests for now",
    "capacity_exhausted": "At capacity for now",
    "report_refused": "The report was not taken",
    "stale_cursor": "The list changed: start it again",
}


class SiteProblem(Exception):
    def __init__(self, status: int, code: str, detail: str, retry_after: int | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.retry_after = status, code, detail, retry_after


def problem(status: int, code: str, detail: str, request_id: str | None = None) -> JSONResponse:
    body = {
        "type": f"https://open.alvary.ai/docs/errors#{code}",
        "title": TITLES.get(code, "Request refused"),
        "status": status,
        "detail": detail,
        "code": code,
        "retryable": status in (429, 503),
        "request_id": request_id,
    }
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def _only(request: Request, *allowed: str) -> None:
    unknown = sorted(set(request.query_params) - set(allowed))
    if unknown:
        raise SiteProblem(400, "invalid_input", f"Unknown parameter: {', '.join(unknown)}")


def _page(value: str | None) -> int:
    if value is None:
        return 1
    if not re.fullmatch(r"[0-9]{1,9}", value) or int(value) < 1:
        raise SiteProblem(400, "invalid_input", "page must be a whole number from 1")
    if int(value) > MAX_PAGES:
        raise SiteProblem(
            400,
            "beyond_bounds",
            f"Only the first {MAX_PAGES} pages ({MAX_PAGES * PAGE_SIZE} results) are shown: refine the search.",
        )
    return int(value)


def _access(value: str | None) -> str:
    if value is None:
        return "all"
    if value not in ACCESS:
        raise SiteProblem(400, "invalid_input", "access must be all, open or metadata")
    return value


def _paged(result, page: int) -> dict:
    pages = min(MAX_PAGES, math.ceil(result.total / PAGE_SIZE)) if result.total else 0
    return {**result.model_dump(mode="json"), "page": page, "page_size": PAGE_SIZE, "last_page": pages}


def _names(service: LegacyCatalogue, facets: dict) -> dict:
    """Display names for the jurisdictions and languages offered as filters."""
    names = {}
    for facet, relation in (("jurisdiction", "jurisdictions"), ("language", "languages")):
        ids = list(facets.get(facet, {}))
        for row in service.repository.rows(relation, ids=ids) if ids else []:
            names[(facet, row["id"])] = row.get("name")
    return names


def _base(admission: AdmissionConfig | None, store: Store) -> FastAPI:
    """An app with the site's headers, credential refusal, problem errors and admission."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    if admission is not None:
        if store.engine.dialect.name != "postgresql":
            raise ValueError("Admission enforcement requires PostgreSQL")
        namespace = PolicyNamespace(_policy_schema())
        app.add_middleware(
            AdmissionMiddleware,
            config=admission,
            store=AdmissionStore(store.engine, namespace),
            route_class="site",
        )

    app.add_middleware(StructureGuard)

    @app.middleware("http")
    async def site_rules(request: Request, call_next):
        request_id = str(uuid4())
        request.state.request_id = request_id
        if "authorization" in request.headers:
            # Before admission: a refused credential is never charged and never looked up.
            response = problem(
                400,
                "credential_not_accepted",
                "The website's data path is anonymous. Machine access uses the API with a key.",
                request_id,
            )
        else:
            response = await call_next(request)
        if request.url.path.endswith("/text") and response.status_code == 200:
            # Prevent a controlling worker from replaying a previous local
            # response verbatim. This cannot defend against a malicious origin.
            nonce = request.headers.get("X-Reader-Request", "")
            if re.fullmatch("[a-f0-9]{32}", nonce):
                response.headers["X-Reader-Request"] = nonce
            if structure_holds.enabled():
                response.headers["X-Reader-Revalidate"] = "1"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(SiteProblem)
    async def site_problem(request, exception):
        response = problem(exception.status, exception.code, exception.detail, request.state.request_id)
        if exception.retry_after is not None:
            response.headers["Retry-After"] = str(exception.retry_after)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exception):
        return problem(400, "invalid_input", "The request is not valid", request.state.request_id)

    def merged_into(request) -> str | None:
        """For a GET naming a record merged into one that is public: that record (D2, 2026-12-06)."""
        source_id = request.path_params.get("source_id")
        if request.method != "GET" or not source_id or store.engine.dialect.name != "postgresql":
            return None
        from changes.feed import Withdrawals

        with store.engine.begin() as connection:
            check_legacy_authority(connection, write=False)
            return Withdrawals(connection).merge("source_id", source_id)

    @app.exception_handler(SourceUnavailable)
    async def missing(request, exception):
        # A record merged into another that is public: 410 withdrawn, naming the record to show instead,
        # for the website to replace the address (machine-access, site routes). Writes still answer 404.
        kept = await run_in_threadpool(merged_into, request)
        if kept is not None:
            detail = f"This record was merged into {kept}; use that record instead."
            response = problem(410, "withdrawn", detail, request.state.request_id)
            body = json.loads(response.body) | {"reason_code": "merged", "merged_into": kept}
            return JSONResponse(body, status_code=410, media_type="application/problem+json")
        # A day no reviewed wording settles says which question is open (Q04.4). Only a question about
        # the reviews of a public record gets this far: one about hidden evidence is never told.
        if question := getattr(exception, "question", None):
            response = problem(404, "unavailable", str(exception), request.state.request_id)
            return JSONResponse(
                json.loads(response.body) | {"reason_code": question},
                status_code=404,
                media_type="application/problem+json",
            )
        return problem(404, "unavailable", "Source not available", request.state.request_id)

    @app.exception_handler(InvalidSearch)
    async def invalid_search(request, exception):
        return problem(400, "invalid_input", str(exception), request.state.request_id)

    @app.exception_handler(ResultTooLarge)
    async def too_large(request, exception):
        return problem(413, "result_too_large", "Too large for one page", request.state.request_id)

    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(PublicUnavailable)
    async def unavailable(request, exception):
        return problem(
            503, "temporarily_unavailable", "Catalogue authority unavailable", request.state.request_id
        )

    return app


def _policy_schema() -> str:
    return os.getenv("ALVARY_POLICY_SCHEMA", "public")


def create_site_app(
    store: Store,
    release_root: Path,
    admission: AdmissionConfig | None = None,
    traffic: Traffic | None = None,
    reports: Reports | None = None,
    *,
    dated_reviews=None,
) -> FastAPI:
    app = _base(admission, store)
    ledger = (
        ByteLedger(store.engine, PolicyNamespace(_policy_schema()))
        if admission is not None and admission.byte_limits is not None
        else None
    )

    @contextmanager
    def catalogue():
        with store.engine.begin() as connection:
            yield LegacyCatalogue(LegacyRepository(disclosure.snapshot(connection)))

    def changed(request: Request):
        said = "The record changed while this answer was being sent. Request it again."
        asked = request.state.request_id
        return lambda status, detail: problem(503, "temporarily_unavailable", said, asked)

    app.router.route_class = disclosure.checked_route(catalogue, changed)

    @contextmanager
    def change_session():
        with store.engine.begin() as connection:
            check_legacy_authority(connection, write=False)
            yield connection

    if store.engine.dialect.name == "postgresql":  # the change log lives in PostgreSQL
        app.include_router(create_changes_router(change_session, cards=True))

    @app.get("/project")
    def project(request: Request):
        _only(request)
        return project_info()

    @app.get("/coverage")
    def coverage(request: Request):
        _only(request)
        with catalogue() as service:
            return service.coverage()

    stats = PublicStats(
        store.engine,
        catalogue,
        change_session if store.engine.dialect.name == "postgresql" else None,
        PolicyNamespace(_policy_schema()),
    )

    @app.get("/stats")
    def public_stats(request: Request):
        """The home page's live totals (api.public_stats): worked out at most every 30 seconds."""
        _only(request)
        return stats.current()

    def _browse(request: Request, query: str | None):
        page = _page(request.query_params.get("page"))
        sort = request.query_params.get("sort", "relevance" if query else "title")
        if sort not in SORTS:
            raise SiteProblem(400, "invalid_input", "sort must be relevance, newest, oldest or title")
        filters = {}
        for name in FACETS:
            value = request.query_params.get(name)
            if value is not None and not FILTER_VALUE.fullmatch(value):
                raise SiteProblem(400, "invalid_input", f"{name} is not a valid filter value")
            filters[name] = value
        if filters["access"] is not None:
            _access(filters["access"])
        if filters["access"] == "all":
            filters["access"] = None
        with catalogue() as service:
            result, facets = service.browse(
                query=query, filters=filters, sort=sort, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
            )
            names = _names(service, facets)
        return {
            **_paged(result, page),
            "sort": sort,
            "facets": {
                name: [{"value": v, "count": n, "label": names.get((name, v))} for v, n in counts.items()]
                for name, counts in facets.items()
            },
        }

    @app.get("/search")
    def search(request: Request):
        _only(request, "q", "page", "sort", *FACETS)
        q = request.query_params.get("q", "")
        if not 1 <= len(q) <= 200:
            raise SiteProblem(400, "invalid_input", "q must be 1 to 200 characters")
        found = _browse(request, q)
        # The report panel's search for the law that changed a record is not a reader's search: not counted.
        if traffic is not None and found["page"] == 1 and not request.headers.get("x-report-search"):
            # Whether it found anything and the country chosen, if that country is one offered: never the words.
            chosen = request.query_params.get("jurisdiction")
            offered = any(f["value"] == chosen for f in found["facets"].get("jurisdiction", ()))
            traffic.searched(request.scope, chosen if offered else None, found["total"] > 0)
        return found

    @app.get("/sources")
    def sources(request: Request):
        _only(request, "page", "sort", *FACETS)
        return _browse(request, None)

    @app.get("/sources/{source_id}")
    def source(source_id: str, request: Request, response: Response):
        _only(request)
        with catalogue() as service:
            view = service.source(source_id)
            repository = service.repository
            authority = repository.rows("authorities", ids=[view.authority_id])
            jurisdiction = repository.rows("jurisdictions", ids=[view.jurisdiction_id])
            language = repository.rows("languages", ids=[view.language])
        if traffic is not None:
            result = request.headers.get("x-search-result", "")
            traffic.record_opened(request.scope, view.id, view.jurisdiction_id, result)
        if reports is not None:
            # What a report on this record must send back (api.reports): the page shows reporting only with it.
            response.headers["X-Report-Ticket"] = reports.ticket(view.id)
        # Plain names beside the identifiers, for the record page.
        return {
            **view.model_dump(mode="json"),
            "authority_name": authority[0].get("name") if authority else None,
            "jurisdiction_name": jurisdiction[0].get("name") if jurisdiction else None,
            "language_name": language[0].get("name") if language else None,
        }

    def _text(request: Request, source_id: str, payload: bytes, served: tuple[str, str] | None, verify=None):
        """A record's text as read, sent only if it is still public when sending starts (REL-01).
        ``served`` is the text's ID and hash, or None where the answer holds no text."""
        if len(payload) > reader.MAX_TEXT_BYTES:
            raise SiteProblem(413, "result_too_large", "This source's text is too large for one page")
        asked = request.state.request_id

        def recheck():
            try:
                with catalogue() as fresh:
                    return fresh.still_served(source_id, *(served or ())) and (
                        verify is None or verify(fresh)
                    )
            except SourceUnavailable:
                return False

        def refusal(status: int, detail: str):
            changed = "The record changed while this answer was being sent. Request it again."
            return problem(503, "temporarily_unavailable", changed if status == 409 else detail, asked)

        def limited(status: int, detail: str, retry_after: int):
            code, said = (
                ("rate_limited", "The allowance for reading texts is used up for now")
                if status == 429
                else ("capacity_exhausted", "The service is at capacity for now")
            )
            response = problem(status, code, said, asked)
            response.headers["Retry-After"] = str(retry_after)
            return response

        def read():
            # Every text served is one text read (PRD-08): counted once the answer is allowed out.
            traffic.text_read(request.scope, source_id)

        limits = admission.byte_limits if admission is not None else None
        identity = getattr(request.state, "admission_identity", None)
        scopes = (
            [
                Scope(identity, limits.capacity, limits.refill_per_minute),
                Scope("global:bytes", limits.global_capacity, limits.global_refill_per_minute),
            ]
            if limits is not None and identity is not None
            else None
        )
        return CheckedResponse(
            payload,
            disclosure.of(request, recheck),
            ledger=ledger,
            scopes=scopes,
            lease_seconds=limits.emission_lease_seconds if limits is not None else None,
            charged=admission is not None and served is not None,
            refusal=refusal,
            limited=limited,
            on_emit=read if traffic is not None and served is not None else None,
        )

    @app.get("/sources/{source_id}/text")
    def text(source_id: str, request: Request):
        """The record page's text (PRD-02): one public text with what the page lays it out from, as
        ``reader-1``. `version` or `language` ask for one; a text the record does not have is not an
        error: the answer says what was missed and holds the text the page opens instead."""
        dated = DATED_PASSAGES and QUOTE_PROVISIONS and dated_reviews is not None
        by_day = dated and "as_of" in request.query_params  # with it, `anchor` names the provision meant
        _only(
            request, "version", "language", *(("as_of",) if dated else ()), *(("anchor",) if by_day else ())
        )
        asked = {
            name: request.query_params.get(name)
            for name in ("version", "language", *(("anchor",) if by_day else ()))
        }
        for name, value in asked.items():
            if value is not None and not TEXT_ASKED.fullmatch(value):
                raise SiteProblem(400, "invalid_input", f"{name} is not a valid value")
        if by_day:
            from api.dated_reading import read

            try:
                day = date.fromisoformat(request.query_params["as_of"])
                if (
                    not asked["language"]
                    or day.isoformat() != request.query_params["as_of"]
                    or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params)
                ):
                    raise ValueError
            except ValueError as exc:
                raise SiteProblem(
                    400, "invalid_input", "Name one language and one day in YYYY-MM-DD form."
                ) from exc

            def resolve(service):
                return read(
                    service, dated_reviews, source_id, asked["language"], day, asked["version"],
                    anchor=asked["anchor"], within=opened(service, "dated_passages"),
                )  # fmt: skip

            with catalogue() as service:
                answer = resolve(service)
            shown = answer["text"]
            return _text(
                request,
                source_id,
                reader.text_payload(answer),
                (shown["id"], shown["content_hash"]),
                verify=lambda fresh: resolve(fresh) == answer,
            )
        with catalogue() as service:
            answer = service.reading(source_id, version_id=asked["version"], language=asked["language"])
            stamp = getattr(service, "preference_stamp", None)
            edition = answer["text"]["id"] if answer["text"] else None
            dated_here = DATED_PASSAGES and edition in opened(service, "dated_passages")
            coverage_here = COVERAGE_STATEMENTS and edition in opened(service, "coverage_statements")
        # Omit the capability by default so older and cached responses also fail closed.
        if not QUOTE_PROVISIONS:
            answer = answer | {"quote_provisions": False}
        elif dated_here:
            answer = answer | {"dated_passages": True}
            if dated_reviews is not None:
                answer["dated_readings"] = True
        if coverage_here:
            answer = answer | {"coverage_statements": True}
        payload = reader.text_payload(answer)
        shown = answer["text"]
        served = (shown["id"], shown["content_hash"]) if shown else None
        return _text(
            request,
            source_id,
            payload,
            served,
            verify=(lambda fresh: fresh.reading_preferences(source_id) == stamp)
            if stamp is not None
            else None,
        )

    @app.get("/sources/{source_id}/passage")
    def passage(source_id: str, request: Request):
        """One exact provision. Never fall back to a different text or language."""
        if not QUOTE_PROVISIONS:
            raise SourceUnavailable("Passage unavailable")
        _only(request, "version", "anchor", *(("as_of",) if DATED_PASSAGES else ()))
        q = request.query_params
        if any(len(q.getlist(k)) != 1 for k in q) or not all(
            TEXT_ASKED.fullmatch(q.get(k, "")) for k in ("version", "anchor")
        ):
            raise SiteProblem(400, "invalid_input", "Name one edition and one passage.")
        try:
            day = date.fromisoformat(q["as_of"]) if "as_of" in q else None
            if day and day.isoformat() != q["as_of"]:
                raise ValueError
        except ValueError as exc:
            raise SiteProblem(400, "invalid_input", "Use a date in YYYY-MM-DD form.") from exc

        def resolve(service):
            row = service.repository.node(q["anchor"])
            if not row or row["source_id"] != source_id or row["version_id"] != q["version"]:
                raise SourceUnavailable("Passage unavailable")
            view = service.anchor(q["anchor"], as_of=day)
            if view.kind not in {"section", "article", "regulation", "rule"}:
                raise SourceUnavailable("Passage unavailable")
            edition, source, _ = service.version(view.version_id)
            within = opened(service, "dated_passages") if day else ()
            if day and view.version_id not in within:
                raise SourceUnavailable("Passage unavailable")
            context = None
            if dated_reviews is not None and day:
                from api.dated_reading import choose

                context = choose(
                    service, dated_reviews, source_id, edition.language, day, explicit=edition.id,
                    anchor=view.anchor_id, within=within,
                )  # fmt: skip
                if context["anchor"] != view.anchor_id:
                    raise SourceUnavailable("The provision has no matching date review")
            return (
                context,
                view,
                edition.language,
                edition.effective_from,
                edition.effective_until,
                source.jurisdiction_id,
            )

        with catalogue() as service:
            snapshot = resolve(service)
            context, view, language, since, until, jurisdiction = snapshot
        payload = {
            k: getattr(view, k)
            for k in (
                "version_id",
                "anchor_id",
                "locator",
                "citation",
                "text",
                "start_byte",
                "end_byte",
                "content_hash",
                "span_hash",
                "official_url",
                "attribution_text",
                "attribution_required",
                "warnings",
                "unapplied_changes_total",
            )
        }
        payload["jurisdiction"] = jurisdiction
        payload["language"] = language
        payload["effective_from"] = since.isoformat() if since else None
        payload["effective_until"] = until.isoformat() if until else None
        payload["as_of"] = q.get("as_of")
        payload["warnings"] = list(view.warnings or ())
        payload["warnings"].extend(c.statement for c in (view.unapplied_changes or ()))
        if day and since and day < since:
            payload["warnings"].append(
                "This edition starts after the requested day. It is shown only as a source."
            )
        if day and until and day >= until:
            payload["warnings"].append(
                "This edition ended by the requested day. It is shown only as a source."
            )
        if context:
            payload["dated_context"] = context
            from api.dated_reading import INCOMPLETE

            if INCOMPLETE in context["warnings"]:
                # Never use a hidden supporting instrument to explain the gap.
                payload["warnings"] = []
                payload["unapplied_changes_total"] = None
            payload["warnings"].extend(context["warnings"])
        payload["warnings"] = list(dict.fromkeys(payload["warnings"]))
        payload["context_hash"] = hashlib.sha256(
            reader.text_payload(payload) + view.model_dump_json().encode()
        ).hexdigest()
        return _text(
            request,
            source_id,
            reader.text_payload(payload),
            (view.version_id, view.content_hash),
            verify=lambda fresh: resolve(fresh) == snapshot,
        )

    @app.get("/sources/{source_id}/comparison")
    def comparison(source_id: str, request: Request):
        """One provision on two days, as two exact passages (Q04-T8). Off with the dated control."""
        if not (DATED_PASSAGES and QUOTE_PROVISIONS and dated_reviews is not None):
            raise SourceUnavailable("Comparison unavailable")
        _only(request, "language", "from", "to", "anchor")
        q = request.query_params
        try:
            if any(len(q.getlist(k)) != 1 for k in ("language", "from", "to")) or not TEXT_ASKED.fullmatch(
                q["language"]
            ):
                raise ValueError
            if "anchor" in q and (len(q.getlist("anchor")) != 1 or not TEXT_ASKED.fullmatch(q["anchor"])):
                raise ValueError
            days = [date.fromisoformat(q[k]) for k in ("from", "to")]
            if [d.isoformat() for d in days] != [q["from"], q["to"]] or days[0] == days[1]:
                raise ValueError
        except ValueError as exc:
            raise SiteProblem(
                400, "invalid_input", "Name one language and two different days in YYYY-MM-DD form."
            ) from exc
        from api.dated_reading import compare

        def read(service):
            return compare(
                service, dated_reviews, source_id, q["language"], days, q.get("anchor"),
                within=opened(service, "dated_passages"),
            )  # fmt: skip

        with catalogue() as service:
            answer = read(service)
        asked_as = request.state.request_id

        def recheck() -> bool:
            # Just before the first byte: both sides as they were read, or nothing is sent. A pair is
            # never sent with one side changed or gone.
            try:
                with catalogue() as fresh:
                    return read(fresh) == answer
            except SourceUnavailable:
                return False

        def refusal(status: int, detail: str):
            changed = "A source changed while this answer was being sent. Request it again."
            return problem(503, "temporarily_unavailable", changed, asked_as)

        payload = json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()
        return CheckedResponse(payload, disclosure.of(request, recheck), refusal=refusal)

    @app.post("/sources/{source_id}/cited")
    def cited(source_id: str, request: Request):
        """A citation copied with the record page's button: added to the day's count, and nothing else kept."""
        _only(request)
        with catalogue() as service:
            view = service.source(source_id)
        if traffic is not None:
            traffic.cited(request.scope, view.jurisdiction_id)
        return Response(status_code=204)

    @app.post("/sources/{source_id}/reports")
    async def report(source_id: str, request: Request):
        """A reader report (api.reports): 202 with what became of it, or a problem. Its body is never logged."""
        _only(request)
        if reports is None:
            raise SiteProblem(404, "unavailable", "Reports are not taken here")
        body = b""
        async for chunk in request.stream():  # read no further than a report can be
            body += chunk
            if len(body) > MAX_REPORT_BYTES:
                break
        try:
            return await run_in_threadpool(_report, source_id, request, body)
        except Refused as refused:
            if traffic is not None:
                traffic.reported(refused.outcome)
            status = 400 if refused.outcome == "invalid" else 403
            code = "invalid_input" if refused.outcome == "invalid" else "report_refused"
            raise SiteProblem(status, code, refused.detail) from None

    def _report(source_id: str, request: Request, body: bytes) -> JSONResponse:
        if len(body) > MAX_REPORT_BYTES:
            raise Refused("invalid", "The report is too long.")
        try:
            sent = json.loads(body)
        except ValueError:
            raise Refused("invalid", "Send the report as JSON.") from None
        report = checked(sent)
        # Sent by a person's browser from the record page: a program is counted with the bots, not heard.
        agent = request.headers.get("user-agent", "")
        if automated(agent) or request.headers.get("sec-fetch-site") != "same-origin":
            raise Refused("not_a_page", "Reports are taken from the record page.")
        if not reports.ticket_good(sent.get("ticket"), source_id):
            raise Refused("no_ticket", "The page is out of date. Reload it and report again.")
        with catalogue() as service:
            service.source(source_id)  # unknown or withdrawn: 404, as its page
            if report["changed_by"] is not None:
                if report["changed_by"] == source_id:
                    raise Refused("invalid", "Choose the law that changed this one.")
                try:
                    service.source(report["changed_by"])
                except SourceUnavailable:
                    raise Refused("invalid", "That law is not on OpenAlvary.") from None
            if report["text_id"] is not None:
                answer = service.reading(source_id, version_id=report["text_id"])
                if in_text(report, answer):
                    language = answer["text"].get("language") or ""
                    report["language"] = language.lower() if LANGUAGE.fullmatch(language.lower()) else None
                elif report["scope"] == "record":
                    report["text_id"] = report["language"] = (
                        None  # the page's text changed: the record is still meant
                    )
                else:
                    raise Refused(
                        "not_in_text", "Those words are not in this text. Reload the page and try again."
                    )
            else:
                report["language"] = None
        network = reports.network(request.scope)
        if network is None:  # without it no limit could hold: never the case behind the load balancer
            raise Refused("no_network", "The report could not be taken. Please try again later.")
        outcome = reports.record(source_id, report, network)
        if traffic is not None:
            traffic.reported(outcome, report["reason"])
        return JSONResponse({"outcome": "taken" if outcome == "taken_first" else outcome}, status_code=202)

    def tied(service, page) -> list[dict]:
        """A page's links as the record page shows them: each that restates reviewed changes to a law's
        words says how many and which parts (GRF-11, one event, two views; ``effects``). Read with the
        links in one request, so a link and its changes are of one moment."""
        items = []
        for item in page.items:
            shown = item.model_dump(mode="json")
            stored, later = SEEN_WITH_EFFECTS.get(item.kind, (None, False))
            if stored and item.assertion_id is None:
                newer, older = (page.source_id, item.source_id) if later else (item.source_id, page.source_id)
                effects = service.link_summary(newer, stored, older)
                if effects:
                    shown["effects"] = effects
            items.append(shown)
        return items

    @app.get("/sources/{source_id}/relationships")
    def relationships(source_id: str, request: Request):
        """The record page's history: its links (a page), and apart from them the first page of the
        instruments made under it, which may be many; each with the cursor that continues it. With
        ``list`` (``links`` or ``enables``), one page of that list alone: all of it, or the links of one
        ``kind``, continued from ``cursor`` (M9d-1). A list that changed since the page before answers
        409 ``stale_cursor``: the page starts it again, so it never shows a mix of the old and the new."""
        _only(request, "list", "kind", "cursor")
        which, kind, cursor = (request.query_params.get(name) for name in ("list", "kind", "cursor"))
        own = set(EDGE_ORDER) - {"enables"}
        if which is None:
            if kind is not None or cursor is not None:
                raise SiteProblem(400, "invalid_input", "kind and cursor need list (links or enables)")
        elif which not in ("links", "enables"):
            raise SiteProblem(400, "invalid_input", "list is links or enables")
        elif kind is not None and (which == "enables" or kind not in own):
            raise SiteProblem(400, "invalid_input", "kind is one of the kinds of link the list shows")
        elif cursor is not None and not 1 <= len(cursor) <= 200:
            raise SiteProblem(400, "invalid_input", "Invalid cursor")

        def read(service) -> dict:
            # The website's cursors are its own: sealed for it, no use to an API caller or the tools.
            asked = dict(limit=PAGE_SIZE, audience="site")
            if which is not None:
                kinds = {"enables"} if which == "enables" else {kind} if kind else own
                page = service.relationships(source_id, kinds=kinds, cursor=cursor, current=False, **asked)
                return {
                    "source_id": page.source_id,
                    "list": which,
                    "kind": kind,
                    "total": page.total,
                    "items": tied(service, page),
                    "next_cursor": page.next_cursor,
                }
            links = service.relationships(source_id, kinds=own, **asked)
            enabled = service.relationships(source_id, kinds={"enables"}, current=False, **asked)
            return {
                **links.model_dump(mode="json", exclude={"items"}),
                "items": tied(service, links),
                "enables": [item.model_dump(mode="json") for item in enabled.items],
                "enables_total": enabled.total,
                "enables_next_cursor": enabled.next_cursor,
            }

        return settled_answer(request, read)

    def settled_answer(request: Request, read) -> CheckedResponse:
        """What ``read`` finds, sent only if a fresh reading just before the first byte finds the same
        (GRF-11)."""
        try:
            with catalogue() as service:
                answer = read(service)
        except FeedError as refused:
            raise SiteProblem(refused.status, refused.code, refused.detail) from None
        said, asked_as = settled(answer), request.state.request_id

        def recheck() -> bool:
            try:
                with catalogue() as fresh:
                    return settled(read(fresh)) == said
            except (SourceUnavailable, InvalidSearch, FeedError):
                return False

        def refusal(status: int, detail: str):
            changed = "The record changed while this answer was being sent. Request it again."
            return problem(503, "temporarily_unavailable", changed, asked_as)

        payload = json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()
        return CheckedResponse(payload, disclosure.of(request, recheck), refusal=refusal)

    @app.get("/sources/{source_id}/case-law")
    def case_law(source_id: str, request: Request):
        """A judgment's page, "What it decided" and "How judgments treat one another": its reviewed
        propositions (EDT-06), and its reviewed citations with other public judgments, a page at a time,
        each with its findings (EDT-07) or none: then it is not assessed. ``courts`` and ``matters`` name
        those a finding is limited to; ``forums`` are the courts a reader may ask about. A reviewer's own
        words are in none of it. A list that changed since the page before answers 409 ``stale_cursor``."""
        _only(request, "cursor")
        cursor = request.query_params.get("cursor")
        if cursor is not None and not 1 <= len(cursor) <= 200:
            raise SiteProblem(400, "invalid_input", "Invalid cursor")
        today = datetime.now(UTC).date()

        def read(service) -> dict:
            asked = dict(limit=PAGE_SIZE, audience="site", every=True)
            found = service.findings(source_id, cursor=cursor, **asked)
            # A judgment may cite many laws before it cites a judgment: a few pages of them are passed over.
            for _ in range(4):
                if found.items or not found.next_cursor:
                    break
                found = service.findings(source_id, cursor=found.next_cursor, **asked)
            items = [item.model_dump(mode="json") for item in found.items]
            limited = [f for i in items for f in (*i["treatments"], *i["procedure"], *i["unresolved"])]
            answer = {
                "source_id": found.source_id,
                "findings": items,
                "next_cursor": found.next_cursor,
                "courts": {f["forum"]: courts.court_name(f["forum"]) for f in limited if f["forum"]},
                "matters": {
                    f["matter"]: courts.matter_name(f["forum_jurisdiction"], f["matter"])
                    for f in limited
                    if f["matter"] and f["forum_jurisdiction"]
                },
            }
            if cursor is None:
                decided = service.propositions(source_id)
                answer["propositions"] = [item.model_dump(mode="json") for item in decided.items]
                answer["forums"] = []
                if any(item.state == "reviewed" for item in decided.items):
                    place = service.source(source_id).jurisdiction_id
                    answer["forums"] = [
                        forum | {"jurisdiction_name": _place_name(service, forum["jurisdiction"])}
                        for forum in courts.forums(place, today)
                    ]
            return answer

        return settled_answer(request, read)

    @app.get("/propositions/{proposition_id}")
    def proposition(proposition_id: str, request: Request):
        """What weight one reviewed passage has in the court a reader asks about, today: how the deciding
        court bears on that court, and whether this passage itself was assessed there. Two answers,
        neither inferred from the other (EDT-06)."""
        _only(request, "forum", "forum_jurisdiction", "matter")
        asked = {
            name: request.query_params.get(name) or None for name in ("forum", "forum_jurisdiction", "matter")
        }
        if (
            not re.fullmatch(PROPOSITION_ID, proposition_id)
            or not (asked["forum"] and asked["forum_jurisdiction"])
            or any(value and len(value) > 100 for value in asked.values())
            or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]{1,12})?", asked["forum_jurisdiction"])
        ):
            raise SiteProblem(400, "invalid_input", "Name a passage, a court and its jurisdiction")
        today = datetime.now(UTC).date()

        def read(service) -> dict:
            view = service.proposition(proposition_id, courts.known, on=today, **asked)
            relation = view.court_relation
            return {
                "proposition_id": proposition_id,
                "state": view.decided.state,
                "deciding_court": courts.court_name(relation.deciding_court),
                "forum": courts.court_name(asked["forum"]),
                "relation": relation.state,
                "applies": view.applies_here.state,
                "on": relation.on.isoformat(),
            }

        return settled_answer(request, read)

    @app.get("/sources/{source_id}/legal-changes")
    def legal_changes(source_id: str, request: Request):
        """The record page's "Changes to this law": what later laws did to its words (Phase 2B), the
        first hundred reviewed changes as they now stand, newest first. A corrected answer is left out
        before the hundred are chosen (AR25). ``version_summaries`` counts every current change by what
        each edition includes, those outside the hundred too (Q04.2, bounded summary)."""
        _only(request)

        def read(service) -> dict:
            page = service.legal_changes(source_id, limit=100, current=True, page_words=None)
            payload = page.model_dump(mode="json", exclude={"next_cursor"})
            payload["version_summaries"] = []
            direct = [item for item in page.items if item.relation == "direct"]
            for edition in direct[0].texts if direct else ():
                counts = service.changes_in(
                    page.source_id, edition.version_id, {item.event_id for item in direct}
                )
                payload["version_summaries"].append(
                    {
                        "version_id": edition.version_id,
                        "language": edition.language,
                        "content_hash": edition.content_hash,
                        **counts,
                    }
                )
            if COVERAGE_STATEMENTS:
                from operations.coverage import coverage

                # By language: a statement may be made for one language's readers only.
                within = opened(service, "coverage_statements")
                languages = {t["language"] for t in service.reading(source_id)["texts"] if t["id"] in within}
                if languages:
                    payload["coverage"] = {
                        language: coverage(service, page.source_id, language)
                        for language in sorted(languages)
                    }
            return payload

        return settled_answer(request, read)

    # The series records were published in (M11b-02; api.series). One answer for a series that is
    # unknown, not yet checked, a duplicate, or has no public record; and for every series while the
    # collection filter is switched off.
    NO_SERIES = "There is no such series, or it is not public."

    def _place_name(service, jurisdiction_id: str) -> str | None:
        found = service.repository.rows("jurisdictions", ids=[jurisdiction_id])
        return found[0].get("name") if found else None

    @app.get("/series")
    def series_of_a_place(request: Request):
        _only(request, "jurisdiction")
        place = request.query_params.get("jurisdiction") or ""
        if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]{1,12})?", place):
            raise SiteProblem(400, "invalid_input", "jurisdiction must be a place code, such as ng")
        if not series_served():
            return {"jurisdiction_id": place, "jurisdiction_name": None, "items": []}

        def read(service) -> dict:
            found = service.series_of(place)
            return {
                "jurisdiction_id": place,
                "jurisdiction_name": _place_name(service, place),
                **found.model_dump(mode="json"),
            }

        with catalogue() as service:
            answer = read(service)
        return _as_read(request, read, answer)

    def _as_read(request: Request, read, answer: dict):
        """A series answer, sent only if it is still what a fresh read gives immediately before the first
        byte: a series whose last public record was withdrawn or held meanwhile is not named (W20)."""
        said, asked_as = settled(answer), request.state.request_id

        def recheck() -> bool:
            if not series_served():
                return False
            try:
                with catalogue() as fresh:
                    return settled(read(fresh)) == said
            except (SeriesUnavailable, SourceUnavailable, InvalidSearch, FeedError):
                return False

        def refusal(status: int, detail: str):
            changed = "The list changed while this answer was being sent. Request it again."
            return problem(503, "temporarily_unavailable", changed, asked_as)

        payload = json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()
        return CheckedResponse(payload, disclosure.of(request, recheck), refusal=refusal)

    @app.get("/series/{series_id}")
    def one_series(series_id: str, request: Request):
        _only(request)
        if len(series_id) > 120 or not series_served():
            raise SiteProblem(404, "unavailable", NO_SERIES)

        def read(service) -> dict:
            view = service.series(series_id)
            return {
                **view.model_dump(mode="json"),
                "jurisdiction_name": _place_name(service, view.jurisdiction_id),
            }

        with catalogue() as service:
            try:
                answer = read(service)
            except SeriesUnavailable:
                raise SiteProblem(404, "unavailable", NO_SERIES) from None
        return _as_read(request, read, answer)

    @app.get("/series/{series_id}/records")
    def series_records(series_id: str, request: Request):
        """The records its page lists, a page at a time. Whether there are more, and never how many."""
        _only(request, "page")
        page = _page(request.query_params.get("page"))
        if len(series_id) > 120 or not series_served():
            raise SiteProblem(404, "unavailable", NO_SERIES)

        def read(service) -> dict:
            items, printed, more = service.series_records(series_id, PAGE_SIZE, (page - 1) * PAGE_SIZE)
            return {
                "page": page,
                "more": more and page < MAX_PAGES,
                "items": [item.model_dump(mode="json") | {"appearance": printed[item.id]} for item in items],
            }

        with catalogue() as service:
            try:
                answer = read(service)
            except SeriesUnavailable:
                raise SiteProblem(404, "unavailable", NO_SERIES) from None
        return _as_read(request, read, answer)

    @app.get("/rights/{source_id}")
    def rights(source_id: str, request: Request):
        _only(request)
        with catalogue() as service:
            return service.rights(source_id)

    @app.get("/releases")
    def releases(request: Request):
        _only(request)
        listing = LegacyReleases(store, release_root).listing()
        for manifest in listing:
            manifest["download_base"] = "/downloads" + manifest["download_base"].removeprefix("/releases")
        return listing

    return app


def _sitemap_document(root: str, item: str, addresses: Iterable[str]) -> Response:
    entries = "".join(f"<{item}><loc>{escape(address)}</loc></{item}>" for address in addresses)
    body = f'<?xml version="1.0" encoding="UTF-8"?><{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</{root}>'
    return Response(body, media_type="application/xml")


def _sitemap(base: str, pages: Iterable[str], source_ids: Iterable[str]) -> Response:
    paths = (*pages, *(f"/sources/{quote(source_id)}" for source_id in source_ids))
    return _sitemap_document("urlset", "url", (base + path for path in paths))


def create_sitemap_app(
    store: Store,
    pages: Sequence[str],
    origin: Callable[[Request], str],
    admission: AdmissionConfig | None = None,
) -> FastAPI:
    """/sitemap.xml: every public page a reader can open, so search engines find each source's record.
    Past what one file may list it is an index of /sitemap-1.xml, /sitemap-2.xml and so on, which stand at
    the root because a sitemap may only list addresses below its own directory. Each is the pages and then
    the records in ID order, cut into files, so a record's file can change as records come and go.

    It names records, so it is worked out for each request and kept nowhere (F01): a withdrawn record
    is gone from the next answer. What keeps that affordable however large the catalogue grows: the
    database sends back only the IDs; the request is admitted like the rest of the path; and an instance
    walks the records one at a time, the index and the files alike, resting after each walk in proportion
    to its length, so walks take a small share of its time whoever asks. Anyone asking meanwhile is told
    when to come back, which search engines do, rather than held waiting on a thread."""
    app = _base(admission, store)
    guard = threading.Lock()
    free_at = 0.0

    def walk(read: Callable[[LegacyRepository], Any]) -> Any:
        nonlocal free_at
        with guard:
            now = time.monotonic()
            if now < free_at:
                wait = SITEMAP_RETRY_SECONDS if free_at == math.inf else math.ceil(free_at - now)
                raise SiteProblem(503, "temporarily_unavailable", "Try the sitemap again shortly", wait)
            free_at = math.inf
        try:
            with store.engine.begin() as connection:
                check_legacy_authority(connection, write=False)
                return read(LegacyRepository(connection))
        finally:
            with guard:
                ended = time.monotonic()
                free_at = ended + (ended - now) * SITEMAP_REST_PER_WALK_SECOND

    @app.get("/sitemap.xml")
    def sitemap(request: Request):
        room = max(MAX_SITEMAP_URLS - len(pages), 0)

        def read(repository: LegacyRepository):
            ids = repository.public_source_ids(room + 1)
            if len(pages) + len(ids) <= MAX_SITEMAP_URLS:
                return ids, None
            return ids, sum(repository.public_counts().values())

        ids, records = walk(read)
        base = origin(request)
        if records is None:
            return _sitemap(base, pages, ids)
        files = math.ceil((len(pages) + records) / MAX_SITEMAP_URLS)
        return _sitemap_document(
            "sitemapindex", "sitemap", (f"{base}/sitemap-{n}.xml" for n in range(1, files + 1))
        )

    @app.get("/sitemap-{number}.xml")
    def sitemap_file(number: str, request: Request):
        # What no index would name costs no walk.
        if not re.fullmatch(r"[1-9][0-9]{0,4}", number) or int(number) > MAX_SITEMAPS:
            raise SiteProblem(404, "unavailable", "No such sitemap")
        first = (int(number) - 1) * MAX_SITEMAP_URLS
        listed = pages[first : first + MAX_SITEMAP_URLS]
        ids = walk(
            lambda repository: repository.public_source_ids(
                MAX_SITEMAP_URLS - len(listed), offset=max(first - len(pages), 0)
            )
        )
        if not listed and not ids:
            raise SiteProblem(404, "unavailable", "No such sitemap")
        return _sitemap(origin(request), listed, ids)

    return app


def create_downloads_app(
    store: Store,
    release_root: Path,
    admission: AdmissionConfig | None = None,
    traffic: Traffic | None = None,
) -> FastAPI:
    """Public release files (metadata releases stay public after activation B, D25)."""
    app = _base(admission, store)

    @app.get("/{release_id}/{jurisdiction}/{mode}/{filename}")
    def release_file(release_id: str, jurisdiction: str, mode: str, filename: str, request: Request):
        _only(request)
        releases = LegacyReleases(store, release_root)
        try:
            path = releases.file(release_id, jurisdiction, mode, filename)
        except BulkRequired:
            # Never served here, keyless: a full-text release is for organisations with bulk access.
            raise SiteProblem(404, "unavailable", BULK_ELSEWHERE) from None
        except ReleaseMissing:
            raise SiteProblem(404, "unavailable", "No such release file") from None
        except ReleaseWithdrawn as exception:
            raise SiteProblem(410, "withdrawn", str(exception)) from None

        def recheck():
            try:
                releases.file(release_id, jurisdiction, mode, filename)
            except (ReleaseMissing, ReleaseWithdrawn):
                return False
            return True

        if traffic is not None:
            traffic.downloaded(request.scope, jurisdiction, mode)
        return CheckedFileResponse(path, disclosure.of(request, recheck), filename=filename)

    return app
