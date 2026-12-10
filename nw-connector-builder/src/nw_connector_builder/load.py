# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""OpenAPI / Swagger load, 2.0 normalize, remote-$ref policy, prance validate."""

from __future__ import annotations

import gc
import json
import logging
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from nw_connector_builder.normalize_v2 import (
    normalize_swagger2_to_openapi3,
    sanitize_draft4_schemas,
)
from nw_connector_builder.refs import (
    collect_remote_refs,
    resolve_local_refs,
    rewrite_localhost_refs,
)
from nw_connector_builder.repair import Repair, count_operations, repair_document

logger = logging.getLogger(__name__)


class SpecLoadError(Exception):
    """Hard failure while loading or validating a spec."""

    def __init__(self, message: str, *, meta: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.meta = meta or {}


class _SpecLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):  # type: ignore[misc]
    """YAML loader that reads what a JSON parser would.

    PyYAML follows YAML 1.1, where ``yes`` / ``no`` / ``on`` / ``off`` are booleans and
    unquoted dates become ``datetime``. OpenAPI documents are JSON data, so those must stay
    strings: GitHub's spec has an emoji map keyed ``yes`` and ``no`` next to string keys.
    """


_SpecLoader.yaml_implicit_resolvers = {
    first: [
        (tag, regexp)
        for tag, regexp in resolvers
        if tag not in ("tag:yaml.org,2002:bool", "tag:yaml.org,2002:timestamp")
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_SpecLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


def _string_keys(node: Any) -> Any:
    """JSON object keys are strings; YAML lets ``200:`` through as an int."""
    if isinstance(node, dict):
        return {str(k): _string_keys(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_string_keys(v) for v in node]
    return node


def drop_extensions(node: Any, *, _name_map: bool = False) -> None:  # noqa: C901
    """Remove ``x-`` specification extensions in place, before ``$ref`` resolution.

    The generator reads none of them (its own ``x-nw-`` markers excepted), and resolving
    everything inside them is how a
    dangling ``$ref`` in an unused vendor extension used to fail the whole build.
    Keys of name maps (a property or header called ``x-request-id``) are names, not
    extensions, and example data is left alone.
    """
    from nw_connector_builder.normalize_v2 import _DATA_KEYS, _NAME_MAP_KEYS

    if isinstance(node, dict):
        for key in list(node):
            # `x-nw-` keys are this generator's own markers (set by the 2.0 converter).
            if not _name_map and str(key).startswith("x-") and not str(key).startswith("x-nw-"):
                del node[key]
                continue
            # An empty YAML field (`parameters:`) is null, which no OpenAPI field allows
            # outside data; the validator crashes on it. Data nulls (`default: null`) stay.
            if not _name_map and node[key] is None and key not in _DATA_KEYS:
                del node[key]
                continue
            if not _name_map and key in _DATA_KEYS:
                continue
            drop_extensions(node[key], _name_map=not _name_map and key in _NAME_MAP_KEYS)
    elif isinstance(node, list):
        for item in node:
            drop_extensions(item)


def _is_url(source: str) -> bool:
    parsed = urlparse(source)
    return parsed.scheme in {"http", "https"}


async def _fetch_url_bytes(url: str) -> bytes:
    # Imported here: httpx is about half of this CLI's import time and only URL specs need it.
    import httpx

    from node_wire_runtime.http_safety import assert_safe_destination

    await assert_safe_destination(url)
    async with httpx.AsyncClient(timeout=60.0, trust_env=False, follow_redirects=False) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.content


def _fetch_url_bytes_sync(url: str) -> bytes:
    import asyncio

    return asyncio.run(_fetch_url_bytes(url))


_GITHUB_BLOB = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$")

# A split spec (relative file $refs) fetched by URL: limits for the referenced files.
REF_FILES_MAX = 3000
REF_BYTES_MAX = 50 * 1024 * 1024


def raw_file_url(url: str) -> str:
    """The raw-file URL for a GitHub or GitLab "blob" link (which serves an HTML viewer)."""
    clean = url.strip().split("#", 1)[0]
    m = _GITHUB_BLOB.match(clean)
    if m:
        owner, repo, rest = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{rest.split('?', 1)[0]}"
    return _gitlab_raw(clean) or url.strip()


def _gitlab_raw(url: str) -> str | None:
    """``https://<gitlab host>/<project>/-/raw/<file>`` for a GitLab blob link, else None.

    Split by hand: the equivalent regex backtracks polynomially on crafted URLs.
    """
    if not url.startswith("https://"):
        return None
    host, _, path = url[len("https://") :].partition("/")
    project, sep, file = path.partition("/-/blob/")
    if not sep or "gitlab" not in host or not project or not file:
        return None
    return f"https://{host}/{project}/-/raw/{file}"


def _looks_like_html(text: str) -> bool:
    head = text.lstrip()[:500].lower()
    return head.startswith("<!doctype html") or head.startswith("<html") or "<html" in head


def relative_file_refs(doc: Any) -> set[str]:
    """Relative file ``$ref`` targets (``paths/a.yaml#/x`` → ``paths/a.yaml``); no URLs."""
    out: set[str] = set()
    stack = [doc]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref and not ref.startswith("#"):
                target = ref.split("#", 1)[0]
                if target and not urlparse(target).scheme and not target.startswith("//"):
                    out.add(target)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def mirror_split_spec(root_url: str, root_text: str, dest: Path) -> Path:
    """Download a URL spec and every file it refers to (transitively) into ``dest``.

    Referenced files must sit under the root document's folder; each download goes through
    the same destination check as the root (HTTPS/public hosts only). Returns the local root,
    whose relative ``$ref``s then resolve from disk.
    """
    import asyncio
    from urllib.parse import unquote, urljoin

    base = root_url.split("?", 1)[0].rsplit("/", 1)[0] + "/"
    root_dir = dest.resolve()
    root = dest / (Path(urlparse(root_url).path).name or "openapi.yaml")
    root.write_text(root_text, encoding="utf-8")

    def local_for(url: str, ref: str) -> Path:
        if not url.startswith(base):
            raise SpecLoadError(f"The spec refers to a file outside its folder: {ref}")
        local = (dest / unquote(url[len(base) :].split("?", 1)[0])).resolve()
        if root_dir not in local.parents:
            raise SpecLoadError(f"The spec refers to a file outside its folder: {ref}")
        return local

    async def run() -> None:
        import httpx

        from node_wire_runtime.http_safety import assert_safe_destination

        sem = asyncio.Semaphore(16)
        seen: set[str] = set()
        total = 0
        checked_hosts: set[str] = set()
        async with httpx.AsyncClient(
            timeout=60.0, trust_env=False, follow_redirects=False
        ) as client:

            async def fetch(url: str) -> tuple[str, str]:
                async with sem:
                    host = urlparse(url).netloc
                    if host not in checked_hosts:
                        await assert_safe_destination(url)
                        checked_hosts.add(host)
                    resp = await client.get(url)
                    resp.raise_for_status()
                    return url, resp.content.decode("utf-8", errors="replace")

            layer = [(root_url, root_text)]
            while layer:
                wanted: list[str] = []
                for url, text in layer:
                    for ref in relative_file_refs(parse_spec_text(text)):
                        target = urljoin(url, ref)
                        if target in seen:
                            continue
                        local_for(target, ref)
                        seen.add(target)
                        wanted.append(target)
                if len(seen) > REF_FILES_MAX:
                    raise SpecLoadError(f"The spec refers to more than {REF_FILES_MAX} files.")
                try:
                    fetched = await asyncio.gather(*(fetch(u) for u in wanted))
                except httpx.HTTPError as exc:
                    raise SpecLoadError(
                        f"Couldn't download a file the spec refers to: {exc}"
                    ) from exc
                for url, text in fetched:
                    total += len(text.encode())
                    if total > REF_BYTES_MAX:
                        raise SpecLoadError("The spec and the files it refers to exceed 50 MB.")
                    local = local_for(url, url)
                    local.parent.mkdir(parents=True, exist_ok=True)
                    local.write_text(text, encoding="utf-8")
                layer = fetched
            logger.info("Fetched the files a split spec refers to", extra={"files": len(seen)})

    asyncio.run(run())
    return root


def load_raw_document(source: str) -> tuple[dict[str, Any], str, bool]:
    """Load bytes from path or URL → raw dict.

    Returns ``(doc, origin_label, from_url)``.
    """
    if _is_url(source):
        source = raw_file_url(source)
        logger.info("Fetching OpenAPI spec from URL", extra={"url": source})
        raw = _fetch_url_bytes_sync(source)
        origin = source
        from_url = True
    else:
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise SpecLoadError(f"Spec file not found: {path}")
        raw = path.read_bytes()
        origin = str(path)
        from_url = False

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SpecLoadError("Spec is not valid UTF-8") from exc

    if _looks_like_html(text):
        raise SpecLoadError(
            "That is a web page, not an OpenAPI spec. For a file on GitHub or GitLab, use its "
            "raw-file link (blob links are converted automatically)."
        )
    try:
        doc = parse_spec_text(text)
    except Exception as exc:  # noqa: BLE001
        raise SpecLoadError(f"Failed to parse YAML/JSON: {exc}") from exc

    if not isinstance(doc, dict):
        raise SpecLoadError("Spec root must be a mapping/object")
    return doc, origin, from_url


def parse_spec_text(text: str) -> Any:
    """Parse a JSON or YAML spec: ``json`` for JSON, :class:`_SpecLoader` for YAML.

    PyYAML's pure-Python loader is far slower than either, and specs run to megabytes.
    The garbage collector is paused while the (all long-lived) containers are built.
    """
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        if text.lstrip().startswith("{"):
            try:
                return json.loads(text)
            except ValueError:
                pass  # not strict JSON (comments, YAML flow style): let YAML decide
        return _string_keys(yaml.load(text, Loader=_SpecLoader))  # nosec B506 - safe loader
    finally:
        if gc_was_enabled:
            gc.enable()


def detect_version(doc: dict[str, Any]) -> str:
    if "swagger" in doc and str(doc.get("swagger", "")).startswith("2"):
        return "2.0"
    oa = doc.get("openapi")
    if isinstance(oa, str) and oa.startswith("3."):
        return oa
    raise SpecLoadError("Unrecognized OpenAPI version (expected swagger: '2.0' or openapi: '3.x')")


# ---- validation: everything openapi-spec-validator checks except a schema's ``default`` ------
#
# JSON Schema makes ``default`` an annotation ("RECOMMENDED" to match the schema, not required),
# but openapi-spec-validator rejects a mismatch, and one misplaced default in a shared schema
# drops every operation that uses it (Persona: ``default: []`` on string items, 50 of 222
# operations). The validator skips that one check; drop_mismatched_defaults() removes such
# defaults from the resolved spec instead, so generated code never gets a wrong default.

_LENIENT: dict[tuple[type, bool], type] = {}


def _validator_cls(spec: dict[str, Any], *, detailed: bool = False) -> type:
    """The spec's validator class without the ``default`` check.

    ``detailed``: check the spec against the OpenAPI schema with the pure-Python
    ``jsonschema`` engine, whose errors carry the nested sub-errors that say exactly what is
    wrong. The default engine (``jsonschema-rs`` when installed) is much faster but reports
    only the top-level failure, so it finds the invalid parts and this one explains them.
    """
    from openapi_spec_validator import schemas
    from openapi_spec_validator.shortcuts import get_validator_cls
    from openapi_spec_validator.validation import keywords

    base = get_validator_cls(spec)
    cls = _LENIENT.get((base, detailed))
    if cls is None:

        class _NoDefaultCheck(keywords.ValueValidator):
            def __call__(self, schema: Any, value: Any) -> Any:
                return iter(())

        attrs: dict[str, Any] = {
            "keyword_validators": {**base.keyword_validators, "default": _NoDefaultCheck}
        }
        if detailed:
            from openapi_spec_validator.schemas.backend import create_jsonschema_validator

            content = {
                "OpenAPIV2SpecValidator": schemas.schema_v2,
                "OpenAPIV30SpecValidator": schemas.schema_v30,
                "OpenAPIV31SpecValidator": schemas.schema_v31,
                "OpenAPIV32SpecValidator": schemas.schema_v32,
            }.get(base.__name__)
            if content is not None:
                attrs["schema_validator"] = create_jsonschema_validator(content)
        cls = type(f"NoDefaultCheck{base.__name__}", (base,), attrs)
        _LENIENT[(base, detailed)] = cls
    return cls


def _validate(spec: dict[str, Any], *, base_uri: str = "") -> None:
    from openapi_spec_validator import validate

    validate(spec, base_uri=base_uri, cls=_validator_cls(spec))


# Keywords whose value is a schema, a list of schemas, or a name -> schema map.
_SCHEMA_ONE = frozenset(
    {
        "items", "additionalProperties", "not", "contains", "propertyNames", "if", "then",
        "else", "additionalItems", "unevaluatedItems", "unevaluatedProperties", "contentSchema",
    }
)  # fmt: skip
_SCHEMA_LIST = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_SCHEMA_MAP = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
)


def drop_mismatched_defaults(doc: dict[str, Any]) -> list[str]:
    """Remove every schema ``default`` that doesn't validate against its own schema.

    Walks the resolved spec's schemas only (``schema`` values and ``components.schemas``),
    each shared object once; server variables and other non-schema ``default`` fields are left
    alone. Returns a short label per dropped default (``property`` name or ``schema``).
    """
    from openapi_schema_validator import OAS30Validator, OAS31Validator
    from openapi_schema_validator import oas30_format_checker, oas31_format_checker

    v30 = str(doc.get("openapi", "")).startswith("3.0")
    validator_cls = OAS30Validator if v30 else OAS31Validator
    checker = oas30_format_checker if v30 else oas31_format_checker
    seen: set[int] = set()  # schemas checked
    walked: set[int] = set()  # other objects walked (resolution shares them between uses)
    dropped: list[str] = []

    def schema(node: Any, label: str) -> None:
        if not isinstance(node, dict) or id(node) in seen:
            return
        seen.add(id(node))
        if "default" in node:
            try:
                ok = validator_cls(node, format_checker=checker).is_valid(node["default"])
            except Exception:  # noqa: BLE001 - a schema the checker can't compile: keep as is
                ok = True
            if not ok:
                del node["default"]
                dropped.append(label)
        for key, value in node.items():
            if key in _SCHEMA_ONE:
                schema(value, label)
            elif key in _SCHEMA_LIST and isinstance(value, list):
                for item in value:
                    schema(item, label)
            elif key in _SCHEMA_MAP and isinstance(value, dict):
                for name, item in value.items():
                    schema(item, str(name))

    def walk(node: Any, key: str = "") -> None:
        if isinstance(node, (dict, list)):
            if id(node) in walked:
                return
            walked.add(id(node))
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("example", "examples") or str(k).startswith("x-"):
                    continue
                if k == "schema":
                    schema(v, key or "schema")
                elif k == "schemas" and isinstance(v, dict):
                    for name, item in v.items():
                        schema(item, str(name))
                else:
                    walk(v, str(k))
        elif isinstance(node, list):
            for item in node:
                walk(item, key)

    walk(doc)
    return dropped


def resolve_and_validate(
    doc: dict[str, Any],
    *,
    from_url: bool,
    base_url: str | None = None,
    repair_log: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply remote-$ref policy then resolve + validate.

    ``repair_log``: when given, receives ``repairs`` (the spec defects repaired, as
    :class:`~nw_connector_builder.repair.Repair` objects) and ``input_operations`` (the
    operation count before any repair or removal).
    """
    drop_extensions(doc)
    remotes = collect_remote_refs(doc, from_url=from_url)
    if remotes:
        listed = "\n".join(f"  - {r}" for r in remotes)
        raise SpecLoadError(f"Remote $ref values are not allowed:\n{listed}")

    try:
        from prance.util.resolver import RefResolver
    except ImportError as exc:
        raise SpecLoadError(
            "prance[osv] / openapi-spec-validator required (pip install 'prance[osv]')"
        ) from exc

    if not base_url:
        raise SpecLoadError(
            "Internal error: RefResolver requires a base_url for fragment $ref resolution"
        )

    # Simplified: validate the document before $refs are inlined. Inlining turns a shared
    # schema graph into a tree for the validator; Stripe's (2.5k schemas) never finishes.
    try:
        # A local root's relative file $refs (a split spec) resolve against it; without the
        # base URI they are unresolvable and every split spec fell to the inlined path.
        _validate(doc, base_uri="" if from_url else Path(base_url).resolve().as_uri())
        pre_valid = True
    except Exception:  # noqa: BLE001 - fall back to per-part validation after resolving
        pre_valid = False

    cut_refs: set[str] = set()

    def _cut_recursive_ref(_limit: int, parsed_url: Any, _recursions: Any = ()) -> dict[str, Any]:
        # A $ref cycle (Graph's chatMessage.replies, team <-> channel) never finishes
        # inlining. Replace the edge that re-enters a schema with a permissive object.
        target = parsed_url.geturl()
        cut_refs.add(target.rsplit("/", 1)[-1])
        return {"type": "object", "additionalProperties": True, "x-recursive-ref": target}

    try:
        try:
            resolved = resolve_local_refs(doc)
        except ValueError:
            # A $ref cycle or a dangling ref: prance cuts the cycle, or reports the ref.
            resolved = None
        if resolved is None:
            resolver = RefResolver(doc, url=base_url, recursion_limit_handler=_cut_recursive_ref)
            resolver.resolve_references()
            resolved = resolver.specs
        if not isinstance(resolved, dict):
            raise SpecLoadError("ref resolver returned a non-object specification")
        if cut_refs:
            logger.warning(
                "Cut recursive $ref cycles at %d schema(s), now permissive objects: %s",
                len(cut_refs),
                ", ".join(sorted(cut_refs)),
            )
        log = repair_log if repair_log is not None else {}
        log["input_operations"] = count_operations(resolved)
        repairs: list[Repair] = log.setdefault("repairs", [])
        # After resolution so inlined $ref targets are covered too.
        repaired = sanitize_draft4_schemas(resolved)
        if repaired:
            summary = ", ".join(f"{k}={v}" for k, v in sorted(repaired.items()))
            logger.warning("Repaired draft-4 schema constructs invalid in OpenAPI 3.0: %s", summary)
            repairs.append(
                Repair("draft4-schema", "/", None, None, f"draft-4 constructs rewritten: {summary}")
            )
        dropped = drop_mismatched_defaults(resolved)
        if dropped:
            logger.warning(
                "Dropped %d schema default(s) that don't match their own schema: %s",
                len(dropped),
                ", ".join(dropped[:5]) + (" ..." if len(dropped) > 5 else ""),
            )
            repairs.append(
                Repair(
                    "default-mismatch",
                    "/",
                    dropped[:20],
                    None,
                    f"{len(dropped)} schema default(s) removed because they don't match their schema",
                )
            )
        if not pre_valid:
            # Simplified: only a spec the validator already rejected is repaired, so a valid
            # spec always builds exactly as written.
            tier1 = repair_document(resolved)
            if tier1:
                logger.warning("Repaired %d spec defect(s) so the validator accepts it", len(tier1))
            repairs.extend(tier1)
            _validate_dropping_invalid_parts(resolved)
    except SpecLoadError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SpecLoadError(f"OpenAPI validation/deref failed: {exc}") from exc

    return resolved


# Set on the resolved document for derive: operations and components that failed
# validation on their own and were removed, so the rest of the spec still builds.
INVALID_OPERATIONS_KEY = "x-nw-invalid-operations"
INVALID_COMPONENTS_KEY = "x-nw-invalid-components"
_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace", "query")


class _ValidatorCrash:
    """Stands in for a validation error when the validator raises on a part."""

    def __init__(self, message: str) -> None:
        self.message = message
        self.context: list[Any] = []
        self.absolute_path: list[Any] = []


def _leaf_reason(error: Any) -> str:
    """The most specific message under a validation error, kept short.

    ``oneOf`` failures repeat the whole offending object in their message; the deepest
    sub-error says what is actually wrong (``... has non-unique elements``).
    """
    leaves = [error]
    stack = list(getattr(error, "context", None) or [])
    while stack:
        sub = stack.pop()
        children = list(getattr(sub, "context", None) or [])
        if children:
            stack.extend(children)
        else:
            leaves.append(sub)
    best = max(leaves, key=lambda e: len(list(e.absolute_path)) - len(e.message) / 10_000)
    message = " ".join(str(best.message).split())
    return message if len(message) <= 160 else message[:157] + "..."


def _validate_dropping_invalid_parts(resolved: dict[str, Any]) -> None:
    """Validate ``resolved``; if it fails, drop just the operations and components that fail.

    Community specs are often valid except for one operation (Twitch's scraped spec lists a
    ``required`` entry twice in one response). Rejecting the whole document for that would
    leave nothing to build. Each operation and component is checked on its own (references
    are already inlined), the invalid ones are removed and recorded under
    :data:`INVALID_OPERATIONS_KEY` / :data:`INVALID_COMPONENTS_KEY`, and the rest is validated
    again; anything still invalid fails the build as before.
    """
    try:
        _validate(resolved)
    except Exception as exc:  # noqa: BLE001 - narrowed below, part by part
        logger.debug(
            "Spec failed whole-document validation; checking operations and components "
            "individually (%s: %s)",
            type(exc).__name__,
            exc,
        )
    else:
        return

    validator_cls = _validator_cls(resolved)
    base = {k: resolved[k] for k in ("openapi", "info") if k in resolved}

    detailed_cls = _validator_cls(resolved, detailed=True)

    def _errors(probe: dict[str, Any], cls: type = validator_cls) -> list[Any]:
        try:
            return list(cls({**base, **probe}).iter_errors())
        except Exception as exc:  # noqa: BLE001 - the validator itself failed on this part
            return [_ValidatorCrash(f"could not be validated ({type(exc).__name__}: {exc})")]

    def _reason(probe: dict[str, Any], errors: list[Any]) -> str:
        # Only for the (few) invalid parts: the Python engine's nested errors name the cause.
        return _leaf_reason((_errors(probe, detailed_cls) or errors)[0])

    invalid_ops: list[dict[str, Any]] = []
    for path, item in list((resolved.get("paths") or {}).items()):
        if not isinstance(item, dict):
            continue
        shared = {
            k: v for k, v in item.items() if k not in _HTTP_METHODS and k != "additionalOperations"
        }
        extra = item.get("additionalOperations")
        candidates = [(m, item, m) for m in _HTTP_METHODS] + (
            [(m, extra, m) for m in list(extra)] if isinstance(extra, dict) else []
        )
        for method, owner, key in candidates:
            op = owner.get(key)
            if not isinstance(op, dict):
                continue
            probe_item = (
                {**shared, method: op}
                if owner is item
                else {**shared, "additionalOperations": {key: op}}
            )
            probe = {"paths": {path: probe_item}}
            errors = _errors(probe)
            if errors:
                del owner[key]
                invalid_ops.append(
                    {
                        "method": method,
                        "path": path,
                        "operationId": op.get("operationId"),
                        "reason": _reason(probe, errors),
                    }
                )

    invalid_components: list[str] = []
    for kind, entries in list((resolved.get("components") or {}).items()):
        if not isinstance(entries, dict):
            continue
        for name, obj in list(entries.items()):
            if _errors({"paths": {}, "components": {kind: {name: obj}}}):
                del entries[name]
                invalid_components.append(f"{kind}/{name}")

    if invalid_ops:
        resolved[INVALID_OPERATIONS_KEY] = invalid_ops
    if invalid_components:
        resolved[INVALID_COMPONENTS_KEY] = invalid_components
    _validate(resolved)


def load_openapi_document(
    source: str,
    *,
    base_url_override: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Full §3 pipeline.

    Returns ``(resolved_3x_doc, meta)`` where meta has version, origin, content_hash, etc.
    """
    import hashlib

    doc, origin, from_url = load_raw_document(source)
    version = detect_version(doc)
    content_hash = hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()

    repair_log: dict[str, Any] = {}
    # Before normalizing: a Swagger 2.0 ``#/definitions/…`` target only exists in the raw document.
    local_refs = rewrite_localhost_refs(doc)
    if local_refs:
        repair_log["repairs"] = [
            Repair(
                "localhost-ref",
                "/",
                local_refs[:20],
                None,
                f"{len(local_refs)} $ref(s) to a localhost URL now point into this document (guess)",
                tier=2,
            )
        ]

    if version == "2.0":
        logger.info("Normalizing Swagger 2.0 → OpenAPI 3.0")
        doc = normalize_swagger2_to_openapi3(doc, source_url=origin if from_url else None)

    # RefResolver needs a base URL even for same-document ``#/…`` fragments.
    # URL-fetched specs: use the origin http(s) URL (remote absolute/relative
    # refs are already rejected by the pre-scan). Local specs: filesystem path.
    base_url = origin if from_url else str(Path(origin).resolve())
    meta = {
        "origin": origin,
        "from_url": from_url,
        "spec_version": version,
        "content_hash": content_hash,
        "base_url_override": base_url_override,
    }
    try:
        if from_url and relative_file_refs(doc):
            # A split spec by URL: fetch the files it refers to, then resolve them from disk
            # (absolute remote $refs stay refused).
            import tempfile

            with tempfile.TemporaryDirectory(prefix="nw-spec-") as tmp:
                local_root = mirror_split_spec(origin, json.dumps(doc), Path(tmp))
                resolved = resolve_and_validate(
                    doc,
                    from_url=False,
                    base_url=str(local_root.resolve()),
                    repair_log=repair_log,
                )
        else:
            resolved = resolve_and_validate(
                doc, from_url=from_url, base_url=base_url, repair_log=repair_log
            )
    except SpecLoadError as exc:
        meta.update(_repair_meta(repair_log))
        raise SpecLoadError(str(exc), meta=meta) from exc
    meta.update(_repair_meta(repair_log))
    if from_url:
        _resolve_server_urls(resolved, origin)
    return resolved, meta


def _repair_meta(log: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"repairs": [asdict(r) for r in log.get("repairs", [])]}
    if "input_operations" in log:
        out["input_operations"] = log["input_operations"]
    return out


def _resolve_server_urls(doc: dict[str, Any], origin: str) -> None:
    """Server URLs relative to where the document was fetched from, as OpenAPI 3 says.

    "A relative server URL is relative to the location where the OpenAPI document is
    being served"; with no ``servers`` at all the default is ``/``.
    """
    from urllib.parse import urljoin

    servers = doc.get("servers")
    if not isinstance(servers, list) or not servers:
        doc["servers"] = [{"url": urljoin(origin, "/")}]
        return
    for server in servers:
        if isinstance(server, dict) and isinstance(server.get("url"), str):
            url = server["url"]
            if "://" not in url and "{" not in url.split("/", 1)[0]:
                server["url"] = urljoin(origin, url)
