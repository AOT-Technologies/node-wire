# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Disabling a tenant: configs stay, every connector call is refused (TENANT_DISABLED)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

from bindings.factory import ConnectorFactory
from bindings.rest_api.app import app, get_factory
from node_wire_runtime.config_store import (
    DEFAULT_TENANT,
    ConfigNotFoundError,
    ConfigStoreError,
    ConnectorConfigStore,
    TenantDisabledError,
)
from node_wire_runtime.errors import ErrorCode, reject
from node_wire_runtime.models import ErrorCategory


def _store() -> ConnectorConfigStore:
    store = ConnectorConfigStore()
    store.create("acme", "slack", {"name": "primary", "config": {"channel": "#a"}})
    store.create("beta", "slack", {"name": "primary", "config": {"channel": "#b"}})
    return store


def test_a_disabled_tenant_keeps_its_configs_but_nothing_resolves() -> None:
    store = _store()
    store.set_tenant_enabled("acme", False)
    assert not store.is_tenant_enabled("acme") and store.is_tenant_enabled("beta")
    assert store.disabled_tenants() == ["acme"]
    assert store.list_tenants() == ["acme", "beta"]  # still listed: it has configs
    assert [c["name"] for c in store.list("acme")] == ["primary"]  # and they can be read
    with pytest.raises(TenantDisabledError):
        store.resolve("acme", "slack", None)
    assert store.resolve("beta", "slack", None).name == "primary"
    store.set_tenant_enabled("acme", True)
    assert store.resolve("acme", "slack", None).name == "primary"


def test_unknown_and_default_tenants_cant_be_switched() -> None:
    store = _store()
    with pytest.raises(ConfigNotFoundError):
        store.set_tenant_enabled("nope", False)
    with pytest.raises(ConfigStoreError):
        store.set_tenant_enabled(DEFAULT_TENANT, False)


def test_a_tenant_recreated_after_deletion_starts_enabled() -> None:
    store = _store()
    store.set_tenant_enabled("acme", False)
    store.delete("acme", "slack", "primary")
    assert store.disabled_tenants() == []
    store.create("acme", "slack", {"name": "primary", "config": {}})
    assert store.is_tenant_enabled("acme")


def test_the_disabled_error_maps_to_its_catalogue_code() -> None:
    response = reject(TenantDisabledError("Tenant 'acme' is disabled."), tenant_id="acme")
    assert response.error_code == ErrorCode.TENANT_DISABLED
    assert response.error_category == ErrorCategory.AUTH


def test_disabled_tenants_survive_a_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    from node_wire_runtime import tenant_persistence as tp

    store = _store()
    tp.save_tenants(store)
    written = yaml.safe_load(tp.tenants_path().read_text())
    assert "disabled_tenants" not in written  # absent when none

    store.set_tenant_enabled("beta", False)
    tp.save_tenants(store)
    assert yaml.safe_load(tp.tenants_path().read_text())["disabled_tenants"] == ["beta"]

    fresh = ConnectorConfigStore()
    tp.load_tenants(fresh)
    assert fresh.disabled_tenants() == ["beta"]
    with pytest.raises(TenantDisabledError):
        fresh.resolve("beta", "slack", None)


def test_rest_switches_a_tenant_and_lists_it_as_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = ConnectorFactory()
    factory.store.create("acme", "slack", {"name": "primary", "config": {}})
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        off = client.put("/v1/tenants/acme/enabled", json={"enabled": False})
        assert off.status_code == 200 and off.json() == {"tenant": "acme", "enabled": False}
        assert client.get("/v1/tenants").json() == {"tenants": ["acme"], "disabled": ["acme"]}
        assert client.put("/v1/tenants/acme/enabled", json={"enabled": "no"}).status_code == 400
        assert client.put("/v1/tenants/nope/enabled", json={"enabled": False}).status_code == 404
        on = client.put("/v1/tenants/acme/enabled", json={"enabled": True})
        assert on.status_code == 200
        assert client.get("/v1/tenants").json()["disabled"] == []
    finally:
        app.dependency_overrides.clear()


def test_rest_connector_call_for_a_disabled_tenant_is_403(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    mock_factory = MagicMock()
    mock_factory.is_exposed.return_value = True
    mock_factory.get = AsyncMock(side_effect=TenantDisabledError("Tenant 'acme' is disabled."))
    app.dependency_overrides[get_factory] = lambda: mock_factory
    try:
        response = TestClient(app).post("/connectors/http_generic/request", json={})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403
    assert response.json()["error_code"] == "TENANT_DISABLED"
