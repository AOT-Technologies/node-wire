# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

# REUSE-IgnoreStart
# String literals below emit SPDX headers into generated files; ignore them here.

"""Emit staged connector dual layout from DeriveResult."""

from __future__ import annotations

import json
import logging
import re

# Only used to run ruff with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import textwrap
import tomllib
from pathlib import Path
from typing import Any

from nw_connector_builder.derive.operations import DeriveResult

logger = logging.getLogger(__name__)

# Every value interpolated into generated Python/TOML source must either be
# constrained to this safe character set or passed through repr()/an escaper
# first — never spliced raw into a string literal. connector_id also becomes
# a Python identifier fragment (class/module names), so this is required for
# correctness, not just safety.
_CONNECTOR_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _validate_connector_id(connector_id: str) -> None:
    if not _CONNECTOR_ID_RE.fullmatch(connector_id):
        raise ValueError(
            f"invalid connector_id {connector_id!r}: must match {_CONNECTOR_ID_RE.pattern!r}"
        )


def _py_type(hint: str, required: bool, default: Any) -> str:
    if (
        hint in {"str", "int", "float", "bool"}
        or hint.startswith("list[")
        or hint.startswith("dict[")
        or hint.startswith("Literal[")
    ):
        base = hint
    else:
        # Unresolved / unknown names → Any (never emit dangling class refs).
        base = "Any"
    if not required and default is None:
        return f"{base} | None"
    return base


def binary_format(schema: Any) -> str | None:
    """``"binary"`` when a schema describes raw bytes, which callers pass base64-encoded.

    OAS 3.0 says ``format: binary`` / ``byte``; 3.1+ says ``contentEncoding: base64`` or a
    non-text ``contentMediaType``.
    """
    if not isinstance(schema, dict):
        return None
    if schema.get("contentEncoding") == "base64url":
        return "base64url"
    if schema.get("format") in ("binary", "byte") or schema.get("contentEncoding") == "base64":
        return "binary"
    media = str(schema.get("contentMediaType") or "").lower()
    if media and not (media.startswith("text/") or "json" in media or "xml" in media):
        return "binary"
    return None


def _field_extra(plan_param) -> str:  # noqa: ANN001
    style = repr(plan_param.style) if plan_param.style is not None else "None"
    explode = repr(plan_param.explode) if plan_param.explode is not None else "None"
    media = repr(plan_param.media_type) if plan_param.media_type is not None else "None"
    extra = [
        f'"nw_in": {plan_param.location!r}',
        f'"nw_wire_name": {plan_param.wire_name!r}',
        f'"nw_style": {style}',
        f'"nw_explode": {explode}',
        f'"nw_media_type": {media}',
    ]
    if getattr(plan_param, "allow_reserved", False):
        extra.append('"nw_allow_reserved": True')
    if getattr(plan_param, "part_content_type", None):
        extra.append(f'"nw_part_content_type": {plan_param.part_content_type!r}')
    if binary_format(plan_param.schema):
        extra.append(f'"nw_format": {binary_format(plan_param.schema)!r}')
    schema = plan_param.schema if isinstance(plan_param.schema, dict) else {}
    # Advertised to the caller, not enforced: spec regexes are ECMA dialect, and
    # upstream validates. `format` tells an agent what a string should look like.
    if isinstance(schema.get("pattern"), str) and _scalar_hint(plan_param) == "str":
        extra.append(f'"pattern": {schema["pattern"]!r}')
    if isinstance(schema.get("format"), str) and not binary_format(schema):
        extra.append(f'"format": {schema["format"]!r}')
    enum = schema.get("enum")
    if (
        _scalar_hint(plan_param) == "float"
        and isinstance(enum, list)
        and enum
        and all(_number(v) for v in enum)
    ):
        # Literal cannot hold floats; advertise the allowed numbers instead.
        extra.append(f'"enum": {enum!r}')
    return "{" + ", ".join(extra) + "}"


def _scalar_hint(param) -> str:  # noqa: ANN001
    return param.python_type_hint


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# An upper bound this large limits nothing in practice (Java's Integer.MAX_VALUE is how Java APIs
# such as Fineract spell "no maximum" for maxItems / maxLength; the server enforces any real cap).
# As a Field bound it would make a random-data generator such as polyfactory build a list or
# string that long, so the generated model test hangs or exhausts memory. Not emitted.
_NO_MAXIMUM = 100_000


def _size_bound(schema: dict, key: str) -> int | None:
    value = schema.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    if key.startswith("max") and value >= _NO_MAXIMUM:
        return None
    return value


def _unbounded(param) -> bool:  # noqa: ANN001
    """True when the param carries a ``maxItems`` / ``maxLength`` that ``_NO_MAXIMUM`` drops."""
    schema = param.schema if isinstance(param.schema, dict) else {}
    return any(
        isinstance(schema.get(k), int)
        and not isinstance(schema[k], bool)
        and schema[k] >= _NO_MAXIMUM
        for k in ("maxItems", "maxLength")
    )


def _constraint_kwargs(param) -> str:  # noqa: ANN001
    """Pydantic ``Field`` constraints from the parameter's schema (validated on every call).

    ``exclusiveMinimum`` / ``exclusiveMaximum`` are booleans beside ``minimum`` /
    ``maximum`` in OpenAPI 3.0 and numbers of their own in 3.1+.
    """
    schema = param.schema if isinstance(param.schema, dict) else {}
    hint = param.python_type_hint
    kwargs: list[str] = []
    if hint in ("int", "float"):
        lo, hi = schema.get("minimum"), schema.get("maximum")
        ex_lo, ex_hi = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
        if _number(ex_lo):
            kwargs.append(f"gt={ex_lo!r}")
        elif _number(lo):
            kwargs.append(f"{'gt' if ex_lo is True else 'ge'}={lo!r}")
        if _number(ex_hi):
            kwargs.append(f"lt={ex_hi!r}")
        elif _number(hi):
            kwargs.append(f"{'lt' if ex_hi is True else 'le'}={hi!r}")
        if _number(schema.get("multipleOf")) and schema["multipleOf"] > 0:
            kwargs.append(f"multiple_of={schema['multipleOf']!r}")
    elif hint == "str":
        for key, kw in (("minLength", "min_length"), ("maxLength", "max_length")):
            if (bound := _size_bound(schema, key)) is not None:
                kwargs.append(f"{kw}={bound!r}")
    elif hint.startswith("list["):
        for key, kw in (("minItems", "min_length"), ("maxItems", "max_length")):
            if (bound := _size_bound(schema, key)) is not None:
                kwargs.append(f"{kw}={bound!r}")
    return "".join(f", {k}" for k in kwargs)


def _string_enum(param) -> list[Any] | None:  # noqa: ANN001
    """The param's allowed values (``enum``, or a scalar ``const``) matching its type.

    ``None`` in an enum (a nullable enum) is dropped: an unset field is already
    ``None``, and nulls are never sent.
    """
    schema = param.schema if isinstance(param.schema, dict) else {}
    enum = schema.get("enum")
    if "const" in schema and not isinstance(schema["const"], (dict, list)):
        enum = [schema["const"]]
    if not isinstance(enum, list):
        return None
    values = [v for v in enum if v is not None]
    kind = {"str": str, "int": int, "bool": bool}.get(param.python_type_hint)
    if not values or kind is None:
        return None
    if not all(type(v) is kind for v in values):
        return None
    return list(dict.fromkeys(values))


def _type_hint(param) -> str:  # noqa: ANN001
    """Annotation base for a param: a Literal for string enums, else the derived hint.

    A Literal makes Pydantic enforce the enum on every binding, not just advertise
    it in the MCP schema. Values are spec text, so each goes through repr().
    """
    enum = _string_enum(param)
    if enum:
        return "Literal[" + ", ".join(repr(v) for v in enum) + "]"
    return param.python_type_hint


def _alias_needed(param, wire_counts: dict[str, int], field_names: set[str]) -> bool:  # noqa: ANN001
    """Alias a field to its wire name only when that name is unambiguous.

    After a collision rename (``channel__query`` beside body ``channel``) or when
    two params share a wire name in different locations, an alias would make one
    input key populate two fields under ``populate_by_name``. Never ``action``: every
    input model has that field as its dispatch discriminator, so a body field named
    ``action`` (renamed ``action_param``) aliased back to it would claim the
    discriminator's value.
    """
    if param.field_name == param.wire_name or param.wire_name == "action":
        return False
    return wire_counts[param.wire_name] == 1 and param.wire_name not in field_names


def _whole_body_type(schema: Any, media_type: str | None = None) -> str:
    """Annotation for a single ``body`` argument, from the body schema's type.

    Object and unknown bodies stay ``dict[str, Any]`` rather than ``Any``: Pydantic
    emits ``anyOf[{}, null]`` for ``Any``, which MCP clients reject. Media types that
    are neither JSON nor form fields (``text/*``, XML, ``application/octet-stream``,
    images, …) take the body as one string: text as-is, binary base64-encoded.
    """
    mt = (media_type or "application/json").lower()
    is_fields = (
        "json" in mt or mt == "application/x-www-form-urlencoded" or mt.startswith("multipart/")
    )
    if not is_fields:
        return "str"
    t = schema.get("type") if isinstance(schema, dict) else None
    if t == "array":
        return "list[Any]"
    if t == "string":
        return "str"
    return "dict[str, Any]"


def _example_placeholder(param) -> Any:  # noqa: ANN001
    """A value for a required field in the example test that meets its constraints."""
    if param.default is not None:
        return param.default
    enum = _string_enum(param)
    if enum:
        return enum[0]
    schema = param.schema if isinstance(param.schema, dict) else {}
    hint = param.python_type_hint
    if hint in ("int", "float"):
        import math

        lo = schema.get("exclusiveMinimum") if _number(schema.get("exclusiveMinimum")) else None
        lo = lo if lo is not None else schema.get("minimum")
        value = (math.floor(lo) + 1) if _number(lo) else 1
        step = schema.get("multipleOf")
        if _number(step) and step > 0:
            value = math.ceil(value / step) * step
        return int(value) if hint == "int" else float(value)
    if hint == "bool":
        return True
    if hint.startswith("list["):
        n = schema.get("minItems") if isinstance(schema.get("minItems"), int) else 0
        item = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        sample = {"string": "example", "integer": 1, "number": 1.0, "boolean": True}
        return [sample.get(str(item.get("type")), "example") for _ in range(n)]
    if hint.startswith("dict["):
        return {}
    text = "example"
    if isinstance(schema.get("minLength"), int):
        text = text.ljust(schema["minLength"], "x")
    if isinstance(schema.get("maxLength"), int):
        text = text[: schema["maxLength"]]
    return text


# Emitted into every generated schema.py and hooked into each model's
# json_schema_extra. Pydantic titles the model (its class name) and every field,
# restating the field name (`channel` -> "Channel"); on a 174-tool connector that
# was an eighth of tools/list. Dropping them at the source keeps the bindings a
# pass-through and leaves hand-written connectors' schemas as they are.
_DROP_TITLES_SOURCE = (
    "def _drop_titles(schema: dict[str, Any]) -> None:",
    '    """Remove the model and field titles Pydantic generates; names already say it."""',
    '    schema.pop("title", None)',
    '    for prop in (schema.get("properties") or {}).values():',
    "        if isinstance(prop, dict):",
    '            prop.pop("title", None)',
)


def generate_schema_module(connector_id: str, result: DeriveResult) -> str:
    """Hand-roll input envelopes; use Any/dict for complex body/output when needed."""
    _validate_connector_id(connector_id)
    lines: list[str] = [
        "# Generated by nw-connector-builder — do not hand-edit.",
        "# SPDX-FileCopyrightText: 2026 AOT Technologies",
        "# SPDX-License-Identifier: Apache-2.0",
        "from __future__ import annotations",
        "",
        "from typing import Any, Literal",
        "",
        "from pydantic import BaseModel, ConfigDict, Field",
        "",
        "from node_wire_runtime import RestResponseOutput",
        "",
        "",
        *_DROP_TITLES_SOURCE,
        "",
        "",
    ]

    unbounded: list[str] = []
    # Shared body/output placeholders as dict wrappers when schemas exist
    for action in result.actions:
        in_name = _pascal(action.name) + "Input"
        out_name = _pascal(action.name) + "Output"
        lines.append(f"class {in_name}(BaseModel):")
        # The manifest publishes this docstring as the tool description. Spec text,
        # so emitted through repr() — any string literal is a valid docstring.
        doc = _operation_description(action.operation)
        if doc:
            lines.append(f"    {doc!r}")
        lines.append(
            '    model_config = ConfigDict(populate_by_name=True, extra="forbid", '
            "json_schema_extra=_drop_titles)"
        )
        lines.append(f"    action: Literal[{action.name!r}] = {action.name!r}")
        wire_counts: dict[str, int] = {}
        for p in action.params:
            wire_counts[p.wire_name] = wire_counts.get(p.wire_name, 0) + 1
        field_names = {p.field_name for p in action.params}
        for p in action.params:
            typ = _py_type(_type_hint(p), p.required, p.default)
            alias = ""
            if _alias_needed(p, wire_counts, field_names):
                alias = f", alias={p.wire_name!r}"
            default = "..."
            if not p.required:
                default = repr(p.default) if p.default is not None else "None"
            desc = _short_description(p.description)
            description = f", description={desc!r}" if desc else ""
            constraints = "" if _string_enum(p) else _constraint_kwargs(p)
            if not _string_enum(p) and _unbounded(p):
                unbounded.append(f"{action.name}.{p.field_name}")
            lines.append(
                f"    {p.field_name}: {typ} = Field("
                f"{default}{alias}{description}{constraints}, "
                f"json_schema_extra={_field_extra(p)})"
            )
        has_whole_body = action.body_schema is not None and not action.body_flattened
        if has_whole_body:
            # Bodies that are not objects with declared properties (arrays, free-form
            # maps, binary) stay one argument; object bodies arrive above as
            # body_property params.
            body_extra: dict[str, Any] = {
                "nw_in": "body",
                "nw_wire_name": "body",
                "nw_style": None,
                "nw_explode": None,
                "nw_media_type": action.body_media_type or "application/json",
            }
            if binary_format(action.body_schema):
                body_extra["nw_format"] = binary_format(action.body_schema)
            body_type = _whole_body_type(action.body_schema, action.body_media_type)
            if action.body_required:
                lines.append(
                    f"    body: {body_type} = Field(..., json_schema_extra={body_extra!r})"
                )
            else:
                lines.append(
                    f"    body: {body_type} | None = Field(None, json_schema_extra={body_extra!r})"
                )
        lines.append("")
        lines.append("")

        if action.use_rest_response_output:
            lines.append(f"{out_name} = RestResponseOutput")
        else:
            # Object-shaped success schema only (see _success_response_schema).
            lines.append(f"class {out_name}(BaseModel):")
            lines.append(
                '    model_config = ConfigDict(extra="allow", json_schema_extra=_drop_titles)'
            )
            lines.append("    # OpenAPI object success schema — permissive allow for nested props")
        lines.append("")
        lines.append("")

    if unbounded:
        result.notes.append(
            "maxItems / maxLength of 100,000 or more treated as no limit "
            f"({len(unbounded)} field(s): {', '.join(unbounded[:5])}{' ...' if len(unbounded) > 5 else ''})"
        )
    return "\n".join(lines)


_DESCRIPTION_LIMIT = 90
_OPERATION_DESCRIPTION_LIMIT = 300


def _flatten_links(text: str) -> str:
    """Markdown links reduced to their text; the anchors are unreachable from a tool call."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)


def _operation_description(operation: dict[str, Any]) -> str | None:
    """Tool description for an operation: its summary, else its description.

    First paragraph only, capped. Specs follow the summary with reference prose
    (argument tables, error lists) that repeats the input schema and is paid for
    in every tool listing. Measured on Slack's 174 operations the first paragraph
    is at most 184 characters, so the cap only bites on unusually wordy specs.
    """
    for key in ("summary", "description"):
        text = operation.get(key)
        if not isinstance(text, str) or not text.strip():
            continue
        paragraph = re.split(r"\n\s*\n", text.strip(), maxsplit=1)[0]
        flat = " ".join(_flatten_links(paragraph).split())
        if len(flat) > _OPERATION_DESCRIPTION_LIMIT:
            flat = flat[:_OPERATION_DESCRIPTION_LIMIT].rstrip() + "…"
        return flat
    return None


def _short_description(text: Any) -> str | None:
    """First sentence of a property description, markdown links flattened.

    Spec descriptions run long and are written for humans browsing docs — Slack's
    average well over 200 characters, much of it link syntax pointing at anchors
    the caller cannot follow. The first sentence is what distinguishes one field
    from another; the rest is paid for in every tool listing.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    flat = " ".join(_flatten_links(text).split())
    sentence = flat.split(". ")[0].rstrip(".")
    if len(sentence) > _DESCRIPTION_LIMIT:
        sentence = sentence[:_DESCRIPTION_LIMIT].rstrip() + "…"
    return sentence or None


def _pascal(snake: str) -> str:
    return "".join(p.capitalize() for p in snake.split("_") if p)


def generate_logic_module(connector_id: str, result: DeriveResult) -> str:
    _validate_connector_id(connector_id)
    class_name = _pascal(connector_id) + "Connector"
    imports_in = []
    imports_out = []
    for a in result.actions:
        imports_in.append(_pascal(a.name) + "Input")
        imports_out.append(_pascal(a.name) + "Output")

    enveloped = any(a.envelope_ok_field for a in result.actions)
    runtime_imports = "RestAuthError, RestConnector, RestRateLimited, RestResponseOutput, RestUnavailable, nw_action"
    if enveloped:
        runtime_imports = (
            "RestAuthError, RestConnector, RestEnvelopeError, RestRateLimited, "
            "RestResponseOutput, RestUnavailable, nw_action"
        )

    lines = [
        "# Generated by nw-connector-builder — do not hand-edit.",
        "# SPDX-FileCopyrightText: 2026 AOT Technologies",
        "# SPDX-License-Identifier: Apache-2.0",
        "from __future__ import annotations",
        "",
        "from typing import ClassVar, Dict, Tuple, Type",
        "",
        "import httpx",
        "from pydantic import BaseModel",
        "",
        f"from node_wire_runtime import {runtime_imports}",
        "from node_wire_runtime.models import ErrorCategory",
        "from node_wire_runtime.tenant_persistence import declare_secret_shape",
        "",
        "from .schema import (",
    ]
    for name in sorted(set(imports_in + imports_out)):
        lines.append(f"    {name},")
    lines += [
        ")",
        "",
        "",
        f"class {class_name}(RestConnector):",
        f'    """Generated OpenAPI connector ``{connector_id}``."""',
        "",
        f"    connector_id = {connector_id!r}",
        f"    default_base_url = {result.default_base_url!r}",
        "    output_model: ClassVar[Type[BaseModel]] = RestResponseOutput",
        "    _nw_abstract_base = False",
        "",
        "    # RestConnector.execute_rest raises these; without a mapping every one",
        "    # of them would default to FATAL and never retry (see execute_rest in",
        "    # node_wire_runtime/rest.py). A 401 is an auth error, a 429 is retryable, and a",
        "    # 502/503/504 is retryable on reads and deletes only; other statuses stay BUSINESS.",
        "    # SsrfBlockedError is intentionally left unmapped for now.",
        "    error_map: ClassVar[Dict[Type[BaseException], Tuple[ErrorCategory, str]]] = {",
        '        httpx.TimeoutException: (ErrorCategory.RETRYABLE, "HTTP_TIMEOUT"),',
        '        httpx.ConnectError: (ErrorCategory.RETRYABLE, "HTTP_CONNECT_ERROR"),',
        '        httpx.ReadTimeout: (ErrorCategory.RETRYABLE, "HTTP_READ_TIMEOUT"),',
        '        httpx.RequestError: (ErrorCategory.FATAL, "HTTP_REQUEST_ERROR"),',
        '        httpx.HTTPStatusError: (ErrorCategory.BUSINESS, "HTTP_STATUS_ERROR"),',
        '        RestAuthError: (ErrorCategory.AUTH, "HTTP_AUTH_ERROR"),',
        '        RestRateLimited: (ErrorCategory.RETRYABLE, "HTTP_RATE_LIMITED"),',
        '        RestUnavailable: (ErrorCategory.RETRYABLE, "HTTP_UNAVAILABLE"),',
    ]
    if enveloped:
        lines.append('        RestEnvelopeError: (ErrorCategory.BUSINESS, "API_ENVELOPE_ERROR"),')
    lines += [
        "    }",
        "",
    ]

    for a in result.actions:
        in_name = _pascal(a.name) + "Input"
        out_name = _pascal(a.name) + "Output"
        auth_kw = "" if a.auth else ", auth=False"
        decorator_kw = "" if a.auth else ", requires_auth=False"
        if a.deprecated:
            decorator_kw += ", deprecated=True"
        # Exposure profiles select on these; they never change how the action runs.
        decorator_kw += f", http_method={a.method!r}, http_path={a.path!r}"
        tags = tuple(t for t in a.operation.get("tags") or () if isinstance(t, str))
        if tags:
            decorator_kw += f", tags={tags!r}"
        # auth_scheme_name is an OpenAPI securitySchemes key — always emit via !r.
        scheme_kw = f", auth_scheme={a.auth_scheme_name!r}" if a.auth_scheme_name else ""
        # The spec declares this response's success flag; a 2xx body reporting
        # failure must not read as a successful call.
        envelope_kw = f", envelope_ok_field={a.envelope_ok_field!r}" if a.envelope_ok_field else ""
        server_kw = f", server_url={a.server_url!r}" if a.server_url else ""
        lines += [
            f'    @nw_action("{a.name}"{decorator_kw})',
            f"    async def {a.name}(self, params: {in_name}, *, trace_id: str) -> {out_name}:",
            "        return await self.execute_rest(",
            f'            method="{a.method}",',
            f"            path_template={a.path!r},",
            "            params=params,",
            f"            output_model={out_name},",
            f"            trace_id=trace_id{auth_kw}{scheme_kw}{envelope_kw}{server_kw},",
            "        )",
            "",
        ]

    lines += _secret_shape_lines(connector_id, result)
    return "\n".join(lines)


def _builtin_secret_formats() -> dict[str, dict[str, str]]:
    """The runtime's own per-connector secret formats, or none when the runtime is not installed."""
    try:
        from node_wire_runtime.tenant_persistence import SECRET_FORMAT_BY_CONNECTOR
    except ImportError:  # pragma: no cover
        return {}
    return {cid: dict(fmts) for cid, fmts in SECRET_FORMAT_BY_CONNECTOR.items()}


def _secret_shape_lines(connector_id: str, result: DeriveResult) -> list[str]:
    """Emit the ``declare_secret_shape`` call a generated connector needs at import time.

    The tenant secret store keeps a registry of which logical secrets each connector
    owns (``tenant_persistence.REQUIRED_SECRETS_BY_CONNECTOR`` and friends). Connectors
    that predate it are hard-coded there; anything generated has to declare itself or
    the config store refuses its credentials under ``NW_SECRET_SHAPE_POLICY=enforce``.

    The connector-level scheme's secrets are ``required`` — without them the connector
    cannot authenticate at all. Per-action scheme secrets are format-checked but not
    required, so a host can store the default credential without provisioning every
    optional scheme up front.
    """
    required = [k for k in result.auth_plan.secret_keys if k]
    # A connector the runtime already knows keeps its stricter formats (for example Stripe's
    # key-plus-colon check); anything else is an opaque value.
    builtin = _builtin_secret_formats().get(connector_id, {})
    formats = {key: builtin.get(key, "opaque_secret") for key in required}
    for plan in result.extra_auth_plans.values():
        for key in plan.secret_keys:
            if key:
                formats.setdefault(key, builtin.get(key, "opaque_secret"))

    lines = [
        "",
        "# Tenant-secret contract for the config store. Generated connectors are not in",
        "# the runtime's hard-coded registry, so they declare their own shape at import",
        "# time; without this the store rejects their credentials under",
        "# NW_SECRET_SHAPE_POLICY=enforce and stores them unvalidated under 'warn'.",
    ]
    if not formats:
        lines += [
            "# No auth scheme was derived — declared explicitly as 'no tenant secrets'.",
            f"declare_secret_shape({connector_id!r})",
        ]
        return lines

    lines.append("declare_secret_shape(")
    lines.append(f"    {connector_id!r},")
    if required:
        lines.append("    required=[")
        lines.extend(f"        {key!r}," for key in required)
        lines.append("    ],")
    lines.append("    formats={")
    # Bandit's B105 pattern-matches the secret-looking key beside a string literal;
    # the value is a format-classifier label, not a credential. The runtime's own
    # table carries the same marker (tenant_persistence.SECRET_FORMAT_BY_CONNECTOR).
    lines.extend(f"        {key!r}: {fmt!r},  # nosec B105" for key, fmt in formats.items())
    lines.append("    },")
    lines.append(")")
    return lines


def generate_init_module(connector_id: str) -> str:
    _validate_connector_id(connector_id)
    return textwrap.dedent(
        f'''\
        # Generated by nw-connector-builder — do not hand-edit.
        # SPDX-FileCopyrightText: 2026 AOT Technologies
        # SPDX-License-Identifier: Apache-2.0
        """node_wire_{connector_id} connector package."""
        '''
    )


# Oldest node-wire-runtime that has every API generated code calls:
# body_property fields in split_params_by_location, envelope_ok_field /
# RestEnvelopeError, declare_secret_shape. Raise it whenever codegen starts
# emitting a newer runtime API, or a generated wheel installs against a runtime
# that fails at import or at call time.
# 1.1.0: connectors.yaml `headers:`, cookie / querystring parameters, every OpenAPI style,
# `nw_allow_reserved` / `nw_format` / `nw_part_content_type`, AND-combined auth schemes. An
# older runtime would silently drop or mis-encode them.
_MIN_RUNTIME_VERSION = "1.1.0"


def generate_package_pyproject(connector_id: str) -> str:
    _validate_connector_id(connector_id)
    dist = connector_id.replace("_", "-")
    min_runtime = _MIN_RUNTIME_VERSION
    return textwrap.dedent(
        f"""\
        # Generated by nw-connector-builder — do not hand-edit.
        # SPDX-FileCopyrightText: 2026 AOT Technologies
        # SPDX-License-Identifier: Apache-2.0

        [project]
        name = "node-wire-{dist}"
        version = "1.0.0"
        description = "Node Wire connector — {connector_id} (OpenAPI-generated)"
        requires-python = ">=3.11"
        license = "Apache-2.0"
        authors = [{{ name = "AOT Technologies", email = "opensource@aot-technologies.com" }}]

        dependencies = [
            "node-wire-runtime>={min_runtime}",
            "httpx[http2]>=0.27.0,<0.28.0",
        ]

        [project.optional-dependencies]
        test = [
            "pytest>=8.0.0",
            "polyfactory>=2.16.0",
        ]

        [project.entry-points."node_wire.connectors"]
        {connector_id} = "node_wire_{connector_id}.logic"

        [build-system]
        requires = ["setuptools>=69.0.0", "wheel"]
        build-backend = "setuptools.build_meta"

        [tool.setuptools.packages.find]
        where = ["../../../src"]
        include = ["node_wire_{connector_id}*"]

        [tool.pytest.ini_options]
        testpaths = ["tests"]
        """
    )


def generate_model_tests(connector_id: str, result: DeriveResult) -> str:
    _validate_connector_id(connector_id)
    lines = [
        "# Generated by nw-connector-builder — do not hand-edit.",
        "# SPDX-FileCopyrightText: 2026 AOT Technologies",
        "# SPDX-License-Identifier: Apache-2.0",
        "from __future__ import annotations",
        "",
        "from polyfactory.factories.pydantic_factory import ModelFactory",
        "",
        f"from node_wire_{connector_id} import schema as sch",
        "",
    ]
    for a in result.actions:
        in_name = _pascal(a.name) + "Input"
        lines += [
            f"def test_{a.name}_input_roundtrip() -> None:",
            "    class _F(ModelFactory):",
            f"        __model__ = sch.{in_name}",
            "    inst = _F.build()",
            "    data = inst.model_dump(by_alias=True)",
            f"    again = sch.{in_name}.model_validate(data)",
            f"    assert again.action == {a.name!r}",
            "",
        ]
        example = a.examples.get("request")
        if example is not None:
            # YAML specs load dates as datetime objects, whose repr() is not a literal.
            example = json.loads(json.dumps(example, default=str))
        if (
            example is not None
            and not a.body_flattened
            and _whole_body_type(a.body_schema, a.body_media_type) == "str"
            and not isinstance(example, str)
        ):
            example = None  # a text/binary body takes a string; the example is not one
        if example is not None and a.body_schema is not None:
            # Build a payload that satisfies every required field so the
            # example→model gate does not abort on otherwise-valid specs. Values
            # are emitted with repr(): they become Python source, where JSON's
            # true/false/null would be NameErrors.
            payload_bits = [f"'action': {a.name!r}"]
            if not a.body_flattened:
                payload_bits.append("'body': example")
            for p in a.params:
                if not p.required:
                    continue
                payload_bits.append(f"{p.field_name!r}: {_example_placeholder(p)!r}")
            payload_expr = "{" + ", ".join(payload_bits) + "}"
            lines += [
                f"def test_{a.name}_example_parses() -> None:",
                f"    example = {example!r}",
                f"    payload = {payload_expr}",
            ]
            if a.body_flattened:
                # Example keys are wire names; map them onto the flat fields.
                # Keys the schema does not declare are skipped, since the model
                # forbids extras and the example is documentation, not contract.
                field_by_wire = {
                    p.wire_name: p.field_name for p in a.params if p.location == "body_property"
                }
                lines += [
                    f"    field_by_wire = {field_by_wire!r}",
                    "    if isinstance(example, dict):",
                    "        payload.update(",
                    "            {field_by_wire[k]: v for k, v in example.items() if k in field_by_wire}",
                    "        )",
                ]
            lines += [f"    sch.{in_name}.model_validate(payload)", ""]
    return "\n".join(lines)


def generate_package_readme(connector_id: str, result: DeriveResult) -> str:
    """Package README: what this connector is, and the credential contract it expects.

    The hand-written connectors each ship one. For generated packages the auth
    section matters most — the host has to know which secret to set and that
    nothing refreshes it, and that has until now only been visible in
    ``report.json`` and a ``sample.env`` comment.
    """
    _validate_connector_id(connector_id)
    plan = result.auth_plan
    lines = [
        "# SPDX-FileCopyrightText: 2026 AOT Technologies",
        "#",
        "# SPDX-License-Identifier: Apache-2.0",
        "",
        f"# {connector_id} connector (generated)",
        "",
        "> **Generated by** `nw-connector-builder` from an OpenAPI document — do not hand-edit.",
        f"> **Connector ID:** `{connector_id}`",
        f"> **Base URL:** `{result.default_base_url}`",
        f"> **Source:** `src/node_wire_{connector_id}/`",
        "",
        "## Actions",
        "",
        "| Action | Method | Path |",
        "| --- | --- | --- |",
    ]
    for a in result.actions:
        lines.append(f"| `{a.name}` | {a.method} | `{a.path}` |")
    lines += ["", "## Authentication", ""]

    if plan.tier == "host_supplied":
        lines += [
            f"**Host-supplied credential.** Node Wire presents `{plan.secret_key}` as an",
            "`Authorization: Bearer` header and never obtains, refreshes, or detects the",
            f"expiry of it — scheme `{plan.scheme_name}` in the source spec is an OAuth2 /",
            "OpenID Connect scheme, and the host application owns acquiring and rotating",
            "the token entirely out-of-band. A stale token surfaces as a plain `401`.",
        ]
    elif plan.provider in ("none", ""):
        lines.append("This connector's operations are anonymous — no credential is configured.")
    else:
        lines += [
            f"Provider `{plan.provider}`, resolved from `{plan.secret_key}` via the",
            "configured `SecretProvider`.",
        ]

    if plan.notes:
        lines += ["", "Build notes:", ""]
        lines.extend(f"- {note}" for note in plan.notes)

    if result.extra_auth_plans:
        lines += [
            "",
            "Some operations use a non-default scheme, emitted under `auth_schemes:` in",
            "`config/connectors.yaml`:",
            "",
        ]
        for name, extra in result.extra_auth_plans.items():
            lines.append(f"- `{name}` → `{extra.secret_key}` ({extra.provider})")

    if result.static_headers:
        lines += [
            "",
            "### Fixed headers",
            "",
            "Sent on every request, from `headers:` in `config/connectors.yaml` (set with",
            "`--header` at build time). `${VAR}` is read from the environment when the config",
            "loads; a call fails with a clear error if VAR is not set.",
            "",
        ]
        lines.extend(f"- `{name}: {value}`" for name, value in result.static_headers.items())

    lines += [
        "",
        "### Storing credentials per tenant",
        "",
        "`logic.py` calls `declare_secret_shape()` at import time, so this connector's",
        "secrets can be written through the config store per tenant/config even under",
        "`NW_SECRET_SHAPE_POLICY=enforce`. Without that declaration the store refuses",
        "credentials for connectors it does not recognise.",
        "",
        "## Provenance",
        "",
        f"See `packages/connectors/{connector_id}/report.json` for the source spec, the",
        "operations that were generated, and anything soft-dropped during the build.",
        "",
    ]
    return "\n".join(lines)


class CodegenFormatError(RuntimeError):
    """ruff could not format generated source — a codegen bug, not a style issue."""


def ruff_config_for(node_wire_root: Path) -> Path | None:
    """The target root's ``pyproject.toml`` when it configures ruff, else None.

    Staging lives in a temp directory, outside the root, so ruff's own config
    discovery would not find the repo's settings (line length and friends).
    """
    candidate = node_wire_root / "pyproject.toml"
    if not candidate.is_file():
        return None
    try:
        data = tomllib.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return candidate if "ruff" in (data.get("tool") or {}) else None


def format_generated_sources(paths: list[Path], *, config: Path | None) -> None:
    """Run ``ruff format`` over generated files/directories; raise on failure.

    Runs ruff from this interpreter (a declared dependency of the builder) with
    a fixed argument list and no shell.
    """
    cmd = [sys.executable, "-m", "ruff", "format", "--no-cache"]
    if config is not None:
        cmd += ["--config", str(config)]
    cmd += [str(p) for p in paths]
    # Fixed argv, no shell; the paths are the generator's own staging output.
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # nosec B603
    if proc.returncode != 0:
        raise CodegenFormatError(
            "ruff format failed on generated source (codegen bug): "
            + (proc.stderr or proc.stdout).strip()[-2000:]
        )


def write_staging(
    staging: Path,
    connector_id: str,
    result: DeriveResult,
    report: dict[str, Any],
    *,
    ruff_config: Path | None = None,
) -> None:
    _validate_connector_id(connector_id)
    src_pkg = staging / "src" / f"node_wire_{connector_id}"
    pkg = staging / "packages" / "connectors" / connector_id
    tests = pkg / "tests"
    fixtures = tests / "fixtures"
    src_pkg.mkdir(parents=True, exist_ok=True)
    tests.mkdir(parents=True, exist_ok=True)
    fixtures.mkdir(parents=True, exist_ok=True)

    (src_pkg / "__init__.py").write_text(generate_init_module(connector_id), encoding="utf-8")
    (src_pkg / "schema.py").write_text(
        generate_schema_module(connector_id, result), encoding="utf-8"
    )
    (src_pkg / "logic.py").write_text(generate_logic_module(connector_id, result), encoding="utf-8")
    (src_pkg / "README.md").write_text(
        generate_package_readme(connector_id, result), encoding="utf-8"
    )
    (pkg / "pyproject.toml").write_text(generate_package_pyproject(connector_id), encoding="utf-8")
    (tests / f"test_{connector_id}_models.py").write_text(
        generate_model_tests(connector_id, result), encoding="utf-8"
    )
    (tests / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    format_generated_sources([src_pkg, tests], config=ruff_config)
    logger.info("Wrote staging tree under %s", staging)


# REUSE-IgnoreEnd
