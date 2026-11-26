# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Chat model connections, managed in the playground (not from ``.env``).

A connection is a provider (Groq, OpenAI or OpenAI-compatible, Anthropic, NVIDIA, OpenRouter or
Ollama), a name, an endpoint and an API key. Adding one asks the provider for its model list with
that key; every listed model (or a typed model id) can then be picked per chat. Keys are
encrypted at rest (:mod:`playground.api.vault`) and never returned by the API.

Chat model ids are ``local/<connection id>/<model>``.
"""

from __future__ import annotations

from typing import Any, Mapping

PROVIDERS: list[dict[str, Any]] = [
    {
        "kind": "groq",
        "label": "Groq",
        "endpoint": "https://api.groq.com/openai/v1",
        "editable": False,
        "needs_key": True,
    },
    {
        "kind": "openai",
        "label": "OpenAI or OpenAI-compatible",
        "endpoint": "https://api.openai.com/v1",
        "editable": True,
        "needs_key": True,
    },
    {
        "kind": "anthropic",
        "label": "Anthropic",
        "endpoint": "https://api.anthropic.com/v1",
        "editable": False,
        "needs_key": True,
    },
    {
        "kind": "nvidia",
        "label": "NVIDIA",
        "endpoint": "https://integrate.api.nvidia.com/v1",
        "editable": True,
        "needs_key": True,
    },
    {
        "kind": "openrouter",
        "label": "OpenRouter",
        "endpoint": "https://openrouter.ai/api/v1",
        "editable": True,
        "needs_key": True,
    },
    {
        "kind": "ollama",
        "label": "Ollama",
        "endpoint": "http://localhost:11434",
        "editable": True,
        "needs_key": False,
    },
]
KINDS = {p["kind"]: p for p in PROVIDERS}


def options(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every model of every connection, as chat model options."""
    from playground.api.data import loads

    out = []
    for row in rows:
        for m in loads(row["models"], []):
            out.append(
                {
                    "id": f"local/{row['id']}/{m}",
                    "label": f"{row['name']} · {m}",
                    "provider": row["kind"],
                    "model": m,
                    "note": "Tool calling may be limited on local models."
                    if row["kind"] == "ollama"
                    else None,
                    "source": "connection",
                }
            )
    return out


def connection_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """A connection for the browser: never the key, only whether one is saved."""
    from playground.api.data import loads

    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "endpoint": row["endpoint"],
        "models": loads(row["models"], []),
        "has_key": bool(row["api_key_enc"]),
    }


def check_model_id(model_id: str, connection_ids: set[str]) -> str | None:
    """Why ``model_id`` can't be a chat's model, or None."""
    parts = model_id.split("/", 2)
    if len(parts) != 3 or parts[0] != "local" or not parts[2]:
        return "Pick a model from a connection you've added in Chat settings."
    if parts[1] not in connection_ids:
        return "That model connection was removed; add it again in Chat settings."
    return None


async def discover(kind: str, endpoint: str, api_key: str) -> dict[str, Any]:
    """``{models, base_url, error}`` for a connection that isn't saved yet (or a refresh)."""
    meta = KINDS.get(kind)
    if meta is None:
        return {"models": [], "base_url": None, "error": f"Unknown provider {kind}."}
    if kind == "ollama":
        return await discover_ollama(endpoint)
    if not api_key.strip():
        return {"models": [], "base_url": None, "error": "Enter the API key."}
    return await _discover_hosted(meta, endpoint, api_key.strip())


async def _discover_hosted(meta: dict[str, Any], endpoint: str, api_key: str) -> dict[str, Any]:
    import httpx

    from agents.llm_factory import normalize_openai_compatible_base_url
    from node_wire_runtime.http_safety import assert_safe_destination

    default = meta["endpoint"]
    raw = (endpoint or "").strip() if meta["editable"] else ""
    try:
        base = normalize_openai_compatible_base_url(raw or default).rstrip("/")
    except ValueError:
        return {"models": [], "base_url": None, "error": "Invalid URL. Use http or https."}
    if base != default.rstrip("/"):
        # A custom endpoint is caller input: only public hosts (the SSRF guard).
        try:
            await assert_safe_destination(f"{base}/models")
        except Exception:  # noqa: BLE001 - SsrfBlockedError and friends
            return {
                "models": [],
                "base_url": None,
                "error": "Blocked destination: a custom endpoint must be a public host.",
            }
    if meta["kind"] == "anthropic":
        url = f"{base}/models?limit=1000"
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    else:
        url, headers = f"{base}/models", {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError:
        return {"models": [], "base_url": base, "error": "Couldn't reach the provider."}
    if resp.status_code in (401, 403):
        return {"models": [], "base_url": base, "error": "The provider rejected the API key."}
    if resp.status_code != 200:
        return {
            "models": [],
            "base_url": base,
            "error": f"The provider answered {resp.status_code} when listing models.",
        }
    try:
        data = resp.json().get("data") or []
    except (ValueError, AttributeError):
        data = []
    names = sorted({str(m["id"]) for m in data if isinstance(m, dict) and m.get("id")})
    return {
        "models": names,
        "base_url": base,
        "error": None if names else "The provider listed no models.",
    }


async def discover_ollama(endpoint: str) -> dict[str, Any]:
    """Model tags from an Ollama server. The local default (or the server's ``OLLAMA_BASE_URL``)
    is trusted; any other URL goes through the SSRF guard like every outbound call."""
    import os

    import httpx

    from agents.llm_factory import (
        normalize_openai_compatible_base_url,
        ollama_origin_from_base_url,
        resolve_ollama_base_url,
    )
    from node_wire_runtime.http_safety import assert_safe_destination

    try:
        base = normalize_openai_compatible_base_url(endpoint or resolve_ollama_base_url())
        origin = ollama_origin_from_base_url(base)
    except ValueError:
        return {"models": [], "base_url": None, "error": "Invalid URL. Use http or https."}
    configured = ollama_origin_from_base_url(
        resolve_ollama_base_url(os.environ.get("OLLAMA_BASE_URL") or None)
    )
    if origin.rstrip("/") != configured.rstrip("/"):
        try:
            await assert_safe_destination(f"{origin}/api/tags")
        except Exception:  # noqa: BLE001 - SsrfBlockedError
            return {
                "models": [],
                "base_url": None,
                "error": "Blocked destination: only public hosts, or the local Ollama.",
            }
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{origin.rstrip('/')}/api/tags")
            resp.raise_for_status()
            payload = resp.json()
    except Exception:  # noqa: BLE001
        return {
            "models": [],
            "base_url": base,
            "error": "Couldn't reach it. Check the URL and that Ollama is running.",
        }
    names = sorted(
        str(m.get("name")).strip()
        for m in payload.get("models") or []
        if isinstance(m, dict) and m.get("name")
    )
    return {
        "models": names,
        "base_url": base,
        "error": None if names else "No models found on that server.",
    }


def build_provider(row: Mapping[str, Any], model: str) -> Any:
    """The ``src/agents`` provider for one model of a connection (key decrypted here only)."""
    from agents.llm_factory import LLMProviderFactory
    from playground.api import vault

    kind = row["kind"]
    if kind == "ollama":
        return LLMProviderFactory.create_from_option(f"ollama/{model}", base_url=row["endpoint"])
    key = vault.decrypt(row["api_key_enc"]) if row["api_key_enc"] else ""
    if kind in ("groq", "anthropic"):
        return LLMProviderFactory.create(kind, api_key=key, model=model)
    return LLMProviderFactory.create(kind, api_key=key, model=model, base_url=row["endpoint"])
