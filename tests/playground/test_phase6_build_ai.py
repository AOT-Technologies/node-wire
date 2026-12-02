# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 6: Build with AI (stub Claude Code): resources → review questions → build → leave out
an action → checks → publish → discard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import api, git_status, wait_for

CID = "pgw_e2e_ai"


def test_resources_review_build_leave_out_publish(
    page_at: Any, seeded: dict[str, Any], tmp_path: Path
) -> None:
    b = seeded["base"]
    before = git_status()
    sample = tmp_path / "list-widgets.http"
    sample.write_text(
        "GET https://widgets.example.com/v1/widgets\nAuthorization: Bearer <redacted>\n"
    )
    page = page_at("/connectors/build/ai")
    job_id = None
    try:
        page.get_by_label("Connector name").fill(CID)
        page.locator("input[type=file]").first.set_input_files(str(sample))
        page.get_by_text("list-widgets.http").first.wait_for()
        page.get_by_role("button", name="Review resources").click()
        page.wait_for_url("**job=*")
        job_id = page.url.split("job=")[1].split("&")[0]
        page.get_by_text("Include delete?").first.wait_for(timeout=60_000)
        page.get_by_text("4 requests").first.wait_for()
        page.get_by_text("Let the agent decide the rest").click()
        page.get_by_role("button", name="Start build").click()
        wait_for(lambda: api(b, "GET", f"/playground/api/builds/{job_id}")["actions"], timeout=300)
        page.get_by_role("button", name="delete_widget").first.click()
        wait_for(
            lambda: (
                "delete_widget"
                not in {
                    a["name"] for a in api(b, "GET", f"/playground/api/builds/{job_id}")["actions"]
                }
                and api(b, "GET", f"/playground/api/builds/{job_id}")["status"] != "running"
            ),
            timeout=300,
        )
        job = api(b, "GET", f"/playground/api/builds/{job_id}")
        assert [x["name"] for x in job["left_out"]] == ["delete_widget"]
        assert job["cost_usd"] and job["duration_ms"]
        page.get_by_role("button", name="Run the tests").click()
        wait_for(
            lambda: api(b, "GET", f"/playground/api/builds/{job_id}")["checks_passed"] is not None,
            timeout=300,
        )
        assert api(b, "GET", f"/playground/api/builds/{job_id}")["checks_passed"]
        assert git_status() == before  # nothing touches the repo before Publish
        page.get_by_role("button", name="Continue to publish").click()
        page.get_by_role("button", name="Publish connector").click()
        wait_for(
            lambda: (
                api(b, "GET", f"/playground/api/builds/{job_id}")["status"]
                in ("published", "failed")
            ),
            timeout=300,
        )
        assert api(b, "GET", f"/playground/api/builds/{job_id}")["status"] == "published"
        assert CID in [c["id"] for c in api(b, "GET", "/playground/api/connectors")["items"]]
    finally:
        if job_id:
            api(b, "POST", f"/playground/api/builds/{job_id}/discard")
    assert git_status() == before
