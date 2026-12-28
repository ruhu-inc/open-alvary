"""One decision at disclosure (AR24): the last check of every answer the site, REST and the AI tools give,
and of every release file.

Each interface says what it is about to send as a ``Disclosure``: the operation and what it is of, who it
is for, its deadline, the lineage restrictions it was read under, and ``holds``, which reads again in a
fresh transaction whether all of it may still be sent as it was read. ``decide`` gives the one verdict.
It is asked after the answer is encoded and before its first byte or header.

``holds`` runs in one database snapshot (``snapshot``), so its reads describe one moment and are not a
row of allow results from different ones. Nothing here holds a transaction while bytes are sent. The
credential and the structural authority are checked again outside this, against their own revision
(api.credentials, api.structure_guard); webhooks and mail keep their own lease and recipient checks.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic

from sqlalchemy import Connection, text

from api.store import check_legacy_authority
from rights.lineage import Restrictions, restrictions


class Verdict(StrEnum):
    ALLOWED = "allowed"
    CHANGED = "changed"  # something it was read from is no longer as it was read
    RESTRICTED = "restricted"  # the lineage restrictions it was read under are no longer in force
    UNAVAILABLE = "unavailable"  # the check could not be made, which is never a yes


@dataclass(frozen=True)
class Disclosure:
    operation: str
    resource: tuple[str, ...]
    holds: Callable[[], bool]
    audience: str = ""
    deadline: float | None = None  # monotonic; the earliest that applies
    lineage: Restrictions = field(default_factory=restrictions)


def of(request, holds: Callable[[], bool], *resource: str, lineage: Restrictions | None = None) -> Disclosure:
    """What an HTTP route is about to send."""
    from api.credentials import audience

    state = request.scope.get("state") or {}
    route = request.scope.get("route")
    return Disclosure(
        operation=f"{request.method} {getattr(route, 'path', '')}",
        resource=resource or tuple(str(v) for v in request.path_params.values()),
        holds=holds,
        audience=audience(request),
        deadline=state.get("tool_deadline"),
        lineage=lineage or state.get("lineage_before") or restrictions(),
    )


def decide(asked: Disclosure) -> Verdict:
    """Blocking: called in a worker thread. Any failure is UNAVAILABLE, and so is a check that ends after
    the deadline, whatever it found."""

    def late():
        return asked.deadline is not None and monotonic() >= asked.deadline

    try:
        if late():
            return Verdict.UNAVAILABLE
        if restrictions() != asked.lineage:
            return Verdict.RESTRICTED
        held = asked.holds()
        if late():
            return Verdict.UNAVAILABLE
        # Read again, so a restriction that arrived while ``holds`` read is seen.
        if restrictions() != asked.lineage:
            return Verdict.RESTRICTED
        return Verdict.ALLOWED if held is True else Verdict.CHANGED
    except Exception:
        return Verdict.UNAVAILABLE


def snapshot(connection: Connection) -> Connection:
    """The transaction just begun reads one moment of the catalogue throughout, under the legacy
    authority's fence. Not READ ONLY: the fence takes a row lock."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
    check_legacy_authority(connection, write=False)
    return connection


RECORD_NAMES = frozenset({"source_id", "work_id", "amending_work_id", "target_source_id"})


def named(answer) -> tuple[set[str], set[str]]:
    """The records and the texts an answer names."""
    records: set[str] = set()
    texts: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            for name, inner in value.items():
                if isinstance(inner, str):
                    if name in RECORD_NAMES or (
                        name == "id" and "jurisdiction_id" in value and "title" in value
                    ):
                        records.add(inner)
                    elif name.endswith("version_id"):
                        texts.add(inner)
                else:
                    walk(inner)
        elif isinstance(value, (list, tuple)):
            for inner in value:
                walk(inner)

    walk(answer)
    return records, texts


def standing(catalogue, answer) -> dict[str, str | bool | None]:
    """Each record and text an answer names, and whether it is public: compared as it was read and as it
    is now. For an answer that is not worked out twice (a search, an evidence pack, a check)."""
    records, texts = named(answer)
    public = catalogue._public(records) if records else {}
    return {r: r in public for r in records} | {v: catalogue.readable(v) for v in texts}


def named_are_public(session: Callable, answer) -> Callable[[], bool]:
    """``holds`` for a plain list, record or search answer, which names only public records and texts."""

    def holds() -> bool:
        with session() as fresh:
            return all(state not in (False, None) for state in standing(fresh, answer).values())

    return holds


def checked_route(session: Callable, refusal: Callable):
    """The route class of an interface: an answer its route does not already check is checked here, so no
    route is left out by forgetting it. ``refusal(request)`` gives the interface's own refusal."""
    from fastapi.responses import FileResponse
    from fastapi.routing import APIRoute

    from api.emission import CheckedResponse

    class Route(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()

            async def checked(request):
                response = await handler(request)
                if (
                    isinstance(response, (CheckedResponse, FileResponse))
                    or response.status_code != 200
                    or not response.headers.get("content-type", "").startswith("application/json")
                ):
                    return response
                answer = json.loads(response.body)
                records, texts = named(answer)
                if not records and not texts:
                    return response
                asked = of(request, named_are_public(session, answer), *sorted(records | texts))
                final = CheckedResponse(response.body, asked, refusal=refusal(request))
                for name, value in response.raw_headers:
                    if name not in (b"content-length", b"content-type"):
                        final.raw_headers.append((name, value))
                final.background = response.background
                return final

            return checked

    return Route
