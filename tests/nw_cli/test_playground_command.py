# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""`nw playground`: environment, auth refusal, build-on-demand hashing, ports, secret store."""

from __future__ import annotations

import socket
import sys
from pathlib import Path
from typing import Any

import pytest

from nw_cli import playground as pg


def test_auth_detection_and_process_env() -> None:
    assert pg.rest_auth_configured({"NW_REST_API_KEY": "k"})
    assert pg.rest_auth_configured({"NW_REST_JWT_SECRET": "s"})
    assert not pg.rest_auth_configured({"NW_REST_API_KEY": "k", "NW_REST_AUTH_DISABLED": "true"})
    env = pg.playground_env({}, allow_with_auth=False)
    assert env == {"MODE": "API", "NW_REST_PLAYGROUND_ENABLED": "true", "NW_REST_HOST": "127.0.0.1"}
    assert (
        pg.playground_env({}, allow_with_auth=True)["NW_REST_PLAYGROUND_ALLOW_WITH_AUTH"] == "true"
    )


def test_refuses_with_auth_before_starting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_REST_API_KEY", "x" * 32)
    monkeypatch.delenv("NW_REST_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("NW_REST_LOAD_DOTENV", "false")
    with pytest.raises(pg.PlaygroundError, match="--allow-with-auth"):
        pg.run(
            port=None,
            open_browser=False,
            dev=False,
            kit=False,
            allow_with_auth=False,
            rebuild=False,
            log=print,
        )


def test_build_hash_ignores_installs_and_output(tmp_path: Path) -> None:
    web = tmp_path / "playground" / "web"
    (web / "src").mkdir(parents=True)
    (web / "src" / "a.ts").write_text("x")
    h1 = pg.source_hash(web)
    (web / "node_modules").mkdir()
    (web / "node_modules" / "junk.js").write_text("y")
    assert pg.source_hash(web) == h1
    (web / "src" / "a.ts").write_text("changed")
    assert pg.source_hash(web) != h1
    dist = tmp_path / "playground" / "dist"
    assert pg.needs_build(tmp_path)
    dist.mkdir()
    (dist / "index.html").write_text("<html>")
    (dist / pg.HASH_FILE).write_text(pg.source_hash(web))
    assert not pg.needs_build(tmp_path)


def test_free_port_skips_a_busy_one() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        assert pg.free_port(busy) != busy


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX file modes (0o600)")
def test_local_secret_store_default(tmp_path: Path) -> None:
    env = {"NW_PLAYGROUND_SECRETS_DIR": str(tmp_path / "s")}
    out = pg.local_secret_store(env, print)
    assert out["NW_ALLOW_LOCAL_SECRET_FILE"] == "true"
    assert Path(out["NW_LOCAL_SECRET_FILE"]).parent == tmp_path / "s"
    assert (tmp_path / "s" / "secret.key").stat().st_mode & 0o777 == 0o600
    assert pg.local_secret_store({**env, "NW_SECRET_BACKEND": "aws"}, print) == {}
    assert pg.local_secret_store({**env, "NW_ALLOW_LOCAL_SECRET_FILE": "true"}, print) == {}


# ---- shutdown --------------------------------------------------------------------------

_STUCK_SERVER = r"""
import asyncio, sys, time
from nw_cli import playground as pg

pg.SHUTDOWN_DEADLINE = float(sys.argv[2])

async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["path"] == "/ready":
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
        return
    # A request stuck in a worker thread, like a model or connector call that never answers.
    await asyncio.to_thread(time.sleep, 120)

pg.serve(app, int(sys.argv[1]), lambda m: print(m, flush=True))
"""


def _start_stuck_server(tmp_path: Path, deadline: float) -> tuple[Any, int]:
    import subprocess
    import threading
    import time
    import urllib.request

    port = pg.free_port(18_700)
    script = tmp_path / "stuck_server.py"
    script.write_text(_STUCK_SERVER)
    proc = subprocess.Popen(
        [sys.executable, str(script), str(port), str(deadline)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=1).read()
            break
        except OSError:
            time.sleep(0.1)
    # Fire the stuck request without waiting for it.
    threading.Thread(
        target=lambda: _quiet(
            lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/stuck", timeout=30)
        ),
        daemon=True,
    ).start()
    time.sleep(0.5)
    return proc, port


def _quiet(fn: Any) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001
        pass


@pytest.mark.skipif(
    sys.platform == "win32", reason="sends SIGINT; Windows Ctrl+C can't be sent to one process"
)
def test_one_ctrl_c_stops_even_with_a_request_stuck_in_a_worker_thread(tmp_path: Path) -> None:
    import signal
    import time

    proc, _ = _start_stuck_server(tmp_path, deadline=2.0)
    t0 = time.monotonic()
    proc.send_signal(signal.SIGINT)
    out, _ = proc.communicate(timeout=30)
    took = time.monotonic() - t0
    # Without the deadline, Python would wait ~120 s for the worker thread at exit.
    assert took < 10, out
    assert "press Ctrl+C again to quit now" in out
    assert "a background call didn't finish" in out


@pytest.mark.skipif(
    sys.platform == "win32", reason="sends SIGINT; Windows Ctrl+C can't be sent to one process"
)
def test_second_ctrl_c_quits_at_once(tmp_path: Path) -> None:
    import signal
    import time

    proc, _ = _start_stuck_server(tmp_path, deadline=60.0)
    proc.send_signal(signal.SIGINT)
    time.sleep(0.5)
    t0 = time.monotonic()
    proc.send_signal(signal.SIGINT)
    out, _ = proc.communicate(timeout=30)
    assert time.monotonic() - t0 < 5, out
    assert "Stopping now." in out


def test_closing_all_streams_ends_open_and_new_subscriptions() -> None:
    import asyncio

    from playground.api.sse import _CLOSE, Hub, close_all_streams

    async def go() -> None:
        hub = Hub()
        before = hub.subscribe("build:b1")
        close_all_streams()
        assert before.get_nowait() is _CLOSE
        after = hub.subscribe("chat:c1")  # opened while the server is stopping
        assert after.get_nowait() is _CLOSE

    asyncio.run(go())


def test_kill_tree_ends_a_process_and_its_child() -> None:
    import os
    import subprocess
    import time

    from playground.engine.proc import kill_tree

    # A parent that starts a child and waits on it: like a .cmd shim or `uv run`.
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    kw: dict[str, Any] = {} if sys.platform == "win32" else {"start_new_session": True}
    parent = subprocess.Popen([sys.executable, "-c", code], **kw)
    time.sleep(1.0)
    kill_tree(parent.pid)
    parent.wait(timeout=10)
    if sys.platform != "win32":
        # Nothing is left in the process group.
        time.sleep(0.3)
        with pytest.raises(ProcessLookupError):
            os.killpg(parent.pid, 0)
