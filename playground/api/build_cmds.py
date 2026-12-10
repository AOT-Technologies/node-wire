# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The commands, folders and reports a build step uses.

Shared by ``builds`` and ``claude_harness``; imports nothing else from the playground API but
``jobs``, so neither of them has to import the other to reach these.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from playground.api.jobs import REPO


def uv_argv(*args: str) -> list[str]:
    uv = shutil.which("uv")
    if uv:
        return [uv, "run", "--no-sync", "--project", str(REPO), *args]
    # No uv on PATH: run the entry points with this interpreter (same venv).
    entry = {"nw": "nw_cli.cli:app", "nw-connector-builder": "nw_connector_builder.cli:main"}[
        args[0]
    ]
    mod, fn = entry.split(":")
    return [
        sys.executable,
        "-c",
        f"import sys; from {mod} import {fn} as f; sys.argv[0]='{args[0]}'; f()",
        *args[1:],
    ]


def read_gate(report: Path) -> dict[str, Any] | None:
    if not report.is_file():
        return None
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    gate = data.get("gate") or {}
    return {
        "ok": bool(gate.get("ok")) and not data.get("error"),
        "import_ok": gate.get("import_ok"),
        "pytest_ok": gate.get("pytest_ok"),
        "message": gate.get("message") or data.get("error"),
        "operations": len(data.get("operations") or data.get("actions") or []),
    }


def ai_workdir(job_id: str) -> Path:
    """Claude's work folder lives outside the repo, so no repo instructions or skills load."""
    return Path(tempfile.gettempdir()) / "nw-playground-ai" / job_id


def read_repairs(report: Path) -> list[dict[str, Any]]:
    """What the generator repaired in the spec (``report.json`` → ``repairs``), or ``[]``."""
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    repairs = data.get("repairs") if isinstance(data, dict) else None
    return [r for r in repairs if isinstance(r, dict)] if isinstance(repairs, list) else []
