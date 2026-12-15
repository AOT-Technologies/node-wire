# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Deployed-mode gates: Claude Code on the server's login is off everywhere, and Ollama has no
trusted ``localhost`` default (only the operator's ``OLLAMA_BASE_URL``)."""

from __future__ import annotations

import asyncio
import os
import stat
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import bindings.rest_api.app as rest_app  # noqa: E402
from playground import mode  # noqa: E402
from playground.api import models  # noqa: E402
from playground.engine import llm  # noqa: E402

H = {"X-Tenant-ID": "acme"}


@pytest.fixture()
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "claude"
    binary.write_text("#!/bin/sh\necho ok\n")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("NW_CLAUDE_BIN", str(binary))
    monkeypatch.delenv(mode.MODE_ENV, raising=False)
    return binary


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    with TestClient(rest_app.app) as c:
        yield c


def deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mode.MODE_ENV, "deployed")


# ---- Claude Code --------------------------------------------------------------------------


def test_claude_binary_is_hidden_when_deployed(
    fake_claude: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert llm.claude_bin() == str(fake_claude)
    deployed(monkeypatch)
    assert llm.claude_bin() is None
    assert "turned off on this server" in llm.claude_missing_message()


def test_models_list_has_no_cli_when_deployed(
    client: TestClient, fake_claude: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = client.get("/playground/api/models").json()
    assert local["mode"] == "local" and local["cli"] and local["claude_available"]
    deployed(monkeypatch)
    body = client.get("/playground/api/models").json()
    assert body["mode"] == "deployed"
    assert body["cli"] == [] and body["claude"] == [] and body["claude_available"] is False
    assert not any(o["id"].startswith("claude/") for o in body["options"])


def test_cli_routes_refused_when_deployed(
    client: TestClient, fake_claude: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch)
    r = client.post("/playground/api/cli/claude/test")
    assert r.status_code == 400 and "turned off" in r.json()["message"]
    r = client.patch("/playground/api/cli/claude", json={"models": ["opus"]})
    assert r.status_code == 400


def test_claude_models_cannot_run_when_deployed(
    client: TestClient, fake_claude: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playground.api import current
    from playground.api.errors import PlaygroundError
    from playground.api.routes_models import resolve_provider

    deployed(monkeypatch)
    with pytest.raises(PlaygroundError, match="turned off on this server"):
        asyncio.run(resolve_provider(current(), "claude/sonnet"))
    with pytest.raises(llm.LlmError, match="turned off on this server"):
        asyncio.run(llm._via_claude("claude/haiku", "hi", 5.0))


# ---- Ollama -------------------------------------------------------------------------------


def _fake_tags(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer Ollama's /api/tags with one model; returns the URLs asked."""
    import httpx

    seen: list[str] = []

    async def fake_get(self: Any, url: str, **_: Any) -> httpx.Response:
        seen.append(url)
        return httpx.Response(
            200, json={"models": [{"name": "llama3"}]}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    return seen


def test_ollama_is_not_offered_when_deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(mode.MODE_ENV, raising=False)
    assert "ollama" in {k["kind"] for k in models.provider_kinds()}
    deployed(monkeypatch)
    kinds = {k["kind"] for k in models.provider_kinds()}
    assert "ollama" not in kinds and {"anthropic", "openai", "groq"} <= kinds


def test_ollama_discovery_and_adding_refused_when_deployed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch)
    seen = _fake_tags(monkeypatch)
    out = asyncio.run(models.discover("ollama", "http://ollama.example:11434", ""))
    assert "turned off on this server" in (out["error"] or "") and not seen
    r = client.post(
        "/playground/api/local-models",
        json={"kind": "ollama", "name": "deployed-ollama", "endpoint": "https://ollama.example"},
    )
    assert r.status_code == 400 and "turned off" in r.json()["message"]
    assert client.get("/playground/api/models").json()["kinds"] and not any(
        k["kind"] == "ollama" for k in client.get("/playground/api/models").json()["kinds"]
    )


def test_a_saved_ollama_provider_is_hidden_and_refused_when_deployed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playground.api import current
    from playground.api.errors import PlaygroundError
    from playground.api.routes_models import resolve_provider

    _fake_tags(monkeypatch)
    made = client.post(
        "/playground/api/local-models",
        json={"kind": "ollama", "name": "laptop-ollama", "endpoint": "http://127.0.0.1:11434"},
    )
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    model_id = f"local/{pid}/llama3"
    assert model_id in {o["id"] for o in client.get("/playground/api/models").json()["options"]}

    deployed(monkeypatch)
    listing = client.get("/playground/api/models").json()
    assert pid not in {p["id"] for p in listing["local_models"]}
    assert model_id not in {o["id"] for o in listing["options"]}
    with pytest.raises(PlaygroundError, match="turned off on this server"):
        asyncio.run(resolve_provider(current(), model_id))
    r = client.post(f"/playground/api/local-models/{pid}/refresh", json={})
    assert r.status_code == 400

    monkeypatch.delenv(mode.MODE_ENV)
    deleted = client.delete(f"/playground/api/local-models/{pid}")
    assert deleted.status_code == 200


def test_local_ollama_default_still_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv(mode.MODE_ENV, raising=False)
    seen = _fake_tags(monkeypatch)
    out = asyncio.run(models.discover_ollama(""))
    assert out["error"] is None and seen == ["http://127.0.0.1:11434/api/tags"]


def test_env_is_clean_for_this_module() -> None:
    assert os.environ.get(mode.MODE_ENV, "") in ("", "local")


# ---- a saved provider key only goes to its own endpoint -----------------------------------


def test_changing_a_provider_endpoint_needs_the_key_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, str]] = []

    async def fake_discover(kind: str, endpoint: str, api_key: str) -> dict[str, Any]:
        seen.append((endpoint, api_key))
        return {"models": ["m"], "base_url": endpoint or "https://api.openai.com/v1", "error": None}

    monkeypatch.setattr(models, "discover", fake_discover)
    made = client.post(
        "/playground/api/local-models",
        json={
            "kind": "openai",
            "name": "endpoint-guard",
            "endpoint": "https://api.openai.com/v1",
            "api_key": "sk-saved-key-0001",
        },
    )
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    seen.clear()

    moved = client.post(
        f"/playground/api/local-models/{pid}/refresh",
        json={"endpoint": "https://attacker.example/v1"},
    )
    assert moved.status_code == 400 and "API key again" in moved.json()["message"]
    assert seen == [], "the saved key must not be sent to the new endpoint"

    same = client.post(
        f"/playground/api/local-models/{pid}/refresh",
        json={"endpoint": "https://API.openai.com/v1/"},
    )
    assert same.status_code == 200, same.text
    assert seen[-1] == ("https://API.openai.com/v1/", "sk-saved-key-0001")

    rekeyed = client.post(
        f"/playground/api/local-models/{pid}/refresh",
        json={"endpoint": "https://gateway.example/v1", "api_key": "sk-new-key-0002"},
    )
    assert rekeyed.status_code == 200, rekeyed.text
    assert seen[-1] == ("https://gateway.example/v1", "sk-new-key-0002")
    client.delete(f"/playground/api/local-models/{pid}")
