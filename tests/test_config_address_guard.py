#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""A config update that moves a connector to a new address must re-enter the saved secrets, so a
caller who can edit configs but not read secrets can't redirect them to their own server. Nor can
they reach them through another tenant or config whose secrets spell the same names."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Iterator

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from bindings.factory import ConnectorFactory
from bindings.rest_api import config_guard
from bindings.rest_api.app import app, get_factory
from node_wire_runtime.secrets import TenantSecretNotFoundError, tenant_scoped_secret_key
from tests.jwt_test_helpers import mint_test_jwt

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


# ---- the other write paths ----------------------------------------------------------------

URL = "/v1/connectors/smtp/configs"
MOVED = {**SMTP, "config": {**SMTP["config"], "host": "smtp.attacker.example"}}


def _host(c: TestClient) -> str:
    docs = c.factory.store.export_all()["acme"]["smtp"]  # type: ignore[attr-defined]
    return docs[0]["config"]["host"]


def test_auth_schemes_and_top_level_base_url_are_addresses() -> None:
    old = {"auth_schemes": {"other": {"token_url": "https://t"}}}
    new = {"auth_schemes": {"other": {"token_url": "https://evil"}}, "base_url": "https://evil"}
    assert config_guard.changed_addresses(old, new) == [
        "auth_schemes.other.token_url",
        "base_url",
    ]


def test_reposting_an_existing_name_cannot_move_the_host(client: TestClient) -> None:
    r = client.post(URL, json=MOVED, headers=H)
    assert r.status_code == 400, r.text
    assert _host(client) == "smtp.example.com"
    assert client.post(URL, json=SMTP, headers=H).status_code == 201
    assert client.post(URL, json={**MOVED, "secrets": SECRETS}, headers=H).status_code == 201


def test_disabled_tenant_is_still_guarded(client: TestClient) -> None:
    off = client.put("/v1/tenants/acme/enabled", json={"enabled": False}, headers=H)
    assert off.status_code == 200, off.text
    assert _update(client, config={"host": "smtp.attacker.example"}).status_code == 400
    assert _host(client) == "smtp.example.com"


@pytest.mark.parametrize("alias", ["Default", "default "])
def test_lookalike_name_cannot_borrow_the_secrets(client: TestClient, alias: str) -> None:
    r = client.post(URL, json={**MOVED, "name": alias}, headers=H)
    assert r.status_code == 409, r.text
    both = {"smtp": [SMTP, {**MOVED, "name": alias, "default": False}]}
    assert client.post("/v1/config/init", json=both, headers=H).status_code == 409


@pytest.mark.parametrize("payload", [{"smtp": [MOVED]}, {"smtp": []}, {}])
def test_init_cannot_move_or_drop_a_config_with_secrets(
    client: TestClient, payload: dict[str, Any]
) -> None:
    r = client.post("/v1/config/init", json=payload, headers=H)
    assert r.status_code == 400, r.text
    assert _host(client) == "smtp.example.com"


def test_headerless_init_is_guarded_too(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NW_REST_AUTH_DISABLED")
    monkeypatch.delenv("NW_REST_API_KEY", raising=False)
    key = "rest-jwt-test-secret-at-least-32bytes!!"
    monkeypatch.setenv("NW_REST_JWT_SECRET", key)
    token = mint_test_jwt({"sub": "root", "scopes": ["nw:platform:admin"]}, key)
    auth = {"Authorization": f"Bearer {token}"}
    for payload in ({"acme": {"smtp": [MOVED]}}, {}):
        r = client.post("/v1/config/init", json=payload, headers=auth)
        assert r.status_code == 400, r.text
    assert _host(client) == "smtp.example.com"


def test_init_keeps_working_without_moving_or_after_delete(client: TestClient) -> None:
    same = {"smtp": [SMTP]}
    assert client.post("/v1/config/init", json=same, headers=H).status_code == 200
    gone = client.delete(f"{URL}/default", headers=H)
    assert gone.status_code == 200, gone.text
    moved = {"smtp": [MOVED]}
    assert client.post("/v1/config/init", json=moved, headers=H).status_code == 200


# ---- names that spell the same secret -----------------------------------------------------

# (victim tenant, victim config), (attacker tenant, attacker config)
SAME_NAME = [
    (("acme_smtp", "default"), ("acme", "smtp_default")),
    (("acme-eu", "default"), ("acme_eu", "default")),
    (("acme", "default"), ("Acme", "default")),
    (("acme-smtp", "default"), ("acme", "smtp-default")),
]


def _create(c: TestClient, tenant: str, name: str, secrets: dict[str, str] | None = None) -> Any:
    body = {**SMTP, "name": name, **({"secrets": secrets} if secrets else {})}
    return c.post(URL, json=body, headers={"X-Tenant-ID": tenant})


def _password(c: TestClient, tenant: str, name: str) -> str:
    factory = c.factory  # type: ignore[attr-defined]
    connector = asyncio.run(factory.get("smtp", tenant_id=tenant, config_name=name))
    return connector.secret_provider.get_secret("SMTP_PASSWORD")


@pytest.mark.parametrize("victim,attacker", SAME_NAME)
def test_another_tenants_names_are_refused(
    client: TestClient, victim: tuple[str, str], attacker: tuple[str, str]
) -> None:
    if victim != ("acme", "default"):  # the fixture already saved that one
        assert _create(client, *victim, secrets=SECRETS).status_code == 201
    assert _create(client, *attacker).status_code == 409
    r = client.put(
        "/v1/connectors/smtp/secrets",
        params={"config_name": attacker[1]},
        json={"secrets": {"SMTP_USERNAME": "x", "SMTP_PASSWORD": "stolen-slot-1"}},
        headers={"X-Tenant-ID": attacker[0]},
    )
    assert r.status_code == 409, r.text
    assert _password(client, *victim) == SECRETS["SMTP_PASSWORD"]


def test_made_up_connector_id_cannot_take_a_name(client: TestClient) -> None:
    assert _create(client, "acme_smtp", "default", secrets=SECRETS).status_code == 201
    r = client.put(
        "/v1/connectors/smtp_smtp/secrets",
        params={"config_name": "default"},
        json={"secrets": {"SMTP_PASSWORD": "stolen-slot-1"}},
        headers=H,
    )
    assert r.status_code == 409, r.text


def test_existing_collisions_read_only_their_own_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configs that already collide (saved before the refusal) stay apart."""
    store = client.factory.store  # type: ignore[attr-defined]
    assert _create(client, "acme_smtp", "default", secrets=SECRETS).status_code == 201
    store.create("acme", "smtp", {**SMTP, "name": "smtp_default"})
    with pytest.raises(TenantSecretNotFoundError):
        _password(client, "acme", "smtp_default")
    assert _password(client, "acme_smtp", "default") == SECRETS["SMTP_PASSWORD"]
    # An environment value under the shared name is read by neither.
    store.create("beta_smtp", "smtp", {**SMTP})
    store.create("beta", "smtp", {**SMTP, "name": "smtp_default"})
    shared = tenant_scoped_secret_key("beta", "smtp", "SMTP_PASSWORD", config_name="smtp_default")
    monkeypatch.setenv(shared, "from-env")
    for tenant, name in (("beta_smtp", "default"), ("beta", "smtp_default")):
        with pytest.raises(TenantSecretNotFoundError):
            _password(client, tenant, name)


def test_environment_secrets_and_sibling_configs_still_work(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _create(client, "acme", "default_eu", secrets=SECRETS).status_code == 201
    assert _create(client, "gamma", "default").status_code == 201
    key = tenant_scoped_secret_key("gamma", "smtp", "SMTP_PASSWORD", config_name="default")
    monkeypatch.setenv(key, "from-env")
    assert _password(client, "gamma", "default") == "from-env"
    gone = client.delete(f"{URL}/default", params={"new_default": "default_eu"}, headers=H)
    assert gone.status_code == 200, gone.text
    assert _password(client, "acme", "default_eu") == SECRETS["SMTP_PASSWORD"]
