"""Check disclosure again at the last response boundary, including buffered mounts."""

import asyncio
from time import monotonic
from uuid import uuid4

from api.credentials import jsonrpc_problem, problem
from rights import structure_holds
from rights.lineage import restrictions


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
            state[key] = await current_policy()
            state["lineage_before"] = restrictions()
        refused = False

        async def eligible():
            deadline = state.get("tool_deadline")
            check = state.get("final_access_check") if self.transport else None
            if check:
                try:
                    remaining = deadline - monotonic() if deadline else None
                    if not await asyncio.wait_for(check(), timeout=remaining):
                        return False
                except Exception:
                    return False
            return (
                state[key] == await current_policy()
                and state["lineage_before"] == restrictions()
                and (deadline is None or monotonic() < deadline)
            )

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
                response = unavailable(state)
                # Keep the service's outer security headers without copying
                # any stale entity metadata, cookies or cache validators.
                for name, value in message.get("headers", ()):
                    if name.lower() in (
                        b"content-security-policy",
                        b"referrer-policy",
                        b"x-content-type-options",
                        b"x-frame-options",
                        b"strict-transport-security",
                    ):
                        response.raw_headers.append((name, value))
                return await response(scope, receive, send)
            await send(message)

        if self.transport:
            return await self.app(scope, receive, checked)
        with structure_holds.projection(state[key]):
            return await self.app(scope, receive, checked)
