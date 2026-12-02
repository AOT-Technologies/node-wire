# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Run every action against a mock HTTP transport, so no Experian account is needed (CI has none).

Each action gets the smallest input its own schema accepts (required fields only, from the field
types), so one test covers all of them and a new spec operation is covered automatically.
"""

from __future__ import annotations

import base64
import json
import re
import types
import typing
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from node_wire_experian_businesses.logic import ExperianBusinessesConnector
from node_wire_runtime import rest
from node_wire_runtime.auth import StaticTokenAuthProvider
from node_wire_runtime.models import ErrorCategory

METAS = ExperianBusinessesConnector.nw_action_metas()
API_ROOT = "/businessinformation/businesses"


class Secrets:
    def get_secret(self, key: str) -> str:
        return {"EXPERIAN_BUSINESSES_ACCESS_TOKEN": "tok-123"}[key]


class Wire:
    """What the mock Experian saw, and what it answers next."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.json: Any = {"ok": True}
        self.content: bytes | None = None
        self.headers: dict[str, str] = {}
        self.error: type[httpx.TimeoutException] | type[httpx.TransportError] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error("simulated", request=request)
        if self.content is not None:
            return httpx.Response(self.status, content=self.content, headers=self.headers)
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


def make() -> ExperianBusinessesConnector:
    secrets = Secrets()
    return ExperianBusinessesConnector(
        secret_provider=secrets,
        auth_provider=StaticTokenAuthProvider(
            secret_provider=secrets,
            secret_key="EXPERIAN_BUSINESSES_ACCESS_TOKEN",
            prefix="Bearer",
        ),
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


def value_for(field: Any) -> Any:
    """A value that satisfies a field's type and its minimum length."""
    value = dummy(field.annotation)
    if isinstance(value, str):
        value = "1" * max([getattr(m, "min_length", 0) or 0 for m in field.metadata] + [1])
    return value


def required_fields(name: str) -> dict[str, Any]:
    fields = METAS[name].input_model.model_fields
    return {k: value_for(f) for k, f in fields.items() if k != "action" and f.is_required()}


def test_every_spec_operation_is_an_action() -> None:
    assert len(METAS) == 36
    assert {m.http_method for m in METAS.values()} == {"POST"}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(METAS))
async def test_action_sends_the_documented_request(wire: Wire, name: str) -> None:
    meta = METAS[name]
    inputs = required_fields(name)
    result = await make().run({"action": name, **inputs})
    assert result.success, result.message
    request = wire.last
    assert request.method == "POST"
    assert re.fullmatch(re.escape(API_ROOT + meta.http_path), request.url.path)
    if meta.requires_auth:
        assert request.headers["Authorization"] == "Bearer tok-123"
    body = json.loads(request.content)
    aliases = {k: (f.alias or k) for k, f in meta.input_model.model_fields.items()}
    for field in inputs:
        assert aliases[field] in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "category"),
    [(401, ErrorCategory.AUTH), (404, ErrorCategory.BUSINESS)],
)
async def test_the_status_decides_the_error_category(
    wire: Wire, status: int, category: ErrorCategory
) -> None:
    wire.status = status
    result = await make().run({"action": "search", **required_fields("search")})
    assert not result.success
    assert result.error_category == category


# ---- HTML and PDF reports: Experian wraps them in JSON, with the document in `results` -------

DOCUMENT_ACTIONS = {
    "premierprofileshtml": "html",
    "premierprofilespdf": "pdf",
    "intelliscoreplushtml": "html",
    "intelliscorepluspdf": "pdf",
    "bcihtml": "html",
    "bcipdf": "pdf",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "kind"), sorted(DOCUMENT_ACTIONS.items()))
async def test_html_and_pdf_reports_come_back_in_the_results_field(
    wire: Wire, name: str, kind: str
) -> None:
    """The spec says the HTML is "wrapped inside JSON" and the PDF is "Base64 encoded and wrapped
    inside JSON": the document is the string in `results`, so a caller decodes it."""
    document = b"%PDF-1.7 fake" if kind == "pdf" else b"<html><body>report</body></html>"
    results = base64.b64encode(document).decode() if kind == "pdf" else document.decode()
    wire.json = {"requestId": "r-1", "success": True, "comments": "", "results": results}
    result = await make().run({"action": name, **required_fields(name)})
    assert result.success, result.message
    assert result.data["requestId"] == "r-1"
    assert result.data["results"] == results
    if kind == "pdf":
        assert base64.b64decode(result.data["results"]) == document


@pytest.mark.asyncio
async def test_a_report_that_is_not_json_fails_clearly_instead_of_returning_garbage(
    wire: Wire,
) -> None:
    wire.content = b"%PDF-1.7 raw bytes"
    wire.headers = {"content-type": "application/pdf"}
    result = await make().run(
        {"action": "premierprofilespdf", **required_fields("premierprofilespdf")}
    )
    assert not result.success
    assert "non-JSON body" in result.message


# ---- retries: a write that timed out after it was sent may have run, and Experian bills per report


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.WriteTimeout])
async def test_a_report_request_that_timed_out_after_it_was_sent_is_not_repeated(
    wire: Wire, error: type[httpx.TimeoutException]
) -> None:
    wire.error = error
    result = await make().run({"action": "premierprofiles", **required_fields("premierprofiles")})
    assert not result.success
    assert len(wire.requests) == 1  # a retry could buy the same report twice
    assert result.error_category != ErrorCategory.RETRYABLE
    assert "not retried" in result.message


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ConnectTimeout, httpx.ConnectError, httpx.PoolTimeout])
async def test_a_request_that_never_left_is_retried(
    wire: Wire, error: type[httpx.TransportError]
) -> None:
    wire.error = error
    result = await make().run({"action": "premierprofiles", **required_fields("premierprofiles")})
    assert not result.success
    assert len(wire.requests) > 1  # nothing was sent, so repeating is safe
    assert result.error_category == ErrorCategory.RETRYABLE


def test_the_lending_profile_is_only_the_credit_reads_the_prd_needs() -> None:
    """PRD scope: search, scores, Premier Profile, liens, judgments and credit status. No HTML or
    PDF documents, and nothing else that is billed."""
    path = Path(__file__).resolve().parents[4] / "expose/experian_businesses/experian-lending.yaml"
    actions = set(yaml.safe_load(path.read_text(encoding="utf-8"))["actions"])
    assert actions == {"search", "scores", "premierprofiles", "liens", "judgments", "creditstatus"}
    assert actions <= set(METAS)
    assert not actions & set(DOCUMENT_ACTIONS)
