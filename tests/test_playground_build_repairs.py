# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The playground shows the generator's spec repairs from a build's report.json."""

from __future__ import annotations

import json
from pathlib import Path

from playground.api.build_cmds import read_repairs


def test_repairs_come_from_the_report_and_default_to_none(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    repairs = [{"rule": "response-description", "where": "/paths/~1a/get/responses/200"}]
    report.write_text(json.dumps({"repairs": repairs}), encoding="utf-8")

    assert read_repairs(report) == repairs
    assert read_repairs(tmp_path / "missing.json") == []
    report.write_text("{", encoding="utf-8")
    assert read_repairs(report) == []
