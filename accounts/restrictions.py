"""Restrictions on a project and on one key (docs/architecture/projects-in-organisations-plan.md 6.4 and
6.5, phase 7). Each only narrows what the plan gives, never widens it; the key check applies them
(api/credentials.py, api/reach.py).

A project's ``restrictions``, each optional:

- ``classes``: the kinds of request its keys and apps may make, a non-empty subset of rest, mcp and bulk;
- ``jurisdictions``: the countries its keys read, a non-empty subset of the plan's; the rest are refused
  (``outside_project``), never read at the Starter rate;
- ``withdrawals``: ``not_told`` hides the names of withdrawn records from its keys;
- ``anchor_text_bytes``: a lower ceiling on the largest part returned.

A key's own ``classes`` (rest or mcp) and ``networks`` (up to 10 client ranges) are set when it is made and
kept on rotation.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache

PROJECT_CLASSES = ("rest", "mcp", "bulk")
KEY_CLASSES = ("rest", "mcp")
MAX_NETWORKS = 10
SMALLEST_PART = 1024  # bytes: below this, too little of a provision comes back to be useful


@lru_cache(maxsize=1)
def countries() -> frozenset[str]:
    """Every country a plan can name: the registry's jurisdictions that are not continental or regional."""
    from schema.jurisdictions import registry

    return frozenset(code.lower() for code in registry() if code != "aa" and not code.startswith("aa-"))


def _classes(value, allowed, what) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        raise ValueError(f"Choose at least one kind of request {what} may make.")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise ValueError(f"Unknown kind of request: {', '.join(unknown)}.")
    return [c for c in allowed if c in value]


def key_classes(value) -> list[str] | None:
    """None: every class the project and plan allow. A list is kept as given, both included: on a plan
    with bulk reading, a key limited to REST and MCP is refused bulk (review 2026-12-09)."""
    if value is None:
        return None
    return _classes(value, KEY_CLASSES, "the key")


def key_networks(value) -> list[str] | None:
    """Client ranges in CIDR form (an address alone is one host); None: anywhere."""
    if value is None:
        return None
    if isinstance(value, str):
        value = [v for v in value.replace(",", "\n").split()]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("Give the networks as a list of address ranges.")
    value = [v.strip() for v in value if v.strip()]
    if not value:
        return None
    if len(value) > MAX_NETWORKS:
        raise ValueError(f"A key can be limited to at most {MAX_NETWORKS} networks.")
    found = []
    for text in value:
        try:
            network = ipaddress.ip_network(text, strict=False)
        except ValueError:
            raise ValueError(f"{text} is not an address or address range, such as 203.0.113.0/24.") from None
        if network.prefixlen == 0:
            raise ValueError("A range covering every address is no restriction; leave the networks empty.")
        if str(network) not in found:
            found.append(str(network))
    return found


def project(value, plan_scope: dict | None, plan_includes: list[str] | None, plan_part: int | None) -> dict:
    """Validate a project's restrictions against its organisation's plan; raises ValueError for a person.
    ``plan_scope``: the plan's jurisdictions ({"all": true} or a list); ``plan_includes``: its classes;
    ``plan_part``: its own anchor_text_bytes, if any."""
    if not isinstance(value, dict):
        raise ValueError("Send the restrictions as an object.")
    unknown = sorted(set(value) - {"classes", "jurisdictions", "withdrawals", "anchor_text_bytes"})
    if unknown:
        raise ValueError(f"Unknown restriction: {', '.join(unknown)}.")
    found: dict = {}
    if value.get("classes") is not None:
        classes = _classes(value["classes"], PROJECT_CLASSES, "the project")
        outside = [c for c in classes if plan_includes is not None and c not in plan_includes]
        if outside:
            raise ValueError(f"The plan doesn't include {', '.join(outside)}, so a project can't allow it.")
        if plan_includes is None or set(classes) != set(plan_includes):
            found["classes"] = classes
    if value.get("jurisdictions") is not None:
        named = value["jurisdictions"]
        if not isinstance(named, list) or not named or not all(isinstance(v, str) for v in named):
            raise ValueError(
                "Choose at least one jurisdiction, or leave the project's jurisdictions as the plan's."
            )
        named = sorted({v.lower() for v in named})
        unknown = [v for v in named if v not in countries()]
        if unknown:
            raise ValueError(f"Unknown jurisdiction: {', '.join(unknown)}.")
        scope = plan_scope or {}
        if not scope.get("all"):
            planned = {j.lower() for j in scope.get("jurisdictions") or ()}
            outside = [v for v in named if v not in planned]
            if outside:
                raise ValueError(f"Outside the plan's jurisdictions: {', '.join(outside)}.")
        found["jurisdictions"] = named
    withdrawals = value.get("withdrawals")
    if withdrawals is not None:
        if withdrawals != "not_told":
            raise ValueError(
                'Withdrawals can only be "not_told" (hide withdrawn records\' names), or left out.'
            )
        found["withdrawals"] = "not_told"
    part = value.get("anchor_text_bytes")
    if part is not None:
        if not isinstance(part, int) or isinstance(part, bool) or part < SMALLEST_PART:
            raise ValueError(
                f"The largest part returned must be a whole number of at least {SMALLEST_PART:,} bytes."
            )
        if plan_part is not None and part > plan_part:
            raise ValueError(f"The largest part returned can be at most the plan's {plan_part:,} bytes.")
        found["anchor_text_bytes"] = part
    return found


def stored(value) -> dict:
    """A project's restrictions as held, keeping only well-formed entries."""
    value = value if isinstance(value, dict) else {}
    found = {}
    for name in ("classes", "jurisdictions"):
        if isinstance(value.get(name), list) and value[name]:
            found[name] = list(value[name])
    if value.get("withdrawals") == "not_told":
        found["withdrawals"] = "not_told"
    if isinstance(value.get("anchor_text_bytes"), int) and not isinstance(value["anchor_text_bytes"], bool):
        found["anchor_text_bytes"] = value["anchor_text_bytes"]
    return found
