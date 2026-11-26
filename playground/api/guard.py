# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Same-origin guard for mutating ``/playground/api/`` requests.

The playground runs builds, circuits and connector actions on the local server, so another site
open in the same browser must not be able to trigger them. Mutating requests must carry
``Sec-Fetch-Site: same-origin`` (or none, from non-browser clients) and, when an ``Origin`` is
sent, it must match the request's own host.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

from playground.api.errors import PLAYGROUND_ORIGIN_REJECTED, body

_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
PREFIX = "/playground/api/"


def origin_allowed(method: str, headers: dict[str, str], host: str) -> bool:
    if method.upper() in _SAFE:
        return True
    site = headers.get("sec-fetch-site", "").lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = headers.get("origin", "")
    if origin and origin != "null":
        return urlsplit(origin).netloc.lower() == host.lower()
    if origin == "null":
        return False
    return True


class SameOriginMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith(PREFIX):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("x-forwarded-host") or headers.get("host", "")
        if origin_allowed(scope["method"], headers, host):
            await self.app(scope, receive, send)
            return
        from starlette.responses import JSONResponse

        response = JSONResponse(
            status_code=403,
            content=body(
                PLAYGROUND_ORIGIN_REJECTED,
                "AUTH",
                "Cross-site request refused: playground writes must come from the playground page.",
            ),
        )
        await response(scope, receive, send)
