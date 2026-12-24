#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Header-based tenancy and runtime config API (config store, factory, identity)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Literal
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import BaseModel

from bindings.factory import ConnectorFactory
from bindings.grpc_server.auth import verify_grpc_token_and_identity
from bindings.rest_api.app import app, get_factory
from bindings.rest_api.auth import verify_rest_token_and_identity
from node_wire_runtime import BaseConnector, sdk_action
from node_wire_runtime.caller_identity import (
    api_key_registry_claims,
    hash_api_key,
    load_api_key_registry,
)
from node_wire_runtime.config_store import (
    DEFAULT_TENANT,
    ConfigNameConflictError,
    ConfigNotFoundError,
    ConnectorConfigStore,
    DefaultDeletionError,
    redact,
)
from node_wire_runtime.identity import (
    MissingTenantError,
    TenantIdentityMismatchError,
    TenantMismatchError,
    TenantRejectedError,
    check_tenancy_config,
    effective_run_tenant_id,
    is_multitenancy_enabled,
    normalize_tenant_id,
    resolve_config_name,
    resolve_tenant_id,
    tenant_from_headers,
    tenants_equivalent,
)
from node_wire_runtime.models import ConnectorResponse, ErrorCategory
from node_wire_runtime.secrets import (
    EnvSecretProvider,
    TenantSecretNotFoundError,
    TenantSecretProvider,
)
from tests.jwt_test_helpers import mint_test_jwt

# --------------------------------------------------------------------------- #
# Config store lifecycle
# --------------------------------------------------------------------------- #


def _doc(name: str, default: bool | None = None, **config):
    d: dict = {"name": name, "config": config}
    if default is not None:
        d["default"] = default
    return d


def test_init_first_is_default_when_none_marked():
    store = ConnectorConfigStore()
    store.init({"acme": {"slack": [_doc("a"), _doc("b")]}})
    assert store.resolve("acme", "slack", None).name == "a"


def test_init_honours_explicit_default():
    store = ConnectorConfigStore()
    store.init({"acme": {"slack": [_doc("a"), _doc("b", default=True)]}})
    assert store.resolve("acme", "slack", None).name == "b"


def test_init_rejects_two_defaults():
    store = ConnectorConfigStore()
    with pytest.raises(Exception):
        store.init({"acme": {"slack": [_doc("a", default=True), _doc("b", default=True)]}})


def test_create_first_config_auto_defaults():
    store = ConnectorConfigStore()
    rec = store.create("acme", "slack", _doc("only"))
    assert rec.default is True
    assert store.resolve("acme", "slack", None).name == "only"


def test_create_duplicate_name_conflicts():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    with pytest.raises(ConfigNameConflictError):
        store.create("acme", "slack", _doc("a"))


def test_delete_default_with_siblings_requires_new_default():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    store.create("acme", "slack", _doc("b"))
    with pytest.raises(DefaultDeletionError):
        store.delete("acme", "slack", "a")  # 'a' is default, 'b' remains


def test_delete_default_moves_flag_with_new_default():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    store.create("acme", "slack", _doc("b"))
    store.delete("acme", "slack", "a", new_default="b")
    assert store.resolve("acme", "slack", None).name == "b"


def test_delete_last_config_removes_scope():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    store.delete("acme", "slack", "a")  # last config: allowed without new_default
    assert store.has_config("acme", "slack") is False
    with pytest.raises(ConfigNotFoundError):
        store.resolve("acme", "slack", None)


def test_update_name_is_immutable():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    with pytest.raises(Exception):
        store.update("acme", "slack", "a", _doc("renamed"))


def test_set_default_moves_exactly_one_flag():
    store = ConnectorConfigStore()
    store.create("acme", "slack", _doc("a"))
    store.create("acme", "slack", _doc("b"))
    store.set_default("acme", "slack", "b")
    docs = {d["name"]: d["default"] for d in store.list("acme", "slack")}
    assert docs == {"a": False, "b": True}


def test_redaction_masks_inline_values_on_read():
    store = ConnectorConfigStore()
    store.create(
        "acme",
        "slack",
        {
            "name": "a",
            "auth": {"provider": "static_token", "token_value": "xoxb-secret"},
        },
    )
    got = store.get("acme", "slack", "a")
    assert got["auth"]["token_value"] != "xoxb-secret"
    # The internal resolve path still sees the real value.
    assert store.resolve("acme", "slack", "a").raw["auth"]["token_value"] == "xoxb-secret"


def test_redact_passes_references_through():
    out = redact({"auth": {"secret_key": "announcement_token", "password": "p"}})
    assert out["auth"]["secret_key"] == "announcement_token"
    assert out["auth"]["password"] != "p"


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #


def test_tenant_from_headers_case_insensitive():
    assert tenant_from_headers({"X-Tenant-ID": "acme"}) == "acme"
    assert tenant_from_headers({"x-tenant-id": "acme"}) == "acme"


def test_normalize_tenant_id_blank_is_none():
    assert normalize_tenant_id(None) is None
    assert normalize_tenant_id("") is None
    assert normalize_tenant_id("   ") is None
    assert normalize_tenant_id(" acme ") == "acme"


def test_tenants_equivalent_default_and_none():
    assert tenants_equivalent(None, "__default__") is True
    assert tenants_equivalent("__default__", None) is True
    assert tenants_equivalent("acme", "acme") is True
    assert tenants_equivalent("acme", "globex") is False


def test_effective_run_tenant_id_pinned_omit_uses_pin():
    effective, err = effective_run_tenant_id(pinned="acme", caller=None)
    assert err is None
    assert effective == "acme"


def test_effective_run_tenant_id_pinned_mismatch():
    effective, err = effective_run_tenant_id(pinned="acme", caller="globex")
    assert effective is None
    assert isinstance(err, TenantMismatchError)
    assert err.pinned == "acme"
    assert err.requested == "globex"


def test_missing_header_resolves_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    assert resolve_tenant_id(headers={}) == "__default__"
    assert resolve_tenant_id(headers={"X-Tenant-ID": "  "}) == "__default__"


def test_header_override_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("node_wire_runtime.identity.TENANT_HEADER", "x-org-id")
    assert tenant_from_headers({"X-Org-ID": "globex"}) == "globex"


def test_jwt_fallback_when_no_header(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    ident = MagicMock()
    ident.tenant_id = "t-1"
    assert resolve_tenant_id(headers={}, jwt_identity=ident) == "t-1"


def test_jwt_wins_over_header(monkeypatch: pytest.MonkeyPatch):
    """JWT tenant claim is authoritative — a caller can't select a different
    tenant just by sending a header (H-1, 2026-09-01 security review)."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    ident = MagicMock()
    ident.tenant_id = "t-1"
    assert resolve_tenant_id(headers={"X-Tenant-ID": "t-1"}, jwt_identity=ident) == "t-1"


def test_conflicting_header_and_jwt_tenant_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    ident = MagicMock()
    ident.tenant_id = "t-1"
    with pytest.raises(TenantIdentityMismatchError, match="acme.*t-1|t-1.*acme"):
        resolve_tenant_id(headers={"X-Tenant-ID": "acme"}, jwt_identity=ident)


def test_jwt_default_tenant_claim_is_rejected(monkeypatch: pytest.MonkeyPatch):
    """``__default__`` is operator-only: a token cannot claim it either."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    ident = MagicMock()
    ident.tenant_id = "__default__"
    with pytest.raises(TenantRejectedError, match="operator-only"):
        resolve_tenant_id(headers={}, jwt_identity=ident)


def test_env_pin_wins_over_everything(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    ident = MagicMock()
    ident.tenant_id = "t-1"
    assert (
        resolve_tenant_id(
            headers={"X-Tenant-ID": "acme"}, jwt_identity=ident, env_pin="stdio-tenant"
        )
        == "stdio-tenant"
    )


# --------------------------------------------------------------------------- #
# TenantSecretProvider
# --------------------------------------------------------------------------- #


def test_tenant_secret_provider_env_translation(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_ACME_SLACK_ANNOUNCEMENT_TOKEN", "xoxb-1")
    provider = TenantSecretProvider(EnvSecretProvider(), "acme", "slack")
    assert provider.get_secret("announcement_token") == "xoxb-1"


def test_tenant_secret_provider_with_config_name(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_ACME_SLACK_DEMO_ANNOUNCEMENT_TOKEN", "xoxb-cfg")
    provider = TenantSecretProvider(EnvSecretProvider(), "acme", "slack", config_name="demo")
    assert provider.get_secret("announcement_token") == "xoxb-cfg"


def test_tenant_secret_provider_is_strict(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("NW_ACME_SLACK_MISSING", raising=False)
    provider = TenantSecretProvider(EnvSecretProvider(), "acme", "slack")
    with pytest.raises(TenantSecretNotFoundError):
        provider.get_secret("missing")


# --------------------------------------------------------------------------- #
# Factory: three-part key, default routing, invalidation
# --------------------------------------------------------------------------- #


def _bare_factory(monkeypatch: pytest.MonkeyPatch) -> ConnectorFactory:
    """Factory whose instantiation returns a fresh stub per call (no real connector)."""
    factory = ConnectorFactory()
    monkeypatch.setattr(factory, "_instantiate", lambda record: MagicMock(spec=BaseConnector))
    return factory


async def test_factory_three_part_key_isolates_instances(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init(
        {
            "acme": {"slack": [_doc("internal", default=True), _doc("announce")]},
            "globex": {"slack": [_doc("main")]},
        }
    )
    a1 = await factory.get("slack", tenant_id="acme", config_name="internal")
    a2 = await factory.get("slack", tenant_id="acme", config_name="announce")
    g1 = await factory.get("slack", tenant_id="globex", config_name="main")
    assert a1 is not a2  # two configs of one connector -> distinct instances
    assert a1 is not g1  # two tenants -> distinct instances


async def test_default_and_explicit_share_one_instance(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init({"acme": {"slack": [_doc("internal", default=True), _doc("announce")]}})
    via_default = await factory.get("slack", tenant_id="acme", config_name=None)
    via_name = await factory.get("slack", tenant_id="acme", config_name="internal")
    assert via_default is via_name


async def test_moving_default_reroutes_without_duplicating(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init({"acme": {"slack": [_doc("internal", default=True), _doc("announce")]}})
    first_default = await factory.get("slack", tenant_id="acme")
    factory.store.set_default("acme", "slack", "announce")
    new_default = await factory.get("slack", tenant_id="acme")
    explicit_announce = await factory.get("slack", tenant_id="acme", config_name="announce")
    assert new_default is not first_default
    assert new_default is explicit_announce


async def test_write_invalidates_cached_instance(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init({"acme": {"slack": [_doc("internal", default=True)]}})
    before = await factory.get("slack", tenant_id="acme", config_name="internal")
    factory.store.update("acme", "slack", "internal", _doc("internal", channel="#new"))
    after = await factory.get("slack", tenant_id="acme", config_name="internal")
    assert before is not after  # write evicted the cached instance


async def test_off_loop_write_does_not_raise(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init({"acme": {"slack": [_doc("a", default=True)]}})
    await factory.get("slack", tenant_id="acme", config_name="a")

    errors: list[Exception] = []

    def _mutate() -> None:
        try:
            factory.store.delete("acme", "slack", "a")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=_mutate)
    t.start()
    t.join()
    assert errors == []
    assert factory.store.has_config("acme", "slack") is False


# --------------------------------------------------------------------------- #
# Fail-closed
# --------------------------------------------------------------------------- #


async def test_unconfigured_and_unknown_name_both_raise(monkeypatch: pytest.MonkeyPatch):
    factory = _bare_factory(monkeypatch)
    factory.store.init({"acme": {"slack": [_doc("a", default=True)]}})
    with pytest.raises(ConfigNotFoundError):
        await factory.get("slack", tenant_id="acme", config_name="does-not-exist")
    with pytest.raises(ConfigNotFoundError):
        await factory.get("slack", tenant_id="nobody")


def test_rest_fail_closed_returns_indistinguishable_403(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    mock_factory = MagicMock()
    mock_factory.is_exposed.return_value = True
    mock_factory.get = AsyncMock(side_effect=ConfigNotFoundError("secret internals"))
    app.dependency_overrides[get_factory] = lambda: mock_factory
    try:
        client = TestClient(app)
        unknown_scope = client.post("/connectors/http_generic/request", json={})
        unknown_name = client.post("/connectors/http_generic/request", json={"config_name": "nope"})
    finally:
        app.dependency_overrides.clear()
    assert unknown_scope.status_code == 403
    assert unknown_name.status_code == 403
    # Same body: the internal reason is never leaked, so names cannot be enumerated. Only the
    # trace_id differs, and it is random per call.
    scope_body, name_body = unknown_scope.json(), unknown_name.json()
    scope_trace, name_trace = scope_body.pop("trace_id"), name_body.pop("trace_id")
    assert scope_trace != name_trace
    assert scope_body == name_body
    assert scope_body["error_code"] == "CONFIG_NOT_FOUND"
    assert "secret internals" not in unknown_scope.text


def test_rest_missing_tenant_returns_400_when_multitenancy_enabled(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    mock_factory = MagicMock()
    mock_factory.is_exposed.return_value = True
    mock_factory.get = AsyncMock()
    app.dependency_overrides[get_factory] = lambda: mock_factory
    try:
        client = TestClient(app)
        resp = client.post("/connectors/http_generic/request", json={})
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert "X-Tenant-ID is required" in resp.json()["detail"]
    mock_factory.get.assert_not_called()


# --------------------------------------------------------------------------- #
# Direct integration (no bindings) — the library-framing acceptance test
# --------------------------------------------------------------------------- #


class _EchoIn(BaseModel):
    action: Literal["echo"] = "echo"
    text: str = ""


class _EchoOut(BaseModel):
    text: str = ""
    channel: str = ""


class _EchoConnector(BaseConnector):
    connector_id = "test_echo"
    output_model = _EchoOut

    @sdk_action("echo", requires_auth=False)
    async def echo(self, params: _EchoIn, *, trace_id: str) -> _EchoOut:
        return _EchoOut(text=params.text, channel=self.config.get("channel", ""))


async def test_direct_integration_store_factory_run(monkeypatch: pytest.MonkeyPatch):
    factory = ConnectorFactory()
    factory.store.init(
        {
            "acme": {
                "test_echo": [{"name": "primary", "default": True, "config": {"channel": "#eng"}}]
            }
        }
    )
    connector = await factory.get("test_echo", tenant_id="acme")
    assert connector.config_name == "primary"
    assert connector.tenant_id == "acme"
    assert connector.config == {"channel": "#eng"}

    resp: ConnectorResponse = await connector.run({"action": "echo", "text": "hi"})
    assert resp.success is True
    assert resp.data["text"] == "hi"
    assert resp.data["channel"] == "#eng"  # per-config injection reached the connector

    mismatch: ConnectorResponse = await connector.run(
        {"action": "echo", "text": "nope"}, tenant_id="globex"
    )
    assert mismatch.success is False
    assert mismatch.error_code == "TENANT_MISMATCH"
    assert mismatch.error_category == ErrorCategory.AUTH


async def test_factory_get_none_resolves_default_tenant(monkeypatch: pytest.MonkeyPatch):
    factory = ConnectorFactory()
    factory.store.init(
        {
            "__default__": {
                "test_echo": [{"name": "default", "default": True, "config": {"channel": "d"}}]
            }
        }
    )
    via_omit = await factory.get("test_echo")
    via_none = await factory.get("test_echo", tenant_id=None)
    assert via_omit is via_none
    assert via_omit.tenant_id == "__default__"


class _OuterIn(BaseModel):
    action: Literal["outer"] = "outer"
    text: str = ""


class _PinDelegateConnector(BaseConnector):
    connector_id = "test_pin_delegate"
    output_model = _EchoOut

    @sdk_action("outer", requires_auth=False)
    async def outer(self, params: _OuterIn, *, trace_id: str) -> _EchoOut:
        return await self.call_action("echo", {"action": "echo", "text": params.text})

    @sdk_action("echo", requires_auth=False)
    async def echo(self, params: _EchoIn, *, trace_id: str) -> _EchoOut:
        return _EchoOut(text=params.text, channel=self.config.get("channel", ""))


async def test_call_action_inherits_pinned_tenant(monkeypatch: pytest.MonkeyPatch):
    factory = ConnectorFactory()
    factory.store.init(
        {
            "acme": {
                "test_pin_delegate": [
                    {"name": "primary", "default": True, "config": {"channel": "#deleg"}}
                ]
            }
        }
    )
    connector = await factory.get("test_pin_delegate", tenant_id="acme")
    resp = await connector.run({"action": "outer", "text": "nested"})
    assert resp.success is True
    assert resp.data["text"] == "nested"
    assert resp.data["channel"] == "#deleg"


# --------------------------------------------------------------------------- #
# NW_MULTITENANCY_ENABLED feature flag
# --------------------------------------------------------------------------- #


def test_multitenancy_disabled_by_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("NW_MULTITENANCY_ENABLED", raising=False)
    assert is_multitenancy_enabled() is False


def test_multitenancy_enabled_truthy_values(monkeypatch: pytest.MonkeyPatch):
    for val in ("true", "1", "yes", "on", "True", "YES"):
        monkeypatch.setenv("NW_MULTITENANCY_ENABLED", val)
        assert is_multitenancy_enabled() is True, f"Expected True for {val!r}"


def test_multitenancy_disabled_falsy_values(monkeypatch: pytest.MonkeyPatch):
    for val in ("false", "0", "no", "off", "False"):
        monkeypatch.setenv("NW_MULTITENANCY_ENABLED", val)
        assert is_multitenancy_enabled() is False, f"Expected False for {val!r}"


def test_resolve_tenant_id_disabled_ignores_header(monkeypatch: pytest.MonkeyPatch):
    """When disabled, resolve_tenant_id always returns DEFAULT_TENANT."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    assert resolve_tenant_id(headers={"X-Tenant-ID": "acme"}) == "__default__"


def test_resolve_tenant_id_disabled_ignores_jwt(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    ident = MagicMock()
    ident.tenant_id = "t-1"
    assert resolve_tenant_id(headers={}, jwt_identity=ident) == "__default__"


def test_resolve_tenant_id_disabled_ignores_env_pin(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    assert resolve_tenant_id(env_pin="stdio-tenant") == "__default__"


def test_resolve_tenant_id_enabled_reads_header(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    assert resolve_tenant_id(headers={"X-Tenant-ID": "acme"}) == "acme"


@pytest.mark.parametrize("has_identity", [False, True])
@pytest.mark.parametrize("claim", [None, "acme"])
def test_header_default_tenant_is_rejected_for_every_caller(
    monkeypatch: pytest.MonkeyPatch, has_identity: bool, claim: str | None
):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("NW_TRUSTED_TENANT_HEADER", "true")  # the gateway flag never allows it
    ident = MagicMock(tenant_id=claim) if has_identity else None
    with pytest.raises(TenantRejectedError, match="operator-only"):
        resolve_tenant_id(headers={"X-Tenant-ID": "__default__"}, jwt_identity=ident)


def test_env_pin_may_still_be_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    assert resolve_tenant_id(headers={}, env_pin="__default__") == "__default__"


def test_tenantless_identity_header_needs_trusted_gateway(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.delenv("NW_TRUSTED_TENANT_HEADER", raising=False)
    ident = MagicMock(tenant_id=None)
    with pytest.raises(TenantRejectedError, match="not bound to a tenant"):
        resolve_tenant_id(headers={"X-Tenant-ID": "acme"}, jwt_identity=ident)
    monkeypatch.setenv("NW_TRUSTED_TENANT_HEADER", "true")
    assert resolve_tenant_id(headers={"X-Tenant-ID": "acme"}, jwt_identity=ident) == "acme"
    with pytest.raises(MissingTenantError):
        resolve_tenant_id(headers={}, jwt_identity=ident)


def test_resolve_tenant_id_enabled_missing_raises(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    with pytest.raises(MissingTenantError, match="X-Tenant-ID is required"):
        resolve_tenant_id(headers={})
    with pytest.raises(MissingTenantError):
        resolve_tenant_id(headers={"X-Tenant-ID": "  "})


def test_resolve_tenant_id_enabled_env_pin_wins(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    assert (
        resolve_tenant_id(headers={"X-Tenant-ID": "acme"}, env_pin="stdio-tenant") == "stdio-tenant"
    )


# --------------------------------------------------------------------------- #
# Tenant-bound API keys (NW_API_KEYS_FILE) and startup check
# --------------------------------------------------------------------------- #


def _write_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *keys: tuple[str, str, str]):
    """``keys`` are ``(key_id, secret, tenant)``; only the hash of the secret is stored."""
    entries = [
        {
            "key_id": key_id,
            "hash": hash_api_key(secret),
            "tenant": tenant,
            "scopes": ["mcp:test.scope", "nw:config:read"],
        }
        for key_id, secret, tenant in keys
    ]
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setenv("NW_API_KEYS_FILE", str(path))


@pytest.mark.parametrize("verify", [verify_rest_token_and_identity, verify_grpc_token_and_identity])
def test_registry_key_binds_tenant_for_rest_and_grpc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verify
):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    _write_registry(tmp_path, monkeypatch, ("acme-prod", "acme-secret", "acme"))
    ok, ident = verify("acme-secret", api_key=None, jwt_secret=None)
    assert ok and ident is not None
    assert (ident.principal, ident.tenant_id) == ("acme-prod", "acme")
    assert ident.scopes == ("mcp:test.scope", "nw:config:read")
    with pytest.raises(TenantIdentityMismatchError):
        resolve_tenant_id(headers={"X-Tenant-ID": "beta"}, jwt_identity=ident)
    assert resolve_tenant_id(headers={"X-Tenant-ID": "acme"}, jwt_identity=ident) == "acme"
    assert resolve_tenant_id(headers={}, jwt_identity=ident) == "acme"
    assert verify("wrong", api_key=None, jwt_secret=None) == (False, None)


def test_registry_rejects_default_tenant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_registry(tmp_path, monkeypatch, ("root", "s3cret", "__default__"))
    with pytest.raises(ValueError, match="__default__"):
        load_api_key_registry()


_GOOD_HASH = hash_api_key("secret")
_GOOD_ENTRY = {"key_id": "good", "hash": hash_api_key("other"), "tenant": "acme"}


def _registry_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entries: object) -> None:
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setenv("NW_API_KEYS_FILE", str(path))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"key_id": "k", "hash": _GOOD_HASH}, "'tenant'"),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": ""}, "'tenant'"),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": "   "}, "'tenant'"),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": None}, "'tenant'"),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": 7}, "'tenant'"),
        ({"hash": _GOOD_HASH, "tenant": "acme"}, "'key_id'"),
        ({"key_id": "k", "tenant": "acme"}, "'hash'"),
        ({"key_id": "k", "hash": "", "tenant": "acme"}, "'hash'"),
        ({"key_id": "k", "hash": "not-a-digest", "tenant": "acme"}, "scrypt$<64 hex>"),
        # A plain SHA-256 hex digest (the old format) fails startup instead of never matching.
        ({"key_id": "k", "hash": "a" * 64, "tenant": "acme"}, "no longer accepted"),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": " __default__ "}, "__default__"),
        (
            {"key_id": "k", "hash": _GOOD_HASH, "tenant": "acme", "scopes": "nw:config:read"},
            "'scopes'",
        ),
        ({"key_id": "k", "hash": _GOOD_HASH, "tenant": "acme", "scopes": [1]}, "'scopes'"),
        ("just-a-string", "must be a JSON object"),
        (42, "must be a JSON object"),
    ],
)
def test_registry_rejects_an_invalid_entry_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: object, message: str
):
    _registry_file(tmp_path, monkeypatch, [_GOOD_ENTRY, entry])  # the bad one is entry 1

    with pytest.raises(ValueError, match="entry 1") as exc:
        load_api_key_registry()

    assert message in str(exc.value)
    assert _GOOD_HASH not in str(exc.value)  # never echo a hash


def test_a_blank_tenant_key_never_becomes_a_tenantless_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """With the gateway flag a tenant-less key can pick any tenant by header; refuse it at load."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("NW_TRUSTED_TENANT_HEADER", "true")
    _registry_file(tmp_path, monkeypatch, [{"key_id": "k", "hash": _GOOD_HASH, "tenant": ""}])

    with pytest.raises(ValueError, match="'tenant'"):
        check_tenancy_config(("NW_REST_API_KEY",))
    with pytest.raises(ValueError, match="'tenant'"):
        api_key_registry_claims("secret")  # it can never authenticate


@pytest.mark.parametrize("field", ["hash", "key_id"])
def test_registry_rejects_duplicate_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
):
    other = {"key_id": "second", "hash": hash_api_key("another"), "tenant": "beta"}
    other[field] = _GOOD_ENTRY[field]  # the same key (or id) bound to a second tenant
    _registry_file(tmp_path, monkeypatch, [_GOOD_ENTRY, other])

    with pytest.raises(ValueError, match=f"share the same '{field}'"):
        load_api_key_registry()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, r"cannot read the key registry \(FileNotFoundError\)"),
        ("{not json", r"cannot read the key registry \(JSONDecodeError\)"),
        ('{"key_id": "k"}', "must contain a JSON array"),
    ],
)
def test_registry_file_problems_name_the_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str | None, message: str
):
    path = tmp_path / "keys.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setenv("NW_API_KEYS_FILE", str(path))

    with pytest.raises(ValueError, match=message) as exc:
        load_api_key_registry()

    assert "NW_API_KEYS_FILE" in str(exc.value)


def test_registry_lookup_maps_each_key_to_its_own_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    keys = [(f"key-{i}", f"secret-{i}", f"tenant-{i}") for i in range(50)]
    _write_registry(tmp_path, monkeypatch, *keys)

    for key_id, secret, tenant in keys:
        claims = api_key_registry_claims(secret)
        assert claims is not None
        assert (claims["sub"], claims["tenant_id"]) == (key_id, tenant)
    assert api_key_registry_claims("not-a-registry-key") is None
    assert api_key_registry_claims("") is None


def test_hash_api_key_is_scrypt_and_stable() -> None:
    first = hash_api_key("k-123")
    assert first.startswith("scrypt$") and len(first) == len("scrypt$") + 64
    assert first == hash_api_key("k-123") != hash_api_key("k-124")


@pytest.fixture
def key_hashes(monkeypatch: pytest.MonkeyPatch):
    """Tokens hashed so far, starting with no remembered key."""
    from node_wire_runtime import caller_identity

    monkeypatch.setattr(caller_identity, "_accepted_key_hashes", {})
    calls: list[str] = []
    real = caller_identity.hash_api_key
    monkeypatch.setattr(caller_identity, "hash_api_key", lambda k: calls.append(k) or real(k))
    return calls


def _prefixed_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret: str) -> None:
    entry = {**_GOOD_ENTRY, "hash": hash_api_key(secret), "prefix": secret[:8]}
    _registry_file(tmp_path, monkeypatch, [entry])


def test_only_accepted_keys_are_remembered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_hashes: list[str]
):
    _write_registry(tmp_path, monkeypatch, ("acme-prod", "acme-secret", "acme"))
    key_hashes.clear()
    for _ in range(2):
        assert api_key_registry_claims("acme-secret") is not None
        assert api_key_registry_claims("junk") is None
    assert key_hashes == ["acme-secret", "junk", "junk"]


def test_a_token_with_no_registered_prefix_is_never_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_hashes: list[str]
):
    _prefixed_registry(tmp_path, monkeypatch, "0123456789abcdef")
    key_hashes.clear()
    assert api_key_registry_claims("junk") is None
    assert key_hashes == []
    assert api_key_registry_claims("01234567-wrong") is None
    assert api_key_registry_claims("0123456789abcdef") is not None
    assert key_hashes == ["01234567-wrong", "0123456789abcdef"]


def test_one_entry_without_a_prefix_keeps_working(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    entries = [
        {**_GOOD_ENTRY, "prefix": "abcdefgh"},
        {"key_id": "old", "hash": hash_api_key("old-key"), "tenant": "beta"},
    ]
    _registry_file(tmp_path, monkeypatch, entries)
    claims = api_key_registry_claims("old-key")
    assert claims is not None and claims["tenant_id"] == "beta"


@pytest.mark.parametrize("prefix", ["", "short", "way-too-long", "has spac", 12345678])
def test_registry_rejects_a_bad_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: object
):
    _registry_file(tmp_path, monkeypatch, [{**_GOOD_ENTRY, "prefix": prefix}])
    with pytest.raises(ValueError, match="first 8 characters"):
        load_api_key_registry()


@pytest.mark.parametrize("verify", [verify_rest_token_and_identity, verify_grpc_token_and_identity])
def test_a_jwt_is_accepted_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_hashes: list[str], verify
):
    from tests.jwt_test_helpers import mint_test_jwt

    _write_registry(tmp_path, monkeypatch, ("dotted", "a.registry.key", "acme"))
    key_hashes.clear()
    ok, ident = verify(mint_test_jwt({"sub": "svc"}, "jwt-key"), api_key=None, jwt_secret="jwt-key")
    assert ok and ident is not None and ident.auth_type == "jwt"
    assert key_hashes == []
    ok, ident = verify("a.registry.key", api_key=None, jwt_secret="jwt-key")
    assert ok and ident is not None and ident.tenant_id == "acme"


def test_a_shared_key_in_the_registry_stays_bound_to_its_tenant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key_hashes: list[str]
):
    _write_registry(tmp_path, monkeypatch, ("acme-prod", "both", "acme"))
    ok, ident = verify_rest_token_and_identity("both", api_key="both", jwt_secret=None)
    assert ok and ident is not None and ident.tenant_id == "acme"
    key_hashes.clear()
    for _ in range(2):
        ok, ident = verify_rest_token_and_identity("shared", api_key="shared", jwt_secret=None)
        assert ok and ident is not None and ident.tenant_id is None
    assert key_hashes == ["shared"]


@pytest.fixture
def blocked_hashing(monkeypatch: pytest.MonkeyPatch):
    """Every key hash waits until the returned event is set."""
    import threading

    from node_wire_runtime import caller_identity

    release = threading.Event()
    monkeypatch.setattr(caller_identity, "_accepted_key_hashes", {})
    monkeypatch.setattr(
        caller_identity, "hash_api_key", lambda _: release.wait(30) and "scrypt$" + "0" * 64
    )
    yield release
    release.set()
    for future in list(caller_identity._key_hashes_running.values()):
        future.result(30)


def test_rest_answers_others_while_junk_is_hashed_and_refuses_the_overflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked_hashing
):
    """Driven on one event loop: a hash on the loop would hang this test."""
    import asyncio

    import httpx

    from node_wire_runtime import caller_identity

    monkeypatch.delenv("NW_REST_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("NW_REST_API_KEY", "shared")
    _registry_file(tmp_path, monkeypatch, [_GOOD_ENTRY])
    caller_identity._accepted_key_hashes["shared"] = "scrypt$" + "1" * 64

    async def run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:

            async def call(key: str) -> httpx.Response:
                return await client.get("/v1/nothing-here", headers={"X-API-Key": key})

            limit = caller_identity._KEY_HASH_LIMIT
            waiting = [asyncio.create_task(call(f"junk-{i}")) for i in range(limit)]
            while len(caller_identity._key_hashes_running) < limit:
                await asyncio.sleep(0.01)
            assert (await call("shared")).status_code == 404  # accepted, and answered at once
            refused = await call("one-too-many")
            assert (refused.status_code, refused.headers["Retry-After"]) == (503, "1")
            waiting[0].cancel()  # a client that leaves doesn't cancel the hash
            blocked_hashing.set()
            assert {r.status_code for r in await asyncio.gather(*waiting[1:])} == {403}

    asyncio.run(asyncio.wait_for(run(), 60))


def test_registry_normalises_a_valid_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    entry = {
        "key_id": " k ",
        "hash": "scrypt$" + _GOOD_HASH.removeprefix("scrypt$").upper(),
        "tenant": " acme ",
    }
    _registry_file(tmp_path, monkeypatch, [entry])

    claims = api_key_registry_claims("secret")

    assert claims == {"sub": "k", "tenant_id": "acme", "scopes": []}


def test_rest_registry_key_cannot_cross_tenants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.delenv("NW_REST_AUTH_DISABLED", raising=False)
    monkeypatch.delenv("NW_REST_API_KEY", raising=False)
    monkeypatch.delenv("NW_REST_JWT_SECRET", raising=False)
    _write_registry(tmp_path, monkeypatch, ("acme-prod", "acme-secret", "acme"))
    factory = _config_factory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        for tenant in ("beta", "__default__"):
            resp = client.get(
                "/v1/connectors/slack/configs",
                headers={"X-API-Key": "acme-secret", "X-Tenant-ID": tenant},
            )
            assert resp.status_code == 403, tenant
        ok = client.get("/v1/connectors/slack/configs", headers={"X-API-Key": "acme-secret"})
    finally:
        app.dependency_overrides.clear()
    assert ok.status_code == 200


_SHARED_KEYS = ("NW_REST_API_KEY", "NW_GRPC_API_KEY", "NW_MCP_API_KEY")


def _clear_tenancy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NW_API_KEYS_FILE", "NW_TRUSTED_TENANT_HEADER", *_SHARED_KEYS):
        monkeypatch.delenv(name, raising=False)


def test_startup_refuses_shared_key_without_registry_or_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _clear_tenancy_env(monkeypatch)
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("NW_REST_API_KEY", "shared")
    with pytest.raises(RuntimeError, match="NW_API_KEYS_FILE"):
        check_tenancy_config(("NW_REST_API_KEY",))
    monkeypatch.setenv("NW_TRUSTED_TENANT_HEADER", "true")
    check_tenancy_config(("NW_REST_API_KEY",))
    monkeypatch.delenv("NW_TRUSTED_TENANT_HEADER")
    _write_registry(tmp_path, monkeypatch, ("acme-prod", "acme-secret", "acme"))
    check_tenancy_config(("NW_REST_API_KEY",))


@pytest.mark.parametrize(
    ("own", "foreign"),
    [
        ("NW_REST_API_KEY", "NW_MCP_API_KEY"),
        ("NW_GRPC_API_KEY", "NW_REST_API_KEY"),
        ("NW_MCP_API_KEY", "NW_GRPC_API_KEY"),
    ],
)
def test_startup_only_considers_the_starting_bindings_own_key(
    monkeypatch: pytest.MonkeyPatch, own: str, foreign: str
):
    """Another binding's key in a shared .env must not stop this one from starting."""
    _clear_tenancy_env(monkeypatch)
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv(foreign, "shared")
    check_tenancy_config((own,))

    monkeypatch.setenv(own, "shared")
    with pytest.raises(RuntimeError, match="NW_API_KEYS_FILE"):
        check_tenancy_config((own,))


def test_startup_has_no_shared_key_rule_for_stdio(monkeypatch: pytest.MonkeyPatch):
    """Stdio has no header, so a shared key cannot pick a tenant there."""
    _clear_tenancy_env(monkeypatch)
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    for name in _SHARED_KEYS:
        monkeypatch.setenv(name, "shared")
    check_tenancy_config(())


def test_startup_allows_jwt_only_and_single_tenant(monkeypatch: pytest.MonkeyPatch):
    _clear_tenancy_env(monkeypatch)
    monkeypatch.setenv("NW_REST_JWT_SECRET", "x" * 32)
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    check_tenancy_config(("NW_REST_API_KEY",))
    monkeypatch.setenv("NW_REST_API_KEY", "shared")
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    check_tenancy_config(("NW_REST_API_KEY",))


class _Stop(Exception):
    """Ends a startup path right after the tenancy check."""


def _record_check(monkeypatch: pytest.MonkeyPatch, module: str) -> list[tuple[str, ...]]:
    """Replace ``check_tenancy_config`` in ``module``; the startup path stops right after it."""
    seen: list[tuple[str, ...]] = []

    def record(shared_key_envs: tuple[str, ...]) -> None:
        seen.append(shared_key_envs)
        raise _Stop

    monkeypatch.setattr(f"{module}.check_tenancy_config", record)
    return seen


def test_mcp_stdio_start_applies_no_shared_key_rule(monkeypatch: pytest.MonkeyPatch):
    from bindings.mcp_server.server import McpServer

    seen = _record_check(monkeypatch, "bindings.mcp_server.server")
    with pytest.raises(_Stop):
        McpServer(connector_ids=["http_generic"]).run_stdio()

    assert seen == [()]


def test_mcp_http_start_checks_only_the_mcp_key(monkeypatch: pytest.MonkeyPatch):
    from bindings.mcp_server.server import McpServer

    seen = _record_check(monkeypatch, "bindings.mcp_server.server")
    with pytest.raises(_Stop):
        McpServer(connector_ids=["http_generic"]).run_streamable_http()

    assert seen == [("NW_MCP_API_KEY",)]


def test_grpc_start_checks_only_the_grpc_key(monkeypatch: pytest.MonkeyPatch):
    from bindings.grpc_server.server import serve

    seen = _record_check(monkeypatch, "bindings.grpc_server.server")
    with pytest.raises(_Stop):
        serve()

    assert seen == [("NW_GRPC_API_KEY",)]


def test_resolve_config_name_disabled_returns_none(monkeypatch: pytest.MonkeyPatch):
    """When multitenancy is off, user-supplied config names are suppressed."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    assert resolve_config_name("my-config") is None
    assert resolve_config_name(None) is None


def test_resolve_config_name_enabled_passthrough(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    assert resolve_config_name("my-config") == "my-config"
    assert resolve_config_name(None) is None
    assert resolve_config_name("") is None
    assert resolve_config_name("  ") is None


def test_resolve_config_name_enabled_rejects_non_string(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    # JSON null and LLM quirks must map to omit (tenant default), not fail closed.
    assert resolve_config_name(None) is None  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# REST config CRUD (patch coverage for bindings.rest_api.app)
# --------------------------------------------------------------------------- #


def _config_factory() -> ConnectorFactory:
    factory = ConnectorFactory()
    # No YAML load needed — store starts empty; CRUD tests seed via API/store.
    return factory


def test_rest_config_crud_roundtrip(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    try:
        client = TestClient(app)

        create = client.post(
            "/v1/connectors/slack/configs",
            json={"name": "primary", "default": True, "config": {"channel": "#a"}},
            headers=headers,
        )
        assert create.status_code == 201
        assert create.json() == {"name": "primary", "default": True}

        listed = client.get("/v1/connectors/slack/configs", headers=headers)
        assert listed.status_code == 200
        assert any(item["name"] == "primary" for item in listed.json())

        got = client.get("/v1/connectors/slack/configs/primary", headers=headers)
        assert got.status_code == 200
        assert got.json()["name"] == "primary"

        client.post(
            "/v1/connectors/slack/configs",
            json={"name": "secondary", "config": {"channel": "#b"}},
            headers=headers,
        )
        updated = client.put(
            "/v1/connectors/slack/configs/secondary",
            json={"name": "secondary", "config": {"channel": "#b2"}},
            headers=headers,
        )
        assert updated.status_code == 200

        set_def = client.put(
            "/v1/connectors/slack/configs/secondary/default",
            headers=headers,
        )
        assert set_def.status_code == 200

        deleted = client.delete(
            "/v1/connectors/slack/configs/primary",
            headers=headers,
        )
        assert deleted.status_code == 200

        missing = client.get("/v1/connectors/slack/configs/primary", headers=headers)
        assert missing.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_rest_config_missing_tenant_returns_400(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/connectors/slack/configs",
            json={"name": "x", "config": {}},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert "X-Tenant-ID" in resp.json()["detail"]


def test_rest_config_create_upserts_on_conflict(monkeypatch: pytest.MonkeyPatch):
    """POST create is create-or-update (the playground's config form saves through it)."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("dup", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/connectors/slack/configs",
            json={"name": "dup", "config": {"channel": "#updated"}},
            headers={"X-Tenant-ID": "acme"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 201
    assert resp.json()["name"] == "dup"
    got = factory.store.get("acme", "slack", "dup")
    assert got is not None
    assert got.get("config", {}).get("channel") == "#updated"


def _persisted_tenants() -> dict:
    raw = yaml.safe_load(Path(os.environ["NW_TENANTS_PATH"]).read_text(encoding="utf-8"))
    return raw["tenants"]


def test_rest_config_init_with_tenant_header(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("old", default=True))
    factory.store.create("beta", "slack", _doc("keep", default=True))
    factory.store.create(DEFAULT_TENANT, "slack", _doc("base", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"slack": [{"name": "boot", "default": True, "config": {}}]},
            headers={"X-Tenant-ID": "acme"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert factory.store.resolve("acme", "slack", None).name == "boot"
    assert factory.store.resolve("beta", "slack", None).name == "keep"
    assert factory.store.resolve(DEFAULT_TENANT, "slack", None).name == "base"
    persisted = _persisted_tenants()
    assert persisted["acme"]["slack"][0]["name"] == "boot"
    assert persisted["beta"]["slack"][0]["name"] == "keep"
    assert persisted[DEFAULT_TENANT]["slack"][0]["name"] == "base"


def test_rest_config_init_rejects_jwt_tenant_header_mismatch(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.delenv("NW_REST_AUTH_DISABLED", raising=False)
    monkeypatch.delenv("NW_REST_API_KEY", raising=False)
    secret = "rest-jwt-test-secret-at-least-32bytes!!"
    monkeypatch.setenv("NW_REST_JWT_SECRET", secret)
    tok = mint_test_jwt(
        {"sub": "alice", "tenant_id": "acme", "scopes": ["mcp:test.scope"]},
        secret,
    )
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("keep", default=True))
    factory.store.create("beta", "slack", _doc("beta-keep", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"slack": [{"name": "boot", "default": True, "config": {}}]},
            headers={"Authorization": f"Bearer {tok}", "X-Tenant-ID": "beta"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 403
    assert factory.store.resolve("acme", "slack", None).name == "keep"
    assert factory.store.resolve("beta", "slack", None).name == "beta-keep"


def test_rest_config_init_single_tenant_refuses_default_and_ignores_stray_header(
    monkeypatch: pytest.MonkeyPatch,
):
    """Single-tenant init targets __default__, which is YAML-only, so it is refused."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    factory = _config_factory()
    factory.store.create(DEFAULT_TENANT, "slack", _doc("base", default=True))
    factory.store.create("beta", "slack", _doc("keep", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"slack": [{"name": "boot", "default": True, "config": {}}]},
            headers={"X-Tenant-ID": "stray"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert factory.store.resolve(DEFAULT_TENANT, "slack", None).name == "base"
    assert factory.store.resolve("beta", "slack", None).name == "keep"
    assert "stray" not in factory.store.list_tenants()
    assert DEFAULT_TENANT in factory.store.list_tenants()


def test_rest_config_init_empty_body_keeps_default_tenant(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    factory = _config_factory()
    factory.store.create(DEFAULT_TENANT, "slack", _doc("base", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={},
            headers={"X-Tenant-ID": "stray"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert factory.store.resolve(DEFAULT_TENANT, "slack", None).name == "base"
    assert "stray" not in factory.store.list_tenants()


def _mint_rest_jwt(monkeypatch: pytest.MonkeyPatch, scopes: list[str]) -> str:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.delenv("NW_REST_AUTH_DISABLED", raising=False)
    monkeypatch.delenv("NW_REST_API_KEY", raising=False)
    secret = "rest-jwt-test-secret-at-least-32bytes!!"
    monkeypatch.setenv("NW_REST_JWT_SECRET", secret)
    return mint_test_jwt({"sub": "alice", "tenant_id": "acme", "scopes": scopes}, secret)


def test_rest_config_init_headerless_requires_platform_admin(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("keep", default=True))
    factory.store.create("beta", "slack", _doc("beta-keep", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"acme": {"slack": [{"name": "boot", "default": True, "config": {}}]}},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 403
    assert factory.store.resolve("acme", "slack", None).name == "keep"
    assert factory.store.resolve("beta", "slack", None).name == "beta-keep"


@pytest.mark.parametrize("scopes", [["mcp:test.scope"], ["*"]])
def test_rest_config_init_headerless_rejects_without_platform_admin(
    monkeypatch: pytest.MonkeyPatch, scopes: list[str]
):
    tok = _mint_rest_jwt(monkeypatch, scopes)
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("keep", default=True))
    factory.store.create("beta", "slack", _doc("beta-keep", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"acme": {"slack": [{"name": "boot", "default": True, "config": {}}]}},
            headers={"Authorization": f"Bearer {tok}"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 403
    assert factory.store.resolve("acme", "slack", None).name == "keep"
    assert factory.store.resolve("beta", "slack", None).name == "beta-keep"


def test_rest_config_init_headerless_allows_platform_admin(monkeypatch: pytest.MonkeyPatch):
    tok = _mint_rest_jwt(monkeypatch, ["nw:platform:admin"])
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("keep", default=True))
    factory.store.create("beta", "slack", _doc("beta-keep", default=True))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/config/init",
            json={"acme": {"slack": [{"name": "boot", "default": True, "config": {}}]}},
            headers={"Authorization": f"Bearer {tok}"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert factory.store.resolve("acme", "slack", None).name == "boot"
    with pytest.raises(ConfigNotFoundError):
        factory.store.resolve("beta", "slack", None)


def test_rest_config_delete_default_without_replacement_returns_400(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _config_factory()
    factory.store.create("acme", "slack", _doc("keep", default=True))
    factory.store.create("acme", "slack", _doc("other"))
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.delete(
            "/v1/connectors/slack/configs/keep",
            headers={"X-Tenant-ID": "acme"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400


def test_tenant_from_headers_none_value():
    assert tenant_from_headers({"X-Tenant-ID": None}) is None  # type: ignore[dict-item]
