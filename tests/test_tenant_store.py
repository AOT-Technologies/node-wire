#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Tenant store persistence + per-config secrets overlay."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from bindings.factory import ConnectorFactory
from bindings.rest_api.app import app, get_factory
from node_wire_runtime.tenant_persistence import (
    SecretShapeNotDeclaredError,
    SecretStoreNotConfiguredError,
    declare_secret_shape,
    existing_logical_secrets,
    load_tenants,
    save_tenants,
    secret_shape_policy,
    upsert_tenant_secrets,
)
from node_wire_runtime.config_store import ConnectorConfigStore
from node_wire_runtime.secrets import OverlaySecretProvider, tenant_scoped_secret_key


def _factory() -> ConnectorFactory:
    return ConnectorFactory()


def test_overlay_resolves_before_env(monkeypatch: pytest.MonkeyPatch):
    overlay = OverlaySecretProvider.instance()
    key = tenant_scoped_secret_key(
        "acme", "google_drive", "GOOGLE_DRIVE_ACCESS_TOKEN", config_name="test"
    )
    monkeypatch.setenv(key, "from-env")
    overlay.set_secret(key, "from-overlay")
    assert overlay.get_secret(key) == "from-overlay"


def test_drive_then_epic_same_tenant_config_name(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("EPIC_FHIR_BASE_URL", "https://fhir.example/r4")
    monkeypatch.setenv("EPIC_TOKEN_URL", "https://auth.example/token")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    try:
        client = TestClient(app)

        drive = client.post(
            "/v1/connectors/google_drive/configs",
            json={
                "name": "test",
                "default": True,
                "config": {},
                "auth": {
                    "provider": "service_account",
                    "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN",
                    "scopes": ["https://www.googleapis.com/auth/drive"],
                },
                "secrets": {"GOOGLE_DRIVE_ACCESS_TOKEN": '{"type":"service_account"}'},
            },
            headers=headers,
        )
        assert drive.status_code == 201, drive.text

        epic = client.post(
            "/v1/connectors/fhir_epic/configs",
            json={
                "name": "test",
                "default": True,
                "config": {},
                "auth": {
                    "provider": "oauth2",
                    "grant_method": "private_key_jwt",
                    "token_url_secret": "EPIC_TOKEN_URL",
                    "client_id_secret": "EPIC_CLIENT_ID",
                    "private_key_secret": "EPIC_PRIVATE_KEY",
                    "kid_secret": "EPIC_KID",
                    "algorithm": "RS384",
                },
                "secrets": {
                    "EPIC_CLIENT_ID": "cid",
                    "EPIC_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
                    "EPIC_KID": "kid-1",
                },
            },
            headers=headers,
        )
        assert epic.status_code == 201, epic.text

        drive_list = client.get("/v1/connectors/google_drive/configs", headers=headers)
        epic_list = client.get("/v1/connectors/fhir_epic/configs", headers=headers)
        assert any(c["name"] == "test" for c in drive_list.json())
        assert any(c["name"] == "test" for c in epic_list.json())

        assert factory.store.has_config("acme", "google_drive")
        assert factory.store.has_config("acme", "fhir_epic")

        tenants = client.get("/v1/tenants")
        assert tenants.status_code == 200
        assert "acme" in tenants.json()["tenants"]

        keys = client.get(
            "/v1/connectors/fhir_epic/secrets?config_name=test",
            headers=headers,
        )
        assert keys.status_code == 200
        key_list = keys.json()["keys"]
        assert "EPIC_CLIENT_ID" in key_list
        assert "EPIC_TOKEN_URL" in key_list
        assert "EPIC_FHIR_BASE_URL" in key_list
        assert "cid" not in str(keys.json())

        assert not factory.store.has_config("acme", "slack")
    finally:
        app.dependency_overrides.clear()


def test_tenants_persist_roundtrip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    path = tmp_path / "roundtrip.yaml"
    monkeypatch.setenv("NW_TENANTS_PATH", str(path))
    monkeypatch.setenv("EPIC_TOKEN_URL", "https://token.example")

    store_factory = _factory()
    upsert_tenant_secrets(
        "acme",
        "google_drive",
        {"GOOGLE_DRIVE_ACCESS_TOKEN": '{"type":"service_account","client_email":"a@b.c"}'},
        config_name="test",
    )
    store_factory.store.create(
        "acme",
        "google_drive",
        {
            "name": "test",
            "default": True,
            "config": {},
            "auth": {"provider": "service_account", "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN"},
        },
    )
    save_tenants(store_factory.store)
    assert path.is_file()
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "acme" in raw["tenants"]
    # References only: the YAML names the secret, the store holds its value.
    assert raw["secrets"]["acme"]["google_drive"]["test"] == ["GOOGLE_DRIVE_ACCESS_TOKEN"]
    assert "client_email" not in path.read_text(encoding="utf-8")

    OverlaySecretProvider.instance().clear()
    fresh = _factory()
    load_tenants(fresh.store)
    assert fresh.store.has_config("acme", "google_drive")
    scoped = tenant_scoped_secret_key(
        "acme", "google_drive", "GOOGLE_DRIVE_ACCESS_TOKEN", config_name="test"
    )
    assert OverlaySecretProvider.instance().get_secret(scoped) == (
        '{"type":"service_account","client_email":"a@b.c"}'
    )


def test_new_config_without_secrets_rejected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    try:
        client = TestClient(app)
        # Seed one config with secrets
        first = client.post(
            "/v1/connectors/google_drive/configs",
            json={
                "name": "test",
                "default": True,
                "config": {},
                "auth": {
                    "provider": "service_account",
                    "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN",
                },
                "secrets": {"GOOGLE_DRIVE_ACCESS_TOKEN": '{"type":"service_account"}'},
            },
            headers=headers,
        )
        assert first.status_code == 201, first.text

        # Sibling config cannot reuse those secrets when none are supplied
        second = client.post(
            "/v1/connectors/google_drive/configs",
            json={
                "name": "test new 1",
                "default": False,
                "config": {},
                "auth": {
                    "provider": "service_account",
                    "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN",
                },
                "secrets": {},
            },
            headers=headers,
        )
        assert second.status_code == 400
        assert "GOOGLE_DRIVE_ACCESS_TOKEN" in second.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_per_config_secrets_are_isolated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    sa_a = '{"type":"service_account","client_email":"a@x"}'
    sa_b = '{"type":"service_account","client_email":"b@x"}'
    try:
        client = TestClient(app)
        assert (
            client.post(
                "/v1/connectors/google_drive/configs",
                json={
                    "name": "test",
                    "default": True,
                    "config": {},
                    "auth": {
                        "provider": "service_account",
                        "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN",
                    },
                    "secrets": {"GOOGLE_DRIVE_ACCESS_TOKEN": sa_a},
                },
                headers=headers,
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/connectors/google_drive/configs",
                json={
                    "name": "test new 1",
                    "default": False,
                    "config": {},
                    "auth": {
                        "provider": "service_account",
                        "sa_json_secret": "GOOGLE_DRIVE_ACCESS_TOKEN",
                    },
                    "secrets": {"GOOGLE_DRIVE_ACCESS_TOKEN": sa_b},
                },
                headers=headers,
            ).status_code
            == 201
        )

        key_a = tenant_scoped_secret_key(
            "acme", "google_drive", "GOOGLE_DRIVE_ACCESS_TOKEN", config_name="test"
        )
        key_b = tenant_scoped_secret_key(
            "acme", "google_drive", "GOOGLE_DRIVE_ACCESS_TOKEN", config_name="test new 1"
        )
        overlay = OverlaySecretProvider.instance()
        assert overlay.get_secret(key_a) == sa_a
        assert overlay.get_secret(key_b) == sa_b
        assert key_a != key_b
    finally:
        app.dependency_overrides.clear()


def test_secrets_put_rejects_missing_required(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.put(
            "/v1/connectors/fhir_epic/secrets",
            json={"config_name": "demo", "secrets": {"EPIC_CLIENT_ID": "only-id"}},
            headers={"X-Tenant-ID": "acme"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert "EPIC_PRIVATE_KEY" in resp.json()["detail"]


def test_secrets_put_rejects_bad_format(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        client = TestClient(app)
        resp = client.put(
            "/v1/connectors/slack/secrets",
            json={"config_name": "demo", "secrets": {"SLACK_BOT_TOKEN": "not-a-bot-token"}},
            headers={"X-Tenant-ID": "acme"},
        )
        assert resp.status_code == 400
        assert "xoxb-" in resp.json()["detail"]

        pem_resp = client.put(
            "/v1/connectors/fhir_epic/secrets",
            json={
                "config_name": "demo",
                "secrets": {
                    "EPIC_CLIENT_ID": "cid-1",
                    "EPIC_PRIVATE_KEY": "not-a-pem",
                    "EPIC_KID": "kid-1",
                    "EPIC_FHIR_BASE_URL": "https://fhir.example",
                },
            },
            headers={"X-Tenant-ID": "acme"},
        )
        assert pem_resp.status_code == 400
        assert "PEM" in pem_resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_secrets_partial_update_keeps_existing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("EPIC_TOKEN_URL", "https://token.example")
    monkeypatch.setenv("EPIC_FHIR_BASE_URL", "https://fhir.example")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    pem = "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
    try:
        client = TestClient(app)
        first = client.put(
            "/v1/connectors/fhir_epic/secrets",
            json={
                "config_name": "demo",
                "secrets": {
                    "EPIC_CLIENT_ID": "cid-1",
                    "EPIC_PRIVATE_KEY": pem,
                    "EPIC_KID": "kid-1",
                },
            },
            headers=headers,
        )
        assert first.status_code == 200
        partial = client.put(
            "/v1/connectors/fhir_epic/secrets",
            json={"config_name": "demo", "secrets": {"EPIC_KID": "kid-2"}},
            headers=headers,
        )
        assert partial.status_code == 200
        keys = client.get(
            "/v1/connectors/fhir_epic/secrets?config_name=demo",
            headers=headers,
        )
        assert "EPIC_CLIENT_ID" in keys.json()["keys"]
        assert "EPIC_KID" in keys.json()["keys"]
        scoped = tenant_scoped_secret_key("acme", "fhir_epic", "EPIC_CLIENT_ID", config_name="demo")
        assert OverlaySecretProvider.instance().get_secret(scoped) == "cid-1"
        scoped_kid = tenant_scoped_secret_key("acme", "fhir_epic", "EPIC_KID", config_name="demo")
        assert OverlaySecretProvider.instance().get_secret(scoped_kid) == "kid-2"
    finally:
        app.dependency_overrides.clear()


def test_delete_config_clears_only_that_config_secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    try:
        client = TestClient(app)
        for name, token in (("keep", "xoxb-keep"), ("drop", "xoxb-drop")):
            created = client.post(
                "/v1/connectors/slack/configs",
                json={
                    "name": name,
                    "default": name == "keep",
                    "config": {},
                    "auth": {"provider": "static_token", "secret_key": "SLACK_BOT_TOKEN"},
                    "secrets": {"SLACK_BOT_TOKEN": token},
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text

        deleted = client.delete("/v1/connectors/slack/configs/drop", headers=headers)
        assert deleted.status_code == 200

        keep_keys = client.get(
            "/v1/connectors/slack/secrets?config_name=keep",
            headers=headers,
        )
        assert "SLACK_BOT_TOKEN" in keep_keys.json()["keys"]
        drop_keys = client.get(
            "/v1/connectors/slack/secrets?config_name=drop",
            headers=headers,
        )
        assert drop_keys.json()["keys"] == []

        keep_scoped = tenant_scoped_secret_key(
            "acme", "slack", "SLACK_BOT_TOKEN", config_name="keep"
        )
        drop_scoped = tenant_scoped_secret_key(
            "acme", "slack", "SLACK_BOT_TOKEN", config_name="drop"
        )
        assert OverlaySecretProvider.instance().get_secret(keep_scoped) == "xoxb-keep"
        with pytest.raises(Exception):
            OverlaySecretProvider.instance().get_secret(drop_scoped)
    finally:
        app.dependency_overrides.clear()


def test_concurrent_upsert_and_save_do_not_race(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression test for M-1 (2026-09-01 review): upsert_tenant_secrets used to
    mutate the shared `_nested_secrets_mirror` without the module lock, while
    save_tenants (iterating that same structure to export it) held the lock.
    Racing new-tenant upserts against concurrent saves could previously raise
    `RuntimeError: dictionary changed size during iteration` or drop a write.
    """
    path = tmp_path / "concurrent.yaml"
    monkeypatch.setenv("NW_TENANTS_PATH", str(path))
    store = _factory().store

    # Make thread interleaving as aggressive as possible, and give the saver's
    # dict-comprehension export something big enough to iterate that a
    # concurrent insert has a real chance of landing mid-iteration — this
    # combination reliably reproduces `RuntimeError: dictionary changed size
    # during iteration` on the old, unlocked code within a handful of runs
    # (verified directly against the pre-fix module before writing this test).
    from node_wire_runtime import tenant_persistence as tp

    # This test's connector is fictional; declare its (empty) secret shape so the
    # fail-closed gate in upsert_tenant_secrets lets the writes through. What is
    # under test here is locking, not validation.
    tp.declare_secret_shape("demo_connector")

    for i in range(1200):
        tp._nested_secrets_mirror[f"seed-{i}"] = {"seed_connector": {"cfg": {"K": "v"}}}

    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    n_threads = 8
    n_iters = 30
    errors: list[Exception] = []
    barrier = threading.Barrier(n_threads + 1)

    def upsert_worker(worker_id: int) -> None:
        barrier.wait()
        for i in range(n_iters):
            try:
                upsert_tenant_secrets(
                    f"tenant-{worker_id}",
                    "demo_connector",
                    {"TOKEN": f"val-{worker_id}-{i}"},
                    config_name="cfg",
                    auto_shared_env=False,
                    require_varying=False,
                )
            except Exception as exc:  # noqa: BLE001 - captured for the assertion below
                errors.append(exc)

    def saver_worker() -> None:
        barrier.wait()
        for _ in range(n_iters):
            try:
                save_tenants(store)
            except Exception as exc:  # noqa: BLE001 - captured for the assertion below
                errors.append(exc)

    threads = [threading.Thread(target=upsert_worker, args=(i,)) for i in range(n_threads)] + [
        threading.Thread(target=saver_worker)
    ]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    finally:
        sys.setswitchinterval(old_interval)

    assert not errors, f"concurrent upsert/save raised: {errors!r}"

    # Every worker's last write must have landed — no lost update.
    for worker_id in range(n_threads):
        scoped = tenant_scoped_secret_key(
            f"tenant-{worker_id}", "demo_connector", "TOKEN", config_name="cfg"
        )
        assert OverlaySecretProvider.instance().get_secret(scoped) == (
            f"val-{worker_id}-{n_iters - 1}"
        )


# ---------------------------------------------------------------------------
# Mandatory secret-shape declaration (fail-closed gate)
# ---------------------------------------------------------------------------


def _undeclared_id() -> str:
    """A connector id guaranteed absent from the declaration registry."""
    from node_wire_runtime import tenant_persistence as tp

    cid = "never_declared_cx"
    assert cid not in tp._DECLARED_SECRET_SHAPES
    return cid


def test_undeclared_connector_cannot_persist_secrets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "enforce")
    with pytest.raises(SecretShapeNotDeclaredError):
        upsert_tenant_secrets(
            "acme",
            _undeclared_id(),
            {"SOME_TOKEN": "whatever"},
            config_name="cfg",
        )


def test_undeclared_connector_refused_even_when_both_checks_would_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The gate must not live only inside the validators.

    require_varying=False skips validate_required_secrets and an all-blank
    payload skips validate_secret_formats, so before the gate moved up into
    upsert_tenant_secrets this combination wrote with zero validation.
    """
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "enforce")
    with pytest.raises(SecretShapeNotDeclaredError):
        upsert_tenant_secrets(
            "acme",
            _undeclared_id(),
            {"BLANK": "   "},
            config_name="cfg",
            auto_shared_env=False,
            require_varying=False,
        )


def test_gate_error_is_a_value_error_so_rest_returns_400() -> None:
    """The REST binding maps ValueError -> 400; a 500 here would leak as a crash."""
    assert issubclass(SecretShapeNotDeclaredError, ValueError)


def test_declaring_no_secrets_is_an_explicit_declaration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    declare_secret_shape("shapeless_cx")
    keys = upsert_tenant_secrets(
        "acme",
        "shapeless_cx",
        {"ANYTHING": "value"},
        config_name="cfg",
        auto_shared_env=False,
        require_varying=False,
    )
    assert keys == ["ANYTHING"]


def test_http_generic_is_declared_as_having_no_secrets() -> None:
    from node_wire_runtime import tenant_persistence as tp

    assert "http_generic" in tp._DECLARED_SECRET_SHAPES
    assert "http_generic" not in tp.REQUIRED_SECRETS_BY_CONNECTOR
    assert "http_generic" not in tp.SECRET_FORMAT_BY_CONNECTOR


def test_declare_secret_shape_rejects_unknown_format_kind() -> None:
    with pytest.raises(ValueError, match="unknown secret format kind"):
        declare_secret_shape("bad_kind_cx", formats={"K": "definitely_not_a_kind"})


def test_declared_formats_are_enforced(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A declared connector still gets its format checks — declaring isn't exempting."""
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    declare_secret_shape("fussy_cx", formats={"TOKEN": "slack_bot_token"})
    with pytest.raises(ValueError, match="TOKEN"):
        upsert_tenant_secrets(
            "acme",
            "fussy_cx",
            {"TOKEN": "not-an-xoxb-token"},
            config_name="cfg",
            auto_shared_env=False,
            require_varying=False,
        )


def test_smtp_credentials_are_format_checked_but_optional(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    # Optional: smtp declares no required keys, so an empty upsert is fine.
    upsert_tenant_secrets(
        "acme", "smtp", {}, config_name="cfg", auto_shared_env=False, require_varying=True
    )
    # But a supplied value is still checked (opaque_secret rejects multi-line).
    with pytest.raises(ValueError, match="SMTP_PASSWORD"):
        upsert_tenant_secrets(
            "acme",
            "smtp",
            {"SMTP_PASSWORD": "line1\nline2"},
            config_name="cfg",
            auto_shared_env=False,
            require_varying=False,
        )


# ---------------------------------------------------------------------------
# Staged rollout policy + non-disclosure
# ---------------------------------------------------------------------------


def test_policy_defaults_to_warn_so_upgrades_do_not_break(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NW_SECRET_SHAPE_POLICY", raising=False)
    assert secret_shape_policy() == "warn"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("warn", "warn"),
        ("enforce", "enforce"),
        ("  ENFORCE  ", "enforce"),
        ("typo", "enforce"),
        ("", "warn"),
    ],
)
def test_policy_resolution(monkeypatch: pytest.MonkeyPatch, value: str, expected: str) -> None:
    """An invalid value must resolve to enforce — a typo in a security knob
    must not silently disable it (same rule as mcp_scope_policy's unknown->deny)."""
    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", value)
    assert secret_shape_policy() == expected


def test_warn_policy_allows_undeclared_connector_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "t.yaml"))
    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "warn")
    keys = upsert_tenant_secrets(
        "acme",
        _undeclared_id(),
        {"SOME_TOKEN": "whatever"},
        config_name="cfg",
        auto_shared_env=False,
        require_varying=False,
    )
    assert keys == ["SOME_TOKEN"]


def test_gate_error_does_not_enumerate_deployed_connectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller-facing message must not leak the registry.

    It reaches the client as an HTTP 400 detail, so echoing the declared set
    would let any tenant inventory every connector on the host by POSTing
    guesses at /v1/connectors/<id>/secrets.
    """
    from node_wire_runtime import tenant_persistence as tp

    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "enforce")
    with pytest.raises(SecretShapeNotDeclaredError) as excinfo:
        tp.require_declared_secret_shape("acme_internal_payroll")

    detail = str(excinfo.value)
    for declared in tp._DECLARED_SECRET_SHAPES:
        assert declared not in detail, f"leaked {declared!r} to the caller"
    # Nor should it hint at the internal declaration API.
    assert "declare_secret_shape" not in detail


def test_undeclared_attempt_is_logged_for_operators(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """What the caller does not get, the operator must: the connector id."""
    from node_wire_runtime import tenant_persistence as tp

    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "warn")
    with caplog.at_level("WARNING", logger="runtime.tenant_persistence"):
        tp.require_declared_secret_shape("acme_internal_payroll")

    records = [r for r in caplog.records if "no declared secret shape" in r.getMessage()]
    assert records, "no operator-facing warning emitted"
    assert getattr(records[-1], "connector_id", None) == "acme_internal_payroll"


def test_undeclared_log_strips_crlf_from_connector_id(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """connector_id is caller-controlled; CR/LF must not reach the log line."""
    from node_wire_runtime import tenant_persistence as tp

    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "warn")
    with caplog.at_level("WARNING", logger="runtime.tenant_persistence"):
        tp.require_declared_secret_shape("evil\r\ninjected")

    records = [r for r in caplog.records if "no declared secret shape" in r.getMessage()]
    assert records
    logged = getattr(records[-1], "connector_id", "")
    assert "\r" not in logged and "\n" not in logged
    assert logged == "evilinjected"


# ---------------------------------------------------------------------------
# Declaration replace semantics
# ---------------------------------------------------------------------------


def test_declaring_empty_clears_a_previous_declaration() -> None:
    """The error message tells operators that passing no required/formats means
    "no secrets"; that must be true even for an already-declared connector."""
    from node_wire_runtime import tenant_persistence as tp

    declare_secret_shape("clearme_cx", required=["A"], formats={"A": "opaque_secret"})
    assert tp.REQUIRED_SECRETS_BY_CONNECTOR.get("clearme_cx") == ["A"]

    declare_secret_shape("clearme_cx")
    assert "clearme_cx" not in tp.REQUIRED_SECRETS_BY_CONNECTOR
    assert "clearme_cx" not in tp.SECRET_FORMAT_BY_CONNECTOR
    # Still declared — it now declares "no tenant secrets".
    assert "clearme_cx" in tp._DECLARED_SECRET_SHAPES


def test_redeclaring_replaces_rather_than_merges() -> None:
    from node_wire_runtime import tenant_persistence as tp

    declare_secret_shape(
        "replaceme_cx",
        required=["A", "B"],
        formats={"A": "opaque_secret", "B": "jwt_kid"},
    )
    declare_secret_shape("replaceme_cx", required=["A"], formats={"A": "opaque_secret"})
    assert tp.REQUIRED_SECRETS_BY_CONNECTOR["replaceme_cx"] == ["A"]
    assert tp.SECRET_FORMAT_BY_CONNECTOR["replaceme_cx"] == {"A": "opaque_secret"}


def test_identical_redeclaration_is_quiet(caplog: pytest.LogCaptureFixture) -> None:
    declare_secret_shape("quiet_cx", required=["A"], formats={"A": "opaque_secret"})
    with caplog.at_level("WARNING", logger="runtime.tenant_persistence"):
        declare_secret_shape("quiet_cx", required=["A"], formats={"A": "opaque_secret"})
    assert not [r for r in caplog.records if "Replacing an existing" in r.getMessage()]


def test_conflicting_redeclaration_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Two packages claiming one connector id is usually a mistake, so it is visible."""
    declare_secret_shape("conflict_cx", required=["A"])
    with caplog.at_level("WARNING", logger="runtime.tenant_persistence"):
        declare_secret_shape("conflict_cx", required=["B"])
    assert [r for r in caplog.records if "Replacing an existing" in r.getMessage()]


# ---------------------------------------------------------------------------
# Boot never applies the gate
# ---------------------------------------------------------------------------


def test_load_tenants_restores_undeclared_secrets_and_reports_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing declaration must not become a startup failure, but it must be
    visible: the secrets load, and the connector is reported as undeclared."""
    from node_wire_runtime import tenant_persistence as tp

    path = tmp_path / "legacy.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "tenants": {},
                "secrets": {"acme": {"legacy_undeclared_cx": {"cfg": {"TOKEN": "v"}}}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NW_TENANTS_PATH", str(path))
    monkeypatch.setenv("NW_SECRET_SHAPE_POLICY", "enforce")

    load_tenants(_factory().store)  # must not raise even under enforce

    scoped = tenant_scoped_secret_key("acme", "legacy_undeclared_cx", "TOKEN", config_name="cfg")
    assert OverlaySecretProvider.instance().get_secret(scoped) == "v"
    assert "legacy_undeclared_cx" in tp.undeclared_persisted_connectors()


# --------------------------------------------------------------------------- #
# Secrets at rest: fail closed, references-only YAML, encrypted store
# --------------------------------------------------------------------------- #

_CANARY = "xoxb-plaintext-canary-0123456789"
_POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX-only")


def _slack_store() -> ConnectorConfigStore:
    store = ConnectorConfigStore()
    store.create("acme", "slack", {"name": "main", "default": True, "config": {}, "auth": {}})
    return store


def _everything_on_disk(tmp_path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_upsert_without_a_store_fails_closed_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.delenv("NW_ALLOW_LOCAL_SECRET_FILE")
    store = _slack_store()
    with pytest.raises(SecretStoreNotConfiguredError, match="no secret store is configured"):
        upsert_tenant_secrets("acme", "slack", {"SLACK_BOT_TOKEN": _CANARY}, config_name="main")
    save_tenants(store)
    assert OverlaySecretProvider.instance().export() == {}
    assert _CANARY.encode() not in _everything_on_disk(tmp_path)


def test_rest_secret_put_without_a_store_is_a_400(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("NW_ALLOW_LOCAL_SECRET_FILE")
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        resp = TestClient(app).put(
            "/v1/connectors/slack/secrets",
            json={"config_name": "main", "secrets": {"SLACK_BOT_TOKEN": _CANARY}},
            headers={"X-Tenant-ID": "acme"},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 400
    assert "secret store" in resp.json()["detail"]


def test_secrets_never_reach_tenants_yaml_and_round_trip_a_restart(tmp_path: Path):
    store = _slack_store()
    upsert_tenant_secrets("acme", "slack", {"SLACK_BOT_TOKEN": _CANARY}, config_name="main")
    save_tenants(store)

    yaml_text = (tmp_path / "tenants.yaml").read_text(encoding="utf-8")
    assert _CANARY not in yaml_text
    assert yaml.safe_load(yaml_text)["secrets"] == {
        "acme": {"slack": {"main": ["SLACK_BOT_TOKEN"]}}
    }
    assert _CANARY.encode() not in _everything_on_disk(tmp_path)  # the store file is encrypted

    # Restart: a new process has an empty overlay and an empty config store
    # (load_tenants rebuilds the secrets mirror itself).
    OverlaySecretProvider.instance().clear()
    fresh = ConnectorConfigStore()
    load_tenants(fresh)
    key = tenant_scoped_secret_key("acme", "slack", "SLACK_BOT_TOKEN", config_name="main")
    assert OverlaySecretProvider.instance().get_secret(key) == _CANARY
    assert fresh.has_config("acme", "slack")


@_POSIX_ONLY
def test_tenants_yaml_and_secret_file_are_private(tmp_path: Path):
    store = _slack_store()
    upsert_tenant_secrets("acme", "slack", {"SLACK_BOT_TOKEN": _CANARY}, config_name="main")
    save_tenants(store)
    assert (tmp_path / "tenants.yaml").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "secrets" / "tenant_secrets.enc").stat().st_mode & 0o777 == 0o600


def test_inline_secret_fields_are_not_persisted(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    store = ConnectorConfigStore()
    store.create(
        "acme",
        "slack",
        {
            "name": "main",
            "default": True,
            "config": {"channel": "#ops"},
            "auth": {"token_value": "INLINE-123", "token_secret": "SLACK_BOT_TOKEN"},
        },
    )
    with caplog.at_level("WARNING"):
        save_tenants(store)
    text = (tmp_path / "tenants.yaml").read_text(encoding="utf-8")
    doc = yaml.safe_load(text)["tenants"]["acme"]["slack"][0]
    assert doc["auth"] == {"token_secret": "SLACK_BOT_TOKEN"}  # the reference stays
    assert doc["config"] == {"channel": "#ops"}
    assert "INLINE-123" not in text
    assert "Not persisting inline secret fields" in caplog.text
    # The in-memory store is unchanged (resolve() still sees it).
    assert store.resolve("acme", "slack", "main").raw["auth"]["token_value"] == "INLINE-123"


def _write_legacy_yaml(path: Path) -> None:
    path.write_text(
        yaml.safe_dump(
            {
                "tenants": {
                    "acme": {"slack": [{"name": "main", "default": True, "config": {}, "auth": {}}]}
                },
                "secrets": {"acme": {"slack": {"main": {"SLACK_BOT_TOKEN": _CANARY}}}},
            }
        ),
        encoding="utf-8",
    )


def test_legacy_plaintext_yaml_migrates_into_the_store(tmp_path: Path):
    path = tmp_path / "tenants.yaml"
    _write_legacy_yaml(path)
    load_tenants(ConnectorConfigStore())

    assert _CANARY not in path.read_text(encoding="utf-8")  # rewritten as references
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["secrets"] == {
        "acme": {"slack": {"main": ["SLACK_BOT_TOKEN"]}}
    }
    assert _CANARY.encode() not in _everything_on_disk(tmp_path)
    key = tenant_scoped_secret_key("acme", "slack", "SLACK_BOT_TOKEN", config_name="main")
    assert OverlaySecretProvider.instance().get_secret(key) == _CANARY


def test_legacy_plaintext_yaml_without_a_store_still_loads_and_warns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    monkeypatch.delenv("NW_ALLOW_LOCAL_SECRET_FILE")
    _write_legacy_yaml(tmp_path / "tenants.yaml")
    with caplog.at_level("WARNING"):
        load_tenants(ConnectorConfigStore())
    key = tenant_scoped_secret_key("acme", "slack", "SLACK_BOT_TOKEN", config_name="main")
    assert OverlaySecretProvider.instance().get_secret(key) == _CANARY
    assert "plaintext secrets" in caplog.text


@pytest.mark.parametrize(
    ("env", "value", "match"),
    [
        ("NW_LOCAL_SECRET_KEY", "", "requires"),
        ("NW_LOCAL_SECRET_FILE", "", "requires"),
        ("NW_LOCAL_SECRET_FILE", "relative/secrets.enc", "absolute path outside the source tree"),
    ],
)
def test_misconfigured_local_store_is_refused(
    monkeypatch: pytest.MonkeyPatch, env: str, value: str, match: str
):
    monkeypatch.setenv(env, value)
    with pytest.raises(SecretStoreNotConfiguredError, match=match):
        load_tenants(ConnectorConfigStore())


def test_local_store_inside_the_source_tree_is_refused(monkeypatch: pytest.MonkeyPatch):
    from node_wire_runtime import tenant_persistence as tp

    monkeypatch.setenv("NW_LOCAL_SECRET_FILE", str(tp._REPO_ROOT / "config" / "secrets.enc"))
    with pytest.raises(SecretStoreNotConfiguredError, match="outside the source tree"):
        load_tenants(ConnectorConfigStore())


def test_google_drive_needs_one_of_token_or_sa_json():
    from node_wire_runtime.tenant_persistence import validate_required_secrets

    validate_required_secrets("google_drive", {"GOOGLE_DRIVE_ACCESS_TOKEN": "t"})
    validate_required_secrets("google_drive", {"GOOGLE_DRIVE_SA_JSON": "{}"})
    with pytest.raises(ValueError, match="one of GOOGLE_DRIVE_ACCESS_TOKEN"):
        validate_required_secrets("google_drive", {})


def test_cerner_needs_the_fhir_base_url():
    from node_wire_runtime.tenant_persistence import validate_required_secrets

    creds = {"CERNER_CLIENT_ID": "cid", "CERNER_PRIVATE_KEY": "pem", "CERNER_KID": "kid"}
    with pytest.raises(ValueError, match="CERNER_FHIR_BASE_URL"):
        validate_required_secrets("fhir_cerner", creds)
    validate_required_secrets(
        "fhir_cerner", {**creds, "CERNER_FHIR_BASE_URL": "https://fhir-ehr-code.cerner.com/r4/t"}
    )
    # A config saved before the key was uppercased still counts; a blank value does not.
    validate_required_secrets(
        "fhir_cerner", {**creds, "cerner_fhir_base_url": "https://fhir-ehr-code.cerner.com/r4/t"}
    )
    with pytest.raises(ValueError, match="CERNER_FHIR_BASE_URL"):
        validate_required_secrets("fhir_cerner", {**creds, "cerner_fhir_base_url": "  "})


@pytest.mark.parametrize(
    ("connector", "url_key", "creds"),
    [
        (
            "fhir_epic",
            "EPIC_FHIR_BASE_URL",
            {"EPIC_CLIENT_ID": "c", "EPIC_PRIVATE_KEY": "p", "EPIC_KID": "k"},
        ),
        (
            "salesforce",
            "SALESFORCE_INSTANCE_URL",
            {
                "SALESFORCE_CLIENT_ID": "c",
                "SALESFORCE_CLIENT_SECRET": "s",
                "SALESFORCE_REFRESH_TOKEN": "r",
            },
        ),
    ],
)
def test_epic_and_salesforce_need_their_own_url(
    connector: str, url_key: str, creds: dict[str, str]
):
    from node_wire_runtime.tenant_persistence import validate_required_secrets

    with pytest.raises(ValueError, match=url_key):
        validate_required_secrets(connector, creds)
    validate_required_secrets(connector, {**creds, url_key: "https://example.test"})
    # An old lowercase key still counts.
    validate_required_secrets(connector, {**creds, url_key.lower(): "https://example.test"})


def test_google_drive_config_cannot_be_saved_without_a_credential(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    sa_auth = {
        "provider": "service_account",
        "sa_json_secret": "GOOGLE_DRIVE_SA_JSON",
        "scopes": ["https://www.googleapis.com/auth/drive"],
    }
    try:
        client = TestClient(app)
        for secrets in ({}, {"GOOGLE_DRIVE_SA_JSON": "  ", "GOOGLE_DRIVE_ACCESS_TOKEN": ""}):
            bad = client.post(
                "/v1/connectors/google_drive/configs",
                json={"name": "nocred", "config": {}, "auth": sa_auth, "secrets": secrets},
                headers=headers,
            )
            assert bad.status_code >= 400, bad.text
            assert "one of GOOGLE_DRIVE_ACCESS_TOKEN" in bad.text
        ok = client.post(
            "/v1/connectors/google_drive/configs",
            json={
                "name": "withsa",
                "config": {},
                "auth": sa_auth,
                "secrets": {"GOOGLE_DRIVE_SA_JSON": '{"type":"service_account"}'},
            },
            headers=headers,
        )
        assert ok.status_code == 201, ok.text
    finally:
        app.dependency_overrides.pop(get_factory, None)


def test_google_drive_one_of_check_runs_on_every_normal_save_path(
    monkeypatch: pytest.MonkeyPatch,
):
    """Every save path ends in the one-of check, and a blank update never clears a credential."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = _factory()
    app.dependency_overrides[get_factory] = lambda: factory
    headers = {"X-Tenant-ID": "acme"}
    sa_auth = {
        "provider": "service_account",
        "sa_json_secret": "GOOGLE_DRIVE_SA_JSON",
        "scopes": ["https://www.googleapis.com/auth/drive"],
    }
    blank = {"GOOGLE_DRIVE_SA_JSON": "", "GOOGLE_DRIVE_ACCESS_TOKEN": "  "}
    try:
        client = TestClient(app)
        created = client.post(
            "/v1/connectors/google_drive/configs",
            json={
                "name": "keep",
                "config": {},
                "auth": sa_auth,
                "secrets": {"GOOGLE_DRIVE_SA_JSON": '{"type":"service_account"}'},
            },
            headers=headers,
        )
        assert created.status_code == 201, created.text

        # PUT config and PUT secrets with both secrets blank: accepted, credential kept.
        for url, body in (
            ("/v1/connectors/google_drive/configs/keep", {"name": "keep", "secrets": blank}),
            ("/v1/connectors/google_drive/secrets", {"config_name": "keep", "secrets": blank}),
        ):
            resp = client.put(url, json=body, headers=headers)
            assert resp.status_code == 200, resp.text
            assert existing_logical_secrets("acme", "google_drive", "keep").get(
                "GOOGLE_DRIVE_SA_JSON"
            )

        # A config with no credential yet is refused by PUT secrets (require_varying is on).
        bad = client.put(
            "/v1/connectors/google_drive/secrets",
            json={"config_name": "empty", "secrets": blank},
            headers=headers,
        )
        assert bad.status_code >= 400 and "one of GOOGLE_DRIVE_ACCESS_TOKEN" in bad.text
        # require_varying=False stays the explicit opt-out (partial update, host-supplied credential).
        upsert_tenant_secrets(
            "acme",
            "google_drive",
            {},
            config_name="empty",
            auto_shared_env=False,
            require_varying=False,
        )
    finally:
        app.dependency_overrides.pop(get_factory, None)
