# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Tier 1 spec repairs: defects that failed the build or soft-dropped operations are fixed and reported."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from nw_connector_builder.derive import derive_operations
from nw_connector_builder.load import SpecLoadError, load_openapi_document
from nw_connector_builder.pipeline import run_build
from nw_connector_builder.report import MAX_REPAIRS, build_report
from nw_connector_builder.repair import count_operations, repair_document

BROKEN = """openapi: 3.0.3
info:
  title: Broken
  version: '1'
  externalDocs: {url: 'https://docs.example'}
servers:
  - url: https://api.example
paths:
  /plain:
    get:
      operationId: plain
      responses:
        '200': {}
  /loans/{id}:
    delete:
      operationId: remove_loan
      parameters:
        - {name: id, in: path, required: true, schema: {type: string}}
        - {name: loanId, in: path, required: true, schema: {type: string}}
      responses:
        '204': {description: gone}
"""

CLEAN = """openapi: 3.0.3
info: {title: Clean, version: '1'}
servers:
  - url: https://api.example
paths:
  /things/{id}:
    get:
      operationId: get_thing
      parameters:
        - {name: id, in: path, required: true, schema: {type: string}}
      responses:
        '200': {description: ok}
"""


def _load(tmp_path: Path, text: str):
    path = tmp_path / "spec.yaml"
    path.write_text(text, encoding="utf-8")
    return load_openapi_document(str(path))


def _rules(meta: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in meta["repairs"]:
        out.setdefault(r["rule"], []).append(r)
    return out


def test_every_operation_survives_and_each_repair_is_reported(tmp_path: Path) -> None:
    doc, meta = _load(tmp_path, BROKEN)
    rules = _rules(meta)

    assert [r["where"] for r in rules["info-external-docs"]] == ["/info/externalDocs"]
    assert doc["externalDocs"] == {"url": "https://docs.example"}
    assert "externalDocs" not in doc["info"]

    assert rules["response-description"][0]["where"] == "/paths/~1plain/get/responses/200"
    assert doc["paths"]["/plain"]["get"]["responses"]["200"]["description"] == "Default response"

    stray = rules["stray-path-parameter"]
    assert [r["before"]["name"] for r in stray] == ["loanId"]
    params = doc["paths"]["/loans/{id}"]["delete"]["parameters"]
    assert [p["name"] for p in params] == ["id"]

    assert meta["input_operations"] == 2
    result = derive_operations(doc, connector_id="broken")
    assert result.total_operations == 2
    assert len(result.actions) == 2
    assert result.drops == []


def test_repairing_twice_changes_nothing(tmp_path: Path) -> None:
    doc, _meta = _load(tmp_path, BROKEN)
    again = copy.deepcopy(doc)
    assert repair_document(again) == []
    assert again == doc


def test_a_spec_with_nothing_wrong_is_not_touched(tmp_path: Path) -> None:
    _doc, meta = _load(tmp_path, CLEAN)
    assert meta["repairs"] == []


def test_a_path_variable_without_a_matching_parameter_is_left_for_a_human(tmp_path: Path) -> None:
    # No resemblance between the names, so even Tier 2 does not guess.
    doc = {
        "openapi": "3.0.3",
        "paths": {
            "/c/{id}": {
                "get": {
                    "parameters": [{"name": "other", "in": "path", "required": True}],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    assert repair_document(doc) == []
    assert len(doc["paths"]["/c/{id}"]["get"]["parameters"]) == 1


def test_a_path_level_parameter_that_the_url_uses_is_kept() -> None:
    doc = {
        "openapi": "3.0.3",
        "paths": {
            "/c/{id}.json": {
                "parameters": [{"name": "id", "in": "path", "required": True}],
                "get": {"responses": {"200": {"description": "ok"}}},
            }
        },
    }
    assert repair_document(doc) == []
    assert count_operations(doc) == 1


def test_a_build_reports_what_it_repaired(tmp_path: Path) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text(BROKEN, encoding="utf-8")
    report_path = tmp_path / "report.json"

    code = run_build(
        spec=str(spec),
        connector_id="broken",
        node_wire_root=tmp_path,
        check_only=True,
        no_mcp=True,
        report_path=report_path,
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert code == 0
    assert report["gate"]["ok"] is True
    summary = report["summary"]
    assert (summary["input_operations"], summary["generated"], summary["soft_dropped"]) == (2, 2, 0)
    assert summary["repaired"] == 3
    assert {r["rule"] for r in report["repairs"]} == {
        "info-external-docs",
        "response-description",
        "stray-path-parameter",
    }


def test_the_report_keeps_the_first_repairs_and_counts_the_rest() -> None:
    repairs = [{"rule": "r", "where": f"/{i}"} for i in range(MAX_REPAIRS + 7)]
    report = build_report(connector_id="x", meta={"repairs": repairs}, result=None)
    assert report["summary"]["repaired"] == MAX_REPAIRS + 7
    assert len(report["repairs"]) == MAX_REPAIRS + 1
    assert report["repairs"][-1] == {"rule": "more", "more": 7}
    assert "repairs" not in build_report(connector_id="x", meta={}, result=None)


# Tier 2: the guessed fixes, each taken from the Companies House Swagger spec.
GUESSED = """swagger: '2.0'
info: {title: Guessed, version: '1'}
host: api.example
schemes: [https]
paths:
  /company/{companyNumber}:
    get:
      operationId: profile
      parameters:
        - {name: company_number, in: path, required: true, type: string}
      responses:
        '200': {description: ok}
  /charges/{id}:
    get:
      operationId: charges
      parameters:
        - {name: id, paramType: path, required: true, type: string}
        - {title: start_index, paramType: query, type: integer}
        - {name: kinds, in: query, type: list}
        - {name: flag, in: query, type: query}
      responses:
        '200':
          description: ok
          schema:
            type: object
            properties:
              links: {type: object, properties: {self: {type: string, notifications: string}}}
"""


def test_guessed_fixes_keep_every_operation_and_say_they_are_guesses(tmp_path: Path) -> None:
    doc, meta = _load(tmp_path, GUESSED)
    rules = _rules(meta)

    assert {k for k, v in rules.items() if v[0]["tier"] == 2} == {
        "path-variable-rename",
        "param-location",
        "param-name",
        "type-alias",
        "param-type",
    }
    assert all(r["reason"].endswith("(guess)") for r in meta["repairs"] if r["tier"] == 2)
    assert rules["unknown-schema-keyword"][0]["tier"] == 1
    assert (
        doc["paths"]["/company/{companyNumber}"]["get"]["parameters"][0]["name"] == "companyNumber"
    )
    kinds = doc["paths"]["/charges/{id}"]["get"]["parameters"][2]["schema"]
    assert kinds == {"type": "array", "items": {}}

    result = derive_operations(doc, connector_id="guessed")
    assert (len(result.actions), result.drops) == (2, [])
    assert meta["input_operations"] == 2


def test_a_rename_needs_one_clear_match() -> None:
    def spec(*names: str) -> dict:
        params = [{"name": n, "in": "path", "required": True} for n in names]
        return {
            "openapi": "3.0.3",
            "paths": {"/c/{companyNumber}": {"get": {"parameters": params, "responses": {}}}},
        }

    two = spec("company_number", "companynumber")
    assert repair_document(two) == []
    assert two["paths"]["/c/{companyNumber}"]["get"]["parameters"][0]["name"] == "company_number"
    one = spec("company-number")
    assert repair_document(one)[0].rule == "path-variable-rename"
    assert one["paths"]["/c/{companyNumber}"]["get"]["parameters"][0]["name"] == "companyNumber"


def test_unknown_schema_keywords_are_only_removed_from_3_0_documents() -> None:
    def spec(version: str) -> dict:
        schema = {"type": "string", "notifications": "string"}
        return {
            "openapi": version,
            "paths": {
                "/a": {
                    "get": {
                        "responses": {
                            "200": {"description": "ok", "content": {"x/y": {"schema": schema}}}
                        }
                    }
                }
            },
        }

    assert [r.rule for r in repair_document(spec("3.0.3"))] == ["unknown-schema-keyword"]
    assert repair_document(spec("3.1.0")) == []


LOCALHOST = """swagger: '2.0'
info: {title: Merged, version: '1'}
host: api.example
schemes: [https]
paths:
  /items:
    get:
      operationId: items
      responses:
        '200':
          description: ok
          schema: {$ref: '%s'}
definitions:
  Item: {type: object, properties: {id: {type: string}}}
"""


def test_a_localhost_ref_into_the_same_document_is_pointed_at_it(tmp_path: Path) -> None:
    doc, meta = _load(tmp_path, LOCALHOST % "http://127.0.0.1:10000/items.json#/definitions/Item")

    (repair,) = meta["repairs"]
    assert (repair["rule"], repair["tier"]) == ("localhost-ref", 2)
    assert repair["before"] == ["http://127.0.0.1:10000/items.json#/definitions/Item"]
    result = derive_operations(doc, connector_id="merged")
    assert (len(result.actions), result.drops) == (1, [])


@pytest.mark.parametrize(
    "ref",
    [
        "https://evil.example/items.json#/definitions/Item",  # not a local host
        "http://localhost:1/items.json#/definitions/Nope",  # nothing to point at
        "http://localhost:1/items.json",  # a whole file, not a pointer
    ],
)
def test_other_remote_refs_are_still_refused(tmp_path: Path, ref: str) -> None:
    with pytest.raises(SpecLoadError, match="Remote"):
        _load(tmp_path, LOCALHOST % ref)
