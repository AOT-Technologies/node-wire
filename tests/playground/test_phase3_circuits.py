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
                "prompt": "sleep-for-cancel",
                "model": "sonnet",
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


def test_click_to_connect_draws_a_line_to_the_cursor(page_at: Any, seeded: dict[str, Any]) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Click connect",
        [
            {"id": "one", "kind": "transform", "fields": {"x": 1}},
            {"id": "two", "kind": "transform", "fields": {"y": 2}},
        ],
        [("trigger", "ok", "one")],
    )
    page = page_at(f"/circuits/{cid}")
    line = page.locator(".nw-click-connection path")
    out = page.get_by_test_id("step-one").locator('.react-flow__handle[data-handleid="ok"]')
    box = page.locator(".react-flow__pane").bounding_box()
    empty = (box["x"] + box["width"] - 60, box["y"] + box["height"] / 2)
    out.click()
    page.mouse.move(*empty)
    line.wait_for()
    page.keyboard.press("Escape")
    line.wait_for(state="detached")

    out.click()
    page.mouse.move(*empty)
    line.wait_for()
    page.mouse.click(*empty)  # a click on empty canvas cancels too
    line.wait_for(state="detached")

    out.click()
    page.mouse.move(*empty)
    line.wait_for()
    page.get_by_test_id("step-two").locator('.react-flow__handle[data-handleid="in"]').click()
    line.wait_for(state="detached")
    wait_for(
        lambda: (
            {"from": "one", "port": "ok", "to": "two"}
            in api(b, "GET", f"/playground/api/circuits/{cid}")["definition"]["edges"]
        )
    )


def test_last_run_shows_on_canvas_until_the_circuit_changes(
    page_at: Any, seeded: dict[str, Any]
) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Overlay",
        [
            {"id": "one", "kind": "transform", "fields": {"x": 1}},
            {"id": "two", "kind": "transform", "fields": {"y": 2}},
        ],
        [("trigger", "ok", "one")],
    )
    page = page_at(f"/circuits/{cid}")
    one = page.get_by_test_id("step-one")
    page.get_by_role("button", name="Run circuit").click()
    page.get_by_role("dialog").get_by_role("button", name="Run circuit").click()
    wait_for(lambda: last_run(b, cid)["status"] == "succeeded")
    # Finished, and the canvas still matches the run: its results stay on the canvas.
    wait_for(lambda: one.get_attribute("aria-label").endswith(", ok"))
    assert page.get_by_role("switch", name="Show on canvas").count() == 0

    # Reopening the editor shows the last run too.
    page_at(f"/circuits/{cid}")
    wait_for(lambda: one.get_attribute("aria-label").endswith(", ok"))

    # Connecting a step changes the circuit: the run no longer describes it.
    one.locator('.react-flow__handle[data-handleid="ok"]').click()
    page.get_by_test_id("step-two").locator('.react-flow__handle[data-handleid="in"]').click()
    wait_for(lambda: not one.get_attribute("aria-label").endswith(", ok"))

    # The run status in the top bar still shows it on request.
    page.get_by_role("button", name="Run succeeded").click()
    wait_for(lambda: one.get_attribute("aria-label").endswith(", ok"))


def test_llm_step_runs_a_custom_prompt_over_ctx(page_at: Any, seeded: dict[str, Any]) -> None:
    b = seeded["base"]
    cid = make(
        b,
        "Ask",
        [{"id": "ask_ai", "kind": "llm", "title": "Ask AI", "model": "sonnet", "prompt": ""}],
        [("trigger", "ok", "ask_ai")],
        inputs=["note"],
    )
    page = page_at(f"/circuits/{cid}")
    page.get_by_test_id("step-ask_ai").click()
    prompt = page.get_by_role("textbox", name="Prompt")
    # An empty prompt shows an example that reads a path this step can see.
    assert (
        prompt.get_attribute("placeholder")
        == "Write a short, friendly reply to {{ ctx.trigger.note }}."
    )
    prompt.fill("Pull the name out of {{ ctx.trigger.note }}.")
    page.get_by_role("radio", name="JSON").click()
    page.get_by_text("ctx.steps.ask_ai.output.data").first.wait_for()
    wait_for(
        lambda: (
            api(b, "GET", f"/playground/api/circuits/{cid}")["definition"]["steps"][0].get("reply")
            == "json"
        )
    )
    page.get_by_role("button", name="Run circuit").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox").first.fill("Ada says hi")
    dialog.get_by_role("button", name="Run circuit").click()
    wait_for(lambda: last_run(b, cid)["status"] == "succeeded")
    run = api(b, "GET", f"/playground/api/runs/{last_run(b, cid)['id']}")
    step = {s["step_id"]: s for s in run["steps"]}["ask_ai"]
    assert step["output"]["data"] == {"name": "stub"}
    assert step["inputs"] == {"prompt": "Pull the name out of Ada says hi."}
