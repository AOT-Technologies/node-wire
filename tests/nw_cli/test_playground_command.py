# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""`nw playground`: environment, auth refusal, build-on-demand hashing, ports, secret store."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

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
