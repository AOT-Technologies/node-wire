# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Sign-in for the deployed playground: users with roles, server-side sessions, an Admin API.

A package of its own: it is given the database and the app, and imports nothing from
``playground.api``. :func:`install` puts the gate in front of the whole server (deployed mode
only); :func:`install_me` adds just ``GET /playground/api/auth/me`` (local mode, so the UI can tell
it needs no sign-in).

* :mod:`.passwords`: scrypt hashing and the password policy
* :mod:`.permissions`: roles -> permissions (routes check permissions)
* :mod:`.store`: users, sessions, throttling, audit log (own migrations)
* :mod:`.bootstrap`: the first admin from a mounted secret file
* :mod:`.middleware`: the gate, same-origin check and security headers
* :mod:`.routes`: ``/auth/*`` and ``/admin/*``
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from fastapi import APIRouter, FastAPI

from playground.auth.store import AuthError, AuthStore, Principal

__all__ = ["AuthError", "AuthStore", "Principal", "install", "install_me"]


def install(
    app: FastAPI,
    db: Any,
    *,
    prefix: str,
    mode_getter: Callable[[], str],
    status_getter: Callable[[], Awaitable[dict[str, Any]]],
) -> AuthStore:
    """Gate the whole app behind sign-in. Call before the app starts; returns the store."""
    from playground.auth import bootstrap, routes
    from playground.auth.middleware import AuthMiddleware

    store = AuthStore(db)
    router = APIRouter(prefix=prefix, tags=["playground-auth"])
    router.include_router(
        routes.build_router(store, mode_getter=mode_getter, status_getter=status_getter)
    )
    app.include_router(router)
    app.add_exception_handler(AuthError, routes.handle_auth_error)
    app.add_middleware(AuthMiddleware, store=store)

    async def startup() -> None:
        await store.migrate()
        await bootstrap.ensure_admin(store)

    app.router.on_startup.append(startup)
    app.state.playground_auth = store
    return store


def install_me(app: FastAPI, *, prefix: str, mode_getter: Callable[[], str]) -> None:
    """Local mode: ``/auth/me`` says no sign-in is needed; nothing else is gated."""
    from playground.auth.routes import me_view

    router = APIRouter(prefix=prefix, tags=["playground-auth"])

    @router.get("/auth/me")
    async def me() -> dict[str, Any]:
        return me_view(None, mode=mode_getter())

    app.include_router(router)
