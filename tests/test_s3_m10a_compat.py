"""S3 (M10a) step 5: compatibility with the last supported release (API-T10), the corrected header
description (API-T-Q04, D4-03) and client parity without a database (Q10-T5).

The last supported release is commit 0c07de3e (owner's default D3-2: `releases/2026-10-05` pins no
commit). What a consumer of that release could depend on is kept in tests/fixtures/contracts as two
reduced documents, made by tests/contract_surface.py from that commit's own generated references:

    git show 0c07de3e:web/src/docs/data/openapi.json    -> rest-surface-0c07de3e.json
    git show 0c07de3e:web/src/docs/data/mcp-tools.json  -> tools-surface-0c07de3e.json

A change that these tests call breaking needs DEV-05 (180 days' notice and both versions served), not
a new fixture. Replace the fixtures only when a later release becomes the last supported one.
"""

import copy
import hashlib
import json
import re
from pathlib import Path

import httpx
import pytest
from contract_surface import compare, compare_tools, openapi_surface, tools_surface
from fastapi.testclient import TestClient
from test_reference_client import (
    BODIES,
    PACK,
    SCENARIOS,
    U1,
    changes,
    conformance,
    event,
    exchange,
    flags,
    oa,
    scripted,
    started,
    step,
)
from test_s3_m10a_fixtures import D4_03

from api.v1 import create_v1_app
from exports.release import write_release

ROOT = Path(__file__).resolve().parents[1]
PINNED = ROOT / "tests" / "fixtures" / "contracts"
DATA = ROOT / "web" / "src" / "docs" / "data"
# The reference client and the conformance pack as the last supported release had them. They have not
# changed since, so the client run below is that release's client: when one of these files changes, keep
# a copy of the old client for these tests and say so here, rather than updating the hash alone.
CLIENT_AT_0C07DE3E = (
    "clients/python/open_alvary_client/__init__.py",
    "clients/python/open_alvary_client/cache.py",
    "clients/python/open_alvary_client/client.py",
    "clients/python/open_alvary_client/errors.py",
    "clients/conformance/runner.py",
    "clients/conformance/bodies.json",
)


# Differences from the last supported release that consumers have been told of in the changelog. Each
# line is the comparison's own words; a difference not listed here fails the tests until it is either
# announced (a notice) or taken through DEV-05 (breaking).
ANNOUNCED = {
    # S4 M9d-1: a record's links continue by a sealed position; a stale one is refused by name.
    "GET /sources/{source_id}/relationships 409: new documented answer": "stale_cursor",
    # Treatments left the record's links (OWNER_BREAKS): a citation's review has one level only.
    "GET /sources/{source_id}/relationships 200.items[].review<0>.level: no longer a closed list of values": (
        "always `structural`"
    ),
}


# Breaks the owner decided to make without DEV-05's notice period, each one line of the comparison's own
# words and the changelog word that tells consumers of it. Recorded in the review folder as
# 2026-12-24-owner-decision-m9c-clean-treatments.md: the ten one-treatment kinds left the relationship
# kinds, since a treatment is a finding on a citation and not a link between two whole cases. Nothing
# else belongs here without a decision of the same kind.
OWNER_BREAKS = {
    "GET /sources/{source_id}/relationships kind: accepts less (enum)": "overruled_by",
    "get_relationships.relation_type: accepts less (enum)": "overruled_by",
    "get_relationships result.items[].opinion: no longer returned": "`opinion`",
    "get_relationships result.items[].review<0>.reviewer_qualification: no longer returned": (
        "`reviewer_qualification`"
    ),
    "GET /sources/{source_id}/relationships 200.items[].opinion: no longer returned": "`opinion`",
    "GET /sources/{source_id}/relationships 200.items[].review<0>.reviewer_qualification: no longer returned": (
        "`reviewer_qualification`"
    ),
}
TOOL_NOTICES = {
    "get_relationships result.items[].review<0>.level: no longer a closed list of values": "always `structural`",
}
# Added since the last supported release, and told of in the changelog.
ADDED = {
    "GET /sources/{source_id}/treatment-findings: new operation": "treatment-findings",
    "GET /sources/{source_id}/propositions: new operation": "get-propositions",
    "GET /propositions/{proposition_id}: new operation": "get-proposition",
    # M11a-01: changes read by the authority that issued their record.
    "GET /change-coverage 200.issuer_filter_since: new field": "issuer_filter_since",
    "GET /change-coverage 200.issuer_filter_since_revision: new field": "issuer_filter_since_revision",
    "GET /changes query:issuer: new parameter": "accept `issuer`",
    "GET /changes 200.events[].issuer: new field": "`issuer` object",
    "GET /changes/feed.atom query:issuer: new parameter": "Atom and RSS feeds",
    "GET /changes/feed.rss query:issuer: new parameter": "Atom and RSS feeds",
    "GET /changes/recent query:issuer: new parameter": "accept `issuer`",
    "GET /changes/recent 200.events[].issuer: new field": "`issuer` object",
    "GET /changes/{event_id} 200.issuer: new field": "`issuer` object",
    # M9a: the precedent rule has dates.
    "GET /courts/{jurisdiction} 200.precedent<0>.valid_from: new field": "now has a `valid_from`",
    "GET /courts/{jurisdiction} 200.precedent<0>.valid_until: new field": "a `valid_until`",
    # M11b-04: a reviewed reference names the record that cites.
    "GET /changes 200.events[].reference: new field": "`reference` object",
    "GET /changes/recent 200.events[].reference: new field": "`reference` object",
    "GET /changes/{event_id} 200.reference: new field": "`reference` object",
    # M11b-02: where a record was published, and the series themselves.
    "GET /sources/{source_id} 200.publications: new field": "now has `publications`",
    # DETAILS-1: what a reviewer confirmed of a document beside its text.
    "GET /sources/{source_id} 200.details: new field": "now has `details`",
    # The amending law's own words beside the change they make.
    "GET /sources/{source_id}/legal-changes 200.items[].amending_words: new field": "can now have `amending_words`",
    # A later change to words an earlier law put into another law.
    "GET /sources/{source_id}/legal-changes 200.items[].relation: new field": "`relation`",
    "GET /sources/{source_id}/legal-changes 200.items[].amended_law: new field": "`amended_law`",
    "GET /sources/{source_id}/legal-changes 200.items[].amended_work_id: new field": "`amended_work_id`",
    "GET /sources/{source_id}/legal-changes 200.items[].put_in_by_work_id: new field": "`put_in_by_work_id`",
    "GET /sources/{source_id}/legal-changes 200.items[].put_in_by_provision: new field": "`put_in_by_provision`",
    "GET /sources/{source_id}/legal-changes 200.items[].put_in_by_locator: new field": "`put_in_by_locator`",
    "GET /sources/{source_id}/legal-changes 200.total_direct: new field": "`total_direct`",
    "GET /sources/{source_id}/legal-changes 200.total_on_words_put_in: new field": "`total_on_words_put_in`",
    "GET /sources/{source_id} 200.changes_to_words_put_in: new field": "`changes_to_words_put_in`",
    "GET /series: new operation": "list-series",
    "GET /series/{series_id}: new operation": "get-series",
    # M11b-02: changes read by the series their record was published in.
    "GET /change-coverage 200.collection_filter_gaps: new field": "collection_filter_gaps",
    "GET /change-coverage 200.collection_filter_since: new field": "collection_filter_since",
    "GET /change-coverage 200.collection_filter_since_revision: new field": "collection_filter_since_revision",
    "GET /changes query:collection: new parameter": "accept `collection`",
    "GET /changes 200.events[].collections: new field": "`collections` list",
    "GET /changes/feed.atom query:collection: new parameter": "Atom and RSS feeds",
    "GET /changes/feed.rss query:collection: new parameter": "Atom and RSS feeds",
    "GET /changes/recent query:collection: new parameter": "accept `collection`",
    "GET /changes/recent 200.events[].collections: new field": "`collections` list",
    "GET /changes/{event_id} 200.collections: new field": "`collections` list",
}


def _undecided(lines, known=OWNER_BREAKS):
    changelog = (ROOT / "web" / "src" / "docs" / "content" / "changelog.md").read_text()
    for line, word in known.items():
        assert word in changelog, f"{line}: the changelog does not mention {word}"
    return [line for line in lines if line not in known]


def _unannounced(notices):
    changelog = (ROOT / "web" / "src" / "docs" / "content" / "changelog.md").read_text()
    for line, word in ANNOUNCED.items():
        assert word in changelog, f"{line}: the changelog does not mention {word}"
    return [line for line in notices if line not in ANNOUNCED]


def _now():
    return json.loads((DATA / "openapi.json").read_text())


def _then():
    return json.loads((PINNED / "rest-surface-0c07de3e.json").read_text())


# --- API-T-Q04 · the header's words ----------------------------------------------------------------


def test_the_unapplied_changes_header_uses_the_d4_03_words_in_the_source_and_the_reference():
    from api.openapi_docs import HEADERS

    assert HEADERS["UnappliedChanges"]["description"] == D4_03
    header = _now()["components"]["headers"]["UnappliedChanges"]
    assert header == {"description": D4_03, "schema": {"type": "integer", "minimum": 1}}


def test_the_header_correction_changed_its_description_and_nothing_a_consumer_depends_on():
    now = _now()
    found = compare(_then(), openapi_surface(now))
    assert _undecided(found["breaking"]) == [] and _undecided(found["additive"], ADDED) == []
    assert _unannounced(found["notice"]) == []
    # The same two operations carry it as before, on the same answers.
    carried = sorted(
        (path, status)
        for path, methods in now["paths"].items()
        for operation in methods.values()
        for status, response in operation["responses"].items()
        if "X-Unapplied-Changes" in response.get("headers", {})
    )
    assert carried == [("/versions/{version_id}/structure", "200"), ("/versions/{version_id}/text", "200")]


def test_the_guides_do_not_describe_the_header_against_the_corrected_words():
    for page in ("records.md", "changelog.md", "retrieval.md", "search.md"):
        text = (ROOT / "web" / "src" / "docs" / "content" / page).read_text()
        for sentence in re.split(r"(?<=[.:])\s+", text):
            if "X-Unapplied-Changes" not in sentence:
                continue
            assert not re.search(r"\b(complete|current|up to date)\b", sentence) or re.search(
                r"\b(not|never|neither|no)\b", sentence
            ), (page, sentence)


# --- API-T10 · the proposed document against the last supported release -------------------------------


def test_nothing_a_consumer_of_the_last_supported_release_depends_on_has_changed():
    found = compare(_then(), openapi_surface(_now()))
    assert _undecided(found["breaking"]) == [], found["breaking"]
    # A new enum value or answer: tell consumers first (ANNOUNCED).
    assert _unannounced(found["notice"]) == [], found["notice"]
    tools = compare_tools(
        json.loads((PINNED / "tools-surface-0c07de3e.json").read_text()),
        tools_surface(json.loads((DATA / "mcp-tools.json").read_text())),
    )
    assert _undecided(tools["breaking"]) == [] and _undecided(tools["notice"], TOOL_NOTICES) == [], tools


def _change(document, edit):
    changed = copy.deepcopy(document)
    edit(changed)
    return compare(openapi_surface(document), openapi_surface(changed))


def _schema(document, name):
    return document["components"]["schemas"][name]


def _drop_field(d):
    del _schema(d, "SourceView")["properties"]["title"]


def _retype_field(d):
    _schema(d, "SourceView")["properties"]["title"] = {"type": "integer"}


def _optional_output(d):
    _schema(d, "SourceView")["required"].remove("title")


def _new_field(d):
    _schema(d, "SourceView")["properties"]["nickname"] = {"type": "string"}


def _remove_operation(d):
    del d["paths"]["/coverage"]


def _require_parameter(d):
    d["paths"]["/search"]["get"]["parameters"].append(
        {"name": "tenant", "in": "query", "required": True, "schema": {"type": "string"}}
    )


def _optional_parameter(d):
    d["paths"]["/search"]["get"]["parameters"].append(
        {"name": "tenant", "in": "query", "required": False, "schema": {"type": "string"}}
    )


def _drop_parameter(d):
    d["paths"]["/search"]["get"]["parameters"] = [
        p for p in d["paths"]["/search"]["get"]["parameters"] if p.get("name") != "limit"
    ]


def _tighten_limit(d):
    [limit] = [p for p in d["paths"]["/search"]["get"]["parameters"] if p.get("name") == "limit"]
    limit["schema"]["maximum"] = 5


def _drop_header(d):
    del d["paths"]["/versions/{version_id}/text"]["get"]["responses"]["200"]["headers"]["X-Unapplied-Changes"]


def _new_enum_value(d):
    for schema in d["components"]["schemas"].values():
        for value in schema.get("properties", {}).values():
            if "enum" in value:
                value["enum"] = [*value["enum"], "something_new"]
                return
    raise AssertionError("the document has no closed list of values in a schema")


@pytest.mark.parametrize(
    ("edit", "kind"),
    [
        (_drop_field, "breaking"),
        (_retype_field, "breaking"),
        (_optional_output, "breaking"),
        (_remove_operation, "breaking"),
        (_require_parameter, "breaking"),
        (_drop_parameter, "breaking"),
        (_tighten_limit, "breaking"),
        (_drop_header, "breaking"),
        (_new_enum_value, "notice"),
        (_new_field, "additive"),
        (_optional_parameter, "additive"),
    ],
)
def test_the_comparison_names_each_kind_of_change(edit, kind):
    # The comparison is itself under test: a check that calls everything compatible proves nothing.
    found = _change(_now(), edit)
    assert found[kind], (edit.__name__, found)
    others = {"breaking", "notice", "additive"} - {kind}
    assert not any(found[other] for other in others if other != "additive"), (edit.__name__, found)


def test_the_comparison_names_each_kind_of_tool_change():
    tools = json.loads((DATA / "mcp-tools.json").read_text())
    before = tools_surface(tools)

    def after(edit):
        changed = copy.deepcopy(tools)
        edit(next(tool for tool in changed if tool["name"] == "search_catalogue"))
        return compare_tools(before, tools_surface(changed))

    assert after(lambda t: t["inputSchema"]["properties"]["limit"].update(maximum=3))["breaking"]
    assert after(lambda t: t["inputSchema"]["properties"].pop("limit"))["breaking"]
    assert after(lambda t: t["inputSchema"].update(required=["query", "limit"]))["breaking"]
    assert after(lambda t: t["inputSchema"]["properties"].update(extra={"type": "string"}))["additive"]
    assert compare_tools(before, {k: v for k, v in before.items() if k != "get_anchor"})["breaking"]


# --- API-T10 · observed answers an old consumer meets -------------------------------------------------


@pytest.fixture
def v1(catalogue, store, tmp_path):
    store.save(catalogue)
    write_release(catalogue, tmp_path, "2026-10-05", "ng")
    return TestClient(create_v1_app(store, tmp_path, lambda: []))


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("/sources?limit=101", 400, "invalid_input"),  # a filter out of range
        ("/sources?limit=abc", 400, "invalid_input"),
        ("/sources?access=no_such_access", 400, "invalid_input"),  # a value outside a closed list
        ("/search?q=act&access=no_such_access", 400, "invalid_input"),
        ("/sources?jurisdiction=zz", 200, None),  # absent support is an empty list, not a guess
        ("/search", 400, "invalid_input"),
        ("/sources/no-such-record", 404, "unavailable"),
        ("/rights/no-such-record", 404, "unavailable"),
        ("/versions/no-such-version/text", 404, "unavailable"),
        ("/anchors/no-such-part", 404, "unavailable"),
    ],
)
def test_a_refusal_keeps_its_status_code_and_shape(v1, path, status, code):
    answer = v1.get(path)
    assert answer.status_code == status, (path, answer.text)
    if code is None:
        assert answer.json()["items"] == [] and answer.json()["total"] == 0
        return
    assert answer.headers["content-type"] == "application/problem+json"
    problem = answer.json()
    assert problem["code"] == code and problem["status"] == status
    assert {"type", "title", "status", "code", "detail", "request_id"} <= set(problem), problem


def test_every_code_and_request_the_conformance_pack_uses_is_in_both_releases():
    then, now = _then(), openapi_surface(_now())
    documented = set(
        re.findall(r'\[\s*\d+,\s*"([a-z_]+)"', (ROOT / "web" / "src" / "docs" / "errors.ts").read_text())
    )
    asked = set()
    for scenario in SCENARIOS.values():
        shared = BODIES | scenario.get("bodies", {})
        for part in scenario["steps"]:
            for each in part.get("exchanges", []):
                request, response = each["request"], each["response"]
                asked.add((request["method"], request["path"], *sorted(request.get("params", {}))))
                body = response.get("body")
                body = shared[body[1:]] if isinstance(body, str) else body
                if response.get("status", 200) >= 400 and body:
                    assert body["code"] in documented, body["code"]
    assert len(asked) >= 5
    for method, path, *params in asked:
        for surface in (then, now):
            operation = surface[f"{method} {path}"]
            for name in params:
                assert f"query:{name}" in operation["parameters"], (method, path, name)


# --- Q10-T5 · the pinned older client ------------------------------------------------------------------


def test_the_client_run_here_is_the_last_supported_releases_client():
    import subprocess

    for path in CLIENT_AT_0C07DE3E:
        then = subprocess.run(["git", "show", f"0c07de3e:{path}"], cwd=ROOT, capture_output=True, check=False)
        if then.returncode:  # a shallow or exported tree: the comparison needs the history
            pytest.skip("commit 0c07de3e is not in this checkout")
        # The product's name, written OpenAlvary since, is in its comments and messages: nothing else may differ.
        renamed = then.stdout.replace(b"Open Alvary", b"OpenAlvary")
        assert (
            hashlib.sha256(renamed).hexdigest() == hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
        ), f"{path} differs from the last supported release: keep the older client for these tests"


def test_an_old_client_skips_a_kind_of_change_and_fields_it_does_not_know_and_applies_the_rest():
    client, server, _ = scripted()
    started(client, server)
    unknown = event("consolidation_published", work={"id": U1["source_id"]}, extra_field={"a": 1})
    known = event("legal_effect_recorded", work={"id": U1["source_id"]}, another_new_field=7)
    page = changes(unknown, known) | {"a_new_top_level_field": "x"}
    result = step(
        server, [exchange("GET", "/changes", page, params={"resume_token": "r1.start"})], client.sync_changes
    )
    # The page is not refused (changes.md: skip a kind you do not know), and the kind it knows still
    # flags the cached unit: an unknown neighbour does not hide a known change.
    assert result.events == 2 and "currentness" in flags(client)[U1["anchor_id"]]
    assert client.cache.feed()["resume_token"] == "r1.next"


def test_an_old_client_keeps_what_a_pack_says_when_the_pack_gains_fields():
    grown = copy.deepcopy(PACK)
    grown["a_new_section"] = {"k": "v"}
    for unit in grown["evidence"]:
        unit["a_new_field"] = "ignored"
    client, server, _ = scripted()
    step(
        server, [exchange("GET", "/changes", "$changes_start", params={"start": "now"})], client.sync_changes
    )
    answer = step(
        server,
        [exchange("GET", "/retrieve", grown, headers={"ETag": 'W/"g"'}, params={"q": "breach"})],
        lambda: client.retrieve("breach"),
    )
    assert answer.pack == grown and not answer.from_cache  # handed on whole, bytes and warnings unchanged
    for unit, given in zip(answer.units, grown["evidence"], strict=True):
        assert unit.unit == given and unit.label == "checked"
        assert unit.unit["text"].encode() == given["text"].encode()


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (429, "$problem_rate_limited", "RateLimited"),
        (503, "$problem_unavailable", "Unavailable"),
        (404, {"code": "unavailable", "status": 404, "detail": "Not public."}, "Refused"),
        (410, {"code": "withdrawn", "status": 410, "detail": "Withdrawn."}, "Refused"),
        (418, {"code": "a_code_from_the_future", "status": 418, "detail": "New."}, "Refused"),
    ],
)
def test_an_old_client_fails_safely_on_a_refusal_and_never_answers_from_it(status, body, error):
    client, server, clock = scripted()
    step(
        server, [exchange("GET", "/changes", "$changes_start", params={"start": "now"})], client.sync_changes
    )
    headers = {"Retry-After": "3600"} if status in (429, 503) else {}
    refused = [exchange("GET", "/retrieve", body, status, headers=headers, params={"q": "breach"})]
    server.expect(refused)
    with pytest.raises(oa.OpenAlvaryError) as raised:
        client.retrieve("breach")
    assert type(raised.value).__name__ == error, type(raised.value).__name__
    assert not list(client.cache.scan("unit"))  # nothing of a refusal is kept as evidence


def test_the_conformance_pack_still_covers_what_q10_t5_asks_an_old_client_to_keep():
    names = " ".join(sorted(SCENARIOS))
    for need in ("withdrawal", "later text", "currentness", "feed reset", "stale cursor", "out of reach"):
        assert need in names, need
    assert "Retry-After" in names and "seven days" in names
    assert isinstance(conformance.scenarios(), list) and httpx  # the pack is the one the client tests run
