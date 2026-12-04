#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Repo-wide pytest configuration: applies to ``tests/`` and ``packages/*/tests`` alike.

Retries still happen and are still counted, but without the real backoff between them:
``with_resilience`` defaults to 0.5 s + 1.0 s of waiting, which made every test of a
retryable error cost 1.5 s. Mark a test ``real_backoff`` to keep the configured waits.
"""

from __future__ import annotations

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "real_backoff: keep with_resilience's real retry waits")


@pytest.fixture(autouse=True)
def _no_retry_backoff(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("real_backoff"):
        return
    try:
        import node_wire_runtime.resilience as resilience
        from tenacity import wait_none
    except ImportError:
        return
    monkeypatch.setattr(resilience, "wait_exponential", lambda **_: wait_none())
