# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 2: connectors, connector detail (config, Test connection, Try it), tenants."""

from __future__ import annotations

from typing import Any

from conftest import api
from playwright.sync_api import expect


def test_browse_connectors_and_filter(page_at: Any) -> None:
    page = page_at("/connectors")
    rows = page.get_by_role("list", name="Connectors").get_by_role("listitem")
    rows.first.wait_for()
    total = rows.count()
    assert total >= 4
    page.get_by_role("switch", name="Set up only").click()
    page.wait_for_function(
        f"document.querySelectorAll('ul[aria-label=Connectors] > li').length < {total}"
    )
    # "Set up only" lists connectors with a config that passed Test connection; the seeded SMTP
    # config was never tested, so it is hidden until the switch is off again.
    assert page.get_by_role("link", name="SMTP").count() == 0
    page.get_by_role("switch", name="Set up only").click()
    page.get_by_label("Search connectors").fill("smtp")
    page.get_by_role("link", name="SMTP").first.wait_for()


def test_create_config_then_test_connection_marks_ready(page_at: Any) -> None:
    page = page_at("/connectors/http_generic")
    page.get_by_role("button", name="New config").click()
    page.get_by_label("Config name").fill("e2e")
    page.get_by_role("button", name="Save").click()
    page.get_by_role("list", name="Configs").get_by_text("e2e").wait_for()
    page.get_by_role("button", name="Test connection").click()
    page.get_by_text("configuration valid · no live call").first.wait_for()
    page.get_by_role("button", name="e2e").get_by_text("Ready").wait_for()
    page.get_by_role("link", name="Ask in chat").wait_for()


def test_try_it_runs_an_action(page_at: Any) -> None:
    page = page_at("/connectors/smtp?tab=docs")
    page.get_by_role("tab", name="Docs").click()
    page.get_by_label("Search actions").fill("validate_address")
    # The Docs tab's code sample names the action too: click its row in the Actions list.
    page.get_by_role("list", name="Actions").get_by_text("validate_address_syntax").click()
    page.get_by_label("Addresses").fill('["user@example.org"]')
    page.get_by_role("button", name="Run").click()
    page.get_by_text("Succeeded").wait_for()
    page.get_by_text('"valid"').first.wait_for()


def test_create_and_delete_a_tenant_with_placeholders(page_at: Any, seeded: dict[str, Any]) -> None:
    page = page_at("/tenants")
    page.get_by_role("button", name="New tenant").click()
    page.get_by_label("Tenant ID").fill("e2e-tenant")
    page.get_by_role("button", name="Create and set up connectors").click()
    page.wait_for_url("**/connectors")
    # Real at once, on the server (not only in this browser), before it has any config.
    listed = {t["id"]: t for t in api(seeded["base"], "GET", "/playground/api/tenants")["items"]}
    assert listed["e2e-tenant"]["has_configs"] is False
    page.goto(seeded["ui"] + "/tenants")
    empty_row = page.get_by_role("row", name="e2e-tenant")
    expect(empty_row.get_by_role("switch")).to_be_disabled()
    assert empty_row.get_by_text("draft").count() == 0
    api(
        seeded["base"],
        "POST",
        "/v1/connectors/http_generic/configs",
        {"name": "default", "default": True, "config": {}},
        tenant="e2e-tenant",
    )
    page.goto(seeded["ui"] + "/tenants")
    row = page.get_by_role("row", name="e2e-tenant")
    row.get_by_text("http_generic").wait_for()
    assert row.get_by_role(
        "button", name="Rename e2e-tenant · coming in a later phase"
    ).is_disabled()
    switch = row.get_by_role("switch", name="e2e-tenant enabled")
    assert switch.is_checked()
    switch.click()
    expect(switch).not_to_be_checked()
    assert "e2e-tenant" in api(seeded["base"], "GET", "/v1/tenants")["disabled"]
    row.get_by_role("button", name="Delete e2e-tenant").click()
    page.get_by_role("alertdialog").get_by_role("textbox").fill("e2e-tenant")
    page.get_by_role("button", name="Delete tenant").click()
    page.get_by_role("row", name="e2e-tenant").wait_for(state="detached")
