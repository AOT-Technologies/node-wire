# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Running one connector action through ``ConnectorFactory`` + ``run()``.

The only seam between the playground and connectors: resolve the instance for a tenant/config,
then ``run`` it. Retries happen inside ``run()`` (RETRYABLE only, up to 3); nothing here retries.
"""

from __future__ import annotations

from typing import Any, Mapping

TENANT_DEFAULT = "tenant_default"
PRINCIPAL = "playground"
OPERATOR_SCOPES = ("*",)


def config_arg(config: str | None) -> str | None:
    """``"tenant_default"``/blank → ``None`` (the tenant's default config), else the name."""
    if not config or config == TENANT_DEFAULT:
        return None
    return config


async def call_action(
    factory: Any,
    *,
    connector_id: str,
    action: str,
    payload: Mapping[str, Any],
    tenant: str,
    config: str | None = None,
) -> tuple[Any, str | None]:
    """Run ``connector_id.action`` as ``tenant``. Returns ``(ConnectorResponse, config_used)``.

    Never raises for connector-side problems: a missing config or an unexpected exception becomes
    a failed ``ConnectorResponse`` in the runtime's taxonomy (``CONFIG_NOT_FOUND`` etc.).
    """
    from node_wire_runtime.config_store import ConfigNotFoundError
    from node_wire_runtime.errors import ErrorCode, NodeWireError, reject
    from node_wire_runtime.ingress import normalize_mcp_tool_arguments

    name = config_arg(config)
    try:
        record = factory.store.resolve(tenant, connector_id, name)
        used = record.name
        connector = await factory.get(connector_id, tenant_id=tenant, config_name=name)
    except ConfigNotFoundError:
        what = f"config missing: {name}" if name else f"{connector_id} isn't set up for {tenant}"
        return (
            reject(
                NodeWireError(ErrorCode.CONFIG_NOT_FOUND, what),
                connector_id=connector_id,
                action=action,
                tenant_id=tenant,
            ),
            None,
        )
    except Exception as exc:  # noqa: BLE001 - instance build failures surface as a step error
        return reject(exc, connector_id=connector_id, action=action, tenant_id=tenant), None
    try:
        run_payload = normalize_mcp_tool_arguments(connector, action, dict(payload))
        run_payload["action"] = action
        # The playground is the local operator's tool: it calls as itself, with every scope, so a
        # deny-by-default scope policy (NW_MCP_SCOPE_POLICY_DEFAULT) doesn't refuse it.
        response = await connector.run(
            run_payload, principal=PRINCIPAL, tenant_id=tenant, scopes=OPERATOR_SCOPES
        )
    except Exception as exc:  # noqa: BLE001
        response = reject(exc, connector_id=connector_id, action=action, tenant_id=tenant)
    return response, used


def attempts_for(category: str | None) -> tuple[int, bool]:
    """Inferred attempts for a failed call: RETRYABLE → 3 of 3 (retried), else 1 of 3."""
    if category == "RETRYABLE":
        return 3, True
    return 1, False


def error_view(response: Any) -> dict[str, Any]:
    """The ``ctx.steps.<id>.error`` shape: no traceback, no raw response."""
    category = getattr(response.error_category, "value", response.error_category)
    attempts, retried = attempts_for(category)
    return {
        "code": response.error_code or "UNKNOWN",
        "category": category or "FATAL",
        "message": response.message or "",
        "details": response.details,
        "attempts": attempts,
        "retried": retried,
        "trace_id": response.trace_id,
        "vendor_code": vendor_code(response.details, response.message),
    }


def vendor_code(details: Any, message: str | None) -> str | None:
    """A vendor error code when the runtime put one in ``details`` (``vendor_code``/``code``)."""
    if isinstance(details, Mapping):
        for key in ("vendor_code", "vendor_error", "error", "code"):
            value = details.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
    return None
