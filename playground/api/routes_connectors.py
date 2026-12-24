# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Status and connector routes: summaries → actions → schema, Try it, Test connection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from typing import Any

from fastapi import APIRouter, Body, Request, Response

from playground.api.data import dumps, now
from playground.api.errors import PlaygroundError, not_found, validation
from playground.api.jobs import REPO
from playground.api.read_actions import PROBES, is_read_only
from playground.api.state import Playground, multitenant, tenant_of
from playground.engine.actions import call_action, config_arg, error_view
from node_wire_runtime.config_store import DEFAULT_TENANT

# Same rule as the UI's TENANT_ID (playground/web/src/lib/tenant.ts).
TENANT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def etag_json(request: Request, payload: Any) -> Response:
    """JSON with an ``ETag`` + ``Cache-Control: no-cache``; a matching ``If-None-Match`` → 304."""
    raw = json.dumps(payload, separators=(",", ":"), default=str).encode()
    tag = '"' + hashlib.sha1(raw, usedforsecurity=False).hexdigest()[:20] + '"'
    headers = {"ETag": tag, "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(content=raw, media_type="application/json", headers=headers)


def _fingerprint(pg: Playground, tenant: str, cid: str, name: str) -> str | None:
    doc = pg.factory().store.get(tenant, cid, name)
    if doc is None:
        return None
    from node_wire_runtime.tenant_persistence import list_secret_logical_keys

    keys = list_secret_logical_keys(tenant, cid, name)
    raw = json.dumps([doc, keys], sort_keys=True, default=str).encode()
    return hashlib.sha1(raw, usedforsecurity=False).hexdigest()


async def tenant_state(pg: Playground, tenant: str) -> dict[str, dict[str, Any]]:
    """Per connector: config names, whether any config's last test passed (and is current), and
    how many did and how many failed theirs (tests on a since-edited config count as untested)."""
    factory = pg.factory()
    configs = await asyncio.to_thread(factory.store.list, tenant)
    tests = await pg.db.all("SELECT * FROM config_tests WHERE tenant=?", (tenant,))
    by_cfg = {(t["connector_id"], t["config_name"]): t for t in tests}
    out: dict[str, dict[str, Any]] = {}
    for c in configs:
        cid, name = c["connector_id"], c["name"]
        entry = out.setdefault(
            cid,
            {
                "configs": [],
                "ready": False,
                "ready_count": 0,
                "failed_count": 0,
                "default": None,
            },
        )
        t = by_cfg.get((cid, name))
        current = bool(t and t["fingerprint"] == _fingerprint(pg, tenant, cid, name))
        ready = bool(current and t and t["passed"])
        failed = bool(current and t and not t["passed"])
        entry["configs"].append(name)
        if c.get("default"):
            entry["default"] = name
        entry["ready"] = entry["ready"] or ready
        entry["ready_count"] += int(ready)
        entry["failed_count"] += int(failed)
    return out


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()

    @r.get("/status")
    async def status() -> dict[str, Any]:
        from playground import mode
        from playground.api import models
        from playground.engine import llm

        proxy = os.environ.get("TOOLHIVE_MCP_URL", "").strip()
        return {
            "version": _version(),
            "multitenancy": multitenant(),
            "default_tenant": "__default__",
            "mcp_transport": "proxy" if proxy else "in-process",
            "claude_available": llm.available(),
            "mode": mode.mode(),
            "llm_models": [{"id": m["id"], "label": m["label"]} for m in models.CLAUDE_MODELS],
            "repo": "https://github.com/AOT-Technologies/node-wire",
        }

    @r.get("/tenants")
    async def tenants() -> dict[str, Any]:
        """Every tenant: those created in the playground (``tenants`` table) and those with a
        config in node-wire's store, each with its connectors and whether it can be switched off
        (only once it has a config: node-wire knows a tenant through its configs)."""
        store = pg.factory().store
        created = {r["id"] for r in await pg.db.all("SELECT id FROM tenants")}
        with_configs = set(await asyncio.to_thread(store.list_tenants))
        out = []
        for t in sorted((created | with_configs) - {DEFAULT_TENANT}):
            by: dict[str, list[str]] = {}
            if t in with_configs:
                for c in await asyncio.to_thread(store.list, t):
                    by.setdefault(c["connector_id"], []).append(c["name"])
            out.append(
                {
                    "id": t,
                    "connectors": by,
                    "enabled": store.is_tenant_enabled(t),
                    "has_configs": t in with_configs,
                }
            )
        return {"items": out, "multitenancy": multitenant()}

    @r.post("/tenants", status_code=201)
    async def create_tenant(body: dict = Body(...)) -> dict[str, Any]:
        """Create a tenant now; it needs no connector config to exist or to be used."""
        tid = str(body.get("id") or "").strip()
        if not TENANT_ID.match(tid):
            raise validation(
                "Tenant IDs are lowercase letters, numbers and hyphens, starting with a letter or "
                "number (at most 63 characters)."
            )
        if tid == DEFAULT_TENANT:
            raise validation("That tenant ID is reserved.")
        store = pg.factory().store
        if await asyncio.to_thread(store.has_tenant, tid) or await pg.db.one(
            "SELECT 1 AS x FROM tenants WHERE id=?", (tid,)
        ):
            raise PlaygroundError(
                "TENANT_EXISTS", f"There's already a tenant called {tid}.", status=409
            )
        try:
            await pg.db.execute("INSERT INTO tenants (id, created_at) VALUES (?, ?)", (tid, now()))
        except Exception:  # sqlite3.IntegrityError: created concurrently
            raise PlaygroundError(
                "TENANT_EXISTS", f"There's already a tenant called {tid}.", status=409
            ) from None
        return {"id": tid, "connectors": {}, "enabled": True, "has_configs": False}

    @r.delete("/tenants/{tid}")
    async def forget_tenant(tid: str) -> dict[str, Any]:
        """Remove a tenant from the playground's list. Its configs are deleted through ``/v1``
        first (the Tenants page does that); one that still has configs stays listed."""
        await pg.db.execute("DELETE FROM tenants WHERE id=?", (tid,))
        store = pg.factory().store
        return {"id": tid, "still_has_configs": await asyncio.to_thread(store.has_tenant, tid)}

    @r.get("/connectors")
    async def connectors(request: Request) -> Response:
        tenant = tenant_of(request)
        ids = await asyncio.to_thread(pg.catalog.connector_ids)
        state = await tenant_state(pg, tenant)
        items = []
        for cid in ids:
            s = dict(await asyncio.to_thread(pg.catalog.static_summary, cid))
            st = state.get(cid)
            s["status"] = "not_set_up" if not st else ("ready" if st["ready"] else "not_configured")
            s["configs"] = (st or {}).get("configs", [])
            s["default_config"] = (st or {}).get("default")
            s["ready_configs"] = (st or {}).get("ready_count", 0)
            s["failed_configs"] = (st or {}).get("failed_count", 0)
            items.append(s)
        return etag_json(request, {"tenant": tenant, "items": items})

    def _require(cid: str) -> Any:
        cls = pg.catalog.connector_class(cid)
        if cls is None:
            raise not_found(f"connector {cid}")
        return cls

    @r.get("/connectors/{cid}")
    async def connector(request: Request, cid: str, q: str = "", offset: int = 0) -> Response:
        await asyncio.to_thread(_require, cid)
        tenant = tenant_of(request)
        summary = await asyncio.to_thread(pg.catalog.static_summary, cid)
        page = await asyncio.to_thread(pg.catalog.action_page, cid, q=q, offset=max(0, offset))
        fields = await asyncio.to_thread(pg.catalog.config_fields, cid)
        configs = await asyncio.to_thread(pg.factory().store.list, tenant, cid)
        tests = await pg.db.all(
            "SELECT * FROM config_tests WHERE tenant=? AND connector_id=?", (tenant, cid)
        )
        by_name = {t["config_name"]: t for t in tests}
        cfg_out = []
        for c in configs:
            t = by_name.get(c["name"])
            current = t is not None and t["fingerprint"] == _fingerprint(pg, tenant, cid, c["name"])
            cfg_out.append(
                {
                    "name": c["name"],
                    "default": bool(c.get("default")),
                    "doc": c,
                    "test": _test_view(t) if current else None,
                    "ready": bool(current and t and t["passed"]),
                }
            )
        return etag_json(
            request,
            {
                "connector": summary,
                "config_fields": fields,
                "configs": cfg_out,
                "actions": page,
                "editable": multitenant() and tenant != "__default__",
            },
        )

    @r.get("/connectors/{cid}/readme")
    async def readme(request: Request, cid: str) -> Response:
        await asyncio.to_thread(_require, cid)
        text = await asyncio.to_thread(pg.catalog.readme, cid)
        return etag_json(request, {"connector_id": cid, "markdown": text})

    @r.get("/connectors/{cid}/export")
    async def export(cid: str) -> Response:
        """The connector as one file for another node-wire (deployed: admins only)."""
        from nw_cli.bundle import BundleError, export_connector

        try:
            out = await asyncio.to_thread(export_connector, REPO, cid)
        except BundleError as exc:
            raise validation(f"{exc}.") from None
        return Response(
            out.data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{out.filename}"',
                "Cache-Control": "no-store",
            },
        )

    @r.get("/connectors/{cid}/actions/{action}")
    async def action_schema(request: Request, cid: str, action: str) -> Response:
        await asyncio.to_thread(_require, cid)
        schema = await asyncio.to_thread(pg.catalog.action_schema, cid, action)
        if schema is None:
            raise not_found(f"action {cid}.{action}")
        return etag_json(request, schema)

    @r.post("/connectors/{cid}/actions/{action}/run")
    async def run_action(
        request: Request, cid: str, action: str, body: dict = Body(default={})
    ) -> dict[str, Any]:
        cls = await asyncio.to_thread(_require, cid)
        if cls.sdk_action_meta(action) is None:
            raise not_found(f"action {cid}.{action}")
        tenant = tenant_of(request)
        payload = body.get("input") or {}
        if not isinstance(payload, dict):
            raise PlaygroundError(
                "VALIDATION_ERROR", "input must be a JSON object", category="BUSINESS"
            )
        t0 = time.monotonic()
        response, used = await call_action(
            pg.factory(),
            connector_id=cid,
            action=action,
            payload=payload,
            tenant=tenant,
            config=body.get("config"),
        )
        data = response.model_dump(mode="json")
        return {
            "response": data,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "config_used": f"{tenant}/{used}" if used else None,
            "tenant": tenant,
            "error": None if response.success else error_view(response),
        }

    @r.post("/connectors/{cid}/test")
    async def test_connection(
        request: Request, cid: str, body: dict = Body(default={})
    ) -> dict[str, Any]:
        cls = await asyncio.to_thread(_require, cid)
        tenant = tenant_of(request)
        name = str(body.get("config") or "").strip()
        if not name:
            raise PlaygroundError("VALIDATION_ERROR", "config is required", category="BUSINESS")
        result = await _test(pg, cls, tenant, cid, name)
        fp = _fingerprint(pg, tenant, cid, name)
        await pg.db.execute(
            "INSERT INTO config_tests (tenant, connector_id, config_name, passed, live, stage, fingerprint,"
            " error_code, message, tested_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (tenant,"
            " connector_id, config_name) DO UPDATE SET passed=excluded.passed, live=excluded.live,"
            " stage=excluded.stage, fingerprint=excluded.fingerprint, error_code=excluded.error_code,"
            " message=excluded.message, tested_at=excluded.tested_at",
            (
                tenant,
                cid,
                name,
                int(result["passed"]),
                int(result["live"]),
                result["stage"],
                fp,
                result.get("error_code"),
                result.get("message"),
                result["tested_at"],
            ),
        )
        return result

    return r


def _test_view(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "passed": bool(t["passed"]),
        "live": bool(t["live"]),
        "stage": t["stage"],
        "error_code": t["error_code"],
        "message": t["message"],
        "tested_at": t["tested_at"],
    }


async def _test(pg: Playground, cls: Any, tenant: str, cid: str, name: str) -> dict[str, Any]:
    """Test connection: config complete → instance builds → safe read-only probe (if any)."""
    from node_wire_runtime.config_store import ConfigNotFoundError

    stamp = now()

    def fail(stage: str, code: str, message: str, error: Any = None) -> dict[str, Any]:
        return {
            "passed": False,
            "live": stage == "probe",
            "stage": stage,
            "error_code": code,
            "message": message,
            "error": error,
            "tested_at": stamp,
        }

    factory = pg.factory()
    try:
        record = factory.store.resolve(tenant, cid, config_arg(name))
    except ConfigNotFoundError:
        return fail("complete", "CONFIG_NOT_FOUND", f"No config named {name} for {tenant}.")
    fields = pg.catalog.config_fields(cid)
    doc_cfg = {
        **(record.raw.get("config") or {}),
        **{k: v for k, v in record.raw.items() if not isinstance(v, dict)},
    }
    missing_settings = [
        s["label"]
        for s in fields["settings"]
        if s["required"] and doc_cfg.get(s["key"]) in (None, "")
    ]
    try:
        instance = await factory.get(cid, tenant_id=tenant, config_name=config_arg(name))
    except Exception as exc:  # noqa: BLE001
        return fail("build", type(exc).__name__.upper(), f"The connector couldn't be built: {exc}")
    provider = getattr(
        instance, "_secret_provider", None
    )  # playground-only: check presence, never read out
    # Network-backed providers (Azure Key Vault) make one round trip per read: not on the loop.
    blocking = bool(getattr(provider, "blocking_io", False))
    missing_secrets = []
    for s in fields["secrets"]:
        if not s["required"]:
            continue
        try:
            if provider is None:
                value = None
            elif blocking:
                value = await asyncio.to_thread(provider.get_secret, s["key"])
            else:
                value = provider.get_secret(s["key"])
        except Exception:  # noqa: BLE001
            value = None
        if not value:
            missing_secrets.append(s["key"])
    if missing_settings or missing_secrets:
        parts = []
        if missing_settings:
            parts.append("fill in " + ", ".join(missing_settings))
        if missing_secrets:
            parts.append(
                "add the secret"
                + ("s " if len(missing_secrets) > 1 else " ")
                + ", ".join(missing_secrets)
            )
        return fail(
            "complete",
            "CONFIG_INVALID",
            "Config incomplete: " + "; ".join(parts) + ", then test again.",
        )
    probe = PROBES.get(cid)
    if probe is None:
        probe = _generated_probe(cls, cid)
    if probe is None:
        return {
            "passed": True,
            "live": False,
            "stage": "build",
            "error_code": None,
            "message": "configuration valid · no live call",
            "tested_at": stamp,
        }
    action, payload = probe
    response, _ = await call_action(
        factory, connector_id=cid, action=action, payload=payload, tenant=tenant, config=name
    )
    if not response.success:
        view = error_view(response)
        return fail("probe", view["code"], f"Live check {action} failed: {view['message']}", view)
    return {
        "passed": True,
        "live": True,
        "stage": "probe",
        "error_code": None,
        "message": f"Connected · {action} answered",
        "probe": action,
        "tested_at": stamp,
    }


def _generated_probe(cls: Any, cid: str) -> tuple[str, dict[str, Any]] | None:
    """Generated connectors: the first GET action that needs no input."""
    from playground.api.catalog import http_method

    for name, meta in sorted(cls.sdk_action_metas().items()):
        method = http_method(cls, name)
        if not is_read_only(cid, name, method) or method is None:
            continue
        schema = meta.input_model.model_json_schema()
        required = [f for f in schema.get("required", []) if f != "action"]
        if not required:
            return name, {}
    return None


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("node-wire")
    except Exception:  # noqa: BLE001
        return "dev"


__all__ = ["build_router", "etag_json", "dumps"]
