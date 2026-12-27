"""S3 (M10a) step 1: one inventory checked three ways, and a matrix made from each tool's declared bounds.

MCP-T10: the running `tools/list`, the generated reference and the pinned skills snapshot must agree, and
the limits a tool declares must be the limits it enforces. The matrix is built from the input schemas, so a
bound added to a schema is tested the day it is declared. No model is called.
"""

import json
import re
from pathlib import Path

import pytest
from test_mcp import rpc, rpc26
from test_s3_m10a_fixtures import PG_ONLY, SKILLS_SNAPSHOT, _valid_arguments
from test_s3_m10a_fixtures import client as client  # noqa: F401  the same router fixture

from api.mcp import TOOLS

PROFILES = [pytest.param(rpc, id="2025-06-18"), pytest.param(rpc26, id="2026-07-28")]
BY_NAME = {tool["name"]: tool for tool in TOOLS}
# What the running tools hold that the pinned skills snapshot (ruhu-inc/open-alvary-skills@6e16ec9b) does
# not. Each entry is an optional argument added since the pin: a skill written to the snapshot still makes
# valid calls. Anything else (a renamed, removed or newly required argument, a missing tool) fails the
# test. The upstream correction is a proposed patch in this repository (D3-5), never a push.
SKILLS_BEHIND = {"get_anchor": {"as_of"}, "list_changes": {"collection", "issuer"}}


def test_the_pinned_skills_snapshot_differs_only_by_the_declared_optional_arguments():
    snapshot = json.loads(SKILLS_SNAPSHOT.read_text())
    held = {tool["name"]: tool for tool in snapshot["tools"]}
    assert sorted(held) == sorted(BY_NAME)
    behind = {}
    for name, tool in BY_NAME.items():
        required = set(tool["inputSchema"].get("required", []))
        optional = set(tool["inputSchema"]["properties"]) - required
        assert set(held[name]["required_args"]) == required, name
        assert set(held[name]["optional_args"]) <= optional, name  # nothing the skills use is gone
        if extra := optional - set(held[name]["optional_args"]):
            behind[name] = extra
    assert behind == SKILLS_BEHIND


def test_every_error_code_the_skills_know_is_a_documented_code():
    snapshot = json.loads(SKILLS_SNAPSHOT.read_text())
    documented = set(re.findall(r'\[\s*\d+,\s*"([a-z_]+)"', Path("web/src/docs/errors.ts").read_text()))
    assert len(documented) > 30
    assert set(snapshot["error_codes"]) <= documented, set(snapshot["error_codes"]) - documented


# Refusals the service can give a tool call that the pinned snapshot does not list: the project and key
# restrictions added after the pin. A skill that meets one has no rule for it. The proposed patch
# (2026-12-24-s3-m10a-skills-proposed-patch-6e16ec9b.patch, in the review records) adds them.
SKILLS_BEHIND_CODES = {
    "admin_key_not_for_reading",
    "key_class_excluded",
    "network_not_allowed",
    "outside_project",
    "project_class_excluded",
}


def test_the_skills_snapshot_lacks_only_the_declared_refusal_codes():
    from api.credentials import STATUS

    snapshot = json.loads(SKILLS_SNAPSHOT.read_text())
    assert set(STATUS) - set(snapshot["error_codes"]) == SKILLS_BEHIND_CODES


def test_every_tool_declares_a_closed_input_and_read_only_annotations():
    for tool in TOOLS:
        assert tool["inputSchema"]["additionalProperties"] is False, tool["name"]
        notes = tool["annotations"]
        assert notes["readOnlyHint"] is True and notes["destructiveHint"] is False, tool["name"]
        assert notes["title"] == tool["title"] and tool["outputSchema"]["type"] == "object", tool["name"]
        for name, prop in tool["inputSchema"]["properties"].items():
            if prop.get("type") == "string" and "enum" not in prop and prop.get("format") != "date":
                assert "maxLength" in prop or "pattern" in prop, (tool["name"], name)  # no unbounded text
            if prop.get("type") == "array":
                assert "maxItems" in prop, (tool["name"], name)


# Declared bounds the server deliberately does not enforce. An empty optional check_claim argument means
# "not sent" (retrieval.verify.BLANK_MEANS_ABSENT): some models send every listed argument with "" for the
# ones they have no value for, and refusing those would fail their first check every time.
TOLERATED = {"check_claim.citation.too-short"}


def _beyond(prop):
    """Values one step outside what a property declares, each with a label."""
    kind = prop.get("type")
    if kind == "string":
        if "maxLength" in prop:
            yield "too-long", "a" * (prop["maxLength"] + 1)
            yield "too-long-astral", "\U0001d518" * (prop["maxLength"] + 1)
        if prop.get("minLength", 0) > 0:
            yield "too-short", "a" * (prop["minLength"] - 1)
        if "enum" in prop:
            yield "not-in-enum", "not-a-listed-value"
        if prop.get("format") == "date":
            yield "not-a-date", "01/02/2026"
            yield "impossible-date", "2026-02-30"
        if "pattern" in prop:
            yield "off-pattern", "Z!"
        yield "number-for-text", 7
    elif kind == "integer":
        if "minimum" in prop:
            yield "below", prop["minimum"] - 1
        if "maximum" in prop:
            yield "above", prop["maximum"] + 1
        yield "text-for-number", "3"
        yield "fraction", 1.5
        yield "true-for-number", True
    elif kind == "array":
        item = prop.get("items", {})
        one = {} if item.get("type") == "object" else "ng"
        if "maxItems" in prop and item.get("type") != "object":
            yield "too-many", [f"a{i}" for i in range(prop["maxItems"] + 1)]
        if prop.get("minItems", 0) > 0:
            yield "empty", []
        yield "not-a-list", one
        if item.get("type") == "string":
            yield "number-in-list", [7]
            if "maxLength" in item:
                yield "item-too-long", ["a" * (item["maxLength"] + 1)]
            if item.get("minLength", 0) > 0:
                yield "item-too-short", ["a" * (item["minLength"] - 1)]


def _cases(names):
    for name in names:
        for field, prop in BY_NAME[name]["inputSchema"]["properties"].items():
            for label, value in _beyond(prop):
                yield pytest.param(name, field, value, id=f"{name}.{field}.{label}")
        nested = BY_NAME[name]["inputSchema"]["properties"].get("items", {}).get("items", {})
        for field, prop in nested.get("properties", {}).items():
            for label, value in _beyond(prop):
                yield pytest.param(name, f"items[].{field}", value, id=f"{name}.items[].{field}.{label}")


SQLITE_CASES = [case for case in _cases(sorted(set(BY_NAME) - set(PG_ONLY))) if case.id not in TOLERATED]
PG_CASES = list(_cases(PG_ONLY))


def _arguments(cleared, name, field, value):
    arguments = dict(_valid_arguments(cleared)[name])
    if field.startswith("items[]."):
        return {"items": [{"anchor_id": "test-node", field.removeprefix("items[]."): value}]}
    return {**arguments, field: value}


# The change journal answers a bad filter or cursor as GET /changes does (changes-contracts): a tool error
# with one of these codes, and no events. Every other tool refuses with JSON-RPC -32602.
FEED_REFUSALS = {"invalid_filter", "invalid_cursor"}
# Faults this matrix finds are listed here, strict, until fixed. Step 2 closed the four it found: a
# get_change ID of the wrong length was looked up, and a number was taken as a list_changes keyword query.
STEP_2: dict[str, str] = {}


def refused(body, name):
    """Whether a call was turned away before any answer: a JSON-RPC argument error, or for the two journal
    tools a feed refusal. A success, or a 'not found' after a lookup, is not a refusal."""
    if "result" not in body:
        return body["error"]["code"] == -32602
    result = body["result"]
    code = (result.get("structuredContent") or {}).get("code")
    return name in PG_ONLY and result["isError"] is True and code in FEED_REFUSALS


def _marked(cases):
    return [
        pytest.param(*case.values, id=case.id, marks=pytest.mark.xfail(strict=True, reason=STEP_2[case.id]))
        if case.id in STEP_2
        else case
        for case in cases
    ]


@pytest.mark.parametrize("caller", PROFILES)
@pytest.mark.parametrize(("name", "field", "value"), _marked(SQLITE_CASES))
def test_a_value_outside_a_declared_bound_is_refused_before_any_work(
    client, cleared, caller, name, field, value
):
    arguments = _arguments(cleared, name, field, value)
    body = caller(client, "tools/call", {"name": name, "arguments": arguments}).json()
    assert refused(body, name), (name, field, body)


def test_the_matrix_covers_every_declared_field_of_every_tool():
    covered = {(case.values[0], case.values[1].removeprefix("items[].")) for case in SQLITE_CASES + PG_CASES}
    assert len(TOLERATED) == 1
    declared = {(tool["name"], field) for tool in TOOLS for field in tool["inputSchema"]["properties"]}
    assert declared <= covered | {("check_currentness", "items")} and len(SQLITE_CASES) > 150


@pytest.mark.parametrize("caller", PROFILES)
def test_an_empty_optional_check_claim_argument_means_not_sent(client, caller):
    # The one tolerated difference from the declared bounds, pinned so that it stays deliberate: the empty
    # citation is dropped and the call is judged on its anchor_id, exactly as without it.
    def call(arguments):
        body = caller(client, "tools/call", {"name": "check_claim", "arguments": arguments}).json()
        return body.get("error", {}).get("code"), (body.get("result") or {}).get("structuredContent")

    assert call({"anchor_id": "test-node", "citation": ""}) == call({"anchor_id": "test-node"})
    assert call({"citation": ""})[0] == -32602  # nothing left to check: refused
