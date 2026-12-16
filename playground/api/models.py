# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""AI models: providers managed in the playground (not from ``.env``), shared by every agent.

A provider (a ``local_models`` row) is a service (Groq, OpenAI or OpenAI-compatible, Anthropic,
NVIDIA, OpenRouter or Ollama), a name, an endpoint and an API key. Saving one asks the service
for what it serves (``catalog``); the user turns on the ``models`` that model pickers offer, and
may add model ids the service didn't list. Keys are encrypted at rest
(:mod:`playground.api.vault`) and never returned by the API.

Model ids, the same in Chat, circuit LLM steps and Build with AI:

* ``local/<provider id>/<model>``: a model turned on in a provider;
* ``claude/<opus|sonnet|haiku>``: Claude Code on this server, with its own login. Chat runs it
  through the same tool-calling contract as a provider (``playground.engine.claude_chat``).
"""

from __future__ import annotations

import os
import re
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

CLAUDE_MODELS = [
    {"id": "claude/opus", "label": "Claude Opus", "cli": "opus"},
    {"id": "claude/sonnet", "label": "Claude Sonnet", "cli": "sonnet"},
    {"id": "claude/haiku", "label": "Claude Haiku", "cli": "haiku"},
]
CLAUDE_IDS = {m["id"] for m in CLAUDE_MODELS}
PROVIDER_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
# Turned on when a provider is added, if the service lists them (else the first few it lists).
RECOMMENDED = {
    "anthropic": ("claude-sonnet-4-5", "claude-haiku-4-5"),
    "openai": ("gpt-4o-mini", "gpt-4o"),
    "groq": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
    "openrouter": ("openrouter/auto",),
}
ALL_ON_UP_TO = 5


CLAUDE_CLI = "claude"
CLAUDE_CATALOG = [m["cli"] for m in CLAUDE_MODELS]


# Provider kinds that only make sense on the developer's own machine (like Claude Code's CLI):
# offered, saved and run only in a local playground.
LOCAL_ONLY_KINDS = frozenset({"ollama"})


def kind_available(kind: str) -> bool:
    from playground import mode

    return kind not in LOCAL_ONLY_KINDS or not mode.is_deployed()


def unavailable_message(kind: str) -> str:
    label = (KINDS.get(kind) or {}).get("label", kind)
    return f"{label} is turned off on this server. Pick a model from another provider."


def provider_kinds() -> list[dict[str, Any]]:
    """The provider kinds the "Add a provider" form offers (no local-only kind when deployed)."""
    return [p for p in PROVIDERS if kind_available(p["kind"])]


def available_rows(rows: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Saved providers this server may use (a deployed one hides a local-only kind)."""
    return [r for r in rows if kind_available(r["kind"])]


def claude_cli_model(model_id: str) -> str | None:
    """``sonnet`` for ``claude/sonnet`` (any ``claude/<model>``, e.g. ``claude/claude-opus-4-1``),
    and for a bare ``sonnet`` saved before model ids."""
    if model_id.startswith("claude/"):
        model = model_id.split("/", 1)[1]
        return model if model and not any(ch.isspace() for ch in model) else None
    if model_id in CLAUDE_CATALOG:
        return model_id
    return None


def cli_view(
    row: Mapping[str, Any] | None, *, binary: str | None, version: str | None
) -> dict[str, Any]:
    """The Claude Code connection for the browser (no row yet = every built-in model on)."""
    from playground.api.data import loads

    on = loads(row["models"], []) if row else list(CLAUDE_CATALOG)
    return {
        "id": CLAUDE_CLI,
        "label": "Claude Code",
        "installed": binary is not None,
        "binary": binary,
        "version": version,
        "models": on,
        "catalog": list(CLAUDE_CATALOG),
        "status": (row["status"] if row else None) or "untested",
        "detail": row["detail"] if row else None,
        "checked_at": row["checked_at"] if row else None,
    }


def claude_label(model: str) -> str:
    known = next((m["label"] for m in CLAUDE_MODELS if m["cli"] == model), None)
    return known or model


def split_local(model_id: str) -> tuple[str, str] | None:
    """``(provider id, model)`` for ``local/<provider>/<model>``, else None."""
    parts = model_id.split("/", 2)
    if len(parts) != 3 or parts[0] != "local" or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def provider_id_for(name: str, taken: set[str]) -> str:
    """A unique provider id from its name (``Groq team`` → ``groq-team``)."""
    base = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-_")[:36] or "provider"
    if not base[0].isalnum():
        base = "p" + base
    pid, n = base, 2
    while pid in taken:
        pid, n = f"{base}-{n}", n + 1
    return pid


def default_enabled(kind: str, catalog: list[str]) -> list[str]:
    """Which of a new provider's models start on: all of a short list, else the recommended."""
    if len(catalog) <= ALL_ON_UP_TO:
        return list(catalog)
    rec = [m for m in RECOMMENDED.get(kind, ()) if m in catalog]
    return rec or list(catalog[:3])


def enabled_models(row: Mapping[str, Any]) -> list[str]:
    from playground.api.data import loads

    return [str(m) for m in loads(row["models"], [])]


def options(
    rows: list[Mapping[str, Any]], claude_models: list[str] | None = None
) -> list[dict[str, Any]]:
    """Every model turned on in every provider, then the Claude Code models turned on (pass
    them only when Claude Code is installed), as model options."""
    out = []
    for row in available_rows(rows):
        for m in enabled_models(row):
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
    for m in claude_models or []:
        out.append(
            {
                "id": f"claude/{m}",
                "label": f"Claude Code · {claude_label(m)}",
                "provider": CLAUDE_CLI,
                "model": m,
                "note": None,
                "source": "cli",
            }
        )
    return out


def connection_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """A provider for the browser: never the key, only a hint of it and whether one is saved."""
    from playground.api.data import loads

    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "endpoint": row["endpoint"],
        "models": enabled_models(row),
        "catalog": loads(row["catalog"], []),
        "status": row["status"] or "untested",
        "checked_at": row["checked_at"],
        "has_key": bool(row["api_key_enc"]),
        "key_hint": _key_hint(row["id"], row["api_key_enc"]),
    }


def _key_hint(provider_id: str, enc: str | None) -> str | None:
    """``••••8f2a``: the last four characters of the saved key, so the user can recognise it."""
    if not enc:
        return None
    from playground.api import vault

    try:
        key = vault.decrypt(enc, provider_id=provider_id)
    except ValueError:
        return "saved"
    return "••••" + key[-4:] if len(key) >= 12 else "saved"


def check_model_id(
    model_id: str,
    providers: Mapping[str, Mapping[str, Any]],
    *,
    allow_claude: bool = False,
    anthropic_only: bool = False,
    claude_models: list[str] | None = None,
) -> str | None:
    """Why ``model_id`` can't be used, or None. ``providers`` maps provider id → row;
    ``claude_models`` are the Claude Code models turned on (None = don't check)."""
    cli = claude_cli_model(model_id)
    if allow_claude and cli:
        if claude_models is not None and cli not in claude_models:
            return f"{claude_label(cli)} is turned off in Claude Code. Pick another model or turn it back on in AI models."
        return None
    local = split_local(model_id)
    if local is None:
        return (
            "Pick a Claude Code model or a model turned on in AI models."
            if allow_claude
            else "Pick a model turned on in AI models."
        )
    pid, model = local
    row = providers.get(pid)
    if row is None:
        return f"The provider {pid} was removed. Pick another model."
    if not kind_available(row["kind"]):
        return unavailable_message(row["kind"])
    if anthropic_only and row["kind"] != "anthropic":
        return "Only Claude models can run this agent: Claude Code or an Anthropic provider."
    if model not in enabled_models(row):
        return (
            f"{model} is turned off in {pid}. Pick another model or turn it back on in AI models."
        )
    return None


async def discover(kind: str, endpoint: str, api_key: str) -> dict[str, Any]:
    """``{models, base_url, error}`` for a connection that isn't saved yet (or a refresh)."""
    meta = KINDS.get(kind)
    if meta is None:
        return {"models": [], "base_url": None, "error": f"Unknown provider {kind}."}
    if not kind_available(kind):
        return {"models": [], "base_url": None, "error": unavailable_message(kind)}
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
    """Model tags from an Ollama server (local playground only). The local default (or the
    server's ``OLLAMA_BASE_URL``) is trusted; any other URL goes through the SSRF guard."""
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


async def check_endpoint(row: Mapping[str, Any]) -> None:
    """Before every use of a saved connection: a custom endpoint must still be a public host.

    Saving it ran the same check, but the name may point somewhere internal by now (DNS
    rebinding), so it is checked again each time. The built-in endpoints and the server's own
    Ollama are trusted. Raises ``ValueError`` with a message for the user.
    """
    from agents.llm_factory import (
        normalize_openai_compatible_base_url,
        ollama_origin_from_base_url,
        resolve_ollama_base_url,
    )
    from node_wire_runtime.http_safety import assert_safe_destination

    kind = row["kind"]
    meta = KINDS.get(kind)
    if meta is None or not row["endpoint"] or kind in ("groq", "anthropic"):
        return  # no endpoint, or one the provider client ignores
    try:
        if kind == "ollama":
            target = ollama_origin_from_base_url(row["endpoint"]).rstrip("/")
            trusted = ollama_origin_from_base_url(
                resolve_ollama_base_url(os.environ.get("OLLAMA_BASE_URL") or None)
            ).rstrip("/")
        else:
            target = normalize_openai_compatible_base_url(row["endpoint"]).rstrip("/")
            trusted = meta["endpoint"].rstrip("/")
    except ValueError:
        raise ValueError(f"{row['name']}: the saved endpoint isn't a valid URL.") from None
    if target == trusted:
        return
    try:
        await assert_safe_destination(target)
    except Exception:  # noqa: BLE001 - SsrfBlockedError and friends
        raise ValueError(
            f"{row['name']}: blocked destination. A custom endpoint must be a public host."
        ) from None


def build_provider(row: Mapping[str, Any], model: str) -> Any:
    """The ``src/agents`` provider for one model of a connection (key decrypted here only)."""
    from agents.llm_factory import LLMProviderFactory
    from playground.api import vault

    kind = row["kind"]
    if not kind_available(kind):
        raise ValueError(unavailable_message(kind))
    if kind == "ollama":
        return LLMProviderFactory.create_from_option(f"ollama/{model}", base_url=row["endpoint"])
    key = vault.decrypt(row["api_key_enc"], provider_id=row["id"]) if row["api_key_enc"] else ""
    if kind in ("groq", "anthropic"):
        return LLMProviderFactory.create(kind, api_key=key, model=model)
    return LLMProviderFactory.create(kind, api_key=key, model=model, base_url=row["endpoint"])
