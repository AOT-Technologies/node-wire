#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable

import os
import sys
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from dotenv import load_dotenv

# Production: set NW_REST_LOAD_DOTENV=false to rely on injected env only (no .env file).
if os.environ.get("NW_REST_LOAD_DOTENV", "true").lower() not in ("0", "false", "no"):
    # Do not override existing os.environ keys (pytest/conftest injects values first).
    load_dotenv(override=False)

from bindings.factory import ConnectorFactory
from bindings.invoke import ActionNotExposed, ConnectorNotExposed, build_exposure, invoke
from node_wire_runtime.connector_registry import auto_register
from node_wire_runtime.manifest import build_manifest
from node_wire_runtime import ConnectorResponse
from node_wire_runtime.errors import ErrorCode, NodeWireError, http_status, reject
from node_wire_runtime.secrets.base import tenant_scoped_secret_key
from node_wire_runtime.exposure import ActionExposure
from node_wire_runtime.config_store import (
    DEFAULT_TENANT,
    ConfigNameConflictError,
    ConfigNotFoundError,
    ConfigStoreError,
    DefaultDeletionError,
    TenantDisabledError,
)
from node_wire_runtime.identity import (
    MissingTenantError,
    TenantIdentityMismatchError,
    check_tenancy_config,
    is_multitenancy_enabled,
    resolve_config_name,
    resolve_tenant_id,
    tenant_from_headers,
)
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from node_wire_runtime.policies.mcp_scope_policy import check_scope_policy_config
from node_wire_runtime.rate_limit import (
    RateLimitExceeded,
    get_per_identity_rate_limiter,
    global_rate_limiter,
    per_identity_rate_limit_enabled,
)

from bindings.rest_api.auth import (
    RestAuthMiddleware,
    get_request_identity_key,
    get_rest_caller_identity,
)
from bindings.rest_api.body_limit import MaxBodySizeMiddleware

logger = logging.getLogger("bindings.rest_api")
tracer = trace.get_tracer("bindings.rest_api")

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def _truthy_env(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def _playground_enabled() -> bool:
    """Return True when demo playground routes/static files should be mounted.

    Opt-in only: the playground runs connector actions with the server's credentials, so it
    never mounts just because a ``playground/`` directory sits next to the code.
    """
    return (
        _truthy_env(os.environ.get("NW_REST_PLAYGROUND_ENABLED"))
        and (_REPO_ROOT / "playground").is_dir()
    )


def _rest_auth_configured() -> bool:
    if _truthy_env(os.environ.get("NW_REST_AUTH_DISABLED")):
        return False
    return bool(os.environ.get("NW_REST_API_KEY") or os.environ.get("NW_REST_JWT_SECRET"))


def _mount_playground(app: FastAPI) -> None:
    """Mount the local playground (``/playground/`` UI, assets and ``/playground/api/*``).

    Opt-in (``NW_REST_PLAYGROUND_ENABLED``) and checkout-only; refused when REST auth is
    configured unless ``NW_REST_PLAYGROUND_ALLOW_WITH_AUTH`` is also set.
    """
    if not _playground_enabled():
        logger.info(
            "REST playground disabled",
            extra={"reason": "set NW_REST_PLAYGROUND_ENABLED=true to enable (checkout only)"},
        )
        return
    # Simplified: skip rather than crash, so a development flag cannot take a server down.
    if _rest_auth_configured() and not _truthy_env(
        os.environ.get("NW_REST_PLAYGROUND_ALLOW_WITH_AUTH")
    ):
        logger.error(
            "REST playground NOT mounted: REST authentication is configured. "
            "Set NW_REST_PLAYGROUND_ALLOW_WITH_AUTH=true to mount it anyway "
            "(its API is then public on this server)."
        )
        return

    if str(_REPO_ROOT) not in sys.path:
        sys.path.append(str(_REPO_ROOT))
    try:
        from playground.api import mount  # noqa: E402
    except ImportError as exc:
        logger.warning(
            "Playground directory present but its API could not be imported; skipping",
            extra={"error": str(exc)},
        )
        return

    # Looked up on each call, not bound now, so a patched get_factory/get_exposure (tests) is
    # the one the playground sees too.
    def factory() -> Any:
        return get_factory()

    def exposure() -> Any:
        return get_exposure()

    mount(app, factory_getter=factory, exposure_getter=exposure)
    logger.info("REST playground mounted at /playground")


app = FastAPI(title="Node Wire - REST API")


class Rejected(HTTPException):
    """A REST call refused before (or instead of) running the connector.

    Mapped, logged and traced by the runtime (:func:`node_wire_runtime.errors.reject`). The
    body is the ConnectorResponse envelope, plus ``detail`` (the message) for clients written
    against the plain FastAPI errors; the status is the one REST has always returned for it.
    """

    def __init__(
        self,
        exc: BaseException,
        status: int,
        *,
        connector_id: str = "",
        action: str = "",
        tenant_id: str = "",
        headers: Dict[str, str] | None = None,
    ) -> None:
        self.response = reject(exc, connector_id=connector_id, action=action, tenant_id=tenant_id)
        super().__init__(status_code=status, detail=self.response.message, headers=headers)


@app.exception_handler(Rejected)
async def _rejected(_: Request, exc: Rejected) -> JSONResponse:
    body = {**exc.response.model_dump(mode="json"), "detail": exc.detail}
    return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)


check_scope_policy_config()
check_tenancy_config(("NW_REST_API_KEY",))
FastAPIInstrumentor.instrument_app(app)
_max_body_bytes = int(os.environ.get("NW_REST_MAX_BODY_BYTES", "10485760"))
# Body limit runs outermost (added last); auth is next; protects /connectors/* and /v1/*.
app.add_middleware(RestAuthMiddleware)
app.add_middleware(MaxBodySizeMiddleware, max_body_bytes=_max_body_bytes)

_mount_playground(app)

_factory: ConnectorFactory | None = None
_exposure: ActionExposure | None = None


def get_factory() -> ConnectorFactory:
    global _factory
    if _factory is None:
        _factory = ConnectorFactory()
        auto_register()
        _factory.load()
        from node_wire_runtime.tenant_persistence import load_tenants

        load_tenants(_factory.store)
    return _factory


def get_exposure() -> ActionExposure:
    global _exposure
    if _exposure is None:
        _exposure = build_exposure(get_factory(), "rest")
    return _exposure


def _persist_tenants(factory_dep: ConnectorFactory) -> None:
    from node_wire_runtime.tenant_persistence import save_tenants

    save_tenants(factory_dep.store)


def _saved_docs(factory_dep: ConnectorFactory, tenant_id: str, cid: str) -> Dict[str, Any]:
    """Stored documents by name. Not ``resolve``: it refuses a disabled tenant, which is still
    editable."""
    docs = factory_dep.store.export_all().get(tenant_id, {}).get(cid, [])
    return {d["name"]: d for d in docs}


def _guard_new_name(
    factory_dep: ConnectorFactory,
    tenant_id: str,
    cid: str,
    name: str,
    planned: Iterable[tuple[str, str, str]] = (),
) -> None:
    """Refuse a new config or secret name that spells the same environment variables as another
    one, in any tenant (``acme``/``smtp_default`` and ``acme_smtp``/``default``)."""
    from node_wire_runtime.tenant_persistence import list_secret_scopes

    def spelled(scope: tuple[str, str, str]) -> str:
        return tenant_scoped_secret_key(scope[0], scope[1], "", config_name=scope[2])

    mine = (tenant_id, cid, name)
    others = {*factory_dep.store.scopes(), *list_secret_scopes(), *planned}
    if any(o != mine and o[0] != DEFAULT_TENANT and spelled(o) == spelled(mine) for o in others):
        # Says nothing about the other one: it may belong to another tenant.
        raise ConfigNameConflictError(
            f"config name {name!r} is not available: its secret names are already in use"
        )


def _guard_address_change(
    factory_dep: ConnectorFactory,
    tenant_id: str,
    cid: str,
    name: str,
    body: Dict[str, Any],
    secrets: Dict[str, str] | None,
) -> None:
    """Refuse an update that moves a config to a new address but keeps its saved secrets
    (see :mod:`bindings.rest_api.config_guard`). Runs in the write's thread hop."""
    from node_wire_runtime.tenant_persistence import list_secret_logical_keys

    from bindings.rest_api import config_guard

    current = _saved_docs(factory_dep, tenant_id, cid).get(name)
    if current is None:
        return
    changed = config_guard.changed_addresses(current, body)
    missing = config_guard.secrets_to_resupply(
        list_secret_logical_keys(tenant_id, cid, name), secrets, changed
    )
    if missing:
        raise Rejected(
            NodeWireError(
                ErrorCode.VALIDATION_ERROR,
                config_guard.message(changed, len(missing)),
                details={**config_guard.details(changed, missing), "config": f"{cid}/{name}"},
            ),
            400,
        )


def _guard_bulk_replace(factory_dep: ConnectorFactory, tenant_id: str, connectors: Any) -> None:
    """Bulk init carries no secrets, so it may not move or drop a config that has saved ones
    (a dropped config's secrets stay behind for whoever re-creates its name)."""
    from node_wire_runtime.tenant_persistence import list_secret_scopes

    if not isinstance(connectors, dict):
        return  # the store rejects the payload
    planned = {
        (tenant_id, cid, d["name"])
        for cid, docs in connectors.items()
        if isinstance(docs, list)
        for d in docs
        if isinstance(d, dict) and isinstance(d.get("name"), str)
    }
    for cid in set(factory_dep.store.export_all().get(tenant_id, {})) | set(connectors):
        old = _saved_docs(factory_dep, tenant_id, cid)
        docs = connectors.get(cid, [])
        if not isinstance(docs, list):
            continue  # the store rejects the payload
        new = {d["name"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("name"), str)}
        saved = {n for t, c, n in list_secret_scopes() if (t, c) == (tenant_id, cid)}
        dropped = sorted(n for n in old if n not in new and n.strip() in saved)
        if dropped:
            raise Rejected(
                NodeWireError(
                    ErrorCode.VALIDATION_ERROR,
                    "Init would drop configs that have saved secrets. Delete them first "
                    "(DELETE /v1/connectors/{connector}/configs/{name}).",
                    details={"configs_with_secrets": [f"{cid}/{n}" for n in dropped]},
                ),
                400,
            )
        for name, doc in new.items():
            if name in old:
                _guard_address_change(factory_dep, tenant_id, cid, name, doc, None)
            else:
                _guard_new_name(factory_dep, tenant_id, cid, name, planned)


def _pop_secrets(doc: Dict[str, Any]) -> Dict[str, str] | None:
    """Extract secrets from a config body.

    Returns ``None`` when the client omitted ``secrets`` (config-only update).
    Returns a (possibly empty) dict when ``secrets`` was present — empty means
    validate required secrets against existing values for that config only.
    """
    if "secrets" not in doc:
        return None
    raw = doc.pop("secrets")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise Rejected(
            NodeWireError(ErrorCode.VALIDATION_ERROR, "secrets must be a JSON object"), 400
        )
    return {str(k): str(v) for k, v in raw.items() if v is not None and str(v).strip()}


async def check_rate_limit() -> None:
    try:
        # Skip rate limiting if disabled
        if os.environ.get("NW_RATE_LIMIT_DISABLED", "false").lower() not in ("true", "1", "yes"):
            await global_rate_limiter.acquire()
    except RateLimitExceeded as exc:
        raise Rejected(NodeWireError(ErrorCode.RATE_LIMIT_EXCEEDED, str(exc)), 429)


@app.get("/health", tags=["system"])
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", tags=["system"])
async def ready() -> Dict[str, str]:
    try:
        # The first call loads YAML and the tenants file: keep that off the event loop.
        factory = await asyncio.to_thread(get_factory)
        if not factory.list_for_protocol("rest") and not factory.list_for_protocol("grpc"):
            raise HTTPException(status_code=503, detail="no connectors loaded")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Readiness check failed: %s", exc)
        raise HTTPException(status_code=503, detail="factory not ready")
    return {"status": "ready"}


# --- Runtime connector config API (thin wrappers over ConnectorConfigStore) ---
# Tenant scope comes from the tenant header (never the path). RestAuthMiddleware
# authenticates; every /v1 route also declares the scope it needs (_requires).


def _reject_default_tenant_write(tenant_id: str) -> None:
    """``__default__`` is YAML-only. API writes to it are rejected in both tenancy modes."""
    if tenant_id == DEFAULT_TENANT:
        raise ConfigStoreError(
            "__default__ configs are read-only via the API; edit connectors.yaml"
        )


def _init_payload_keeping_default(store: Any, full_payload: Any) -> Any:
    """``store.init`` replaces every tenant: refuse ``__default__`` in the payload and
    carry the YAML-sourced ``__default__`` configs over unchanged."""
    if not isinstance(full_payload, dict):
        return full_payload
    if DEFAULT_TENANT in full_payload:
        _reject_default_tenant_write(DEFAULT_TENANT)
    current_default = store.export_all().get(DEFAULT_TENANT)
    if current_default:
        return {**full_payload, DEFAULT_TENANT: current_default}
    return full_payload


def _config_tenant(request: Request) -> str:
    try:
        return resolve_tenant_id(
            headers=request.headers, jwt_identity=get_rest_caller_identity(request)
        )
    except MissingTenantError as exc:
        raise Rejected(exc, 400) from exc
    except TenantIdentityMismatchError as exc:
        raise Rejected(exc, 403) from exc


# Admin scopes for /v1. nw:platform:admin satisfies every one of them; the connector
# wildcard "*" does not (it grants invocation, not the admin plane).
SCOPE_CONFIG_READ = "nw:config:read"
SCOPE_CONFIG_WRITE = "nw:config:write"
SCOPE_SECRETS_WRITE = "nw:secrets:write"
SCOPE_PLATFORM_ADMIN = "nw:platform:admin"


def _authorize(request: Request, scope: str, *, tenant_id: str | None = None) -> None:
    """403 unless the caller holds ``scope`` and, for a tenant route, carries that tenant.

    Only a platform admin acts on a tenant other than its JWT tenant claim, so API keys and
    tenantless JWTs need admin for tenant routes, and so does single-tenant ``__default__``.
    """
    if _truthy(os.environ.get("NW_REST_AUTH_DISABLED")):
        return
    identity = get_rest_caller_identity(request)
    scopes = set(identity.scopes) if identity is not None else set()
    admin = SCOPE_PLATFORM_ADMIN in scopes
    if not admin and scope not in scopes:
        # The scope goes in details (returned, not logged): reject() logs the message.
        denied = NodeWireError(
            ErrorCode.POLICY_DENIED, "required scope missing", details={"required_scope": scope}
        )
        raise Rejected(denied, 403)
    if tenant_id is not None and not admin:
        if identity is None or identity.tenant_id != tenant_id:
            raise Rejected(
                NodeWireError(ErrorCode.POLICY_DENIED, "caller is not bound to this tenant"), 403
            )


def _requires(scope: str, *, tenant_bound: bool = True) -> Any:
    """Route dependency declaring the scope a /v1 route needs (checked by a route-table test)."""

    def dependency(request: Request) -> None:
        # Scope first, so a caller without it gets 403 rather than a tenant-resolution error.
        _authorize(request, scope)
        if tenant_bound:
            _authorize(request, scope, tenant_id=_config_tenant(request))

    dependency.nw_scope = scope  # type: ignore[attr-defined]
    return Depends(dependency)


def _audit_config_change(
    request: Request,
    *,
    action: str,
    tenant_id: str,
    connector_id: str | None = None,
    config_name: str | None = None,
    key_count: int = 0,
) -> None:
    """One audit line per config/secret change: who, where, and how many secret keys.

    Simplified: a count, not key names; names come from the secrets dict, which
    CodeQL treats as sensitive (py/clear-text-logging-sensitive-data).
    """
    identity = get_rest_caller_identity(request)
    # Inline replace so CodeQL treats newline stripping as a sanitizer.
    logger.info(
        "Config change | op=%s | principal=%s | tenant_id=%s | connector=%s | config_name=%s"
        " | keys_changed=%d",
        str(action).replace("\r", " ").replace("\n", " "),
        str(identity.principal if identity else "-").replace("\r", " ").replace("\n", " "),
        str(tenant_id).replace("\r", " ").replace("\n", " "),
        str(connector_id or "-").replace("\r", " ").replace("\n", " "),
        str(config_name or "-").replace("\r", " ").replace("\n", " "),
        key_count,
        extra={"audit_event": "config_change"},
    )


def _log_tenant_action(
    *,
    action: str,
    tenant_id: str,
    connector_id: str | None = None,
    config_name: str | None = None,
) -> None:
    """Emit tenant context when multitenancy is on (visible in default formatters)."""
    if not is_multitenancy_enabled():
        return
    # Inline replace so CodeQL treats newline stripping as a sanitizer.
    logger.info(
        "Tenant config | op=%s | tenant_id=%s | connector=%s | config_name=%s",
        str(action).replace("\r", " ").replace("\n", " "),
        str(tenant_id).replace("\r", " ").replace("\n", " "),
        str(connector_id or "-").replace("\r", " ").replace("\n", " "),
        str(config_name or "(default)").replace("\r", " ").replace("\n", " "),
    )


def _map_config_error(exc: Exception) -> HTTPException:
    """Config-store failures: their catalogue codes, with the statuses REST has always used."""
    for exc_type, status in (
        (MissingTenantError, 400),
        (TenantDisabledError, 403),
        (ConfigNameConflictError, 409),
        (DefaultDeletionError, 400),
        (ConfigNotFoundError, 404),
        (ConfigStoreError, 400),
    ):
        if isinstance(exc, exc_type):
            return Rejected(exc, status)
    raise exc


# Per-tenant init is a tenant config write; the headerless full init needs platform admin
# (checked below, and fail-closed even with REST auth disabled).
@app.post(
    "/v1/config/init",
    tags=["config"],
    dependencies=[_requires(SCOPE_CONFIG_WRITE, tenant_bound=False)],
)
async def config_init(
    request: Request,
    payload: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    """Bulk init. With the tenant header: payload is that tenant's
    ``{connector_id: [docs]}`` map. Without it, when multitenancy is on:
    full multi-tenant payload, platform-admin only. Single-tenant mode targets
    ``__default__``, which is YAML-only, so it is refused."""
    header_tenant = tenant_from_headers(request.headers)
    if is_multitenancy_enabled() and not header_tenant:
        identity = get_rest_caller_identity(request)
        scopes = identity.scopes if identity is not None else ()
        if SCOPE_PLATFORM_ADMIN not in scopes:
            raise Rejected(
                NodeWireError(ErrorCode.POLICY_DENIED, "platform admin scope required"),
                403,
            )
        try:

            def _replace_all() -> None:
                full = _init_payload_keeping_default(factory_dep.store, payload)
                if isinstance(full, dict):
                    for tid in set(factory_dep.store.export_all()) | set(full):
                        if tid != DEFAULT_TENANT:
                            _guard_bulk_replace(factory_dep, tid, full.get(tid, {}))
                factory_dep.store.init(full)

            await asyncio.to_thread(_replace_all)
            await asyncio.to_thread(_persist_tenants, factory_dep)
        except Exception as exc:  # noqa: BLE001
            raise _map_config_error(exc)
        _audit_config_change(request, action="config.init", tenant_id="*")
        return JSONResponse(status_code=200, content={"status": "ok"})

    tenant_id = _config_tenant(request)
    _authorize(request, SCOPE_CONFIG_WRITE, tenant_id=tenant_id)
    try:
        _reject_default_tenant_write(tenant_id)

        def _replace_tenant() -> None:
            _guard_bulk_replace(factory_dep, tenant_id, payload)
            factory_dep.store.replace_tenant(tenant_id, payload)

        await asyncio.to_thread(_replace_tenant)
        await asyncio.to_thread(_persist_tenants, factory_dep)
    except Exception as exc:  # noqa: BLE001
        raise _map_config_error(exc)
    _audit_config_change(request, action="config.init", tenant_id=tenant_id)
    return JSONResponse(status_code=200, content={"status": "ok"})


@app.get(
    "/v1/tenants",
    tags=["config"],
    dependencies=[_requires(SCOPE_PLATFORM_ADMIN, tenant_bound=False)],
)
async def list_tenants(
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    """Every tenant with a config (``tenants``), and which of them are switched off (``disabled``)."""
    store = factory_dep.store
    return JSONResponse(
        status_code=200,
        content={"tenants": store.list_tenants(), "disabled": store.disabled_tenants()},
    )


@app.put(
    "/v1/tenants/{tenant_id}/enabled",
    tags=["config"],
    dependencies=[_requires(SCOPE_PLATFORM_ADMIN, tenant_bound=False)],
)
async def set_tenant_enabled(
    tenant_id: str,
    request: Request,
    payload: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    """Switch a tenant off or on (body ``{"enabled": false}``). A disabled tenant keeps its configs
    and secrets, but every connector call for it fails with ``TENANT_DISABLED`` on every transport."""
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise Rejected(
            NodeWireError(ErrorCode.VALIDATION_ERROR, "body.enabled must be true or false"), 400
        )
    try:
        factory_dep.store.set_tenant_enabled(tenant_id, enabled)
        await asyncio.to_thread(_persist_tenants, factory_dep)
    except ConfigStoreError as exc:
        raise _map_config_error(exc)
    _audit_config_change(
        request, action="tenant.enable" if enabled else "tenant.disable", tenant_id=tenant_id
    )
    return JSONResponse(status_code=200, content={"tenant": tenant_id, "enabled": enabled})


@app.put(
    "/v1/connectors/{cid}/secrets", tags=["config"], dependencies=[_requires(SCOPE_SECRETS_WRITE)]
)
async def secrets_upsert(
    cid: str,
    request: Request,
    payload: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    from node_wire_runtime.tenant_persistence import list_secret_scopes, upsert_tenant_secrets

    tenant_id = _config_tenant(request)
    secrets = payload.get("secrets")
    if not isinstance(secrets, dict):
        raise Rejected(
            NodeWireError(ErrorCode.VALIDATION_ERROR, "body.secrets must be a JSON object"), 400
        )
    config_name = str(
        payload.get("config_name") or request.query_params.get("config_name") or ""
    ).strip()
    if not config_name:
        raise HTTPException(
            status_code=400,
            detail="config_name is required (body.config_name or ?config_name=)",
        )
    try:
        _reject_default_tenant_write(tenant_id)

        # tenant_persistence._lock is held by save_tenants during file writes; wait in a thread.
        def _write() -> Any:
            known = {*factory_dep.store.scopes(), *list_secret_scopes()}
            if (tenant_id, cid, config_name) not in {(t, c, n.strip()) for t, c, n in known}:
                _guard_new_name(factory_dep, tenant_id, cid, config_name)
            return upsert_tenant_secrets(
                tenant_id,
                cid,
                {str(k): str(v) for k, v in secrets.items()},
                config_name=config_name,
            )

        keys = await asyncio.to_thread(_write)
    except ConfigStoreError as exc:
        raise _map_config_error(exc) from exc
    except ValueError as exc:
        raise Rejected(NodeWireError(ErrorCode.VALIDATION_ERROR, str(exc)), 400) from exc
    factory_dep.invalidate_configs(tenant_id, cid, [config_name])
    await asyncio.to_thread(_persist_tenants, factory_dep)
    _audit_config_change(
        request,
        action="secrets.upsert",
        tenant_id=tenant_id,
        connector_id=cid,
        config_name=config_name,
        key_count=len(secrets),
    )
    return JSONResponse(status_code=200, content={"keys": keys, "config_name": config_name})


@app.get(
    "/v1/connectors/{cid}/secrets", tags=["config"], dependencies=[_requires(SCOPE_CONFIG_READ)]
)
async def secrets_list_keys(
    cid: str,
    request: Request,
    config_name: str = "",
) -> JSONResponse:
    from node_wire_runtime.tenant_persistence import list_secret_logical_keys

    tenant_id = _config_tenant(request)
    name = (config_name or request.query_params.get("config_name") or "").strip()
    if not name:
        raise HTTPException(
            status_code=400,
            detail="config_name query parameter is required",
        )
    keys = await asyncio.to_thread(list_secret_logical_keys, tenant_id, cid, name)
    return JSONResponse(status_code=200, content={"keys": keys, "config_name": name})


@app.post(
    "/v1/connectors/{cid}/configs", tags=["config"], dependencies=[_requires(SCOPE_CONFIG_WRITE)]
)
async def config_create(
    cid: str,
    request: Request,
    doc: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    from node_wire_runtime.tenant_persistence import upsert_tenant_secrets

    try:
        tenant_id = _config_tenant(request)
        _reject_default_tenant_write(tenant_id)
        body = dict(doc)
        secrets = _pop_secrets(body)
        config_name = str(body.get("name") or "").strip()
        if secrets is not None:
            _authorize(request, SCOPE_SECRETS_WRITE, tenant_id=tenant_id)

        # One thread hop for the whole block: it takes tenant_persistence._lock (held by
        # save_tenants during file writes), and stays atomic relative to other requests.
        def _write() -> Any:
            name = body.get("name")
            if isinstance(name, str):
                existing = _saved_docs(factory_dep, tenant_id, cid)
                if name in existing:  # falls back to an update below: same rule as PUT
                    _guard_address_change(factory_dep, tenant_id, cid, name, body, secrets)
                else:
                    _guard_new_name(factory_dep, tenant_id, cid, name)
            if secrets is not None:
                try:
                    upsert_tenant_secrets(tenant_id, cid, secrets, config_name=config_name)
                except ValueError as exc:
                    raise Rejected(
                        NodeWireError(ErrorCode.VALIDATION_ERROR, str(exc)), 400
                    ) from exc
            try:
                return factory_dep.store.create(tenant_id, cid, body)
            except ConfigNameConflictError:
                name = str(body.get("name") or "")
                return factory_dep.store.update(tenant_id, cid, name, body)

        record = await asyncio.to_thread(_write)
        await asyncio.to_thread(_persist_tenants, factory_dep)
        _audit_config_change(
            request,
            action="config.create",
            tenant_id=tenant_id,
            connector_id=cid,
            config_name=record.name,
            key_count=len(secrets or {}),
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _map_config_error(exc)
    return JSONResponse(status_code=201, content={"name": record.name, "default": record.default})


@app.get(
    "/v1/connectors/{cid}/configs", tags=["config"], dependencies=[_requires(SCOPE_CONFIG_READ)]
)
async def config_list(
    cid: str,
    request: Request,
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    # No per-list INFO: playground dropdown refresh would flood the terminal.
    tenant_id = _config_tenant(request)
    return JSONResponse(status_code=200, content=factory_dep.store.list(tenant_id, cid))


@app.get(
    "/v1/connectors/{cid}/configs/{name}",
    tags=["config"],
    dependencies=[_requires(SCOPE_CONFIG_READ)],
)
async def config_get(
    cid: str,
    name: str,
    request: Request,
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    tenant_id = _config_tenant(request)
    doc = factory_dep.store.get(tenant_id, cid, name)
    if doc is None:
        raise Rejected(NodeWireError(ErrorCode.CONFIG_NOT_FOUND, "Config not found"), 404)
    return JSONResponse(status_code=200, content=doc)


@app.put(
    "/v1/connectors/{cid}/configs/{name}",
    tags=["config"],
    dependencies=[_requires(SCOPE_CONFIG_WRITE)],
)
async def config_update(
    cid: str,
    name: str,
    request: Request,
    doc: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    from node_wire_runtime.tenant_persistence import upsert_tenant_secrets

    try:
        tenant_id = _config_tenant(request)
        _reject_default_tenant_write(tenant_id)
        body = dict(doc)
        secrets = _pop_secrets(body)
        if secrets:
            _authorize(request, SCOPE_SECRETS_WRITE, tenant_id=tenant_id)

        # Same single thread hop as config_create.
        def _write() -> Any:
            _guard_address_change(factory_dep, tenant_id, cid, name, body, secrets)
            if secrets:
                try:
                    upsert_tenant_secrets(tenant_id, cid, secrets, config_name=name)
                except ValueError as exc:
                    raise Rejected(
                        NodeWireError(ErrorCode.VALIDATION_ERROR, str(exc)), 400
                    ) from exc
            return factory_dep.store.update(tenant_id, cid, name, body)

        record = await asyncio.to_thread(_write)
        await asyncio.to_thread(_persist_tenants, factory_dep)
        _audit_config_change(
            request,
            action="config.update",
            tenant_id=tenant_id,
            connector_id=cid,
            config_name=name,
            key_count=len(secrets or {}),
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _map_config_error(exc)
    return JSONResponse(status_code=200, content={"name": record.name, "default": record.default})


@app.delete(
    "/v1/connectors/{cid}/configs/{name}",
    tags=["config"],
    dependencies=[_requires(SCOPE_CONFIG_WRITE)],
)
async def config_delete(
    cid: str,
    name: str,
    request: Request,
    new_default: str | None = None,
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    try:
        tenant_id = _config_tenant(request)
        _reject_default_tenant_write(tenant_id)
        from node_wire_runtime.tenant_persistence import (
            clear_config_secrets,
            clear_tenant_connector_secrets,
        )

        # One thread hop: the clears take tenant_persistence._lock (held during file writes).
        def _delete() -> None:
            factory_dep.store.delete(tenant_id, cid, name, new_default=new_default)
            # Secrets are per named config; clear this config's vault.
            clear_config_secrets(tenant_id, cid, name)
            if not factory_dep.store.has_config(tenant_id, cid):
                clear_tenant_connector_secrets(tenant_id, cid)

        await asyncio.to_thread(_delete)
        await asyncio.to_thread(_persist_tenants, factory_dep)
        _audit_config_change(
            request, action="config.delete", tenant_id=tenant_id, connector_id=cid, config_name=name
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_config_error(exc)
    return JSONResponse(status_code=200, content={"status": "ok"})


@app.put(
    "/v1/connectors/{cid}/configs/{name}/default",
    tags=["config"],
    dependencies=[_requires(SCOPE_CONFIG_WRITE)],
)
async def config_set_default(
    cid: str,
    name: str,
    request: Request,
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    try:
        tenant_id = _config_tenant(request)
        _reject_default_tenant_write(tenant_id)
        factory_dep.store.set_default(tenant_id, cid, name)
        await asyncio.to_thread(_persist_tenants, factory_dep)
        _audit_config_change(
            request,
            action="config.set_default",
            tenant_id=tenant_id,
            connector_id=cid,
            config_name=name,
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_config_error(exc)
    return JSONResponse(status_code=200, content={"status": "ok"})


def _truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def _make_endpoint(cid: str, act: str) -> Any:
    async def endpoint(
        request: Request,
        payload: Dict[str, Any],
        factory_dep: ConnectorFactory = Depends(get_factory),
        _: None = Depends(check_rate_limit),
    ) -> JSONResponse:
        """
        Concrete endpoint for a specific connector/action, e.g.
        POST /connectors/http_generic/request
        """
        span = trace.get_current_span()
        span.set_attribute("connector.id", cid)
        span.set_attribute("connector.action", act)

        rest_id = get_rest_caller_identity(request)
        try:
            tenant_id = resolve_tenant_id(headers=request.headers, jwt_identity=rest_id)
        except MissingTenantError as exc:
            raise Rejected(exc, 400, connector_id=cid, action=act) from exc
        except TenantIdentityMismatchError as exc:
            raise Rejected(exc, 403, connector_id=cid, action=act) from exc

        run_payload = dict(payload)
        # config_name is a resolution-time argument, never a connector input.
        # Suppressed when multitenancy is disabled so legacy path is always used.
        config_name = resolve_config_name(run_payload.pop("config_name", None))
        _log_tenant_action(
            action=f"rest.{act}",
            tenant_id=tenant_id,
            connector_id=cid,
            config_name=config_name,
        )

        if per_identity_rate_limit_enabled():
            limiter = get_per_identity_rate_limiter()
            # PBKDF2 on a cache miss costs ~0.5 s of CPU: keep it off the event loop.
            identity_key = await asyncio.to_thread(get_request_identity_key, request)
            rate_key = f"{tenant_id}:{cid}:{act}:{identity_key}"
            result = limiter.consume(rate_key)
            if not result.allowed:
                raise Rejected(
                    NodeWireError(ErrorCode.RATE_LIMIT_EXCEEDED, "Rate limit exceeded"),
                    429,
                    connector_id=cid,
                    action=act,
                    tenant_id=tenant_id,
                    headers={"Retry-After": str(result.retry_after_seconds)},
                )

        try:
            response: ConnectorResponse = await invoke(
                factory_dep,
                connector_id=cid,
                action=act,
                payload=run_payload,
                protocol="rest",
                tenant_id=tenant_id,
                exposure=get_exposure(),
                config_name=config_name,
                principal=rest_id.principal if rest_id else None,
                scopes=rest_id.scopes if rest_id else None,
            )
        except ActionNotExposed as exc:
            raise Rejected(
                NodeWireError(ErrorCode.ACTION_NOT_EXPOSED, str(exc)),
                404,
                connector_id=cid,
                action=act,
                tenant_id=tenant_id,
            )
        except ConnectorNotExposed:
            raise Rejected(
                NodeWireError(
                    ErrorCode.CONNECTOR_NOT_AVAILABLE, "Connector not available for REST"
                ),
                404,
                connector_id=cid,
                action=act,
                tenant_id=tenant_id,
            )
        except TenantDisabledError as exc:
            raise Rejected(
                NodeWireError(ErrorCode.TENANT_DISABLED, str(exc)),
                403,
                connector_id=cid,
                action=act,
                tenant_id=tenant_id,
            ) from exc
        except ConfigNotFoundError:
            # Unknown scope and unknown config name return the same body so config
            # names cannot be enumerated (fail-closed).
            raise Rejected(
                NodeWireError(
                    ErrorCode.CONFIG_NOT_FOUND,
                    "No connector configuration for this tenant. "
                    "Use Add config on this connector page.",
                ),
                403,
                connector_id=cid,
                action=act,
                tenant_id=tenant_id,
            )
        except ValueError as exc:
            raise Rejected(
                NodeWireError(ErrorCode.VALIDATION_ERROR, str(exc)),
                400,
                connector_id=cid,
                action=act,
                tenant_id=tenant_id,
            ) from exc
        status = http_status(response.error_category)

        if not response.success:
            span.set_status(Status(StatusCode.ERROR))
            if response.error_category is not None:
                span.set_attribute("aot.error.category", response.error_category.value)
            if response.error_code is not None:
                span.set_attribute("aot.error.code", response.error_code)

        return JSONResponse(
            status_code=status,
            content=response.model_dump(),
        )

    return endpoint


def _build_dynamic_routes() -> None:
    factory = get_factory()
    exposure = get_exposure()  # a bad profile stops startup here

    connectors = factory.list_for_protocol("rest")
    manifest = build_manifest(connectors)

    for entry in manifest:
        connector_id = entry["connector_id"]
        action = entry["action"]
        if not exposure.allows(connector_id, action):
            continue

        # For REST, let the runtime perform full Pydantic validation.
        # We accept an arbitrary JSON object as the payload and forward it
        # directly to connector.run(...).
        route_path = f"/connectors/{connector_id}/{action}"
        app.post(route_path, name=f"{connector_id}_{action}")(_make_endpoint(connector_id, action))


_build_dynamic_routes()
