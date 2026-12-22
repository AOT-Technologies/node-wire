# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground sign-in: passwords, the bootstrap admin, sessions, throttling, the gate in front of
every route (``/v1`` included), same-origin writes, the Admin API's guards, and the deployed
entry point refusing to serve without the gate."""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from playground import auth, crypto  # noqa: E402
from playground.api.data import Database  # noqa: E402
from playground.auth import bootstrap, passwords, permissions, totp  # noqa: E402
from playground.auth import middleware as middleware_mod  # noqa: E402
from playground.auth import store as store_mod  # noqa: E402
from playground.auth.middleware import COOKIE_NAME, is_open, same_origin  # noqa: E402

PREFIX = "/playground/api"
ADMIN_PW = "correct horse battery"
HTTPS = "https://testserver"
SAME = {"Origin": HTTPS}


# ---- passwords ----------------------------------------------------------------------------


def test_scrypt_round_trip_and_format() -> None:
    h = passwords.hash_password("a long passphrase")
    assert h.startswith(f"scrypt${passwords.LOG2_N}$8$1$") and passwords.is_hash(h)
    assert passwords.verify_password("a long passphrase", h)
    assert not passwords.verify_password("a long passphrasE", h)
    assert passwords.hash_password("a long passphrase") != h  # salted


@pytest.mark.parametrize(
    "stored",
    ["", "plain", "scrypt$15$8$1$!!$!!", "scrypt$40$8$1$AAAA$AAAA", "bcrypt$x$y$z$a$b"],
)
def test_malformed_hashes_never_verify(stored: str) -> None:
    assert not passwords.verify_password("anything", stored)


def test_password_policy() -> None:
    assert passwords.policy_problem("short") is not None
    assert passwords.policy_problem("aaaaaaaaaaaaaaaa") is not None
    assert passwords.policy_problem("administrator", "Administrator") is not None
    assert passwords.policy_problem("x" * 300) is not None
    assert passwords.policy_problem(ADMIN_PW, "admin") is None


# ---- app under test -----------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    pw = tmp_path / "secrets" / "admin_password"
    pw.parent.mkdir()
    pw.write_text(ADMIN_PW + "\n")
    monkeypatch.setenv(bootstrap.PASSWORD_FILE_ENV, str(pw))
    monkeypatch.delenv(bootstrap.USERNAME_ENV, raising=False)
    monkeypatch.delenv(bootstrap.RESET_ENV, raising=False)
    monkeypatch.delenv("NW_REST_TRUSTED_PROXY_HOPS", raising=False)
    # Two-factor secrets are sealed with the master key: a throwaway local one per test.
    monkeypatch.setenv("NW_PLAYGROUND_SECRETS_DIR", str(tmp_path / "keys"))
    monkeypatch.delenv(crypto.MASTER_KEY_FILE_ENV, raising=False)
    monkeypatch.delenv("NW_PLAYGROUND_MODE", raising=False)
    crypto.reset()
    yield tmp_path
    crypto.reset()


def make_app(root: Path, clock: Clock | None = None) -> tuple[FastAPI, auth.AuthStore]:
    db = Database(root / "data")
    app = FastAPI()

    @app.on_event("startup")
    async def open_db() -> None:
        await asyncio.to_thread(db.open)

    async def status() -> dict[str, Any]:
        return {"loaded": True, "fingerprint": "abc"}

    @app.get("/v1/tenants")
    async def tenants() -> dict[str, Any]:
        return {"tenants": ["acme"]}

    @app.post("/v1/connectors/x/configs")
    async def save_config() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    store = auth.install(
        app, db, prefix=PREFIX, mode_getter=lambda: "deployed", status_getter=status
    )

    @app.get("/playground/{rest:path}")  # the static app shell; after the API routes
    async def shell(rest: str) -> dict[str, Any]:
        return {"shell": rest}

    store.clock = clock or Clock()
    return app, store


@pytest.fixture()
def client(env: Path) -> Iterator[TestClient]:
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        yield c


def password_login(
    c: TestClient, username: str = "admin", password: str = ADMIN_PW, **kw: Any
) -> Any:
    """Only the password step: leaves a half-open session (stage mfa or enroll)."""
    return c.post(
        f"{PREFIX}/auth/login",
        json={"username": username, "password": password},
        headers=SAME,
        **kw,
    )


# (database, username) -> the user's authenticator secret, and the last clock time a code was used
TOTP_SECRETS: dict[tuple[str, str], str] = {}
TOTP_USED_AT: dict[tuple[str, str], float] = {}


def _totp_key(c: TestClient, username: str) -> tuple[str, str]:
    store: auth.AuthStore = c.app.state.playground_auth  # type: ignore[attr-defined]
    return str(store.db.path), username.lower()


def current_code(c: TestClient, username: str) -> str:
    """A fresh code for ``username``, after moving the clock past the last one used (no replay)."""
    store: auth.AuthStore = c.app.state.playground_auth  # type: ignore[attr-defined]
    key = _totp_key(c, username)
    clock = store.clock
    assert isinstance(clock, Clock)
    clock.now = max(clock.now, TOTP_USED_AT.get(key, 0) + totp.STEP_SECONDS + 1)
    TOTP_USED_AT[key] = clock.now
    return totp.code_at(TOTP_SECRETS[key], totp.step_at(clock.now))


def login(c: TestClient, username: str = "admin", password: str = ADMIN_PW, **kw: Any) -> Any:
    """A full sign-in: password, then two-factor (set up on first sign-in). Returns the last
    response; a refused password step comes back as it is."""
    r = password_login(c, username, password, **kw)
    if r.status_code != 200:
        return r
    stage = r.json()["user"]["stage"]
    key = _totp_key(c, username)
    if stage == "enroll":
        setup = c.post(f"{PREFIX}/auth/totp/setup", headers=SAME)
        assert setup.status_code == 200, setup.text
        TOTP_SECRETS[key] = setup.json()["secret"]
        TOTP_USED_AT.pop(key, None)
        return c.post(
            f"{PREFIX}/auth/totp/enable", json={"code": current_code(c, username)}, headers=SAME
        )
    assert stage == "mfa", stage
    return c.post(
        f"{PREFIX}/auth/totp/verify", json={"code": current_code(c, username)}, headers=SAME
    )


def add_user(
    c: TestClient, username: str, role: str = "user", password: str = "temporary pass 1"
) -> dict:
    r = c.post(
        f"{PREFIX}/admin/users",
        json={"username": username, "role": role, "password": password},
        headers=SAME,
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---- the gate -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/health", True),
        ("GET", "/ready", True),
        ("GET", "/playground/", True),
        ("GET", "/playground/assets/app.js", True),
        ("GET", "/playground/circuits/abc", True),
        ("HEAD", "/playground/", True),
        ("POST", "/playground/api/auth/login", True),
        ("GET", "/playground/api/auth/me", True),
        ("GET", "/playground/api/models", False),
        ("POST", "/playground/circuits", False),
        ("GET", "/v1/tenants", False),
        ("GET", "/docs", False),
        ("GET", "/openapi.json", False),
        ("POST", "/mcp", False),
        ("POST", "/playground/api/auth/logout", False),
    ],
)
def test_open_paths(method: str, path: str, expected: bool) -> None:
    assert is_open(method, path) is expected


def test_everything_needs_a_session(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/playground/connectors").status_code == 200
    for path in ("/v1/tenants", f"{PREFIX}/admin/users", "/openapi.json", "/docs"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error_code"] == "AUTH_REQUIRED"
    r = client.post("/v1/connectors/x/configs", headers=SAME)
    assert r.status_code == 401
    me = client.get(f"{PREFIX}/auth/me").json()
    assert me == {"auth_required": True, "user": None, "mode": "deployed"}


def test_login_sets_a_strict_cookie_and_unlocks_v1(client: TestClient) -> None:
    r = login(client)
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attr.lower() in cookie.lower()
    assert r.json()["user"]["role"] == "admin"
    assert client.get("/v1/tenants").json() == {"tenants": ["acme"]}
    assert client.post("/v1/connectors/x/configs", headers=SAME).status_code == 200


def test_session_id_is_stored_hashed(client: TestClient) -> None:
    login(client)
    token = client.cookies.get(COOKIE_NAME)
    app_store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    rows = app_store.db.read_sync(
        lambda c: c.execute("SELECT id_hash FROM auth_sessions").fetchall()
    )
    assert token and all(token not in r[0] for r in rows)
    assert store_mod.hash_token(token) in {r[0] for r in rows}


def test_wrong_password_and_unknown_user_look_the_same(client: TestClient) -> None:
    a = login(client, password="wrong password!!")
    b = login(client, username="nobody", password="wrong password!!")
    assert a.status_code == b.status_code == 401
    assert a.json()["message"] == b.json()["message"] == "Wrong username or password."
    assert COOKIE_NAME not in client.cookies


def test_cross_site_writes_are_refused(client: TestClient) -> None:
    login(client)
    evil = {"Origin": "https://evil.example"}
    assert client.post("/v1/connectors/x/configs", headers=evil).status_code == 403
    r = client.post("/v1/connectors/x/configs", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and r.json()["error_code"] == "PLAYGROUND_ORIGIN_REJECTED"
    # Login CSRF too.
    r = client.post(
        f"{PREFIX}/auth/login", json={"username": "admin", "password": ADMIN_PW}, headers=evil
    )
    assert r.status_code == 403


def test_same_origin_rules() -> None:
    assert same_origin("GET", {"origin": "https://evil"})
    assert same_origin("POST", {"origin": "https://a.example", "host": "a.example"})
    assert same_origin(
        "POST", {"origin": "https://a.example", "x-forwarded-host": "a.example", "host": "app:8000"}
    )
    assert not same_origin("POST", {"origin": "null"})
    assert not same_origin("POST", {"sec-fetch-site": "same-site"})


def test_security_headers(client: TestClient) -> None:
    page = client.get("/playground/")
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "max-age" in page.headers["strict-transport-security"]
    api = client.get(f"{PREFIX}/auth/me")
    assert api.headers["cache-control"] == "no-store"
    assert "content-security-policy" not in api.headers


def test_logout_ends_the_session(client: TestClient) -> None:
    login(client)
    token = client.cookies.get(COOKIE_NAME)
    assert client.post(f"{PREFIX}/auth/logout", headers=SAME).status_code == 200
    client.cookies.set(COOKIE_NAME, token or "", domain="testserver")
    assert client.get("/v1/tenants").status_code == 401


def test_garbage_cookies_are_ignored(client: TestClient) -> None:
    client.cookies.set(COOKIE_NAME, "x" * 500, domain="testserver")
    assert client.get("/v1/tenants").status_code == 401
    r = client.get("/v1/tenants", headers={"Cookie": 'a="b; ' + COOKIE_NAME + "=\x00"})
    assert r.status_code == 401


# ---- sessions expire ----------------------------------------------------------------------


def test_idle_and_absolute_expiry(env: Path) -> None:
    clock = Clock()
    app, _ = make_app(env, clock)
    with TestClient(app, base_url=HTTPS) as c:
        login(c)
        clock.now += store_mod.SESSION_IDLE_SECONDS - 10
        assert c.get("/v1/tenants").status_code == 200  # touched: idle timer restarts
        clock.now += store_mod.SESSION_IDLE_SECONDS - 10
        assert c.get("/v1/tenants").status_code == 200
        clock.now += store_mod.SESSION_IDLE_SECONDS + 1
        assert c.get("/v1/tenants").status_code == 401
        login(c)
        for _ in range(30):  # active all week
            clock.now += 6 * 3600
            if c.get("/v1/tenants").status_code == 401:
                break
        assert clock.now - 1_000_000.0 >= store_mod.SESSION_ABSOLUTE_SECONDS


# ---- throttling ---------------------------------------------------------------------------


def test_lockout_after_repeated_failures_then_recovery(env: Path) -> None:
    clock = Clock()
    app, _ = make_app(env, clock)
    with TestClient(app, base_url=HTTPS) as c:
        for _ in range(store_mod.LIMIT_USER_IP):
            assert login(c, password="wrong password!!").status_code == 401
        r = login(c)  # right password, but locked
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
        clock.now += store_mod.LOCK_SECONDS + 1
        assert login(c).status_code == 200


def test_lockout_is_per_ip_not_global(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_REST_TRUSTED_PROXY_HOPS", "1")
    app, _ = make_app(env, Clock())
    with TestClient(app, base_url=HTTPS) as c:
        attacker = {**SAME, "X-Forwarded-For": "203.0.113.9"}
        for _ in range(store_mod.LIMIT_USER_IP):
            c.post(
                f"{PREFIX}/auth/login",
                json={"username": "admin", "password": "wrong password!!"},
                headers=attacker,
            )
        r = c.post(
            f"{PREFIX}/auth/login",
            json={"username": "admin", "password": ADMIN_PW},
            headers={**SAME, "X-Forwarded-For": "198.51.100.7"},
        )
        assert r.status_code == 200, "the attacker must not lock the admin out everywhere"


def test_a_burst_of_parallel_password_guesses_is_bounded(env: Path) -> None:
    """Every guess is counted before it is checked: parallel ones can't all slip past the lock."""
    app, store = make_app(env, Clock())
    with TestClient(app, base_url=HTTPS) as c:

        async def burst() -> list[Any]:
            return await asyncio.gather(
                *(
                    store.login("admin", "wrong password!!", ip="203.0.113.9")
                    for _ in range(3 * store_mod.LIMIT_USER_IP)
                ),
                return_exceptions=True,
            )

        results = c.portal.call(burst)
    assert all(isinstance(r, auth.AuthError) for r in results), results
    statuses = [r.status for r in results]
    assert statuses.count(401) == store_mod.LIMIT_USER_IP, statuses
    assert statuses.count(429) == 2 * store_mod.LIMIT_USER_IP


def test_a_burst_of_parallel_code_guesses_is_bounded(client: TestClient) -> None:
    login(client)  # sets two-factor up
    client.cookies.clear()
    password_login(client)
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    principal = client.portal.call(store.principal_for, client.cookies.get(COOKIE_NAME))
    assert principal is not None and principal.stage == "mfa"

    async def burst() -> list[Any]:
        return await asyncio.gather(
            *(
                store.totp_verify(principal, "000000", ip="203.0.113.9")
                for _ in range(4 * store_mod.MFA_ATTEMPTS)
            ),
            return_exceptions=True,
        )

    results = client.portal.call(burst)
    assert all(isinstance(r, auth.AuthError) for r in results), results
    codes = [r.code for r in results]
    assert codes.count("AUTH_INVALID_CODE") == store_mod.MFA_ATTEMPTS, codes
    assert set(codes) == {"AUTH_INVALID_CODE", "AUTH_REQUIRED"}
    assert client.get("/v1/tenants").status_code == 401, "the half-open session is over"


def test_a_right_code_after_the_session_ended_opens_nothing(client: TestClient) -> None:
    login(client)
    client.cookies.clear()
    password_login(client)
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    principal = client.portal.call(store.principal_for, client.cookies.get(COOKIE_NAME))
    r = client.post(f"{PREFIX}/auth/totp/verify", json={"code": "000000"}, headers=SAME)
    assert r.status_code == 401
    # A parallel wrong guess ended the session while this right code was being checked.
    store.db.write_sync(
        lambda c: c.execute("DELETE FROM auth_sessions WHERE id_hash=?", (principal.session_hash,))
    )
    code = current_code(client, "admin")
    with pytest.raises(auth.AuthError) as err:
        client.portal.call(lambda: store.totp_verify(principal, code, ip="testclient"))
    assert err.value.code == "AUTH_REQUIRED"
    failures = store.db.read_sync(
        lambda c: c.execute(
            "SELECT failures FROM auth_throttle WHERE key='user-ip:admin|testclient'"
        ).fetchone()[0]
    )
    assert failures >= 1, "the counters weren't cleared by a sign-in that didn't happen"
    password_login(client)
    r = client.post(f"{PREFIX}/auth/totp/verify", json={"code": code}, headers=SAME)
    assert r.status_code == 200, "the code wasn't used up either"


def test_successful_checks_dont_count_as_failures(client: TestClient) -> None:
    login(client)
    for _ in range(store_mod.LIMIT_USER_IP + 2):
        client.cookies.clear()
        assert password_login(client).status_code == 200
    client.cookies.clear()
    assert login(client).status_code == 200
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    rows = store.db.read_sync(
        lambda c: c.execute("SELECT failures, locked_until FROM auth_throttle").fetchall()
    )
    assert all(r["failures"] == 0 and r["locked_until"] == 0 for r in rows), [dict(r) for r in rows]


def test_warns_once_when_requests_come_through_an_untrusted_proxy(
    client: TestClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(middleware_mod, "_warned_untrusted_proxy", False)
    with caplog.at_level("WARNING", logger="playground.auth"):
        for _ in range(2):
            client.post(
                f"{PREFIX}/auth/login",
                json={"username": "admin", "password": "wrong password!!"},
                headers={**SAME, "X-Forwarded-For": "203.0.113.9"},
            )
    warned = [r for r in caplog.records if "NW_REST_TRUSTED_PROXY_HOPS" in r.getMessage()]
    assert len(warned) == 1


def test_compose_trusts_one_proxy_by_default() -> None:
    compose = (Path(__file__).resolve().parents[1] / "docker/playground/compose.yaml").read_text()
    assert "NW_REST_TRUSTED_PROXY_HOPS=${NW_REST_TRUSTED_PROXY_HOPS:-1}" in compose


# ---- shared settings need an admin --------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "needed"),
    [
        ("POST", "/v1/connectors/x/configs", True),
        ("PUT", "/v1/connectors/x/secrets", True),
        ("DELETE", "/v1/connectors/x/configs/a", True),
        ("PUT", "/v1/tenants/acme/enabled", True),
        ("POST", "/v1/config/init", True),
        ("GET", "/v1/tenants", False),
        ("POST", "/playground/api/tenants", True),
        ("DELETE", "/playground/api/tenants/acme", True),
        ("POST", "/playground/api/local-models", True),
        ("POST", "/playground/api/local-models/discover", True),
        ("PATCH", "/playground/api/local-models/p1", True),
        ("PATCH", "/playground/api/cli/claude", True),
        ("GET", "/playground/api/local-models", False),
        ("POST", "/playground/api/tenantsx", False),
        ("POST", "/playground/api/connectors/x/actions/a/run", False),
        ("POST", "/connectors/x/do_thing", False),
        ("POST", "/playground/api/chats", False),
    ],
)
def test_which_writes_need_manage_settings(method: str, path: str, needed: bool) -> None:
    assert (permissions.required_for(method, path) == permissions.MANAGE_SETTINGS) is needed


def test_only_admins_change_shared_settings(client: TestClient) -> None:
    login(client)
    add_user(client, "dana")
    with TestClient(client.app, base_url=HTTPS) as dana:
        login(dana, "dana", "temporary pass 1")
        r = dana.post(
            f"{PREFIX}/auth/password",
            json={"current_password": "temporary pass 1", "new_password": "dana's own passphrase"},
            headers=SAME,
        )
        assert r.status_code == 200
        me = dana.get(f"{PREFIX}/auth/me").json()["user"]
        assert permissions.MANAGE_SETTINGS not in me["permissions"]
        assert dana.get("/v1/tenants").status_code == 200, "reading is fine"
        for path in ("/v1/connectors/x/configs", f"{PREFIX}/local-models", f"{PREFIX}/tenants"):
            r = dana.post(path, json={}, headers=SAME)
            assert r.status_code == 403 and r.json()["error_code"] == "AUTH_FORBIDDEN", path
    assert client.post("/v1/connectors/x/configs", json={}, headers=SAME).status_code == 200


# ---- bootstrap ----------------------------------------------------------------------------


def test_bootstrap_needs_the_password_file(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(bootstrap.PASSWORD_FILE_ENV, str(env / "missing"))
    app, _ = make_app(env)
    with pytest.raises(bootstrap.BootstrapError, match="No users yet"):
        with TestClient(app, base_url=HTTPS):
            pass


def test_bootstrap_refuses_a_weak_password(env: Path) -> None:
    (env / "secrets" / "admin_password").write_text("password")
    app, _ = make_app(env)
    with pytest.raises(bootstrap.BootstrapError, match="too weak"):
        with TestClient(app, base_url=HTTPS):
            pass


def test_bootstrap_accepts_a_hash_and_ignores_the_file_later(env: Path) -> None:
    (env / "secrets" / "admin_password").write_text(passwords.hash_password("hashed pass phrase"))
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert login(c, password="hashed pass phrase").status_code == 200
    (env / "secrets" / "admin_password").write_text("another long password")
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert login(c, password="another long password").status_code == 401
        assert login(c, password="hashed pass phrase").status_code == 200


def test_admin_reset_flag_recovers_access(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        login(c)
        add_user(c, "second", role="admin")
    (env / "secrets" / "admin_password").write_text("brand new admin pass")
    monkeypatch.setenv(bootstrap.RESET_ENV, "true")
    app, store = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert login(c, password="brand new admin pass").status_code == 200
        assert any(
            e["action"] == "admin.reset" for e in c.get(f"{PREFIX}/admin/audit").json()["events"]
        )


# ---- admin API ----------------------------------------------------------------------------


def test_user_lifecycle(client: TestClient) -> None:
    login(client)
    created = add_user(client, "dana")
    assert created["must_change_password"] and created["role"] == "user"
    assert (
        client.post(
            f"{PREFIX}/admin/users",
            json={"username": "DANA", "password": "temporary pass 1"},
            headers=SAME,
        ).status_code
        == 409
    )
    users = client.get(f"{PREFIX}/admin/users").json()
    assert {u["username"] for u in users["users"]} == {"admin", "dana"}
    assert "password_hash" not in str(users)

    with TestClient(client.app, base_url=HTTPS) as dana:
        assert login(dana, "dana", "temporary pass 1").json()["user"]["must_change_password"]
        r = dana.get("/v1/tenants")
        assert r.status_code == 403 and r.json()["error_code"] == "AUTH_PASSWORD_CHANGE_REQUIRED"
        old = dana.cookies.get(COOKIE_NAME)
        r = dana.post(
            f"{PREFIX}/auth/password",
            json={"current_password": "temporary pass 1", "new_password": "dana's own passphrase"},
            headers=SAME,
        )
        assert r.status_code == 200 and not r.json()["user"]["must_change_password"]
        assert dana.cookies.get(COOKIE_NAME) != old, "session id rotates on password change"
        assert dana.get("/v1/tenants").status_code == 200
        assert dana.get(f"{PREFIX}/admin/users").status_code == 403

        # Disabling ends dana's sessions at once.
        r = client.patch(
            f"{PREFIX}/admin/users/{created['id']}", json={"disabled": True}, headers=SAME
        )
        assert r.status_code == 200 and r.json()["disabled"]
        assert dana.get("/v1/tenants").status_code == 401
        assert login(dana, "dana", "dana's own passphrase").status_code == 401

        client.patch(
            f"{PREFIX}/admin/users/{created['id']}", json={"disabled": False}, headers=SAME
        )
        r = client.post(
            f"{PREFIX}/admin/users/{created['id']}/reset-password",
            json={"password": "reset by admin 22"},
            headers=SAME,
        )
        assert r.status_code == 200 and r.json()["must_change_password"]
        assert login(dana, "dana", "reset by admin 22").status_code == 200

    deleted = client.delete(f"{PREFIX}/admin/users/{created['id']}", headers=SAME)

    assert deleted.status_code == 204
    actions = [e["action"] for e in client.get(f"{PREFIX}/admin/audit").json()["events"]]
    for action in (
        "user.create",
        "user.update",
        "password.reset",
        "password.change",
        "user.delete",
    ):
        assert action in actions


def test_last_admin_and_self_guards(client: TestClient) -> None:
    me = login(client).json()["user"]
    uid = me["id"]
    for body in ({"disabled": True}, {"role": "user"}):
        r = client.patch(f"{PREFIX}/admin/users/{uid}", json=body, headers=SAME)
        assert r.status_code == 409, body
    deleted = client.delete(f"{PREFIX}/admin/users/{uid}", headers=SAME)
    assert deleted.status_code == 409
    r = client.post(
        f"{PREFIX}/admin/users/{uid}/reset-password", json={"password": "x" * 20}, headers=SAME
    )
    assert r.status_code == 400

    other = add_user(client, "boss", role="admin")
    # Two admins: demoting the other is fine; then they're no longer an admin to protect.
    assert (
        client.patch(
            f"{PREFIX}/admin/users/{other['id']}", json={"role": "user"}, headers=SAME
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "body",
    [
        {"username": "a", "password": "temporary pass 1"},
        {"username": "bad name", "password": "temporary pass 1"},
        {"username": "ok_name", "password": "short"},
        {"username": "ok_name", "password": "temporary pass 1", "role": "root"},
        {"username": 5, "password": "temporary pass 1"},
    ],
)
def test_create_user_validation(client: TestClient, body: dict) -> None:
    login(client)
    assert client.post(f"{PREFIX}/admin/users", json=body, headers=SAME).status_code == 400


def test_security_view(client: TestClient) -> None:
    login(client)
    s = client.get(f"{PREFIX}/admin/security").json()
    assert s["key"]["fingerprint"] == "abc" and s["users"] == 1 and s["sessions"] == 1


def test_wrong_current_password_is_refused(client: TestClient) -> None:
    login(client)
    r = client.post(
        f"{PREFIX}/auth/password",
        json={"current_password": "not it at all", "new_password": "a whole new phrase"},
        headers=SAME,
    )
    assert r.status_code == 400


def test_wrong_current_passwords_end_the_session(client: TestClient) -> None:
    login(client)
    wrong = {"current_password": "not it at all", "new_password": "a whole new phrase"}
    for _ in range(store_mod.MFA_ATTEMPTS - 1):
        r = client.post(f"{PREFIX}/auth/password", json=wrong, headers=SAME)
        assert r.status_code == 400 and r.json()["error_code"] == "AUTH_INVALID_CREDENTIALS"
    r = client.post(f"{PREFIX}/auth/password", json=wrong, headers=SAME)
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH_REQUIRED"
    assert client.get("/v1/tenants").status_code == 401
    right = {"current_password": ADMIN_PW, "new_password": "a whole new phrase"}
    assert client.post(f"{PREFIX}/auth/password", json=right, headers=SAME).status_code == 401


def test_wrong_current_passwords_count_against_the_sign_in_throttle(client: TestClient) -> None:
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    login(client)
    wrong = {"current_password": "not it at all", "new_password": "a whole new phrase"}
    client.post(f"{PREFIX}/auth/password", json=wrong, headers=SAME)
    failures = store.db.read_sync(
        lambda c: c.execute(
            "SELECT failures FROM auth_throttle WHERE key LIKE 'user-ip:admin|%'"
        ).fetchone()[0]
    )
    assert failures == 1


# ---- the deployed entry point -------------------------------------------------------------


def _serve_check(tmp_path: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("NW_PLAYGROUND_", "NW_REST_", "NW_LOCAL_SECRET", "NW_ALLOW_LOCAL"))
    }
    env.update(
        {
            "NW_PLAYGROUND_DATA_DIR": str(tmp_path / "data"),
            "NW_TENANTS_PATH": str(tmp_path / "tenants.yaml"),
            "NW_MULTITENANCY_ENABLED": "true",
            **extra,
        }
    )
    code = (
        "import sys; sys.path.insert(0, '.');"
        "from playground import serve; serve.prepare_env(); app = serve.load_app();"
        "print('GATE', type(app.state.playground_auth).__name__)"
    )
    return subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True, text=True, timeout=120
    )


def test_serve_refuses_without_a_master_key(tmp_path: Path) -> None:
    out = _serve_check(tmp_path, NW_PLAYGROUND_MASTER_KEY_FILE=str(tmp_path / "missing"))
    assert out.returncode != 0
    assert "No master key" in out.stderr


def test_serve_installs_the_gate(tmp_path: Path) -> None:
    key = tmp_path / "keys" / "master"
    key.parent.mkdir()
    key.write_bytes(base64.b64encode(os.urandom(32)))
    key.chmod(0o400)
    out = _serve_check(
        tmp_path, NW_PLAYGROUND_MASTER_KEY_FILE=str(key), NW_REST_API_KEY="would-block-mount"
    )
    assert out.returncode == 0, out.stderr[-2000:]
    assert "GATE AuthStore" in out.stdout


def test_old_cost_hashes_are_upgraded_at_sign_in(env: Path) -> None:
    import base64 as b64
    import hashlib

    salt = b"0123456789abcdef"
    weak = hashlib.scrypt(
        ADMIN_PW.encode(), salt=salt, n=1 << 15, r=8, p=1, dklen=32, maxmem=1 << 26
    )
    old = f"scrypt$15$8$1${b64.b64encode(salt).decode()}${b64.b64encode(weak).decode()}"
    (env / "secrets" / "admin_password").write_text(old)
    app, store = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert login(c).status_code == 200
        stored = store.db.read_sync(
            lambda conn: conn.execute("SELECT password_hash FROM auth_users").fetchone()[0]
        )
        assert stored.startswith(f"scrypt${passwords.LOG2_N}$") and not passwords.needs_rehash(
            stored
        )
        assert login(c).status_code == 200


# ---- two-factor ---------------------------------------------------------------------------


def test_totp_matches_rfc_6238_vectors() -> None:
    secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
    # RFC 6238 Appendix B (SHA-1), last 6 of the 8 digits
    assert totp.code_at(secret, totp.step_at(59)) == "287082"
    assert totp.code_at(secret, totp.step_at(1111111109)) == "081804"
    assert totp.code_at(secret, totp.step_at(2000000000)) == "279037"
    now = 1111111109
    assert totp.match(secret, "081804", now=now) == totp.step_at(now)
    assert totp.match(secret, "081 804", now=now + 30) == totp.step_at(now)  # one step late: ok
    assert totp.match(secret, "081804", now=now + 90) is None  # too late
    assert totp.match(secret, "081804", now=now, after_step=totp.step_at(now)) is None  # replay
    assert totp.match(secret, "abcdef", now=now) is None


def test_password_alone_opens_nothing(client: TestClient) -> None:
    first = password_login(client)
    assert first.json()["user"]["stage"] == "enroll" and first.json()["user"]["permissions"] == []
    r = client.get("/v1/tenants")
    assert r.status_code == 403 and r.json()["error_code"] == "AUTH_TWO_FACTOR_SETUP_REQUIRED"
    assert client.get(f"{PREFIX}/admin/users").status_code == 403
    assert login(client).status_code == 200  # (re-signs in and sets up)
    client.cookies.clear()
    half = password_login(client)
    assert half.json()["user"]["stage"] == "mfa"
    r = client.get("/v1/tenants")
    assert r.status_code == 403 and r.json()["error_code"] == "AUTH_SECOND_FACTOR_REQUIRED"
    assert client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).status_code == 403


def test_enrolment_issues_recovery_codes_and_rotates_the_session(client: TestClient) -> None:
    password_login(client)
    half_token = client.cookies.get(COOKIE_NAME)
    a = client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).json()
    b = client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).json()
    assert a["secret"] != b["secret"] and b["otpauth_uri"].startswith("otpauth://totp/")
    assert "issuer=node-wire+Playground" in b["otpauth_uri"]
    wrong = client.post(f"{PREFIX}/auth/totp/enable", json={"code": "000000"}, headers=SAME)
    assert wrong.status_code == 400
    old_secret = totp.code_at(a["secret"], totp.step_at(client.app.state.playground_auth.clock()))  # type: ignore[attr-defined]
    r = client.post(f"{PREFIX}/auth/totp/enable", json={"code": old_secret}, headers=SAME)
    assert r.status_code == 400, "only the latest pending secret counts"
    TOTP_SECRETS[_totp_key(client, "admin")] = b["secret"]
    r = client.post(
        f"{PREFIX}/auth/totp/enable", json={"code": current_code(client, "admin")}, headers=SAME
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["stage"] == "full" and body["user"]["totp_enabled"]
    assert len(body["recovery_codes"]) == 10 and len(set(body["recovery_codes"])) == 10
    assert client.cookies.get(COOKIE_NAME) != half_token
    assert client.get("/v1/tenants").status_code == 200
    assert client.get(f"{PREFIX}/auth/totp").json() == {"enabled": True, "recovery_codes_left": 10}


def test_the_secret_is_stored_encrypted(client: TestClient) -> None:
    login(client)
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    stored = store.db.read_sync(
        lambda c: c.execute("SELECT totp_secret_enc FROM auth_users").fetchone()[0]
    )
    secret = TOTP_SECRETS[_totp_key(client, "admin")]
    assert stored.startswith("v1.") and secret not in stored


def test_a_code_works_once(client: TestClient) -> None:
    login(client)
    client.cookies.clear()
    key = _totp_key(client, "admin")
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    used = totp.code_at(TOTP_SECRETS[key], totp.step_at(store.clock()))
    password_login(client)
    r = client.post(f"{PREFIX}/auth/totp/verify", json={"code": used}, headers=SAME)
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH_INVALID_CODE"


def test_wrong_codes_end_the_half_open_session(client: TestClient) -> None:
    login(client)
    client.cookies.clear()
    password_login(client)
    for _ in range(store_mod.MFA_ATTEMPTS):
        r = client.post(f"{PREFIX}/auth/totp/verify", json={"code": "000000"}, headers=SAME)
        assert r.status_code == 401
    r = client.post(
        f"{PREFIX}/auth/totp/verify", json={"code": current_code(client, "admin")}, headers=SAME
    )
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH_REQUIRED"


def test_a_known_password_doesnt_reset_the_code_throttle(env: Path) -> None:
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        login(c)
        c.cookies.clear()
        guesses = 0
        throttled = False
        for _ in range(4):  # sign in again and again with the right password, guessing codes
            if password_login(c).status_code == 429:
                throttled = True
                break
            for _ in range(store_mod.MFA_ATTEMPTS):
                r = c.post(f"{PREFIX}/auth/totp/verify", json={"code": "000000"}, headers=SAME)
                guesses += 1
                if r.status_code == 429:
                    throttled = True
                    break
            if throttled:
                break
        assert throttled and guesses <= store_mod.LIMIT_USER_IP + 1, guesses


def test_recovery_codes_work_once_and_can_be_replaced(client: TestClient) -> None:
    password_login(client)
    setup = client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).json()
    TOTP_SECRETS[_totp_key(client, "admin")] = setup["secret"]
    codes = client.post(
        f"{PREFIX}/auth/totp/enable", json={"code": current_code(client, "admin")}, headers=SAME
    ).json()["recovery_codes"]
    client.cookies.clear()
    password_login(client)
    r = client.post(f"{PREFIX}/auth/totp/verify", json={"code": codes[0].upper()}, headers=SAME)
    assert r.status_code == 200 and r.json()["user"]["stage"] == "full"
    assert client.get(f"{PREFIX}/auth/totp").json()["recovery_codes_left"] == 9
    client.cookies.clear()
    password_login(client)
    assert (
        client.post(f"{PREFIX}/auth/totp/verify", json={"code": codes[0]}, headers=SAME).status_code
        == 401
    )
    assert (
        client.post(f"{PREFIX}/auth/totp/verify", json={"code": codes[1]}, headers=SAME).status_code
        == 200
    )
    refused = client.post(
        f"{PREFIX}/auth/totp/recovery-codes", json={"code": "000000"}, headers=SAME
    )
    assert refused.status_code == 400
    fresh = client.post(
        f"{PREFIX}/auth/totp/recovery-codes",
        json={"code": current_code(client, "admin")},
        headers=SAME,
    ).json()["recovery_codes"]
    assert len(fresh) == 10 and not set(fresh) & set(codes)
    client.cookies.clear()
    password_login(client)
    assert (
        client.post(f"{PREFIX}/auth/totp/verify", json={"code": codes[2]}, headers=SAME).status_code
        == 401
    )


def _race_once(
    store: auth.AuthStore, monkeypatch: pytest.MonkeyPatch, sql: str, *args: Any
) -> None:
    """The next write finds ``sql`` already done, as if a concurrent request had just won."""
    original = store.db.write

    async def write(fn: Any) -> Any:
        monkeypatch.setattr(store.db, "write", original)

        def raced(c: Any) -> Any:
            c.execute(sql, args)
            return fn(c)

        return await original(raced)

    monkeypatch.setattr(store.db, "write", write)


def test_a_replayed_code_cant_replace_recovery_codes_twice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    password_login(client)
    setup = client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).json()
    TOTP_SECRETS[_totp_key(client, "admin")] = setup["secret"]
    codes = client.post(
        f"{PREFIX}/auth/totp/enable", json={"code": current_code(client, "admin")}, headers=SAME
    ).json()["recovery_codes"]
    code = current_code(client, "admin")
    _race_once(
        store,
        monkeypatch,
        "UPDATE auth_users SET totp_last_step=?",
        totp.step_at(store.clock()),
    )
    r = client.post(f"{PREFIX}/auth/totp/recovery-codes", json={"code": code}, headers=SAME)
    assert r.status_code == 400 and r.json()["error_code"] == "AUTH_INVALID_CODE"
    client.cookies.clear()
    password_login(client)
    assert (
        client.post(f"{PREFIX}/auth/totp/verify", json={"code": codes[0]}, headers=SAME).status_code
        == 200
    ), "the recovery codes handed out at enrolment still work"


def test_wrong_codes_for_new_recovery_codes_end_the_session(client: TestClient) -> None:
    login(client)
    for _ in range(store_mod.MFA_ATTEMPTS - 1):
        r = client.post(f"{PREFIX}/auth/totp/recovery-codes", json={"code": "000000"}, headers=SAME)
        assert r.status_code == 400
    r = client.post(f"{PREFIX}/auth/totp/recovery-codes", json={"code": "000000"}, headers=SAME)
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH_REQUIRED"
    assert client.get("/v1/tenants").status_code == 401


def test_a_second_concurrent_enable_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: auth.AuthStore = client.app.state.playground_auth  # type: ignore[attr-defined]
    password_login(client)
    setup = client.post(f"{PREFIX}/auth/totp/setup", headers=SAME).json()
    TOTP_SECRETS[_totp_key(client, "admin")] = setup["secret"]
    code = current_code(client, "admin")
    _race_once(
        store,
        monkeypatch,
        "UPDATE auth_users SET totp_secret_enc=totp_pending_enc, totp_pending_enc=NULL",
    )
    r = client.post(f"{PREFIX}/auth/totp/enable", json={"code": code}, headers=SAME)
    assert r.status_code == 409
    issued = store.db.read_sync(
        lambda c: c.execute("SELECT COUNT(*) FROM auth_recovery_codes").fetchone()[0]
    )
    assert issued == 0, "the losing call must not replace the winner's recovery codes"
    assert client.get(f"{PREFIX}/auth/me").json()["user"]["stage"] == "enroll"


def test_admin_resets_another_users_two_factor(client: TestClient) -> None:
    login(client)
    me = client.get(f"{PREFIX}/auth/me").json()["user"]
    dana = add_user(client, "dana")
    with TestClient(client.app, base_url=HTTPS) as other:
        assert login(other, "dana", "temporary pass 1").status_code == 200
        other.post(
            f"{PREFIX}/auth/password",
            json={"current_password": "temporary pass 1", "new_password": "dana own passphrase"},
            headers=SAME,
        )
        assert other.get("/v1/tenants").status_code == 200
        assert (
            client.post(f"{PREFIX}/admin/users/{me['id']}/reset-2fa", headers=SAME).status_code
            == 409
        )
        r = client.post(f"{PREFIX}/admin/users/{dana['id']}/reset-2fa", headers=SAME)
        assert r.status_code == 200 and r.json()["totp_enabled"] is False
        assert other.get("/v1/tenants").status_code == 401  # signed out everywhere
        again = password_login(other, "dana", "dana own passphrase")
        assert again.json()["user"]["stage"] == "enroll"
    events = [e["action"] for e in client.get(f"{PREFIX}/admin/audit").json()["events"]]
    assert "2fa.reset" in events and "2fa.enable" in events


def test_half_open_sessions_expire_quickly(env: Path) -> None:
    clock = Clock()
    app, _ = make_app(env, clock)
    with TestClient(app, base_url=HTTPS) as c:
        login(c)
        c.cookies.clear()
        password_login(c)
        clock.now += store_mod.MFA_SESSION_SECONDS + 1
        r = c.post(
            f"{PREFIX}/auth/totp/verify", json={"code": current_code(c, "admin")}, headers=SAME
        )
        assert r.status_code == 401


def test_admin_reset_flag_clears_two_factor(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert login(c).status_code == 200
    monkeypatch.setenv(bootstrap.RESET_ENV, "true")
    app, _ = make_app(env)
    with TestClient(app, base_url=HTTPS) as c:
        assert password_login(c).json()["user"]["stage"] == "enroll"


# ---- admin export -------------------------------------------------------------------------


def export_app(env: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The auth test app plus the export route, with one provider whose API key is sealed."""
    from types import SimpleNamespace

    from fastapi import APIRouter

    from playground.api import export as export_mod

    key = env / "master_key"
    key.write_bytes(base64.b64encode(os.urandom(32)))
    key.chmod(0o400)
    monkeypatch.setenv(crypto.MASTER_KEY_FILE_ENV, str(key))
    monkeypatch.setenv("NW_PLAYGROUND_MODE", "deployed")
    crypto.reset()
    app, store = make_app(env)
    router = APIRouter(prefix=PREFIX)
    router.include_router(export_mod.build_router(SimpleNamespace(db=store.db)))
    app.include_router(router)
    return app


def seal_provider_key(c: TestClient, key: str = "sk-live-secret-123") -> None:
    from playground.api import vault

    store: auth.AuthStore = c.app.state.playground_auth  # type: ignore[attr-defined]
    store.db.write_sync(
        lambda conn: conn.execute(
            "INSERT INTO local_models (id, name, endpoint, created_at, api_key_enc)"
            " VALUES ('p1', 'prov', 'http://x', 'now', ?)",
            (vault.encrypt(key, provider_id="p1"),),
        )
    )


def test_admin_exports_the_database_with_keys_decrypted(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    with TestClient(export_app(env, monkeypatch), base_url=HTTPS) as c:
        assert login(c).status_code == 200
        seal_provider_key(c)
        r = c.post(f"{PREFIX}/admin/export", json={"password": ADMIN_PW}, headers=SAME)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        assert 'filename="node-wire-export-' in r.headers["content-disposition"]
        sql = r.text
        assert sql.startswith("-- node-wire playground export. CONTAINS PLAINTEXT SECRETS")
        assert "sk-live-secret-123" in sql and "api_key_plain" in sql and "api_key_enc" not in sql
        # No session ids, password hashes or two-factor secrets leave with it.
        assert "scrypt$" not in sql and COOKIE_NAME not in sql
        loaded = sqlite3.connect(":memory:")
        loaded.executescript(sql)
        assert loaded.execute("SELECT api_key_plain FROM local_models").fetchone() == (
            "sk-live-secret-123",
        )
        assert loaded.execute("SELECT COUNT(*) FROM auth_sessions").fetchone() == (0,)
        assert loaded.execute(
            "SELECT password_hash, totp_secret_enc FROM auth_users WHERE username='admin'"
        ).fetchone() == ("", None)
        # The live database is untouched and the export is audited.
        live = c.app.state.playground_auth.db  # type: ignore[attr-defined]
        assert live.read_sync(
            lambda x: x.execute("SELECT api_key_enc FROM local_models").fetchone()[0]
        )
        events = c.get(f"{PREFIX}/admin/audit").json()["events"]
        assert any(e["action"] == "admin.export" and e["ok"] for e in events)


def test_export_needs_admin_and_the_password(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(export_app(env, monkeypatch), base_url=HTTPS) as c:
        assert c.post(f"{PREFIX}/admin/export", json={}, headers=SAME).status_code == 401
        assert login(c).status_code == 200
        add_user(c, "plain-user")
        assert c.post(f"{PREFIX}/admin/export", json={}, headers=SAME).status_code == 400
        r = c.post(f"{PREFIX}/admin/export", json={"password": "wrong password!!"}, headers=SAME)
        assert r.status_code == 400 and "password is wrong" in r.json()["message"]
        events = c.get(f"{PREFIX}/admin/audit").json()["events"]
        assert any(e["action"] == "admin.export" and not e["ok"] for e in events)


def test_a_normal_user_cannot_export(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(export_app(env, monkeypatch), base_url=HTTPS) as admin:
        assert login(admin).status_code == 200
        add_user(admin, "plain-user", password="temporary pass 1")
        assert "admin:export" not in permissions.permissions_of("user")
        assert permissions.has("admin", permissions.EXPORT_DATA)
        # Sign the user in on a second client (password step is enough to hold a session).
        with TestClient(admin.app, base_url=HTTPS) as c:
            r = password_login(c, "plain-user", "temporary pass 1")
            assert r.status_code == 200
            r = c.post(f"{PREFIX}/admin/export", json={"password": "x"}, headers=SAME)
            assert r.status_code in (401, 403), r.text


def test_a_new_table_or_secret_column_must_be_reviewed_for_the_export(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export strips a fixed list of secrets. Adding a table, or a column that looks like a
    secret, fails here until someone decides what the export does with it (see export.py)."""
    import re

    with TestClient(export_app(env, monkeypatch), base_url=HTTPS) as c:
        db = c.app.state.playground_auth.db  # type: ignore[attr-defined]
        rows = db.read_sync(
            lambda x: x.execute(
                "SELECT m.name AS t, p.name AS c FROM sqlite_master m, pragma_table_info(m.name) p"
                " WHERE m.type='table' AND m.name NOT LIKE 'sqlite_%'"
            ).fetchall()
        )
    tables = {r["t"] for r in rows}
    assert tables == {
        "auth_audit", "auth_recovery_codes", "auth_schema", "auth_sessions", "auth_throttle",
        "auth_users", "build_jobs", "chat_attachments", "chat_messages", "chat_tool_calls",
        "chats", "circuits", "cli_connections", "config_tests", "local_models", "run_steps",
        "runs", "tenants",
    }, "new table: decide whether export.py must decrypt, clear or leave it out"  # fmt: skip
    looks_secret = re.compile(r"_enc$|secret|token|password|hash|api_key|credential", re.I)
    secretish = {f"{r['t']}.{r['c']}" for r in rows if looks_secret.search(r["c"])}
    handled = {
        "local_models.api_key_enc",  # decrypted into api_key_plain
        "auth_users.password_hash",  # blanked
        "auth_users.totp_secret_enc",  # blanked
        "auth_users.totp_pending_enc",  # blanked
        "auth_sessions.id_hash",  # table cleared
        "auth_recovery_codes.code_hash",  # table cleared
        "chat_messages.tokens",  # a token count, not a secret
        "auth_users.password_changed_at",  # a timestamp
        "auth_users.must_change_password",  # a flag
    }
    assert secretish <= handled, f"new secret-looking column: {secretish - handled}"


def test_a_failed_audit_serves_nothing_and_leaves_no_file(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    scratch = env / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    with TestClient(
        export_app(env, monkeypatch), base_url=HTTPS, raise_server_exceptions=False
    ) as c:
        assert login(c).status_code == 200
        seal_provider_key(c)
        store: auth.AuthStore = c.app.state.playground_auth  # type: ignore[attr-defined]
        real = store.audit

        async def broken(action: str, **kw: Any) -> None:
            if action == "admin.export" and kw.get("ok", True):
                raise RuntimeError("audit down")
            await real(action, **kw)

        monkeypatch.setattr(store, "audit", broken)
        r = c.post(f"{PREFIX}/admin/export", json={"password": ADMIN_PW}, headers=SAME)
        assert r.status_code == 500 and "sk-live-secret-123" not in r.text
    assert list(scratch.iterdir()) == []


def test_local_mode_never_exports(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from fastapi import APIRouter

    from playground.api import export as export_mod

    monkeypatch.setenv("NW_PLAYGROUND_MODE", "local")
    db = Database(env / "data")
    app = FastAPI()
    router = APIRouter(prefix=PREFIX)
    router.include_router(export_mod.build_router(SimpleNamespace(db=db)))
    app.include_router(router)
    db.open()
    try:
        with TestClient(app, base_url=HTTPS) as c:
            r = c.post(f"{PREFIX}/admin/export", json={"password": "x"}, headers=SAME)
            assert r.status_code == 403 and "CREATE TABLE" not in r.text
    finally:
        db.close()
