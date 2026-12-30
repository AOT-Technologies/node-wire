# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""REST failures: the status (the upstream's own when it sent one), the envelope, and ``detail``."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any, ClassVar, Literal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from tenacity import wait_none

from bindings.invoke import ConnectorNotExposed
from bindings.rest_api.app import app, get_factory
from node_wire_runtime import (
    RestAuthError,
    RestConnector,
    RestRateLimited,
    RestResponseOutput,
    RestUnavailable,
    nw_action,
    resilience,
    rest,
)
from node_wire_runtime.manifest import _connector_response_schema
from node_wire_runtime.models import ConnectorResponse, ErrorCategory
from node_wire_runtime.policy import PolicyDenied

_UUID = r"[0-9a-f-]{36}"


def _post(factory: MagicMock, **kwargs: object):  # noqa: ANN202
    app.dependency_overrides[get_factory] = lambda: factory
    try:
        return TestClient(app).post("/connectors/http_generic/request", **kwargs)
    finally:
        app.dependency_overrides.clear()


def _envelope(resp, status: int, code: str, category: str) -> dict:  # noqa: ANN001
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert (body["success"], body["error_code"], body["error_category"]) == (False, code, category)
    assert re.fullmatch(_UUID, body["trace_id"])
    assert body["detail"] == body["message"]  # kept for clients of the plain FastAPI errors
    return body


def test_missing_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    factory = MagicMock()
    factory.is_exposed.return_value = True
    _envelope(_post(factory, json={}), 400, "MISSING_TENANT", "AUTH")


def test_connector_not_exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    factory = MagicMock()
    factory.is_exposed.return_value = True
    factory.get = AsyncMock(side_effect=ConnectorNotExposed("http_generic", "rest"))
    body = _envelope(_post(factory, json={}), 404, "CONNECTOR_NOT_AVAILABLE", "BUSINESS")
    assert body["detail"] == "Connector not available for REST"


# ---- a connector that ran and failed: the upstream's own status -------------------------


class _Input(BaseModel):
    action: Literal["request"] = "request"
    method: str = "GET"
    nested: bool = False


class _InnerInput(BaseModel):
    action: Literal["inner"] = "inner"
    method: str = "GET"


class _NoParams(BaseModel):
    pass


class _StatusConnector(RestConnector):
    """The error map every generated connector gets."""

    connector_id = "upstream_status_test"
    default_base_url = "https://api.example.com"
    output_model = RestResponseOutput
    error_map: ClassVar[dict[type[BaseException], tuple[ErrorCategory, str]]] = {
        httpx.TimeoutException: (ErrorCategory.RETRYABLE, "HTTP_TIMEOUT"),
        httpx.ConnectError: (ErrorCategory.RETRYABLE, "HTTP_CONNECT_ERROR"),
        httpx.HTTPStatusError: (ErrorCategory.BUSINESS, "HTTP_STATUS_ERROR"),
        RestAuthError: (ErrorCategory.AUTH, "HTTP_AUTH_ERROR"),
        RestRateLimited: (ErrorCategory.RETRYABLE, "HTTP_RATE_LIMITED"),
        RestUnavailable: (ErrorCategory.RETRYABLE, "HTTP_UNAVAILABLE"),
    }

    async def _call(self, method: str, trace_id: str) -> Any:
        return await self.execute_rest(
            method=method,
            path_template="/things",
            params=_NoParams(),
            output_model=RestResponseOutput,
            trace_id=trace_id,
            envelope_ok_field="ok",
        )

    @nw_action("request")
    async def request(self, params: _Input, *, trace_id: str) -> RestResponseOutput:
        if params.nested:
            return await self.call_action("inner", {"action": "inner", "method": params.method})
        return await self._call(params.method, trace_id)

    @nw_action("inner")
    async def inner(self, params: _InnerInput, *, trace_id: str) -> RestResponseOutput:
        return await self._call(params.method, trace_id)


Upstream = Callable[..., tuple[httpx.Response, int]]


@pytest.fixture()
def upstream(monkeypatch: pytest.MonkeyPatch) -> Upstream:
    """Call through REST with the upstream giving ``answers`` in turn (the last one repeats).
    Returns REST's response and how often the upstream was called."""
    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "false")
    monkeypatch.setattr(resilience, "wait_exponential", lambda **_: wait_none())
    monkeypatch.setattr(rest, "assert_safe_destination", AsyncMock())

    def call(
        *answers: int | httpx.Response | Exception,
        connector: _StatusConnector | None = None,
        **payload: object,
    ) -> tuple[httpx.Response, int]:
        calls = 0

        def handle(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            answer = answers[min(calls, len(answers) - 1)]
            calls += 1
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer, json={}) if isinstance(answer, int) else answer

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        monkeypatch.setattr(rest, "_shared_client", lambda _trust_env: client)
        factory = MagicMock()
        factory.is_exposed.return_value = True
        factory.get = AsyncMock(return_value=connector or _StatusConnector())
        return _post(factory, json=payload), calls

    return call


@pytest.mark.parametrize(
    ("method", "status", "category", "calls"),
    [
        *[(m, s, "BUSINESS", 1) for m in ("GET", "POST") for s in (400, 403, 404, 409, 422, 500)],
        *[(m, 401, "AUTH", 1) for m in ("GET", "POST")],
        *[(m, 429, "RETRYABLE", 3) for m in ("GET", "POST")],
        *[("GET", s, "RETRYABLE", 3) for s in (502, 503, 504)],
        ("GET", 520, "BUSINESS", 1),  # not a standard code (Cloudflare)
    ],
)
def test_the_upstream_status_is_passed_on(
    upstream: Upstream, method: str, status: int, category: str, calls: int
) -> None:
    resp, made = upstream(status, method=method)
    body = resp.json()
    assert (resp.status_code, body["upstream_status"]) == (status, status)
    assert (body["success"], body["error_category"]) == (False, category)
    assert made == calls


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_gateway_error_on_a_write_does_not_invite_a_retry(
    upstream: Upstream, status: int
) -> None:
    """The write may have run, and a client that retries every 503 would run it twice."""
    answer = httpx.Response(status, headers={"Retry-After": "5"})
    resp, calls = upstream(answer, method="POST")
    body = resp.json()
    assert (resp.status_code, body["upstream_status"], calls) == (400, status, 1)
    assert body["error_category"] == "BUSINESS"
    assert "retry-after" not in resp.headers


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("30", 30),
        ("0", 0),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0),  # already past
        ("Wed, 21 Oct 2015 07:28:00 -0000", 0),  # a date without a zone
        ("soon", None),
        ("-5", None),
        ("1.5", None),
        ("", None),
        (None, None),
    ],
)
def test_the_upstream_retry_after_is_passed_on(
    upstream: Upstream, value: str | None, seconds: int | None
) -> None:
    headers = {} if value is None else {"Retry-After": value}
    resp, _ = upstream(httpx.Response(429, headers=headers), method="POST")
    assert resp.status_code == 429
    got = resp.json()["retry_after_seconds"]
    assert got == seconds
    assert resp.headers.get("retry-after") == (None if seconds is None else str(seconds))


def test_an_upstream_retry_after_date_becomes_seconds(upstream: Upstream) -> None:
    later = format_datetime(datetime.now(timezone.utc) + timedelta(hours=1), usegmt=True)
    resp, _ = upstream(httpx.Response(429, headers={"Retry-After": later}))
    assert 3500 < int(resp.headers["retry-after"]) <= 3600


@pytest.mark.parametrize("status", [403, 503])
def test_retry_after_on_other_statuses_and_nested_calls(upstream: Upstream, status: int) -> None:
    resp, _ = upstream(httpx.Response(status, headers={"Retry-After": "7"}), nested=True)
    assert (resp.status_code, resp.headers["retry-after"]) == (status, "7")
    assert resp.json()["retry_after_seconds"] == 7


def test_after_retries_the_last_status_counts(upstream: Upstream) -> None:
    resp, calls = upstream(503, 503, 404)
    assert (resp.status_code, resp.json()["upstream_status"], calls) == (404, 404, 3)
    resp, calls = upstream(503, httpx.ConnectError("refused"))
    assert (resp.status_code, resp.json()["upstream_status"], calls) == (503, None, 3)


def test_a_nested_call_passes_the_status_up(upstream: Upstream) -> None:
    resp, _ = upstream(404, nested=True)
    assert (resp.status_code, resp.json()["upstream_status"]) == (404, 404)


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (httpx.ConnectError("refused"), 503),
        (httpx.ReadTimeout("slow"), 503),
        (httpx.Response(200, json={"ok": False, "error": "no"}), 500),
        # What a sign-in token request that got a 400 raises (auth/oauth2.py).
        (ValueError("OAuth2 token request failed (HTTP 400)"), 500),
        # Some connectors raise for a redirect.
        (
            httpx.HTTPStatusError(
                "moved", request=httpx.Request("GET", "https://x"), response=httpx.Response(302)
            ),
            400,
        ),
    ],
)
def test_without_an_upstream_error_status_the_category_decides(
    upstream: Upstream, answer: httpx.Response | Exception, status: int
) -> None:
    resp, _ = upstream(answer)
    assert (resp.status_code, resp.json()["upstream_status"]) == (status, None)
    assert resp.json()["success"] is False


def test_calls_that_never_reach_the_upstream_have_no_upstream_status(upstream: Upstream) -> None:
    resp, calls = upstream(404, method=["not a string"])
    assert (resp.status_code, resp.json()["error_code"], calls) == (400, "VALIDATION_ERROR", 0)
    assert resp.json()["upstream_status"] is None

    hook = MagicMock()
    hook.check.side_effect = PolicyDenied("no")
    resp, calls = upstream(404, connector=_StatusConnector(policy_hook=hook))
    assert (resp.status_code, resp.json()["error_code"], calls) == (401, "POLICY_DENIED", 0)
    assert resp.json()["upstream_status"] is None


def test_an_open_circuit_breaker_has_no_upstream_status(upstream: Upstream) -> None:
    connector = _StatusConnector()
    for _ in range(connector._breaker_fail_max):
        assert upstream(503, connector=connector)[0].json()["upstream_status"] == 503
    resp, calls = upstream(404, connector=connector)
    assert (calls, resp.json()["upstream_status"]) == (0, None)
    assert resp.status_code == 500


def test_success_is_unchanged(upstream: Upstream) -> None:
    resp, _ = upstream(201)
    assert (resp.status_code, resp.json()["success"]) == (200, True)
    assert resp.json()["upstream_status"] is None


def test_the_mcp_output_schema_lists_every_response_field() -> None:
    schema = _connector_response_schema(RestResponseOutput)
    assert set(schema["properties"]) == set(ConnectorResponse.model_fields)
