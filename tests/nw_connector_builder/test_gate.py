# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for import smoke + pytest gate."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nw_connector_builder.gate import (
    TIMEOUT_ENV,
    GateResult,
    _gate_timeout,
    import_smoke,
    run_gate,
    run_pytest_gate,
)

_LOGIC_OK = """\
from __future__ import annotations

from typing import ClassVar, Dict, Tuple, Type

import httpx
from pydantic import BaseModel

from node_wire_runtime import RestConnector, RestResponseOutput, nw_action
from node_wire_runtime.models import ErrorCategory


class PingInput(BaseModel):
    pass


class Demo(RestConnector):
    connector_id = "gate_demo"
    output_model: ClassVar[Type[BaseModel]] = RestResponseOutput
    _nw_abstract_base = False
    error_map: ClassVar[Dict[Type[BaseException], Tuple[ErrorCategory, str]]] = {
        httpx.TimeoutException: (ErrorCategory.RETRYABLE, "HTTP_TIMEOUT"),
        httpx.HTTPStatusError: (ErrorCategory.BUSINESS, "HTTP_STATUS_ERROR"),
    }

    @nw_action("ping")
    async def ping(self, params: PingInput, *, trace_id: str) -> RestResponseOutput:
        return RestResponseOutput()
"""

_LOGIC_ZERO = """\
from __future__ import annotations

from node_wire_runtime import RestConnector


class Demo(RestConnector):
    connector_id = "gate_demo"
    _nw_abstract_base = True
    _action_registry = {}
"""

_LOGIC_NO_ERROR_MAP = """\
from __future__ import annotations

from typing import ClassVar, Type

from pydantic import BaseModel

from node_wire_runtime import RestConnector, RestResponseOutput, nw_action


class PingInput(BaseModel):
    pass


class Demo(RestConnector):
    connector_id = "gate_demo"
    output_model: ClassVar[Type[BaseModel]] = RestResponseOutput
    _nw_abstract_base = False

    @nw_action("ping")
    async def ping(self, params: PingInput, *, trace_id: str) -> RestResponseOutput:
        return RestResponseOutput()
"""


def _finished(returncode: int, stdout: str = "", stderr: str = "") -> MagicMock:
    """A stand-in for a Popen whose pytest has already finished."""
    proc = MagicMock(returncode=returncode)
    proc.communicate.return_value = (stdout, stderr)
    return proc


def _write_minimal_connector(staging: Path, *, logic: str) -> None:
    pkg = staging / "src" / "node_wire_gate_demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "logic.py").write_text(logic, encoding="utf-8")
    tests = staging / "packages" / "connectors" / "gate_demo" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_models.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")


def test_import_smoke_ok(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    ok, msg = import_smoke(tmp_path, "gate_demo")
    assert ok is True
    assert "Import OK" in msg
    assert "1 actions" in msg


def test_import_smoke_zero_actions(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_ZERO)
    ok, msg = import_smoke(tmp_path, "gate_demo")
    assert ok is False
    assert "zero" in msg.lower()


def test_import_smoke_missing_error_map(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_NO_ERROR_MAP)
    ok, msg = import_smoke(tmp_path, "gate_demo")
    assert ok is False
    assert "error_map" in msg


def test_import_smoke_inherited_error_map_not_registered(tmp_path: Path) -> None:
    """ErrorMapper only registers cls.__dict__["error_map"] (base_connector.py's
    __init_subclass__), not an inherited one — the gate must check the same way,
    or a class that inherits (but doesn't redeclare) error_map would falsely pass."""
    _write_minimal_connector(
        tmp_path,
        logic="""\
from __future__ import annotations

from typing import ClassVar, Dict, Tuple, Type

import httpx
from pydantic import BaseModel

from node_wire_runtime import RestConnector, RestResponseOutput, nw_action
from node_wire_runtime.models import ErrorCategory


class PingInput(BaseModel):
    pass


class _SharedErrorsBase(RestConnector):
    _nw_abstract_base = True
    error_map: ClassVar[Dict[Type[BaseException], Tuple[ErrorCategory, str]]] = {
        httpx.TimeoutException: (ErrorCategory.RETRYABLE, "HTTP_TIMEOUT"),
    }


class Demo(_SharedErrorsBase):
    connector_id = "gate_demo"
    output_model: ClassVar[Type[BaseModel]] = RestResponseOutput
    _nw_abstract_base = False

    @nw_action("ping")
    async def ping(self, params: PingInput, *, trace_id: str) -> RestResponseOutput:
        return RestResponseOutput()
""",
    )
    ok, msg = import_smoke(tmp_path, "gate_demo")
    assert ok is False
    assert "error_map" in msg


def test_import_smoke_missing_module(tmp_path: Path) -> None:
    ok, msg = import_smoke(tmp_path, "missing_conn")
    assert ok is False
    assert "Import smoke failed" in msg


def test_run_pytest_gate_success(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    with patch(
        "nw_connector_builder.gate.subprocess.Popen", return_value=_finished(0, "1 passed\n")
    ) as popen:
        ok, out = run_pytest_gate(tmp_path, "gate_demo")
    assert ok is True
    assert "1 passed" in out
    assert str(popen.call_args.kwargs["cwd"]).endswith("gate_demo")


def test_run_pytest_gate_failure(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    with patch(
        "nw_connector_builder.gate.subprocess.Popen", return_value=_finished(1, "", "FAILED\n")
    ):
        ok, out = run_pytest_gate(tmp_path, "gate_demo")
    assert ok is False
    assert "FAILED" in out


def test_run_gate_short_circuits_on_import_failure(tmp_path: Path) -> None:
    result = run_gate(tmp_path, "missing_conn")
    assert isinstance(result, GateResult)
    assert result.ok is False
    assert result.import_ok is False
    assert result.pytest_ok is False


def test_run_gate_reports_pytest_failure(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    with patch("nw_connector_builder.gate.subprocess.Popen", return_value=_finished(1, "boom\n")):
        result = run_gate(tmp_path, "gate_demo")
    assert result.ok is False
    assert result.import_ok is True
    assert result.pytest_ok is False
    assert result.message == "pytest gate failed"
    assert "boom" in result.pytest_output


def test_run_gate_success(tmp_path: Path) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    with patch("nw_connector_builder.gate.subprocess.Popen", return_value=_finished(0, "ok\n")):
        result = run_gate(tmp_path, "gate_demo")
    assert result.ok is True
    assert result.import_ok is True
    assert result.pytest_ok is True
    assert result.message == "clean build"


# ---- the timeout ------------------------------------------------------------------------------

# A test that starts a child, records both pids, then hangs, like a stuck generated test does.
_HANGING_TEST = """\
import os
import subprocess
import sys
import time
from pathlib import Path

def test_hangs():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    Path(__file__).with_name("pids.txt").write_text(f"{os.getpid()} {child.pid}")
    time.sleep(300)
"""


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(  # noqa: S603
            ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_gate_timeout_defaults_and_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TIMEOUT_ENV, raising=False)
    assert _gate_timeout() == 600.0
    monkeypatch.setenv(TIMEOUT_ENV, "42")
    assert _gate_timeout() == 42.0
    monkeypatch.setenv(TIMEOUT_ENV, "soon")
    assert _gate_timeout() == 600.0


def test_a_stuck_generated_test_times_out_and_leaves_nothing_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_minimal_connector(tmp_path, logic=_LOGIC_OK)
    tests = tmp_path / "packages" / "connectors" / "gate_demo" / "tests"
    (tests / "test_models.py").write_text(_HANGING_TEST, encoding="utf-8")
    monkeypatch.setenv(TIMEOUT_ENV, "5")

    started = time.monotonic()
    ok, out = run_pytest_gate(tmp_path, "gate_demo")

    assert ok is False
    assert "timed out after 5s" in out
    assert time.monotonic() - started < 60
    pids = [int(p) for p in (tests / "pids.txt").read_text().split()]
    time.sleep(1)
    assert not any(_alive(pid) for pid in pids)
