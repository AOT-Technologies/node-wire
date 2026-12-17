#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""A config update that moves a connector to a new address must re-enter the saved secrets, so a
caller who can edit configs but not read secrets can't redirect them to their own server."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from bindings.factory import ConnectorFactory
from bindings.rest_api import config_guard
from bindings.rest_api.app import app, get_factory

H = {"X-Tenant-ID": "acme"}
SMTP = {
    "name": "default",
    "default": True,
    "config": {"host": "smtp.example.com", "port": 587, "from_email": "noreply@example.com"},
    "auth": {
        "provider": "static_credentials",
        "username_secret": "SMTP_USERNAME",
        "password_secret": "SMTP_PASSWORD",
    },
}
SECRETS = {"SMTP_USERNAME": "user", "SMTP_PASSWORD": "pass-word-123"}


# ---- the rule -----------------------------------------------------------------------------


def test_address_values_follow_keys_urls_and_nesting() -> None:
    doc = {
        "config": {
            "host": "smtp.example.com",
            "port": 587,
            "base_url": "https://api.example.com",
            "nested": {"servers": ["a.example.com", "b.example.com"], "note": "https://x.example"},
            "verify": True,
        },
        "auth": {"token_url": "https://login.example.com/token", "client_id": "abc"},
        "other": {"url": "ignored: not config/auth"},
    }
    assert config_guard.address_values(doc) == {
        "config.host": "smtp.example.com",
        "config.base_url": "https://api.example.com",
        "config.nested.servers[0]": "a.example.com",
        "config.nested.servers[1]": "b.example.com",
        "config.nested.note": "https://x.example",
        "auth.token_url": "https://login.example.com/token",
    }


def test_changed_addresses() -> None:
    old = {"config": {"host": "smtp.example.com", "port": 587}}
    assert (
        config_guard.changed_addresses(old, {"config": {"host": "SMTP.example.com ", "port": 25}})
        == []
    )
    assert config_guard.changed_addresses(
        old, {"config": {"host": "evil.example", "port": 587}}
    ) == ["config.host"]
    assert config_guard.changed_addresses(old, {"config": {"port": 587}}) == ["config.host"]
    assert config_guard.changed_addresses(
        old, {"config": {"host": "smtp.example.com"}, "auth": {"token_url": "https://t"}}
    ) == ["auth.token_url"]


def test_secrets_to_resupply() -> None:
    assert config_guard.secrets_to_resupply(["A", "B"], None, []) == []
    assert config_guard.secrets_to_resupply(["A", "B"], None, ["config.host"]) == ["A", "B"]
    assert config_guard.secrets_to_resupply(["A", "B"], {"A": "x"}, ["config.host"]) == ["B"]
    assert config_guard.secrets_to_resupply(["A", "B"], {"A": "x", "B": "y"}, ["config.host"]) == []


# ---- through /v1 --------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("NW_REST_AUTH_DISABLED", "true")
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    monkeypatch.setenv("NW_TENANTS_PATH", str(tmp_path / "tenants.yaml"))
    monkeypatch.setenv("NW_ALLOW_LOCAL_SECRET_FILE", "true")
    monkeypatch.setenv("NW_LOCAL_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("NW_LOCAL_SECRET_FILE", str(tmp_path / "secrets.enc"))
    factory = ConnectorFactory()
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        with TestClient(app) as c:
            created = c.post(
                "/v1/connectors/smtp/configs", json={**SMTP, "secrets": SECRETS}, headers=H
            )
            assert created.status_code == 201, created.text
            c.factory = factory  # type: ignore[attr-defined]
            yield c
    finally:
        app.dependency_overrides.clear()


def _update(c: TestClient, **changes: Any) -> Any:
    body = {**SMTP, "config": {**SMTP["config"], **changes.pop("config", {})}, **changes}
    return c.put("/v1/connectors/smtp/configs/default", json=body, headers=H)


def test_moving_the_host_without_secrets_is_refused(client: TestClient) -> None:
    r = _update(client, config={"host": "smtp.attacker.example"})
    assert r.status_code == 400, r.text
    assert "config.host" in r.json()["message"]
    required = r.json()["details"]["secrets_required"]
    assert "SMTP_PASSWORD" in required
    assert not any(name in r.json()["message"] for name in required)  # names never logged
    stored = client.factory.store.resolve("acme", "smtp", "default").raw  # type: ignore[attr-defined]
    assert stored["config"]["host"] == "smtp.example.com"


def test_moving_the_host_with_part_of_the_secrets_is_refused(client: TestClient) -> None:
    r = _update(client, config={"host": "smtp.attacker.example"}, secrets={"SMTP_USERNAME": "user"})
    assert r.status_code == 400, r.text
    assert r.json()["details"]["secrets_required"] == ["SMTP_PASSWORD"]


def test_moving_the_host_with_every_secret_is_allowed(client: TestClient) -> None:
    r = _update(
        client,
        config={"host": "smtp.new.example"},
        secrets={"SMTP_USERNAME": "u2", "SMTP_PASSWORD": "new-pass-456"},
    )
    assert r.status_code == 200, r.text
    stored = client.factory.store.resolve("acme", "smtp", "default").raw  # type: ignore[attr-defined]
    assert stored["config"]["host"] == "smtp.new.example"


def test_other_changes_keep_the_saved_secrets(client: TestClient) -> None:
    r = _update(client, config={"port": 2525, "from_email": "other@example.com"})
    assert r.status_code == 200, r.text


def test_identifiers_written_as_urls_are_not_addresses() -> None:
    old = {
        "auth": {
            "scopes": ["https://www.googleapis.com/auth/drive"],
            "audience": "https://a",
            "token_url": "https://t",
        }
    }
    new = {
        "auth": {
            "scopes": ["https://www.googleapis.com/auth/drive.readonly"],
            "audience": "https://b",
            "token_url": "https://t",
        }
    }
    assert config_guard.changed_addresses(old, new) == []
    moved = {"auth": {**new["auth"], "redirect_uri": "https://evil.example/cb"}}
    assert config_guard.changed_addresses(old, moved) == ["auth.redirect_uri"]
