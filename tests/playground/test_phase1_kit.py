# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 1: /kit renders every component in both themes, passes axe, theme toggle persists."""

from __future__ import annotations

from typing import Any

from conftest import axe


def test_kit_renders_and_passes_axe_in_both_themes(page_at: Any) -> None:
    for theme in ("light", "dark"):
        page = page_at("/kit")
        page.evaluate(f"localStorage.setItem('nw-theme', '{theme}')")
        page.reload()
        page.get_by_role("heading", name="Step cards").wait_for()
        assert page.evaluate("document.documentElement.dataset.theme") == theme
        assert (
            page.locator("[data-theme=light]").count() > 0
            and page.locator("[data-theme=dark]").count() > 0
        )
        violations = axe(page)
        assert violations == [], violations


def test_theme_toggle_persists_without_flash(page_at: Any) -> None:
    page = page_at("/")
    before = page.evaluate("document.documentElement.dataset.theme")
    page.get_by_role("button", name="Switch to").click()
    after = page.evaluate("document.documentElement.dataset.theme")
    assert after != before
    # The inline script applies the saved theme before any bundle runs.
    page.route("**/assets/*.js", lambda route: route.abort())
    page.reload()
    assert page.evaluate("document.documentElement.dataset.theme") == after


def test_spinners_and_running_edges_animate(page_at: Any) -> None:
    """Keyframes are global (base.css); a CSS Module that names one directly gets it renamed
    and nothing moves. Every spinner must have a running animation."""
    page = page_at("/kit")
    page.get_by_role("heading", name="Step cards").wait_for()
    spins = page.evaluate(
        "[...document.querySelectorAll('[data-spin=\"true\"]')]"
        ".map(el => [getComputedStyle(el).animationName, el.getAnimations().length])"
    )
    assert spins and all(name == "nw-spin" and n > 0 for name, n in spins), spins
