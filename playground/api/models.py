# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Chat models: providers with a key in the server environment, plus local models by URL.

Keys are never typed into or stored by the playground; a provider without its key shows
"Add API key" with the env var to set and a restart.
"""

from __future__ import annotations

import os
from typing import Any

PROVIDERS = [
    {"provider": "groq", "label": "Groq", "env": "GROQ_API_KEY"},
    {"provider": "openai", "label": "OpenAI", "env": "OPENAI_API_KEY"},
    {"provider": "anthropic", "label": "Anthropic", "env": "ANTHROPIC_API_KEY"},
    {"provider": "nvidia", "label": "NVIDIA", "env": "NVIDIA_API_KEY"},
    {"provider": "openrouter", "label": "OpenRouter", "env": "OPENROUTER_API_KEY"},
]


def configured_providers() -> list[str]:
    return [p["provider"] for p in PROVIDERS if os.environ.get(p["env"], "").strip()]


def env_models() -> list[dict[str, Any]]:
    """Configured provider/model options from the environment (``provider/model`` ids)."""
    try:
        from agents.llm_factory import LLMProviderFactory
    except ImportError:  # pragma: no cover - agents extra missing
        return []
    try:
        options = LLMProviderFactory.list_playground_options().get("options", [])
    except Exception:  # noqa: BLE001
        return []
    return [
        {
            "id": o["id"],
            "label": o.get("label") or o["id"],
            "provider": o["provider"],
            "model": o["model"],
            "note": o.get("tools_note"),
            "source": "env",
        }
        for o in options
        if o.get("provider") != "ollama"
    ]


def provider_rows() -> list[dict[str, Any]]:
    have = set(configured_providers())
    return [
        {
            **p,
            "configured": p["provider"] in have,
            "hint": None
            if p["provider"] in have
            else f"Set {p['env']} in the server's environment (.env), then restart the playground.",
        }
        for p in PROVIDERS
    ]


def default_model(options: list[dict[str, Any]]) -> str | None:
    for o in options:
        if o["provider"] == "groq":
            return str(o["id"])
    return str(options[0]["id"]) if options else None
