# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""``nw playground``: build the frontend if it changed, then serve the playground in-process.

Sets the playground environment for this process only (never edits ``.env``): ``MODE=API``,
``NW_REST_PLAYGROUND_ENABLED=true``, host 127.0.0.1. Refuses when REST auth is configured unless
``--allow-with-auth``. The frontend in ``playground/web`` is built on demand when its hash differs
from ``playground/dist/.build-hash`` (Node 22 + pnpm needed); ``--dev`` runs Vite with HMR instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import signal
import socket
import subprocess  # nosec B404  # fixed node/pnpm argv, no shell
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

HASH_FILE = ".build-hash"
# Shutdown (Ctrl+C): seconds uvicorn waits for open requests, then seconds before the process ends
# even if a background call (a model or connector request in a worker thread) is still running.
SHUTDOWN_GRACE = 3
SHUTDOWN_DEADLINE = 10.0
INSTALL_HASH_FILE = ".nw-install-hash"
_SKIP_DIRS = {"node_modules", "dist", ".vite", "coverage", "test-results"}
_MIN_NODE = 22


class PlaygroundError(Exception):
    """A clear, user-facing reason the playground can't start."""


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def rest_auth_configured(env: "os._Environ[str] | dict[str, str]") -> bool:
    if _truthy(env.get("NW_REST_AUTH_DISABLED")):
        return False
    return bool(env.get("NW_REST_API_KEY") or env.get("NW_REST_JWT_SECRET"))


def source_hash(web: Path) -> str:
    """Hash of ``playground/web`` (sources + lockfile), excluding installs and build output."""
    h = hashlib.sha256()
    for path in sorted(web.rglob("*")):
        rel = path.relative_to(web)
        if any(part in _SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        h.update(str(rel).encode())
        h.update(b"\0")
        h.update(path.read_bytes())
    return h.hexdigest()


def install_hash(web: Path) -> str:
    h = hashlib.sha256()
    for name in ("package.json", "pnpm-lock.yaml"):
        p = web / name
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def _node_major() -> int | None:
    node = shutil.which("node")
    if node is None:
        return None
    try:
        out = subprocess.run(  # nosec B603  # fixed argv, no shell
            [node, "--version"], capture_output=True, text=True, timeout=10
        ).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def check_toolchain() -> str:
    """Return the pnpm executable, or raise with the fix."""
    major = _node_major()
    if major is None:
        raise PlaygroundError(
            "Node.js isn't installed. The playground builds its frontend on demand and needs "
            f"Node {_MIN_NODE}+ and pnpm: install Node {_MIN_NODE} LTS, then run `corepack enable`."
        )
    if major < _MIN_NODE:
        raise PlaygroundError(f"Node {major} found; the playground needs Node {_MIN_NODE}+.")
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        raise PlaygroundError(
            "pnpm isn't installed. Run `corepack enable` (ships with Node), then retry."
        )
    return pnpm


def needs_build(root: Path) -> bool:
    web, dist = root / "playground" / "web", root / "playground" / "dist"
    marker = dist / HASH_FILE
    if not (dist / "index.html").is_file() or not marker.is_file():
        return True
    return marker.read_text().strip() != source_hash(web)


def ensure_installed(root: Path, pnpm: str, log: Callable[[str], None]) -> None:
    web = root / "playground" / "web"
    marker = web / "node_modules" / INSTALL_HASH_FILE
    want = install_hash(web)
    if marker.is_file() and marker.read_text().strip() == want:
        return
    log("Installing frontend dependencies (pnpm install --frozen-lockfile)…")
    _run([pnpm, "install", "--frozen-lockfile"], web)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(want)


def ensure_built(root: Path, log: Callable[[str], None], *, force: bool = False) -> bool:
    """Build ``playground/dist`` when ``playground/web`` changed. Returns True if it built."""
    if not force and not needs_build(root):
        return False
    pnpm = check_toolchain()
    ensure_installed(root, pnpm, log)
    web = root / "playground" / "web"
    log("Building the playground frontend (pnpm build)…")
    _run([pnpm, "build"], web)
    dist = root / "playground" / "dist"
    if not (dist / "index.html").is_file():
        raise PlaygroundError("pnpm build finished but playground/dist/index.html is missing.")
    (dist / HASH_FILE).write_text(source_hash(web))
    return True


def _run(argv: list[str], cwd: Path) -> None:
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)  # nosec B603  # fixed pnpm argv, no shell
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).strip().splitlines()[-20:])
        raise PlaygroundError(
            f"`{' '.join(argv[1:]) if len(argv) > 1 else argv[0]}` failed:\n{tail}"
        )


def free_port(preferred: int = 8000, host: str = "127.0.0.1", tries: int = 50) -> int:
    for port in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
            except OSError:
                continue
            return port
    raise PlaygroundError(f"No free port between {preferred} and {preferred + tries - 1}.")


def playground_env(env: dict[str, str], *, allow_with_auth: bool) -> dict[str, str]:
    """The environment changes ``nw playground`` makes for its own process."""
    changes = {"MODE": "API", "NW_REST_PLAYGROUND_ENABLED": "true", "NW_REST_HOST": "127.0.0.1"}
    if allow_with_auth:
        changes["NW_REST_PLAYGROUND_ALLOW_WITH_AUTH"] = "true"
    return changes


def local_secret_store(
    env: "os._Environ[str] | dict[str, str]", log: Callable[[str], None]
) -> dict[str, str]:
    """Without a secret store, tenant configs can't keep secrets. For this local tool, default to
    the runtime's encrypted local secret file under ``~/.node-wire/playground`` (outside the
    repo, as the runtime requires), with a generated Fernet key kept beside it (mode 0600).
    Nothing changes when a store is already configured."""
    if (
        _truthy(env.get("NW_ALLOW_LOCAL_SECRET_FILE"))
        or env.get("NW_SECRET_BACKEND", "env").strip().lower() != "env"
    ):
        return {}
    home = Path(
        env.get("NW_PLAYGROUND_SECRETS_DIR") or Path.home() / ".node-wire" / "playground"
    ).expanduser()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_file = home / "secret.key"
    if not key_file.is_file():
        from cryptography.fernet import Fernet

        key_file.write_bytes(Fernet.generate_key())
        key_file.chmod(0o600)
        log(f"Tenant secrets: a local encrypted store was created in {home}")
    return {
        "NW_ALLOW_LOCAL_SECRET_FILE": "true",  # nosec B105  # a flag, not a credential
        "NW_LOCAL_SECRET_KEY": key_file.read_text().strip(),
        "NW_LOCAL_SECRET_FILE": str(home / "secrets.enc"),
    }


def _open_when_ready(url: str, probe: str, timeout: float = 60.0) -> None:
    def wait() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(probe, timeout=2) as resp:  # nosec B310 - localhost
                    if resp.status < 500:
                        webbrowser.open(url)
                        return
            except Exception:  # noqa: BLE001
                time.sleep(0.2)

    threading.Thread(target=wait, name="nw-playground-open", daemon=True).start()


def run(
    *,
    port: Optional[int],
    open_browser: bool,
    dev: bool,
    kit: bool,
    allow_with_auth: bool,
    rebuild: bool,
    log: Callable[[str], None],
) -> None:
    from nw_cli.root import resolve_node_wire_root

    root = resolve_node_wire_root()
    if not (root / "playground" / "web" / "package.json").is_file():
        raise PlaygroundError(
            f"{root / 'playground'} isn't a playground checkout (no web/package.json)."
        )
    os.chdir(root)
    # Same .env the server reads (never overrides what's already set), so the auth check matches.
    if (
        _truthy(os.environ.get("NW_REST_LOAD_DOTENV", "true"))
        or os.environ.get("NW_REST_LOAD_DOTENV") is None
    ):
        try:
            from dotenv import load_dotenv

            load_dotenv(root / ".env", override=False)
        except ImportError:  # pragma: no cover
            pass
    if rest_auth_configured(os.environ) and not allow_with_auth:
        raise PlaygroundError(
            "REST authentication is configured (NW_REST_API_KEY / NW_REST_JWT_SECRET), and the "
            "playground's API is unauthenticated. Pass --allow-with-auth to start it anyway "
            "(it never disables auth on the other routes)."
        )
    os.environ.update(playground_env(dict(os.environ), allow_with_auth=allow_with_auth))
    os.environ.update(local_secret_store(os.environ, log))
    for p in (root / "src", root):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    api_port = free_port(port or 8000)
    path = "/playground/kit" if kit else "/playground/"
    if dev:
        _run_dev(root, api_port, path, open_browser, log)
        return
    t0 = time.monotonic()
    if ensure_built(root, log, force=rebuild):
        log(f"Frontend built in {time.monotonic() - t0:.1f} s.")
    url = f"http://127.0.0.1:{api_port}{path}"
    log(f"Playground: {url}")
    if open_browser:
        _open_when_ready(url, f"http://127.0.0.1:{api_port}/playground/api/status")
    from bindings.rest_api.app import app as rest_app

    serve(rest_app, api_port, log)


def _exit_now(code: int) -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.flush()
    os._exit(code)


def _close_streams() -> None:
    try:
        from playground.api.sse import close_all_streams
    except ImportError:  # pragma: no cover - playground not importable
        return
    close_all_streams()


def serve(app: object, port: int, log: Callable[[str], None]) -> None:
    """Run the server until Ctrl+C, and make sure Ctrl+C actually stops it, on Windows too.

    Ctrl+C 1: open SSE streams (Build, Chat, Run pages) end at once, since uvicorn would otherwise
    wait for them indefinitely ("Waiting for connections to close"). Other requests get
    SHUTDOWN_GRACE seconds. If the process is still alive SHUTDOWN_DEADLINE seconds later (a
    worker thread stuck in a model or HTTP call, which Python waits for at exit), it ends anyway.
    Ctrl+C 2: ends the process straight away.
    """
    import asyncio
    import uvicorn

    class PlaygroundServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: object) -> None:
            if self.should_exit:
                log("Stopping now.")
                _exit_now(130)
            super().handle_exit(sig, frame)  # type: ignore[arg-type]
            log("Stopping the playground… (press Ctrl+C again to quit now)")
            try:
                asyncio.get_running_loop().call_soon_threadsafe(_close_streams)
            except RuntimeError:  # no loop running in this thread
                _close_streams()

            def deadline() -> None:
                time.sleep(SHUTDOWN_DEADLINE)
                log(
                    f"Still stopping after {SHUTDOWN_DEADLINE:.0f} s (a background call didn't finish); quitting."
                )
                _exit_now(130)

            threading.Thread(target=deadline, name="nw-playground-deadline", daemon=True).start()

    config = uvicorn.Config(
        app,  # type: ignore[arg-type]
        host="127.0.0.1",
        port=port,
        log_level="info",
        timeout_graceful_shutdown=SHUTDOWN_GRACE,
    )
    try:
        PlaygroundServer(config).run()
    except KeyboardInterrupt:  # uvicorn re-raises the Ctrl+C it handled once it has shut down
        pass


def _run_dev(
    root: Path, api_port: int, path: str, open_browser: bool, log: Callable[[str], None]
) -> None:
    """Vite (HMR) + uvicorn --reload; Vite proxies /playground/api and /v1 to the server."""
    pnpm = check_toolchain()
    ensure_installed(root, pnpm, log)
    vite_port = free_port(5173)
    env = {
        **os.environ,
        "NW_PLAYGROUND_API": f"http://127.0.0.1:{api_port}",
        "NW_PLAYGROUND_VITE_PORT": str(vite_port),
    }
    # Its own process group (POSIX session / Windows process group): Ctrl+C reaches only this
    # process, which then stops Vite itself. On Windows that also keeps Ctrl+C away from
    # pnpm.cmd, where cmd.exe would stop and ask "Terminate batch job (Y/N)?".
    group: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    vite = subprocess.Popen(  # nosec B603 - fixed argv
        [pnpm, "dev", "--port", str(vite_port), "--strictPort"],
        cwd=root / "playground" / "web",
        env=env,
        **group,
    )
    url = f"http://127.0.0.1:{vite_port}{path}"
    log(f"Playground (dev, HMR): {url}  ·  API on :{api_port}")
    if open_browser:
        _open_when_ready(url, f"http://127.0.0.1:{api_port}/playground/api/status")
    import uvicorn

    try:
        uvicorn.run(
            "bindings.rest_api.app:app",
            host="127.0.0.1",
            port=api_port,
            reload=True,
            # Open SSE streams would otherwise hold shutdown (and each reload) indefinitely.
            timeout_graceful_shutdown=SHUTDOWN_GRACE,
            reload_dirs=[str(root / "src"), str(root / "playground")],
            # Builds write generated connectors into src/node_wire_<id>/ and packages/: reloading
            # then would drop SSE streams and the hot-loaded connector mid-flow.
            reload_excludes=[
                "playground/web/*",
                "playground/dist/*",
                "playground/.data/*",
                "src/node_wire_*",
                "src/node_wire_*/*",
            ],
        )
    except KeyboardInterrupt:
        # Ctrl+C is the normal way to stop the dev server; the finally block still stops Vite.
        pass
    finally:
        _stop_tree(vite)


def _stop_tree(proc: "subprocess.Popen[bytes]") -> None:
    """Stop ``proc`` and its children. On Windows ``pnpm`` is pnpm.cmd: terminate() would end
    cmd.exe and leave Vite's node process running, so end the whole tree with taskkill."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(  # nosec B603 B607 - fixed argv, pid is an int
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
