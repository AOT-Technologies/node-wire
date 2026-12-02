# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""URL specs: blob links, web pages, and split specs (relative file $refs) fetched by URL."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from nw_connector_builder import load
from nw_connector_builder.load import SpecLoadError, load_openapi_document, raw_file_url

ROOT_URL = "https://specs.example/api/v1/openapi.yaml"
ROOT = """openapi: 3.0.3
info: {title: Split, version: '1'}
servers: [{url: 'https://api.example/v1'}]
paths:
  /widgets:
    $ref: paths/widgets.yaml
"""
FILES = {
    "https://specs.example/api/v1/paths/widgets.yaml": """get:
  operationId: list-widgets
  responses:
    '200':
      description: ok
      content:
        application/json:
          schema:
            $ref: ../components/widget.yaml
""",
    "https://specs.example/api/v1/components/widget.yaml": """type: object
properties:
  id: {type: string}
""",
}


@pytest.fixture()
def fake_web(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    fetched: list[str] = []

    async def safe(url: str) -> None:
        return None

    async def get(self: Any, url: str, **_: Any) -> httpx.Response:
        fetched.append(url)
        if url == ROOT_URL:
            body = ROOT
        elif url in FILES:
            body = FILES[url]
        else:
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, text=body, request=httpx.Request("GET", url))

    import node_wire_runtime.http_safety as http_safety

    monkeypatch.setattr(http_safety, "assert_safe_destination", safe)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return fetched


def test_blob_links_become_raw_file_links() -> None:
    assert raw_file_url("https://github.com/o/r/blob/main/2026/openapi.yaml") == (
        "https://raw.githubusercontent.com/o/r/main/2026/openapi.yaml"
    )
    assert raw_file_url("https://gitlab.com/g/p/-/blob/main/api.yaml") == (
        "https://gitlab.com/g/p/-/raw/main/api.yaml"
    )
    assert raw_file_url(ROOT_URL) == ROOT_URL


def test_split_spec_by_url_fetches_referenced_files(fake_web: list[str]) -> None:
    resolved, meta = load_openapi_document(ROOT_URL)
    assert meta["from_url"] is True and meta["origin"] == ROOT_URL
    op = resolved["paths"]["/widgets"]["get"]
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["properties"]["id"]["type"] == "string"
    assert sorted(fake_web) == sorted([ROOT_URL, *FILES])  # each file fetched once


def test_split_spec_refs_must_stay_in_the_specs_folder(
    fake_web: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        FILES,
        "https://specs.example/api/v1/paths/widgets.yaml",
        "get:\n  $ref: ../../../secret.yaml\n",
    )
    with pytest.raises(SpecLoadError, match="outside its folder"):
        load_openapi_document(ROOT_URL)


def test_a_web_page_is_refused_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        load, "_fetch_url_bytes_sync", lambda url: b"\n<!DOCTYPE html><html></html>"
    )
    with pytest.raises(SpecLoadError, match="web page"):
        load_openapi_document("https://github.com/o/r/blob/main/openapi.yaml")


def test_a_valid_local_split_spec_is_validated_on_the_reference_graph(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-validation gets the root's file URI, so relative file $refs resolve and a valid
    split spec never falls back to validating the fully inlined tree part by part."""
    (tmp_path / "paths").mkdir()
    (tmp_path / "components").mkdir()
    (tmp_path / "openapi.yaml").write_text(ROOT, encoding="utf-8")
    (tmp_path / "paths" / "widgets.yaml").write_text(
        FILES["https://specs.example/api/v1/paths/widgets.yaml"], encoding="utf-8"
    )
    (tmp_path / "components" / "widget.yaml").write_text(
        FILES["https://specs.example/api/v1/components/widget.yaml"], encoding="utf-8"
    )

    def fallback(_resolved: Any) -> None:
        raise AssertionError("a valid split spec must pass pre-validation")

    monkeypatch.setattr(load, "_validate_dropping_invalid_parts", fallback)
    resolved, _ = load_openapi_document(str(tmp_path / "openapi.yaml"))
    assert "/widgets" in resolved["paths"]
