# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Orchestration: load → derive → stage → gate → promote → mcp → wire."""

from __future__ import annotations

import logging
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from nw_connector_builder.codegen import CodegenFormatError, ruff_config_for, write_staging
from nw_connector_builder.derive import derive_operations
from nw_connector_builder.derive.operations import DeriveError
from nw_connector_builder.gate import run_gate
from nw_connector_builder.load import SpecLoadError, load_openapi_document
from nw_connector_builder.mcp_handoff import run_mcp_handoff
from nw_connector_builder.options import apply_auth_override, parse_headers
from nw_connector_builder.promote import PromoteError, assert_generator_owned, promote
from nw_connector_builder.report import build_report, print_report, write_report
from nw_connector_builder.wire import WireError, apply_wire

logger = logging.getLogger(__name__)


class BuildError(Exception):
    """Hard build failure (exit 1)."""


class UsageError(Exception):
    """CLI usage error (exit 2)."""


def run_build(
    *,
    spec: str,
    connector_id: str,
    node_wire_root: Path,
    wire: bool = False,
    force: bool = False,
    no_mcp: bool = False,
    base_url: str | None = None,
    report_path: Path | None = None,
    auth: str | None = None,
    headers: list[str] | dict[str, str] | None = None,
    check_only: bool = False,
    scratch_dir: Path | None = None,
    on_loaded: Callable[[], None] | None = None,
) -> int:
    """Return process exit code (0 success, 1 hard/post-promote failure).

    ``auth``: ``--auth`` (``bearer`` / ``header:<name>`` / ``query:<name>``) for a spec that
    declares no auth. ``check_only``: stop after the gate, promote nothing (the report is written
    to ``report_path``; the staged package is copied to ``scratch_dir`` when given).
    ``on_loaded``: called once the spec is downloaded, resolved and validated, before codegen
    (``nw gen-all`` shows loading as its own stage). ``headers``: ``--header NAME=VALUE`` strings (or a parsed mapping) sent
    on every request.
    """
    abort_report_path = report_path or (Path.cwd() / "report.json")
    try:
        static_headers = headers if isinstance(headers, dict) else parse_headers(headers)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc

    # Before deriving, staging, or importing anything: the gate imports the
    # generated module in-process, so a colliding id would mutate global runtime
    # state (its declare_secret_shape call) even on a build that never promotes.
    try:
        assert_generator_owned(node_wire_root, connector_id)
    except PromoteError as exc:
        raise UsageError(str(exc)) from exc
    result = None
    meta: dict = {"origin": spec}

    try:
        doc, meta = load_openapi_document(spec, base_url_override=base_url)
        if on_loaded is not None:
            on_loaded()
        auth_note = None
        if auth:
            try:
                auth_note = apply_auth_override(doc, auth)
            except ValueError as exc:
                raise UsageError(str(exc)) from exc
        result = derive_operations(doc, connector_id=connector_id, base_url_override=base_url)
        if auth_note:
            result.notes.append(auth_note)
        result.static_headers = dict(static_headers)
    except SpecLoadError as exc:
        report = build_report(
            connector_id=connector_id,
            meta=exc.meta or meta,
            result=None,
            error=str(exc),
        )
        print_report(report)
        write_report(report, abort_report_path)
        raise BuildError(str(exc)) from exc
    except DeriveError as exc:
        report = build_report(connector_id=connector_id, meta=meta, result=None, error=str(exc))
        print_report(report)
        write_report(report, abort_report_path)
        raise BuildError(str(exc)) from exc

    staging_root = Path(tempfile.mkdtemp(prefix=f"nw-cb-{connector_id}-"))
    exit_code = 0
    try:
        preliminary = build_report(connector_id=connector_id, meta=meta, result=result)
        try:
            write_staging(
                staging_root,
                connector_id,
                result,
                preliminary,
                ruff_config=ruff_config_for(node_wire_root),
            )
        except CodegenFormatError as exc:
            report = build_report(
                connector_id=connector_id, meta=meta, result=result, error=str(exc)
            )
            print_report(report)
            write_report(report, abort_report_path)
            raise BuildError(str(exc)) from exc

        gate = run_gate(staging_root, connector_id)
        gate_info = {
            "ok": gate.ok,
            "import_ok": gate.import_ok,
            "pytest_ok": gate.pytest_ok,
            "message": gate.message,
            "pytest_output": gate.pytest_output[-4000:] if gate.pytest_output else "",
        }
        if check_only:
            report = build_report(
                connector_id=connector_id,
                meta=meta,
                result=result,
                gate=gate_info,
                error=None if gate.ok else gate.message,
            )
            print_report(report)
            write_report(report, abort_report_path)
            if scratch_dir is not None:
                shutil.rmtree(scratch_dir, ignore_errors=True)
                shutil.copytree(staging_root, scratch_dir)
            if not gate.ok:
                raise BuildError(gate.message)
            return 0

        if not gate.ok:
            report = build_report(
                connector_id=connector_id,
                meta=meta,
                result=result,
                gate=gate_info,
                error=gate.message,
            )
            print_report(report)
            write_report(report, abort_report_path)
            raise BuildError(gate.message)

        try:
            promote(staging_root, node_wire_root, connector_id, force=force)
        except PromoteError as exc:
            raise UsageError(str(exc)) from exc

        # Canonical report beside package
        pkg_report = node_wire_root / "packages" / "connectors" / connector_id / "report.json"

        mcp_info = None
        if not no_mcp:
            mcp_info = run_mcp_handoff(
                connector_id,
                node_wire_root=node_wire_root,
                force_output=force,
            )
            if not mcp_info.get("ok"):
                exit_code = 1

        wire_info = None
        if wire:
            try:
                apply_wire(
                    node_wire_root,
                    connector_id,
                    base_url=result.default_base_url,
                    auth_block=result.auth_plan.yaml_block,
                    secret_keys=result.auth_plan.secret_keys,
                    secret_defaults=result.auth_plan.secret_defaults,
                    host_supplied=result.auth_plan.tier == "host_supplied",
                    extra_auth_plans=result.extra_auth_plans,
                    headers=result.static_headers,
                )
                wire_info = {"ok": True, "wired": True}
            except WireError as exc:
                wire_info = {"ok": False, "error": str(exc)}
                exit_code = 1

        report = build_report(
            connector_id=connector_id,
            meta=meta,
            result=result,
            gate=gate_info,
            mcp=mcp_info,
            wire=wire_info,
        )
        print_report(report)
        write_report(report, pkg_report)
        return exit_code
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
