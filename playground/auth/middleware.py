# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The deployed playground's gate, in front of the whole server.

Every route needs a signed-in session: ``/playground/api/*``, node-wire's own ``/v1`` and
``/connectors`` (the UI saves tenant secrets there), the MCP endpoints and the API docs. Open
without one: ``/health`` and ``/ready``, the app shell and its assets (no data in them), the login
call and ``/playground/api/auth/me``. After the password, a session is half-open until the second
factor: it can only send the code (or set two-factor up, the first time) and sign out. A user
who must change their password can only do that, read ``me`` and sign out. Writes to shared
settings (tenants, configs and secrets, model providers) also need the permission
:func:`playground.auth.permissions.required_for` names. Cookie-authenticated writes must come
from the same origin. Every
response gets security headers; playground pages also get a strict CSP.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from playground.auth import permissions
from playground.auth.store import ENROLL, FULL, MFA, AuthStore, Principal

logger = logging.getLogger("playground.auth")

COOKIE_NAME = "__Host-nw_session"
STATE_KEY = "principal"

API_PREFIX = "/playground/api/"
AUTH_PREFIX = "/playground/api/auth/"
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_OPEN_EXACT = {
    ("GET", "/health"),
    ("GET", "/ready"),
    ("POST", "/playground/api/auth/login"),
    ("GET", "/playground/api/auth/me"),
}
# A half-open session (password ok) can only finish signing in, or sign out.
_STAGE_ALLOWED = {
    MFA: {
        ("GET", "/playground/api/auth/me"),
        ("POST", "/playground/api/auth/totp/verify"),
        ("POST", "/playground/api/auth/logout"),
    },
    ENROLL: {
        ("GET", "/playground/api/auth/me"),
        ("POST", "/playground/api/auth/totp/setup"),
        ("POST", "/playground/api/auth/totp/enable"),
        ("POST", "/playground/api/auth/logout"),
    },
}
_STAGE_REFUSAL = {
    MFA: ("AUTH_SECOND_FACTOR_REQUIRED", "Enter the code from your authenticator app."),
    ENROLL: ("AUTH_TWO_FACTOR_SETUP_REQUIRED", "Set up two-factor sign-in first."),
}
_PASSWORD_CHANGE_ALLOWED = {
    ("GET", "/playground/api/auth/me"),
    ("POST", "/playground/api/auth/password"),
    ("POST", "/playground/api/auth/logout"),
}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


def is_open(method: str, path: str) -> bool:
    m = "GET" if method == "HEAD" else method
    p = path.rstrip("/") or "/"
    if (m, p) in _OPEN_EXACT:
        return True
    if m == "GET" and (p == "/playground" or p.startswith("/playground/")):
        return not path.startswith(API_PREFIX)
    return False


_warned_untrusted_proxy = False


def _warn_untrusted_proxy() -> None:
    """Once: requests come through a proxy nobody told us to trust, so every client looks like
    the proxy and shares one sign-in throttle (30 bad sign-ins from anyone lock out everyone)."""
    global _warned_untrusted_proxy
    _warned_untrusted_proxy = True
    logger.warning(
        "Requests carry X-Forwarded-For but NW_REST_TRUSTED_PROXY_HOPS is 0: every client is "
        "seen as the proxy's address, so one client's failed sign-ins lock out everyone. Set "
        "NW_REST_TRUSTED_PROXY_HOPS to the number of proxies in front of the playground."
    )


def client_ip(scope: Scope) -> str:
    """The client address, trusting ``NW_REST_TRUSTED_PROXY_HOPS`` proxies' X-Forwarded-For."""
    client = scope.get("client")
    direct = client[0] if client else "unknown"
    try:
        hops = max(0, int(os.environ.get("NW_REST_TRUSTED_PROXY_HOPS", "0")))
    except ValueError:
        hops = 0
    if not hops:
        headers = scope.get("headers", [])
        if not _warned_untrusted_proxy and any(n == b"x-forwarded-for" for n, _ in headers):
            _warn_untrusted_proxy()
        return direct
    for name, value in scope.get("headers", []):
        if name == b"x-forwarded-for":
            chain = [p.strip() for p in value.decode("latin-1").split(",") if p.strip()]
            if len(chain) >= hops:
                return chain[-hops]
    return direct


def headers_of(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


def session_token(headers: dict[str, str]) -> str:
    raw = headers.get("cookie", "")
    if not raw:
        return ""
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:  # http.cookies.CookieError on a malformed header
        return ""
    morsel = jar.get(COOKIE_NAME)
    return morsel.value if morsel else ""


def same_origin(method: str, headers: dict[str, str]) -> bool:
    """A browser write from another site is refused (SameSite=Strict is the first line)."""
    if method.upper() in _SAFE:
        return True
    site = headers.get("sec-fetch-site", "").lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = headers.get("origin", "")
    if origin == "null":
        return False
    if origin:
        host = headers.get("x-forwarded-host") or headers.get("host", "")
        return urlsplit(origin).netloc.lower() == host.split(",")[0].strip().lower()
    return True


def is_https(scope: Scope, headers: dict[str, str]) -> bool:
    proto = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return scope.get("scheme") == "https" or proto == "https"


async def _reject(send: Send, status: int, code: str, message: str) -> None:
    payload = {
        "success": False,
        "error_code": code,
        "error_category": "AUTH",
        "message": message,
        "trace_id": uuid.uuid4().hex,
        "details": None,
    }
    data = json.dumps(payload).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(data)).encode()),
        (b"cache-control", b"no-store"),
    ]
    if status == 401:
        headers.append((b"www-authenticate", b'Cookie realm="node-wire-playground"'))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


class AuthMiddleware:
    def __init__(self, app: ASGIApp, store: AuthStore) -> None:
        self.app = app
        self.store = store

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = headers_of(scope)
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper() if scope["type"] == "http" else "GET"

        token = session_token(headers)
        principal: Principal | None = await self.store.principal_for(token) if token else None
        scope.setdefault("state", {})[STATE_KEY] = principal

        if scope["type"] == "websocket":
            if principal is None or principal.stage != FULL or principal.must_change_password:
                await send({"type": "websocket.close", "code": 4401})
                return
            await self.app(scope, receive, send)
            return

        send = self._with_headers(send, path, is_https(scope, headers))
        if not is_open(method, path):
            if method == "OPTIONS":
                await self.app(scope, receive, send)
                return
            if principal is None:
                await _reject(send, 401, "AUTH_REQUIRED", "Sign in to use the playground.")
                return
            if principal.stage != FULL and (method, path) not in _STAGE_ALLOWED.get(
                principal.stage, set()
            ):
                code, text = _STAGE_REFUSAL.get(
                    principal.stage, ("AUTH_REQUIRED", "Sign in again.")
                )
                await _reject(send, 403, code, text)
                return
            # Order for a new user: password, two-factor setup, then their own password.
            if (
                principal.stage == FULL
                and principal.must_change_password
                and (method, path) not in _PASSWORD_CHANGE_ALLOWED
            ):
                await _reject(
                    send, 403, "AUTH_PASSWORD_CHANGE_REQUIRED", "Change your password first."
                )
                return
            needed = permissions.required_for(method, path)
            if needed and not principal.can(needed):
                await _reject(
                    send, 403, "AUTH_FORBIDDEN", "Only an admin can change the server's settings."
                )
                return
        if not same_origin(method, headers):
            await _reject(
                send,
                403,
                "PLAYGROUND_ORIGIN_REJECTED",
                "Cross-site request refused: writes must come from the playground page.",
            )
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _with_headers(send: Send, path: str, https: bool) -> Send:
        page = path == "/playground" or (
            path.startswith("/playground/") and not path.startswith(API_PREFIX)
        )

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                extra: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"same-origin"),
                ]
                if page:
                    extra.append((b"content-security-policy", CSP.encode()))
                if path.startswith(API_PREFIX):
                    have = {k.lower() for k, _ in message.get("headers", [])}
                    if b"cache-control" not in have:
                        extra.append((b"cache-control", b"no-store"))
                if https:
                    extra.append((b"strict-transport-security", b"max-age=31536000"))
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        return wrapped


def principal_of(scope_or_request: Any) -> Principal | None:
    state = getattr(scope_or_request, "state", None)
    if state is not None:
        return getattr(state, STATE_KEY, None)
    return scope_or_request.get("state", {}).get(STATE_KEY)
