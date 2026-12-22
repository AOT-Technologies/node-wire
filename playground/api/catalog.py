# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Connector data for the screens, split and built on first request.

Summaries → one connector's action list → one action's schemas. Nothing is computed at startup;
each piece is memoised per connector id + package version (the logic module's mtime), and a
hot-load clears that connector. Action lists are paged (200 per page, server-side search) so even
GitHub's 1,239 actions stay inside the 50 KB budget.
"""

from __future__ import annotations

import copy
import re
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from playground.api import connector_meta
from playground.api.read_actions import is_read_only

PAGE_SIZE = 200
_HTTP_VERBS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_SECRET_KEY = re.compile(r"(_secret|^secret_key)$")


def http_method(connector_cls: Any, action: str) -> str | None:
    meta = connector_cls.sdk_action_meta(action)
    if meta is None:
        return None
    if meta.http_method:
        return str(meta.http_method).upper()
    # Hand-written REST helpers keep the verb as a constant of the action's code.
    code = getattr(getattr(connector_cls, meta.fn_name, None), "__code__", None)
    found = _HTTP_VERBS & set(code.co_consts if code else ())
    return next(iter(found)) if len(found) == 1 else None


def _first_line(text: str | None, limit: int = 90) -> str:
    if not text:
        return ""
    line = text.strip().splitlines()[0].strip()
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _strip_action(schema: dict[str, Any]) -> dict[str, Any]:
    from node_wire_runtime.manifest import _strip_action_field_from_json_schema

    schema = copy.deepcopy(schema)
    _strip_action_field_from_json_schema(schema)
    if "required" in schema:
        schema["required"] = [f for f in schema["required"] if f != "action"]
        if not schema["required"]:
            del schema["required"]
    return schema


def _version(connector_cls: Any) -> str:
    module = sys.modules.get(connector_cls.__module__)
    file = getattr(module, "__file__", None)
    try:
        return str(Path(file).stat().st_mtime_ns) if file else "0"
    except OSError:
        return "0"


class Catalog:
    """Memoised connector data. ``factory_getter`` returns the process's ``ConnectorFactory``."""

    def __init__(self, factory_getter: Callable[[], Any], exposure_getter: Callable[[], Any]):
        self._factory = factory_getter
        self._exposure = exposure_getter
        self._lock = threading.Lock()
        self._static: dict[str, tuple[str, dict[str, Any]]] = {}
        self._actions: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        self._schemas: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}

    # ---- connectors --------------------------------------------------------------------
    def connector_ids(self) -> list[str]:
        from node_wire_runtime import get_connector_registry

        factory = self._factory()
        registry = get_connector_registry()
        ids: set[str] = set()
        # Enabled connectors with no default config yet (an unset ${VAR}) are listed too,
        # so they show as "not set up" and can be configured here.
        for protocol in ("rest", "mcp", "grpc"):
            ids.update(factory.enabled_ids(protocol))
        return sorted(i for i in ids if i in registry)

    def connector_class(self, connector_id: str) -> Any:
        from node_wire_runtime import get_connector_registry

        cls = get_connector_registry().get(connector_id)
        if cls is None or connector_id not in self.connector_ids():
            return None
        return cls

    def clear(self, connector_id: str | None = None) -> None:
        with self._lock:
            if connector_id is None:
                self._static.clear()
                self._actions.clear()
                self._schemas.clear()
                return
            self._static.pop(connector_id, None)
            self._actions.pop(connector_id, None)
            for key in [k for k in self._schemas if k[0] == connector_id]:
                self._schemas.pop(key, None)

    def static_summary(self, connector_id: str) -> dict[str, Any]:
        cls = self.connector_class(connector_id)
        version = _version(cls)
        with self._lock:
            hit = self._static.get(connector_id)
            if hit and hit[0] == version:
                return hit[1]
        info = connector_meta.display(connector_id, cls)
        summary = {"id": connector_id, **info, "action_count": len(cls.sdk_action_metas())}
        with self._lock:
            self._static[connector_id] = (version, summary)
        return summary

    def config_fields(self, connector_id: str) -> dict[str, Any]:
        """Settings + secret names for the config form (names only, never values)."""
        from node_wire_runtime.tenant_persistence import (
            ANY_ONE_OF_SECRETS_BY_CONNECTOR,
            REQUIRED_SECRETS_BY_CONNECTOR,
        )

        template = self._factory().config_template(connector_id)
        settings = []
        for key, value in (template.get("config") or {}).items():
            if isinstance(value, (dict, list)):
                continue
            settings.append(
                {
                    "key": key,
                    "label": connector_meta.humanise(key),
                    # An unset ${VAR} placeholder is not a usable default: leave the field empty.
                    "default": None if isinstance(value, str) and "${" in value else value,
                    "required": key in ("base_url", "host"),
                }
            )
        cls = self.connector_class(connector_id)
        from node_wire_runtime.rest import RestConnector

        if (
            cls is not None
            and issubclass(cls, RestConnector)
            and not any(s["key"] == "base_url" for s in settings)
        ):
            settings.insert(
                0, {"key": "base_url", "label": "Base URL", "default": None, "required": False}
            )
        auth_schemes = template.get("auth_schemes") or {}
        secrets: list[str] = []
        # The default `auth` block plus every named scheme (e.g. fineract's basicAuth + tenantid).
        blocks = [template.get("auth") or {}, *(b for b in auth_schemes.values() if b)]
        for block in blocks:
            for key, value in block.items():
                if isinstance(value, str) and _SECRET_KEY.search(key) and value not in secrets:
                    secrets.append(value)
        any_of = list(ANY_ONE_OF_SECRETS_BY_CONNECTOR.get(connector_id) or [])
        for name in [*(REQUIRED_SECRETS_BY_CONNECTOR.get(connector_id) or []), *any_of]:
            if name not in secrets:
                secrets.append(name)
        # The endpoint comes first: nothing else works without it (a stable sort keeps the rest in order).
        secrets.sort(key=lambda s: not s.upper().endswith(("_BASE_URL", "_INSTANCE_URL")))
        # Simplified: "one of" keys are never individually required; the store enforces one.
        required = set(REQUIRED_SECRETS_BY_CONNECTOR.get(connector_id) or []) or (
            set(secrets) - set(any_of)
        )
        return {
            "settings": settings,
            "secrets": [
                {
                    "key": s,
                    "label": connector_meta.humanise(s.lower()),
                    "required": s in required,
                    "one_of": [k for k in any_of if k != s] if s in any_of else [],
                }
                for s in secrets
            ],
            "auth_provider": (template.get("auth") or {}).get("provider"),
            # Secret *names* only (connectors.yaml holds no values): new configs copy these blocks.
            "auth_template": template.get("auth") or {},
            "auth_schemes_template": auth_schemes,
        }

    # ---- actions -----------------------------------------------------------------------
    def actions(self, connector_id: str) -> list[dict[str, Any]]:
        cls = self.connector_class(connector_id)
        version = _version(cls)
        with self._lock:
            hit = self._actions.get(connector_id)
            if hit and hit[0] == version:
                return hit[1]
        exposure = self._exposure()
        profile = getattr(exposure, "profile", None)
        out = []
        for name, meta in sorted(cls.sdk_action_metas().items()):
            method = http_method(cls, name)
            entry: dict[str, Any] = {
                "name": name,
                "title": connector_meta.humanise(name),
                "summary": _first_line(meta.input_model.__doc__),
                "method": method,
                "read_only": is_read_only(connector_id, name, method),
            }
            if profile and not exposure.allows(connector_id, name):
                entry["hidden_by"] = profile
            out.append(entry)
        with self._lock:
            self._actions[connector_id] = (version, out)
        return out

    def action_page(
        self, connector_id: str, *, q: str = "", offset: int = 0, limit: int = PAGE_SIZE
    ) -> dict[str, Any]:
        items = self.actions(connector_id)
        if q:
            needle = q.lower()
            items = [
                a
                for a in items
                if needle in a["name"].lower() or needle in (a.get("summary") or "").lower()
            ]
        limit = max(1, min(limit, PAGE_SIZE))
        page = items[offset : offset + limit]
        return {
            "connector_id": connector_id,
            "total": len(items),
            "offset": offset,
            "items": page,
            "profile": getattr(self._exposure(), "profile", None),
        }

    def action_schema(self, connector_id: str, action: str) -> dict[str, Any] | None:
        from node_wire_runtime.manifest import _schema_for

        cls = self.connector_class(connector_id)
        meta = cls.sdk_action_meta(action) if cls is not None else None
        if meta is None:
            return None
        version = _version(cls)
        key = (connector_id, action)
        with self._lock:
            hit = self._schemas.get(key)
            if hit and hit[0] == version:
                return hit[1]
        method = http_method(cls, action)
        schema = {
            "connector_id": connector_id,
            "action": action,
            "title": connector_meta.humanise(action),
            "description": (meta.input_model.__doc__ or "").strip(),
            "method": method,
            "read_only": is_read_only(connector_id, action, method),
            "input_schema": _strip_action(
                _schema_for(meta.input_model, strict=not meta.alias_tolerant)
            ),
            "output_schema": _schema_for(meta.output_model),
        }
        with self._lock:
            self._schemas[key] = (version, schema)
        return schema

    def readme(self, connector_id: str) -> str:
        cls = self.connector_class(connector_id)
        path = connector_meta.readme_path(cls) if cls is not None else None
        if path is None:
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")
        # Drop the SPDX header comment block.
        text = re.sub(r"\A\s*<!--.*?-->", "", text, flags=re.S)
        return re.sub(r"\A(\s*#?\s*SPDX[^\n]*\n|\s*#\s*\n)+", "", text).lstrip()
