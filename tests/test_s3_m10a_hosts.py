"""S3 (M10a) step 6: the expiry contract for "verified" host labels (HOST-T3).

web/src/ai-hosts.ts is the one registry every page reads. These tests run its own rule under Node (which
runs TypeScript as it is from version 23.6) at chosen instants, and hold the registry to the server it
describes. No host is contacted: the live journeys per host need the owner's accounts (D3-4).
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from api.credentials import SCOPE
from api.mcp import SUPPORTED_PROTOCOL_VERSIONS, TOOLS

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "web" / "src" / "ai-hosts.ts"
VERIFIED = ("claude", "code", "codex", "antigravity")
OFFERED = [f"{t['name']}({', '.join(t['inputSchema'].get('required', []))})" for t in TOOLS]
HARNESS = """
import { AI_HOSTS, CURRENT_CONTRACT, claimProblem, verifiedHosts, hostListText, lapsesOn } from %s;
const cases = JSON.parse(process.argv[2]);
const merge = (host, over) => {
  if (!over) return host;
  const out = { ...host, ...over };
  if (over.verification === null) delete out.verification;
  else if (over.verification)
    out.verification = {
      ...host.verification,
      ...over.verification,
      testedBuild: { ...host.verification?.testedBuild, ...(over.verification.testedBuild ?? {}) },
    };
  return out;
};
const out = cases.map((c) => {
  if (c.list) return verifiedHosts(new Date(c.now)).map((h) => h.id);
  if (c.text) return hostListText(verifiedHosts(new Date(c.now)), c.text);
  const host = merge(AI_HOSTS.find((h) => h.id === c.id), c.over);
  return claimProblem(host, new Date(c.now), c.contract ?? CURRENT_CONTRACT);
});
console.log(JSON.stringify({ out, contract: CURRENT_CONTRACT, hosts: AI_HOSTS,
  lapses: Object.fromEntries(AI_HOSTS.map((h) => [h.id, lapsesOn(h)])) }));
"""


def _node():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout
    major, minor = (int(part) for part in version.strip().lstrip("v").split(".")[:2])
    if (major, minor) < (23, 6):
        pytest.skip("this Node cannot run TypeScript as it is")
    return node


def ask(cases, tmp_path):
    script = tmp_path / "hosts.mjs"
    script.write_text(HARNESS % json.dumps(REGISTRY.as_uri()))
    done = subprocess.run(
        [_node(), "--no-warnings", str(script), json.dumps(cases)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    return ask([], tmp_path_factory.mktemp("hosts"))


def _instant(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _z(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the records ------------------------------------------------------------------------------------


def test_each_verified_host_has_its_own_whole_record(registry):
    hosts = {host["id"]: host for host in registry["hosts"]}
    assert tuple(h["id"] for h in registry["hosts"] if h["status"] == "verified") == VERIFIED
    for name in VERIFIED:
        proof = hosts[name]["verification"]
        assert set(proof) == {
            "verifiedAt", "expiresAt", "testedBuild", "versions", "owner", "backup", "authMode", "clientSurface",
            "scope", "evidence",
        }, name  # fmt: skip
        assert set(proof["testedBuild"]) == {"host", "protocols", "server", "tools"} and all(
            proof["testedBuild"].values()
        )
        verified, expires = _instant(proof["verifiedAt"]), _instant(proof["expiresAt"])
        assert timedelta(0) < expires - verified <= timedelta(days=180), name  # a finite deadline
        assert verified <= datetime.now(UTC), name
        assert proof["authMode"] == hosts[name]["authMethod"] and proof["owner"] and proof["evidence"]
        # The evidence reference names where the proof is, and nothing private.
        assert not re.search(r"@|token|secret|password|Bearer", proof["evidence"], re.I), name
    # A host that is not claimed carries no proof it could be mistaken for.
    assert all("verification" not in host for host in registry["hosts"] if host["status"] != "verified")


def test_the_four_carried_over_labels_lapse_thirty_days_after_the_contract_landed(registry):
    # Owner's default D3-6. A label checked again gets its own later deadline in its own record.
    for host in registry["hosts"]:
        if host["id"] in VERIFIED:
            assert host["verification"]["expiresAt"] == "2027-01-23T00:00:00Z", host["id"]


def test_the_registry_describes_the_server_as_it_is(registry):
    # A change of protocol revisions or of the permission asked for must be made here too, and then
    # every host not checked again against it stops being listed.
    assert registry["contract"]["protocols"] == ", ".join(SUPPORTED_PROTOCOL_VERSIONS)
    assert registry["contract"]["scope"] == SCOPE == "corpus:read"
    assert registry["contract"]["tools"] == OFFERED


# --- the rule, at chosen instants --------------------------------------------------------------------

DEADLINE = _instant("2027-01-23T00:00:00Z")


@pytest.mark.parametrize("host", VERIFIED)
def test_a_label_holds_until_its_deadline_and_not_at_or_after_it(host, tmp_path):
    moments = {
        "the day it landed": _instant("2026-12-24T12:00:00Z"),
        "one second before": DEADLINE - timedelta(seconds=1),
        "exactly at": DEADLINE,
        "one second after": DEADLINE + timedelta(seconds=1),
        "a day after": DEADLINE + timedelta(days=1),
        "a year after": DEADLINE + timedelta(days=365),
    }
    out = ask([{"id": host, "now": _z(at)} for at in moments.values()], tmp_path)["out"]
    assert dict(zip(moments, out, strict=True)) == {
        "the day it landed": None,
        "one second before": None,
        "exactly at": "expired",
        "one second after": "expired",
        "a day after": "expired",
        "a year after": "expired",
    }


def test_every_page_lists_the_same_hosts_and_none_after_the_deadline(tmp_path):
    before, after = _z(DEADLINE - timedelta(seconds=1)), _z(DEADLINE)
    out = ask(
        [
            {"list": True, "now": before},
            {"list": True, "now": after},
            {"text": "or", "now": before},
            {"text": "or", "now": after},
            {"text": "and", "now": after},
        ],
        tmp_path,
    )["out"]
    assert out[0] == list(VERIFIED) and out[1] == []
    assert out[2] == "Claude, Claude Code, Codex or Antigravity"
    assert out[3] == "an AI app" and out[4] == "AI apps"  # the sentences still read with nobody listed


def test_the_pages_read_the_list_when_they_are_shown_not_when_the_site_is_built():
    # A page restored from a cache, or left open, must stop listing a host at its deadline: no page
    # may keep the list in a constant made when the script loaded.
    for page in ("main.tsx", "connect.tsx", "console/pages.tsx", "docs/pages.ts"):
        text = (ROOT / "web" / "src" / page).read_text()
        assert "verifiedHosts(" in text, page
        # (a function that reads it, `const f = () => ...`, is read each time it is called)
        assert not re.search(r"^(export )?const \w+ = (?!\([^)]*\) =>)[^\n]*verifiedHosts\(\)", text, re.M), (
            page
        )
        assert not re.search(r'status === "verified"', text), page  # only the registry's rule decides
    assert REGISTRY.read_text().count('host.status === "verified"') == 0


@pytest.mark.parametrize("host", VERIFIED)
@pytest.mark.parametrize(
    ("over", "problem"),
    [
        ({"verification": None}, "no_record"),
        ({"verification": {"owner": ""}}, "incomplete_record"),
        ({"verification": {"backup": ""}}, "incomplete_record"),
        ({"verification": {"versions": ""}}, "incomplete_record"),
        ({"verification": {"testedBuild": {"tools": []}}}, "incomplete_record"),
        ({"verification": {"testedBuild": {"tools": ["get_source(source_id, day)"]}}}, "tools_changed"),
        ({"verification": {"evidence": "  "}}, "incomplete_record"),
        ({"verification": {"testedBuild": {"host": ""}}}, "incomplete_record"),
        ({"verification": {"testedBuild": {"server": ""}}}, "incomplete_record"),
        ({"verification": {"expiresAt": ""}}, "invalid_date"),
        ({"verification": {"expiresAt": "never"}}, "invalid_date"),
        ({"verification": {"expiresAt": "2027-01-23"}}, "invalid_date"),  # a day is not an instant
        ({"verification": {"expiresAt": "2027-01-23T00:00:00+01:00"}}, "invalid_date"),  # UTC only
        ({"verification": {"verifiedAt": "2026-13-45T00:00:00Z"}}, "invalid_date"),
        ({"verification": {"expiresAt": "2027-02-31T00:00:00Z"}}, "invalid_date"),  # no such day
        ({"verification": {"expiresAt": "2027-01-23T24:00:00Z"}}, "invalid_date"),
        ({"verification": {"expiresAt": "2026-11-01T00:00:00Z"}}, "inconsistent_dates"),
        (
            {"verification": {"verifiedAt": "2026-12-01T00:00:00Z", "expiresAt": "2026-12-01T00:00:00Z"}},
            "inconsistent_dates",
        ),
        ({"verification": {"verifiedAt": "2026-12-30T00:00:00Z"}}, "dated_in_the_future"),
        ({"verification": {"expiresAt": "2026-12-23T23:59:59Z"}}, "expired"),  # yesterday's deadline
        ({"verification": {"scope": "corpus:write"}}, "permission_changed"),
        ({"verification": {"authMode": "api_key"}}, "sign_in_changed"),
        ({"authMethod": "oauth_dcr"}, "sign_in_changed"),
        ({"verification": {"testedBuild": {"protocols": "2025-06-18"}}}, "build_changed"),
        ({"status": "deferred"}, "not_claimed"),
    ],
)
def test_proof_that_is_missing_inconsistent_or_made_against_something_else_supports_no_label(
    host, over, problem, tmp_path
):
    [found] = ask([{"id": host, "now": "2026-12-24T12:00:00Z", "over": over}], tmp_path)["out"]
    assert found == problem


@pytest.mark.parametrize("host", VERIFIED)
def test_a_change_of_protocol_or_permission_on_the_server_ends_every_label_until_it_is_checked_again(
    host, tmp_path
):
    now = "2026-12-24T12:00:00Z"
    newer = {"protocols": "2027-03-01, 2026-07-28", "scope": "corpus:read", "tools": OFFERED}
    wider = {
        "protocols": ", ".join(SUPPORTED_PROTOCOL_VERSIONS),
        "scope": "corpus:read corpus:export",
        "tools": OFFERED,
    }
    today = {"protocols": ", ".join(SUPPORTED_PROTOCOL_VERSIONS), "scope": "corpus:read"}
    fewer = today | {"tools": OFFERED[1:]}
    more = today | {"tools": [*OFFERED, "get_more()"]}
    again = {
        "verification": {
            "verifiedAt": "2026-12-24T09:00:00Z",
            "expiresAt": "2027-03-24T09:00:00Z",
            "testedBuild": {"host": "1.2.3", "protocols": newer["protocols"], "server": "abcdef12"},
            "evidence": "docs/reviews/hosts/2026-12-24 (redacted)",
        }
    }
    out = ask(
        [
            {"id": host, "now": now, "contract": newer},
            {"id": host, "now": now, "contract": wider},
            {"id": host, "now": now, "contract": newer, "over": again},  # a fresh, independent check
            {
                "id": host,
                "now": "2027-02-01T00:00:00Z",
                "contract": newer,
                "over": again,
            },  # past the old date
            {"id": host, "now": "2027-03-24T09:00:00Z", "contract": newer, "over": again},  # and its own end
            {"id": host, "now": now, "contract": fewer},  # a tool it used is gone
            {"id": host, "now": now, "contract": more},  # one was added: nothing it used changed
        ],
        tmp_path,
    )["out"]
    assert out == ["build_changed", "permission_changed", None, None, "expired", "tools_changed", None]


def test_hosts_that_were_never_checked_stay_unlisted_whatever_the_date(tmp_path):
    names = ("chatgpt", "cowork", "gemini-cli", "cursor", "rest")
    out = ask([{"id": name, "now": "2026-12-24T12:00:00Z"} for name in names], tmp_path)["out"]
    assert out == ["not_claimed"] * 5
    # Nor does a record pasted onto one of them list it: the claim itself must be made.
    borrowed = {"verification": {"verifiedAt": "2026-12-01T00:00:00Z", "expiresAt": "2027-01-23T00:00:00Z"}}
    assert ask([{"id": "cursor", "now": "2026-12-24T12:00:00Z", "over": borrowed}], tmp_path)["out"] == [
        "not_claimed"
    ]


def test_the_guide_built_ahead_of_time_says_how_long_each_listing_holds(registry):
    assert {registry["lapses"][name] for name in VERIFIED} == {"23 January 2027"}
    pages = (ROOT / "web" / "src" / "docs" / "pages.ts").read_text()
    assert "this listing holds until ${lapsesOn(host)}" in pages
