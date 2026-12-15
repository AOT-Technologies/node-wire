# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""``python -m playground.serve``: the deployed playground's entry point (the Docker image's CMD).

Forces deployed mode, so the playground's sign-in gates the whole server, and turns node-wire's
own REST key check off (the session is the gate; ``NW_REST_API_KEY`` would stop the playground
from mounting). Then it refuses to serve unless the gate is really in place: if the playground
failed to mount, the server would otherwise run with no authentication at all.
"""

from __future__ import annotations

import logging
import os
import sys

logger = logging.getLogger("playground.serve")


def prepare_env() -> None:
    os.environ["NW_PLAYGROUND_MODE"] = "deployed"
    os.environ["NW_REST_PLAYGROUND_ENABLED"] = "true"
    os.environ["NW_REST_AUTH_DISABLED"] = "true"
    os.environ.setdefault("NW_REST_LOAD_DOTENV", "false")
    for name in ("NW_REST_API_KEY", "NW_REST_JWT_SECRET", "NW_REST_PLAYGROUND_ALLOW_WITH_AUTH"):
        if os.environ.pop(name, None):
            logger.warning("%s is ignored in the deployed playground (sign-in is the gate)", name)


CONSUME_ENV = "NW_PLAYGROUND_CONSUME_SECRET_FILES"
SECRET_FILE_ENVS = ("NW_PLAYGROUND_MASTER_KEY_FILE", "NW_PLAYGROUND_ADMIN_PASSWORD_FILE")


def make_non_dumpable() -> bool:
    """Linux: no core dumps, and /proc/<pid>/{mem,environ,…} become root-only, so processes this
    server starts (builds, as the same user) can't read its memory. Returns whether it applied."""
    if not sys.platform.startswith("linux"):
        return False
    import ctypes

    PR_SET_DUMPABLE = 4
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def consume_secret_files() -> list[str]:
    """Delete the private copies of the mounted secrets once they are read (the entrypoint sets
    NW_PLAYGROUND_CONSUME_SECRET_FILES when it made them). Returns the paths removed."""
    if os.environ.get(CONSUME_ENV, "").strip().lower() not in ("1", "true", "yes", "on"):
        return []
    removed = []
    for name in SECRET_FILE_ENVS:
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        try:
            os.unlink(raw)
            removed.append(raw)
        except FileNotFoundError:
            pass  # already gone (a restart, or nothing was copied): nothing to remove
        except OSError as exc:
            logger.warning("could not remove %s after reading it: %s", raw, exc.strerror)
    return removed


def load_app() -> object:
    """Import the REST app and check the sign-in gate is installed. Exits if it isn't."""
    from bindings.rest_api.app import app

    if getattr(app.state, "playground_auth", None) is None:
        logger.critical(
            "The playground's sign-in is not installed (see the log above); refusing to serve "
            "node-wire without authentication."
        )
        raise SystemExit(1)
    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if make_non_dumpable():
        logger.info("playground: process memory closed to other processes (non-dumpable)")
    prepare_env()
    app = load_app()

    async def consume() -> None:
        # Last startup hook: the master key was read at mount, the admin password by the
        # sign-in startup (bootstrap). Neither is read again.
        for path in consume_secret_files():
            logger.info("playground: removed %s after reading it", path)

    app.router.on_startup.append(consume)  # type: ignore[attr-defined]
    uvicorn.run(
        app,  # type: ignore[arg-type]
        host=os.environ.get("NW_PLAYGROUND_HOST", "0.0.0.0"),  # nosec B104 - container listener
        port=int(os.environ.get("NW_PLAYGROUND_PORT", "8000")),
        # Client address and scheme come from X-Forwarded-* only as far as
        # NW_REST_TRUSTED_PROXY_HOPS allows (playground.auth.middleware), not from uvicorn.
        proxy_headers=False,
        server_header=False,
        log_level=os.environ.get("NW_PLAYGROUND_LOG_LEVEL", "info"),
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()
