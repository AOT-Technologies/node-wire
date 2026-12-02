# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Import smoke + pytest clean-build gate."""

from __future__ import annotations

import importlib
import logging
import os
import signal
import subprocess  # nosec B404  # local build gate; calls below use an arg list, no shell=True
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

TIMEOUT_ENV = "NW_GATE_TIMEOUT_SECONDS"
DEFAULT_TIMEOUT = 600.0


@dataclass
class GateResult:
    ok: bool
    import_ok: bool
    pytest_ok: bool
    message: str
    pytest_output: str = ""


def import_smoke(staging: Path, connector_id: str) -> tuple[bool, str]:
    src = str(staging / "src")
    # Ensure a clean import
    mod_name = f"node_wire_{connector_id}"
    for key in list(sys.modules):
        if key == mod_name or key.startswith(mod_name + "."):
            del sys.modules[key]

    old_path = list(sys.path)
    try:
        sys.path.insert(0, src)
        logic = importlib.import_module(f"{mod_name}.logic")
        from node_wire_runtime.rest import RestConnector

        # Find connector class
        cls = None
        for attr in dir(logic):
            obj = getattr(logic, attr)
            if (
                isinstance(obj, type)
                and issubclass(obj, RestConnector)
                and obj is not RestConnector
            ):
                if getattr(obj, "connector_id", None) == connector_id:
                    cls = obj
                    break
        if cls is None:
            return False, "No RestConnector subclass with matching connector_id found"
        metas = getattr(cls, "nw_action_metas", None)
        if callable(metas):
            actions = metas()
        else:
            actions = getattr(cls, "_action_registry", {}) or {}
        if not actions:
            return False, "Connector exposes zero @nw_action methods"
        # ErrorMapper only ever registers cls.__dict__["error_map"] (base_connector.py's
        # __init_subclass__ reads cls.__dict__.get("error_map"), not getattr) — an
        # inherited-but-not-redeclared error_map would pass a getattr-based check here
        # while never actually being registered. Check the same way registration does.
        if not cls.__dict__.get("error_map"):
            return False, (
                "Connector has no error_map of its own — execute_rest's timeout/connect "
                "errors would default to FATAL and never retry (inherited error_map, if "
                "any, is never registered by ErrorMapper)"
            )
        return True, f"Import OK ({len(actions)} actions)"
    except Exception as exc:  # noqa: BLE001
        return False, f"Import smoke failed: {exc}"
    finally:
        sys.path[:] = old_path


def _gate_timeout() -> float:
    raw = os.environ.get(TIMEOUT_ENV, "").strip()
    try:
        return float(raw) if raw else DEFAULT_TIMEOUT
    except ValueError:
        return DEFAULT_TIMEOUT


def _kill_tree(proc: subprocess.Popen) -> None:
    # Simplified: on Windows a venv's python.exe is only a launcher that starts the real
    # interpreter, so killing just that pid would leave the stuck pytest running. taskkill /T
    # (and a process group elsewhere) takes the whole tree.
    if sys.platform == "win32":
        subprocess.run(  # nosec B603 B607  # fixed args, no shell
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False
        )
    else:
        os.killpg(proc.pid, signal.SIGKILL)


def run_pytest_gate(staging: Path, connector_id: str) -> tuple[bool, str]:
    pkg_tests = staging / "packages" / "connectors" / connector_id / "tests"
    src = staging / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(src) + os.pathsep + env.get("PYTHONPATH", "")
    timeout = _gate_timeout()
    proc = subprocess.Popen(  # nosec B603  # sys.executable + fixed args, no shell
        [sys.executable, "-m", "pytest", str(pkg_tests), "-q", "--tb=short"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=str(staging / "packages" / "connectors" / connector_id),
        start_new_session=sys.platform != "win32",
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        stdout, stderr = proc.communicate()
        tail = ((stdout or "") + (stderr or ""))[-1500:]
        return False, (
            f"pytest gate timed out after {timeout:.0f}s, so a generated test is stuck "
            f"(raise {TIMEOUT_ENV} if the spec is simply large).\n{tail}"
        )
    return proc.returncode == 0, (stdout or "") + (stderr or "")


def run_gate(staging: Path, connector_id: str) -> GateResult:
    import_ok, import_msg = import_smoke(staging, connector_id)
    if not import_ok:
        return GateResult(False, False, False, import_msg)
    pytest_ok, pytest_out = run_pytest_gate(staging, connector_id)
    if not pytest_ok:
        return GateResult(
            False,
            True,
            False,
            "pytest gate failed",
            pytest_output=pytest_out,
        )
    return GateResult(True, True, True, "clean build", pytest_output=pytest_out)
