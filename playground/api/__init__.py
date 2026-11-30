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
    from playground.api import (
        routes_builds,
        routes_chat,
        routes_circuits,
        routes_connectors,
        routes_models,
    )
    from playground.api.builds import BuildService
    from playground.api.chat import ChatService
    from playground.api.guard import SameOriginMiddleware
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
    app.mount("/playground", PlaygroundStatic(DIST_DIR), name="playground")
    return pg
