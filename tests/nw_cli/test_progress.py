# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for GenerateProgress stage lifecycle."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from nw_cli.progress import GenerateProgress, StageStatus
from nw_cli.ui import ReportedError


def _progress() -> GenerateProgress:
    return GenerateProgress(console=Console(file=io.StringIO(), force_terminal=False, width=80))


def test_mark_skipped_sets_status() -> None:
    gp = _progress()
    gp.mark_skipped("wheel")
    wheel = next(s for s in gp.stages if s.key == "wheel")
    assert wheel.skipped is True
    assert wheel.status == StageStatus.SKIPPED


def test_run_stage_success_and_skip() -> None:
    gp = _progress()
    gp.mark_skipped("wire")
    with gp:
        assert gp.run_stage("wire", lambda: 99) is None
        result = gp.run_stage("connector", lambda: 42)
    assert result == 42
    connector = next(s for s in gp.stages if s.key == "connector")
    assert connector.status == StageStatus.DONE
    wire = next(s for s in gp.stages if s.key == "wire")
    assert wire.status == StageStatus.SKIPPED
    out = gp.console.file.getvalue()  # type: ignore[union-attr]
    assert "✓" in out and "Connector codegen" in out
    assert "Wire / ALL_PACKAGES (skipped)" in out
    assert "(not run)" in out  # wheel and mcp never ran


def test_run_stage_failure_marks_failed_and_reraises() -> None:
    gp = _progress()
    with gp:
        with pytest.raises(RuntimeError, match="boom"):
            gp.run_stage("mcp", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    mcp = next(s for s in gp.stages if s.key == "mcp")
    assert mcp.status == StageStatus.FAILED
    assert mcp.error == "boom"
    out = gp.console.file.getvalue()  # type: ignore[union-attr]
    assert "Failed at stage" in out
    assert "boom" in out


def test_log_writes_above_progress() -> None:
    gp = _progress()
    with gp:
        gp.log("hello-stage")
    assert "hello-stage" in gp.console.file.getvalue()  # type: ignore[union-attr]


def test_only_the_running_stage_spins() -> None:
    import io

    from rich.console import Console

    from nw_cli.progress import GenerateProgress, Stage

    progress = GenerateProgress(
        stages=[Stage("a", "Alpha"), Stage("b", "Bravo")],
        console=Console(file=io.StringIO(), force_terminal=True, width=80),
    )
    with progress:
        live = progress._progress  # type: ignore[union-attr]
        column = live.columns[0]
        first, second = live.tasks
        live.start_task(first.id)
        assert str(column.render(first)).strip()  # running: a spinner frame
        assert str(column.render(second)).strip() == ""  # pending: blank


def test_skipped_stages_do_not_spin() -> None:
    import io

    from rich.console import Console

    from nw_cli.progress import GenerateProgress, Stage

    progress = GenerateProgress(
        stages=[Stage("a", "Alpha"), Stage("b", "Bravo")],
        console=Console(file=io.StringIO(), force_terminal=True, width=80),
    )
    progress.mark_skipped("a")
    with progress:
        live = progress._progress  # type: ignore[union-attr]
        skipped = live.tasks[0]
        assert str(live.columns[0].render(skipped)).strip() == ""


def test_a_stage_hint_replaces_the_default_hint() -> None:
    import io

    from rich.console import Console

    from nw_cli.progress import GenerateProgress, Stage

    out = io.StringIO()
    progress = GenerateProgress(
        stages=[Stage("wheel", "Wheels", hint="Needs Docker running")],
        console=Console(file=out, force_terminal=False, width=100),
    )
    with pytest.raises(ReportedError) as raised:
        with progress:
            progress.run_stage("wheel", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert isinstance(raised.value.__cause__, RuntimeError)
    text = out.getvalue()
    assert "Needs Docker running" in text and "nw gen-whl" not in text


def test_line_writer_emits_whole_lines_from_any_chunking() -> None:
    from nw_cli.progress import _LineWriter

    lines: list[str] = []
    writer = _LineWriter(lines.append)
    for chunk in ["par", "tial", " line\nnext\r\n", "", "\n", "x" * 3, "\r", "tail"]:
        writer.write(chunk)
    assert lines == ["partial line", "next", ""]
    writer.flush()
    assert lines == ["partial line", "next", "", "xxx\rtail"]
    writer.flush()  # nothing pending: no empty line
    assert len(lines) == 4


def test_run_stages_advances_and_finishes_every_stage() -> None:
    from io import StringIO

    from rich.console import Console

    from nw_cli.progress import GenerateProgress, Stage, StageStatus

    progress = GenerateProgress(
        stages=[Stage("spec", "Load spec"), Stage("connector", "Connector codegen")],
        console=Console(file=StringIO(), width=100),
    )
    seen = []
    with progress:
        progress.run_stages(
            ["spec", "connector"],
            lambda advance: (
                seen.append(progress.stages[0].status),
                advance(),
                seen.append(progress.stages[1].status),
            ),
        )
    assert seen == [StageStatus.RUNNING, StageStatus.RUNNING]
    assert [s.status for s in progress.stages] == [StageStatus.DONE, StageStatus.DONE]
