# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Run every action against a mock HTTP transport, so no Fineract is needed (CI has none).

Each action gets the smallest input its own schema accepts (required fields only, from the
field types), so one test covers all of them and a new spec operation is covered automatically.
"""

from __future__ import annotations

import re
import types
import typing
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from node_wire_fineract.logic import FineractConnector
from node_wire_runtime import rest
from node_wire_runtime.auth import StaticTokenAuthProvider
from node_wire_runtime.models import ErrorCategory

METAS = FineractConnector.nw_action_metas()
API_ROOT = "/fineract-provider/api"


class Secrets:
    def get_secret(self, key: str) -> str:
        return {"FINERACT_BASIC_AUTH": "user:pass", "FINERACT_API_KEY": "default"}[key]


class Wire:
    """What the mock Fineract saw, and what it answers next."""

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


def make() -> FineractConnector:
    secrets = Secrets()
    return FineractConnector(
        secret_provider=secrets,
        auth_providers={
            "basicAuth": StaticTokenAuthProvider(
                secret_provider=secrets,
                secret_key="FINERACT_BASIC_AUTH",
                prefix="Basic",
                encoding="base64",
            ),
            "tenantid": StaticTokenAuthProvider(
                secret_provider=secrets,
                secret_key="FINERACT_API_KEY",
                header_name="fineract-platform-tenantid",
                prefix="",
            ),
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
    return {}


def minimal_input(name: str) -> dict[str, Any]:
    fields = METAS[name].input_model.model_fields
    return {
        "action": name,
        **{k: dummy(f.annotation) for k, f in fields.items() if k != "action" and f.is_required()},
    }


def path_pattern(template: str) -> str:
    """The regex a path template matches once its {placeholders} are filled in."""
    return API_ROOT + re.sub(r"\\\{.*?\\\}", "[^/]+", re.escape(template))


def test_every_spec_operation_is_an_action() -> None:
    assert len(METAS) == 971


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(METAS))
async def test_action_sends_the_documented_request(wire: Wire, name: str) -> None:
    meta = METAS[name]
    result = await make().run(minimal_input(name))
    assert result.success, result.message
    request = wire.last
    assert request.method == meta.http_method
    assert re.fullmatch(path_pattern(meta.http_path), request.url.raw_path.split(b"?")[0].decode())
    if meta.requires_auth:
        assert request.headers["Authorization"].startswith("Basic ")
        assert request.headers["fineract-platform-tenantid"] == "default"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "category"),
    [(401, ErrorCategory.AUTH), (404, ErrorCategory.BUSINESS)],
)
async def test_the_status_decides_the_error_category(
    wire: Wire, status: int, category: str
) -> None:
    wire.status = status
    result = await make().run(minimal_input("retrieve_all_clients"))
    assert not result.success
    assert result.error_category == category


def test_the_lending_profile_is_only_the_eight_reads() -> None:
    """PRD scope: the lending agent reads clients, accounts and loans; nothing is written."""
    path = Path(__file__).resolve().parents[4] / "expose/fineract/fineract-lending.yaml"
    actions = set(yaml.safe_load(path.read_text(encoding="utf-8"))["actions"])
    assert len(actions) == 8
    assert actions <= set(METAS)
    assert {METAS[a].http_method for a in actions} == {"GET"}
