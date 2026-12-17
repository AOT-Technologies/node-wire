# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Build report (stdout + report.json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nw_connector_builder import __version__
from nw_connector_builder.derive.operations import DeriveResult


MAX_REPAIRS = 500  # a huge spec can carry thousands; the report keeps the first ones and a count


def build_report(
    *,
    connector_id: str,
    meta: dict[str, Any],
    result: DeriveResult | None,
    gate: dict[str, Any] | None = None,
    mcp: dict[str, Any] | None = None,
    wire: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "id": connector_id,
        "spec_source": meta.get("origin"),
        "spec_version": meta.get("spec_version"),
        "generator_version": __version__,
        "spec_content_hash": meta.get("content_hash"),
        "error": error,
    }
    report: dict[str, Any] = {"summary": summary}
    repairs = list(meta.get("repairs") or [])
    if "input_operations" in meta:
        summary["input_operations"] = meta["input_operations"]
    if repairs:
        summary["repaired"] = len(repairs)
        report["repairs"] = repairs[:MAX_REPAIRS]
        if len(repairs) > MAX_REPAIRS:
            report["repairs"].append({"rule": "more", "more": len(repairs) - MAX_REPAIRS})

    if result is not None:
        summary.update(
            {
                "total_operations": result.total_operations,
                "generated": len(result.actions),
                "soft_dropped": len(result.drops),
                "deprecated": sum(1 for a in result.actions if a.deprecated),
                "coverage_warning": result.coverage_warning,
                "default_base_url": result.default_base_url,
            }
        )
        if result.static_headers:
            report["headers"] = dict(result.static_headers)
        report["generated_actions"] = [
            {
                "name": a.name,
                "method": a.method,
                "path": a.path,
                "auth": a.auth,
                # Omit when using connector default.
                **({"auth_scheme": a.auth_scheme_name} if a.auth_scheme_name else {}),
            }
            for a in result.actions
        ]
        report["skipped"] = [
            {
                "method": d.method,
                "path": d.path,
                "operation_id": d.operation_id,
                "reason": d.reason,
            }
            for d in result.drops
        ]
        report["auth"] = {
            "scheme_name": result.auth_plan.scheme_name,
            "provider": result.auth_plan.provider,
            "tier": result.auth_plan.tier,
            "secret_key": result.auth_plan.secret_key,
            "secret_keys": result.auth_plan.secret_keys,
            "yaml": result.auth_plan.yaml_block,
            "notes": result.auth_plan.notes,
        }
        if result.extra_auth_plans:
            # Non-default schemes used by >=1 generated action.
            report["auth"]["extra_schemes"] = {
                name: {
                    "provider": plan.provider,
                    "tier": plan.tier,
                    "secret_key": plan.secret_key,
                    "secret_keys": plan.secret_keys,
                    "yaml": plan.yaml_block,
                    "notes": plan.notes,
                }
                for name, plan in result.extra_auth_plans.items()
            }
        report["notes"] = result.notes

    if gate is not None:
        report["gate"] = gate
    if mcp is not None:
        report["mcp"] = mcp
    if wire is not None:
        report["wire"] = wire

    return report


def print_report(report: dict[str, Any]) -> None:
    s = report.get("summary") or {}
    print(f"nw-connector-builder report — id={s.get('id')}")
    print(f"  source: {s.get('spec_source')} ({s.get('spec_version')})")
    if s.get("error"):
        print(f"  ERROR: {s['error']}")
    if "generated" in s:
        print(
            f"  operations: {s.get('generated')}/{s.get('total_operations')} generated, "
            f"{s.get('soft_dropped')} soft-dropped"
        )
        if s.get("coverage_warning"):
            print("  WARNING: usable operations < 50% of document operations")
    if s.get("repaired"):
        print(f"  repaired: {s['repaired']} spec defect(s) fixed so the validator accepts it")
    for r in report.get("repairs") or []:
        print(f"    ~ {r.get('rule')} {r.get('where') or ''}: {r.get('reason') or r.get('more')}")
    for a in report.get("generated_actions") or []:
        print(f"    + {a['method']} {a['path']} → {a['name']}")
    for d in report.get("skipped") or []:
        print(f"    - {d['method']} {d['path']}: {d['reason']}")
    for name, value in (report.get("headers") or {}).items():
        print(f"  header: {name}: {value}")
    auth = report.get("auth")
    if auth:
        # Do not print secret_key (env name) — keep it in report.json only.
        print(f"  auth: provider={auth.get('provider')}")
        for note in auth.get("notes") or []:
            print(f"    NOTE: {note}")
    for note in report.get("notes") or []:
        print(f"  NOTE: {note}")
    gate = report.get("gate")
    if gate:
        print(f"  gate: {gate}")
    mcp = report.get("mcp")
    if mcp:
        print(f"  mcp: {mcp}")
    wire = report.get("wire")
    if wire:
        print(f"  wire: {wire}")


def write_report(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
