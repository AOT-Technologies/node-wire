# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Guards against other sites open in the same browser.

Same-origin guard, for mutating ``/playground/api/`` requests:

The playground runs builds, circuits and connector actions on the local server, so another site
open in the same browser must not be able to trigger them. Mutating requests must carry
``Sec-Fetch-Site: same-origin`` (or none, from non-browser clients) and, when an ``Origin`` is
sent, it must match the request's own host.

Host guard, for every request to a local playground's server: a site can point its own name at
127.0.0.1 (DNS rebinding), which makes it same-origin. Its requests still carry that name in
``Host``, so only ``localhost``, IP addresses (never a rebound name) and the names in
``NW_PLAYGROUND_ALLOWED_HOSTS`` are served.
"""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

from playground.api.errors import PLAYGROUND_ORIGIN_REJECTED, body

_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
PREFIX = "/playground/api/"
ALLOWED_HOSTS_ENV = "NW_PLAYGROUND_ALLOWED_HOSTS"


def host_allowed(host: str) -> bool:
    try:
        name = (urlsplit(f"//{host}").hostname or "").lower()
    except ValueError:
        return False
    extra = os.environ.get(ALLOWED_HOSTS_ENV, "").lower().split(",")
    if name and name in ("localhost", *(h.strip() for h in extra)):
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class LocalHostMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            hosts = [v.decode("latin-1") for k, v in scope["headers"] if k.lower() == b"host"]
            if len(hosts) != 1 or not host_allowed(hosts[0]):
                from starlette.responses import JSONResponse

                response = JSONResponse(
                    status_code=403,
                    content=body(
                        PLAYGROUND_ORIGIN_REJECTED,
                        "AUTH",
                        "Unknown host name: open the playground at localhost or 127.0.0.1, or add "
                        f"the name to {ALLOWED_HOSTS_ENV}.",
                    ),
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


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
