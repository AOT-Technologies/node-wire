# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The playground's FastAPI mount: ``/playground/`` UI, ``/playground/assets/*``, ``/playground/api/*``.

One call from ``bindings.rest_api.app``: :func:`mount`. Runs inside the node-wire API-mode process
and shares its ``ConnectorFactory``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI

from playground.api.errors import PlaygroundError, handle_playground_error

logger = logging.getLogger("playground")

PLAYGROUND_DIR = Path(__file__).resolve().parent.parent
DIST_DIR = PLAYGROUND_DIR / "dist"
API_PREFIX = "/playground/api"

_current: Any = None


def current() -> Any:
    """The mounted :class:`playground.api.state.Playground` (tests and hot-load hooks)."""
    return _current


def mount(
    app: FastAPI, *, factory_getter: Callable[[], Any], exposure_getter: Callable[[], Any]
) -> Any:
    global _current
    from playground import crypto, mode
    from playground.api.data import data_dir

    if mode.is_deployed():
        # Fail at start, not at the first saved key: no master key, no deployed playground.
        key = crypto.master_key()
        store = crypto.configure_runtime_store(data_dir())
        logger.info(
            "playground: deployed mode, master key %s loaded from %s; tenant secrets in %s",
            key.fingerprint,
            key.source,
            store,
        )
    from playground.api import (
        routes_builds,
        routes_chat,
        routes_circuits,
        routes_connectors,
        routes_models,
    )
    from playground.api.builds import BuildService
    from playground.api.chat import ChatService
    from playground.api.guard import LocalHostMiddleware, SameOriginMiddleware
    from playground.api.state import Playground
    from playground.api.static import PlaygroundStatic

    pg = Playground(factory_getter, exposure_getter)
    pg.chat = ChatService(pg)
    pg.builds = BuildService(pg)
    _current = pg
    app.state.playground = pg

    api = APIRouter(prefix=API_PREFIX, tags=["playground"], include_in_schema=True)
    api.include_router(routes_connectors.build_router(pg))
    api.include_router(routes_circuits.build_router(pg))
    api.include_router(routes_models.build_router(pg))
    api.include_router(routes_chat.build_router(pg))
    api.include_router(routes_builds.build_router(pg))
    app.include_router(api)
    app.add_exception_handler(PlaygroundError, handle_playground_error)
    app.add_middleware(SameOriginMiddleware)
    app.router.on_startup.append(pg.startup)
    app.router.on_shutdown.append(pg.shutdown)
    # After pg.startup (it opens the database the auth tables live in); its middleware is added
    # last, so it is the outermost: nothing below runs for a request without a session.
    from playground import auth

    if mode.is_deployed():

        async def key_status() -> dict[str, Any]:
            row = await pg.db.one(
                "SELECT COUNT(*) AS n FROM local_models WHERE api_key_enc IS NOT NULL"
            )
            return {**crypto.status(), "provider_keys": int(row["n"]) if row else 0}

        auth.install(app, pg.db, prefix=API_PREFIX, mode_getter=mode.mode, status_getter=key_status)
    else:
        # The whole server, not just the playground: /v1 and the connector routes run without
        # auth here. Deployed mode doesn't need it: the session cookie is tied to its own host.
        app.add_middleware(LocalHostMiddleware)
        auth.install_me(app, prefix=API_PREFIX, mode_getter=mode.mode)
    app.mount("/playground", PlaygroundStatic(DIST_DIR), name="playground")
    return pg
