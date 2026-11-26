# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The LLM step, through the Claude Code CLI.

Headless ``claude -p`` with no tools, no MCP servers, no settings/skills, in an empty temp dir;
the prompt goes on stdin (no PHI in argv), JSON comes back. Uses the developer's own Claude Code
login. ``NW_CLAUDE_BIN`` overrides the binary (tests point it at a stub).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import tempfile
from typing import Any, Mapping

LLM_TIMEOUT_SECONDS = 120.0
MAX_ATTEMPTS = 3

MODELS = [
    {"id": "sonnet", "label": "Claude Sonnet"},
    {"id": "opus", "label": "Claude Opus"},
    {"id": "haiku", "label": "Claude Haiku"},
]
DEFAULT_MODEL = "sonnet"


class LlmError(Exception):
    def __init__(self, code: str, category: str, message: str, *, attempts: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.category = category
        self.message = message
        self.attempts = attempts


def claude_bin() -> str | None:
    explicit = os.environ.get("NW_CLAUDE_BIN", "").strip()
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    return shutil.which("claude")


def available() -> bool:
    return claude_bin() is not None


def headless_argv(binary: str, model: str, *, output_format: str = "json") -> list[str]:
    """``claude -p`` with every tool, MCP server, setting source and skill switched off.

    ``--bare`` is deliberately not used: it skips keychain reads, which would hide the login.
    """
    return [
        binary,
        "-p",
        "--output-format",
        output_format,
        "--model",
        model,
        "--tools",
        "",
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]


def build_prompt(action: str, inputs: Mapping[str, Any]) -> str:
    text = inputs.get("text")
    if not isinstance(text, str):
        text = json.dumps(text, indent=2, default=str)
    if action == "summarize":
        lines = inputs.get("max_lines")
        limit = (
            f" in at most {int(lines)} lines" if isinstance(lines, (int, float)) and lines else ""
        )
        return (
            f"Summarize the following data{limit}. Reply with the summary only, plain text, no "
            f"preamble.\n\n---\n{text}\n---"
        )
    schema = inputs.get("schema") or {}
    return (
        "Extract fields from the following data. Reply with one JSON object only (no code fence, "
        "no prose) that matches this JSON schema:\n"
        f"{json.dumps(schema, indent=2)}\n\n---\n{text}\n---"
    )


def _classify(stdout: str, stderr: str, returncode: int) -> LlmError:
    blob = f"{stdout}\n{stderr}".lower()
    if "not logged in" in blob or "login" in blob or "invalid api key" in blob or "/login" in blob:
        return LlmError(
            "LLM_AUTH", "AUTH", "Claude Code isn't logged in. Run `claude` once to log in."
        )
    if "rate limit" in blob or "429" in blob or "overloaded" in blob or "529" in blob:
        return LlmError("LLM_RATE_LIMITED", "RETRYABLE", "Claude is rate limited or overloaded.")
    return LlmError("LLM_FAILED", "FATAL", f"Claude Code exited with code {returncode}.")


async def _once(argv: list[str], prompt: str, timeout: float) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="nw-llm-") as cwd:
        env = {k: v for k, v in os.environ.items() if not k.startswith("NW_")}
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            _kill(proc)
            await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise LlmError(
                "LLM_TIMEOUT", "RETRYABLE", f"Claude didn't answer within {int(timeout)} s."
            )
    stdout, stderr = out.decode(errors="replace"), err.decode(errors="replace")
    try:
        payload = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except (json.JSONDecodeError, IndexError):
        payload = {}
    if proc.returncode != 0 or payload.get("is_error"):
        result = str(payload.get("result") or "")
        raise _classify(result or stdout, stderr, proc.returncode or 1)
    return payload


def _kill(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def run_llm(
    action: str, model: str, inputs: Mapping[str, Any], *, timeout: float = LLM_TIMEOUT_SECONDS
) -> dict[str, Any]:
    """Run one LLM step. Returns its ``output``; raises :class:`LlmError` on failure."""
    binary = claude_bin()
    if binary is None:
        raise LlmError(
            "LLM_UNAVAILABLE",
            "FATAL",
            "Claude Code isn't installed (set NW_CLAUDE_BIN or put `claude` on PATH).",
        )
    if inputs.get("text") in (None, ""):
        raise LlmError("VALIDATION_ERROR", "BUSINESS", "text: input is required")
    prompt = build_prompt(action, inputs)
    argv = headless_argv(binary, model or DEFAULT_MODEL)
    last: LlmError | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            payload = await _once(argv, prompt, timeout)
            break
        except LlmError as exc:
            exc.attempts = attempt
            last = exc
            if exc.category != "RETRYABLE" or attempt == MAX_ATTEMPTS:
                raise
            await asyncio.sleep(min(2**attempt, 8))
    else:  # pragma: no cover - loop always breaks or raises
        raise last or LlmError("LLM_FAILED", "FATAL", "no answer")
    text = str(payload.get("result") or "").strip()
    meta = {"model": model, "cost_usd": payload.get("total_cost_usd")}
    if action == "summarize":
        return {"summary": text, **{k: v for k, v in meta.items() if v is not None}}
    try:
        data = json.loads(_strip_fence(text))
    except json.JSONDecodeError:
        raise LlmError(
            "VALIDATION_ERROR", "BUSINESS", "extract: Claude's reply isn't JSON"
        ) from None
    schema = inputs.get("schema")
    if isinstance(schema, Mapping) and schema:
        problem = _schema_problem(data, schema)
        if problem:
            raise LlmError("VALIDATION_ERROR", "BUSINESS", f"extract: {problem}")
    return {"data": data, **{k: v for k, v in meta.items() if v is not None}}


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


def _schema_problem(data: Any, schema: Mapping[str, Any]) -> str | None:
    try:
        import jsonschema  # type: ignore[import-untyped]
    except ImportError:  # pragma: no cover - jsonschema ships with the MCP extra
        if schema.get("type") == "object" and not isinstance(data, dict):
            return "expected a JSON object"
        return None
    try:
        jsonschema.validate(data, dict(schema))
    except jsonschema.ValidationError as exc:
        return f"output doesn't match the schema: {exc.message}"
    except jsonschema.SchemaError:
        return "the step's schema isn't a valid JSON schema"
    return None
