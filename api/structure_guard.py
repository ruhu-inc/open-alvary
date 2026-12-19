"""Check the local structural denial snapshot at the HTTP response boundary."""

import os

from starlette.responses import JSONResponse

from rights import structure_holds


class StructureGuard:
    def __init__(self, app, *, transport=False):
        self.app = app
        self.transport = transport

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or structure_holds.SETTING not in os.environ:
            return await self.app(scope, receive, send)
        # The composite service can buffer a complete sub-app response before
        # sending it. Carry the first check to that boundary. Console writes
        # and other routes outside a guarded mount never set this state.
        state = scope.setdefault("state", {})
        key = "structure_policy_before"
        if not self.transport:
            state.setdefault(key, structure_holds.snapshot())
        refused = False

        async def checked(message):
            nonlocal refused
            if refused:
                return
            if (
                message["type"] == "http.response.start"
                and key in state
                and state[key] != structure_holds.snapshot()
            ):
                refused = True
                return await JSONResponse(
                    {"code": "temporarily_unavailable", "detail": "Publication changed. Retry the request."},
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
            await send(message)

        return await self.app(scope, receive, checked)
