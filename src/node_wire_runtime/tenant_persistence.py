#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Multi-tenant config + secret overlay persistence.

Simplified: one YAML file rewritten on each mutation; gitignored by the repo. It holds configs
and secret *names* only. Secret values live in a :class:`~node_wire_runtime.secrets.SecretStore`
(see :func:`tenant_secret_store`); without one, new secrets are refused.

Lives in the runtime (not a binding) because REST, gRPC, and MCP must all
observe the same persisted tenant/config dataset from the same file — this is
shared runtime *state* across transports, not connector business logic.

Connector-specific secret shapes are declared, not inferred: see
:func:`declare_secret_shape`. A connector that has not declared one cannot
persist tenant secrets once enforcement is on.

Rollout is staged via ``NW_SECRET_SHAPE_POLICY`` (:func:`secret_shape_policy`):

- ``warn`` (default) — undeclared connectors are logged and allowed through, so
  upgrading this package cannot break an existing deployment.
- ``enforce`` — undeclared connectors are refused.

Boot never applies the gate: :func:`load_tenants` restores already-persisted
secrets regardless, so a missing declaration can't become a startup failure.
Use :func:`undeclared_persisted_connectors` to find what is in that state.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

import yaml

from node_wire_runtime.config_store import (
    SECRET_FIELD_MARKERS,
    ConfigNameConflictError,
    ConfigStoreError,
    ConnectorConfigStore,
)
from node_wire_runtime.secrets import OverlaySecretProvider, SecretStore, tenant_scoped_secret_key
from node_wire_runtime.secrets.base import _sanitize_secret_segment
from node_wire_runtime.secrets.local_file import LocalEncryptedFileStore, write_private_file

logger = logging.getLogger("runtime.tenant_persistence")

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TENANTS_PATH = _REPO_ROOT / "config" / "tenants.yaml"
_LEGACY_TENANTS_PATH = _REPO_ROOT / "config" / "playground_tenants.yaml"

# (process env name, logical secret key used by connector / auth refs)
SHARED_ENV_BY_CONNECTOR: Dict[str, List[Tuple[str, str]]] = {
    "fhir_epic": [
        ("EPIC_FHIR_BASE_URL", "epic_fhir_base_url"),
        ("EPIC_TOKEN_URL", "EPIC_TOKEN_URL"),
    ],
    "fhir_cerner": [
        ("CERNER_FHIR_BASE_URL", "cerner_fhir_base_url"),
        ("CERNER_TOKEN_URL", "CERNER_TOKEN_URL"),
        ("CERNER_TOKEN_URL", "cerner_token_url"),
    ],
    "salesforce": [
        ("SALESFORCE_TOKEN_URL", "SALESFORCE_TOKEN_URL"),
        ("SALESFORCE_INSTANCE_URL", "salesforce_instance_url"),
    ],
}

# When a secrets map is provided, these logical keys must be present and non-empty.
REQUIRED_SECRETS_BY_CONNECTOR: Dict[str, List[str]] = {
    "fhir_epic": ["EPIC_CLIENT_ID", "EPIC_PRIVATE_KEY", "EPIC_KID"],
    "fhir_cerner": ["CERNER_CLIENT_ID", "CERNER_PRIVATE_KEY", "CERNER_KID"],
    "slack": ["SLACK_BOT_TOKEN"],
    "stripe": ["STRIPE_BASIC_AUTH"],
    "salesforce": [
        "SALESFORCE_CLIENT_ID",
        "SALESFORCE_CLIENT_SECRET",
        "SALESFORCE_REFRESH_TOKEN",
    ],
}

# Simplified: connectors with two auth modes need one of these keys, not a fixed one.
ANY_ONE_OF_SECRETS_BY_CONNECTOR: Dict[str, List[str]] = {
    "google_drive": ["GOOGLE_DRIVE_ACCESS_TOKEN", "GOOGLE_DRIVE_SA_JSON"],
}

# Format kind per logical secret key (validated only for newly supplied values).
# Values are format-classifier labels (e.g. "opaque_secret"), not credentials —
# B105 pattern-matches the env-var key names beside them (TOKEN/SECRET/PASSWORD).
SECRET_FORMAT_BY_CONNECTOR: Dict[str, Dict[str, str]] = {
    "google_drive": {
        "GOOGLE_DRIVE_ACCESS_TOKEN": "opaque_secret",  # nosec B105
        "GOOGLE_DRIVE_SA_JSON": "google_sa_json",  # nosec B105
    },
    "fhir_epic": {
        "EPIC_CLIENT_ID": "opaque_secret",
        "EPIC_PRIVATE_KEY": "pem_private_key",
        "EPIC_KID": "jwt_kid",
    },
    "fhir_cerner": {
        "CERNER_CLIENT_ID": "opaque_secret",
        "CERNER_PRIVATE_KEY": "pem_private_key",
        "CERNER_KID": "jwt_kid",
        "CERNER_SCOPES": "scopes_space_separated",
    },
    "slack": {"SLACK_BOT_TOKEN": "slack_bot_token"},  # nosec B105
    "stripe": {"STRIPE_BASIC_AUTH": "stripe_basic_auth"},  # nosec B105
    "salesforce": {
        "SALESFORCE_CLIENT_ID": "opaque_secret",
        "SALESFORCE_CLIENT_SECRET": "opaque_secret",  # nosec B105
        "SALESFORCE_REFRESH_TOKEN": "opaque_secret",  # nosec B105
    },
    # Credentials are optional (logic.py falls back to env, then to an
    # unauthenticated relay), so these are format-checked but not required.
    "smtp": {
        "SMTP_USERNAME": "opaque_secret",
        "SMTP_PASSWORD": "opaque_secret",  # nosec B105
    },
}


class SecretShapeNotDeclaredError(ValueError):
    """Raised when a connector persists tenant secrets without a declared shape.

    Subclasses ``ValueError`` so the REST binding's existing ``except ValueError``
    handlers surface it as a 400 rather than a 500.
    """


class SecretStoreNotConfiguredError(ValueError):
    """Tenant secrets cannot be persisted: no secret store is configured (fail closed).

    Subclasses ``ValueError`` so the REST binding surfaces it as a 400, not a 500.
    """


LOCAL_SECRET_FILE_ENABLE_ENV = "NW_ALLOW_LOCAL_SECRET_FILE"  # nosec B105
LOCAL_SECRET_KEY_ENV = "NW_LOCAL_SECRET_KEY"  # nosec B105
LOCAL_SECRET_FILE_ENV = "NW_LOCAL_SECRET_FILE"  # nosec B105


def tenant_secret_store() -> Optional[SecretStore]:
    """The configured durable secret store, or ``None`` (then secrets are never written).

    Simplified: only the encrypted local file (development) exists today; a cloud backend adds
    one branch here. It needs ``NW_ALLOW_LOCAL_SECRET_FILE=true``, a Fernet key in
    ``NW_LOCAL_SECRET_KEY`` and an absolute ``NW_LOCAL_SECRET_FILE`` outside the source tree.
    """
    if os.environ.get(LOCAL_SECRET_FILE_ENABLE_ENV, "").strip().lower() not in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return None
    key = os.environ.get(LOCAL_SECRET_KEY_ENV, "").strip()
    raw_path = os.environ.get(LOCAL_SECRET_FILE_ENV, "").strip()
    if not key or not raw_path:
        raise SecretStoreNotConfiguredError(
            f"{LOCAL_SECRET_FILE_ENABLE_ENV}=true requires {LOCAL_SECRET_KEY_ENV} and "
            f"{LOCAL_SECRET_FILE_ENV}"
        )
    path = Path(raw_path)
    if not path.is_absolute() or path.resolve().is_relative_to(_REPO_ROOT.resolve()):
        raise SecretStoreNotConfiguredError(
            f"{LOCAL_SECRET_FILE_ENV} must be an absolute path outside the source tree"
        )
    return LocalEncryptedFileStore(path, key)


# Connectors that genuinely have no tenant secrets. Listing them is the explicit
# form of "nothing to validate", so it reads as a decision rather than as a row
# someone forgot to add.
_NO_TENANT_SECRETS: FrozenSet[str] = frozenset({"http_generic"})

# Every connector permitted to persist tenant secrets. Seeded from the tables
# above; out-of-tree and generated connectors register via declare_secret_shape().
# Absence is an error under the "enforce" policy — see
# require_declared_secret_shape().
_DECLARED_SECRET_SHAPES: Set[str] = (
    set(SHARED_ENV_BY_CONNECTOR)
    | set(REQUIRED_SECRETS_BY_CONNECTOR)
    | set(SECRET_FORMAT_BY_CONNECTOR)
    | set(_NO_TENANT_SECRETS)
)

# Policy-mode labels, not credentials — B105 pattern-matches the "SECRET_"
# prefix on the identifier alone, irrespective of the string's content.
SECRET_SHAPE_POLICY_ENV = "NW_SECRET_SHAPE_POLICY"  # nosec B105
SECRET_SHAPE_POLICY_WARN = "warn"  # nosec B105
SECRET_SHAPE_POLICY_ENFORCE = "enforce"  # nosec B105


def _log_safe(value: object) -> str:
    """Strip CR/LF so caller-controlled values cannot split log lines (CWE-117)."""
    return str(value).replace("\r", "").replace("\n", "")


def secret_shape_policy() -> str:
    """Resolve the undeclared-connector policy: ``warn`` (default) or ``enforce``.

    Defaults to ``warn`` so upgrading this package cannot start rejecting secret
    writes for connectors that predate the declaration requirement — operators
    run warn first, read the logged connector ids, declare them, then set
    ``enforce``. An *invalid* value is treated as ``enforce``, matching
    ``mcp_scope_policy``'s unknown-mode-means-deny: a typo in a security knob
    must not silently disable it.

    Read per call, not cached, so it can be flipped without a restart.
    """
    raw = (os.getenv(SECRET_SHAPE_POLICY_ENV) or "").strip().lower()
    if not raw:
        return SECRET_SHAPE_POLICY_WARN
    # Return the interned constants, not ``raw``: CodeQL treats getenv as
    # attacker-controlled, and ``return raw`` would keep that taint even after
    # the membership check (log injection into the undeclared-shape warning).
    if raw == SECRET_SHAPE_POLICY_WARN:
        return SECRET_SHAPE_POLICY_WARN
    if raw == SECRET_SHAPE_POLICY_ENFORCE:
        return SECRET_SHAPE_POLICY_ENFORCE
    logger.warning(
        "Invalid %s=%r; falling back to %r",
        SECRET_SHAPE_POLICY_ENV,
        _log_safe(raw),
        SECRET_SHAPE_POLICY_ENFORCE,
    )
    return SECRET_SHAPE_POLICY_ENFORCE


_PEM_PRIVATE_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]+?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)
_JWT_KID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,128}$")
_SLACK_BOT_RE = re.compile(r"^xoxb-[A-Za-z0-9\-]+$")
# The Stripe key and a trailing colon (an empty password), as sent in HTTP Basic: sk_test_...: or rk_live_...:
_STRIPE_BASIC_AUTH_RE = re.compile(r"^(?:sk|rk)_(?:test|live)_\w+:$")


def _normalize_pem(value: str) -> str:
    return value.replace("\\n", "\n").strip()


def _validate_pem_private_key(value: str) -> None:
    pem = _normalize_pem(value)
    if not _PEM_PRIVATE_RE.search(pem):
        if re.search(r"-----BEGIN (?:RSA )?PUBLIC KEY-----", pem):
            raise ValueError("expected a PEM private key, not a public key")
        if "BEGIN CERTIFICATE" in pem:
            raise ValueError("expected a PEM private key, not a certificate")
        raise ValueError("expected PEM private key (BEGIN/END PRIVATE KEY block)")


def _validate_jwt_kid(value: str) -> None:
    if not _JWT_KID_RE.match(value.strip()):
        raise ValueError("expected kid as 1–128 chars of A–Z, a–z, 0–9, '.', '_', or '-'")


def _validate_google_sa_json(value: str) -> None:
    try:
        data = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"expected JSON service account: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object for service account")
    if data.get("type") != "service_account":
        raise ValueError('expected JSON with "type": "service_account"')


def _validate_slack_bot_token(value: str) -> None:
    if not _SLACK_BOT_RE.match(value.strip()):
        raise ValueError("expected Slack bot token starting with xoxb-")


def _validate_stripe_basic_auth(value: str) -> None:
    if not _STRIPE_BASIC_AUTH_RE.match(value.strip()):
        raise ValueError(
            "expected the Stripe key followed by a colon (sk_test_…: or sk_live_…:, or an rk_ restricted key)"
        )


def _validate_opaque_secret(value: str) -> None:
    v = value.strip()
    if not v:
        raise ValueError("expected a non-empty value")
    if "\n" in v or "\r" in v:
        raise ValueError("must be a single-line value")


def _validate_scopes_space_separated(value: str) -> None:
    parts = value.split()
    if not parts:
        raise ValueError("expected one or more scopes separated by spaces")
    if any(not p for p in parts):
        raise ValueError("scopes must be non-empty tokens separated by spaces")


# Simplified: one prefix instead of a denylist. ``NW_*`` holds the ingress signing
# secrets and API keys (NW_REST_JWT_SECRET, NW_PROXY_SECRET, ...) and every
# tenant-scoped key (NW_{TENANT}_...), so it is never a declared connector secret.
_RUNTIME_ENV_PREFIX = "NW_"


def logical_secret_names(connector_id: str) -> FrozenSet[str]:
    """Declared logical secret names for one connector (empty when none are declared)."""
    names = set(REQUIRED_SECRETS_BY_CONNECTOR.get(connector_id) or [])
    names.update((SECRET_FORMAT_BY_CONNECTOR.get(connector_id) or {}).keys())
    names.update(logical for _, logical in SHARED_ENV_BY_CONNECTOR.get(connector_id) or [])
    return frozenset(names)


def assert_secret_ref(connector_id: str, key: str, *, field: str = "") -> None:
    """Reject a secret reference that is not this connector's logical name.

    ``field`` is the document key (``secret_key``, ``client_secret_secret``, ...).
    The error names that field and does not include the supplied reference.
    """
    label = f"secret reference {field}" if field else "secret reference"
    # Exact match only: the value checked here is the value later looked up.
    if not isinstance(key, str) or not key or key != key.strip():
        raise ValueError(f"{label} is not an allowed logical name")
    upper = key.upper()
    if connector_id in _DECLARED_SECRET_SHAPES:
        if upper.startswith(_RUNTIME_ENV_PREFIX) or key not in logical_secret_names(connector_id):
            raise ValueError(f"{label} is not an allowed logical name")
        return
    # Simplified: undeclared connectors have no allowlist, so the forced prefix is the whole rule.
    # Nested ids (a / a_b) share NW_CFG_ names; only __default__ resolves them unscoped, and it
    # is YAML-only, so the overlap is operator config rather than a caller-reachable read.
    prefix = "NW_CFG_" + _sanitize_secret_segment(connector_id) + "_"
    if not upper.startswith(prefix):
        raise ValueError(f"{label} is not an allowed logical name")


_FORMAT_VALIDATORS: Dict[str, Callable[[str], None]] = {
    "pem_private_key": _validate_pem_private_key,
    "jwt_kid": _validate_jwt_kid,
    "google_sa_json": _validate_google_sa_json,
    "slack_bot_token": _validate_slack_bot_token,
    "stripe_basic_auth": _validate_stripe_basic_auth,
    "opaque_secret": _validate_opaque_secret,
    "scopes_space_separated": _validate_scopes_space_separated,
}


def declare_secret_shape(
    connector_id: str,
    *,
    required: Iterable[str] = (),
    formats: Optional[Mapping[str, str]] = None,
    shared_env: Iterable[Tuple[str, str]] = (),
) -> None:
    """Declare a connector's tenant-secret shape. Call at import time.

    Out-of-tree and generated connectors must call this before they can persist
    tenant secrets. Passing only ``connector_id`` declares that the connector has
    no tenant secrets — an explicit statement, unlike the absence it replaces.

    The declaration **replaces** any previous one for this connector rather than
    merging into it, so dropping a key from a re-declaration actually drops its
    check and ``declare_secret_shape(cid)`` really does mean "no secrets".
    Repeating an identical call is a no-op; replacing a *different* existing
    shape is logged, because that is usually an accident (two packages claiming
    the same connector id) rather than an intent.

    A format kind with no registered validator raises here, so a typo fails at
    declaration time instead of silently skipping the check at write time.
    """
    cid = (connector_id or "").strip()
    if not cid:
        raise ValueError("connector_id is required to declare a secret shape")

    fmt_map = {str(k): str(v) for k, v in (formats or {}).items()}
    unknown = sorted({v for v in fmt_map.values() if v not in _FORMAT_VALIDATORS})
    if unknown:
        raise ValueError(
            f"unknown secret format kind(s) for {cid}: {', '.join(unknown)}. "
            f"Known kinds: {', '.join(sorted(_FORMAT_VALIDATORS))}"
        )

    required_keys = [str(k) for k in required]
    env_pairs = [(str(a), str(b)) for a, b in shared_env]

    # Mutating the three shared tables — take the module lock like every other
    # mutator here (save_tenants/load_tenants/upsert_tenant_secrets) so a
    # declaration can't interleave with a read-merge-validate-write sequence.
    # _lock is an RLock, so a declaration made from under it still works.
    with _lock:
        previous = (
            REQUIRED_SECRETS_BY_CONNECTOR.get(cid),
            SECRET_FORMAT_BY_CONNECTOR.get(cid),
            SHARED_ENV_BY_CONNECTOR.get(cid),
        )
        incoming = (
            required_keys or None,
            fmt_map or None,
            env_pairs or None,
        )
        if cid in _DECLARED_SECRET_SHAPES and previous != incoming:
            logger.warning(
                "Replacing an existing secret-shape declaration",
                extra={"connector_id": _log_safe(cid)},
            )

        for table, value in (
            (REQUIRED_SECRETS_BY_CONNECTOR, required_keys),
            (SECRET_FORMAT_BY_CONNECTOR, fmt_map),
            (SHARED_ENV_BY_CONNECTOR, env_pairs),
        ):
            if value:
                table[cid] = value  # type: ignore[assignment]
            else:
                table.pop(cid, None)
        _DECLARED_SECRET_SHAPES.add(cid)


def require_declared_secret_shape(connector_id: str) -> None:
    """Refuse an undeclared connector under the ``enforce`` policy; warn under ``warn``.

    Fail-closed in spirit, matching ``base_connector.resolve_auth_provider`` and
    ``identity.py``: an unrecognised connector_id must not be handed the empty
    shape that used to mean "store anything, validate nothing". The staged
    default (see :func:`secret_shape_policy`) is what makes that safe to adopt.

    Membership is read without the lock: ``set`` lookup is atomic under the GIL
    and this sits on the write path, so locking every read would add contention
    for no benefit.
    """
    if connector_id in _DECLARED_SECRET_SHAPES:
        return

    policy = secret_shape_policy()
    # The operator gets the actionable detail; the caller does not. Echoing the
    # registry back over HTTP would let any tenant enumerate every connector
    # deployed on the host by POSTing guesses at /v1/connectors/<id>/secrets.
    logger.warning(
        "Tenant secrets submitted for a connector with no declared secret shape; "
        "declare_secret_shape() is required before these secrets can be validated "
        "(policy=%s, declared_count=%d)",
        policy,
        len(_DECLARED_SECRET_SHAPES),
        extra={
            "connector_id": _log_safe(connector_id),
            "secret_shape_policy": policy,
        },
    )
    if policy == SECRET_SHAPE_POLICY_WARN:
        return
    # Deliberately does not distinguish "no such connector" from "exists but
    # undeclared" — that difference is itself deployment information.
    raise SecretShapeNotDeclaredError(
        f"connector {connector_id!r} is unknown or not configured to accept tenant secrets"
    )


def _undeclared_in_mirror() -> List[str]:
    """Connector ids present in the loaded secrets mirror with no declared shape."""
    seen: Set[str] = set()
    for connectors in _nested_secrets_mirror.values():
        if isinstance(connectors, dict):
            seen.update(str(cid) for cid in connectors)
    return sorted(seen - _DECLARED_SECRET_SHAPES)


def undeclared_persisted_connectors() -> List[str]:
    """Connector ids with persisted tenant secrets but no declared secret shape.

    Operational counterpart to the count logged at load time: these connectors
    keep serving already-stored secrets unvalidated, and under the ``enforce``
    policy any *new* write for them is refused. Declare them, or clear their
    secrets.
    """
    with _lock:
        return _undeclared_in_mirror()


def validate_required_secrets(connector_id: str, logical_secrets: Mapping[str, str]) -> None:
    """Raise ValueError when required varying keys are missing from an effective secrets map."""
    require_declared_secret_shape(connector_id)
    required = REQUIRED_SECRETS_BY_CONNECTOR.get(connector_id) or []
    missing = [
        key
        for key in required
        if key not in logical_secrets or not str(logical_secrets.get(key) or "").strip()
    ]
    if missing:
        raise ValueError(f"missing required secrets for {connector_id}: {', '.join(missing)}")
    validate_any_one_of_secrets(connector_id, logical_secrets)


def validate_any_one_of_secrets(connector_id: str, logical_secrets: Mapping[str, str]) -> None:
    """Raise ValueError when a two-auth-mode connector has none of its credential keys."""
    any_of = ANY_ONE_OF_SECRETS_BY_CONNECTOR.get(connector_id) or []
    if any_of and not any(str(logical_secrets.get(k) or "").strip() for k in any_of):
        raise ValueError(f"missing secrets for {connector_id}: supply one of {', '.join(any_of)}")


def validate_secret_formats(connector_id: str, logical_secrets: Mapping[str, str]) -> None:
    """Raise ValueError when supplied secret values fail format checks for this connector."""
    require_declared_secret_shape(connector_id)
    formats = SECRET_FORMAT_BY_CONNECTOR.get(connector_id) or {}
    errors: List[str] = []
    for key, value in logical_secrets.items():
        fmt = formats.get(str(key))
        if not fmt:
            continue
        raw = str(value).strip()
        if not raw:
            continue
        validator = _FORMAT_VALIDATORS.get(fmt)
        if not validator:
            continue
        try:
            validator(raw)
        except ValueError as exc:
            errors.append(f"{key}: {exc}")
    if errors:
        raise ValueError("; ".join(errors))


_lock = threading.RLock()
# Faithful nested secrets: tenant → connector → config_name → logical_key → value.
_nested_secrets_mirror: Dict[str, Dict[str, Dict[str, Dict[str, str]]]] = {}


def existing_logical_secrets(tenant_id: str, connector_id: str, config_name: str) -> Dict[str, str]:
    with _lock:
        return dict(
            ((_nested_secrets_mirror.get(tenant_id) or {}).get(connector_id) or {}).get(config_name)
            or {}
        )


def tenants_path(*, for_write: bool = False) -> Path:
    """Resolve the tenants YAML path.

    ``NW_TENANTS_PATH`` wins; otherwise write to ``config/tenants.yaml``.
    Reads may fall back to legacy ``config/playground_tenants.yaml`` if present.
    """
    override = (
        os.environ.get("NW_TENANTS_PATH", "").strip()
        or os.environ.get("NW_PLAYGROUND_TENANTS_PATH", "").strip()
    )
    if override:
        return Path(override)
    if for_write or DEFAULT_TENANTS_PATH.is_file() or not _LEGACY_TENANTS_PATH.is_file():
        return DEFAULT_TENANTS_PATH
    return _LEGACY_TENANTS_PATH


def _export_secrets_mirror() -> Dict[str, Any]:
    return {
        t: {c: {cfg: dict(kv) for cfg, kv in configs.items()} for c, configs in cons.items()}
        for t, cons in _nested_secrets_mirror.items()
    }


def _is_inline_secret_field(key: Any, value: Any) -> bool:
    return (
        not isinstance(value, (dict, list))
        and isinstance(key, str)
        and key.endswith(SECRET_FIELD_MARKERS)
    )


def _without_inline_secrets(node: Any) -> Any:
    """Copy of ``node`` without inline secret fields.

    Nothing reads those fields (they are only redacted), so dropping them loses no behaviour.
    """
    if isinstance(node, dict):
        return {
            key: _without_inline_secrets(value)
            for key, value in node.items()
            if not _is_inline_secret_field(key, value)
        }
    if isinstance(node, list):
        return [_without_inline_secrets(item) for item in node]
    return node


def _has_inline_secrets(node: Any) -> bool:
    """Whether ``node`` holds any inline secret field. Returns a flag, never any data."""
    if isinstance(node, dict):
        return any(
            _is_inline_secret_field(key, value) or _has_inline_secrets(value)
            for key, value in node.items()
        )
    if isinstance(node, list):
        return any(_has_inline_secrets(item) for item in node)
    return False


def save_tenants(store: ConnectorConfigStore) -> None:
    path = tenants_path(for_write=True)
    secret_store = tenant_secret_store()
    with _lock:
        exported = store.export_all()
        # Fixed message behind a flag: nothing derived from the config data reaches the log call.
        if _has_inline_secrets(exported):
            logger.warning(
                "Not persisting inline secret fields in tenant configs; "
                "store secrets via the secrets API"
            )
        tenants = _without_inline_secrets(exported)
        mirror = _export_secrets_mirror()
        if secret_store is not None:
            secret_store.save(mirror)
            # References only: the values live in the secret store.
            secrets: Dict[str, Any] = {
                t: {
                    c: {cfg: sorted(kv) for cfg, kv in configs.items()}
                    for c, configs in cons.items()
                }
                for t, cons in mirror.items()
            }
        else:
            # Simplified: with no store, new secrets are refused, so the mirror can only hold
            # values loaded from a legacy plaintext file. Keep them (now 0600) so a restart does
            # not lose them, until a store is configured and load_tenants migrates them.
            if mirror:
                logger.warning(
                    "Tenant secrets from a legacy plaintext tenants file are still written to it; "
                    "configure a secret store (%s) to migrate them",
                    LOCAL_SECRET_FILE_ENABLE_ENV,
                )
            secrets = mirror
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: Dict[str, Any] = {"tenants": tenants, "secrets": secrets}
        disabled = store.disabled_tenants()
        if disabled:  # absent when none: files from before this key stay byte-identical
            payload["disabled_tenants"] = disabled
        text = yaml.safe_dump(
            payload, default_flow_style=False, allow_unicode=True, sort_keys=False
        )
        write_private_file(path, text.encode("utf-8"))
    logger.info("Wrote tenants file", extra={"path": str(path)})


def upsert_tenant_secrets(
    tenant_id: str,
    connector_id: str,
    logical_secrets: Mapping[str, str],
    *,
    config_name: str,
    auto_shared_env: bool = True,
    require_varying: bool = True,
) -> List[str]:
    """Merge logical secrets for one named config. Returns logical keys set for that config.

    Empty / omitted keys keep existing values for this config only (partial update).
    New configs must supply required secrets — sibling configs are not shared.
    """
    name = (config_name or "").strip()
    if not name:
        raise ValueError("config_name is required for tenant secrets")

    # Gate here, not only inside the validators: they run conditionally
    # (`if require_varying` / `if merged`), so an undeclared connector could
    # otherwise reach the write below with both checks skipped.
    require_declared_secret_shape(connector_id)

    overlay = OverlaySecretProvider.instance()
    merged: Dict[str, str] = {
        str(k).strip(): str(v)
        for k, v in logical_secrets.items()
        if k is not None and str(k).strip() and v is not None and str(v).strip()
    }

    # Everything below reads and mutates the shared `_nested_secrets_mirror` and
    # writes to the shared overlay; hold the module lock for the whole
    # read-merge-validate-write sequence like the sibling mutators
    # (save_tenants/load_tenants/clear_*_secrets) do, so a concurrent upsert,
    # save, or reload can't interleave with this one (M-1, 2026-09-01 review).
    with _lock:
        existing = existing_logical_secrets(tenant_id, connector_id, name)
        if auto_shared_env:
            for env_key, logical_key in SHARED_ENV_BY_CONNECTOR.get(connector_id, []):
                if logical_key in merged and merged[logical_key].strip():
                    continue
                if logical_key in existing:
                    continue
                host_val = os.environ.get(env_key)
                if host_val is None:
                    host_val = os.environ.get(env_key.lower())
                if host_val is not None and str(host_val).strip():
                    merged[logical_key] = str(host_val).strip()

        effective = {**existing, **merged}
        if require_varying:
            validate_required_secrets(connector_id, effective)
        else:
            # Simplified: "one of" is the minimum a credential needs, so no flag skips it.
            validate_any_one_of_secrets(connector_id, effective)

        if merged:
            validate_secret_formats(connector_id, merged)

        flat: Dict[str, str] = {
            tenant_scoped_secret_key(tenant_id, connector_id, logical_key, config_name=name): value
            for logical_key, value in merged.items()
        }
        # Fail closed before anything is mutated: no store means no new secret is ever kept.
        if flat and tenant_secret_store() is None:
            raise SecretStoreNotConfiguredError(
                "no secret store is configured, so tenant secrets cannot be saved. "
                f"For development set {LOCAL_SECRET_FILE_ENABLE_ENV}=true with "
                f"{LOCAL_SECRET_KEY_ENV} and {LOCAL_SECRET_FILE_ENV}; otherwise supply the "
                "secrets through environment variables or a cloud secret backend"
            )
        for logical_key, value in merged.items():
            _nested_secrets_mirror.setdefault(tenant_id, {}).setdefault(
                connector_id, {}
            ).setdefault(name, {})[logical_key] = value

        if flat:
            overlay.set_many(flat)
        return sorted(
            (_nested_secrets_mirror.get(tenant_id) or {}).get(connector_id, {}).get(name, {}).keys()
        )


def _is_legacy_connector_secrets(kv: Mapping[str, Any]) -> bool:
    """True when secrets are flat logical→string (pre per-config nesting)."""
    if not kv:
        return False
    return all(not isinstance(v, (dict, list)) for v in kv.values())


def load_tenants(store: ConnectorConfigStore) -> None:
    # Resolved first so a misconfigured store fails startup even when there is no file yet.
    secret_store = tenant_secret_store()
    path = tenants_path()
    if not path.is_file():
        return
    with _lock:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        if not isinstance(raw, dict):
            logger.warning("Ignoring invalid tenants file", extra={"path": str(path)})
            return

        tenants = raw.get("tenants") or {}
        if isinstance(tenants, dict):
            for tenant_id, connectors in tenants.items():
                if not isinstance(connectors, dict):
                    continue
                for connector_id, docs in connectors.items():
                    if not isinstance(docs, list):
                        continue
                    for doc in docs:
                        if not isinstance(doc, dict) or not doc.get("name"):
                            continue
                        name = str(doc["name"])
                        try:
                            try:
                                store.create(tenant_id, connector_id, doc)
                            except ConfigNameConflictError:
                                store.update(tenant_id, connector_id, name, doc)
                        except ConfigStoreError:
                            # Fail closed for this one config (e.g. a doc persisted
                            # before secret-ref / base_url validation existed) rather
                            # than refusing to boot every other tenant.
                            logger.warning(
                                "Could not load tenant config",
                                extra={
                                    "tenant_id": tenant_id,
                                    "connector_id": connector_id,
                                    "config_name": name,
                                },
                            )

        # After the configs: only tenants that loaded can be disabled.
        disabled = raw.get("disabled_tenants") or []
        if isinstance(disabled, list):
            store.restore_disabled([str(t) for t in disabled])

        global _nested_secrets_mirror
        _nested_secrets_mirror = {}
        legacy_plaintext = 0
        unresolved_refs = 0
        if secret_store is not None:
            for tenant_id, connectors in secret_store.load().items():
                for connector_id, configs in connectors.items():
                    for cfg, logical_map in configs.items():
                        _nested_secrets_mirror.setdefault(tenant_id, {}).setdefault(
                            connector_id, {}
                        )[cfg] = {str(k): str(v) for k, v in logical_map.items()}
        secrets = raw.get("secrets") or {}
        if isinstance(secrets, dict):
            for tenant_id, connectors in secrets.items():
                if not isinstance(connectors, dict):
                    continue
                for connector_id, kv in connectors.items():
                    if not isinstance(kv, dict):
                        continue
                    if _is_legacy_connector_secrets(kv):
                        # Recommended: no auto-migrate — re-enter per-config credentials.
                        # Note: tenant_id/connector_id are deliberately omitted from
                        # `extra` here — both are derived from the same traversal as
                        # the secret values themselves, so CodeQL's clear-text-logging
                        # check flags them as tainted even though they're plain ids.
                        logger.warning(
                            "Skipping legacy connector-scoped secrets; "
                            "re-save credentials per named config"
                        )
                        continue
                    for config_name, logical_map in kv.items():
                        cfg = str(config_name)
                        held = (
                            (_nested_secrets_mirror.get(tenant_id) or {})
                            .get(connector_id, {})
                            .get(cfg, {})
                        )
                        if isinstance(logical_map, list):
                            # A reference: the value must already have come from the store.
                            unresolved_refs += sum(
                                1 for name in logical_map if str(name) not in held
                            )
                            continue
                        if not isinstance(logical_map, dict):
                            continue
                        # Legacy plaintext values written by older versions.
                        for logical, value in logical_map.items():
                            _nested_secrets_mirror.setdefault(tenant_id, {}).setdefault(
                                connector_id, {}
                            ).setdefault(cfg, {})[str(logical)] = str(value)
                            legacy_plaintext += 1
        flat: Dict[str, str] = {
            tenant_scoped_secret_key(tenant_id, connector_id, logical, config_name=cfg): value
            for tenant_id, connectors in _nested_secrets_mirror.items()
            for connector_id, configs in connectors.items()
            for cfg, logical_map in configs.items()
            for logical, value in logical_map.items()
        }
        OverlaySecretProvider.instance().replace_all(flat)
        if unresolved_refs:
            logger.warning(
                "%d secret reference(s) in the tenants file have no value in the secret store",
                unresolved_refs,
            )
        if legacy_plaintext:
            if secret_store is not None:
                # Move plaintext values into the store; the rewrite leaves names only.
                save_tenants(store)
                logger.info("Migrated legacy plaintext tenant secrets into the secret store")
            else:
                logger.warning(
                    "tenants file holds plaintext secrets; configure a secret store (%s) "
                    "to migrate them",
                    LOCAL_SECRET_FILE_ENABLE_ENV,
                )
        logger.info(
            "Loaded tenants file",
            extra={
                "path": str(path),
                "tenants": len(tenants) if isinstance(tenants, dict) else 0,
            },
        )
        # Boot deliberately does not run the declaration gate: refusing to load
        # already-persisted secrets would turn a missing declaration into a
        # startup failure. But the gap must not be invisible, so surface a count
        # and let the operator get the ids from undeclared_persisted_connectors()
        # — the ids themselves come from the same traversal as the secret values,
        # which CodeQL's clear-text-logging check treats as tainted (see above).
        stale = _undeclared_in_mirror()
        if stale:
            logger.warning(
                "Loaded persisted secrets for %d connector(s) with no declared secret "
                "shape; these were stored before the declaration requirement and are "
                "served unvalidated. Call undeclared_persisted_connectors() for the ids",
                len(stale),
            )


def list_secret_logical_keys(tenant_id: str, connector_id: str, config_name: str) -> List[str]:
    name = (config_name or "").strip()
    if not name:
        return []
    with _lock:
        return sorted(
            (_nested_secrets_mirror.get(tenant_id) or {}).get(connector_id, {}).get(name, {}).keys()
        )


def clear_config_secrets(tenant_id: str, connector_id: str, config_name: str) -> None:
    """Drop overlay + mirror secrets for one named config."""
    name = (config_name or "").strip()
    if not name:
        return
    with _lock:
        cons = _nested_secrets_mirror.get(tenant_id) or {}
        configs = cons.get(connector_id) or {}
        logical_map = configs.pop(name, {})
        if connector_id in cons and not cons[connector_id]:
            del cons[connector_id]
        if tenant_id in _nested_secrets_mirror and not _nested_secrets_mirror[tenant_id]:
            del _nested_secrets_mirror[tenant_id]

        overlay = OverlaySecretProvider.instance()
        data = overlay.export()
        keys_to_drop = set(logical_map.keys()) | set(
            overlay.logical_keys_for(tenant_id, connector_id, config_name=name)
        )
        for logical_key in keys_to_drop:
            data.pop(
                tenant_scoped_secret_key(tenant_id, connector_id, logical_key, config_name=name),
                None,
            )
        overlay.replace_all(data)


def clear_tenant_connector_secrets(tenant_id: str, connector_id: str) -> None:
    """Drop overlay + mirror secrets for all configs under one tenant/connector."""
    with _lock:
        configs = (_nested_secrets_mirror.get(tenant_id) or {}).pop(connector_id, {})
        if tenant_id in _nested_secrets_mirror and not _nested_secrets_mirror[tenant_id]:
            del _nested_secrets_mirror[tenant_id]

        overlay = OverlaySecretProvider.instance()
        data = overlay.export()
        for config_name, logical_map in configs.items():
            for logical_key in set(logical_map.keys()) | set(
                overlay.logical_keys_for(tenant_id, connector_id, config_name=config_name)
            ):
                data.pop(
                    tenant_scoped_secret_key(
                        tenant_id,
                        connector_id,
                        logical_key,
                        config_name=config_name,
                    ),
                    None,
                )
        overlay.replace_all(data)
