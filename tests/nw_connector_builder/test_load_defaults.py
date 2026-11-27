# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""A schema ``default`` that doesn't match its schema is dropped, not fatal.

JSON Schema makes ``default`` an annotation; openapi-spec-validator rejects a mismatch, which
used to drop every operation using the schema (Persona: ``default: []`` on string items).
"""

from __future__ import annotations

from pathlib import Path

from nw_connector_builder.load import drop_mismatched_defaults, load_openapi_document

SPEC = """openapi: 3.1.0
info: {title: Defaults, version: '1'}
servers:
  - url: https://api.example/{v}
    variables:
      v: {default: v1, enum: [v1, v2]}
paths:
  /things:
    get:
      operationId: list-things
      parameters:
        - name: limit
          in: query
          schema: {type: integer, default: 10}
      responses:
        '200':
          description: ok
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Thing'
components:
  schemas:
    Thing:
      type: object
      properties:
        sanitize:
          type: array
          items:
            type: string
            default: []
        mode:
          type: string
          enum: [a, b]
          default: c
        name:
          type: string
          default: n
"""


def test_operations_using_a_bad_default_are_kept_and_the_default_dropped(tmp_path: Path) -> None:
    spec = tmp_path / "openapi.yaml"
    spec.write_text(SPEC, encoding="utf-8")
    doc, _ = load_openapi_document(str(spec))
    assert "get" in doc["paths"]["/things"]
    assert not doc.get("x-nw-invalid-operations")
    props = doc["components"]["schemas"]["Thing"]["properties"]
    assert "default" not in props["sanitize"]["items"]  # [] is not a string
    assert "default" not in props["mode"]  # c is not in the enum
    assert props["name"]["default"] == "n"  # valid defaults stay
    param = doc["paths"]["/things"]["get"]["parameters"][0]
    assert param["schema"]["default"] == 10
    assert doc["servers"][0]["variables"]["v"]["default"] == "v1"  # not a schema: untouched


def test_drop_mismatched_defaults_labels_and_shares() -> None:
    shared = {"type": "string", "default": 5}
    doc = {
        "openapi": "3.0.3",
        "paths": {"/a": {"get": {"parameters": [{"schema": shared}, {"schema": shared}]}}},
        "components": {"schemas": {"S": {"type": "string", "nullable": True, "default": None}}},
    }
    assert drop_mismatched_defaults(doc) == ["parameters"]  # the shared schema counted once
    assert "default" not in shared
    assert doc["components"]["schemas"]["S"]["default"] is None  # nullable: null is valid (3.0)
