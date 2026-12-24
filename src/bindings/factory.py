#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml

from node_wire_runtime import AuthProvider, BaseConnector, SecretProvider, get_connector_registry
from node_wire_runtime.config_store import (
    DEFAULT_TENANT,
    ConfigNotFoundError,
    ConfigRecord,
    ConnectorConfigStore,
)
from node_wire_runtime.policy import PolicyHook, TenantConfigHook
from node_wire_runtime.policies.mcp_scope_policy import (
    DEFAULT_SCOPE_MODE_DENY,
    ScopePolicyHook,
    load_scope_map_from_env,
    load_scope_policy_default_from_env,
)
from node_wire_runtime.secrets import (
    ChainedSecretProvider,
    EnvSecretProvider,
    OverlaySecretProvider,
    TenantSecretProvider,
    tenant_scoped_secret_key,
)
from node_wire_runtime.tenant_persistence import assert_secret_ref, logical_secret_names

logger = logging.getLogger("bindings.factory")

_PLATFORM_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_CONFIG_PATH = _PLATFORM_ROOT / "config" / "connectors.yaml"

_GOOGLE_DRIVE_AUTH_PROVIDER_ENV = "GOOGLE_DRIVE_AUTH_PROVIDER"
_GOOGLE_DRIVE_AUTH_PROVIDERS = frozenset({"service_account", "upstream_bearer"})

_UPSTREAM_BEARER_ALLOWLIST_ENV = "NW_UPSTREAM_BEARER_CONNECTORS"

# Embedders may take over auth-provider construction: ``hook(connector_id, auth_cfg)``
# returns the provider for one resolved auth block, or ``None`` for the default.
AuthProviderHook = Callable[[str, Dict[str, Any]], Optional[AuthProvider]]


def _upstream_bearer_allowlist() -> frozenset[str]:
    """Connector ids allowed to relay the inbound caller's bearer token downstream.

    Fail-closed: empty by default. A connector must be listed here *and* set
    ``provider: upstream_bearer``. Node Wire does not verify token audience —
    that is the host's responsibility.
    """
    raw = os.environ.get(_UPSTREAM_BEARER_ALLOWLIST_ENV, "")
    return frozenset(p.strip() for p in raw.split(",") if p.strip())


def _resolve_google_drive_auth(auth_cfg: dict[str, Any]) -> dict[str, Any]:
    """Apply GOOGLE_DRIVE_AUTH_PROVIDER env override when set (wins over connectors.yaml)."""
    override = os.environ.get(_GOOGLE_DRIVE_AUTH_PROVIDER_ENV, "").strip()
    if not override:
        return auth_cfg
    if override not in _GOOGLE_DRIVE_AUTH_PROVIDERS:
        raise ValueError(
            f"{_GOOGLE_DRIVE_AUTH_PROVIDER_ENV} must be one of "
            f"{sorted(_GOOGLE_DRIVE_AUTH_PROVIDERS)!r}, got {override!r}"
        )
    merged = dict(auth_cfg)
    merged["provider"] = override
    return merged


_ENV_VAR_RE = r"\$\{([A-Za-z0-9_]+)(:(.*?))?\}"


def _resolve_env_vars(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _resolve_env_vars(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_resolve_env_vars(item) for item in data]
    elif isinstance(data, str):

        def replacer(match: Any) -> str:
            var_name = match.group(1)
            default = match.group(3)
            if var_name in os.environ:
                return os.environ[var_name]
            elif default is not None:
                return default
            return match.group(0)

        return re.sub(_ENV_VAR_RE, replacer, data)
    return data


def _unresolved_env_vars(data: Any) -> List[str]:
    """Names of ``${VAR}`` placeholders left in ``data`` after :func:`_resolve_env_vars`."""
    if isinstance(data, dict):
        return [n for v in data.values() for n in _unresolved_env_vars(v)]
    if isinstance(data, list):
        return [n for v in data for n in _unresolved_env_vars(v)]
    if isinstance(data, str):
        return [m.group(1) for m in re.finditer(_ENV_VAR_RE, data)]
    return []


def _skip_unresolved_bootstrap(connector_id: str, cfg_raw: Dict[str, Any]) -> bool:
    """True (and warn) when the YAML entry still holds an unset ``${VAR}``.

    The connector stays enabled but gets no ``__default__`` config, so one unset variable
    never stops the whole host; a config can still be added at runtime.
    """
    missing = sorted(set(_unresolved_env_vars(cfg_raw)))
    if not missing:
        return False
    logger.warning(
        "Connector default config not bootstrapped: environment variable(s) not set",
        extra={"connector_id": connector_id, "missing_env_vars": missing},
    )
    return True


def _resolve_config_path(explicit: str | Path | None) -> str:
    """Resolve connector config path with NW_CONFIG_PATH env var support.

    Priority order (first match wins):
    1. Explicit argument passed to ConnectorFactory()
    2. NW_CONFIG_PATH environment variable
    3. <repo-root>/config/connectors.yaml  (existing default — no breakage)
    4. <cwd>/config/connectors.yaml        (existing fallback — no breakage)
    """
    if explicit is not None:
        return str(explicit)
    env_path = os.getenv("NW_CONFIG_PATH")
    if env_path:
        return env_path
    if _DEFAULT_CONFIG_PATH.is_file():
        return str(_DEFAULT_CONFIG_PATH)
    return str(Path.cwd() / "config" / "connectors.yaml")


def _build_secret_provider() -> SecretProvider:
    """Compose secret providers from ``NW_SECRET_BACKEND`` (default: ``env``).

    - ``env`` — :class:`EnvSecretProvider` only (fail-closed unless ``NW_ENV_SECRET_LEGACY_EMPTY``).
    - ``aws_env`` — :class:`ChainedSecretProvider`(
        :class:`~node_wire_runtime.secrets.aws.AwsSecretsManagerProvider`,
        :class:`EnvSecretProvider`) for JSON bundle in AWS SM then env fallback.

    Environment for ``aws_env``:
        ``NW_AWS_SECRETS_MANAGER_SECRET_ID`` — Secrets Manager secret id or ARN
        ``AWS_REGION`` — optional, default ``us-east-1``
    """
    # Simplified: tenant secret overlay sits in front of env (and aws_env chain).
    overlay = OverlaySecretProvider.instance()
    mode = os.environ.get("NW_SECRET_BACKEND", "env").strip().lower()
    if mode in ("", "env"):
        return ChainedSecretProvider(overlay, EnvSecretProvider())
    if mode == "aws_env":
        secret_id = os.environ.get("NW_AWS_SECRETS_MANAGER_SECRET_ID")
        if not secret_id:
            raise ValueError(
                "NW_SECRET_BACKEND=aws_env requires NW_AWS_SECRETS_MANAGER_SECRET_ID to be set"
            )
        from node_wire_runtime.secrets.aws import AwsSecretsManagerProvider

        region = os.environ.get("AWS_REGION", "us-east-1")
        return ChainedSecretProvider(
            overlay,
            AwsSecretsManagerProvider(secret_name=secret_id, region=region),
            EnvSecretProvider(),
        )
    raise ValueError(f"Unknown NW_SECRET_BACKEND {mode!r}. Supported: env, aws_env.")


def _make_refresh_token_rotation_callback(
    *, connector_id: str, tenant_id: str, config_name: Optional[str], refresh_token_secret: str
):
    """Default ``on_refresh_token_rotated`` hook: persist into the process-wide overlay.

    ``OverlaySecretProvider`` sits in front of every ``_build_secret_provider()`` chain, so
    writing here means the *next* ``get_secret`` call for this key — tenant-scoped or not —
    sees the rotated value immediately, without needing a real durable-storage integration.
    This is process-local only: it does not survive a restart. A host app that needs the
    rotated token to outlive a restart still has to persist it elsewhere itself (this hook
    only closes the "still running, IdP rotated the token" gap, not restart-durability).
    """
    overlay = OverlaySecretProvider.instance()

    def _persist(new_value: str) -> None:
        if tenant_id == DEFAULT_TENANT:
            overlay.set_secret(refresh_token_secret, new_value)
        else:
            overlay.set_scoped(
                tenant_id,
                connector_id,
                refresh_token_secret,
                new_value,
                config_name=config_name,
            )
        logger.info(
            "OAuth2AuthProvider: persisted rotated refresh token for connector=%r "
            "tenant=%r into the in-memory secret overlay (process-local; does not "
            "survive a restart)",
            connector_id,
            tenant_id,
        )

    return _persist


def _build_policy_hook() -> PolicyHook | None:
    action_scope_map = load_scope_map_from_env()
    default_mode = load_scope_policy_default_from_env()
    strict_mode = os.environ.get("NW_MCP_SCOPE_POLICY_STRICT", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    logger.info(
        "Evaluated MCP scope policy configuration",
        extra={
            "scope_map_entries": len(action_scope_map),
            "default_mode": default_mode,
            "strict_mode": strict_mode,
        },
    )
    if not action_scope_map and default_mode != DEFAULT_SCOPE_MODE_DENY:
        msg = (
            "MCP scope policy is effectively disabled "
            "(NW_MCP_ACTION_SCOPE_MAP_JSON empty and NW_MCP_SCOPE_POLICY_DEFAULT=allow). "
            "Set NW_MCP_SCOPE_POLICY_DEFAULT=deny for production."
        )
        if strict_mode:
            raise ValueError(msg + " Strict mode is enabled via NW_MCP_SCOPE_POLICY_STRICT=true.")
        logger.warning(msg)
        logger.info("Policy hook disabled (no action scope map; default is allow)")
        return None
    logger.info(
        "Policy hook enabled",
        extra={
            "scope_map_entries": len(action_scope_map),
            "default_mode": default_mode,
        },
    )
    return ScopePolicyHook(action_scope_map, default_mode=default_mode)


class _LogicalSecretProvider(SecretProvider):
    """Reject secret refs that are not this connector's logical names, then delegate."""

    def __init__(self, inner: SecretProvider, connector_id: str) -> None:
        self._inner = inner
        self._connector_id = connector_id

    def get_secret(self, key: str) -> str:
        assert_secret_ref(self._connector_id, key)
        return self._inner.get_secret(key)


class ConnectorNotLoadedError(RuntimeError):
    """A connector has a config but is not registered (filtered out or not installed)."""


@dataclass
class ConnectorConfig:
    id: str
    enabled: bool
    exposed_via: List[str]
    raw: Dict[str, Any]


class ConnectorFactory:
    """
    Loads connectors.yaml and instantiates connectors from the connector registry.
    """

    _auth_provider_hook: AuthProviderHook | None = None

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        auth_provider_hook: AuthProviderHook | None = None,
    ) -> None:
        """``auth_provider_hook`` (optional) is consulted first for every auth block —
        the default scheme and each named extra scheme; returning ``None`` falls back to
        the built-in providers below. Without it, behaviour is unchanged."""
        self._config_path = _resolve_config_path(config_path)
        self._auth_provider_hook = auth_provider_hook
        self._secret_provider: SecretProvider = _build_secret_provider()
        # Runtime config store + per-(tenant, connector, config_name) invoke cache.
        self._store = ConnectorConfigStore()
        self._store.attach_factory(self)
        # Scope policy takes precedence when configured; otherwise fall back to the
        # config-existence hook (defense in depth for configured = entitled).
        self._policy_hook: PolicyHook | None = _build_policy_hook() or TenantConfigHook(self._store)
        # YAML-derived metadata (enabled, exposed_via, raw) for enumeration,
        # protocol gating, and the MCP upstream-passthrough check.
        self._configs: Dict[str, ConnectorConfig] = {}
        self._instances: "OrderedDict[Tuple[str, str, str], BaseConnector]" = OrderedDict()
        # Guards all OrderedDict mutations. asyncio.Lock is per-key single-flight only
        # and does not protect sync/off-loop callers (invalidate, list_for_protocol).
        self._instances_guard = threading.RLock()
        self._locks: Dict[Tuple[str, str, str], asyncio.Lock] = {}
        self._locks_guard = threading.Lock()
        self._max_instances = int(os.environ.get("NW_FACTORY_MAX_INSTANCES", "512"))
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def config_path(self) -> str:
        """The resolved ``connectors.yaml`` path (exposure profiles live beside its folder)."""
        return self._config_path

    @property
    def store(self) -> ConnectorConfigStore:
        """The runtime connector config store backing this factory."""
        return self._store

    def load(self) -> None:
        """Load connector metadata and bootstrap the store from ``connectors.yaml``.

        The YAML remains the single-tenant bootstrap: it is translated once into the
        store under the ``__default__`` tenant (gated by ``NW_CONFIG_BOOTSTRAP_YAML``,
        default on), so existing deployments keep working with zero changes.
        """
        logger.info("Loading connector configuration", extra={"config_path": self._config_path})
        path = Path(self._config_path)
        if not path.is_file():
            raise FileNotFoundError(
                f"Connector config not found: {self._config_path} (resolved: {path.resolve()})"
            )
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        raw = _resolve_env_vars(raw)

        connectors_cfg: Dict[str, Any] = raw.get("connectors", {})
        bootstrap_enabled = os.environ.get(
            "NW_CONFIG_BOOTSTRAP_YAML", "true"
        ).strip().lower() not in (
            "0",
            "false",
            "no",
        )
        bootstrap_payload: Dict[str, Any] = {DEFAULT_TENANT: {}}

        for connector_id, cfg in connectors_cfg.items():
            enabled = bool(cfg.get("enabled", False))
            exposed_via = list(cfg.get("exposed_via", []))
            cfg_raw: Dict[str, Any] = dict(cfg)
            if connector_id == "google_drive":
                cfg_raw["auth"] = _resolve_google_drive_auth(cfg_raw.get("auth") or {})

            self._configs[connector_id] = ConnectorConfig(
                id=connector_id,
                enabled=enabled,
                exposed_via=exposed_via,
                raw=cfg_raw,
            )

            if not enabled:
                logger.info(
                    "Connector disabled via configuration",
                    extra={"connector_id": connector_id},
                )
                continue

            if connector_id not in get_connector_registry():
                logger.warning(
                    "Connector enabled in configuration but not registered; skipping instantiation",
                    extra={
                        "connector_id": connector_id,
                        "reason": "Filtered by NW_ALLOWED_CONNECTORS or not installed",
                    },
                )
                continue

            if bootstrap_enabled and not _skip_unresolved_bootstrap(connector_id, cfg_raw):
                doc: Dict[str, Any] = {
                    "name": "default",
                    "default": True,
                    "config": {
                        k: v
                        for k, v in cfg_raw.items()
                        if k not in ("enabled", "exposed_via", "auth", "auth_schemes")
                    },
                    "auth": cfg_raw.get("auth", {}),
                    # Named schemes (top-level, like `auth`) — must not land in `config`.
                    "auth_schemes": cfg_raw.get("auth_schemes", {}),
                    "exposed_via": exposed_via,
                }
                bootstrap_payload[DEFAULT_TENANT][connector_id] = [doc]

        if bootstrap_enabled:
            self._store.init(bootstrap_payload)

    def _build_auth_provider(
        self,
        connector_id: str,
        cfg: dict,
        *,
        secret_provider: SecretProvider | None = None,
        tenant_id: str = DEFAULT_TENANT,
        config_name: Optional[str] = None,
    ) -> Any:
        """Construct the appropriate AuthProvider from the connector's ``auth:`` block.

        ``secret_provider`` defaults to the factory's shared provider (used for
        enumeration instances); the invoke path passes a tenant-scoped provider.
        ``tenant_id`` / ``config_name`` are only used to scope the oauth2
        refresh-token-rotation persistence key the same way the caller scoped
        ``secret_provider`` itself — see :func:`_make_refresh_token_rotation_callback`.
        Falls back to :class:`NoAuthProvider` when the block is absent.
        """
        sp = secret_provider if secret_provider is not None else self._secret_provider
        auth_cfg = cfg.get("auth") or {}
        if connector_id == "google_drive":
            auth_cfg = _resolve_google_drive_auth(auth_cfg)
        return self._build_one_auth_provider(
            connector_id,
            auth_cfg,
            secret_provider=sp,
            tenant_id=tenant_id,
            config_name=config_name,
        )

    def _build_extra_auth_providers(
        self,
        connector_id: str,
        cfg: dict,
        *,
        secret_provider: SecretProvider | None = None,
        tenant_id: str = DEFAULT_TENANT,
        config_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build named providers from ``auth_schemes:`` (empty when single-scheme)."""
        sp = secret_provider if secret_provider is not None else self._secret_provider
        auth_schemes_cfg = cfg.get("auth_schemes") or {}
        return {
            name: self._build_one_auth_provider(
                connector_id,
                auth_cfg or {},
                secret_provider=sp,
                tenant_id=tenant_id,
                config_name=config_name,
            )
            for name, auth_cfg in auth_schemes_cfg.items()
        }

    def _build_one_auth_provider(
        self,
        connector_id: str,
        auth_cfg: dict,
        *,
        secret_provider: SecretProvider,
        tenant_id: str = DEFAULT_TENANT,
        config_name: Optional[str] = None,
    ) -> Any:
        """Construct a single AuthProvider from one resolved auth block. Shared by the
        default-scheme path (:meth:`_build_auth_provider`) and the extra-schemes path
        (:meth:`_build_extra_auth_providers`) — identical provider-construction logic,
        just fed a different config dict and (for extras) never the google_drive
        env-override resolution, which only applies to a connector's default scheme.
        """
        from node_wire_runtime.auth import (
            ApiKeyQueryAuthProvider,
            NoAuthProvider,
            OAuth2AuthProvider,
            ServiceAccountAuthProvider,
            StaticTokenAuthProvider,
        )

        sp = secret_provider
        provider_type = auth_cfg.get("provider", "none")

        if self._auth_provider_hook is not None:
            hooked = self._auth_provider_hook(connector_id, auth_cfg)
            if hooked is not None:
                return hooked

        if provider_type in ("none", ""):
            return NoAuthProvider()

        if provider_type == "static_token":
            return StaticTokenAuthProvider(
                secret_provider=sp,
                secret_key=auth_cfg["secret_key"],
                header_name=auth_cfg.get("header_name", "Authorization"),
                prefix=auth_cfg.get("prefix", "Bearer"),
                encoding=auth_cfg.get("encoding"),
                # host_supplied: re-read so a rotated value is seen without an
                # explicit refresh(). Effective for live-resolving secret
                # providers (env / overlay); backends that snapshot at init
                # (AWS/GCP/Vault) still need the provider recreated.
                cache=not bool(auth_cfg.get("host_supplied")),
            )

        if provider_type == "apikey_query":
            return ApiKeyQueryAuthProvider(
                secret_provider=sp,
                secret_key=auth_cfg["secret_key"],
                name=auth_cfg["name"],
            )

        if provider_type == "oauth2":
            refresh_token_secret = auth_cfg.get("refresh_token_secret")
            on_rotated = None
            if auth_cfg.get("grant_method") == "refresh_token" and refresh_token_secret:
                on_rotated = _make_refresh_token_rotation_callback(
                    connector_id=connector_id,
                    tenant_id=tenant_id,
                    config_name=config_name,
                    refresh_token_secret=refresh_token_secret,
                )
            return OAuth2AuthProvider(
                secret_provider=sp,
                grant_method=auth_cfg.get("grant_method", "private_key_jwt"),
                token_url_secret=auth_cfg["token_url_secret"],
                client_id_secret=auth_cfg["client_id_secret"],
                algorithm=auth_cfg.get("algorithm", "RS384"),
                private_key_secret=auth_cfg.get("private_key_secret"),
                kid_secret=auth_cfg.get("kid_secret"),
                client_secret_secret=auth_cfg.get("client_secret_secret"),
                refresh_token_secret=refresh_token_secret,
                scopes=auth_cfg.get("scopes"),
                scopes_secret=auth_cfg.get("scopes_secret"),
                extra_content_type_headers=auth_cfg.get("extra_headers"),
                buffer_secs=int(auth_cfg.get("buffer_secs", 60)),
                jwt_ttl_secs=int(auth_cfg.get("jwt_ttl_secs", 300)),
                on_refresh_token_rotated=on_rotated,
            )

        if provider_type == "service_account":
            if "sa_json_secret" not in auth_cfg:
                raise ValueError(
                    f"google_drive auth provider 'service_account' requires "
                    f"'sa_json_secret' in the config auth block "
                    f"(connector={connector_id!r})"
                )
            return ServiceAccountAuthProvider(
                secret_provider=sp,
                sa_json_secret=auth_cfg["sa_json_secret"],
                scopes=auth_cfg.get("scopes"),
                # Google Drive is a REST connector: it sends the token as an Authorization header.
                bearer_header=True,
            )

        if provider_type == "upstream_bearer":
            # Credential relay: require allowlist AND provider config (fail closed).
            allowlist = _upstream_bearer_allowlist()
            if connector_id not in allowlist:
                raise ValueError(
                    f"connector {connector_id!r} sets auth.provider=upstream_bearer but is "
                    f"not in {_UPSTREAM_BEARER_ALLOWLIST_ENV} — credential relay requires "
                    f"explicit opt-in via both connectors.yaml AND "
                    f"{_UPSTREAM_BEARER_ALLOWLIST_ENV} (comma-separated connector ids); "
                    "neither alone is sufficient. This is not something to silently work "
                    "around — confirm relaying the caller's own token to this connector's "
                    "API is actually intended before adding it to the allowlist."
                )
            logger.info(
                "upstream_bearer passthrough enabled for connector (allowlisted)",
                extra={"connector_id": connector_id},
            )

            from node_wire_runtime.auth.base import AuthProvider, get_upstream_bearer

            class _UpstreamBearerProvider(AuthProvider):  # type: ignore[misc]
                per_request_credentials = True

                async def get_headers(self) -> dict:
                    token = get_upstream_bearer()
                    if not token:
                        raise RuntimeError("Upstream bearer token required")
                    logger.info(
                        "upstream_bearer credential relayed",
                        extra={"connector_id": connector_id},
                    )
                    return {"Authorization": f"Bearer {token}"}

                async def get_client_credentials(self):  # type: ignore[override]
                    from google.oauth2.credentials import Credentials  # type: ignore[import]

                    token = get_upstream_bearer()
                    if not token:
                        return None
                    logger.info(
                        "upstream_bearer credential relayed",
                        extra={"connector_id": connector_id},
                    )
                    return Credentials(token=token)

            return _UpstreamBearerProvider()

        if provider_type == "static_credentials":
            # SMTP-style: returns (username, password) tuple via get_client_credentials().
            # We use a lightweight wrapper around StaticTokenAuthProvider pair.
            username_secret = auth_cfg.get("username_secret", "SMTP_USERNAME")
            password_secret = auth_cfg.get("password_secret", "SMTP_PASSWORD")
            from node_wire_runtime.auth.base import AuthProvider

            creds_sp = sp

            class _SmtpCredentialsProvider(AuthProvider):  # type: ignore[misc]
                async def get_headers(self) -> dict:
                    return {}

                async def get_client_credentials(self):  # type: ignore[override]
                    return (
                        creds_sp.get_secret(username_secret),
                        creds_sp.get_secret(password_secret),
                    )

            return _SmtpCredentialsProvider()

        raise ValueError(
            f"Unknown auth provider type {provider_type!r} for connector {connector_id!r}"
        )

    def _instantiate(self, record: ConfigRecord) -> BaseConnector:
        """Build an invoke instance from a resolved config record. I/O-free:
        secrets and tokens resolve lazily on first :meth:`BaseConnector.run`."""
        connector_cls = get_connector_registry().get(record.connector_id)
        if connector_cls is None:
            raise ConnectorNotLoadedError(
                f"Connector {record.connector_id!r} has a config but is not registered "
                "(filtered by NW_ALLOWED_CONNECTORS or not installed)"
            )

        # Simplified: the __default__ tenant keeps the plain (legacy) secret names
        # so existing single-tenant env vars (e.g. EPIC_FHIR_BASE_URL) keep working.
        # Named tenants are scoped to NW_{TENANT}_{CONNECTOR}_{CONFIG}_{KEY}.
        # Both paths refuse a reference that is not this connector's logical name.
        if record.tenant_id == DEFAULT_TENANT:
            inner: SecretProvider = self._secret_provider
        else:
            inner = TenantSecretProvider(
                self._secret_provider,
                record.tenant_id,
                record.connector_id,
                config_name=record.name,
                name_is_shared=partial(
                    self._secret_name_is_shared,
                    (record.tenant_id, record.connector_id, record.name),
                ),
            )
        scoped = _LogicalSecretProvider(inner, record.connector_id)

        auth_provider = self._build_auth_provider(
            record.connector_id,
            record.raw,
            secret_provider=scoped,
            tenant_id=record.tenant_id,
            config_name=record.name,
        )
        auth_providers = self._build_extra_auth_providers(
            record.connector_id,
            record.raw,
            secret_provider=scoped,
            tenant_id=record.tenant_id,
            config_name=record.name,
        )
        from node_wire_runtime.rest import RestConnector

        kwargs: dict[str, Any] = {
            "secret_provider": scoped,
            "auth_provider": auth_provider,
            "config": record.raw.get("config", {}),
            "policy_hook": self._policy_hook,
            "tenant_id": record.tenant_id,
            "config_name": record.name,
        }
        if auth_providers:
            kwargs["auth_providers"] = auth_providers
        # connectors.yaml bootstraps `base_url` into the doc's `config` block; documents
        # pushed at runtime may carry it top-level. Top-level wins when both are set.
        base_url = record.raw.get("base_url") or (record.raw.get("config") or {}).get("base_url")
        if issubclass(connector_cls, RestConnector) and base_url:
            kwargs["base_url"] = base_url
        # `headers` follows the same rule as `base_url`.
        headers = record.raw.get("headers") or (record.raw.get("config") or {}).get("headers")
        if issubclass(connector_cls, RestConnector) and headers:
            kwargs["headers"] = headers
        return connector_cls(**kwargs)

    def _secret_name_is_shared(
        self, mine: Tuple[str, str, str], full_name: str, logical_key: str
    ) -> bool:
        """Does another tenant config resolve ``full_name`` for any of its secrets?"""
        return any(
            tenant_scoped_secret_key(tenant_id, cid, key, config_name=name) == full_name
            for tenant_id, cid, name in self._store.scopes()
            if (tenant_id, cid, name) != mine and tenant_id != DEFAULT_TENANT
            for key in {logical_key, *logical_secret_names(cid)}
        )

    async def get(
        self,
        connector_id: str,
        *,
        tenant_id: Optional[str] = None,
        config_name: Optional[str] = None,
        action: Optional[str] = None,
    ) -> BaseConnector:
        """Resolve (and cache) the connector instance for a tenant/config.

        Fail-closed: raises :class:`ConfigNotFoundError` when the scope has no
        config or ``config_name`` is unknown (bindings map both to 403). Also
        callable directly by the embedding application (no binding required).

        Omit ``tenant_id`` (or pass blank) to resolve ``__default__`` — never
        the current HTTP/MCP request tenant; hosts must pass the resolved id.
        """
        self._loop = asyncio.get_running_loop()

        if tenant_id is None or (isinstance(tenant_id, str) and not tenant_id.strip()):
            tenant_id = DEFAULT_TENANT
        else:
            tenant_id = tenant_id.strip()

        # Existence IS entitlement; resolve to the concrete default name first so
        # default and explicit callers share one instance.
        record = self._store.resolve(tenant_id, connector_id, config_name)
        key = (tenant_id, connector_id, record.name)

        with self._instances_guard:
            inst = self._instances.get(key)
            if inst is not None:
                self._instances.move_to_end(key)
                return inst

        lock = self._lock_for(key)
        async with lock:
            with self._instances_guard:
                inst = self._instances.get(key)
                if inst is not None:
                    self._instances.move_to_end(key)
                    return inst
                inst = self._instantiate(record)
                self._instances[key] = inst
                self._evict_if_needed()
                return inst

    def register_connector(self, connector_id: str) -> None:
        """Load a connector into this running process (hot-load a newly generated one).

        Imports its ``node_wire_<id>.logic`` module (registering the class and its error map),
        adds it to this process's ``NW_ALLOWED_CONNECTORS`` set, and reads its entry from
        ``connectors.yaml`` (enabled, ``exposed_via``, settings) so it bootstraps a ``__default__``
        config like the connectors loaded at startup. Tenants get no config: they add one.

        Bindings that built routes or tool lists at startup (REST routes, ``/docs``) only see
        it after a restart. Raises ``ValueError`` for an invalid id, ``LookupError`` when the
        connector has no ``connectors.yaml`` entry, ``ImportError`` when its package is missing.
        """
        import importlib
        import sys

        if not re.fullmatch(r"[a-z][a-z0-9_]*", connector_id or ""):
            raise ValueError(f"invalid connector id {connector_id!r}")
        allowed = {
            x.strip() for x in os.environ.get("NW_ALLOWED_CONNECTORS", "").split(",") if x.strip()
        }
        if connector_id not in allowed:
            allowed.add(connector_id)
            os.environ["NW_ALLOWED_CONNECTORS"] = ",".join(sorted(allowed))
        module = f"node_wire_{connector_id}.logic"
        importlib.invalidate_caches()
        if module in sys.modules:
            importlib.reload(sys.modules[module])
        else:
            importlib.import_module(module)
        if connector_id not in get_connector_registry():
            raise ImportError(f"{module} did not register connector {connector_id!r}")

        with open(self._config_path, "r", encoding="utf-8") as f:
            raw = _resolve_env_vars(yaml.safe_load(f) or {})
        cfg = (raw.get("connectors") or {}).get(connector_id)
        if cfg is None:
            raise LookupError(f"{connector_id!r} has no entry in {self._config_path}")
        cfg_raw: Dict[str, Any] = dict(cfg)
        exposed_via = list(cfg.get("exposed_via", []))
        self._configs[connector_id] = ConnectorConfig(
            id=connector_id,
            enabled=bool(cfg.get("enabled", False)),
            exposed_via=exposed_via,
            raw=cfg_raw,
        )
        bootstrap = os.environ.get("NW_CONFIG_BOOTSTRAP_YAML", "true").strip().lower()
        if (
            self._configs[connector_id].enabled
            and bootstrap not in ("0", "false", "no")
            and not _skip_unresolved_bootstrap(connector_id, cfg_raw)
        ):
            doc: Dict[str, Any] = {
                "name": "default",
                "default": True,
                "config": {
                    k: v
                    for k, v in cfg_raw.items()
                    if k not in ("enabled", "exposed_via", "auth", "auth_schemes")
                },
                "auth": cfg_raw.get("auth", {}),
                "auth_schemes": cfg_raw.get("auth_schemes", {}),
                "exposed_via": exposed_via,
            }
            store = self._store
            if store.get(DEFAULT_TENANT, connector_id, "default") is None:
                store.create(DEFAULT_TENANT, connector_id, doc)
            else:
                store.update(DEFAULT_TENANT, connector_id, "default", doc)
        logger.info("Connector registered at runtime", extra={"connector_id": connector_id})

    def is_exposed(self, connector_id: str, protocol: str) -> bool:
        """Whether ``connector_id`` may be reached over ``protocol``.

        YAML connectors honour their ``exposed_via`` list; connectors pushed only
        via the runtime API (no YAML metadata) are exposed on all protocols.
        """
        cfg = self._configs.get(connector_id)
        if cfg is None:
            return True
        return protocol in cfg.exposed_via

    def config_template(self, connector_id: str) -> Dict[str, Dict[str, Any]]:
        """The connector's YAML settings as a tenant config doc: ``{"config", "auth", "auth_schemes"}``.

        ``auth`` is the YAML auth block and ``auth_schemes`` its named extra schemes (secret
        *names* only, never values: ``connectors.yaml`` holds no secrets). ``config`` is every
        other setting, minus the YAML gating keys. Empty for a connector with no YAML entry.
        """
        cfg = self._configs.get(connector_id)
        if cfg is None:
            return {"config": {}, "auth": {}, "auth_schemes": {}}
        raw = dict(cfg.raw)
        auth = raw.pop("auth", None) or {}
        auth_schemes = raw.pop("auth_schemes", None) or {}
        for key in ("enabled", "exposed_via"):
            raw.pop(key, None)
        return {"config": raw, "auth": auth, "auth_schemes": auth_schemes}

    def _lock_for(self, key: Tuple[str, str, str]) -> asyncio.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[key] = lock
            return lock

    def _drop_lock(self, key: Tuple[str, str, str]) -> None:
        """Forget the per-key lock once its instance is gone, so ``_locks`` stays
        bounded like ``_instances``. A held lock is kept; dropping a lock is safe
        anyway because the existence check and instantiation in :meth:`get` run
        under ``_instances_guard``."""
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is not None and not lock.locked():
                del self._locks[key]

    def _evict_if_needed(self) -> None:
        while len(self._instances) > self._max_instances:
            key, old = self._instances.popitem(last=False)
            self._drop_lock(key)
            self._schedule_aclose(old)

    def invalidate_configs(self, tenant_id: str, connector_id: str, names: List[str]) -> None:
        """Drop cached instances for the given config names and schedule teardown.

        Called synchronously by the store on every mutating write; may run on a
        non-loop thread (store writes are plain sync Python)."""
        with self._instances_guard:
            for name in names:
                key = (tenant_id, connector_id, name)
                old = self._instances.pop(key, None)
                self._drop_lock(key)
                if old is not None:
                    self._schedule_aclose(old)

    def _schedule_aclose(self, inst: BaseConnector) -> None:
        aclose = getattr(inst, "aclose", None)
        if aclose is None:
            return  # connectors without async cleanup: nothing to do

        async def _safe_aclose() -> None:
            try:
                await aclose()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error during connector aclose: %s", exc)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None:
            loop.create_task(_safe_aclose())
        elif self._loop is not None and self._loop.is_running():
            running_loop = self._loop
            running_loop.call_soon_threadsafe(lambda: running_loop.create_task(_safe_aclose()))
        # else: no running loop known; the instance is dropped without aclose.

    def _default_instance(self, connector_id: str) -> Optional[BaseConnector]:
        """Return (and cache) the ``__default__`` instance for a connector.

        Shares :attr:`_instances` with the async :meth:`get`, so enumeration and
        the default-tenant invoke path resolve the SAME object. Sync:
        only invoked at import/enumeration and by the default-tenant fast path.
        """
        try:
            record = self._store.resolve(DEFAULT_TENANT, connector_id, None)
        except ConfigNotFoundError:
            return None
        key = (DEFAULT_TENANT, connector_id, record.name)
        with self._instances_guard:
            inst = self._instances.get(key)
            if inst is None:
                inst = self._instantiate(record)
                self._instances[key] = inst
            else:
                self._instances.move_to_end(key)
            return inst

    def get_for_protocol(
        self, connector_id: str, protocol: str, action: Optional[str] = None
    ) -> Optional[BaseConnector]:
        """Sync accessor for the default-tenant instance (playground/enumeration).

        Returns the SAME instance the async :meth:`get` returns for ``__default__``.
        Header-based tenancy still goes through :meth:`get`.
        """
        cfg = self._configs.get(connector_id)
        if cfg is None or not cfg.enabled:
            return None
        if protocol not in cfg.exposed_via:
            return None
        return self._default_instance(connector_id)

    def enabled_ids(self, protocol: str) -> List[str]:
        """Ids enabled in YAML, exposed on ``protocol`` and registered, configured or not.

        Unlike :meth:`list_for_protocol` this includes connectors with no ``__default__``
        config yet (e.g. a required ``${VAR}`` was unset), so a UI can offer to set one up.
        """
        registry = get_connector_registry()
        return [
            cid
            for cid, cfg in self._configs.items()
            if cfg.enabled and protocol in cfg.exposed_via and cid in registry
        ]

    def list_for_protocol(self, protocol: str) -> List[BaseConnector]:
        result: List[BaseConnector] = []
        for connector_id, cfg in self._configs.items():
            if not cfg.enabled or protocol not in cfg.exposed_via:
                continue
            if connector_id not in get_connector_registry():
                continue
            inst = self._default_instance(connector_id)
            if inst is not None:
                result.append(inst)
        return result
