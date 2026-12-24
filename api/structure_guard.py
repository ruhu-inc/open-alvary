"""Check disclosure again at the last response boundary, including buffered mounts."""

import asyncio
from contextlib import contextmanager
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


async def current_generation():
    """The structural authority's revision plus lineage restrictions, read without blocking."""
    if not structure_holds.enabled():
        return structure_holds.generation(), restrictions()
    return await asyncio.to_thread(structure_holds.generation), restrictions()


@contextmanager
def _carried(deadline: float | None):
    """The request's deadline, for every read started inside: a thread started for a read copies it, so
    the read's own statement in the database ends at the deadline too (AG-M7S7F-01)."""
    if deadline is None:
        yield
        return
    token = CURRENT_DEADLINE.set(deadline)
    try:
        yield
    finally:
        CURRENT_DEADLINE.reset(token)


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
                with _carried(state.get("tool_deadline")):
                    state[key] = await _bounded(current_policy(), state.get("tool_deadline"))
            except Exception:
                state["refusal"] = "temporarily_unavailable"
                state["transport_refused"] = True
                return await unavailable(state)(scope, receive, send)
            state["lineage_before"] = restrictions()
        refused = False

        async def eligible():
            with _carried(state.get("tool_deadline")):
                return await decided()

        async def decided():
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
                # One coherent decision over two independent authorities, without holding a
                # database lock over network I/O. Another alternating read would only move the
                # window, so the structural side is proved by revision instead:
                # 1. Read the structural revision g0.
                # 2. Check credentials and structural policy together.
                # 3. Read structural policy again (the final policy read).
                # 4. Check credentials again (the last credential check). A revocation
                #    committed during step 2 or 3 is seen here.
                # 5. Read the structural revision g1. Any hold, request or reinstatement since
                #    g0, including one inside step 4 or a deny-then-reinstate that leaves the
                #    same visible set, changes it.
                # Equal revisions prove the structural state held from g0 to g1, which contains
                # the step-4 read, so both authorities allowed this response at that instant.
                # Retry once within the deadline, then withhold. Left open: a credential change
                # after the step-4 read and a structural change after the step-5 read.
                for _attempt in range(2):
                    g0 = await _bounded(current_generation(), deadline)
                    if g0[0] is None or g0[1] != state["lineage_before"]:
                        return False
                    access_1, policy_1 = await _bounded(
                        asyncio.gather(check(), current_policy()),
                        deadline,
                    )
                    if not access_1 or state[key] != policy_1:
                        return False
                    if state[key] != await _bounded(current_policy(), deadline):
                        return False
                    if not await _bounded(check(), deadline):
                        return False
                    g1 = await _bounded(current_generation(), deadline)
                    if g1 == g0:
                        return deadline is None or monotonic() < deadline
                    if g1[0] is None or g1[1] != state["lineage_before"]:
                        return False
                return False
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
