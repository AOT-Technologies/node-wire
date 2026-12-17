# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Spec repairs for defects the OpenAPI validator rejects (so the whole spec fails, or the
operation is soft-dropped).

Tier 1 is mechanical and meaning-neutral. Tier 2 needs a guess (a parameter renamed to match its
URL, ``paramType`` read as ``in``, ``type: list`` read as an array); each guess is reported with
``tier`` 2 and "(guess)" in its reason.

Only defects the validator really rejects belong here. Examples and defaults that don't match
their schema are not rejected (the generator already keeps such examples out of its tests, and
``drop_mismatched_defaults`` handles defaults), and a huge ``maxItems`` is handled in codegen.

Runs on the resolved document, once, only when the spec failed its first validation (a spec the
validator already accepts is never touched). Every change is returned as a :class:`Repair` so the
build report can say exactly what was altered. Rules never change a path, method, auth scheme
or server, and never remove a parameter the URL uses. The one parameter they drop is a path
parameter the URL never mentions (it can't be sent, and the validator rejects it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace", "query")
_TEMPLATE_VAR = re.compile(r"\{([^{}/]+)\}")
DEFAULT_RESPONSE = "Default response"


@dataclass
class Repair:
    rule: str
    where: str
    before: Any
    after: Any
    reason: str
    tier: int = 1


def _pointer(*parts: Any) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


# OpenAPI 3.0's Schema Object takes only these keywords (and ``x-`` extensions).
_SCHEMA_KEYWORDS = frozenset(
    "$ref title multipleOf maximum exclusiveMaximum minimum exclusiveMinimum maxLength minLength "
    "pattern maxItems minItems uniqueItems maxProperties minProperties required enum type not "
    "allOf oneOf anyOf items properties additionalProperties description format default nullable "
    "discriminator readOnly writeOnly example externalDocs deprecated xml".split()
)


def _unknown_schema_keywords(doc: dict[str, Any], out: list[Repair]) -> None:
    """Remove keywords no OpenAPI 3.0 schema allows (``notifications: "string"``); they mean nothing."""
    if not str(doc.get("openapi", "")).startswith("3.0"):
        return
    seen: set[int] = set()

    def schema(node: Any, where: str) -> None:
        if not isinstance(node, dict) or id(node) in seen:
            return
        seen.add(id(node))
        for key in [k for k in node if k not in _SCHEMA_KEYWORDS and not str(k).startswith("x-")]:
            out.append(
                Repair(
                    "unknown-schema-keyword",
                    f"{where}/{_pointer(key)[1:]}",
                    node.pop(key),
                    None,
                    f"{key!r} is not an OpenAPI 3.0 schema keyword",
                )
            )
        for key in ("items", "not", "additionalProperties"):
            schema(node.get(key), f"{where}/{key}")
        for key in ("allOf", "anyOf", "oneOf"):
            for i, sub in enumerate(node[key] if isinstance(node.get(key), list) else []):
                schema(sub, f"{where}/{key}/{i}")
        props = node["properties"] if isinstance(node.get("properties"), dict) else {}
        for name, sub in props.items():
            schema(sub, f"{where}/properties/{_pointer(name)[1:]}")

    def content(holder: Any, where: str) -> None:
        media_types = holder.get("content") if isinstance(holder, dict) else None
        for mime, media in (media_types if isinstance(media_types, dict) else {}).items():
            if isinstance(media, dict):
                schema(media.get("schema"), f"{where}/content/{_pointer(mime)[1:]}/schema")

    for name, sub in ((doc.get("components") or {}).get("schemas") or {}).items():
        schema(sub, f"/components/schemas/{_pointer(name)[1:]}")
    for path, item in (doc.get("paths") or {}).items():
        for params, where in _param_lists(path, item):
            for i, p in enumerate(params):
                schema(p.get("schema") if isinstance(p, dict) else None, f"{where}/{i}/schema")
        for where, op in _operations(path, item):
            content(op.get("requestBody"), f"{where}/requestBody")
            for code, response in (op.get("responses") or {}).items():
                content(response, f"{where}/responses/{_pointer(code)[1:]}")


def count_operations(doc: dict[str, Any]) -> int:
    """Operations (method + path) in the document: the baseline a build is compared against."""
    total = 0
    for item in (doc.get("paths") or {}).values():
        if isinstance(item, dict):
            total += sum(isinstance(item.get(m), dict) for m in _HTTP_METHODS)
            extra = item.get("additionalOperations")
            total += (
                sum(isinstance(v, dict) for v in extra.values()) if isinstance(extra, dict) else 0
            )
    return total


def repair_document(doc: dict[str, Any]) -> list[Repair]:
    """Apply every rule in place; return what changed, in a stable order.

    Tier 2 runs first: after it, a path variable and its parameter agree, so the Tier 1
    stray-parameter rule sees only parameters the URL really never mentions.
    """
    repairs: list[Repair] = []
    _parameter_shapes(doc, repairs)
    _path_variable_renames(doc, repairs)
    _info_external_docs(doc, repairs)
    _unknown_schema_keywords(doc, repairs)
    _response_descriptions(doc, repairs)
    _stray_path_parameters(doc, repairs)
    return repairs


# --- Tier 2: guessed fixes -----------------------------------------------------------------

_LOCATIONS = ("path", "query", "header")
_SCHEMA_TYPES = ("array", "boolean", "integer", "number", "object", "string")


def _param_lists(path: str, item: Any) -> list[tuple[list[Any], str]]:
    """Every parameter list of one path item (path level, then each operation) with its pointer."""
    if not isinstance(item, dict):
        return []
    base = f"/paths/{_pointer(path)[1:]}"
    found = [(item.get("parameters"), f"{base}/parameters")] + [
        (op.get("parameters"), f"{where}/parameters") for where, op in _operations(path, item)
    ]
    return [(ps, w) for ps, w in found if isinstance(ps, list)]


def _guess(rule: str, where: str, before: Any, after: Any, reason: str) -> Repair:
    return Repair(rule, where, before, after, f"{reason} (guess)", tier=2)


def _parameter_shapes(doc: dict[str, Any], out: list[Repair]) -> None:
    """Swagger 1.2 leftovers: ``paramType`` for ``in``, ``title`` for ``name``, ``type: list``."""
    for path, item in (doc.get("paths") or {}).items():
        for params, where in _param_lists(path, item):
            for index, p in enumerate(params):
                if not isinstance(p, dict):
                    continue
                at = f"{where}/{index}"
                if "paramType" in p:
                    loc = p.pop("paramType")
                    if "in" not in p and loc in _LOCATIONS:
                        p["in"] = loc
                    out.append(
                        _guess(
                            "param-location",
                            at,
                            {"paramType": loc},
                            {"in": p.get("in")},
                            "paramType read as in",
                        )
                    )
                if "name" not in p and isinstance(p.get("title"), str):
                    p["name"] = p.pop("title")
                    out.append(
                        _guess(
                            "param-name",
                            at,
                            {"title": p["name"]},
                            {"name": p["name"]},
                            "title read as name",
                        )
                    )
                schema = p.get("schema")
                if not isinstance(schema, dict):
                    continue
                kind = schema.get("type")
                if kind in ("list", "set"):
                    # Permissive items: guessing the element type could reject valid values.
                    schema["type"] = "array"
                    schema.setdefault("items", {})
                    out.append(
                        _guess(
                            "type-alias",
                            at,
                            {"type": kind},
                            {"type": "array"},
                            f"type {kind!r} read as an array",
                        )
                    )
                elif isinstance(kind, str) and kind not in _SCHEMA_TYPES:
                    del schema["type"]
                    out.append(
                        _guess(
                            "param-type", at, {"type": kind}, None, f"unknown type {kind!r} removed"
                        )
                    )


def _path_variable_renames(doc: dict[str, Any], out: list[Repair]) -> None:
    """``/c/{companyNumber}`` with a parameter ``company_number``: rename the parameter, never the URL."""

    def squash(name: str) -> str:
        return re.sub(r"[_-]", "", name).lower()

    for path, item in (doc.get("paths") or {}).items():
        lists = _param_lists(path, item)
        declared = {
            p["name"]
            for ps, _w in lists
            for p in ps
            if isinstance(p, dict) and p.get("in") == "path" and isinstance(p.get("name"), str)
        }
        template = set(_TEMPLATE_VAR.findall(path))
        for var in sorted(template - declared):
            same = [n for n in declared - template if squash(n) == squash(var)]
            if len(same) != 1 or [v for v in template - declared if squash(v) == squash(var)] != [
                var
            ]:
                continue
            for params, where in lists:
                for index, p in enumerate(params):
                    if isinstance(p, dict) and p.get("in") == "path" and p.get("name") == same[0]:
                        p["name"] = var
                        out.append(
                            _guess(
                                "path-variable-rename",
                                f"{where}/{index}/name",
                                same[0],
                                var,
                                f"parameter {same[0]!r} renamed to the URL's {{{var}}}",
                            )
                        )


# --- rule 1: info.externalDocs -------------------------------------------------------------


def _info_external_docs(doc: dict[str, Any], out: list[Repair]) -> None:
    info = doc.get("info")
    if not isinstance(info, dict) or "externalDocs" not in info:
        return
    value = info.pop("externalDocs")
    if isinstance(value, dict) and "externalDocs" not in doc:
        doc["externalDocs"] = value
        after: Any = "/externalDocs"
    else:
        after = None
    out.append(
        Repair(
            "info-external-docs",
            "/info/externalDocs",
            value,
            after,
            "externalDocs is not allowed inside info; "
            + ("moved to the top level" if after else "removed"),
        )
    )


# --- rule 2: response without a description ------------------------------------------------


def _response_descriptions(doc: dict[str, Any], out: list[Repair]) -> None:
    def fix(response: Any, where: str) -> None:
        if isinstance(response, dict) and not isinstance(response.get("description"), str):
            response["description"] = DEFAULT_RESPONSE
            out.append(
                Repair(
                    "response-description",
                    where,
                    None,
                    DEFAULT_RESPONSE,
                    "a response needs a description",
                )
            )

    for path, item in (doc.get("paths") or {}).items():
        for where, op in _operations(path, item):
            responses = op.get("responses")
            if isinstance(responses, dict):
                for code, response in responses.items():
                    fix(response, f"{where}/responses/{_pointer(code)[1:]}")
    comp = (doc.get("components") or {}).get("responses")
    if isinstance(comp, dict):
        for name, response in comp.items():
            fix(response, f"/components/responses/{_pointer(name)[1:]}")


def _operations(path: str, item: Any) -> list[tuple[str, dict[str, Any]]]:
    """``(pointer, operation)`` for each operation of one path item."""
    if not isinstance(item, dict):
        return []
    base = f"/paths/{_pointer(path)[1:]}"
    return [(f"{base}/{m}", item[m]) for m in _HTTP_METHODS if isinstance(item.get(m), dict)]


# --- rule 3: path parameter that is not in the URL -----------------------------------------


def _stray_path_parameters(doc: dict[str, Any], out: list[Repair]) -> None:
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        template = set(_TEMPLATE_VAR.findall(path))
        lists = _param_lists(path, item)
        declared = {
            p.get("name")
            for ps, _w in lists
            for p in ps
            if isinstance(p, dict) and p.get("in") == "path"
        }
        # A template variable with no parameter (or a stray one beside it) is a rename: a guess,
        # so Tier 2. Only a parameter the URL never mentions, with nothing left unmatched, goes.
        if template - declared:
            continue
        for params, where in lists:
            for index in range(len(params) - 1, -1, -1):
                p = params[index]
                if isinstance(p, dict) and p.get("in") == "path" and p.get("name") not in template:
                    del params[index]
                    out.append(
                        Repair(
                            "stray-path-parameter",
                            f"{where}/{index}",
                            {"name": p.get("name"), "in": "path"},
                            None,
                            f"path parameter {p.get('name')!r} is not in the URL {path!r}",
                        )
                    )
