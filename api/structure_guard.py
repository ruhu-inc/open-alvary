"""Check disclosure again at the last response boundary, including buffered mounts."""

import asyncio
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from api.credentials import jsonrpc_problem, problem
from rights import structure_holds
from rights.lineage import restrictions

CURRENT_DEADLINE: ContextVar[float | None] = ContextVar("structure_guard_deadline", default=None)

_PRESERVED_HEADERS = (
    b"content-security-policy",
    b"permissions-policy",
    b"referrer-policy",
    b"x-content-type-options",
    b"x-frame-options",
    b"strict-transport-security",
)


def current_deadline() -> float | None:
    return CURRENT_DEADLINE.get()


def unavailable(state):
    request_id = state.setdefault("request_id", uuid4().hex)
    if "jsonrpc_id" in state:
        return jsonrpc_problem("temporarily_unavailable", request_id, rpc_id=state["jsonrpc_id"])
    return problem("temporarily_unavailable", request_id)


async def current_policy():
    if not structure_holds.enabled():
        return structure_holds.snapshot()
    # A remote primary or a slow filesystem must not stall unrelated requests.
    return await asyncio.to_thread(structure_holds.snapshot)


async def _bounded(coro, deadline: float | None):
    if deadline is None:
        return await coro
    remaining = deadline - monotonic()
    if remaining <= 0:
        coro.close()
        raise TimeoutError("The request deadline was reached.")
    return await asyncio.wait_for(coro, timeout=remaining)


class StructureGuard:
    def __init__(self, app, *, transport=False):
        self.app = app
        self.transport = transport

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})
        state.setdefault("request_started", monotonic())
        key = "structure_policy_before"
        if not self.transport:
            try:
                state[key] = await _bounded(current_policy(), state.get("tool_deadline"))
            except Exception:
                state["refusal"] = "temporarily_unavailable"
                state["transport_refused"] = True
                return await unavailable(state)(scope, receive, send)
            state["lineage_before"] = restrictions()
        refused = False

        async def eligible():
            deadline = state.get("tool_deadline")
            if deadline is not None and monotonic() >= deadline:
                return False
            if state["lineage_before"] != restrictions():
                return False
            check = state.get("final_access_check") if self.transport else None
            try:
                if check is None:
                    policy_now = await _bounded(current_policy(), deadline)
                    return (
                        state[key] == policy_now
                        and state["lineage_before"] == restrictions()
                        and (deadline is None or monotonic() < deadline)
                    )
                # Coherent final disclosure decision across two independent authorities
                # (credentials/scope and structural holds/lineage) without holding a DB lock
                # across network I/O:
                # 1. Check both concurrently under the remaining deadline; fail closed immediately
                #    if either changed or timed out.
                # 2. Run a post-barrier confirmation (policy then access) so neither a revocation
                #    that landed during a slow policy read nor a structural denial that landed
                #    during a slow credential check can slip past the last controllable boundary.
                access_1, policy_1 = await _bounded(
                    asyncio.gather(check(), current_policy()),
                    deadline,
                )
                if not access_1 or state[key] != policy_1 or state["lineage_before"] != restrictions():
                    return False
                policy_2 = await _bounded(current_policy(), deadline)
                if state[key] != policy_2 or state["lineage_before"] != restrictions():
                    return False
                access_2 = await _bounded(check(), deadline)
                if not access_2 or state["lineage_before"] != restrictions():
                    return False
                return deadline is None or monotonic() < deadline
            except Exception:
                return False

        async def checked(message):
            nonlocal refused
            if refused:
                return
            if (
                message["type"] == "http.response.start"
                and key in state
                and message["status"] < 400
                and not await eligible()
            ):
                refused = True
                state["refusal"] = "temporarily_unavailable"
                state["transport_refused"] = True
                response = unavailable(state)
                # Keep the service's outer security headers without copying
                # any stale entity metadata, cookies or cache validators.
                for name, value in message.get("headers", ()):
                    if name.lower() in _PRESERVED_HEADERS:
                        response.raw_headers.append((name, value))
                return await response(scope, receive, send)
            await send(message)

        if self.transport:
            return await self.app(scope, receive, checked)
        with structure_holds.projection(state[key]):
            return await self.app(scope, receive, checked)
