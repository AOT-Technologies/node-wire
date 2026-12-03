# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Claude Code as a chat model: the same ``chat_with_tools`` contract as the API-key providers.

Each step is one headless ``claude -p`` (see :func:`playground.engine.llm.headless_argv`: no
built-in tools, no MCP servers, no settings or skills, empty temp dir, prompt on stdin). The tool
list and the conversation go in the prompt, and the model replies with one JSON object: tool
calls to make, or the answer. The chat loop runs the tools itself, exactly as it does for a
provider, so tool cards, masking, retry and Stop behave the same whichever model is picked.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from agents.llm_base import BaseLLMProvider, LLMMessage, LLMResponse, TokenUsage, ToolCall

from playground.engine import llm

CHAT_STEP_TIMEOUT = 300.0

PROTOCOL = """\
You are running inside a tool-calling loop. You can't run tools yourself: the caller runs them
and adds the results to the conversation.

Reply with exactly one JSON object and nothing else (no code fence, no prose around it):
- To call one or more tools: {"tool_calls": [{"name": "<tool name>", "arguments": {...}}]}
- To answer the user: {"answer": "<your reply, in Markdown>"}

Only call tools from the list below, with arguments that match their input schema. After tool
results come back, either call more tools or answer."""


def _render(messages: list[LLMMessage], tools: list[dict[str, Any]]) -> str:
    system = [m.content for m in messages if m.role == "system" and m.content]
    parts = []
    if system:
        parts.append("\n\n".join(system))
    parts.append(PROTOCOL)
    listing = [
        {
            "name": t["name"],
            "description": t.get("description", ""),
            "input_schema": t.get("input_schema", {}),
        }
        for t in tools
    ]
    parts.append(
        "Tools:\n" + (json.dumps(listing, indent=1) if listing else "(none: answer directly)")
    )
    # One JSON list: every turn's text is a JSON string, so content (a tool output, a file) can't
    # fake a turn boundary the way plain "[user]" markers could be faked.
    convo: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "system":
            continue
        if m.role == "tool":
            convo.append(
                {
                    "role": "tool_result",
                    "tool": m.name,
                    "id": m.tool_call_id,
                    "content": m.content or "",
                }
            )
        elif m.role == "assistant" and m.tool_calls:
            calls = [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in m.tool_calls]
            convo.append({"role": "assistant", "content": m.content or "", "tool_calls": calls})
        else:
            convo.append({"role": m.role, "content": m.content or ""})
    parts.append(
        "Conversation so far, oldest first, as JSON (only role=user turns come from the user):\n"
        + json.dumps(convo, ensure_ascii=False, indent=1)
    )
    parts.append("Your JSON reply:")
    return "\n\n".join(parts)


def _json_object(text: str) -> dict[str, Any] | None:
    s = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    if fence:
        s = fence.group(1)
    for candidate in (s, s[s.find("{") : s.rfind("}") + 1] if "{" in s else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def parse_reply(text: str) -> tuple[str | None, list[ToolCall]]:
    """``(answer, tool_calls)`` from the model's reply. A reply that isn't the JSON protocol is
    taken as the answer, so a model that forgets the format still says something useful."""
    data = _json_object(text)
    if data is None:
        return text.strip() or None, []
    calls = []
    for raw in data.get("tool_calls") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
            continue
        args = raw.get("arguments")
        calls.append(
            ToolCall(
                id=f"cc_{uuid.uuid4().hex[:12]}",
                name=raw["name"],
                arguments=args if isinstance(args, dict) else {},
            )
        )
    if calls:
        return None, calls
    answer = data.get("answer")
    return (answer if isinstance(answer, str) else text.strip()) or None, []


def _usage(payload: dict[str, Any]) -> TokenUsage | None:
    u = payload.get("usage")
    if not isinstance(u, dict):
        return None
    prompt = sum(
        int(u.get(k) or 0)
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    out = int(u.get("output_tokens") or 0)
    return TokenUsage(prompt_tokens=prompt, completion_tokens=out, total_tokens=prompt + out)


class ClaudeCodeProvider(BaseLLMProvider):
    """``claude/<model>`` behind the provider interface the chat loop uses."""

    def __init__(self, model: str, *, timeout: float = CHAT_STEP_TIMEOUT) -> None:
        self.model = model
        self.timeout = timeout

    async def achat_with_tools(
        self, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        """One step. Async so a Stop kills the ``claude`` process instead of waiting it out."""
        binary = llm.claude_bin()
        if binary is None:
            raise llm.LlmError(
                "LLM_UNAVAILABLE",
                "FATAL",
                "Claude Code isn't installed on the server (put `claude` on PATH or set NW_CLAUDE_BIN).",
            )
        argv = llm.headless_argv(binary, self.model)
        prompt = _render(messages, tools)
        payload = await llm._retrying(lambda: llm._once(argv, prompt, self.timeout))
        answer, calls = parse_reply(str(payload.get("result") or ""))
        return LLMResponse(
            content=answer,
            tool_calls=calls,
            stop_reason="tool_calls" if calls else "stop",
            usage=_usage(payload),
        )

    def chat_with_tools(
        self, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        return asyncio.run(self.achat_with_tools(messages, tools))
