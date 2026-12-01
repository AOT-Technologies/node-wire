#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

import os
import sys
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

# Production: set NW_REST_LOAD_DOTENV=false to rely on injected env only (no .env file).
if os.environ.get("NW_REST_LOAD_DOTENV", "true").lower() not in ("0", "false", "no"):
    # Do not override existing os.environ keys (pytest/conftest injects values first).
    load_dotenv(override=False)

from bindings.factory import ConnectorFactory
from bindings.invoke import ActionNotExposed, ConnectorNotExposed, build_exposure, invoke
from node_wire_runtime.connector_registry import auto_register
from node_wire_runtime.manifest import build_manifest
from node_wire_runtime.tenant_persistence import REQUIRED_SECRETS_BY_CONNECTOR
from node_wire_runtime import ConnectorResponse
from node_wire_runtime.errors import ErrorCode, NodeWireError, http_status, reject
from node_wire_runtime.exposure import ActionExposure
from node_wire_runtime.config_store import (
    DEFAULT_TENANT,
    ConfigNameConflictError,
    ConfigNotFoundError,
    ConfigStoreError,
    DefaultDeletionError,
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


_HTTP_VERBS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def _http_method(connector_cls: Any, action: str) -> Optional[str]:
    # Simplified: generated REST actions call execute_rest(method="GET", ...), so the verb is a
    # constant of the action's code. No schema field carries it; hand-written connectors have
    # none of these constants and get no badge.
    meta = connector_cls.sdk_action_metas().get(action)
    code = getattr(getattr(connector_cls, meta.fn_name, None), "__code__", None) if meta else None
    found = _HTTP_VERBS & set(code.co_consts if code else ())
    return next(iter(found)) if len(found) == 1 else None


# Simplified: building the schema of every action takes about 3 s for 2,400 of them, and the result only
# changes with the set of connector classes, which is fixed for the life of the process. So it is built once
# (per set) and reused; the lock keeps a request that arrives during the warm-up from building it again.
_playground_manifest_cache: Dict[Any, List[Dict[str, Any]]] = {}
_playground_manifest_lock = threading.Lock()


def _playground_manifest(connectors: List[Any]) -> List[Dict[str, Any]]:
    key = tuple((c.connector_id, type(c)) for c in connectors)
    with _playground_manifest_lock:
        found = _playground_manifest_cache.get(key)
        if found is None:
            found = _playground_manifest_cache[key] = build_manifest(connectors)
        return found


def _warm_playground_manifest() -> None:
    try:
        _playground_manifest(get_factory().list_for_protocol("rest"))
    except Exception:  # noqa: BLE001  # a failed warm-up only means the first page load builds it
        logger.warning("Playground connector list warm-up failed", exc_info=True)


def _mount_playground(app: FastAPI) -> None:
    """Attach scenario API routes and static UI when playground is available."""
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
            "(/scenarios then requires credentials)."
        )
        return

    playground_dir = _REPO_ROOT / "playground"
    if str(_REPO_ROOT) not in sys.path:
        sys.path.append(str(_REPO_ROOT))

    try:
        from playground.scenarios import router as scenarios_router  # noqa: E402
    except ImportError as exc:
        logger.warning(
            "Playground directory present but scenarios module could not be imported; skipping",
            extra={"error": str(exc)},
        )
        return

    app.include_router(scenarios_router)

    # Playground feature-flags endpoint: lets the UI query server-side config.
    from node_wire_runtime.identity import is_multitenancy_enabled

    @app.get("/playground/feature-flags", tags=["playground"], include_in_schema=False)
    async def playground_feature_flags() -> Dict[str, Any]:
        return {"multitenancy_enabled": is_multitenancy_enabled()}

    @app.get("/playground/connectors", tags=["playground"], include_in_schema=False)
    async def playground_connectors() -> Dict[str, Dict[str, Any]]:
        # Simplified: every action's input schema in one response (about 3 MB for 2,400 actions).
        # Fine for a local-only tool, so no per-action route; the schemas are built once, off the loop.
        factory = get_factory()
        connectors: Dict[str, Dict[str, Any]] = {}
        rest = factory.list_for_protocol("rest")
        classes = {c.connector_id: type(c) for c in rest}
        exposure = get_exposure()
        for entry in await asyncio.to_thread(_playground_manifest, rest):
            cid = entry["connector_id"]
            if not exposure.allows(cid, entry["action"]):
                continue
            record = connectors.setdefault(
                cid,
                {
                    "actions": [],
                    # Names and templates only, never values: the Add config dialog (multitenancy).
                    "config_template": factory.config_template(cid),
                    "secret_names": list(REQUIRED_SECRETS_BY_CONNECTOR.get(cid) or []),
                },
            )
            record["actions"].append(
                {
                    "action": entry["action"],
                    "input_schema": entry["input_schema"],
                    "method": _http_method(classes[cid], entry["action"]),
                }
            )
        return connectors

    app.mount(
        "/playground",
        StaticFiles(directory=str(playground_dir), html=True),
        name="playground",
    )

    # Build the connector list in the background when the server starts, so the first page load is fast too.
    server_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan_with_warm_up(a: Any) -> AsyncIterator[Any]:
        async with server_lifespan(a) as state:
            warm_up = asyncio.get_running_loop().run_in_executor(None, _warm_playground_manifest)
            try:
                yield state
            finally:
                warm_up.cancel()

    app.router.lifespan_context = lifespan_with_warm_up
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
# Body limit runs outermost (added last); auth is next; protects /connectors/*, /scenarios/*, /v1/*.
app.add_middleware(RestAuthMiddleware)
app.add_middleware(MaxBodySizeMiddleware, max_body_bytes=_max_body_bytes)

_mount_playground(app)

_factory: ConnectorFactory | None = None
_factory_lock = threading.Lock()
_exposure: ActionExposure | None = None


def get_factory() -> ConnectorFactory:
    """The process's ConnectorFactory, built once. Published only after it has loaded, so a
    failed load is retried by the next request instead of leaving an empty factory behind."""
    global _factory
    if _factory is not None:
        return _factory
    with _factory_lock:
        if _factory is None:
            factory = ConnectorFactory()
            auto_register()
            factory.load()
            from node_wire_runtime.tenant_persistence import load_tenants

            load_tenants(factory.store)
            _factory = factory
    return _factory


def get_exposure() -> ActionExposure:
    global _exposure
    if _exposure is None:
        _exposure = build_exposure(get_factory(), "rest")
    return _exposure


def _persist_tenants(factory_dep: ConnectorFactory) -> None:
    from node_wire_runtime.tenant_persistence import save_tenants

    save_tenants(factory_dep.store)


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
            factory_dep.store.init(_init_payload_keeping_default(factory_dep.store, payload))
            await asyncio.to_thread(_persist_tenants, factory_dep)
        except Exception as exc:  # noqa: BLE001
            raise _map_config_error(exc)
        _audit_config_change(request, action="config.init", tenant_id="*")
        return JSONResponse(status_code=200, content={"status": "ok"})

    tenant_id = _config_tenant(request)
    _authorize(request, SCOPE_CONFIG_WRITE, tenant_id=tenant_id)
    try:
        _reject_default_tenant_write(tenant_id)
        factory_dep.store.replace_tenant(tenant_id, payload)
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
    return JSONResponse(status_code=200, content={"tenants": factory_dep.store.list_tenants()})


@app.put(
    "/v1/connectors/{cid}/secrets", tags=["config"], dependencies=[_requires(SCOPE_SECRETS_WRITE)]
)
async def secrets_upsert(
    cid: str,
    request: Request,
    payload: Dict[str, Any],
    factory_dep: ConnectorFactory = Depends(get_factory),
) -> JSONResponse:
    from node_wire_runtime.tenant_persistence import upsert_tenant_secrets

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
        keys = await asyncio.to_thread(
            upsert_tenant_secrets,
            tenant_id,
            cid,
            {str(k): str(v) for k, v in secrets.items()},
            config_name=config_name,
        )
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
