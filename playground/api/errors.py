# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground API errors in the REST error shape.

Bodies match REST and ``/v1``: ``success:false, error_code, error_category, message, trace_id,
details``. Status follows the runtime's ``http_status(category)`` for runtime codes; the
playground-only codes below carry their own status and are not added to the runtime catalogue.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

PLAYGROUND_VERSION_CONFLICT = "PLAYGROUND_VERSION_CONFLICT"
PLAYGROUND_BUSY = "PLAYGROUND_BUSY"
PLAYGROUND_NOT_FOUND = "PLAYGROUND_NOT_FOUND"
PLAYGROUND_ORIGIN_REJECTED = "PLAYGROUND_ORIGIN_REJECTED"
PLAYGROUND_CLAUDE_UNAVAILABLE = "PLAYGROUND_CLAUDE_UNAVAILABLE"

_PLAYGROUND_STATUS = {
    PLAYGROUND_VERSION_CONFLICT: (409, "BUSINESS"),
    PLAYGROUND_BUSY: (409, "BUSINESS"),
    PLAYGROUND_NOT_FOUND: (404, "BUSINESS"),
    PLAYGROUND_ORIGIN_REJECTED: (403, "AUTH"),
    PLAYGROUND_CLAUDE_UNAVAILABLE: (503, "FATAL"),
}


class PlaygroundError(Exception):
    """Raised by playground routes; rendered by :func:`handle_playground_error`."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        category: str | None = None,
        status: int | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        default_status, default_category = _PLAYGROUND_STATUS.get(code, (None, None))
        self.code = code
        self.message = message
        self.category = category or default_category or "BUSINESS"
        if status is None:
            status = default_status or _status_for(self.category)
        self.status = status
        self.details = details


def _status_for(category: str) -> int:
    from node_wire_runtime.errors import http_status
    from node_wire_runtime.models import ErrorCategory

    try:
        return http_status(ErrorCategory(category))
    except ValueError:
        return 500


def not_found(what: str) -> PlaygroundError:
    return PlaygroundError(PLAYGROUND_NOT_FOUND, f"{what} not found")


def validation(message: str, details: Any = None) -> PlaygroundError:
    return PlaygroundError("VALIDATION_ERROR", message, category="BUSINESS", details=details)


def body(code: str, category: str, message: str, details: Any = None) -> dict[str, Any]:
    return {
        "success": False,
        "error_code": code,
        "error_category": category,
        "message": message,
        "trace_id": uuid.uuid4().hex,
        "details": details,
    }


async def handle_playground_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PlaygroundError)
    return JSONResponse(
        status_code=exc.status, content=body(exc.code, exc.category, exc.message, exc.details)
    )
