# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 0: `nw playground` serves the shell, refuses with REST auth, starts fast."""

from __future__ import annotations

import os
import subprocess
from typing import Any

from conftest import REPO, free_port, server_env, start_server, wait_ready


def test_shell_is_served_with_caching_and_index_fallback(seeded: dict[str, Any], page: Any) -> None:
    import urllib.request

    with urllib.request.urlopen(seeded["ui"] + "/circuits/does-not-exist") as r:
        assert r.status == 200 and r.headers["Cache-Control"] == "no-cache"
        html = r.read().decode()
    # The hashed bundle, not theme-init.js (a plain public file, served no-cache).
    asset = html.split('src="/playground/assets/', 1)[1].split('"', 1)[0]
    asset = "/playground/assets/" + asset
    req = urllib.request.Request(seeded["base"] + asset, headers={"Accept-Encoding": "br"})
    with urllib.request.urlopen(req) as r:
        assert "immutable" in r.headers["Cache-Control"] and r.headers["Content-Encoding"] == "br"
    page.goto(seeded["ui"] + "/")
    page.get_by_role("heading", name="Wire anything. Watch it run.").wait_for()


def test_refused_when_rest_auth_is_configured(tmp_path: Any) -> None:
    env = server_env(tmp_path, NW_REST_API_KEY="k" * 32, NW_MULTITENANCY_ENABLED="false")
    env.pop("NW_REST_AUTH_DISABLED")
    done = subprocess.run(
        ["uv", "run", "--no-sync", "nw", "playground", "--no-open", "--port", str(free_port())],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode != 0
    assert "--allow-with-auth" in (done.stdout + done.stderr)


def test_warm_start_and_first_paint_budgets(
    seeded: dict[str, Any], tmp_path: Any, page: Any
) -> None:
    # The session server already built the frontend; this second start is "warm".
    port = free_port()
    proc = start_server(server_env(tmp_path), port)
    try:
        took = wait_ready(f"http://127.0.0.1:{port}/playground/", timeout=60)
    finally:
        os.killpg(proc.pid, 15)
        proc.wait(timeout=20)
    budget = float(os.environ.get("NW_PLAYGROUND_STARTUP_BUDGET", "2.0"))
    assert took <= budget, f"warm start took {took:.2f}s (budget {budget}s)"
    page.goto(seeded["ui"] + "/")
    fcp = page.evaluate(
        "() => new Promise(r => { const e = performance.getEntriesByName('first-contentful-paint')[0]; if (e) r(e.startTime); else new PerformanceObserver(l => r(l.getEntries()[0].startTime)).observe({type: 'paint', buffered: true}); })"
    )
    paint_budget = float(os.environ.get("NW_PLAYGROUND_PAINT_BUDGET_MS", "150"))
    assert fcp <= paint_budget, f"first paint {fcp:.0f} ms (budget {paint_budget:.0f} ms)"
