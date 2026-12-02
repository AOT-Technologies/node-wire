# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Phase 4: chat with a fake local model: tool cards stream, tenant switch notice, connector
switches limit tools, text attachments, Stop."""

from __future__ import annotations

from typing import Any

from conftest import api, wait_for


def local_chat(seeded: dict[str, Any], fake_model: str) -> str:
    b = seeded["base"]
    models = api(b, "GET", "/playground/api/models")
    lm = next((m for m in models["local_models"] if m["name"] == "fake"), None)
    if lm is None:
        lm = api(
            b, "POST", "/playground/api/local-models", {"name": "fake", "endpoint": fake_model}
        )
    chat = api(b, "POST", "/playground/api/chats", {"model": f"local/{lm['id']}/stub-model:latest"})
    return chat["id"]


def send(page: Any, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def test_ask_streams_tool_cards_then_answers(
    page_at: Any, seeded: dict[str, Any], fake_model: str
) -> None:
    chat_id = local_chat(seeded, fake_model)
    page = page_at(f"/chat/{chat_id}")
    send(page, "check user@example.org")
    page.get_by_text("smtp").first.wait_for()
    page.get_by_text("X-Tenant-ID").first.wait_for(state="attached")
    page.get_by_text("Done:").wait_for()
    page.get_by_text("≈ 30 tokens").or_(page.get_by_text("tokens")).first.wait_for()
    # Switch tenant mid-chat: a notice; then switch every connector off: no tools offered.
    api(
        seeded["base"],
        "PATCH",
        f"/playground/api/chats/{chat_id}",
        {"connector_switches": {"smtp": False, "http_generic": False}},
    )
    page.get_by_role("combobox", name="Tenant").click()
    page.get_by_role("option", name="beta").click()
    send(page, "again, no tools")
    page.get_by_text("Switched to beta").wait_for()
    page.get_by_text("Done: 0 tools offered.").wait_for()


def test_text_attachment_and_stop(
    page_at: Any, seeded: dict[str, Any], fake_model: str, tmp_path: Any
) -> None:
    chat_id = local_chat(seeded, fake_model)
    page = page_at(f"/chat/{chat_id}")
    note = tmp_path / "notes.md"
    note.write_text("# Notes\nhello")
    page.locator("input[type=file]").set_input_files(str(note))
    page.get_by_text("notes.md").first.wait_for()
    send(page, "please wait, read the notes")
    page.get_by_role("button", name="Stop").click()
    wait_for(
        lambda: (
            api(seeded["base"], "GET", f"/playground/api/chats/{chat_id}")["messages"][-1]["status"]
            == "stopped"
        )
    )
    page.get_by_text("Stopped").first.wait_for()
    msgs = api(seeded["base"], "GET", f"/playground/api/chats/{chat_id}")["messages"]
    assert any(a["name"] == "notes.md" for m in msgs for a in m["attachments"])
