# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The LLM step: Claude Code on this server, or a model turned on in an AI models provider.

``claude/<model>`` (or a bare ``sonnet`` saved before model ids): headless ``claude -p`` with no
tools, no MCP servers, no settings/skills, in an empty temp dir; the prompt goes on stdin (no PHI
in argv), JSON comes back. Uses the developer's own Claude Code login. ``NW_CLAUDE_BIN``
overrides the binary (tests point it at a stub).

``local/<provider>/<model>``: one plain completion through the provider (no tools); the engine
passes a ``resolve`` callback that turns the id into a ``src/agents`` provider (and, for a
``claude/`` id, only checks the model is turned on in AI models).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import tempfile
from typing import Any, Awaitable, Callable, Mapping

LLM_TIMEOUT_SECONDS = 120.0
MAX_ATTEMPTS = 3

MODELS = [
    {"id": "sonnet", "label": "Claude Sonnet"},
    {"id": "opus", "label": "Claude Opus"},
    {"id": "haiku", "label": "Claude Haiku"},
]
DEFAULT_MODEL = "claude/sonnet"
ProviderResolver = Callable[[str], Awaitable[Any]]


class LlmError(Exception):
    def __init__(self, code: str, category: str, message: str, *, attempts: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.category = category
        self.message = message
        self.attempts = attempts


# Not passed to a ``claude/<model>`` run: NW_ settings, and ANTHROPIC_* (an API key, auth token or
# base URL in node-wire's .env is for providers, and Claude Code would put it ahead of the login).
LOGIN_RUN_HIDDEN_ENV = ("NW_", "ANTHROPIC_")


def login_run_env() -> dict[str, str]:
    """The environment for Claude Code running on the developer's own login."""
    return {k: v for k, v in os.environ.items() if not k.startswith(LOGIN_RUN_HIDDEN_ENV)}


def claude_bin() -> str | None:
    explicit = os.environ.get("NW_CLAUDE_BIN", "").strip()
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    return shutil.which("claude")


def available() -> bool:
    return claude_bin() is not None


_VERSIONS: dict[tuple[str, float], str | None] = {}


async def claude_version(binary: str) -> str | None:
    """``2.1.3`` from ``claude --version`` (cached per binary and its mtime)."""
    try:
        key = (binary, os.path.getmtime(binary))
    except OSError:
        return None
    if key in _VERSIONS:
        return _VERSIONS[key]
    version: str | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        version = (out.decode(errors="replace").strip().split() or [None])[0]
    except (OSError, asyncio.TimeoutError, NotImplementedError):
        # NotImplementedError: the event loop can't spawn subprocesses (Windows selector loop).
        version = None
    _VERSIONS[key] = version
    return version


LOGIN_CHECK_PROMPT = "Reply with the single word OK."


async def check_login(model: str = "haiku", timeout: float = 90.0) -> str | None:
    """Ask Claude Code for one tiny answer (no tools). None when it works, else why not."""
    binary = claude_bin()
    if binary is None:
        return (
            "Claude Code isn't installed on the server (put `claude` on PATH or set NW_CLAUDE_BIN)."
        )
    try:
        await _once(headless_argv(binary, model), LOGIN_CHECK_PROMPT, timeout)
    except LlmError as exc:
        return exc.message
    return None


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
    if "invalid api key" in blob or "401" in blob:
        return LlmError(
            "LLM_AUTH",
            "AUTH",
            "Claude Code rejected its credentials (401). Run `claude` once to log in again; "
            "an ANTHROPIC_API_KEY in Claude Code's own environment also takes precedence over the login.",
        )
    if "not logged in" in blob or "login" in blob or "invalid api key" in blob or "/login" in blob:
        return LlmError(
            "LLM_AUTH", "AUTH", "Claude Code isn't logged in. Run `claude` once to log in."
        )
    if "rate limit" in blob or "429" in blob or "overloaded" in blob or "529" in blob:
        return LlmError("LLM_RATE_LIMITED", "RETRYABLE", "Claude is rate limited or overloaded.")
    return LlmError("LLM_FAILED", "FATAL", f"Claude Code exited with code {returncode}.")


async def _once(argv: list[str], prompt: str, timeout: float) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="nw-llm-") as cwd:
        env = login_run_env()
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
    # The whole tree: on Windows `claude` is often claude.cmd, and killing cmd.exe alone would
    # leave Claude running with our pipes open.
    from playground.engine.proc import kill_tree

    kill_tree(proc.pid)
    with contextlib.suppress(ProcessLookupError):  # already gone
        proc.kill()


def _cli_model(model: str) -> str | None:
    if model.startswith("claude/"):
        return model.split("/", 1)[1] or None
    return model if model in {m["id"] for m in MODELS} else None


async def run_llm(
    action: str,
    model: str,
    inputs: Mapping[str, Any],
    *,
    timeout: float = LLM_TIMEOUT_SECONDS,
    resolve: ProviderResolver | None = None,
) -> dict[str, Any]:
    """Run one LLM step. Returns its ``output``; raises :class:`LlmError` on failure."""
    model = model or DEFAULT_MODEL
    if inputs.get("text") in (None, ""):
        raise LlmError("VALIDATION_ERROR", "BUSINESS", "text: input is required")
    prompt = build_prompt(action, inputs)
    if model.startswith("local/"):
        text, meta = await _via_provider(model, prompt, timeout, resolve)
    else:
        if resolve is not None:  # checks the model is turned on in AI models
            await _resolve(resolve, model)
        text, meta = await _via_claude(model, prompt, timeout)
    if action == "summarize":
        return {"summary": text, **meta}
    try:
        data = json.loads(_strip_fence(text))
    except json.JSONDecodeError:
        raise LlmError(
            "VALIDATION_ERROR", "BUSINESS", "extract: the model's reply isn't JSON"
        ) from None
    schema = inputs.get("schema")
    if isinstance(schema, Mapping) and schema:
        problem = _schema_problem(data, schema)
        if problem:
            raise LlmError("VALIDATION_ERROR", "BUSINESS", f"extract: {problem}")
    return {"data": data, **meta}


async def _retrying(once: Callable[[], Awaitable[Any]]) -> Any:
    last: LlmError | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return await once()
        except LlmError as exc:
            exc.attempts = attempt
            last = exc
            if exc.category != "RETRYABLE" or attempt == MAX_ATTEMPTS:
                raise
            await asyncio.sleep(min(2**attempt, 8))
    raise last or LlmError("LLM_FAILED", "FATAL", "no answer")  # pragma: no cover


async def _via_claude(model: str, prompt: str, timeout: float) -> tuple[str, dict[str, Any]]:
    cli = _cli_model(model)
    if cli is None:
        raise LlmError(
            "VALIDATION_ERROR", "BUSINESS", f"Unknown model {model}. Pick one in the step."
        )
    binary = claude_bin()
    if binary is None:
        raise LlmError(
            "LLM_UNAVAILABLE",
            "FATAL",
            "Claude Code isn't installed (set NW_CLAUDE_BIN or put `claude` on PATH). "
            "Pick a model from an AI models provider instead.",
        )
    argv = headless_argv(binary, cli)
    payload = await _retrying(lambda: _once(argv, prompt, timeout))
    text = str(payload.get("result") or "").strip()
    meta = {"model": model, "cost_usd": payload.get("total_cost_usd")}
    return text, {k: v for k, v in meta.items() if v is not None}


async def _via_provider(
    model: str, prompt: str, timeout: float, resolve: ProviderResolver | None
) -> tuple[str, dict[str, Any]]:
    from agents.llm_base import LLMMessage

    if resolve is None:
        raise LlmError("LLM_UNAVAILABLE", "FATAL", "Provider models aren't available here.")
    provider = await _resolve(resolve, model)

    async def once() -> Any:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(
                    provider.chat_with_tools, [LLMMessage(role="user", content=prompt)], []
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            raise LlmError(
                "LLM_TIMEOUT", "RETRYABLE", f"The model didn't answer within {int(timeout)} s."
            ) from None
        except Exception as exc:  # noqa: BLE001 - provider SDK errors
            raise _classify_provider(exc) from None

    response = await _retrying(once)
    meta: dict[str, Any] = {"model": model}
    usage = getattr(response, "usage", None)
    total = getattr(usage, "total_tokens", None) if usage else None
    if total is not None:
        meta["tokens"] = total
    return str(response.content or "").strip(), meta


async def _resolve(resolve: ProviderResolver, model: str) -> Any:
    try:
        return await resolve(model)
    except LlmError:
        raise
    except Exception as exc:  # noqa: BLE001 - removed provider, model turned off
        raise LlmError("LLM_MODEL_UNAVAILABLE", "BUSINESS", _message(exc)) from None


def _message(exc: Exception) -> str:
    return str(getattr(exc, "message", None) or getattr(exc, "detail", None) or exc)


def _classify_provider(exc: Exception) -> LlmError:
    blob = f"{type(exc).__name__} {exc}".lower()
    if any(k in blob for k in ("401", "403", "unauthorized", "authentication", "api key")):
        return LlmError(
            "LLM_AUTH", "AUTH", "The provider refused the API key. Update it in AI models."
        )
    if any(k in blob for k in ("429", "rate limit", "overloaded", "529", "503", "timeout")):
        return LlmError("LLM_RATE_LIMITED", "RETRYABLE", "The model is rate limited or busy.")
    return LlmError("LLM_FAILED", "FATAL", f"The model call failed: {str(exc)[:200]}")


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
