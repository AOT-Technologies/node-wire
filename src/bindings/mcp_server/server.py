#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import copy
import contextvars
import ipaddress
import json
import logging
import os
import uuid
from contextvars import ContextVar
from typing import Any, Dict, List, Mapping, Optional, Tuple, cast

from mcp.types import ListToolsRequest

from bindings.factory import ConnectorFactory
from bindings.invoke import ActionNotExposed, ConnectorNotExposed, build_exposure, invoke
from bindings.mcp_server.tool_search import Bm25Index
from bindings.mcp_server.auth import (
    McpAuthError,
    authenticate_mcp_request,
    reset_upstream_passthrough_context,
    log_effective_mcp_auth_state,
)
from node_wire_runtime.caller_identity import CallerIdentity
from node_wire_runtime.config_store import ConfigNotFoundError
from node_wire_runtime.errors import ErrorCode, NodeWireError, error_text, reject
from node_wire_runtime.exposure import ActionExposure
from node_wire_runtime.identity import (
    MissingTenantError,
    TenantIdentityMismatchError,
    check_tenancy_config,
    is_multitenancy_enabled,
    resolve_tenant_id,
)
from node_wire_runtime.policies.mcp_scope_policy import (
    action_allowed_for_identity_scopes,
    check_scope_policy_config,
    load_scope_map_from_env,
    load_scope_policy_default_from_env,
    resolve_required_scope_for_action,
)
from node_wire_runtime.connector_registry import auto_register
from node_wire_runtime import ConnectorResponse, ErrorCategory, get_connector_registry
from node_wire_runtime.manifest import MCP_MANIFEST_CONTRACT_VERSION, build_manifest
from node_wire_runtime.rate_limit import (
    RateLimitExceeded,
    get_per_identity_rate_limiter,
    global_rate_limiter,
    identity_rate_limit_key,
    per_identity_rate_limit_enabled,
)
from node_wire_runtime.streaming import stream_completion_log
from node_wire_runtime.tenant_session import TenantSessionOverlay

logger = logging.getLogger("bindings.mcp_server")

_DEFAULT_MCP_HOST = "127.0.0.1"

# Read-only meta-tools (not connectors). Advertised names are OpenAI/NVIDIA-safe
# (no dots). Legacy dotted names still invoke.
LIST_CONFIGS_TOOL = "nw_list_configs"
LIST_CONFIGS_TOOL_ALIASES = frozenset({LIST_CONFIGS_TOOL, "nw.list_configs"})
LIST_TENANTS_TOOL = "nw_list_tenants"
LIST_TENANTS_TOOL_ALIASES = frozenset({LIST_TENANTS_TOOL, "nw.list_tenants"})
SELECT_TENANT_TOOL = "nw_select_tenant"
SELECT_TENANT_TOOL_ALIASES = frozenset({SELECT_TENANT_TOOL, "nw.select_tenant"})
SELECT_CONFIG_TOOL = "nw_select_config"
SELECT_CONFIG_TOOL_ALIASES = frozenset({SELECT_CONFIG_TOOL, "nw.select_config"})

# Tool-search mode (opt-in): tools/list returns these two instead of every
# connector tool; see McpServer(tool_mode=...) and NW_MCP_TOOL_MODE.
SEARCH_TOOLS_TOOL = "nw_search_tools"
CALL_TOOL_TOOL = "nw_call_tool"
TOOL_MODES = frozenset({"list", "search"})
_SEARCH_DEFAULT_LIMIT = 5
_SEARCH_MAX_LIMIT = 20

# Pin-lock/allowlist env readers and the tenant/config selection state they
# guard now live in node_wire_runtime.tenant_session.TenantSessionOverlay.


_NONE_SENTINELS = frozenset({"none", "null"})


def _optional_str(value: Any) -> Optional[str]:
    """Normalize an optional string argument.

    Real MCP transports strip ``null`` unions from advertised tool schemas
    (see ``mcp_llm_safe_input_schema``), so a client that wants to omit an
    optional string field has no way to send JSON ``null``. Some clients
    (observed: NVIDIA's MCP agent) instead send the literal string
    ``"none"``/``"null"`` — echoing back what a prior tool result showed
    for an actual ``None``. Treat those the same as an omitted value.
    """
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if stripped.lower() in _NONE_SENTINELS:
        return None
    return stripped or None


def format_list_tenants_text(
    *,
    tenants: List[str],
    connector_id: Optional[str],
    pinned_tenant_id: Optional[str],
) -> str:
    """Markdown listing used as the ``summary`` field of ``nw_list_tenants``."""
    if connector_id:
        heading = f"Tenants with `{connector_id}` configs"
    else:
        heading = "Tenants with configs on this server"
    if pinned_tenant_id:
        heading += f" (current: `{pinned_tenant_id}`)"
    else:
        heading += " (no tenant selected)"

    if not tenants:
        body = "No tenants found."
    else:
        lines = []
        for tid in tenants:
            suffix = "  *(current)*" if pinned_tenant_id and tid == pinned_tenant_id else ""
            lines.append(f"- `{tid}`{suffix}")
        body = "\n".join(lines)

    return (
        f"{heading}\n\n{body}\n\n"
        "Call `nw_select_tenant` with a tenant_id from this list to switch "
        "every connector on this server. Then call `nw_select_config` with a "
        "config name that all connectors should use."
    )


def mcp_advertised_tool_name(connector_id: str, action: str) -> str:
    """MCP tools/list name: ``{connector_id}_{action}`` with ``.``/``-`` → ``_``.

    OpenAI-compatible function names allow only ``[a-zA-Z0-9_-]``. Internal
    dispatch still uses ``connector_id`` + ``action`` (e.g. ``files.list``).
    """
    action_part = str(action).replace(".", "_").replace("-", "_")
    return f"{connector_id}_{action_part}"


def _with_config_name_property(input_schema: Dict[str, Any]) -> Dict[str, Any]:
    """Advertise ``config_name`` as an accepted per-request argument on a
    connector-run tool's input schema (Ticket 3 of
    ``.scratch/mcp-tenant-config-per-request/``), mirroring REST's payload
    field / gRPC's request field — the channel Ticket 2 wired server-side.

    Returns a new schema; never mutates ``input_schema`` in place. Skips
    connectors whose own input model already defines a ``config_name``
    field for business-logic reasons, rather than silently shadowing it.
    """
    properties = input_schema.get("properties")
    if not isinstance(properties, dict) or "config_name" in properties:
        return input_schema
    new_properties = dict(properties)
    new_properties["config_name"] = {
        "type": ["string", "null"],
        "description": (
            'Optional config name for this call. Omit, or pass null/"none", '
            "to use the selected or default config."
        ),
    }
    return {**input_schema, "properties": new_properties}


# Routing metadata that connectors attach to their fields via ``json_schema_extra``
# so :func:`split_params_by_location` can place each value on the wire. Pydantic
# copies it into the public JSON schema, where it is dead weight — over a third of a
# generated connector's advertised schemas, and no caller can act on any of it.
# Stripped from the advertised copy only; the model fields still carry it, which
# is where the runtime reads it from.
_INTERNAL_SCHEMA_KEYS = frozenset(
    {"nw_in", "nw_wire_name", "nw_style", "nw_explode", "nw_media_type"}
)


def format_tool_validation_error(exc: Any) -> str:
    """Render a ``jsonschema.ValidationError`` with the location of the value.

    The MCP SDK reports only ``exc.message``, discarding the ``json_path`` the
    validator already computed. Without it, ``'channel' is a required property``
    does not say whether ``channel`` is missing from the arguments themselves or
    from an object nested inside them.

    Keeps the SDK's ``Input validation error:`` prefix so clients matching on it
    keep working.
    """
    path = getattr(exc, "json_path", None) or "$"
    return f"Input validation error: {path}: {exc.message}"


def _failed_call(response: Any, *, structured: Optional[Dict[str, Any]] = None) -> Any:
    """A failed tool call as MCP reports it: ``isError``, node-wire's one-line error text
    (``CODE [CATEGORY]: message (trace_id=...)``), and the ConnectorResponse envelope as
    structured content (the tool's declared output schema)."""
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(
        content=[TextContent(type="text", text=error_text(response))],
        structuredContent=structured
        if structured is not None
        else response.model_dump(mode="json"),
        isError=True,
    )


def _auth_failure(exc: Any, tool_name: str) -> Any:
    """An MCP call refused by ingress authentication, as a failed call (``MCP_AUTH_*``, AUTH)."""
    logger.warning(
        "MCP tools/call denied by authentication",
        extra={
            "tool_name": tool_name,
            "status_code": exc.status_code,
            "error_code": exc.error_code,
        },
    )
    return _failed_call(
        ConnectorResponse(
            success=False,
            data=None,
            error_code=exc.error_code,
            error_category=ErrorCategory.AUTH,
            message=exc.detail,
            trace_id=f"mcp-auth-{uuid.uuid4()}",
            details=exc.to_payload(),
        )
    )


def validate_tool_arguments(
    arguments: Any, input_schema: Any, *, validator: Any = None
) -> str | None:
    """Return a formatted error for one schema violation, else ``None``.

    ``jsonschema.validate`` raises only the best-matching error, so a call with
    several problems reports one of them per attempt. ``validator`` is a prebuilt
    validator for ``input_schema`` (see :func:`compile_tool_validator`); it skips
    the meta-schema check and validator construction ``jsonschema.validate`` repeats.
    """
    import jsonschema

    if not isinstance(input_schema, dict):
        return None
    try:
        if validator is None:
            jsonschema.validate(instance=arguments, schema=input_schema)
        else:
            error = jsonschema.exceptions.best_match(validator.iter_errors(arguments))
            if error is not None:
                raise error
    except jsonschema.ValidationError as exc:
        return format_tool_validation_error(exc) + _misplaced_key_hint(exc)
    return None


def compile_tool_validator(input_schema: Any) -> Any:
    """A reusable validator equivalent to ``jsonschema.validate``, or ``None``.

    ``None`` for a non-object or invalid schema, so callers fall back to
    ``jsonschema.validate`` and keep raising the same ``SchemaError`` each call.
    """
    import jsonschema

    if not isinstance(input_schema, dict):
        return None
    cls = jsonschema.validators.validator_for(input_schema)
    try:
        cls.check_schema(input_schema)
    except jsonschema.SchemaError:
        return None
    return cls(input_schema)


def _misplaced_key_hint(exc: Any) -> str:
    """For an unexpected key that a nested object declares, say where it belongs.

    ``Additional properties are not allowed ('channel' was unexpected)`` alone
    tells a caller to drop ``channel``; when the schema declares ``channel``
    inside ``body``, the useful instruction is to move it there instead.
    """
    if getattr(exc, "validator", None) != "additionalProperties":
        return ""
    schema = exc.schema if isinstance(exc.schema, dict) else {}
    instance = exc.instance if isinstance(exc.instance, dict) else {}
    props = schema.get("properties") or {}
    hints = []
    for key in instance:
        if key in props:
            continue
        parents = [
            parent
            for parent, sub in props.items()
            if isinstance(sub, dict) and key in (sub.get("properties") or {})
        ]
        if parents:
            hints.append(f"'{key}' belongs inside '{parents[0]}'")
    return f" ({'; '.join(hints)})" if hints else ""


def _sdk_tool(tool: Mapping[str, Any]) -> Any:
    """A listed tool dict (tenant or search tool) as the SDK's ``Tool``, schema LLM-safe."""
    from mcp.types import Tool

    return Tool(
        name=tool["name"],
        description=tool["description"],
        inputSchema=mcp_llm_safe_input_schema(tool["input_schema"]),
    )


def _tool_description(entry: Mapping[str, Any]) -> str:
    """Tool description: the input model's docstring, plus notes a caller can act on.

    Deprecation, required scopes and rate limits are kept. Nothing is appended
    to every tool: ``Requires Auth`` changes nothing a caller does, ``action`` is
    already absent from the schema, and the manifest contract version is
    published once in the server instructions. On a 174-tool connector that
    boilerplate was a quarter of ``tools/list``.
    """
    text = str(entry["input_schema"].get("description") or "")
    notes = []
    if entry.get("deprecated"):
        notes.append("Deprecated.")
    scopes = entry.get("scopes")
    if scopes:
        notes.append(f"Scopes: {', '.join(scopes)}.")
    rate_limit = entry.get("rate_limit")
    if rate_limit:
        notes.append(f"Rate limit: {rate_limit}.")
    return "\n\n".join(part for part in (text, " ".join(notes)) if part)


def _tool_input_schema(entry: Mapping[str, Any], *, multitenancy: bool) -> Dict[str, Any]:
    """``inputSchema`` for a manifest entry, before the LLM-safe rewrite.

    The model docstring is published as the tool description, so it is not
    repeated here; ``config_name`` is added when multitenancy is on.
    """
    input_schema = {k: v for k, v in entry["input_schema"].items() if k != "description"}
    if multitenancy:
        input_schema = _with_config_name_property(input_schema)
    return input_schema


def advertised_tool(
    entry: Mapping[str, Any], *, multitenancy: Optional[bool] = None
) -> Dict[str, Any]:
    """The tool a client is shown for a manifest entry: ``name``, ``description``, ``inputSchema``.

    The one definition of an advertised connector tool — ``tools/list``, tool
    search results and listing-size measurement all use it. ``multitenancy``
    defaults to ``NW_MULTITENANCY_ENABLED``.
    """
    if multitenancy is None:
        multitenancy = is_multitenancy_enabled()
    return {
        "name": mcp_advertised_tool_name(str(entry["connector_id"]), str(entry["action"])),
        "description": _tool_description(entry),
        "inputSchema": mcp_llm_safe_input_schema(
            _tool_input_schema(entry, multitenancy=multitenancy)
        ),
    }


def advertised_tools_for_connectors(
    connector_classes: Any, *, multitenancy: Optional[bool] = None
) -> List[Dict[str, Any]]:
    """Every tool a full listing would show for these connector classes, no server needed.

    For build tooling that has to know a connector's listing before any server
    runs (nw-mcp-builder's size check). Only class-level action metadata is read,
    so the connectors are not configured or instantiated.
    """
    # build_manifest reads connector_id and type(...).sdk_action_metas() only;
    # an uninitialised instance carries both without touching config or secrets.
    stubs = [cls.__new__(cls) for cls in connector_classes]
    return [advertised_tool(e, multitenancy=multitenancy) for e in build_manifest(stubs)]


def tool_listing_bytes(tools: List[Dict[str, Any]]) -> int:
    """Size of a ``tools/list`` result for ``tools``, serialized as the MCP SDK sends it."""
    from mcp.types import ListToolsResult, Tool

    result = ListToolsResult(
        tools=[
            Tool(name=t["name"], description=t.get("description"), inputSchema=t["inputSchema"])
            for t in tools
        ]
    )
    return len(result.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))


def mcp_llm_safe_input_schema(schema: Any) -> Any:
    """JSON Schema NVIDIA/OpenAI function calling will accept.

    Drops ``null`` unions (``type: [T, null]`` / ``anyOf`` + null) — invoke already
    treats JSON null as omitted, so advertised schemas can be plain types — and
    removes Node Wire's internal ``nw_*`` wire-routing metadata.
    """
    if not isinstance(schema, dict):
        return schema
    # _strip_internal_keys rebuilds every dict and list, so the in-place null
    # rewrite below never touches the caller's schema; no deepcopy needed.
    return _strip_json_schema_nulls(_strip_internal_keys(schema))


def _strip_internal_keys(node: Any) -> Any:
    """Recursively drop :data:`_INTERNAL_SCHEMA_KEYS` from an advertised schema."""
    if isinstance(node, list):
        return [_strip_internal_keys(x) for x in node]
    if not isinstance(node, dict):
        return node
    return {k: _strip_internal_keys(v) for k, v in node.items() if k not in _INTERNAL_SCHEMA_KEYS}


def _strip_json_schema_nulls(node: Any) -> Any:
    if isinstance(node, list):
        return [_strip_json_schema_nulls(x) for x in node]
    if not isinstance(node, dict):
        return node

    t = node.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        if len(non_null) == 1:
            node["type"] = non_null[0]
        elif non_null:
            node["type"] = non_null
        else:
            node["type"] = "string"

    for union_key in ("anyOf", "oneOf"):
        variants = node.get(union_key)
        if not isinstance(variants, list):
            continue
        kept = [
            v
            for v in variants
            if not (isinstance(v, dict) and v.get("type") == "null" and len(v) == 1)
        ]
        if len(kept) == 1 and isinstance(kept[0], dict):
            merged = {k: v for k, v in node.items() if k != union_key}
            merged.update(kept[0])
            return _strip_json_schema_nulls(merged)
        node[union_key] = [_strip_json_schema_nulls(v) for v in kept]

    if isinstance(node.get("properties"), dict):
        node["properties"] = {k: _strip_json_schema_nulls(v) for k, v in node["properties"].items()}
    if "items" in node:
        node["items"] = _strip_json_schema_nulls(node["items"])
    if isinstance(node.get("additionalProperties"), dict):
        node["additionalProperties"] = _strip_json_schema_nulls(node["additionalProperties"])
    if "default" in node and node["default"] is None:
        node.pop("default", None)
    return node


def _jsonrpc_method(item: Any) -> str | None:
    try:
        return str(item.message.root.method)
    except Exception:
        return None


def _server_discover_result(server_name: str) -> Dict[str, Any]:
    """Minimal success payload for ToolHive's non-spec ``server/discover`` probe."""
    return {
        "protocolVersion": "2025-11-25",
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": server_name, "version": "node-wire"},
    }


def resolve_mcp_host(env_value: str | None = None) -> str:
    if env_value is not None:
        return env_value.strip()
    return os.getenv("NW_MCP_HOST", _DEFAULT_MCP_HOST).strip()


def is_public_bind_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


_streamable_http_identity_ctx: contextvars.ContextVar[CallerIdentity | None] = (
    contextvars.ContextVar(
        "nw_streamable_http_identity",
        default=None,
    )
)

_http_request_headers: ContextVar[Mapping[str, str] | None] = ContextVar(
    "mcp_http_request_headers",
    default=None,
)

# Pinned factory tenant for the current streamable-http request (§6.3).
# Set with env_pin=None so process NW_TENANT_ID cannot override X-Tenant-ID.
_session_tenant_ctx: ContextVar[str | None] = ContextVar(
    "mcp_session_tenant",
    default=None,
)

# Key of the caller's tenant/config selection for the current streamable-http request:
# (principal, request tenant, Mcp-Session-Id or ""). None on stdio, where the selection is
# process-wide. The principal and tenant are part of the key so a client-chosen session id can
# never reach another caller's selection.
_session_key_ctx: ContextVar[Tuple[str, str, str] | None] = ContextVar(
    "mcp_session_selection_key",
    default=None,
)


def _process_response_payload(data: Any, max_items: int) -> Tuple[Any, bool, int, Optional[str]]:
    """
    Recursively search for large lists and truncate them.
    Also tracks the maximum list size found and searches for pagination tokens.
    Returns: (processed_data, was_truncated, max_list_size, next_page_token)
    """
    next_page_token = None
    max_list_size = 0
    was_truncated = False

    if isinstance(data, list):
        current_len = len(data)
        max_list_size = max(max_list_size, current_len)

        working_list = data
        if current_len > max_items:
            working_list = data[:max_items]
            was_truncated = True

        out_list = []
        for item in working_list:
            new_item, t, mls, npt = _process_response_payload(item, max_items)
            out_list.append(new_item)
            was_truncated = was_truncated or t
            max_list_size = max(max_list_size, mls)
            if npt and not next_page_token:
                next_page_token = npt

        return out_list, was_truncated, max_list_size, next_page_token

    if isinstance(data, dict):
        out_dict = {}
        for k, v in data.items():
            if k in (
                "nextPageToken",
                "pageToken",
                "next_cursor",
                "cursor",
                "next_page_token",
            ) and isinstance(v, str):
                if not next_page_token:
                    next_page_token = v

            new_v, t, mls, npt = _process_response_payload(v, max_items)
            out_dict[k] = new_v
            was_truncated = was_truncated or t
            max_list_size = max(max_list_size, mls)
            if npt and not next_page_token:
                next_page_token = npt

        return out_dict, was_truncated, max_list_size, next_page_token

    return data, False, 0, next_page_token


def _upstream_bearer_connector_ids(
    factory: ConnectorFactory,
    connector_ids: frozenset[str] | None,
) -> frozenset[str]:
    """Exposed connectors that relay the caller's bearer token (requires bounded
    ``connector_ids``). Allowlist already enforced at provider construction.
    """
    if not connector_ids:
        return frozenset()
    eligible = set()
    for cid in connector_ids:
        cfg = factory._configs.get(cid)
        if cfg is None:
            continue
        if (cfg.raw.get("auth") or {}).get("provider") == "upstream_bearer":
            eligible.add(cid)
    return frozenset(eligible)


def _resolve_upstream_passthrough(
    factory: ConnectorFactory,
    connector_ids: frozenset[str] | None,
) -> bool:
    """Enable inbound-token passthrough when >=1 exposed connector relays it."""
    return bool(_upstream_bearer_connector_ids(factory, connector_ids))


def _upstream_passthrough_scopes(
    factory: ConnectorFactory,
    connector_ids: frozenset[str] | None,
) -> tuple[str, ...]:
    """Scopes granted to a passed-through token, computed *only* from the connectors
    that actually relay it — never from every connector this server happens to
    expose. Computing this over the full ``connector_ids`` set would leak scopes from
    unrelated (non-passthrough) connectors into the passthrough-granted set.
    """
    passthrough_ids = _upstream_bearer_connector_ids(factory, connector_ids)
    if not passthrough_ids:
        return ()
    scope_map = load_scope_map_from_env()
    default_mode = load_scope_policy_default_from_env()
    manifest = build_manifest(factory.list_for_protocol("mcp"))
    scopes: set[str] = set()
    for entry in manifest:
        cid = entry["connector_id"]
        if cid not in passthrough_ids:
            continue
        required = resolve_required_scope_for_action(
            connector_id=cid,
            action=str(entry["action"]),
            action_scope_map=scope_map,
            default_mode=default_mode,
        )
        if required:
            scopes.add(required)
    return tuple(sorted(scopes))


class McpServer:
    """
    Manifest-driven MCP server: tools come from connector metadata; execution
    dispatches through ConnectorFactory and connector.run().

    Use list_tools() / invoke_tool() for programmatic access, or run_stdio()
    for a full MCP stdio transport.
    """

    def __init__(
        self,
        *,
        server_name: str = "node-wire",
        connector_ids: Optional[List[str]] = None,
        factory: ConnectorFactory | None = None,
        tool_mode: Optional[str] = None,
        exposure: ActionExposure | None = None,
    ) -> None:
        self._server_name = server_name
        # "list" (every tool in tools/list) or "search" (nw_search_tools +
        # nw_call_tool). Unknown values fail here rather than at the first call.
        mode = (tool_mode or os.getenv("NW_MCP_TOOL_MODE") or "list").strip().lower()
        if mode not in TOOL_MODES:
            raise ValueError(
                f"Unknown MCP tool mode {mode!r} (tool_mode / NW_MCP_TOOL_MODE): "
                f"expected one of {sorted(TOOL_MODES)}"
            )
        self._tool_mode = mode
        # (manifest, index); see _search_index(). Holds the manifest object itself: an id()
        # can be reused by a later manifest once the first is freed.
        self._search_index_cache: Optional[Tuple[List[Dict[str, Any]], Bm25Index]] = None
        self._connector_ids: Optional[frozenset[str]] = (
            None if connector_ids is None else frozenset(connector_ids)
        )
        # (connector key, manifest, tool name -> entries); see _manifest().
        self._manifest_cache: Optional[
            Tuple[Tuple[Any, ...], List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]
        ] = None
        # (manifest, multitenancy, (connector_id, action) -> [schema, validator or None]);
        # see _advertised_entry_schema().
        self._advertised_schema_cache: Optional[
            Tuple[List[Dict[str, Any]], bool, Dict[Tuple[str, str], List[Any]]]
        ] = None
        # (manifest, multitenancy, [(entry, Tool)], every Tool); see _advertised_tools().
        self._advertised_tools_cache: Optional[
            Tuple[List[Dict[str, Any]], bool, List[Tuple[Dict[str, Any], Any]], List[Any]]
        ] = None
        auto_register()
        if factory is not None:
            self._factory = factory
        else:
            self._factory = ConnectorFactory()
            self._factory.load()
            # Same YAML hydrate as REST; skip when factory is injected (playground).
            from node_wire_runtime.tenant_persistence import load_tenants

            load_tenants(self._factory.store)
        # Injected for tests; otherwise NW_EXPOSE_PROFILE decides (a bad profile stops startup).
        self._exposure = exposure or build_exposure(
            self._factory, "mcp", connector_ids=self._connector_ids
        )
        self._upstream_passthrough = _resolve_upstream_passthrough(
            self._factory, self._connector_ids
        )
        self._upstream_passthrough_scopes = (
            _upstream_passthrough_scopes(self._factory, self._connector_ids)
            if self._upstream_passthrough
            else ()
        )
        # §6.4: which tenant/config this session has selected — process-wide on
        # stdio, one entry per caller session on HTTP (_session_key_ctx). Split
        # ToolHive images do not share it — run one MCP with all connectors.
        self._tenant_session = TenantSessionOverlay(
            store_has_tenant=self._store_has_tenant,
            config_coverage=self._config_coverage,
            session_key=_session_key_ctx.get,
            # (principal, request tenant): one caller's session churn or fabricated
            # Mcp-Session-Ids can only evict that caller's own selections.
            session_owner=lambda key: key[:2],
        )
        try:
            from importlib.metadata import version as pkg_version

            _pkg_ver = pkg_version("node-wire")
        except Exception:  # pragma: no cover
            _pkg_ver = "unknown"
        logger.info(
            "MCP server initialized | server_name=%s | manifest_contract=%s | package=%s",
            server_name,
            MCP_MANIFEST_CONTRACT_VERSION,
            _pkg_ver,
        )

    @property
    def tenant_session(self) -> TenantSessionOverlay:
        """The session's tenant/config selection overlay.

        Public so trusted in-process embedders (e.g.
        ``agents.toolhive.InProcessMcpClient``) can pin a session without
        reaching into ``McpServer``'s private state.
        """
        return self._tenant_session

    def list_tools(self, *, identity: CallerIdentity | None = None) -> List[Dict[str, Any]]:
        identity = self._ensure_identity(identity=identity)
        # Deep copy: entries share schema dicts with the cached manifest.
        return copy.deepcopy(self._list_tools_impl(identity=identity))

    def _manifest(self) -> Tuple[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
        """The manifest for the loaded MCP connectors, and an index by advertised tool name.

        Built once per set of loaded connectors instead of on every tool call —
        each call both resolves the tool name and validates its arguments, and a
        174-action generated connector takes ~40 ms per build. The manifest only
        depends on each connector's id and class (its action metadata), so that is
        the cache key; a factory that loads different connectors rebuilds it.
        """
        connectors = self._factory.list_for_protocol("mcp")
        key = tuple((c.connector_id, type(c)) for c in connectors)
        cached = self._manifest_cache
        if cached is None or cached[0] != key:
            manifest = [
                e
                for e in build_manifest(connectors)
                if self._exposure.allows(str(e["connector_id"]), str(e["action"]))
            ]
            index: Dict[str, List[Dict[str, Any]]] = {}
            for entry in manifest:
                name = mcp_advertised_tool_name(str(entry["connector_id"]), str(entry["action"]))
                index.setdefault(name, []).append(entry)
            cached = (key, manifest, index)
            self._manifest_cache = cached
        return cached[1], cached[2]

    def _tool_visible(
        self,
        entry: Mapping[str, Any],
        identity: CallerIdentity | None,
        *,
        scope_map: Any,
        default_mode: Any,
    ) -> bool:
        cid = entry["connector_id"]
        if self._connector_ids is not None and cid not in self._connector_ids:
            return False
        return action_allowed_for_identity_scopes(
            connector_id=cid,
            action=str(entry["action"]),
            principal=identity.principal if identity else None,
            tenant_id=identity.tenant_id if identity else None,
            scopes=identity.scopes if identity else None,
            action_scope_map=scope_map,
            default_mode=default_mode,
        )

    @staticmethod
    def _tool_input_schema(entry: Mapping[str, Any]) -> Dict[str, Any]:
        return _tool_input_schema(entry, multitenancy=is_multitenancy_enabled())

    def _advertised_entry_schema(
        self, entry: Mapping[str, Any], *, with_validator: bool = True
    ) -> Tuple[Any, Any]:
        """(LLM-safe input schema, compiled validator) for a manifest entry, built once.

        Both depend only on the manifest and the multitenancy flag, yet tools/list
        and every tools/call used to rebuild them. The validator is compiled on the
        first call that needs one (``with_validator=False`` returns ``None`` for it),
        so listing 1,239 tools does not compile 1,239 validators. The cached schema
        is shared: callers must not mutate it.
        """
        manifest, multitenancy = self._advertised_key()
        cache = self._advertised_schema_cache
        if cache is None or cache[0] is not manifest or cache[1] != multitenancy:
            cache = (manifest, multitenancy, {})
            self._advertised_schema_cache = cache
        key = (str(entry["connector_id"]), str(entry["action"]))
        hit = cache[2].get(key)
        if hit is None:
            schema = mcp_llm_safe_input_schema(_tool_input_schema(entry, multitenancy=multitenancy))
            hit = cache[2][key] = [schema, None]
        if with_validator and hit[1] is None:
            hit[1] = compile_tool_validator(hit[0])
        return hit[0], hit[1]

    def _advertised_key(self) -> Tuple[List[Dict[str, Any]], bool]:
        """What every advertised schema and Tool depends on: the manifest and multitenancy."""
        return self._manifest()[0], is_multitenancy_enabled()

    def _advertised_tools(self) -> Tuple[List[Tuple[Dict[str, Any], Any]], List[Any]]:
        """``(entry, Tool)`` for every manifest tool, and every Tool this server can list.

        Built once per manifest and multitenancy flag; a listing then only filters by
        visibility. The second list (manifest, tenant and search tools, unfiltered) is
        what the SDK's own tool cache gets when it relists inside a tools/call; it is
        never sent to a client.
        """
        from mcp.types import Tool

        manifest, multitenancy = self._advertised_key()
        cached = self._advertised_tools_cache
        if cached is None or cached[0] is not manifest or cached[1] != multitenancy:
            rows = [
                (
                    entry,
                    Tool(
                        name=mcp_advertised_tool_name(
                            str(entry["connector_id"]), str(entry["action"])
                        ),
                        description=_tool_description(entry),
                        inputSchema=self._advertised_entry_schema(entry, with_validator=False)[0],
                    ),
                )
                for entry in manifest
            ]
            extras = self._tenant_tools() if multitenancy else []
            if self._tool_mode == "search":
                extras += self._search_mode_tools(len(rows))
            every = [tool for _, tool in rows] + [_sdk_tool(t) for t in extras]
            cached = (manifest, multitenancy, rows, every)
            self._advertised_tools_cache = cached
        return cached[2], cached[3]

    def _advertised_tool_list(self, identity: CallerIdentity | None) -> List[Any]:
        """The Tools ``identity`` may see, as tools/list sends them."""
        scope_map = load_scope_map_from_env()
        default_mode = load_scope_policy_default_from_env()
        rows, _ = self._advertised_tools()
        tools = [
            tool
            for entry, tool in rows
            if self._tool_visible(entry, identity, scope_map=scope_map, default_mode=default_mode)
        ]
        if self._tool_mode == "search":
            tools = [_sdk_tool(t) for t in self._search_mode_tools(len(tools))]
        if is_multitenancy_enabled():
            tools = [_sdk_tool(t) for t in self._tenant_tools()] + tools
        return tools

    def _advertised_input_schema(
        self, tool_name: str, *, identity: CallerIdentity | None = None
    ) -> Dict[str, Any] | None:
        found = self._advertised_schema_and_validator(tool_name, identity=identity)
        return None if found is None else cast(Dict[str, Any], found[0])

    def _advertised_schema_and_validator(
        self, tool_name: str, *, identity: CallerIdentity | None = None
    ) -> Tuple[Any, Any] | None:
        """The exact schema this caller was shown for ``tool_name``, or ``None``.

        Validation has to run against the advertised copy — the one that went
        through :func:`mcp_llm_safe_input_schema` — or a caller could be rejected
        for violating a constraint it was never told about. ``None`` for an
        unknown, ambiguous or scope-hidden tool; dispatch then reports that itself.
        """
        _, index = self._manifest()
        entries = index.get(tool_name) or []
        if len(entries) != 1:
            return None
        entry = entries[0]
        if not self._tool_visible(
            entry,
            identity,
            scope_map=load_scope_map_from_env(),
            default_mode=load_scope_policy_default_from_env(),
        ):
            return None
        return self._advertised_entry_schema(entry)

    def _list_tools_impl(self, *, identity: CallerIdentity | None = None) -> List[Dict[str, Any]]:
        """Visible tools with their full input schemas (tools/list sends the LLM-safe
        ones from :meth:`_advertised_tool_list`)."""
        scope_map = load_scope_map_from_env()
        default_mode = load_scope_policy_default_from_env()
        manifest, _ = self._manifest()
        tools: List[Dict[str, Any]] = []
        for entry in manifest:
            if not self._tool_visible(
                entry, identity, scope_map=scope_map, default_mode=default_mode
            ):
                continue
            tools.append(
                {
                    "name": mcp_advertised_tool_name(
                        str(entry["connector_id"]), str(entry["action"])
                    ),
                    "description": _tool_description(entry),
                    "input_schema": self._tool_input_schema(entry),
                    "output_schema": entry["output_schema"],
                }
            )
        if self._tool_mode == "search":
            tools = self._search_mode_tools(len(tools))
        if is_multitenancy_enabled():
            tools = self._tenant_tools() + tools
        return tools

    @staticmethod
    def _tenant_tools() -> List[Dict[str, Any]]:
        """The tenant and config tools listed first when multitenancy is on."""
        return [
            {
                "name": LIST_TENANTS_TOOL,
                "description": (
                    "List tenant ids from the config store that have at least one named "
                    "config. Optional connector_id filters to tenants that have that "
                    "connector. After listing, call nw_select_tenant to switch."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "connector_id": {
                            "type": ["string", "null"],
                            "description": (
                                "Optional connector id (e.g. google_drive). Omit, or "
                                'pass null/"none", to list tenants that have any '
                                "connector on this server."
                            ),
                        },
                    },
                },
                "output_schema": {"type": "object"},
            },
            {
                "name": SELECT_TENANT_TOOL,
                "description": (
                    "Switch the tenant for every connector on this MCP server. "
                    "Returns named configs for that tenant. Env/header pin is the "
                    "default until this is called. Does not create tenants."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "tenant_id": {
                            "type": "string",
                            "description": "Tenant id from nw_list_tenants.",
                        },
                        "connector_id": {
                            "type": ["string", "null"],
                            "description": (
                                "Optional connector id to filter returned configs. "
                                'Omit, or pass null/"none", for all connectors.'
                            ),
                        },
                    },
                    "required": ["tenant_id"],
                },
                "output_schema": {"type": "object"},
            },
            {
                "name": LIST_CONFIGS_TOOL,
                "description": (
                    "List named connector configs for a tenant from the config store. "
                    "Optional tenant_id; omit to use the selected or pinned tenant. "
                    "Read-only; does not create configs. Call nw_select_config "
                    "with a returned name to apply it to every connector."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "connector_id": {
                            "type": ["string", "null"],
                            "description": (
                                "Optional connector id to filter (e.g. google_drive). "
                                'Omit, or pass null/"none", to list all connectors '
                                "for this tenant."
                            ),
                        },
                        "tenant_id": {
                            "type": ["string", "null"],
                            "description": (
                                'Optional tenant id. Omit, or pass null/"none", for '
                                "the selected or pinned tenant."
                            ),
                        },
                    },
                },
                "output_schema": {"type": "object"},
            },
            {
                "name": SELECT_CONFIG_TOOL,
                "description": (
                    "Select one config name for every connector on this server. "
                    "Connectors that lack this name on the current tenant fail on "
                    "the next tool call. Does not create configs."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "config_name": {
                            "type": "string",
                            "description": "Config name from nw_list_configs / nw_select_tenant.",
                        },
                    },
                    "required": ["config_name"],
                },
                "output_schema": {"type": "object"},
            },
        ]

    def _resolve_tool_tenant_id(self, identity: CallerIdentity | None) -> str:
        session_tenant = _session_tenant_ctx.get()
        if session_tenant is not None:
            return session_tenant
        try:
            return resolve_tenant_id(
                headers=_http_request_headers.get(),
                jwt_identity=identity,
                env_pin=self._tenant_session.env_pin,
            )
        except (MissingTenantError, TenantIdentityMismatchError) as exc:
            code = (
                ErrorCode.MISSING_TENANT
                if isinstance(exc, MissingTenantError)
                else ErrorCode.TENANT_IDENTITY_MISMATCH
            )
            raise NodeWireError(code, str(exc)) from exc

    def _store_has_tenant(self, tenant_id: str) -> bool:
        store = self._factory.store
        # has_tenant is newer than the published node-wire-runtime the host images install.
        has_tenant = getattr(store, "has_tenant", None)
        if has_tenant is not None:
            return bool(has_tenant(tenant_id))
        return tenant_id in store.list_tenants()

    def _effective_tenant_id(
        self,
        identity: CallerIdentity | None,
        *,
        tenant_arg: Optional[str] = None,
    ) -> str:
        request_tenant = _session_tenant_ctx.get()
        # An HTTP caller is bound to its request tenant; a tool argument cannot widen that.
        if tenant_arg and request_tenant is not None and tenant_arg != request_tenant:
            raise NodeWireError(
                ErrorCode.TENANT_IDENTITY_MISMATCH,
                f"tenant_id {tenant_arg!r} does not match the request tenant {request_tenant!r}",
            )
        return self._tenant_session.effective_tenant_id(
            tenant_arg=tenant_arg,
            request_tenant_id=_session_tenant_ctx.get(),
            resolve_from_request=lambda: self._resolve_tool_tenant_id(identity),
        )

    def _server_connector_ids(self) -> List[str]:
        if self._connector_ids is not None:
            return sorted(self._connector_ids)
        return sorted(c.connector_id for c in self._factory.list_for_protocol("mcp"))

    def _config_coverage(self, tenant_id: str, config_name: str) -> Tuple[List[str], List[str]]:
        have: List[str] = []
        missing: List[str] = []
        for cid in self._server_connector_ids():
            if self._factory.store.get(tenant_id, cid, config_name) is not None:
                have.append(cid)
            else:
                missing.append(cid)
        return have, missing

    def _list_configs_for_tenant(
        self, tenant_id: str, connector_id: Optional[str]
    ) -> List[Dict[str, Any]]:
        """Slim redacted config rows for agents (name / default / connector_id)."""
        allow = self._connector_ids
        if connector_id is not None:
            if allow is not None and connector_id not in allow:
                raise NodeWireError(
                    ErrorCode.CONNECTOR_NOT_AVAILABLE,
                    f"Connector {connector_id!r} is not allowed on this MCP server.",
                )
            docs = self._factory.store.list(tenant_id, connector_id)
        elif allow is not None:
            docs = []
            for cid in sorted(allow):
                docs.extend(self._factory.store.list(tenant_id, cid))
        else:
            docs = self._factory.store.list(tenant_id, None)

        out: List[Dict[str, Any]] = []
        for d in docs:
            name = d.get("name")
            row_cid = d.get("connector_id")
            if not isinstance(name, str) or not isinstance(row_cid, str):
                continue
            if allow is not None and row_cid not in allow:
                continue
            out.append(
                {
                    "connector_id": row_cid,
                    "name": name,
                    "default": bool(d.get("default")),
                }
            )
        return out

    async def _invoke_list_configs(
        self,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None,
    ) -> Dict[str, Any]:
        if not is_multitenancy_enabled():
            raise NodeWireError(
                ErrorCode.UNKNOWN_TOOL,
                f"Tool {LIST_CONFIGS_TOOL!r} requires NW_MULTITENANCY_ENABLED=true",
            )
        tenant_arg = _optional_str(arguments.get("tenant_id"))
        tenant_id = self._effective_tenant_id(identity, tenant_arg=tenant_arg)
        connector_id = _optional_str(arguments.get("connector_id"))
        # null / blank / "none" / non-string → all connectors

        logger.info(
            "MCP tool resolved | tool=%s | tenant_id=%s | connector_id=%s",
            LIST_CONFIGS_TOOL,
            tenant_id,
            connector_id or "(all)",
            extra={
                "tool_name": LIST_CONFIGS_TOOL,
                "tenant_id": tenant_id,
                "connector_id": connector_id or "",
            },
        )
        configs = self._list_configs_for_tenant(tenant_id, connector_id)
        return {
            "ok": True,
            "tenant_id": tenant_id,
            "configs": configs,
        }

    def _list_tenant_ids(self, connector_id: Optional[str]) -> List[str]:
        """Tenant ids in the store that have at least one config (allowlist-aware)."""
        return self._tenant_session.filter_allowed_tenants(
            self._list_tenant_ids_unfiltered(connector_id)
        )

    def _list_tenant_ids_unfiltered(self, connector_id: Optional[str]) -> List[str]:
        allow = self._connector_ids
        if connector_id is not None:
            if allow is not None and connector_id not in allow:
                raise NodeWireError(
                    ErrorCode.CONNECTOR_NOT_AVAILABLE,
                    f"Connector {connector_id!r} is not allowed on this MCP server.",
                )
            return [
                tid
                for tid in self._factory.store.list_tenants()
                if self._factory.store.has_config(tid, connector_id)
            ]
        if allow is not None:
            return [
                tid
                for tid in self._factory.store.list_tenants()
                if any(self._factory.store.has_config(tid, cid) for cid in allow)
            ]
        return self._factory.store.list_tenants()

    def _pinned_tenant_id_or_none(self, identity: CallerIdentity | None) -> Optional[str]:
        return self._tenant_session.pinned_tenant_id_or_none(
            request_tenant_id=_session_tenant_ctx.get(),
            resolve_from_request=lambda: self._resolve_tool_tenant_id(identity),
        )

    async def _invoke_list_tenants(
        self,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None,
    ) -> Dict[str, Any]:
        if not is_multitenancy_enabled():
            raise NodeWireError(
                ErrorCode.UNKNOWN_TOOL,
                f"Tool {LIST_TENANTS_TOOL!r} requires NW_MULTITENANCY_ENABLED=true",
            )
        connector_id = _optional_str(arguments.get("connector_id"))

        tenants = self._list_tenant_ids(connector_id)
        current = self._pinned_tenant_id_or_none(identity)
        logger.info(
            "MCP tool resolved | tool=%s | connector_id=%s | pinned_tenant_id=%s",
            LIST_TENANTS_TOOL,
            connector_id or "(all)",
            current or "(none)",
            extra={
                "tool_name": LIST_TENANTS_TOOL,
                "connector_id": connector_id or "",
                "pinned_tenant_id": current or "",
            },
        )
        # Must be a dict: a bare str is iterated char-by-char into CallToolResult.content.
        return {
            "ok": True,
            "connector_id": connector_id,
            "pinned_tenant_id": current,
            "current_tenant_id": current,
            "tenants": tenants,
            "summary": format_list_tenants_text(
                tenants=tenants,
                connector_id=connector_id,
                pinned_tenant_id=current,
            ),
        }

    async def _invoke_select_tenant(
        self,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None,
    ) -> Dict[str, Any]:
        if not is_multitenancy_enabled():
            raise NodeWireError(
                ErrorCode.UNKNOWN_TOOL,
                f"Tool {SELECT_TENANT_TOOL!r} requires NW_MULTITENANCY_ENABLED=true",
            )
        self._tenant_session.assert_switch_allowed()
        tenant_id = _optional_str(arguments.get("tenant_id"))
        if not tenant_id:
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{SELECT_TENANT_TOOL} requires tenant_id"
            )
        request_tenant = _session_tenant_ctx.get()
        # An HTTP caller is bound to its request tenant: it may re-select it, never another.
        if request_tenant is not None and tenant_id != request_tenant:
            raise NodeWireError(
                ErrorCode.TENANT_IDENTITY_MISMATCH,
                f"tenant_id {tenant_id!r} does not match the request tenant {request_tenant!r}",
            )
        self._tenant_session.select_tenant(tenant_id)
        connector_id = _optional_str(arguments.get("connector_id"))
        configs = self._list_configs_for_tenant(tenant_id, connector_id)
        have: List[str] = []
        missing: List[str] = []
        selected_name = self._tenant_session.selected_config_name
        if selected_name:
            have, missing = self._config_coverage(tenant_id, selected_name)
        logger.info(
            "MCP tool resolved | tool=%s | tenant_id=%s | connector_id=%s",
            SELECT_TENANT_TOOL,
            tenant_id,
            connector_id or "(all)",
            extra={
                "tool_name": SELECT_TENANT_TOOL,
                "tenant_id": tenant_id,
                "connector_id": connector_id or "",
            },
        )
        return {
            "ok": True,
            "tenant_id": tenant_id,
            "connector_id": connector_id,
            "configs": configs,
            "selected_config_name": selected_name,
            "connectors_with_config": have,
            "connectors_missing_config": missing,
        }

    async def _invoke_select_config(
        self,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None,
    ) -> Dict[str, Any]:
        if not is_multitenancy_enabled():
            raise NodeWireError(
                ErrorCode.UNKNOWN_TOOL,
                f"Tool {SELECT_CONFIG_TOOL!r} requires NW_MULTITENANCY_ENABLED=true",
            )
        config_name = _optional_str(arguments.get("config_name"))
        if not config_name:
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{SELECT_CONFIG_TOOL} requires config_name"
            )
        tenant_id = self._effective_tenant_id(identity)
        have, missing = self._tenant_session.select_config(tenant_id, config_name)
        logger.info(
            "MCP tool resolved | tool=%s | tenant_id=%s | config_name=%s",
            SELECT_CONFIG_TOOL,
            tenant_id,
            config_name,
            extra={
                "tool_name": SELECT_CONFIG_TOOL,
                "tenant_id": tenant_id,
                "config_name": config_name,
            },
        )
        return {
            "ok": True,
            "tenant_id": tenant_id,
            "config_name": config_name,
            "connectors_with_config": have,
            "connectors_missing_config": missing,
        }

    def _ensure_identity(
        self,
        *,
        identity: CallerIdentity | None,
        meta: Mapping[str, Any] | None = None,
    ) -> CallerIdentity | None:
        if identity is not None:
            return identity
        request_identity = _streamable_http_identity_ctx.get()
        if request_identity is not None:
            return request_identity
        return authenticate_mcp_request(
            headers=_http_request_headers.get(),
            meta=meta,
            upstream_passthrough=self._upstream_passthrough,
            upstream_granted_scopes=self._upstream_passthrough_scopes,
        )

    def _request_meta_from_context(self) -> Mapping[str, Any] | None:
        try:
            from mcp.server.lowlevel.server import request_ctx

            ctx = request_ctx.get()
        except Exception:
            return None
        if ctx is None or ctx.meta is None:
            return None
        if hasattr(ctx.meta, "model_dump"):
            dumped = ctx.meta.model_dump()  # type: ignore[attr-defined]
            if isinstance(dumped, dict):
                return dumped
            return None
        if isinstance(ctx.meta, dict):
            return ctx.meta
        return None

    def _resolve_tool_name(self, name: str) -> Tuple[str, str]:
        """Map advertised or legacy MCP tool name to ``(connector_id, action)``."""
        if "." in name:
            connector_id, action = name.split(".", 1)
            return connector_id, action

        # The index is keyed by advertised name, in manifest order: O(1) per call.
        _, index = self._manifest()
        matches: List[Tuple[str, str]] = [
            (str(entry["connector_id"]), str(entry["action"]))
            for entry in index.get(name, ())
            if self._connector_ids is None or str(entry["connector_id"]) in self._connector_ids
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise NodeWireError(ErrorCode.UNKNOWN_TOOL, f"Ambiguous MCP tool name {name!r}")
        raise NodeWireError(
            ErrorCode.UNKNOWN_TOOL,
            f"Unknown tool {name!r}. Expected '<connector>_<action>' "
            f"(or legacy '<connector>.<action>').",
        )

    async def invoke_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None = None,
    ) -> Dict[str, Any]:
        identity = self._ensure_identity(identity=identity)
        try:
            # Skip rate limiting if disabled
            if os.environ.get("NW_RATE_LIMIT_DISABLED", "false").lower() not in (
                "true",
                "1",
                "yes",
            ):
                await global_rate_limiter.acquire()
        except RateLimitExceeded as e:
            raise NodeWireError(ErrorCode.RATE_LIMIT_EXCEEDED, str(e))

        # Opt-in per-identity limiter (off by default; M-2, 2026-09-01 review).
        # Shared with REST/gRPC via node_wire_runtime.rate_limit so one noisy
        # caller can't exhaust the global bucket for every other MCP client.
        if per_identity_rate_limit_enabled():
            limiter = get_per_identity_rate_limiter()
            identity_key = identity_rate_limit_key(
                identity.principal if identity else None, fallback="mcp"
            )
            result = limiter.consume(f"mcp:{name}:{identity_key}")
            if not result.allowed:
                raise NodeWireError(
                    ErrorCode.RATE_LIMIT_EXCEEDED,
                    f"Rate limit exceeded, retry after {result.retry_after_seconds}s",
                )

        arguments = dict(arguments or {})
        # LLMs often fill optional schema keys with null; treat as omitted.
        arguments = {k: v for k, v in arguments.items() if v is not None}

        if name in LIST_CONFIGS_TOOL_ALIASES:
            return await self._invoke_list_configs(arguments, identity=identity)
        if name in LIST_TENANTS_TOOL_ALIASES:
            return await self._invoke_list_tenants(arguments, identity=identity)
        if name in SELECT_TENANT_TOOL_ALIASES:
            return await self._invoke_select_tenant(arguments, identity=identity)
        if name in SELECT_CONFIG_TOOL_ALIASES:
            return await self._invoke_select_config(arguments, identity=identity)
        if name in (SEARCH_TOOLS_TOOL, CALL_TOOL_TOOL):
            if self._tool_mode != "search":
                raise NodeWireError(
                    ErrorCode.UNKNOWN_TOOL,
                    f"Unknown tool {name!r}: tool search is off on this server "
                    "(NW_MCP_TOOL_MODE=search enables it).",
                )
            if name == SEARCH_TOOLS_TOOL:
                return self._invoke_search_tools(arguments, identity=identity)
            return await self._invoke_call_tool(arguments, identity=identity)

        return await self._run_connector_tool(name, arguments, identity=identity)

    def _search_mode_tools(self, tool_count: int) -> List[Dict[str, Any]]:
        """The two tools listed in search mode; ``tool_count`` is what search can reach."""
        connectors = ", ".join(sorted(self._connector_ids)) if self._connector_ids else "all"
        return [
            {
                "name": SEARCH_TOOLS_TOOL,
                "description": (
                    f"Search the {tool_count} tools on this server (connectors: {connectors}) "
                    "by keywords describing the task, e.g. 'post message channel'. Returns the "
                    "best matches with their arguments. Then run one with "
                    f"{CALL_TOOL_TOOL}."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Keywords describing what you want to do.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": (
                                f"Maximum tools to return (default {_SEARCH_DEFAULT_LIMIT}, "
                                f"at most {_SEARCH_MAX_LIMIT})."
                            ),
                        },
                    },
                    "required": ["query"],
                },
                "output_schema": {"type": "object"},
            },
            {
                "name": CALL_TOOL_TOOL,
                "description": (
                    f"Run a tool found with {SEARCH_TOOLS_TOOL}. Pass its exact name and "
                    "arguments matching the inputSchema it returned."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Tool name from the search."},
                        "arguments": {
                            "type": "object",
                            "description": "Arguments for that tool.",
                        },
                    },
                    "required": ["name"],
                },
                "output_schema": {"type": "object"},
            },
        ]

    def _search_index(self) -> Bm25Index:
        """BM25 index over every connector tool, rebuilt when the manifest is."""
        manifest, _ = self._manifest()
        cached = self._search_index_cache
        if cached is None or cached[0] is not manifest:
            documents: Dict[str, str] = {}
            for entry in manifest:
                tool = advertised_tool(entry, multitenancy=False)
                parts = [tool["name"], tool["description"]]
                for arg, spec in (tool["inputSchema"].get("properties") or {}).items():
                    parts.append(str(arg))
                    if isinstance(spec, dict) and spec.get("description"):
                        parts.append(str(spec["description"]))
                documents[tool["name"]] = " ".join(parts)
            cached = (manifest, Bm25Index(documents))
            self._search_index_cache = cached
        return cached[1]

    def _invoke_search_tools(
        self, arguments: Dict[str, Any], *, identity: CallerIdentity | None
    ) -> Dict[str, Any]:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{SEARCH_TOOLS_TOOL} requires a non-empty query"
            )
        try:
            limit = int(arguments.get("limit", _SEARCH_DEFAULT_LIMIT))
        except (TypeError, ValueError):
            limit = _SEARCH_DEFAULT_LIMIT
        limit = max(1, min(limit, _SEARCH_MAX_LIMIT))

        _, index_by_name = self._manifest()
        scope_map = load_scope_map_from_env()
        default_mode = load_scope_policy_default_from_env()
        found: List[Dict[str, Any]] = []
        # Rank everything, then keep what this caller may see: a hidden tool must
        # not be found, and filtering before truncating keeps `limit` results.
        for name in self._search_index().search(query, limit=len(index_by_name)):
            entries = index_by_name.get(name) or []
            if len(entries) != 1 or not self._tool_visible(
                entries[0], identity, scope_map=scope_map, default_mode=default_mode
            ):
                continue
            entry = entries[0]
            # Same value as advertised_tool(entry), but from the schema cache that
            # tools/list and tools/call share (the index key is the advertised name).
            found.append(
                {
                    "name": name,
                    "description": _tool_description(entry),
                    "inputSchema": self._advertised_entry_schema(entry)[0],
                }
            )
            if len(found) == limit:
                break

        logger.info(
            "MCP tool search | query=%s | matches=%d",
            query,
            len(found),
            extra={"tool_name": SEARCH_TOOLS_TOOL, "matches": len(found)},
        )
        if not found:
            return {
                "ok": True,
                "query": query,
                "tools": [],
                "message": "No tools matched. Try other keywords, e.g. the object and the verb.",
            }
        return {
            "ok": True,
            "query": query,
            "tools": found,
            "message": f"Run one with {CALL_TOOL_TOOL}: pass its name and arguments.",
        }

    async def _invoke_call_tool(
        self, arguments: Dict[str, Any], *, identity: CallerIdentity | None
    ) -> Dict[str, Any]:
        name = arguments.get("name")
        if not isinstance(name, str) or not name.strip():
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{CALL_TOOL_TOOL} requires the tool name"
            )
        tool_args = arguments.get("arguments") or {}
        if not isinstance(tool_args, dict):
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{CALL_TOOL_TOOL}: arguments must be an object"
            )
        if name in (SEARCH_TOOLS_TOOL, CALL_TOOL_TOOL):
            raise NodeWireError(
                ErrorCode.VALIDATION_ERROR, f"{name!r} cannot be called through {CALL_TOOL_TOOL}"
            )
        # Same schema and validator a direct tools/call uses. None = unknown or
        # hidden from this caller; both read as unknown, so nothing leaks.
        found = self._advertised_schema_and_validator(name, identity=identity)
        if found is None:
            raise NodeWireError(
                ErrorCode.UNKNOWN_TOOL,
                f"Unknown tool {name!r}. Use {SEARCH_TOOLS_TOOL} to find tools.",
            )
        schema, validator = found
        problem = validate_tool_arguments(tool_args, schema, validator=validator)
        if problem:
            raise NodeWireError(ErrorCode.VALIDATION_ERROR, problem)
        tool_args = {k: v for k, v in tool_args.items() if v is not None}
        return await self._run_connector_tool(name, tool_args, identity=identity)

    async def _run_connector_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        *,
        identity: CallerIdentity | None,
    ) -> Dict[str, Any]:
        """Run a connector tool; callers have already rate-limited and dropped nulls."""
        connector_id, action = self._resolve_tool_name(name)

        if self._connector_ids is not None and connector_id not in self._connector_ids:
            raise NodeWireError(
                ErrorCode.CONNECTOR_NOT_AVAILABLE,
                f"Connector {connector_id!r} is not allowed on this MCP server.",
            )

        # tenant_id stays header/JWT-only here (matches REST's header, gRPC's
        # metadata) — strip any LLM-supplied value so it never reaches
        # connector.run() or overrides tenant resolution.
        arguments.pop("tenant_id", None)
        # config_name is a per-request tool-call argument (matches REST's
        # payload field, gRPC's request field) — pop it off the connector
        # payload but thread the value through to resolution; it outranks
        # the shared nw_select_config selection. Not just an LLM extra.
        config_arg = _optional_str(arguments.pop("config_name", None))
        config_name = self._tenant_session.effective_config_name(config_arg=config_arg)
        tenant_id = self._effective_tenant_id(identity)

        max_items = int(os.environ.get("NW_MCP_MAX_LIST_ITEMS", "50"))
        clamped_params: Dict[str, Any] = {}
        connector_cls = get_connector_registry().get(connector_id)
        if connector_cls is not None:
            # sdk_action_meta is newer than the published node-wire-runtime; fall back to it.
            lookup = getattr(connector_cls, "sdk_action_meta", None)
            meta = (
                lookup(action)
                if lookup is not None
                else connector_cls.sdk_action_metas().get(action)
            )
            if meta and hasattr(meta.input_model, "model_fields"):
                for page_param in ["page_size", "limit", "_count"]:
                    if page_param in meta.input_model.model_fields:
                        current_val = arguments.get(page_param)
                        if current_val is None:
                            arguments[page_param] = max_items
                            clamped_params[page_param] = max_items
                        else:
                            try:
                                val = int(current_val)
                                arguments[page_param] = min(val, max_items)
                                clamped_params[page_param] = arguments[page_param]
                            except (ValueError, TypeError):
                                logger.debug(
                                    "Ignoring non-numeric pagination parameter %s=%r",
                                    page_param,
                                    current_val,
                                )

        trace_id = arguments.get("trace_id") or str(uuid.uuid4())

        try:
            response = await invoke(
                self._factory,
                connector_id=connector_id,
                action=action,
                payload=arguments,
                protocol="mcp",
                tenant_id=tenant_id,
                exposure=self._exposure,
                config_name=config_name,
                principal=identity.principal if identity else None,
                scopes=identity.scopes if identity else None,
            )
            stream_completion_log(trace_id, True, connector_id=connector_id, action=action)
        except ConnectorNotExposed:
            raise NodeWireError(
                ErrorCode.CONNECTOR_NOT_AVAILABLE,
                f"Connector {connector_id!r} is not available via MCP.",
            )
        except ActionNotExposed as exc:
            raise NodeWireError(ErrorCode.ACTION_NOT_EXPOSED, str(exc))
        except ConfigNotFoundError:
            if config_name is not None:
                raise NodeWireError(
                    ErrorCode.CONFIG_NOT_FOUND,
                    f"Config {config_name!r} is not defined for connector "
                    f"{connector_id!r} on tenant {tenant_id!r}.",
                )
            raise NodeWireError(
                ErrorCode.CONNECTOR_NOT_AVAILABLE,
                f"Connector {connector_id!r} is not available via MCP.",
            )
        except Exception:
            stream_completion_log(trace_id, False, connector_id=connector_id, action=action)
            raise

        resolved_config_name = config_name
        if is_multitenancy_enabled():
            try:
                connector = await self._factory.get(
                    connector_id,
                    tenant_id=tenant_id,
                    config_name=config_name,
                )
                resolved_config_name = connector.config_name
            except ConfigNotFoundError:
                # Best-effort resolution for the log line below only — invoke()
                # above already ran successfully, so fall back to the
                # caller-supplied config_name rather than fail the tool call.
                pass
            logger.info(
                "MCP tool resolved | tool=%s | tenant_id=%s | config_name=%s",
                name,
                tenant_id,
                resolved_config_name or "(default)",
                extra={
                    "tool_name": name,
                    "connector_id": connector_id,
                    "action": action,
                    "tenant_id": tenant_id,
                    "config_name": resolved_config_name or "",
                },
            )

        raw_response = response.model_dump()

        # Enforce MCP sampling guardrail
        processed_payload, was_truncated, item_count, next_token = _process_response_payload(
            raw_response, max_items
        )

        # Overwrite raw_response in place
        raw_response.clear()
        raw_response.update(processed_payload)

        # Add _system_pagination_used metadata (keeps old clients/MCP inspector working)
        if clamped_params:
            raw_response["_system_pagination_used"] = clamped_params

        # IMPORTANT: Inject metadata IN-BAND inside the "data" dictionary so client UIs
        # (like Toolhive / Agent chat) that only render the `data` block will explicitly see it.
        if "data" in raw_response and isinstance(raw_response["data"], dict):
            pagination_meta: dict[str, Any] = {}
            if clamped_params:
                pagination_meta["coerced_parameters"] = clamped_params
            pagination_meta["items_returned"] = item_count
            if was_truncated:
                pagination_meta["was_truncated_by_server"] = True
            if next_token:
                pagination_meta["next_page_token"] = next_token
            # Prepend it visually for the LLM
            raw_response["data"] = {
                "_server_pagination_metadata": pagination_meta,
                **raw_response["data"],
            }

        # We also inject explicitly into the root if it doesn't have a data block
        elif not isinstance(raw_response.get("data"), dict):
            raw_response["_server_pagination_metadata"] = {
                "coerced_parameters": clamped_params,
                "items_returned": item_count,
                "next_page_token": next_token,
            }

        # Build dynamic system message
        sys_msgs = []
        if clamped_params:
            sys_msgs.append(
                f"[System Pagination] Arguments coerced to safeguard limits: {json.dumps(clamped_params)}"
            )

        if item_count > 0:
            count_msg = f"[System Guardrail] The connector returned {item_count} items."
            if was_truncated:
                count_msg += f" (truncated to {max_items} to preserve context)"
            sys_msgs.append(count_msg)

        if next_token:
            sys_msgs.append(
                f"[System Pagination] nextPageToken available for next query: '{next_token}'"
            )

        if was_truncated and not next_token:
            sys_msgs.append(
                f"[System Guardrail WARNING] Data exceeded {max_items} items and was hard-truncated. "
                "No native next page token was found! You MUST retry this query with an explicit "
                f"`page_size` or limit parameter set to {max_items} to force the API to generate valid cursors."
            )

        if sys_msgs:
            combined_sys_msgs = "\n".join(sys_msgs)
            if raw_response.get("message"):
                raw_response["message"] = f"{raw_response['message']}\n\n{combined_sys_msgs}"
            else:
                raw_response["message"] = combined_sys_msgs

        return raw_response

    def _setup_lowlevel_server(self) -> Any:
        from mcp.server import Server as LowLevelServer

        # Published once here rather than in every tool description.
        low = LowLevelServer(
            self._server_name,
            instructions=(
                "Node Wire connector tools. Pass the fields in each tool's inputSchema. "
                f"Manifest contract v{MCP_MANIFEST_CONTRACT_VERSION}."
            ),
        )

        # Typed exactly ListToolsRequest (module-level import, no default) so the SDK passes the
        # request: it passes None when refreshing its own tool cache inside a tools/call.
        @low.list_tools()
        async def handle_list_tools(request: ListToolsRequest) -> list[Any]:
            if request is None:
                # The SDK refreshing its own tool cache inside a tools/call (a tool name it
                # has not seen listed). Nothing reaches the client: with validate_input=False
                # and no outputSchema the cache only stops "not listed" warnings, so it gets
                # every tool, prebuilt, without the auth check and visibility filtering that
                # handle_call_tool does itself.
                return self._advertised_tools()[1]
            meta = self._request_meta_from_context()
            try:
                identity = self._ensure_identity(identity=None, meta=meta)
            except McpAuthError as exc:
                logger.warning(
                    "MCP tools/list denied by authentication",
                    extra={
                        "status_code": exc.status_code,
                        "error_code": exc.error_code,
                    },
                )
                raise RuntimeError(json.dumps(exc.to_payload())) from exc
            if identity:
                logger.info(
                    "MCP tools/list authorized",
                    extra={
                        "principal": identity.principal,
                        "tenant_id": identity.tenant_id or "",
                        "auth_type": identity.auth_type,
                    },
                )
            return self._advertised_tool_list(identity)

        # Validation is done here instead, so the error names the offending path;
        # the SDK's own reporter drops it (see format_tool_validation_error).
        @low.call_tool(validate_input=False)
        async def handle_call_tool(tool_name: str, arguments: dict) -> Any:
            meta = self._request_meta_from_context()
            try:
                identity = self._ensure_identity(identity=None, meta=meta)
            except McpAuthError as exc:
                return _auth_failure(exc, tool_name)

            if identity:
                logger.info(
                    "MCP tools/call authorized",
                    extra={
                        "tool_name": tool_name,
                        "principal": identity.principal,
                        "tenant_id": identity.tenant_id or "",
                        "auth_type": identity.auth_type,
                    },
                )
            # After auth, so an unauthenticated caller cannot probe tool shapes.
            found = self._advertised_schema_and_validator(tool_name, identity=identity)
            schema, validator = found if found is not None else (None, None)
            problem = validate_tool_arguments(arguments or {}, schema, validator=validator)
            try:
                if problem:
                    raise NodeWireError(ErrorCode.VALIDATION_ERROR, problem)
                result = await self.invoke_tool(tool_name, arguments or {}, identity=identity)
            except McpAuthError as exc:
                return _auth_failure(exc, tool_name)
            except NodeWireError as exc:
                tenant = (identity.tenant_id if identity else None) or ""
                return _failed_call(reject(exc, action=tool_name, tenant_id=tenant))
            if isinstance(result, dict) and result.get("success") is False:
                # The connector ran and failed: the runtime already logged it under its trace_id.
                return _failed_call(ConnectorResponse.model_validate(result), structured=result)
            return result

        return low

    async def _run_stdio_async(self) -> None:
        from mcp.server.stdio import stdio_server
        from mcp.server import NotificationOptions
        from mcp.types import JSONRPCMessage, JSONRPCResponse
        from mcp.shared.message import SessionMessage

        import anyio

        # §6.4: one process, one tenant — pin from env at stdio start (not on HTTP).
        raw = os.getenv("NW_TENANT_ID")
        self._tenant_session.set_env_pin(raw.strip() if raw and raw.strip() else None)

        check_scope_policy_config()
        check_tenancy_config(())  # stdio: no header, so no shared-key rule
        log_effective_mcp_auth_state()

        low = self._setup_lowlevel_server()
        server_name = self._server_name

        async with stdio_server() as (read_stream, write_stream):
            filt_send, filt_recv = anyio.create_memory_object_stream(0)

            async def filter_loop() -> None:
                try:
                    async with filt_send:
                        async for item in read_stream:
                            if (
                                not isinstance(item, Exception)
                                and _jsonrpc_method(item) == "server/discover"
                            ):
                                req_id = item.message.root.id
                                reply = SessionMessage(
                                    message=JSONRPCMessage(
                                        JSONRPCResponse(
                                            jsonrpc="2.0",
                                            id=req_id,
                                            result=_server_discover_result(server_name),
                                        )
                                    )
                                )
                                await write_stream.send(reply)
                                continue
                            await filt_send.send(item)
                except anyio.ClosedResourceError:
                    # Peer/transport torn down mid-send (e.g. client disconnected or the
                    # task group is winding down) — nothing left to forward to, ignore.
                    pass

            async with anyio.create_task_group() as tg:
                tg.start_soon(filter_loop)
                await low.run(
                    filt_recv,
                    write_stream,
                    low.create_initialization_options(notification_options=NotificationOptions()),
                )
                tg.cancel_scope.cancel()

    def run_stdio(self) -> None:
        import anyio

        anyio.run(self._run_stdio_async)

    def _build_streamable_http_app(self, *, session_manager: Any = None, path: str) -> Any:
        from contextlib import asynccontextmanager

        from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
        from starlette.applications import Starlette
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        if session_manager is None:
            # Simplified: stateless, so the SDK runs each request's server in that request's
            # context. A stateful session keeps the first request's identity, tenant and
            # upstream bearer for its lifetime; this binding keeps no MCP session state.
            session_manager = StreamableHTTPSessionManager(
                self._setup_lowlevel_server(), json_response=True, stateless=True
            )
        upstream_passthrough = self._upstream_passthrough
        upstream_granted_scopes = self._upstream_passthrough_scopes

        @asynccontextmanager
        async def lifespan(app: Starlette):
            async with session_manager.run():
                yield

        class StreamableHttpAuthMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request: Request, call_next):  # type: ignore[override]
                if request.url.path != path:
                    return await call_next(request)
                try:
                    identity = authenticate_mcp_request(
                        headers=request.headers,
                        upstream_passthrough=upstream_passthrough,
                        upstream_granted_scopes=upstream_granted_scopes,
                    )
                except McpAuthError as exc:
                    headers: Dict[str, str] = {}
                    if exc.www_authenticate:
                        headers["WWW-Authenticate"] = exc.www_authenticate
                    return JSONResponse(
                        status_code=exc.status_code,
                        content=exc.to_payload(),
                        headers=headers,
                    )

                # §6.3: pin tenant for this HTTP request; never use
                # process NW_TENANT_ID (stdio-only) so it cannot override X-Tenant-ID.
                try:
                    session_tenant = resolve_tenant_id(
                        headers=request.headers,
                        jwt_identity=identity,
                        env_pin=None,
                    )
                except MissingTenantError as exc:
                    return JSONResponse(
                        status_code=400,
                        content={"detail": str(exc), "error_code": "MISSING_TENANT"},
                    )
                except TenantIdentityMismatchError as exc:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": str(exc), "error_code": "TENANT_IDENTITY_MISMATCH"},
                    )
                token = _streamable_http_identity_ctx.set(identity)
                tenant_token = _session_tenant_ctx.set(session_tenant)
                key_token = _session_key_ctx.set(
                    (
                        identity.principal if identity is not None else "",
                        session_tenant,
                        (request.headers.get("mcp-session-id") or "").strip(),
                    )
                )
                try:
                    return await call_next(request)
                finally:
                    _session_key_ctx.reset(key_token)
                    _session_tenant_ctx.reset(tenant_token)
                    _streamable_http_identity_ctx.reset(token)
                    reset_upstream_passthrough_context()

        # Use a wrapper class to ensure Starlette treats this as an ASGI app
        # without the automatic redirection logic of Mount().
        class _ASGIApp:
            def __init__(self, handler):
                self.handler = handler

            async def __call__(self, scope, receive, send):
                headers = {
                    key.decode("latin-1"): value.decode("latin-1")
                    for key, value in scope.get("headers", [])
                }
                token = _http_request_headers.set(headers)
                try:
                    await self.handler(scope, receive, send)
                finally:
                    _http_request_headers.reset(token)

        starlette_app = Starlette(
            lifespan=lifespan,
            routes=[
                Route(
                    path,
                    endpoint=_ASGIApp(session_manager.handle_request),
                    # POST only: with no session there is nothing to push on a GET stream.
                    methods=["POST"],
                )
            ],
        )
        starlette_app.add_middleware(StreamableHttpAuthMiddleware)
        return starlette_app

    async def _run_streamable_http_async(self) -> None:
        import uvicorn

        host = resolve_mcp_host()
        port = int(os.getenv("NW_MCP_PORT", "8081"))
        path = os.getenv("NW_MCP_PATH", "/mcp")

        if is_public_bind_host(host):
            logger.warning(
                "MCP streamable-http binding to all interfaces; "
                "set NW_MCP_HOST=127.0.0.1 for local-only access",
                extra={"host": host, "port": port},
            )

        check_scope_policy_config()
        check_tenancy_config(("NW_MCP_API_KEY",))
        log_effective_mcp_auth_state()

        starlette_app = self._build_streamable_http_app(path=path)

        logger.info(f"Starting MCP streamable-http server on {host}:{port}{path}")
        config = uvicorn.Config(starlette_app, host=host, port=port, log_level="info")
        server = uvicorn.Server(config)
        await server.serve()

    def run_streamable_http(self) -> None:
        import anyio

        anyio.run(self._run_streamable_http_async)

    def run(self, transport: str = "stdio") -> None:
        transport = transport.strip().lower()
        if transport == "stdio":
            self.run_stdio()
        elif transport == "streamable-http":
            self.run_streamable_http()
        else:
            raise ValueError(f"Unsupported MCP transport: {transport}")


if __name__ == "__main__":
    # Simple demo runner that emits the tool list as JSON to stdout and exits.
    import sys

    server = McpServer()
    sys.stdout.write(json.dumps(server.list_tools(), indent=2) + "\n")
