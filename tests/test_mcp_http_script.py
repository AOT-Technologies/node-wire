#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""The MCP client used by the scripts that check a running server reads a server-sent event whole."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

_SPEC = importlib.util.spec_from_file_location(
    "mcp_http", Path(__file__).resolve().parents[1] / "scripts" / "mcp_http.py"
)
assert _SPEC and _SPEC.loader
mcp_http = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mcp_http)


def _rpc(body: str) -> Any:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body))
    )
    return mcp_http.McpSession(client, "http://test/mcp", {}).rpc("tools/call", {})


@pytest.mark.parametrize("separator", [" ", " ", "\x85"])
def test_a_result_holding_a_unicode_line_break_is_read_whole(separator: str) -> None:
    """str.splitlines() splits on these, which a tool result can carry unescaped."""
    text = f"name: Rex{separator}the dog"
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}
    event = "event: message\r\ndata: " + json.dumps(reply, ensure_ascii=False) + "\r\n\r\n"
    assert _rpc(event)["result"]["content"][0]["text"] == text


def test_a_plain_json_reply_without_events_is_still_read() -> None:
    assert _rpc('{"jsonrpc": "2.0", "id": 1, "result": {}}')["result"] == {}
