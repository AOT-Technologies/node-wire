# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 8: a deployed playground (``python -m playground.serve``) with a mounted master key and
admin password. Every route needs a session; the admin signs in, creates a user, who must pick
their own password and can't open Admin; tenant secrets land encrypted; no CSP violation."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import subprocess
import urllib.request
from http.cookiejar import CookieJar
from typing import Any, Iterator

import pytest

from conftest import REPO, free_port, server_env, wait_ready
from playground.auth import totp

ADMIN_PW = "deployed admin passphrase"


@pytest.fixture(scope="module")
def deployed(
    server: dict[str, Any], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[dict[str, Any]]:
    """``server`` first: it builds the frontend that this server serves."""
    root = tmp_path_factory.mktemp("deployed")
    keys = root / "secrets"
    keys.mkdir()
    (keys / "master").write_bytes(base64.b64encode(os.urandom(32)))
    (keys / "admin").write_text(ADMIN_PW)
    for f in keys.iterdir():
        f.chmod(0o400)
    port = free_port()
    env = server_env(
        root / "data",
        NW_PLAYGROUND_MASTER_KEY_FILE=str(keys / "master"),
        NW_PLAYGROUND_ADMIN_PASSWORD_FILE=str(keys / "admin"),
        NW_PLAYGROUND_HOST="127.0.0.1",
        NW_PLAYGROUND_PORT=str(port),
    )
    env.pop("NW_REST_AUTH_DISABLED", None)  # serve sets it; the session is the gate
    log = root / "server.log"
    with open(log, "wb") as out:
        proc = subprocess.Popen(
            ["uv", "run", "--no-sync", "python", "-m", "playground.serve"],
            cwd=REPO,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        try:
            wait_ready(f"{base}/health", timeout=120)
        except TimeoutError:
            raise TimeoutError(log.read_text(errors="replace")[-3000:]) from None
        yield {"base": base, "ui": f"{base}/playground", "root": root}
    finally:
        os.killpg(proc.pid, 15)
        proc.wait(timeout=20)


def _status(url: str, **kw: Any) -> int:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, **kw), timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_every_route_needs_a_session(deployed: dict[str, Any]) -> None:
    b = deployed["base"]
    assert _status(f"{b}/health") == 200
    assert _status(f"{b}/playground/") == 200
    for path in (
        "/v1/tenants",
        "/docs",
        "/openapi.json",
        "/playground/api/models",
        "/playground/api/status",
    ):
        assert _status(b + path) == 401, path


def test_secrets_saved_through_v1_are_encrypted(deployed: dict[str, Any]) -> None:
    b = deployed["base"]
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    headers = {"Content-Type": "application/json", "Origin": b}
    body = json.dumps({"username": "admin", "password": ADMIN_PW}).encode()

    # urllib won't send a Secure cookie over http; pass it by hand (browsers do for 127.0.0.1).
    def cookie() -> str:
        return "; ".join(f"{c.name}={c.value}" for c in jar)

    def post(path: str, data: Any) -> Any:
        h = {**headers, **({"Cookie": cookie()} if len(jar) else {})}
        req = urllib.request.Request(b + path, data=data, headers=h)
        with opener.open(req, timeout=30) as r:
            return json.loads(r.read())

    first = post("/playground/api/auth/login", body)
    if first["user"]["stage"] == "enroll":
        setup = post("/playground/api/auth/totp/setup", b"{}")
        deployed["admin_totp"] = setup["secret"]
        code = _next_code(setup["secret"])
        post("/playground/api/auth/totp/enable", json.dumps({"code": code}).encode())
    else:
        code = _next_code(deployed["admin_totp"])
        post("/playground/api/auth/totp/verify", json.dumps({"code": code}).encode())
    cookie_header = cookie()
    config = {
        "name": "default",
        "default": True,
        "config": {"host": "smtp.example.com", "port": 587, "from_email": "noreply@example.com"},
        "auth": {
            "provider": "static_credentials",
            "username_secret": "SMTP_USERNAME",
            "password_secret": "SMTP_PASSWORD",
        },
        "secrets": {"SMTP_USERNAME": "user", "SMTP_PASSWORD": "never-in-plaintext-7"},
    }
    req = urllib.request.Request(
        f"{b}/v1/connectors/smtp/configs",
        data=json.dumps(config).encode(),
        headers={**headers, "Cookie": cookie_header, "X-Tenant-ID": "acme"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        assert r.status == 201
    data = deployed["root"] / "data"
    store = data / "runtime-secrets.enc"
    assert store.is_file() and oct(store.stat().st_mode & 0o777) == "0o600"
    for f in [*data.rglob("*"), deployed["root"] / "tenants.yaml"]:
        if f.is_file():
            assert b"never-in-plaintext-7" not in f.read_bytes(), f


def test_admin_creates_a_user_who_sets_their_own_password(
    deployed: dict[str, Any], browser: Any
) -> None:
    errors: list[str] = []
    name = "user" + secrets.token_hex(3)
    admin = browser.new_page()
    admin.set_default_timeout(15_000)
    admin.on("pageerror", lambda e: errors.append(str(e)))
    admin.on(
        "console", lambda m: errors.append(m.text) if "Content Security Policy" in m.text else None
    )
    admin.goto(deployed["ui"] + "/")
    admin.get_by_role("heading", name="Sign in").wait_for()
    admin.get_by_label("Username").fill("admin")
    admin.get_by_label("Password").fill(ADMIN_PW)
    admin.get_by_role("button", name="Sign in").click()
    secret = deployed.get("admin_totp")
    if secret is None:  # run on its own: set two-factor up through the screen
        admin.get_by_role("heading", name="Set up two-factor sign-in").wait_for()
        deployed["admin_totp"] = _setup_two_factor(admin)
    else:
        admin.get_by_role("heading", name="Two-factor sign-in").wait_for()
        admin.get_by_label("Code").fill(_next_code(secret))
        admin.get_by_role("button", name="Continue").click()
    admin.get_by_role("button", name="admin").wait_for()
    admin.goto(deployed["ui"] + "/admin")
    admin.get_by_role("button", name="New user").click()
    admin.get_by_label("Username").fill(name)
    admin.get_by_role("button", name="Create user").click()
    temp = admin.get_by_text(
        re.compile(r"^[A-Za-z0-9]{6}-[A-Za-z0-9]{6}-[A-Za-z0-9]{6}$")
    ).inner_text()
    admin.get_by_role("button", name="Done").click()
    admin.get_by_role("tab", name="Security").click()
    admin.get_by_text("AES-256-GCM (HKDF-SHA256 subkeys)").wait_for()

    other = browser.new_context().new_page()
    other.set_default_timeout(15_000)
    other.on("pageerror", lambda e: errors.append(str(e)))
    other.goto(deployed["ui"] + "/")
    other.get_by_label("Username").fill(name)
    other.get_by_label("Password").fill(temp)
    other.get_by_role("button", name="Sign in").click()
    other.get_by_role("heading", name="Set up two-factor sign-in").wait_for()
    _setup_two_factor(other)
    other.get_by_role("heading", name="Choose your password").wait_for()
    other.get_by_label("Current password").fill(temp)
    other.get_by_label("New password", exact=True).fill("my very own passphrase")
    other.get_by_label("New password again").fill("my very own passphrase")
    other.get_by_role("button", name="Save and continue").click()
    other.get_by_role("button", name=name).wait_for()
    other.goto(deployed["ui"] + "/admin")
    other.get_by_text("Admins only").wait_for()
    other.goto(deployed["ui"] + "/connectors/build/ai")
    other.get_by_role("heading", name="Build with AI").wait_for()
    other.get_by_text("Choose a model").wait_for()  # no Claude Code default when deployed
    assert not errors, errors


_USED: dict[str, int] = {}


def _next_code(secret: str) -> str:
    """A code from a step no earlier sign-in used (each works once): waits for the next step."""
    import time

    step = totp.step_at()
    used = _USED.get(secret, -1)
    if step <= used:
        time.sleep((used + 1) * totp.STEP_SECONDS - time.time() + 0.5)
        step = totp.step_at()
    _USED[secret] = step
    return totp.code_at(secret, step)


def _setup_two_factor(page: Any) -> str:
    """Read the key off the setup screen, confirm a code, save the recovery codes. Returns the key."""
    key = (
        page.get_by_text(re.compile(r"^([A-Z2-7]{4} ){7}[A-Z2-7]{4}$"))
        .inner_text()
        .replace(" ", "")
    )
    assert page.get_by_role("img", name="QR code for your authenticator app").is_visible()
    page.get_by_label("2. Enter the 6-digit code it shows").fill(_next_code(key))
    page.get_by_role("button", name="Turn on two-factor").click()
    page.get_by_role("heading", name="Save your recovery codes").wait_for()
    assert page.get_by_role("list", name="Recovery codes").locator("li").count() == 10
    page.get_by_label("I've saved my recovery codes").check()
    page.get_by_role("button", name="Continue").click()
    return key
