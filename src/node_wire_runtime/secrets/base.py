#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any, Callable, Mapping


class SecretNotFoundError(KeyError):
    """The requested key does not exist in this provider."""


class TenantSecretNotFoundError(SecretNotFoundError):
    """A tenant-scoped secret is absent. Strict: never falls back to a shared value."""


class SecretProviderError(RuntimeError):
    """The provider itself failed (auth, network, config). Do not swallow."""


class SecretProvider(ABC):
    """
    Abstract port for secret resolution.

    Implementations may use environment variables, a cloud secrets manager,
    or any other secure storage backend.
    """

    #: True when ``get_secret`` does network I/O per call (e.g. Azure Key Vault), so
    #: async callers run it in a worker thread. In-memory providers leave it False.
    blocking_io: bool = False

    @abstractmethod
    def get_secret(self, key: str) -> str:
        """Return the secret value for the given key, or raise SecretNotFoundError."""
        raise NotImplementedError


class SecretStore(ABC):
    """Writable port: the durable home of tenant secrets, kept as one nested document.

    The document is ``{tenant: {connector: {config_name: {logical_key: value}}}}``.
    Simplified: whole-document ``load``/``save`` rather than per-key CRUD; a cloud backend maps
    it to a single JSON bundle.
    """

    @abstractmethod
    def load(self) -> dict[str, Any]:
        """Return the stored document (``{}`` when nothing was stored yet)."""
        raise NotImplementedError

    @abstractmethod
    def save(self, data: Mapping[str, Any]) -> None:
        """Replace the stored document. Must be durable before returning."""
        raise NotImplementedError


class EnvSecretProvider(SecretProvider):
    """SecretProvider backed by environment variables.

    Strips surrounding whitespace and quotes from values.
    Tries the key as-is, then uppercased.
    Raises :class:`SecretNotFoundError` if the key is absent (fail-closed).

    Set ``NW_ENV_SECRET_LEGACY_EMPTY=true`` to restore legacy behaviour of returning
    ``""`` when a variable is missing (not recommended for production).
    """

    def __init__(self, *, legacy_empty_on_missing: bool | None = None) -> None:
        self._env = os.environ
        if legacy_empty_on_missing is None:
            legacy_empty_on_missing = os.environ.get("NW_ENV_SECRET_LEGACY_EMPTY", "").lower() in (
                "1",
                "true",
                "yes",
            )
        self._legacy_empty_on_missing = legacy_empty_on_missing

    def get_secret(self, key: str) -> str:
        val = self._env.get(key)
        if val is not None:
            return val.strip(" '\"")
        val = self._env.get(key.upper())
        if val is not None:
            return val.strip(" '\"")
        if self._legacy_empty_on_missing:
            return ""
        raise SecretNotFoundError(key)


def _sanitize_secret_segment(segment: str) -> str:
    """Uppercase and replace every non-alphanumeric char with ``_`` for env names."""
    return "".join(ch if ch.isalnum() else "_" for ch in segment).upper()


def tenant_scoped_secret_key(
    tenant_id: str,
    connector_id: str,
    logical_key: str,
    *,
    config_name: str | None = None,
) -> str:
    """Build ``NW_{TENANT}_{CONNECTOR}_{KEY}`` or ``NW_{TENANT}_{CONNECTOR}_{CONFIG}_{KEY}``.

    When ``config_name`` is set (named multitenant configs), secrets are isolated
    per config. Omit ``config_name`` for legacy tenant+connector scoping.
    """
    parts = [
        "NW",
        _sanitize_secret_segment(tenant_id),
        _sanitize_secret_segment(connector_id),
    ]
    if config_name is not None and str(config_name).strip():
        parts.append(_sanitize_secret_segment(str(config_name).strip()))
    parts.append(_sanitize_secret_segment(logical_key))
    return "_".join(parts)


class OverlaySecretProvider(SecretProvider):
    """In-memory secret map checked before env (tenant credentials overlay).

    Tenant secrets are kept by their exact ``(tenant, connector, config, key)``
    (:meth:`set_scoped`): the flat :func:`tenant_scoped_secret_key` name is not unique
    (``acme-eu`` and ``acme_eu`` spell the same one). :meth:`set_secret` keeps plain names.
    Process-wide singleton via :meth:`instance`.
    """

    _instance: "OverlaySecretProvider | None" = None

    def __init__(self) -> None:
        self._data: dict[str, str] = {}
        self._scoped: dict[tuple[str, str, str, str], str] = {}
        # flat name -> the exact entries that spell it
        self._by_name: dict[str, set[tuple[str, str, str, str]]] = {}

    @classmethod
    def instance(cls) -> "OverlaySecretProvider":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @staticmethod
    def _entry(
        tenant_id: str, connector_id: str, logical_key: str, config_name: str | None
    ) -> tuple[str, str, str, str]:
        return (
            tenant_id,
            connector_id,
            (config_name or "").strip(),
            _sanitize_secret_segment(logical_key),
        )

    @staticmethod
    def _flat(entry: tuple[str, str, str, str]) -> str:
        tenant_id, connector_id, config_name, logical_key = entry
        return tenant_scoped_secret_key(
            tenant_id, connector_id, logical_key, config_name=config_name
        )

    def set_scoped(
        self,
        tenant_id: str,
        connector_id: str,
        logical_key: str,
        value: str,
        *,
        config_name: str | None = None,
    ) -> None:
        entry = self._entry(tenant_id, connector_id, logical_key, config_name)
        self._scoped[entry] = str(value)
        self._by_name.setdefault(self._flat(entry), set()).add(entry)

    def get_scoped(
        self,
        tenant_id: str,
        connector_id: str,
        logical_key: str,
        *,
        config_name: str | None = None,
    ) -> str | None:
        return self._scoped.get(self._entry(tenant_id, connector_id, logical_key, config_name))

    def unset_scoped(
        self, tenant_id: str, connector_id: str, *, config_name: str | None = None
    ) -> None:
        """Drop one config's secrets, or all of a connector's when ``config_name`` is None."""
        for entry in list(self._scoped):
            if entry[:2] != (tenant_id, connector_id):
                continue
            if config_name is None or entry[2] == config_name.strip():
                del self._scoped[entry]
                self._by_name[self._flat(entry)].discard(entry)

    def replace_scoped(self, entries: Mapping[tuple[str, str, str, str], str]) -> None:
        """Replace everything with ``{(tenant, connector, config, key): value}``."""
        fresh = OverlaySecretProvider()
        for (tenant_id, connector_id, config_name, logical_key), value in entries.items():
            fresh.set_scoped(tenant_id, connector_id, logical_key, value, config_name=config_name)
        self._data, self._scoped, self._by_name = fresh._data, fresh._scoped, fresh._by_name

    def claimed_elsewhere(self, name: str, scope: tuple[str, str, str]) -> bool:
        """True when a saved secret of another (tenant, connector, config) spells ``name``."""
        return any(entry[:3] != scope for entry in tuple(self._by_name.get(name, ())))

    def get_secret(self, key: str) -> str:
        val = self._data.get(key)
        if val is not None:
            return val
        val = self._data.get(key.upper())
        if val is not None:
            return val
        # By flat name, only when one scope spells it.
        entries = tuple(self._by_name.get(key) or self._by_name.get(key.upper()) or ())
        if len(entries) == 1:
            return self._scoped[entries[0]]
        raise SecretNotFoundError(key)

    def set_secret(self, key: str, value: str) -> None:
        self._data[key] = value

    def unset(self, key: str) -> None:
        """Remove a single key, if present. No-op if absent — callers never need to
        check existence first."""
        self._data.pop(key, None)

    def set_many(self, mapping: dict[str, str]) -> None:
        for k, v in mapping.items():
            self._data[str(k)] = str(v)

    def clear(self) -> None:
        self._data.clear()
        self._scoped.clear()
        self._by_name.clear()

    def replace_all(self, mapping: dict[str, str]) -> None:
        self.clear()
        self._data = {str(k): str(v) for k, v in mapping.items()}

    def export(self) -> dict[str, str]:
        """Flat view, for inspection (tenant secrets sharing a name collapse into one)."""
        scoped = {self._flat(e): v for e, v in list(self._scoped.items())}
        return {**scoped, **self._data}

    def logical_keys_for(
        self,
        tenant_id: str,
        connector_id: str,
        *,
        config_name: str | None = None,
    ) -> list[str]:
        """Return logical key names present for this tenant/connector[/config] scope."""
        parts = [
            "NW",
            _sanitize_secret_segment(tenant_id),
            _sanitize_secret_segment(connector_id),
        ]
        if config_name is not None and str(config_name).strip():
            parts.append(_sanitize_secret_segment(str(config_name).strip()))
        prefix = "_".join(parts) + "_"
        out: list[str] = []
        for full in self.export():
            if not full.startswith(prefix):
                continue
            logical = full[len(prefix) :]
            if logical:
                out.append(logical)
        return sorted(out)


class TenantSecretProvider(SecretProvider):
    """Scopes secret lookups to ``{tenant}/{connector}[/{config}]/{key}``.

    Delegates to an inner :class:`SecretProvider`, translating the logical path to
    ``NW_{TENANT}_{CONNECTOR}_{KEY}`` or ``NW_{TENANT}_{CONNECTOR}_{CONFIG}_{KEY}``.
    Strict: a missing secret raises :class:`TenantSecretNotFoundError`.

    ``key`` is the bare logical name carried by a config's reference field
    (e.g. ``GOOGLE_DRIVE_SA_JSON``).
    """

    def __init__(
        self,
        inner: SecretProvider,
        tenant_id: str,
        connector_id: str,
        *,
        config_name: str | None = None,
        name_is_shared: Callable[[str, str], bool] | None = None,
    ) -> None:
        self._inner = inner
        # (flat name, logical key) -> does another config spell it too?
        self._name_is_shared = name_is_shared
        self._tenant_id = tenant_id
        self._connector_id = connector_id
        self._config_name = (config_name or "").strip() or None

    @property
    def blocking_io(self) -> bool:  # type: ignore[override]
        return getattr(self._inner, "blocking_io", False)

    def _scoped_key(self, key: str) -> str:
        return tenant_scoped_secret_key(
            self._tenant_id,
            self._connector_id,
            key,
            config_name=self._config_name,
        )

    def get_secret(self, key: str) -> str:
        overlay = OverlaySecretProvider.instance()
        saved = overlay.get_scoped(
            self._tenant_id, self._connector_id, key, config_name=self._config_name
        )
        if saved is not None:
            return saved
        scoped = self._scoped_key(key)
        scope = f"{self._tenant_id}/{self._connector_id}"
        if self._config_name:
            scope = f"{scope}/{self._config_name}"
        # Env and cloud backends only know the flat name: never read one that two configs spell.
        mine = (self._tenant_id, self._connector_id, self._config_name or "")
        if overlay.claimed_elsewhere(scoped, mine) or (
            self._name_is_shared is not None and self._name_is_shared(scoped, key)
        ):
            raise TenantSecretNotFoundError(
                f"tenant secret not found: {scope}/{key}. The name {scoped!r} also belongs to "
                "another config, so it isn't read; save this secret through the API instead"
            )
        try:
            return self._inner.get_secret(scoped)
        except SecretNotFoundError as exc:
            raise TenantSecretNotFoundError(
                f"tenant secret not found: {scope}/{key} (resolved key {scoped!r})"
            ) from exc
