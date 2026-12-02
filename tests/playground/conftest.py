# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""E2E harness: a real `nw playground` server (temp SQLite + data dir), stub Claude Code, a fake
local model, and Playwright pages. Run: `uv run pytest tests/playground --no-cov` (needs Node 22 +
pnpm for the on-demand frontend build and `playwright install chromium`)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterator

import pytest

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from stubs import fake_llm  # noqa: E402

CONNECTORS = "http_generic,smtp,slack,fhir_epic"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(url: str, timeout: float = 240) -> float:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return time.monotonic() - t0
        except Exception:
            time.sleep(0.05)
    raise TimeoutError(url)


def server_env(data_dir: Path, **extra: str) -> dict[str, str]:
    # Not the unit-test suite's settings (tests/conftest.py points NW_CONFIG_PATH at a fixture).
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            ("NW_REST_API_KEY", "NW_REST_JWT", "NW_CONFIG_PATH", "NW_JWT_", "NW_PLAYGROUND_")
        )
    }
    env.update(
        {
            "NW_PLAYGROUND_DATA_DIR": str(data_dir),
            "NW_MULTITENANCY_ENABLED": "true",
            "NW_REST_AUTH_DISABLED": "true",
            "NW_REST_LOAD_DOTENV": "false",
            "NW_ALLOWED_CONNECTORS": CONNECTORS,
            "NW_CLAUDE_BIN": str(HERE / "stubs" / "claude_stub.py"),
            "NW_RATE_LIMIT_DISABLED": "true",
            "NW_PLAYGROUND_SECRETS_DIR": str(data_dir.parent / "secrets"),
            # Not the checkout's config/tenants.yaml: every run starts with no saved configs.
            "NW_TENANTS_PATH": str(data_dir.parent / "tenants.yaml"),
            "GROQ_API_KEY": "",
            "OPENAI_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            **extra,
        }
    )
    return env


def start_server(env: dict[str, str], port: int) -> subprocess.Popen[bytes]:
    # The server gets its own copy of the file descriptor, so ours can close right away.
    with open(Path(env["NW_PLAYGROUND_DATA_DIR"]).parent / f"server-{port}.log", "wb") as log:
        return subprocess.Popen(
            ["uv", "run", "--no-sync", "nw", "playground", "--no-open", "--port", str(port)],
            cwd=REPO,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


@pytest.fixture(scope="session")
def fake_model() -> Iterator[str]:
    server, url = fake_llm.start()
    yield url
    server.shutdown()


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory, fake_model: str) -> Iterator[dict[str, Any]]:
    data = tmp_path_factory.mktemp("playground-data")
    port = free_port()
    env = server_env(data, OLLAMA_BASE_URL=fake_model)
    proc = start_server(env, port)
    base = f"http://127.0.0.1:{port}"
    try:
        try:
            wait_ready(f"{base}/playground/", timeout=180)
        except TimeoutError:
            log = data.parent / f"server-{port}.log"
            raise TimeoutError(log.read_text(errors="replace")[-3000:]) from None
        yield {"base": base, "ui": f"{base}/playground", "data": data, "env": env, "port": port}
    finally:
        os.killpg(proc.pid, 15)
        proc.wait(timeout=20)


def api(base: str, method: str, path: str, body: Any = None, tenant: str | None = "acme") -> Any:
    headers = {"Content-Type": "application/json"}
    if tenant:
        headers["X-Tenant-ID"] = tenant
    req = urllib.request.Request(
        base + path,
        method=method,
        headers=headers,
        data=None if body is None else json.dumps(body).encode(),
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raise AssertionError(f"{method} {path} → {exc.code}: {exc.read()[:500]!r}") from None


@pytest.fixture(scope="session")
def seeded(server: dict[str, Any]) -> dict[str, Any]:
    """Tenant acme with HTTP + SMTP configs; tenant beta with HTTP only."""
    b = server["base"]
    api(
        b,
        "POST",
        "/v1/connectors/http_generic/configs",
        {"name": "default", "default": True, "config": {}},
    )
    api(
        b,
        "POST",
        "/v1/connectors/smtp/configs",
        {
            "name": "default",
            "default": True,
            "config": {
                "host": "smtp.example.com",
                "port": 587,
                "from_email": "noreply@example.com",
            },
            "auth": {
                "provider": "static_credentials",
                "username_secret": "SMTP_USERNAME",
                "password_secret": "SMTP_PASSWORD",
            },
            "secrets": {"SMTP_USERNAME": "user", "SMTP_PASSWORD": "pass-word-123"},
        },
    )
    api(
        b,
        "POST",
        "/v1/connectors/http_generic/configs",
        {"name": "default", "default": True, "config": {}},
        tenant="beta",
    )
    return server


@pytest.fixture()
def page_at(seeded: dict[str, Any], page: Any) -> Any:
    """A Playwright page with tenant acme selected; console errors fail the test."""
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("localStorage.setItem('nw-tenant', 'acme')")
    page.set_default_timeout(15_000)

    def go(path: str) -> Any:
        page.goto(seeded["ui"] + path)
        return page

    go.page = page  # type: ignore[attr-defined]
    go.errors = errors  # type: ignore[attr-defined]
    yield go
    assert not errors, errors


def wait_for(fn: Any, timeout: float = 30, every: float = 0.2) -> Any:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise TimeoutError("condition not met")


def git_status() -> str:
    return subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
    ).stdout


def axe(page: Any) -> list[dict[str, Any]]:
    src = (REPO / "playground" / "web" / "node_modules" / "axe-core" / "axe.min.js").read_text()
    page.add_script_tag(content=src)
    res = page.evaluate(
        "async () => (await axe.run(document, {runOnly: ['wcag2a','wcag2aa']})).violations"
    )
    return [{"id": v["id"], "nodes": len(v["nodes"]), "help": v["help"]} for v in res]


__all__ = [
    "api",
    "wait_for",
    "git_status",
    "axe",
    "server_env",
    "start_server",
    "free_port",
    "wait_ready",
    "REPO",
    "shutil",
]
