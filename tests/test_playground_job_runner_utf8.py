#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""A build command that prints a non-ASCII character does not crash under the playground."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from playground.api.jobs import JobRunner


@pytest.mark.asyncio
async def test_a_child_can_print_a_non_ascii_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    lines: list[str] = []
    code = await JobRunner().run(
        "job",
        [sys.executable, "-c", "print('POST /a → a')"],
        cwd=tmp_path,
        log_file=tmp_path / "log.txt",
        on_line=lines.append,
    )
    assert code == 0
    assert lines == ["POST /a → a"]


@pytest.mark.asyncio
async def test_a_child_can_print_one_very_long_line(tmp_path: Path) -> None:
    lines: list[str] = []
    code = await JobRunner().run(
        "job",
        [sys.executable, "-c", "print('x' * 300_000)"],
        cwd=tmp_path,
        log_file=tmp_path / "log.txt",
        on_line=lines.append,
    )
    assert code == 0
    assert lines == ["x" * 300_000]
