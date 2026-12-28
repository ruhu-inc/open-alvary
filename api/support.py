"""How far each public operation is supported (API-07): one entry for every route of REST v1 and every AI
tool, beside what the OpenAPI document and the tool list already say of it.

``ENTRIES`` holds only what a person decides: the state, what the answer is worked out from, and what to
use when it cannot answer. ``inventory`` joins it with the schemas, refusals and limits read from the code,
and scripts.docs_reference writes the whole to api/inventory.json and the part a reader is shown to the
documentation. A design that is not built is ``unavailable``: it has no route, and the documentation never
shows it.

A state changes only with a changelog entry. ``supported`` is a promise (docs: Compatibility): an operation
of the last supported release is never moved back to ``preview``, and leaves only through ``retiring`` with
its 180 days.
"""

from dataclasses import dataclass
from datetime import date

REVISION = 1
STATES = ("supported", "preview", "retiring", "unavailable")
OWNER = "Ruhu, Inc."
BACKUP = "not named"  # a person must be named before a service level is promised (API-07)

CATALOGUE = "the catalogue as last published, and the caller's plan"
TEXT = "the approved text, its rights record, and the structural holds"
CHANGES = "the change log, by its feed epoch and position"
INDEX = "the search index's generation, over the catalogue as last published"
PLANS = "the plans in force"
REGISTER = "the court registers a person has reviewed"
RELEASE = "the release's manifest, while no record in it is withdrawn"


@dataclass(frozen=True)
class Entry:
    data: str
    fallback: str | None = None  # another operation, or None: try again later
    state: str = "supported"
    why: str = ""  # of anything but supported: what is still open, in words a reader can use
    retires: date | None = None
    successor: str | None = None


def preview(data: str, why: str, fallback: str | None = None) -> Entry:
    return Entry(data, fallback, "preview", why)


FEW_REVIEWED = "Few judgments have reviewed case law yet, so its fields may still change."
REST = {
    "list_changes": Entry(CHANGES, "get_atom_feed"),
    "list_recent_changes": Entry(CHANGES, "list_changes"),
    "get_atom_feed": Entry(CHANGES, "list_changes"),
    "get_rss_feed": Entry(CHANGES, "list_changes"),
    "get_change": Entry(CHANGES, "list_changes"),
    "get_change_coverage": Entry(CHANGES),
    "get_quota_policy": Entry(PLANS),
    "list_plans": Entry(PLANS),
    "get_key": Entry("the calling credential"),
    "list_jurisdictions": Entry(CATALOGUE),
    "get_jurisdiction": Entry(CATALOGUE, "list_jurisdictions"),
    "list_sources": Entry(CATALOGUE, "list_releases"),
    "get_source": Entry(CATALOGUE, "list_sources"),
    "get_relationships": Entry(CATALOGUE),
    "get_propositions": preview(CATALOGUE, FEW_REVIEWED, "get_source"),
    "get_proposition": preview(CATALOGUE, FEW_REVIEWED, "get_propositions"),
    "get_treatment_findings": preview(CATALOGUE, FEW_REVIEWED, "get_relationships"),
    "get_legal_changes": Entry(CATALOGUE, "get_relationships"),
    "get_expressions": Entry(CATALOGUE),
    "get_versions": Entry(TEXT, "get_version_text"),
    "get_version_text": Entry(TEXT, "get_bulk_file"),
    "get_version_structure": Entry(TEXT, "get_version_text"),
    "get_anchor": Entry(TEXT, "get_version_text"),
    "search": Entry(CATALOGUE, "list_sources"),
    "search_text": Entry(INDEX, "search"),
    "retrieve_evidence": Entry(INDEX, "search_text"),
    "check_currentness": Entry(TEXT, "get_legal_changes"),
    "resolve_citation": Entry(CATALOGUE, "search"),
    "get_coverage": Entry(CATALOGUE),
    "list_court_registers": Entry(REGISTER),
    "get_court_register": Entry(REGISTER, "list_court_registers"),
    "list_series": preview(
        CATALOGUE, "The registers of series are still being reviewed, so few are listed.", "list_sources"
    ),
    "get_series": preview(
        CATALOGUE, "The registers of series are still being reviewed, so few are listed.", "list_series"
    ),
    "get_rights": Entry("the record's rights record"),
    "get_rights_history": Entry("the record's rights record", "get_rights"),
    "list_releases": Entry(RELEASE, "list_changes"),
    "get_bulk_file": Entry(RELEASE, "get_version_text"),
}
TOOLS = {
    "search_catalogue": Entry(CATALOGUE),
    "get_source": Entry(CATALOGUE, "search_catalogue"),
    "get_relationships": Entry(CATALOGUE),
    "get_legal_changes": Entry(CATALOGUE, "get_relationships"),
    "list_expressions": Entry(CATALOGUE, "get_source"),
    "get_anchor": Entry(TEXT, "search_text"),
    "search_text": Entry(INDEX, "search_catalogue"),
    "resolve_citation": Entry(CATALOGUE, "search_catalogue"),
    "retrieve_evidence": Entry(INDEX, "search_text"),
    "check_claim": Entry(TEXT, "check_currentness"),
    "check_currentness": Entry(TEXT, "get_legal_changes"),
    "list_changes": Entry(CHANGES),
    "get_change": Entry(CHANGES, "list_changes"),
    "get_coverage": Entry(CATALOGUE),
}
# Designed and not built. Never shown to a reader as something to call.
DESIGNS = {
    "public date control": Entry(TEXT, state="unavailable", why="Waits for the owner (QD05)."),
    "saved research view": Entry(CATALOGUE, state="unavailable", why="Waits for the owner (QD07)."),
    "paths between records": Entry(CATALOGUE, state="unavailable", why="Deferred (API-T9)."),
}


def _support(entry: Entry) -> dict:
    out: dict = {"state": entry.state}
    if entry.why:
        out["why"] = entry.why
    if entry.retires is not None:
        out |= {"retires": entry.retires.isoformat(), "successor": entry.successor}
    if entry.fallback:
        out["fallback"] = entry.fallback
    return out


def shown() -> dict:
    """What the generated guides show of each operation that can be called."""
    return {
        kind: {name: _support(entry) for name, entry in entries.items() if entry.state != "unavailable"}
        for kind, entries in (("rest", REST), ("mcp", TOOLS))
    }


def _names(schema) -> str | None:
    if not schema:
        return None
    named = schema.get("$ref") or (schema.get("items") or {}).get("$ref")
    return named.rsplit("/", 1)[-1] if named else schema.get("type")


def _bounds(parameters) -> dict:
    kept = ("minimum", "maximum", "minLength", "maxLength", "maxItems", "default")
    said = {p["name"]: {k: v for k, v in p["schema"].items() if k in kept} for p in parameters}
    return {name: limits for name, limits in said.items() if limits}


def inventory(spec: dict, tools: list, units: dict, protocols: list[str]) -> dict:
    """Every operation as released, for the people who run it. ``spec`` and ``tools`` are what the API
    serves, ``units`` its limits and ``protocols`` the MCP versions; an operation without an entry, or an entry without an operation, raises."""
    rest = {}
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            public = operation.get("security") == []
            answer = operation["responses"].get("200", {}).get("content", {})
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
            rest[operation["operationId"]] = {
                "request": f"{method.upper()} {path}",
                "audience": "anyone" if public else "an organisation with a key or a connected app",
                "permission": "none" if public else "bulk" if path.startswith("/bulk/") else "rest",
                "body": _names(body.get("schema")),
                "answer": {media: _names(content.get("schema")) for media, content in answer.items()},
                "limits": _bounds(operation.get("parameters", ())),
                "errors": sorted(s for s in operation["responses"] if s >= "400"),
            }
    calls = {
        tool["name"]: {
            "request": "POST /mcp tools/call",
            "audience": "an organisation with a key or a connected app",
            "permission": "mcp",
            "body": "inputSchema",
            "answer": {"application/json": "outputSchema"},
            "limits": _bounds(
                {"name": name, "schema": schema} for name, schema in tool["inputSchema"]["properties"].items()
            ),
            "errors": ["400", "401", "403", "429", "503"],
        }
        for tool in tools
    }
    out = {}
    for kind, served, entries in (("rest", rest, REST), ("mcp", calls, TOOLS)):
        unlisted, unserved = served.keys() - entries.keys(), entries.keys() - served.keys()
        if unlisted or unserved:
            raise ValueError(
                f"{kind}: no support entry for {sorted(unlisted)}; no operation for {sorted(unserved)}"
            )
        out[kind] = {
            name: served[name]
            | {"owner": OWNER, "backup": BACKUP, "data_revision": entries[name].data}
            | _support(entries[name])
            for name in served
        }
    return {
        "_": "Written by python -m scripts.docs_reference from the code and api/support.py.",
        "revision": REVISION,
        "units": units,
        "clients": {
            "rest": ["any HTTP client", "clients/python"],
            "mcp": [f"MCP {version}" for version in protocols],
        },
        **out,
        "designs": {name: _support(entry) for name, entry in DESIGNS.items()},
    }
