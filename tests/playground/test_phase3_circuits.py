# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 3: circuits: template → run → error view; fix → retry from step; config missing on
tenant switch; cancel; handled error succeeds with a badge."""

from __future__ import annotations

from typing import Any

from conftest import api, wait_for

R = lambda p: {"$ref": p}  # noqa: E731


def make(
    base: str,
    name: str,
    steps: list[dict[str, Any]],
    edges: list[tuple[str, str, str]],
    inputs: list[str] = (),
) -> str:
    c = api(base, "POST", "/playground/api/circuits", {"from": "blank", "name": name})
    definition = {
        "trigger": {
            "kind": "manual",
            "inputs": [{"key": k, "type": "string", "required": False} for k in inputs],
        },
        "steps": steps,
        "edges": [{"from": a, "port": p, "to": b} for a, p, b in edges],
        "layout": {s["id"]: {"x": 240, "y": 140 + 120 * i} for i, s in enumerate(steps)}
        | {"trigger": {"x": 240, "y": 20}},
    }
    api(
        base,
        "PUT",
        f"/playground/api/circuits/{c['id']}",
        {"definition": definition, "version": c["version"]},
    )
    return c["id"]


def last_run(base: str, cid: str) -> dict[str, Any]:
    items = api(base, "GET", f"/playground/api/circuits/{cid}/runs")["items"]
    return items[0] if items else {"status": None, "handled_errors": 0, "id": None}


def test_template_run_shows_the_failed_steps_error_view(
    page_at: Any, seeded: dict[str, Any]
) -> None:
    page = page_at("/circuits")
    page.get_by_role("button", name="New circuit").first.click()
    page.get_by_role("radio", name="Active patient summary").click()
    page.get_by_role("button", name="Create circuit").click()
    page.wait_for_url("**/circuits/cir_*")
    page.get_by_test_id("step-read_patient").wait_for()
    page.get_by_text("steps need a config").wait_for()
    page.get_by_role("button", name="Run circuit").click()
    page.get_by_label("patient_id").fill("e123")
    page.get_by_role("button", name="Run anyway").click()
    page.get_by_text("CONFIG_NOT_FOUND").first.wait_for()
    page.get_by_text("attempt 1 of 3").first.wait_for()
    page.get_by_text("ctx.steps.read_patient.error").first.wait_for()


def test_fix_then_retry_from_step_reuses_earlier_results(
    page_at: Any, seeded: dict[str, Any]
) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Retry journey",
        [
            {
                "id": "greet",
                "kind": "transform",
                "fields": {"msg": {"$template": "Hi {{ ctx.trigger.name }}"}},
            },
            {
                "id": "shout",
                "kind": "transform",
                "fields": {"out": {"$template": "{{ ctx.steps.greet.output.nope }}"}},
            },
        ],
        [("trigger", "ok", "greet"), ("greet", "ok", "shout")],
        inputs=["name"],
    )
    page = page_at(f"/circuits/{cid}")
    page.get_by_role("button", name="Run circuit").click()
    page.get_by_role("dialog").get_by_role("textbox").first.fill("Ada")
    page.get_by_role("button", name="Run circuit").last.click()
    page.get_by_text("VALIDATION_ERROR").first.wait_for()
    page.get_by_test_id("step-shout").click()
    field = page.get_by_role("textbox", name="out text", exact=True)
    field.fill("{{ ctx.steps.greet.output.msg }}!")
    page.get_by_text("Saved automatically").wait_for()
    page.wait_for_timeout(900)
    page.get_by_role("button", name="Retry from this step").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_text("greet").first.wait_for()
    dialog.get_by_role("button", name="Retry from shout").click()
    wait_for(lambda: last_run(b, cid)["status"] == "succeeded")
    run = api(b, "GET", f"/playground/api/runs/{last_run(b, cid)['id']}")
    steps = {s["step_id"]: s for s in run["steps"]}
    assert steps["greet"]["reused_from_run"] and steps["shout"]["output"] == {"out": "Hi Ada!"}
    assert run["retry_of"] and run["from_step"] == "shout"


def test_config_missing_flagged_after_tenant_switch(page_at: Any, seeded: dict[str, Any]) -> None:
    cid = make(
        seeded["base"],
        "Mail",
        [
            {
                "id": "mail",
                "kind": "connector",
                "connector_id": "smtp",
                "action": "send_email",
                "config": "tenant_default",
                "inputs": {"to": "a@example.org", "subject": "s", "body": "b"},
                "on_error": "stop",
            }
        ],
        [("trigger", "ok", "mail")],
    )
    page = page_at(f"/circuits/{cid}")
    page.get_by_test_id("step-mail").wait_for()
    assert page.get_by_text("need a config").count() == 0
    page.get_by_role("combobox", name="Tenant").click()
    page.get_by_role("option", name="beta").click()
    page.get_by_text("1 step needs a config").wait_for()
    page.get_by_text("SMTP isn't set up for beta").first.wait_for()


def test_cancel_a_run(page_at: Any, seeded: dict[str, Any]) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Slow",
        [
            {
                "id": "think",
                "kind": "llm",
                "action": "summarize",
                "model": "sonnet",
                "inputs": {"text": "sleep-for-cancel"},
                "on_error": "stop",
            },
            {"id": "after", "kind": "transform", "fields": {"x": 1}},
        ],
        [("trigger", "ok", "think"), ("think", "ok", "after")],
    )
    page = page_at(f"/circuits/{cid}")
    page.get_by_role("button", name="Run circuit").click()
    page.get_by_role("dialog").get_by_role("button", name="Run circuit").click()
    page.get_by_role("button", name="Cancel run").click()
    wait_for(lambda: last_run(b, cid)["status"] == "cancelled")
    run = api(b, "GET", f"/playground/api/runs/{last_run(b, cid)['id']}")
    assert {s["step_id"]: s["status"] for s in run["steps"]}["after"] == "not_run"


def test_handled_error_run_succeeds_with_badge(page_at: Any, seeded: dict[str, Any]) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Handled",
        [
            {
                "id": "call",
                "kind": "connector",
                "connector_id": "http_generic",
                "action": "request",
                "config": "tenant_default",
                "inputs": {"method": "GET", "url": "https://127.0.0.1/"},
                "on_error": "error_output",
            },
            {
                "id": "handle",
                "kind": "transform",
                "fields": {"code": R("ctx.steps.call.error.code")},
            },
        ],
        [("trigger", "ok", "call"), ("call", "error", "handle")],
    )
    page = page_at(f"/circuits/{cid}")
    page.get_by_role("button", name="Run circuit").click()
    page.get_by_role("dialog").get_by_role("button", name="Run circuit").click()
    wait_for(lambda: last_run(b, cid)["status"] == "succeeded")
    assert last_run(b, cid)["handled_errors"] == 1
    page.goto(seeded["ui"] + "/circuits")
    page.get_by_role("row", name="Handled").get_by_text("1 handled error").wait_for()
