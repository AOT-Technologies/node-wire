# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 5: Build a connector (CLI): generate from a fixture spec → expose profile → checks →
publish → appears on Connectors without a restart; Discard reverts the checkout exactly.

Writes into the real checkout (that is the feature) and always discards at the end."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import REPO, api, git_status, wait_for

CID = "pgw_e2e_widgets"
SPEC = Path(__file__).parent / "fixtures" / "widgets-openapi.yaml"


def test_generate_expose_test_publish_discard(page_at: Any, seeded: dict[str, Any]) -> None:
    b = seeded["base"]
    before = git_status()
    page = page_at("/connectors/build")
    job_id = None
    try:
        page.get_by_label("Connector ID").fill(CID)
        page.locator("input[type=file]").first.set_input_files(str(SPEC))
        page.get_by_text("widgets-openapi.yaml").first.wait_for()
        page.get_by_text("Advanced").first.click()  # Also build + the command live here
        page.get_by_text(f"uv run nw gen-all --connector-id {CID}").first.wait_for()
        assert page.get_by_text("Config wiring").count() == 0  # always on, not an option
        page.get_by_role("button", name="Run nw gen-all").click()
        page.wait_for_url("**job=*")
        job_id = page.url.split("job=")[1].split("&")[0]
        # The URL gets job= when the build is created (still "idle"), before generate starts it.
        wait_for(
            lambda: (
                api(b, "GET", f"/playground/api/builds/{job_id}")["status"]
                in ("succeeded", "failed", "cancelled")
            ),
            timeout=300,
        )
        assert api(b, "GET", f"/playground/api/builds/{job_id}")["status"] == "succeeded"
        page.get_by_role("button", name="Choose actions").click()
        page.get_by_label("Profile name").fill("readonly")
        page.get_by_label("Include rules").fill("method:GET")
        page.keyboard.press("Enter")
        page.get_by_text("2 of 4").first.wait_for()
        page.get_by_role("button", name="Save profile and test").click()
        wait_for(
            lambda: api(b, "GET", f"/playground/api/builds/{job_id}")["stage"] == "test",
            timeout=120,
        )
        page.get_by_role("button", name="Run the checks").click()
        wait_for(
            lambda: api(b, "GET", f"/playground/api/builds/{job_id}")["checks_passed"] is not None,
            timeout=300,
        )
        job = api(b, "GET", f"/playground/api/builds/{job_id}")
        assert job["checks_passed"], job["checks"]
        assert {c["id"] for c in job["checks"]} >= {
            "gate",
            "import",
            "tenant_refused",
            "hidden_refused",
            "https_ssrf",
        }
        page.get_by_text("Not checked").first.wait_for()
        page.get_by_role("button", name="Continue to publish").click()
        page.get_by_role("button", name="Publish connector").click()
        wait_for(
            lambda: api(b, "GET", f"/playground/api/builds/{job_id}")["status"] == "published",
            timeout=120,
        )
        page.get_by_text("after the next restart").first.wait_for()
        page.get_by_text("config/connectors.yaml").first.wait_for()
        ids = [c["id"] for c in api(b, "GET", "/playground/api/connectors")["items"]]
        assert CID in ids
        page.goto(seeded["ui"] + "/connectors")
        page.get_by_label("Search connectors").fill("pgw e2e")
        page.get_by_text("Not set up").first.wait_for()
    finally:
        if job_id:
            api(b, "POST", f"/playground/api/builds/{job_id}/discard")
    assert git_status() == before
    assert not (REPO / "src" / f"node_wire_{CID}").exists()
