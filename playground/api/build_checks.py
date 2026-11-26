# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Credential-free checks on a freshly generated connector, run in a child process.

Run as ``python -m playground.api.build_checks {actions,checks} --connector-id ID [--src DIR]``.
A child process keeps the server's own connector registry untouched until Publish. Prints one
JSON document on the last line of stdout.

Checks (only what node-wire can really verify without credentials):
- ``import``: the generated ``logic`` module imports and registers the connector;
- ``tenant_refused``: a tenant with no config is refused (``CONFIG_NOT_FOUND``) before any call;
- ``hidden_refused``: with an exposure profile, a hidden action is refused (``ACTION_NOT_EXPOSED``);
- ``https_ssrf``: a call aimed at a non-HTTPS loopback URL is refused by the runtime's guards.
The generator gate (import smoke + generated pytest) comes from ``report.json``, read by the caller.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

NOT_CHECKED = [
    {
        "id": "live_calls",
        "label": "Live action calls and output-model match",
        "reason": "No credentials in the build flow. Add a config on Connectors, then Test connection.",
    },
    {
        "id": "secret_leak",
        "label": "Secrets absent from logs, traces and errors",
        "reason": "Needs real credentials to observe; there are none in the build flow.",
    },
    {
        "id": "oauth",
        "label": "OAuth token request and refresh",
        "reason": "Generated connectors use a host-supplied bearer token; they don't run OAuth flows.",
    },
    {
        "id": "rate_limit",
        "label": "429 and Retry-After handling",
        "reason": "No fault injection yet, and Retry-After is not honoured by the runtime.",
    },
    {
        "id": "breaker",
        "label": "503 and the circuit breaker",
        "reason": "No fault injection harness to force upstream failures.",
    },
]


def _setup(src: str | None, repo: Path) -> None:
    for p in ([Path(src) / "src"] if src else []) + [repo / "src", repo]:
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def _load(connector_id: str) -> Any:
    import importlib

    from node_wire_runtime import get_connector_registry

    importlib.import_module(f"node_wire_{connector_id}.logic")
    return get_connector_registry()[connector_id]


def actions(connector_id: str) -> list[dict[str, Any]]:
    cls = _load(connector_id)
    out = []
    for name, m in sorted(cls.sdk_action_metas().items()):
        doc = (m.input_model.__doc__ or "").strip().splitlines()
        out.append(
            {
                "name": name,
                "method": (m.http_method or "").upper() or None,
                "path": m.http_path,
                "tags": list(m.tags or ()),
                "summary": doc[0][:120] if doc else "",
            }
        )
    return out


def _first_action(cls: Any, *, method: str | None = None) -> str | None:
    for name, m in sorted(cls.sdk_action_metas().items()):
        if method is None or (m.http_method or "").upper() == method:
            return name
    return None


async def checks(connector_id: str, profile: str | None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    def add(cid: str, label: str, ok: bool, detail: str, fix: str | None = None) -> None:
        results.append(
            {
                "id": cid,
                "label": label,
                "status": "passed" if ok else "failed",
                "detail": detail,
                "fix": fix,
            }
        )

    try:
        cls = _load(connector_id)
        add(
            "import",
            "Generated package imports and registers",
            True,
            f"{len(cls.sdk_action_metas())} actions registered",
        )
    except Exception as exc:  # noqa: BLE001
        add(
            "import",
            "Generated package imports and registers",
            False,
            f"{type(exc).__name__}: {exc}",
        )
        return results

    from bindings.factory import ConnectorFactory
    from bindings.invoke import ActionNotExposed, invoke
    from node_wire_runtime.config_store import ConfigNotFoundError
    from node_wire_runtime.exposure import ActionExposure

    factory = ConnectorFactory()
    factory.load()
    action = _first_action(cls)

    # A tenant with no config: refused before anything runs.
    try:
        await factory.get(connector_id, tenant_id="nw-build-check-tenant")
        add(
            "tenant_refused",
            "Tenant without a config is refused",
            False,
            "An instance was built for a tenant that has no config.",
        )
    except ConfigNotFoundError:
        add(
            "tenant_refused",
            "Tenant without a config is refused",
            True,
            "CONFIG_NOT_FOUND before any call",
        )

    # Hidden actions (only when a profile exists).
    if profile:
        os.environ["NW_EXPOSE_PROFILE"] = profile
        try:
            exposure = ActionExposure.from_env(
                [factory.get_for_protocol(connector_id, "rest") or cls],
                config_path=factory.config_path,
            )
            hidden = next(
                (n for n in cls.sdk_action_metas() if not exposure.allows(connector_id, n)), None
            )
            if hidden is None:
                add(
                    "hidden_refused",
                    f"Actions hidden by {profile} are refused",
                    True,
                    "The profile exposes every action; nothing to refuse.",
                )
            else:
                try:
                    await invoke(
                        factory,
                        connector_id=connector_id,
                        action=hidden,
                        payload={},
                        protocol="rest",
                        tenant_id="__default__",
                        exposure=exposure,
                    )
                    add(
                        "hidden_refused",
                        f"Actions hidden by {profile} are refused",
                        False,
                        f"{hidden} ran although {profile} hides it.",
                    )
                except ActionNotExposed:
                    add(
                        "hidden_refused",
                        f"Actions hidden by {profile} are refused",
                        True,
                        f"{hidden}: ACTION_NOT_EXPOSED",
                    )
        except Exception as exc:  # noqa: BLE001
            add(
                "hidden_refused",
                f"Actions hidden by {profile} are refused",
                False,
                f"Profile couldn't be loaded: {exc}",
                fix=f"uv run nw expose resolve {connector_id}",
            )

    # HTTPS-only + SSRF guard: aim the connector at plain-HTTP loopback; the runtime must refuse.
    from node_wire_runtime.config_store import DEFAULT_TENANT

    probe = _first_action(cls, method="GET") or action
    if probe is None:
        add("https_ssrf", "HTTPS-only and SSRF guard", False, "The connector has no actions.")
        return results
    try:
        rec = factory.store.resolve(DEFAULT_TENANT, connector_id, None)
        doc = dict(rec.raw)
        doc["name"] = "nw-ssrf-check"
        doc["default"] = False
        doc["base_url"] = "http://127.0.0.1:9"
        factory.store.create(DEFAULT_TENANT, connector_id, doc)
        inst = await factory.get(
            connector_id, tenant_id=DEFAULT_TENANT, config_name="nw-ssrf-check"
        )
        resp = await inst.run({"action": probe})
        text = f"{resp.error_code or ''} {resp.message or ''}".lower()
        guarded = (not resp.success) and any(
            w in text
            for w in (
                "ssrf",
                "block",
                "https",
                "scheme",
                "not allowed",
                "egress",
                "destination",
                "base url",
                "base_url",
            )
        )
        validation_only = (not resp.success) and resp.error_code == "VALIDATION_ERROR"
        if guarded:
            add(
                "https_ssrf",
                "HTTPS-only and SSRF guard",
                True,
                f"{probe} → {resp.error_code}: refused before connecting",
            )
        elif validation_only:
            ok, detail = await _guards_refuse()
            add(
                "https_ssrf",
                "HTTPS-only and SSRF guard",
                ok,
                f"{probe} needs inputs, so the runtime guards were checked directly: {detail}",
            )
        else:
            add(
                "https_ssrf",
                "HTTPS-only and SSRF guard",
                False,
                f"{probe} against http://127.0.0.1:9 was not refused by the guard ({resp.error_code or 'success'}).",
            )
    except Exception as exc:  # noqa: BLE001 - a refusal at build time is also a pass
        text = str(exc).lower()
        ok = any(
            w in text
            for w in ("ssrf", "block", "https", "scheme", "not allowed", "base url", "base_url")
        )
        add(
            "https_ssrf", "HTTPS-only and SSRF guard", ok, f"{type(exc).__name__}: {str(exc)[:200]}"
        )
    return results


async def _guards_refuse() -> tuple[bool, str]:
    from node_wire_runtime.http_safety import assert_safe_destination

    try:
        await assert_safe_destination("https://127.0.0.1:9/")
    except Exception as exc:  # noqa: BLE001 - SsrfBlockedError
        return True, f"loopback refused ({type(exc).__name__})"
    return False, "loopback destination was allowed"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="build_checks")
    parser.add_argument("command", choices=["actions", "checks"])
    parser.add_argument("--connector-id", required=True)
    parser.add_argument("--src", default=None, help="A scratch folder holding src/node_wire_<id>")
    parser.add_argument("--profile", default=None)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    _setup(args.src, repo)
    import logging

    logging.disable(logging.WARNING)
    if args.command == "actions":
        out: Any = actions(args.connector_id)
    else:
        out = {
            "checks": asyncio.run(checks(args.connector_id, args.profile)),
            "not_checked": NOT_CHECKED,
        }
    sys.stdout.write("\n" + json.dumps(out, default=str) + "\n")


if __name__ == "__main__":
    main()
