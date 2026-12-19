"""The credential gate (MAC-05–07) without a database: challenges, the second check, tokens."""

import base64
import json
import math
import time
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from accounts import keys
from api.admission import AdmissionUnavailable
from api.bodylimit import BodyLimit
from api.credentials import (
    GRANT_CLAIM,
    CredentialGate,
    DiscoverControl,
    FailedKeys,
    GateConfig,
    TokenVerifier,
    class_refusal,
    jsonrpc_problem,
    problem,
)
from rights.bytes import LedgerConflict, LedgerUnavailable, Reservation

ISSUER = "https://login.example.test/"
RESOURCE = "https://api.example.test/api/v1"
METADATA = "https://api.example.test/.well-known/oauth-protected-resource/api/v1"
PEPPER = b"q" * 32
OK = {
    "ok": True,
    "organisation": "org_00000000000000000000000000",
    "credential": "key_" + "a" * 32,
    "tier": {"id": "pilot", "includes": ["rest"], "allowance": {"requests_per_minute": 60}},
    "scope": {"all": True},
}


def app():
    inner = FastAPI()

    @inner.get("/sources")
    def sources(request: Request):
        return {"organisation": request.state.access["organisation"]}

    @inner.get("/tiers")
    def tiers():
        return {"tiers": []}

    @inner.get("/unchanged")
    def unchanged():
        return Response(status_code=304)

    @inner.get("/missing")
    def missing(request: Request):
        return problem("unavailable", request.state.request_id)

    return inner


def gate(check, verifier=None, usage=None, ledger=None, admission=None):
    parent = FastAPI()
    parent.mount(
        "/api/v1",
        CredentialGate(
            app(),
            config=GateConfig(RESOURCE, "rest", "api", METADATA, public_paths=frozenset({"/tiers"})),
            check=check,
            record_usage=(usage.append if usage is not None else lambda e: None),
            admission=admission,
            verifier=verifier,
            key_pepper=PEPPER,
            ledger=ledger,
        ),
    )
    return TestClient(parent)


WRONG = {"ok": False, "code": "invalid_credentials"}
PROXY = "35.191.0.1"  # the load balancer's own entry, as trusted_proxies=2 reads X-Forwarded-For


def behind_the_edge(check, failed_keys, verifier=None, jsonrpc=False):
    parent = FastAPI()
    parent.mount(
        "/api/v1",
        CredentialGate(
            app(),
            config=GateConfig(RESOURCE, "rest", "api", METADATA, trusted_proxies=2, jsonrpc=jsonrpc),
            check=check,
            record_usage=lambda e: None,
            admission=None,
            verifier=verifier,
            key_pepper=PEPPER,
            failed_keys=failed_keys,
        ),
    )
    client = TestClient(parent)

    def asks(secret, address="198.51.100.7", forged=""):
        return client.get(
            "/api/v1/sources",
            headers={
                "Authorization": f"Bearer {secret}",
                "X-Forwarded-For": f"{forged}{address},{PROXY}",
            },
        )

    return asks


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_an_address_sending_wrong_keys_stops_reaching_the_database():
    seen = []
    asks = behind_the_edge(lambda asked: (seen.append(asked), WRONG)[1], FailedKeys(limit=3))
    made_up = [keys.generate().secret for _ in range(4)]
    assert [asks(secret).status_code for secret in made_up[:3]] == [401, 401, 401]
    held = asks(made_up[3])
    assert held.status_code == 429 and held.json()["code"] == "rate_limited"
    assert 0 < int(held.headers["retry-after"]) <= 60
    assert len(seen) == 3  # the fourth cost the database nothing
    assert asks(made_up[3], address="198.51.100.8").status_code == 401  # another address is its own


def test_forging_x_forwarded_for_does_not_get_round_the_count():
    failed = FailedKeys(limit=2)
    seen = []
    asks = behind_the_edge(lambda asked: (seen.append(asked), WRONG)[1], failed)
    answers = [asks(keys.generate().secret, forged=f"203.0.113.{i},").status_code for i in range(4)]
    assert answers == [401, 401, 429, 429] and len(seen) == 2


def test_the_hold_ends_with_the_minute():
    clock = Clock()
    asks = behind_the_edge(lambda asked: WRONG, FailedKeys(limit=1, clock=clock))
    assert asks(keys.generate().secret).status_code == 401
    assert asks(keys.generate().secret).status_code == 429
    clock.now += 61
    assert asks(keys.generate().secret).status_code == 401


def test_a_right_key_counts_for_nothing_and_a_malformed_one_costs_the_database_nothing():
    seen = []
    asks = behind_the_edge(lambda asked: (seen.append(asked), OK)[1], FailedKeys(limit=1))
    secret = keys.generate().secret
    assert [asks(secret).status_code for _ in range(3)] == [200, 200, 200]
    seen.clear()
    assert asks("oa_live_short").status_code == 401
    assert seen == []
    assert asks(secret).status_code == 200  # the malformed one above was not counted against the address


def test_an_admin_key_never_reads_and_costs_the_database_nothing():
    seen = []
    asks = behind_the_edge(lambda asked: (seen.append(asked), OK)[1], FailedKeys(limit=1))
    answers = [asks(keys.generate_admin().secret) for _ in range(3)]
    assert [a.status_code for a in answers] == [403, 403, 403]
    assert answers[0].json()["code"] == "admin_key_not_for_reading" and seen == []
    assert asks(keys.generate().secret).status_code == 200  # not counted as wrong keys


def test_other_refusals_are_not_wrong_keys():
    inactive = {"ok": False, "code": "account_inactive"}
    asks = behind_the_edge(lambda asked: inactive, FailedKeys(limit=1))
    assert [asks(keys.generate().secret).status_code for _ in range(3)] == [403, 403, 403]


def test_anthropics_shared_hosts_are_never_held_back():
    asks = behind_the_edge(lambda asked: WRONG, FailedKeys(limit=1))
    answers = [asks(keys.generate().secret, address="160.79.104.9").status_code for _ in range(3)]
    assert answers == [401, 401, 401]


def test_a_token_is_never_held_back_for_an_addresss_wrong_keys(signer):
    asks = behind_the_edge(lambda asked: OK, FailedKeys(limit=0), verifier=verifier_for(signer))
    assert asks(signer.token()).status_code == 200


def test_memory_is_bounded_and_holds_no_address():
    clock = Clock()
    failed = FailedKeys(limit=5, max_addresses=10, clock=clock)
    for i in range(50):
        failed.failed(f"198.51.100.{i}")
    assert len(failed._seen) == 10
    assert "198.51.100" not in repr(failed._seen)
    clock.now += 61
    failed.failed("203.0.113.1")
    assert len(failed._seen) == 1  # a finished minute is forgotten


def test_mcp_is_told_in_its_own_form():
    asks = behind_the_edge(lambda asked: WRONG, FailedKeys(limit=1), jsonrpc=True)
    assert asks(keys.generate().secret).status_code == 401
    held = asks(keys.generate().secret)
    assert held.status_code == 429 and held.json()["error"]["code"] == 10003


class Ledger:
    """rights.bytes.ByteLedger's steps in memory: reserve (charged at once), begin, settle or release."""

    def __init__(self, down=False):
        self.down, self.spent, self.open, self.steps = down, {}, {}, []

    def reserve(self, admission_id, nbytes, scopes, lease_seconds):
        if self.down:
            raise LedgerUnavailable("down")
        # Every scope or none, as policy.reserve_bytes does; one scope's steps keep their old shape.
        self.steps.append(("reserve", scopes[0] if len(scopes) == 1 else tuple(scopes), nbytes))
        blocked, wait = [], 0
        for scope in scopes:
            used = self.spent.get(scope.key, 0) + sum(
                n for r in self.open.values() for k, n in r if k == scope.key
            )
            if used + nbytes > scope.capacity:
                blocked.append(scope.key)
                wait = max(wait, math.ceil((used + nbytes - scope.capacity) * 60 / scope.refill_per_minute))
        if blocked:
            return Reservation(False, blocked=tuple(blocked), retry_after=wait)
        reservation = uuid4()
        self.open[reservation] = [(scope.key, nbytes) for scope in scopes]
        return Reservation(True, reservation)

    def begin_emission(self, reservation):
        self.steps.append(("begin", reservation in self.open))
        return True

    def settle(self, reservation, sent, receipt):
        for key, _ in self.open.pop(reservation):
            self.spent[key] = self.spent.get(key, 0) + sent
        self.steps.append(("settle", sent, receipt))

    def release(self, reservation):
        self.open.pop(reservation)
        self.steps.append(("release",))


def test_missing_malformed_and_address_credentials_are_refused_with_the_right_challenge():
    client = gate(lambda r: OK)
    missing = client.get("/api/v1/sources")
    assert missing.status_code == 401 and missing.json()["code"] == "credential_required"
    assert missing.headers["content-type"] == "application/problem+json"
    assert (
        missing.headers["www-authenticate"] == f'Bearer resource_metadata="{METADATA}", scope="corpus:read"'
    )
    basic = client.get("/api/v1/sources", headers={"Authorization": "Basic abc"})
    assert (
        basic.json()["code"] == "invalid_credentials"
        and 'error="invalid_token"' in basic.headers["www-authenticate"]
    )
    in_address = client.get("/api/v1/sources?api_key=oa_live_x", headers={"Authorization": "Bearer x"})
    assert in_address.status_code == 400 and in_address.json()["code"] == "credential_not_accepted"
    for named in ("token=x", "Access_Token=x", "limit=1&KEY=x", "apikey=x", "id_token=x"):
        refused = client.get(f"/api/v1/changes?{named}", headers={"Authorization": "Bearer x"})
        assert refused.json()["code"] == "credential_not_accepted", named
    # The change feed's resume token is no credential: the request goes on to the credential check.
    resumed = client.get("/api/v1/changes?resume_token=r1.abc", headers={"Authorization": "Bearer x"})
    assert resumed.json()["code"] == "invalid_credentials"
    assert client.get("/api/v1/tiers").status_code == 200  # public


def test_keys_are_hashed_with_the_pepper_and_refusals_from_the_check_carry_no_challenge():
    seen = []
    secret = keys.generate().secret

    def check(asked):
        seen.append(asked)
        return {"ok": False, "code": "entitlement_lapsed"}

    refused = gate(check).get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert refused.status_code == 403 and refused.json()["code"] == "entitlement_lapsed"
    assert "www-authenticate" not in refused.headers
    assert seen == [
        {"kind": "key", "key_id": keys.parse(secret), "secret_hash": keys.secret_hash(secret, PEPPER).hex()}
    ]
    malformed = gate(check).get("/api/v1/sources", headers={"Authorization": "Bearer oa_live_short"})
    assert malformed.json()["code"] == "invalid_credentials" and len(seen) == 1


def test_the_second_check_stops_a_response_when_access_changed_during_the_request():
    answers = iter([OK, {"ok": False, "code": "invalid_credentials"}])
    usage = []
    response = gate(lambda r: next(answers), usage=usage).get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"}
    )
    assert response.status_code == 401 and response.json()["code"] == "invalid_credentials"
    assert "org_" not in response.text
    assert usage == [
        {
            "organisation": OK["organisation"],
            "credential": OK["credential"],
            "class": "rest",
            "refusal": "invalid_credentials",
        }
    ]
    passed = gate(lambda r: OK, usage=usage).get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"}
    )
    assert passed.status_code == 200 and passed.headers["x-request-id"]
    assert usage[-1]["bytes"] == len(passed.content)


class Admission:
    """api.admission.AdmissionStore's two calls: admitted with what is left of each bucket, or refused."""

    def __init__(self, remaining=None, blocked=None):
        self.remaining, self.requests, self.released, self.blocked = remaining, [], [], blocked

    def admit(self, request):
        self.requests.append(request)
        if self.remaining is None:
            blocked = self.blocked or [request["buckets"][0]["key"]]
            return {"admitted": False, "blocked": blocked, "retry_after": 7}
        return {
            "admitted": True,
            "lease_id": "lease-1",
            "buckets": {b["key"]: {"remaining": self.remaining, "reset": 1} for b in request["buckets"]},
        }

    def release(self, lease):
        self.released.append(lease)


ALLOWANCE = {**OK, "tier": {**OK["tier"], "allowance": {"requests_per_minute": 600, "burst": 100}}}


def test_admitted_answers_state_the_organisations_request_allowance():
    """G13: as the website's data path does (api.admission), each answer counted against the organisation's
    allowance says what is left of it: the burst, its refill time, the requests left and the seconds until
    the burst is full again."""
    admission = Admission(remaining=87)
    client = gate(lambda r: ALLOWANCE, admission=admission)
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    for path, status in (("/api/v1/sources", 200), ("/api/v1/unchanged", 304), ("/api/v1/missing", 404)):
        answer = client.get(path, headers=headers)
        assert answer.status_code == status, path
        assert answer.headers["ratelimit-policy"] == '"organisation";q=100;w=10', path
        assert answer.headers["ratelimit"] == '"organisation";r=87;t=1', path
        # A refusal from the route carries its own request ID: the gate never sends a second one.
        assert len(answer.headers.get_list("x-request-id")) == 1, path
    assert admission.requests[0]["buckets"] == [
        {"key": "org:00000000000000000000000000", "capacity": 100, "refill_per_minute": 600}
    ]
    assert admission.released == ["lease-1"] * 3
    refused = gate(lambda r: ALLOWANCE, admission=Admission()).get("/api/v1/sources", headers=headers)
    assert refused.status_code == 429 and refused.headers["retry-after"] == "7"
    assert "ratelimit" not in refused.headers and refused.headers["x-request-id"]
    unknown = gate(lambda r: ALLOWANCE, admission=Admission(remaining=87)).get("/api/v1/sources")
    assert unknown.status_code == 401 and "ratelimit" not in unknown.headers


def test_public_answers_need_no_credential_and_still_carry_a_request_id():
    public = gate(lambda r: OK, admission=Admission(remaining=1)).get("/api/v1/tiers")
    assert public.status_code == 200 and len(public.headers["x-request-id"]) == 16
    assert "ratelimit" not in public.headers  # nothing is counted


def test_a_tier_without_rest_is_refused():
    no_rest = {**OK, "tier": {**OK["tier"], "includes": ["mcp"]}}
    response = gate(lambda r: no_rest).get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"}
    )
    assert response.status_code == 403 and response.json()["code"] == "entitlement_required"


def with_bytes(per_day):
    return {**OK, "tier": {**OK["tier"], "allowance": {"requests_per_minute": 60, "bytes_per_day": per_day}}}


def test_each_answer_is_charged_to_the_organisations_data_a_day_and_refused_when_it_is_used_up():
    ledger, usage = Ledger(), []
    client = gate(lambda r: with_bytes(200), usage=usage, ledger=ledger)
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    first = client.get("/api/v1/sources", headers=headers)
    size = len(first.content)
    assert first.status_code == 200 and 0 < size < 100
    reserve, begin, settle = ledger.steps
    assert reserve[0] == "reserve" and reserve[2] == size  # its Content-Length, before the first byte
    assert reserve[1].key == "org:00000000000000000000000000" and reserve[1].capacity == 200
    assert reserve[1].refill_per_minute == pytest.approx(200 / 1440)  # a day's bytes over 24 hours
    assert begin == ("begin", True) and settle == ("settle", size, f"sent:{size}")
    while (answer := client.get("/api/v1/sources", headers=headers)).status_code == 200:
        pass
    assert answer.status_code == 429 and answer.json()["code"] == "rate_limited"
    assert "data a day" in answer.json()["detail"] and int(answer.headers["retry-after"]) >= 1
    assert "org_" not in answer.text  # the answer that would have gone over was never sent
    assert ledger.spent["org:00000000000000000000000000"] <= 200 and not ledger.open
    assert usage[-1]["refusal"] == "rate_limited" and all("bytes" in u for u in usage[:-1])


def test_an_answer_without_a_body_costs_nothing_and_a_tier_without_a_byte_allowance_is_not_charged():
    ledger = Ledger()
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    assert (
        gate(lambda r: with_bytes(200), ledger=ledger).get("/api/v1/unchanged", headers=headers).status_code
        == 304
    )
    assert gate(lambda r: OK, ledger=ledger).get("/api/v1/sources", headers=headers).status_code == 200
    assert ledger.steps == []


def test_a_byte_ledger_that_cannot_be_reached_refuses_rather_than_lets_the_answer_through():
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    refused = gate(lambda r: with_bytes(200), ledger=Ledger(down=True)).get(
        "/api/v1/sources", headers=headers
    )
    assert refused.status_code == 503 and refused.json()["code"] == "temporarily_unavailable"
    assert "org_" not in refused.text


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _number(n: int) -> str:
    return _b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


def _part(data: dict) -> str:
    return _b64(json.dumps(data).encode())


class Signer:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = self.key.public_key().public_numbers()
        self.jwks = {"keys": [{"kty": "RSA", "kid": "k1", "n": _number(numbers.n), "e": _number(numbers.e)}]}

    def token(self, **claims):
        body = {
            "iss": ISSUER,
            "aud": RESOURCE,
            "exp": time.time() + 60,
            "sub": "google-oauth2|1",
            "scope": "openid corpus:read",
            GRANT_CLAIM: "grt_00000000000000000000000000",
            **claims,
        }
        signing = f"{_part({'alg': 'RS256', 'kid': 'k1'})}.{_part(body)}"
        return signing + "." + _b64(self.key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256()))


@pytest.fixture
def signer():
    return Signer()


def verifier_for(signer):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=signer.jwks))
    return TokenVerifier(ISSUER, client=httpx.Client(transport=transport))


def test_access_tokens_are_verified_bound_to_the_resource_and_need_the_scope(signer):
    seen = []
    client = gate(lambda asked: (seen.append(asked), OK)[1], verifier=verifier_for(signer))
    good = client.get("/api/v1/sources", headers={"Authorization": f"Bearer {signer.token()}"})
    assert good.status_code == 200
    assert seen[0] == {
        "kind": "grant",
        "grant_id": "grt_00000000000000000000000000",
        "resource": "api",
        "issuer": ISSUER,
        "subject": "google-oauth2|1",
    }
    wrong_audience = client.get(
        "/api/v1/sources",
        headers={"Authorization": f"Bearer {signer.token(aud='https://api.example.test/mcp')}"},
    )
    assert wrong_audience.json()["code"] == "invalid_credentials"
    no_scope = client.get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {signer.token(scope='openid')}"}
    )
    assert no_scope.status_code == 403 and no_scope.json()["code"] == "insufficient_scope"
    assert no_scope.headers["www-authenticate"].startswith('Bearer error="insufficient_scope"')
    expired = client.get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {signer.token(exp=time.time() - 120)}"}
    )
    assert expired.json()["code"] == "invalid_credentials"
    other = Signer()
    forged = client.get("/api/v1/sources", headers={"Authorization": f"Bearer {other.token()}"})
    assert forged.json()["code"] == "invalid_credentials"


def _mcp_gate_app(
    check,
    *,
    usage=None,
    admission=None,
    ledger=None,
    failed_keys=None,
    discover_control=None,
    trusted_proxies=0,
    inner_raises=False,
):
    inner = FastAPI()

    @inner.post("/mcp")
    async def mcp_route(request: Request):
        raw = await request.body()
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        request.state.jsonrpc_id = body.get("id") if isinstance(body, dict) else None
        if inner_raises:
            raise RuntimeError("boom")
        return {
            "jsonrpc": "2.0",
            "id": request.state.jsonrpc_id,
            "result": {"ok": True, "method": body.get("method"), "raw_len": len(raw)},
        }

    from starlette.routing import Route

    gate_app = CredentialGate(
        inner,
        config=GateConfig(
            "https://api.example.test/mcp",
            "mcp",
            "mcp",
            "https://api.example.test/.well-known/oauth-protected-resource/mcp",
            jsonrpc=True,
            trusted_proxies=trusted_proxies,
            discover_control=discover_control,
        ),
        check=check,
        record_usage=(usage.append if usage is not None else lambda e: None),
        admission=admission,
        verifier=None,
        key_pepper=PEPPER,
        ledger=ledger,
        failed_keys=failed_keys,
    )
    parent = FastAPI()
    parent.router.routes.append(Route("/mcp", gate_app, methods=["POST"]))
    parent.add_middleware(BodyLimit)
    return parent


def test_discover_control_admission_shared_bucket_exhaustion_outage_and_lease_release():
    import re

    checked = []
    usage = []
    admission = Admission(remaining=10)
    app_inst = _mcp_gate_app(
        lambda asked: (checked.append(asked), OK)[1],
        usage=usage,
        admission=admission,
        discover_control=DiscoverControl(),
        trusted_proxies=2,
    )
    client = TestClient(app_inst)
    discover_body = {"jsonrpc": "2.0", "id": "d-1", "method": "server/discover"}
    headers = {
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "server/discover",
        "X-Forwarded-For": f"198.51.100.7,{PROXY}",
    }
    resp = client.post("/mcp", json=discover_body, headers=headers)
    assert resp.status_code == 200
    assert resp.headers["x-request-id"]
    assert "ratelimit" not in resp.headers
    assert resp.json()["result"]["method"] == "server/discover"
    assert checked == [] and usage == []  # zero auth check and zero org quota usage
    req = admission.requests[0]
    key = req["buckets"][0]["key"]
    assert key.startswith("discover:") and re.fullmatch(r"^[a-z]+:[A-Za-z0-9_-]{1,128}$", key)
    assert req["concurrency"] == [{"key": key, "limit": 4}, {"key": "global:api", "limit": 512}]
    assert admission.released == ["lease-1"]

    # NEVER_HELD_BACK (160.79.104.0/21) routes to discover:shared with shared limits.
    shared_resp = client.post(
        "/mcp",
        json=discover_body,
        headers={**headers, "X-Forwarded-For": f"160.79.104.9,{PROXY}"},
    )
    assert shared_resp.status_code == 200
    shared_req = admission.requests[1]
    assert shared_req["buckets"] == [{"key": "discover:shared", "capacity": 300, "refill_per_minute": 600}]
    assert shared_req["concurrency"][0] == {"key": "discover:shared", "limit": 20}
    assert admission.released == ["lease-1", "lease-1"]

    # Exhausted -> 429 with Retry-After, retry seconds + help URL, echoing rpc_id.
    exhausted_client = TestClient(
        _mcp_gate_app(lambda a: OK, admission=Admission(remaining=None), discover_control=DiscoverControl())
    )
    limited = exhausted_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 42, "method": "server/discover"},
        headers={"Mcp-Method": "server/discover"},
    )
    assert limited.status_code == 429 and limited.headers["retry-after"] == "7"
    body = limited.json()
    assert body["id"] == 42 and body["error"]["code"] == 10003
    assert "Retry after 7 seconds." in body["error"]["message"]
    assert "https://open.alvary.ai/docs/errors#rate_limited" in body["error"]["message"]
    assert body["error"]["data"]["retryable"] is True and body["error"]["data"]["schema_version"] == "1"

    # Admission store outage -> fail closed 503, echoing rpc_id.
    class DownAdmission:
        def admit(self, req):
            raise AdmissionUnavailable("down")

        def release(self, lease):
            pass

    down_client = TestClient(
        _mcp_gate_app(lambda a: OK, admission=DownAdmission(), discover_control=DiscoverControl())
    )
    outage = down_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": "out-1", "method": "server/discover"},
        headers={"Mcp-Method": "server/discover"},
    )
    assert outage.status_code == 503 and outage.json()["id"] == "out-1"
    assert outage.json()["error"]["code"] == 10004
    assert outage.json()["error"]["data"]["retryable"] is True

    # Lease is still released in finally: when inner app raises.
    failing_admission = Admission(remaining=5)
    failing_client = TestClient(
        _mcp_gate_app(
            lambda a: OK,
            admission=failing_admission,
            discover_control=DiscoverControl(),
            inner_raises=True,
        ),
        raise_server_exceptions=False,
    )
    assert (
        failing_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "server/discover"},
            headers={"Mcp-Method": "server/discover"},
        ).status_code
        == 500
    )
    assert failing_admission.released == ["lease-1"]


def test_discover_spoofed_header_query_cred_and_chunked_413():
    import asyncio

    mcp_ok = {**OK, "tier": {**OK["tier"], "includes": ["mcp"]}}
    usage = []
    app_inst = _mcp_gate_app(
        lambda a: mcp_ok,
        usage=usage,
        admission=Admission(remaining=10),
        discover_control=DiscoverControl(),
    )
    client = TestClient(app_inst)

    # Query-string credential refusal runs BEFORE server/discover bypass.
    qcred = client.post(
        "/mcp?api_key=oa_live_x",
        json={"jsonrpc": "2.0", "id": 1, "method": "server/discover"},
        headers={"Mcp-Method": "server/discover"},
    )
    assert qcred.status_code == 400 and qcred.json()["error"]["data"]["code"] == "credential_not_accepted"

    # Spoofed Mcp-Method: server/discover with method != server/discover falls through to auth.
    spoof_unauth = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_coverage"}},
        headers={"Mcp-Method": "server/discover"},
    )
    assert (
        spoof_unauth.status_code == 401
        and spoof_unauth.json()["error"]["data"]["code"] == "credential_required"
    )

    # Authenticated spoofed header replays buffered bytes intact to the inner app.
    secret = keys.generate().secret
    payload = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_coverage"}}
    spoof_auth = client.post(
        "/mcp",
        json=payload,
        headers={"Mcp-Method": "server/discover", "Authorization": f"Bearer {secret}"},
    )
    assert spoof_auth.status_code == 200
    assert spoof_auth.json()["result"]["method"] == "tools/call"
    assert spoof_auth.json()["result"]["raw_len"] > 0
    assert len(usage) == 1

    # Invalid JSON with Mcp-Method: server/discover also falls through to auth.
    bad_json = client.post(
        "/mcp",
        content=b"{not-json",
        headers={"Mcp-Method": "server/discover", "Content-Type": "application/json"},
    )
    assert bad_json.status_code == 401

    # Chunked > 32 KiB body with Mcp-Method: server/discover returns JSON-RPC 413 10005.
    sent = []
    pulled = {"n": 0}

    async def chunked_receive():
        pulled["n"] += 1
        return {"type": "http.request", "body": b"a" * (16 * 1024), "more_body": pulled["n"] < 4}

    async def collect(msg):
        sent.append(msg)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
        "headers": [(b"mcp-method", b"server/discover")],
        "query_string": b"",
    }
    asyncio.run(app_inst(scope, chunked_receive, collect))
    assert sent[0]["status"] == 413
    hdrs = {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}
    assert hdrs["content-type"] == "application/json" and hdrs["connection"] == "close"
    body = json.loads(b"".join(m.get("body", b"") for m in sent[1:]))
    assert body["error"]["code"] == 10005 and body["error"]["data"]["code"] == "request_too_large"
    assert body["error"]["data"]["schema_version"] == "1"


def test_jsonrpc_429_messages_and_rpc_id_echoing_across_all_rate_limit_paths():
    # 1. FailedKeys 429 path
    failed = FailedKeys(limit=1)
    mcp_ok = {**OK, "tier": {**OK["tier"], "includes": ["mcp"]}}
    app_fk = _mcp_gate_app(lambda a: WRONG, failed_keys=failed, trusted_proxies=2)
    c_fk = TestClient(app_fk)
    hdrs = {"Authorization": f"Bearer {keys.generate().secret}", "X-Forwarded-For": f"198.51.100.7,{PROXY}"}
    assert (
        c_fk.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=hdrs).status_code == 401
    )
    fk_429 = c_fk.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "ping"}, headers=hdrs)
    assert fk_429.status_code == 429
    fk_err = fk_429.json()["error"]
    assert "Retry after " in fk_err["message"]
    assert "https://open.alvary.ai/docs/errors#rate_limited" in fk_err["message"]
    assert fk_err["data"]["retryable"] is True and fk_err["data"]["schema_version"] == "1"

    # 2. AdmissionStore 429 path
    app_adm = _mcp_gate_app(lambda a: mcp_ok, admission=Admission(remaining=None))
    adm_429 = TestClient(app_adm).post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 9, "method": "ping"},
        headers={"Authorization": f"Bearer {keys.generate().secret}"},
    )
    assert adm_429.status_code == 429
    adm_err = adm_429.json()["error"]
    assert "Retry after 7 seconds." in adm_err["message"]
    assert "https://open.alvary.ai/docs/errors#rate_limited" in adm_err["message"]

    # 3. ByteLedger bytes_per_day 429 path + rpc_id echoing via request.state.jsonrpc_id
    tiny_bytes = {
        **mcp_ok,
        "tier": {**mcp_ok["tier"], "allowance": {"requests_per_minute": 60, "bytes_per_day": 10}},
    }
    app_bytes = _mcp_gate_app(lambda a: tiny_bytes, ledger=Ledger())
    bytes_429 = TestClient(app_bytes).post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": "req-77", "method": "ping"},
        headers={"Authorization": f"Bearer {keys.generate().secret}"},
    )
    assert bytes_429.status_code == 429
    b_body = bytes_429.json()
    assert b_body["id"] == "req-77"  # echoed from request.state.jsonrpc_id
    assert "data a day" in b_body["error"]["message"]
    assert "Retry after " in b_body["error"]["message"]
    assert "https://open.alvary.ai/docs/errors#rate_limited" in b_body["error"]["message"]
    assert b_body["error"]["data"]["retryable"] is True and b_body["error"]["data"]["schema_version"] == "1"

    # Boolean rpc_id is filtered to None; singular retry_after=1 uses "second."
    singular = jsonrpc_problem("rate_limited", "rid-1", retry_after=1, rpc_id=True)
    s_body = json.loads(singular.body)
    assert s_body["id"] is None
    assert "Retry after 1 second." in s_body["error"]["message"]


# ---------- a project's own caps (projects plan, phase 6) ----------
PROJECT = "prj_" + "1" * 26


def capped(caps, allowance=None):
    allowance = allowance or {
        "requests_per_minute": 600,
        "burst": 100,
        "concurrency": 10,
        "bytes_per_day": 1000,
    }
    return {
        **OK,
        "tier": {**OK["tier"], "allowance": allowance},
        "project": {"id": PROJECT, "caps": caps, "restrictions": {}},
    }


def test_a_project_without_caps_is_admitted_on_the_organisations_limits_alone():
    admission = Admission(remaining=5)
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    answer = gate(lambda r: capped({}), admission=admission).get("/api/v1/sources", headers=headers)
    assert answer.status_code == 200 and answer.headers["ratelimit-policy"] == '"organisation";q=100;w=10'
    [asked] = admission.requests
    assert [b["key"] for b in asked["buckets"]] == ["org:00000000000000000000000000"]
    assert [c["key"] for c in asked["concurrency"]][0] == "org:00000000000000000000000000"
    assert {c["key"]: c["limit"] for c in asked["concurrency"]}["key:" + "a" * 32] == 5


def test_a_projects_caps_add_its_own_bucket_and_headers_beside_the_organisations():
    admission = Admission(remaining=3)
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    # A rate above the plan's is the plan's; with no burst of its own, its burst is the smaller of the
    # plan's and its rate.
    answer = gate(lambda r: capped({"requests_per_minute": 30, "concurrency": 4}), admission=admission).get(
        "/api/v1/sources", headers=headers
    )
    assert answer.status_code == 200
    assert answer.headers["ratelimit-policy"] == '"organisation";q=100;w=10, "project";q=30;w=60'
    assert answer.headers["ratelimit"] == '"organisation";r=3;t=1, "project";r=3;t=1'
    [asked] = admission.requests
    assert asked["buckets"][1] == {"key": "prj:" + "1" * 26, "capacity": 30, "refill_per_minute": 30}
    limits = {c["key"]: c["limit"] for c in asked["concurrency"]}
    assert limits["prj:" + "1" * 26] == 4 and limits["key:" + "a" * 32] == 2  # half the smaller
    above = Admission(remaining=1)
    gate(lambda r: capped({"requests_per_minute": 9000, "burst": 5000}), admission=above).get(
        "/api/v1/sources", headers=headers
    )
    assert above.requests[0]["buckets"][1]["capacity"] == 100  # the plan's
    assert above.requests[0]["buckets"][1]["refill_per_minute"] == 600


def test_a_refusal_by_the_projects_own_limit_says_so_and_names_the_project():
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    usage = []
    refused = gate(
        lambda r: capped({"requests_per_minute": 30}),
        usage=usage,
        admission=Admission(blocked=["prj:" + "1" * 26]),
    ).get("/api/v1/sources", headers=headers)
    body = refused.json()
    assert refused.status_code == 429 and body["code"] == "rate_limited"
    assert body["limit"] == "project" and body["project_id"] == PROJECT and "project" in body["detail"]
    assert usage[-1]["refusal"] == "rate_limited"
    both = gate(
        lambda r: capped({"requests_per_minute": 30}),
        admission=Admission(blocked=["org:00000000000000000000000000", "prj:" + "1" * 26]),
    ).get("/api/v1/sources", headers=headers)
    assert (
        "limit" not in both.json()
        and both.json()["detail"] == "Too many requests. Wait for the time in Retry-After."
    )


def test_a_projects_data_a_day_is_a_second_scope_and_its_refusal_names_the_project():
    ledger = Ledger()
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    client = gate(lambda r: capped({"bytes_per_day": 150}), ledger=ledger)
    assert client.get("/api/v1/sources", headers=headers).status_code == 200
    _, scopes, _ = ledger.steps[0]
    assert [(s.key, s.capacity) for s in scopes] == [
        ("org:00000000000000000000000000", 1000),
        ("prj:" + "1" * 26, 150),
    ]
    while (answer := client.get("/api/v1/sources", headers=headers)).status_code == 200:
        pass
    body = answer.json()
    assert answer.status_code == 429 and body["limit"] == "project" and body["project_id"] == PROJECT
    assert "project" in body["detail"] and "data a day" in body["detail"]
    assert ledger.spent["prj:" + "1" * 26] <= 150 and not ledger.open


# ---------- a project's and a key's own restrictions (projects plan, phase 7) ----------
def restricted(project=None, key=None, includes=("rest", "mcp")):
    return {
        **OK,
        "tier": {**OK["tier"], "includes": list(includes)},
        "project": {"id": PROJECT, "caps": {}, "restrictions": project or {}},
        "key": key,
    }


def test_a_key_limited_to_networks_works_only_from_them_and_its_refusals_are_counted():
    usage = []
    parent = FastAPI()
    parent.mount(
        "/api/v1",
        CredentialGate(
            app(),
            config=GateConfig(RESOURCE, "rest", "api", METADATA, trusted_proxies=2),
            check=lambda r: restricted(
                key={"classes": None, "networks": ["203.0.113.0/24", "2001:db8::/32"]}
            ),
            record_usage=usage.append,
            admission=None,
            verifier=None,
            key_pepper=PEPPER,
        ),
    )
    client = TestClient(parent)
    secret = keys.generate().secret

    def asks(address):
        return client.get(
            "/api/v1/sources",
            headers={"Authorization": f"Bearer {secret}", "X-Forwarded-For": f"{address},{PROXY}"},
        )

    assert asks("203.0.113.9").status_code == 200
    assert asks("2001:db8::7").status_code == 200
    refused = asks("198.51.100.7")
    assert refused.status_code == 403 and refused.json()["code"] == "network_not_allowed"
    assert "org_" not in refused.text and usage[-1]["refusal"] == "network_not_allowed"


def test_the_plan_then_the_project_then_the_key_decide_which_kinds_of_request_are_allowed():
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    usage = []

    def code(result):
        return gate(lambda r: result, usage=usage).get("/api/v1/sources", headers=headers).json().get("code")

    assert code(restricted(includes=("mcp",))) == "entitlement_required"
    assert code(restricted(project={"classes": ["mcp"]})) == "project_class_excluded"
    assert usage[-1]["refusal"] == "project_class_excluded"
    assert code(restricted(key={"classes": ["mcp"], "networks": None})) == "key_class_excluded"
    assert (
        code(restricted(project={"classes": ["rest", "mcp"]}, key={"classes": ["rest"], "networks": None}))
        is None
    )
    # A key limited to REST and MCP is refused bulk on a plan that has it (review 2026-12-09).
    with_bulk = ("rest", "mcp", "bulk")
    both = restricted(key={"classes": ["rest", "mcp"], "networks": None}, includes=with_bulk)
    assert class_refusal(both, "bulk")[0] == "key_class_excluded"
    assert class_refusal(both, "rest") is None
    assert class_refusal(restricted(key=None, includes=with_bulk), "bulk") is None


def test_a_restriction_added_during_a_request_stops_it_before_the_first_byte():
    headers = {"Authorization": f"Bearer {keys.generate().secret}"}
    answers = iter([restricted(), restricted(project={"classes": ["mcp"]})])
    refused = gate(lambda r: next(answers)).get("/api/v1/sources", headers=headers)
    assert refused.status_code == 403 and refused.json()["code"] == "project_class_excluded"
    assert "org_" not in refused.text


def test_the_projects_settings_narrow_the_plans_and_reach_its_routes():
    from api.credentials import settings

    plan = {**OK, "tier": {**OK["tier"], "allowance": {"anchor_text_bytes": 8000}}}
    assert settings(plan) == {"withdrawals": None, "anchor_text_bytes": 8000}
    narrowed = {**plan, "project": {"restrictions": {"withdrawals": "not_told", "anchor_text_bytes": 2000}}}
    assert settings(narrowed) == {"withdrawals": "not_told", "anchor_text_bytes": 2000}
    wider = {**plan, "project": {"restrictions": {"anchor_text_bytes": 50000}}}
    assert settings(wider)["anchor_text_bytes"] == 8000  # never widened
    told = {
        **OK,
        "tier": {**OK["tier"], "allowance": {"withdrawals": "not_told"}},
        "project": {"restrictions": {}},
    }
    assert settings(told)["withdrawals"] == "not_told"


def test_successful_but_narrowed_access_cannot_send_prepared_bytes():
    answers = iter([OK, {**OK, "scope": {"all": False}}])
    response = gate(lambda r: next(answers)).get(
        "/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"}
    )
    assert response.status_code == 503
    assert "org_" not in response.text
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_buffered_response_does_not_outlive_valid_credentials():
    from api.structure_guard import StructureGuard

    answers = iter([OK, OK, WRONG])
    client = gate(lambda r: next(answers))
    guarded = TestClient(StructureGuard(StructureGuard(client.app), transport=True))
    response = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"})
    assert response.status_code == 503
    assert "org_" not in response.text and response.headers["cache-control"] == "no-store"
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_revocation_during_final_policy_read_is_refused_and_releases_quota(monkeypatch):
    from api import structure_guard
    from api.structure_guard import StructureGuard

    state = {"revoked": False, "policy_calls": 0}
    usage: list[dict] = []
    ledger_events: list[tuple[str, int | None]] = []

    class RecordingLedger(_StrictLedger):
        def __init__(self):
            super().__init__(ledger_events)

    ok_with_bytes = {
        **OK,
        "tier": {**OK["tier"], "allowance": {**OK["tier"]["allowance"], "bytes_per_day": 100_000}},
    }

    def check(_req):
        return WRONG if state["revoked"] else ok_with_bytes

    real_policy = structure_guard.current_policy

    async def revoking_policy():
        state["policy_calls"] += 1
        result = await real_policy()
        if state["policy_calls"] == 3:
            state["revoked"] = True
        return result

    monkeypatch.setattr(structure_guard, "current_policy", revoking_policy)
    client = gate(check, usage=usage, ledger=RecordingLedger())
    guarded = TestClient(StructureGuard(StructureGuard(client.app), transport=True))
    response = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"})
    assert response.status_code == 503
    assert "org_" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["request_id"] == response.headers["x-request-id"]
    # Emission had begun, so the zero bytes are settled, never released (the real SQL refuses that).
    assert ("settle", 0) in ledger_events and ("release", 0) not in ledger_events
    assert usage and usage[-1].get("refusal") == "temporarily_unavailable" and "bytes" not in usage[-1]


def test_structural_denial_during_slow_final_credential_check_is_refused(monkeypatch):
    import time

    from api import structure_guard
    from api.structure_guard import StructureGuard

    state = {"denied": False, "checks": 0}

    def slow_check(_req):
        state["checks"] += 1
        if state["checks"] == 3:
            time.sleep(0.02)
            state["denied"] = True
        return OK

    async def dynamic_policy():
        return frozenset({("doc", "en", "hash", "ver", "anchor")}) if state["denied"] else frozenset()

    monkeypatch.setattr(structure_guard, "current_policy", dynamic_policy)
    client = gate(slow_check)
    guarded = TestClient(StructureGuard(StructureGuard(client.app), transport=True))
    response = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"})
    assert response.status_code == 503
    assert "org_" not in response.text
    assert response.headers["cache-control"] == "no-store"

    # Uninterrupted legitimate access still succeeds with 200.
    state["denied"] = False
    state["checks"] = 10
    ok_resp = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {keys.generate().secret}"})
    assert ok_resp.status_code == 200
    assert ok_resp.json()["organisation"] == OK["organisation"]


class _StrictLedger:
    """A byte ledger double with the SQL state machine: release only while 'reserved',
    settle only while 'emitting'. A double that accepts both hid AG-S0-01."""

    def __init__(self, events):
        self.events = events
        self.states = {}

    def reserve(self, rid, amount, scopes, lease_seconds):
        self.states[rid] = "reserved"
        self.events.append(("reserve", amount))
        return type("Held", (), {"reserved": True, "reservation_id": rid, "blocked": [], "retry_after": 0})()

    def begin_emission(self, rid):
        assert self.states[rid] == "reserved"
        self.states[rid] = "emitting"
        self.events.append(("begin", None))
        return True

    def release(self, rid):
        if self.states[rid] != "reserved":
            raise LedgerConflict("Only unsent reservations can be released")
        self.states[rid] = "released"
        self.events.append(("release", 0))

    def settle(self, rid, used, note):
        if self.states[rid] != "emitting":
            raise LedgerConflict("Conflicting or late byte settlement")
        self.states[rid] = "settled"
        self.events.append(("settle", used))


class _Names(list):
    """Event names for membership tests, plus the settled byte counts."""

    def __init__(self, events):
        super().__init__()
        self._events = events

    def _sync(self):
        self[:] = [e[0] for e in self._events]

    def __contains__(self, name):
        self._sync()
        return list.__contains__(self, name)

    def count(self, name):
        self._sync()
        return list.count(self, name)

    def clear(self):
        self._events.clear()
        list.clear(self)

    @property
    def settled(self):
        return [e[1] for e in self._events if e[0] == "settle"]


class _FakeAuthority:
    """A structural authority whose visible set and revision change together, as the real one's do."""

    def __init__(self):
        self.held: frozenset = frozenset()
        self.revision = 0
        self.available = True
        self.log: list[tuple[str, int]] = []

    def change(self, held):
        self.held = frozenset(held)
        self.revision += 1

    def snapshot(self):
        self.log.append(("policy", len([e for e in self.log if e[0] == "policy"]) + 1))
        return self.held if self.available else None

    def generation(self):
        self.log.append(("generation", 0))
        return ("db", "authority", self.revision) if self.available else None


def _race_gate(monkeypatch, authority, check):
    from api.structure_guard import StructureGuard
    from rights import structure_holds

    monkeypatch.setattr(structure_holds, "enabled", lambda: True)
    monkeypatch.setattr(structure_holds, "snapshot", authority.snapshot)
    monkeypatch.setattr(structure_holds, "generation", authority.generation)
    usage: list[dict] = []
    events: list[tuple] = []
    ledger_events = _Names(events)
    client = gate(check, usage=usage, ledger=_StrictLedger(events))
    return TestClient(StructureGuard(StructureGuard(client.app), transport=True)), usage, ledger_events


_WITH_BYTES = {
    **OK,
    "tier": {**OK["tier"], "allowance": {**OK["tier"]["allowance"], "bytes_per_day": 100_000}},
}


def test_structural_denial_inside_the_last_credential_check_is_refused(monkeypatch):
    """kiro-835-01: the denial commits during the credential check that runs after the final
    structural policy read. On 835a2f0e this returned HTTP 200 with the organisation body."""
    authority = _FakeAuthority()
    checks = {"n": 0, "order": [], "deny_at": None}

    def check(_req):
        checks["n"] += 1
        checks["order"].append(("check", checks["n"], len(authority.log)))
        if checks["n"] == checks["deny_at"]:
            authority.change({"held-assertion"})
        return _WITH_BYTES

    secret = keys.generate().secret
    guarded, usage, ledger = _race_gate(monkeypatch, authority, check)

    # Positive control, which also locates the actual last credential check.
    ok = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert ok.status_code == 200 and ok.json()["organisation"] == OK["organisation"]
    last = checks["n"]
    final_policy_read = max(i for i, e in enumerate(authority.log) if e[0] == "policy")
    assert checks["order"][-1][2] > final_policy_read, "barrier must follow the final policy read"
    assert ledger.count("settle") == 1

    authority.log.clear()
    checks.update(n=0, order=[], deny_at=last)
    ledger.clear()
    refused = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert checks["n"] >= last  # the barrier really fired at the last check
    assert refused.status_code == 503
    assert "org_" not in refused.text
    assert refused.headers["cache-control"] == "no-store"
    assert "etag" not in refused.headers and "set-cookie" not in refused.headers
    assert refused.json()["request_id"] == refused.headers["x-request-id"]
    assert ledger.settled == [0] and "release" not in ledger
    assert usage[-1].get("refusal") == "temporarily_unavailable" and "bytes" not in usage[-1]


def test_revocation_inside_the_final_policy_read_is_refused(monkeypatch):
    authority = _FakeAuthority()
    state = {"revoked": False, "revoke_at": None}

    def check(_req):
        return WRONG if state["revoked"] else _WITH_BYTES

    real_snapshot = authority.snapshot

    def snapshot():
        held = real_snapshot()
        if len([e for e in authority.log if e[0] == "policy"]) == state["revoke_at"]:
            state["revoked"] = True
        return held

    authority.snapshot = snapshot
    guarded, usage, ledger = _race_gate(monkeypatch, authority, check)
    secret = keys.generate().secret
    assert guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
    final_read = len([e for e in authority.log if e[0] == "policy"])

    authority.log.clear()
    ledger.clear()
    state.update(revoked=False, revoke_at=final_read)
    refused = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert state["revoked"]
    assert refused.status_code == 503 and "org_" not in refused.text
    assert refused.headers["cache-control"] == "no-store"
    assert ledger.settled == [0] and "release" not in ledger


def test_deny_then_reinstate_during_the_last_check_is_rechecked_not_trusted(monkeypatch):
    """Equal visible sets do not prove nothing happened. The revision moved, so the guard
    starts its proof again. The final state still permits the response."""
    authority = _FakeAuthority()
    checks = {"n": 0, "flip_at": None}

    def check(_req):
        checks["n"] += 1
        if checks["n"] == checks["flip_at"]:
            authority.change({"held-assertion"})
            authority.change(set())
        return OK

    guarded, _, _ = _race_gate(monkeypatch, authority, check)
    secret = keys.generate().secret
    assert guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
    plain = checks["n"]
    checks.update(n=0, flip_at=plain)
    again = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert checks["n"] > plain  # the moved revision forced a second proof
    assert again.status_code == 200 and again.json()["organisation"] == OK["organisation"]


def test_unavailable_authority_at_the_revision_fence_is_refused(monkeypatch):
    authority = _FakeAuthority()
    checks = {"n": 0, "drop_at": None}

    def check(_req):
        checks["n"] += 1
        if checks["n"] == checks["drop_at"]:
            authority.available = False
        return OK

    guarded, _, _ = _race_gate(monkeypatch, authority, check)
    secret = keys.generate().secret
    assert guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"}).status_code == 200
    checks.update(drop_at=checks["n"], n=0)
    refused = guarded.get("/api/v1/sources", headers={"Authorization": f"Bearer {secret}"})
    assert refused.status_code == 503 and "org_" not in refused.text


def test_final_policy_read_respects_remaining_deadline(monkeypatch):
    import asyncio
    import time

    from api import structure_guard
    from api.structure_guard import StructureGuard

    calls = {"n": 0}

    async def slow_after_policy():
        calls["n"] += 1
        if calls["n"] >= 2:
            await asyncio.sleep(0.12)
        return frozenset()

    monkeypatch.setattr(structure_guard, "current_policy", slow_after_policy)

    async def endpoint(scope, receive, send):
        scope["state"]["tool_deadline"] = time.monotonic() + 0.02
        scope["state"]["jsonrpc_id"] = 0
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-security-policy", b"default-src 'self'"),
                    (b"set-cookie", b"sid=secret"),
                    (b"etag", b'"stale"'),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b'{"result":{"ok":true}}'})

    t0 = time.monotonic()
    response = TestClient(StructureGuard(StructureGuard(endpoint), transport=True)).get("/")
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert response.status_code == 503
    assert elapsed_ms < 80, f"final policy read outran 20ms deadline: {elapsed_ms:.1f}ms"
    payload = response.json()
    assert payload["id"] == 0 and "result" not in payload
    assert payload["error"]["data"]["code"] == "temporarily_unavailable"
    assert response.headers["content-security-policy"] == "default-src 'self'"
    assert "set-cookie" not in response.headers and "etag" not in response.headers
    assert response.headers["cache-control"] == "no-store"


def test_mcp_slow_admission_enforces_deadline_and_releases_late_lease():
    import time

    released: list[str] = []
    tool_ran = {"called": False}

    class SlowAdmission:
        def admit(self, req):
            time.sleep(0.08)
            return {"admitted": True, "lease_id": "late-lease-1", "buckets": {}}

        def release(self, lease_id):
            released.append(lease_id)

    async def inner_mcp(scope, receive, send):
        tool_ran["called"] = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b'{"jsonrpc":"2.0","id":0,"result":{}}'})

    ok_mcp = {**OK, "tier": {**OK["tier"], "includes": ["rest", "mcp"]}}
    app = CredentialGate(
        inner_mcp,
        config=GateConfig("https://api.example/mcp", "mcp", "mcp", "https://api.example/meta", jsonrpc=True),
        check=lambda _: ok_mcp,
        record_usage=lambda _: None,
        admission=SlowAdmission(),
        verifier=None,
        key_pepper=PEPPER,
    )

    async def tight_deadline_wrapper(scope, receive, send):
        scope.setdefault("state", {})["tool_deadline"] = time.monotonic() + 0.02
        scope["state"]["jsonrpc_id"] = 0
        await app(scope, receive, send)

    t0 = time.monotonic()
    resp = TestClient(tight_deadline_wrapper).post(
        "/mcp",
        headers={"Authorization": f"Bearer {keys.generate().secret}"},
        json={"jsonrpc": "2.0", "id": 0, "method": "tools/call", "params": {"name": "get_coverage"}},
    )
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert resp.status_code == 503
    assert elapsed_ms < 70, f"admission timeout exceeded remaining deadline: {elapsed_ms:.1f}ms"
    assert resp.json()["id"] == 0 and "result" not in resp.json()
    assert not tool_ran["called"]
    time.sleep(0.1)
    assert "late-lease-1" in released
