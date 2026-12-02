# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Serving the built frontend: immutable hashed assets, ``no-cache`` index, pre-compressed
``.br``/``.gz`` variants when the client accepts them, and an index fallback for in-app links."""

from __future__ import annotations

import os
from pathlib import Path

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

IMMUTABLE = "public, max-age=31536000, immutable"
_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".json": "application/json",
}

NOT_BUILT = (
    "The playground frontend isn't built yet. Start it with `uv run nw playground`, which "
    "builds playground/web on demand (needs Node 22 + pnpm)."
)


class PlaygroundStatic(StaticFiles):
    def __init__(self, directory: Path) -> None:
        self.dist = directory
        super().__init__(directory=str(directory), check_dir=False, html=False)

    async def check_config(self) -> None:
        # dist/ appears after the first build; a missing folder is answered by get_response.
        return None

    async def get_response(self, path: str, scope: Scope) -> Response:
        if not (self.dist / "index.html").is_file():
            return PlainTextResponse(NOT_BUILT, status_code=503)
        rel = path.strip("/").replace("\\", "/")
        if rel in (".", ""):
            rel = ""  # the app root (Starlette normalises "/" to ".")
        is_asset = rel.startswith("assets/")
        candidate = (self.dist / rel).resolve() if rel else None
        inside = candidate is not None and str(candidate).startswith(
            str(self.dist.resolve()) + os.sep
        )
        if inside and candidate is not None and candidate.is_file():
            return self._file(candidate, scope, immutable=is_asset)
        if is_asset or "." in rel.rsplit("/", 1)[-1]:
            raise HTTPException(status_code=404)
        # In-app link (/playground/circuits/abc): serve the app shell.
        return self._file(self.dist / "index.html", scope, immutable=False)

    def _file(self, path: Path, scope: Scope, *, immutable: bool) -> Response:
        accept = Headers(scope=scope).get("accept-encoding", "")
        media = _TYPES.get(path.suffix, None)
        cache = IMMUTABLE if immutable else "no-cache"
        for enc, ext in (("br", ".br"), ("gzip", ".gz")):
            pre = path.with_name(path.name + ext)
            if enc in accept and pre.is_file():
                return FileResponse(
                    pre,
                    media_type=media,
                    headers={
                        "Content-Encoding": enc,
                        "Cache-Control": cache,
                        "Vary": "Accept-Encoding",
                    },
                )
        return FileResponse(
            path, media_type=media, headers={"Cache-Control": cache, "Vary": "Accept-Encoding"}
        )
