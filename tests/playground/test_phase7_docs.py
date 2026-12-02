# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 7: the playground's doc screenshots regenerate from scripts/doc-screenshots/screenshots.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import REPO


def test_doc_screenshots_regenerate(page_at: Any, seeded: dict[str, Any], tmp_path: Path) -> None:
    manifest = json.loads((REPO / "scripts" / "doc-screenshots" / "screenshots.json").read_text())
    shots = [s for s in manifest["shots"] if s["name"].startswith("playground-")]
    assert shots, "no playground shots in the manifest"
    page = page_at("/")
    page.set_viewport_size(manifest["viewport"])
    for s in shots:
        page.goto(s["path"].replace("http://127.0.0.1:8000", seeded["base"]))
        for a in s.get("actions", []):
            page.locator(a["click"]).first.click()
        page.locator(s["waitFor"]).first.wait_for()
        out = tmp_path / Path(s["out"]).name
        page.screenshot(path=str(out))
        assert out.stat().st_size > 10_000, s["name"]
