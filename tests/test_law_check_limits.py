"""Law check's limits (proposal 2026-11-29): call log lines, short waits, sessions and check_claims."""

import json
import logging
from dataclasses import replace

import pytest
from test_law_check_service import _admission_config, _build_mcp_stack, _law_check_access, _make_signer, _rpc

from accounts import keys
from api.admission import AdmissionConfig, SessionLimits
from api.law_check import MAX_CLAIMS, SESSION_HEADER, mint_session, session_nonce
from api.receipts import verify_receipt

QUOTE = "Synthetic fixture — not legislation.\nSection 1. Test only."
LIMITS = SessionLimits(
    secret=b"k" * 32,
    capacity=40,
    refill_per_minute=20,
    concurrency=2,
    issue_capacity=3,
    issue_per_hour=30,
    lifetime_seconds=86_400,
)


class RecordingAdmission:
    """Admits everything and records what was asked; ``refuse`` makes the next admits refuse."""

    def __init__(self):
        self.requests = []
        self.refuse = None

    def admit(self, request):
        self.requests.append(request)
        if self.refuse is not None:
            return self.refuse
        return {"admitted": True, "lease_id": f"lease-{len(self.requests)}", "buckets": {}}

    def release(self, _lease):
        pass


def _stack(store, cleared, *, sessions=None, signer=None, now=1_800_000_000.0):
    store.save(cleared)
    secret = keys.generate().secret
    source_id = cleared.sources[0].id
    visitors = RecordingAdmission()
    config = replace(_admission_config(), sessions=sessions)
    client, _, law_check = _build_mcp_stack(
        store,
        lambda _: _law_check_access([source_id]),
        signer=signer,
        agents_admission_config=config,
        agents_admission_store=visitors,
        key_provider=lambda: secret,
        require_admission=True,
    )
    law_check.wall_clock = lambda: now
    return client, visitors, law_check


def _log_lines(caplog):
    return [json.loads(r.message) for r in caplog.records if r.name == "open_alvary.law_check"]


# Sessions: the id itself.


def test_a_session_id_verifies_until_it_expires_and_never_when_altered():
    value = mint_session(LIMITS, 1_000_000.0)
    nonce = session_nonce(LIMITS, value, 1_000_000.0)
    assert nonce is not None and len(nonce) == 32
    assert session_nonce(LIMITS, value, 1_000_000.0 + 86_399) == nonce
    assert session_nonce(LIMITS, value, 1_000_000.0 + 86_400) is None
    assert session_nonce(LIMITS, value, 1_000_000.0 - 120) is None  # made too far in the future
    prefix, payload, mac = value.split(".")
    tampered = f"{prefix}.{payload[:-2]}AA.{mac}"
    assert session_nonce(LIMITS, tampered, 1_000_000.0) is None
    assert session_nonce(LIMITS, "s1.x.y", 1_000_000.0) is None
    assert session_nonce(LIMITS, "", 1_000_000.0) is None
    other = replace(LIMITS, secret=b"o" * 32)
    assert session_nonce(other, value, 1_000_000.0) is None
    # Rotation: the old secret, moved to previous_secret, still verifies ids it made.
    rotated = replace(LIMITS, secret=b"n" * 32, previous_secret=LIMITS.secret)
    assert session_nonce(rotated, value, 1_000_000.0) == nonce
    assert all(0x21 <= ord(c) <= 0x7E for c in value)


def test_session_limits_are_checked_and_loaded_from_the_secret_file(tmp_path):
    with pytest.raises(ValueError):
        replace(LIMITS, secret=b"short")
    with pytest.raises(ValueError):
        replace(LIMITS, lifetime_seconds=30)
    with pytest.raises(ValueError):
        replace(_admission_config(identity_concurrency=4), sessions=replace(LIMITS, concurrency=5))
    config = _admission_config()
    data = {
        **{
            k: getattr(config, k) for k in config.__dataclass_fields__ if k not in ("byte_limits", "sessions")
        },
        "hmac_secret": config.hmac_secret.hex(),
        "previous_hmac_secret": None,
        "sessions": {
            "secret": ("ab" * 32),
            "capacity": 40,
            "refill_per_minute": 20,
            "concurrency": 2,
            "issue_capacity": 30,
            "issue_per_hour": 30,
            "lifetime_seconds": 86_400,
        },
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    loaded = AdmissionConfig.load(path)
    assert loaded.sessions.secret == bytes.fromhex("ab" * 32) and loaded.sessions.previous_secret is None
    data.pop("sessions")
    path.write_text(json.dumps(data))
    assert AdmissionConfig.load(path).sessions is None


# Sessions: through /agents/mcp.


def test_without_sessions_the_admission_request_is_as_before(store, cleared):
    client, visitors, _ = _stack(store, cleared)
    init = client.post("/agents/mcp", json=_rpc("initialize", {"protocolVersion": "2025-06-18"}))
    assert SESSION_HEADER.lower() not in {k.lower() for k in init.headers}
    assert visitors.requests == []  # initialize does no database work
    client.post(
        "/agents/mcp", json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}})
    )
    (request,) = visitors.requests
    assert [b["key"].split("-")[0] for b in request["buckets"]] == ["agents:ip"]
    assert {c["limit"] for c in request["concurrency"]} == {4, 10}


def test_initialize_gives_a_session_and_calls_with_it_have_their_own_share(store, cleared):
    client, visitors, _ = _stack(store, cleared, sessions=LIMITS)
    init = client.post("/agents/mcp", json=_rpc("initialize", {"protocolVersion": "2025-06-18"}))
    session_id = init.headers[SESSION_HEADER]
    assert init.headers["access-control-expose-headers"] == "Mcp-Session-Id"
    (issue,) = visitors.requests
    assert issue["concurrency"] == [] and issue["buckets"][0]["key"].startswith("agents:issue-")
    assert issue["buckets"][0]["capacity"] == 3 and issue["buckets"][0]["refill_per_minute"] == 0.5

    nonce = session_nonce(LIMITS, session_id, 1_800_000_000.0)
    client.post(
        "/agents/mcp",
        headers={SESSION_HEADER: session_id},
        json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
    )
    call = visitors.requests[-1]
    keys_ = [b["key"] for b in call["buckets"]]
    assert keys_[0].startswith("agents:ip-") and keys_[1] == f"agents:session-{nonce}"
    assert call["buckets"][0]["capacity"] == 40 and call["buckets"][1]["capacity"] == 40
    assert {"key": f"agents:session-{nonce}", "limit": 2} in call["concurrency"]

    # Initialising again with a valid session keeps it: no new session, no charge.
    before = len(visitors.requests)
    again = client.post(
        "/agents/mcp",
        headers={SESSION_HEADER: session_id},
        json=_rpc("initialize", {"protocolVersion": "2025-06-18"}),
    )
    assert again.status_code == 200 and SESSION_HEADER.lower() not in {k.lower() for k in again.headers}
    assert len(visitors.requests) == before


def test_a_forged_or_missing_session_shares_one_browsers_share_per_address(store, cleared):
    client, visitors, _ = _stack(store, cleared, sessions=LIMITS)
    for headers in ({}, {SESSION_HEADER: "s1.forged.value"}):
        client.post(
            "/agents/mcp",
            headers=headers,
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
        call = visitors.requests[-1]
        assert call["buckets"][1]["key"].startswith("agents:nosession-")
        assert not any(c["key"].startswith("agents:session-") for c in call["concurrency"])
    assert visitors.requests[0]["buckets"][1]["key"] == visitors.requests[1]["buckets"][1]["key"]


def test_initialize_succeeds_without_a_session_when_the_address_has_made_enough(store, cleared, caplog):
    client, visitors, _ = _stack(store, cleared, sessions=LIMITS)
    visitors.refuse = {"admitted": False, "blocked": ["agents:issue-x"], "retry_after": 120}
    init = client.post("/agents/mcp", json=_rpc("initialize", {"protocolVersion": "2025-06-18"}))
    assert init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "open-alvary-law-check"
    assert SESSION_HEADER.lower() not in {k.lower() for k in init.headers}


def test_a_session_refusal_says_which_limit_and_waits_briefly(store, cleared, caplog):
    client, visitors, _ = _stack(store, cleared, sessions=LIMITS)
    session_id = client.post("/agents/mcp", json=_rpc("initialize")).headers[SESSION_HEADER]
    nonce = session_nonce(LIMITS, session_id, 1_800_000_000.0)
    visitors.refuse = {"admitted": False, "blocked": [f"agents:session-{nonce}"], "retry_after": 29}
    with caplog.at_level(logging.INFO, logger="open_alvary.law_check"):
        refused = client.post(
            "/agents/mcp",
            headers={SESSION_HEADER: session_id},
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
    assert refused.json()["result"]["structuredContent"] == {"code": "rate_limited", "retry_after_seconds": 3}
    line = _log_lines(caplog)[-1]
    assert line["outcome"] == "rate_limited" and line["blocked"] == "session" and line["session"] is True


# Log lines.


def test_log_lines_label_the_group_by_day_and_name_the_limit_that_refused(store, cleared, caplog):
    client, visitors, law_check = _stack(store, cleared)
    with caplog.at_level(logging.INFO, logger="open_alvary.law_check"):
        client.post(
            "/agents/mcp",
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
        visitors.refuse = {"admitted": False, "blocked": ["agents:ip-x"], "retry_after": 2}
        client.post(
            "/agents/mcp",
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
        visitors.refuse = {"admitted": False, "blocked": ["agents:global-all"], "retry_after": 1}
        client.post(
            "/agents/mcp",
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
        law_check.wall_clock = lambda: 1_800_000_000.0 + 86_400
        visitors.refuse = None
        client.post(
            "/agents/mcp",
            json=_rpc("tools/call", {"name": "search_catalogue", "arguments": {"query": "Act"}}),
        )
    ok, limited, busy, next_day = _log_lines(caplog)
    assert ok["severity"] == "INFO" and "blocked" not in ok and "session" not in ok
    assert len(ok["group"]) == 8 and ok["group"] == limited["group"] == busy["group"]
    assert "203.0.113.10" not in json.dumps([ok, limited, busy, next_day])
    assert limited["blocked"] == "address" and busy["blocked"] == "queue_deadline"
    assert next_day["group"] != ok["group"]


# check_claims.


def test_check_claims_checks_each_claim_under_one_admission(store, cleared, caplog):
    signer, _ = _make_signer()
    client, visitors, _ = _stack(store, cleared, signer=signer)
    claims = [
        {"anchor_id": "test-node", "quote": QUOTE},
        {"anchor_id": "test-node", "quote": "too short"},
        {"anchor_id": "test-node", "quote": QUOTE, "unknown": 1},
    ]
    with caplog.at_level(logging.INFO, logger="open_alvary.law_check"):
        resp = client.post(
            "/agents/mcp", json=_rpc("tools/call", {"name": "check_claims", "arguments": {"claims": claims}})
        )
    assert len(visitors.requests) == 1
    result = resp.json()["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == "Checked 1 of 3 quotations."
    first, second, third = result["structuredContent"]["results"]
    assert json.loads(result["content"][1]["text"]) == result["structuredContent"]
    assert first["index"] == 0 and first["ok"] is True
    assert verify_receipt(first["receipt"], signer.jwks(), claim=first["claim"])["ok"] is True
    assert second["ok"] is False and second["code"] == "quote_too_short"
    assert third["ok"] is False and third["code"] == "invalid_params"
    line = _log_lines(caplog)[-1]
    assert line["tool"] == "check_claims" and line["claims"] == 3 and line["outcome"] == "partial"
    assert QUOTE not in json.dumps(_log_lines(caplog))


@pytest.mark.parametrize(
    "arguments",
    [{}, {"claims": []}, {"claims": [{}] * (MAX_CLAIMS + 1)}, {"claims": ["x"]}, {"claims": [{}], "more": 1}],
)
def test_check_claims_refuses_a_malformed_list_before_admission(store, cleared, arguments):
    client, visitors, _ = _stack(store, cleared)
    resp = client.post(
        "/agents/mcp", json=_rpc("tools/call", {"name": "check_claims", "arguments": arguments})
    )
    assert resp.json()["error"]["code"] == -32602 and visitors.requests == []


def test_check_claims_stops_at_the_plans_limit(store, cleared, monkeypatch):
    client, _, law_check = _stack(store, cleared)
    calls = []

    async def refused_gate(id_, tool, arguments, key, **kwargs):
        calls.append(tool)
        return 429, {"retry-after": "4"}, b"{}"

    monkeypatch.setattr(law_check, "_invoke_gate", refused_gate)
    claims = [{"anchor_id": "test-node", "quote": QUOTE}] * 3
    resp = client.post(
        "/agents/mcp", json=_rpc("tools/call", {"name": "check_claims", "arguments": {"claims": claims}})
    )
    result = resp.json()["result"]
    assert calls == ["check_claim"]
    assert result["isError"] is True
    assert result["structuredContent"] == {"code": "service_rate_limited", "retry_after_seconds": 4}
