# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Run every action against a mock HTTP transport, so no Plaid account is needed (CI has none).

Each action gets the smallest input its own schema accepts (required fields only, from the field
types), so one test covers all of them and a new spec operation is covered automatically.
"""

from __future__ import annotations

import enum
import re
import types
import typing
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from node_wire_plaid.logic import PlaidConnector
from node_wire_runtime import rest
from node_wire_runtime.auth import StaticTokenAuthProvider
from node_wire_runtime.models import ErrorCategory

METAS = PlaidConnector.nw_action_metas()

# scheme name -> (secret key, header). Mirrors auth_schemes in config/connectors.yaml.
SCHEMES = {
    "clientId": ("PLAID_API_KEY", "PLAID-CLIENT-ID"),
    "secret": ("PLAID_SECRET_API_KEY", "PLAID-SECRET"),
    "plaidVersion": ("PLAID_PLAIDVERSION_API_KEY", "Plaid-Version"),
}


class Secrets:
    def get_secret(self, key: str) -> str:
        return f"value-of-{key}"


class Wire:
    """What the mock Plaid saw, and what it answers next."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.json: Any = {"ok": True}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.json)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    w = Wire()
    client = httpx.AsyncClient(transport=httpx.MockTransport(w.handler))

    async def allow(_url: str) -> None:
        return None

    monkeypatch.setattr(rest, "_shared_client", lambda trust_env: client)
    monkeypatch.setattr(rest, "assert_safe_destination", allow)
    return w


def make() -> PlaidConnector:
    secrets = Secrets()
    return PlaidConnector(
        secret_provider=secrets,
        auth_provider=StaticTokenAuthProvider(
            secret_provider=secrets, secret_key="PLAID_ACCESS_TOKEN", prefix="Bearer"
        ),
        auth_providers={
            name: StaticTokenAuthProvider(
                secret_provider=secrets, secret_key=key, header_name=header, prefix=""
            )
            for name, (key, header) in SCHEMES.items()
        },
    )


def dummy(annotation: Any) -> Any:
    """A value that satisfies a field's type."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        return dummy(next(a for a in args if a is not type(None)))
    if origin is typing.Literal:
        return args[0]
    if origin in (list, set, tuple):
        return [dummy(args[0])] if args else []
    if origin is dict or annotation is dict:
        return {}
    if annotation is bool:
        return True
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is str:
        return "1"
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return next(iter(annotation)).value
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return required_of(annotation)
    return {}


def value_for(field: Any) -> Any:
    """A value that satisfies a field's type and its length and range limits."""
    value = dummy(field.annotation)
    low = {
        a: next((getattr(m, a) for m in field.metadata if hasattr(m, a)), None)
        for a in ("min_length", "ge", "gt")
    }
    if value == "1":  # a plain string; Literal and enum values must stay as they are
        value = "1" * max(low["min_length"] or 0, 1)
    elif isinstance(value, list) and low["min_length"]:
        value = value * low["min_length"]
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        value = max(value, low["ge"] or 0, (low["gt"] or 0) + 1 if low["gt"] is not None else 0)
    return value


def required_of(model: type[BaseModel]) -> dict[str, Any]:
    """Required fields of a model, filled with dummy values; Literal fields get their one value."""
    return {
        (f.alias or k): value_for(f)
        for k, f in model.model_fields.items()
        if k != "action" and f.is_required()
    }


def required_fields(name: str) -> dict[str, Any]:
    return required_of(METAS[name].input_model)


def test_every_spec_operation_is_an_action() -> None:
    assert len(METAS) == 351
    assert {m.http_method for m in METAS.values()} <= {"GET", "POST", "PUT", "DELETE", "PATCH"}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(METAS))
async def test_action_sends_the_documented_request(wire: Wire, name: str) -> None:
    meta = METAS[name]
    result = await make().run({"action": name, **required_fields(name)})
    assert result.success, result.message
    request = wire.last
    assert request.method == meta.http_method
    assert request.url.host == "sandbox.plaid.com"  # the connector's built-in host
    # {consentId} etc. are filled in, never sent literally.
    assert "{" not in request.url.path
    path_regex = re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(meta.http_path))
    assert re.fullmatch(path_regex, request.url.path)
    # Most actions send the client ID, secret and version together; the rest use the default
    # Bearer access token (item-scoped) or no auth at all, so check whichever the action chose.
    if "PLAID-CLIENT-ID" in request.headers:
        for scheme, (key, header) in SCHEMES.items():
            assert request.headers[header] == f"value-of-{key}", scheme
    elif meta.requires_auth:
        assert request.headers["Authorization"] == "Bearer value-of-PLAID_ACCESS_TOKEN"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "category"),
    [(401, ErrorCategory.AUTH), (404, ErrorCategory.BUSINESS)],
)
async def test_the_status_decides_the_error_category(
    wire: Wire, status: int, category: ErrorCategory
) -> None:
    wire.status = status
    result = await make().run({"action": "asset_report_get", **required_fields("asset_report_get")})
    assert not result.success
    assert result.error_category == category


def test_only_the_client_id_and_secret_are_required_to_save_a_config() -> None:
    """The access token is a per-Item credential and the version has a default, so neither may
    be forced on the config form (it marks every non-required key optional)."""
    from node_wire_runtime.tenant_persistence import REQUIRED_SECRETS_BY_CONNECTOR

    assert REQUIRED_SECRETS_BY_CONNECTOR["plaid"] == ["PLAID_API_KEY", "PLAID_SECRET_API_KEY"]
