# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Build with AI on any AI models provider: the same stages and outputs as the Claude Code run
(:mod:`playground.api.claude_harness`), driven by the playground's own tool loop.

The model gets the ``build-node-wire-connector`` skill as its system prompt and six tools, all
confined to the job's work folder (outside the repo): ``list_files``, ``read_file``, ``grep``,
``write_file`` and ``edit_file`` (only ``review.json``, ``draft-openapi.yaml`` and
``build-summary.md``), and ``check_spec`` (the check-only generator run). No shell, no web, no
other path: every path is resolved and must stay inside the folder. Limits match Claude Code's:
80 turns and 10 minutes a stage. The conversation is kept in ``.agent/messages.json`` so Build
continues where Review stopped, as Claude Code's ``--resume`` does.

:func:`run_stage` returns the same ``(_Stream, exit code)`` pair as the Claude Code stage, so
everything after the agent (copy-back, the server's own check-only run, checks) is shared.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

logger = logging.getLogger("playground.build.agent")

STAGE_TIMEOUT = 600.0
TURN_CAP = 80
POLL_SECONDS = 0.5
READ_LINES = 2000
READ_CHARS = 100_000
WRITE_BYTES = 2_000_000
GREP_MATCHES = 100
LIST_ENTRIES = 300
TRANSCRIPT = Path(".agent") / "messages.json"
TRANSCRIPT_CHARS = 300_000
KEEP_RECENT = 20
WRITABLE = frozenset({"review.json", "draft-openapi.yaml", "build-summary.md"})
HIDDEN_DIRS = frozenset({".agent", ".claude", "scratch"})

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "description": "List files in the work folder (or a sub-folder), with sizes.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Folder, default '.'"}},
        },
    },
    {
        "name": "read_file",
        "description": (
            "Read a text file from the work folder. Long files come in pages: pass offset (first "
            f"line, 1-based) and limit (lines, at most {READ_LINES})."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer", "minimum": 1},
                "limit": {"type": "integer", "minimum": 1},
            },
            "required": ["path"],
        },
    },
    {
        "name": "grep",
        "description": "Find lines containing some text (case-insensitive) in the work folder's files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "path": {"type": "string", "description": "File or folder, default '.'"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "write_file",
        "description": (
            "Write a whole file. Only review.json, draft-openapi.yaml and build-summary.md can be "
            "written."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": (
            "Replace text in one of the files you write. old_string must occur exactly once "
            "unless replace_all is true."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    },
    {
        "name": "check_spec",
        "description": (
            "Run the check-only generator on draft-openapi.yaml (codegen + gate into ./scratch). "
            "Returns report.json's gate result and any soft-dropped operations."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
]

TOOL_NOTES = """

## Tools in this run

You work through tools, not a shell: `list_files`, `read_file`, `grep`, `write_file`,
`edit_file` and `check_spec` (it is `./check-spec`). Paths are relative to the work folder.
You can write only `review.json`, `draft-openapi.yaml` and `build-summary.md`. The skill's
references are included below; you don't need to read them from disk. Finish every stage with a
reply (no tool call) whose last line is `DONE`, or `FAILED: <reason>`.
"""


class ToolError(Exception):
    """A refused or failed tool call; its message goes back to the model."""


def system_prompt(skill_dir: Path) -> str:
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    parts = [skill, TOOL_NOTES]
    refs = skill_dir / "references"
    for ref in sorted(refs.glob("*.md")) if refs.is_dir() else []:
        parts.append(f"\n## references/{ref.name}\n\n{ref.read_text(encoding='utf-8')}")
    return "".join(parts)


# ---- the tools (sync; run off the event loop) ----------------------------------------------


def resolve(work: Path, raw: Any, *, default: str | None = None) -> Path:
    """``raw`` inside ``work``, symlinks followed; anything outside is refused."""
    text = str(raw if raw not in (None, "") else (default or "")).strip()
    if not text:
        raise ToolError("path is required")
    if "\x00" in text:
        raise ToolError("invalid path")
    if text.startswith(("/", "~")) or (len(text) > 1 and text[1] == ":"):
        raise ToolError("use a path relative to the work folder")
    root = work.resolve()
    path = (root / text).resolve()
    if path != root and not path.is_relative_to(root):
        raise ToolError("that path is outside the work folder")
    return path


def _rel(work: Path, path: Path) -> str:
    rel = path.relative_to(work.resolve()).as_posix()
    return rel or "."


def _visible(work: Path, path: Path) -> bool:
    """A file the model may see: inside the folder once symlinks are followed, not internal."""
    root = work.resolve()
    try:
        real = path.resolve()
    except OSError:
        return False
    if real != root and not real.is_relative_to(root):
        return False
    parts = path.relative_to(root).parts if path.is_relative_to(root) else ()
    return not (parts and parts[0] in HIDDEN_DIRS)


def list_files(work: Path, args: dict[str, Any]) -> str:
    base = resolve(work, args.get("path"), default=".")
    if not base.is_dir():
        raise ToolError("not a folder")
    lines: list[str] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file() or not _visible(work, p):
            continue
        if len(lines) >= LIST_ENTRIES:
            lines.append(f"… more than {LIST_ENTRIES} files")
            break
        lines.append(f"{_rel(work, p)} ({p.stat().st_size} bytes)")
    return "\n".join(lines) or "(no files)"


def read_file(work: Path, args: dict[str, Any]) -> str:
    path = resolve(work, args.get("path"))
    if not path.is_file():
        raise ToolError("no such file")
    if path.suffix.lower() == ".pdf":
        raise ToolError(
            "PDFs can't be read as text in this run. Work from the other resources, and say in "
            "build-summary.md (or the review) what the PDF might have added."
        )
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    start = max(1, int(args.get("offset") or 1))
    count = max(1, min(int(args.get("limit") or READ_LINES), READ_LINES))
    page = lines[start - 1 : start - 1 + count]
    body = "\n".join(page)
    if len(body) > READ_CHARS:
        body = body[:READ_CHARS] + "\n… (cut: read a smaller range)"
    end = start + len(page) - 1
    head = f"{_rel(work, path)}: lines {start}-{end} of {len(lines)}"
    return f"{head}\n{body}" if page else f"{head}\n(no lines in that range)"


def grep(work: Path, args: dict[str, Any]) -> str:
    needle = str(args.get("text") or "")
    if not needle:
        raise ToolError("text is required")
    base = resolve(work, args.get("path"), default=".")
    files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
    low = needle.lower()
    out: list[str] = []
    for f in files:
        if not _visible(work, f) or f.suffix.lower() == ".pdf" or f.stat().st_size > 5_000_000:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if low in line.lower():
                out.append(f"{_rel(work, f)}:{n}: {line.strip()[:300]}")
                if len(out) >= GREP_MATCHES:
                    return "\n".join(out) + f"\n… stopped at {GREP_MATCHES} matches"
    return "\n".join(out) or "(no matches)"


def _writable(work: Path, raw: Any) -> Path:
    path = resolve(work, raw)
    if _rel(work, path) not in WRITABLE:
        raise ToolError(f"only {', '.join(sorted(WRITABLE))} can be written")
    return path


def write_file(work: Path, args: dict[str, Any]) -> str:
    path = _writable(work, args.get("path"))
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolError("content must be a string")
    data = content.encode("utf-8")
    if len(data) > WRITE_BYTES:
        raise ToolError(f"files are limited to {WRITE_BYTES} bytes")
    path.write_bytes(data)
    return f"wrote {_rel(work, path)} ({len(data)} bytes)"


def edit_file(work: Path, args: dict[str, Any]) -> str:
    path = _writable(work, args.get("path"))
    if not path.is_file():
        raise ToolError("no such file; write it first")
    old, new = args.get("old_string"), args.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or not old:
        raise ToolError("old_string and new_string must be strings; old_string can't be empty")
    text = path.read_text(encoding="utf-8")
    found = text.count(old)
    if found == 0:
        raise ToolError("old_string not found")
    if found > 1 and not args.get("replace_all"):
        raise ToolError(f"old_string occurs {found} times; add context or set replace_all")
    updated = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    if len(updated.encode("utf-8")) > WRITE_BYTES:
        raise ToolError(f"files are limited to {WRITE_BYTES} bytes")
    path.write_text(updated, encoding="utf-8")
    return f"edited {_rel(work, path)} ({found if args.get('replace_all') else 1} replacement(s))"


FILE_TOOLS = {
    "list_files": list_files,
    "read_file": read_file,
    "grep": grep,
    "write_file": write_file,
    "edit_file": edit_file,
}


def report_summary(work: Path, output: list[str]) -> str:
    report = work / "report.json"
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "check-spec wrote no report.json. Output:\n" + "\n".join(output[-40:])
    gate = data.get("gate") or {}
    summary = {
        "gate": {k: gate.get(k) for k in ("ok", "import_ok", "pytest_ok", "message")},
        "error": data.get("error"),
        "operations": len(data.get("operations") or data.get("actions") or []),
        "soft_dropped": data.get("soft_dropped") or data.get("dropped") or [],
        "secrets": data.get("secrets") or data.get("secret_names"),
    }
    tail = "\n".join(output[-25:]) if not gate.get("ok") else ""
    return json.dumps(summary, indent=2, default=str) + (
        f"\nOutput (tail):\n{tail}" if tail else ""
    )


# ---- the transcript ------------------------------------------------------------------------


def save_transcript(work: Path, messages: list[Any]) -> None:
    path = work / TRANSCRIPT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(m) for m in messages]), encoding="utf-8")


def load_transcript(work: Path) -> list[Any] | None:
    from agents.llm_base import LLMMessage, ToolCall

    path = work / TRANSCRIPT
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    out = []
    for m in raw:
        calls = [ToolCall(**c) for c in m.get("tool_calls") or []]
        out.append(
            LLMMessage(
                role=m["role"],
                content=m.get("content"),
                tool_calls=calls,
                tool_call_id=m.get("tool_call_id"),
                name=m.get("name"),
            )
        )
    return out


def compact(messages: list[Any]) -> list[Any]:
    """Elide old tool output once the transcript is large (the files are still on disk)."""
    total = sum(len(m.content or "") for m in messages)
    if total <= TRANSCRIPT_CHARS:
        return messages
    cut = len(messages) - KEEP_RECENT
    for i, m in enumerate(messages):
        if i < cut and m.role == "tool" and len(m.content or "") > 200:
            m.content = "[earlier tool output elided; read the file again if you need it]"
    return messages


# ---- the loop ------------------------------------------------------------------------------


async def _call_tool(
    svc: Any, job_id: str, work: Path, stream: Any, name: str, args: dict[str, Any]
) -> str:
    # The checklist and resource marks come from the same tool names Claude Code uses.
    alias = {
        "read_file": "Read",
        "write_file": "Write",
        "edit_file": "Edit",
        "grep": "Grep",
        "list_files": "Glob",
        "check_spec": "Bash",
    }.get(name, name)
    shown = (
        {"file_path": str(args.get("path") or "")}
        if name != "check_spec"
        else {"command": "./check-spec"}
    )
    await stream._tool(alias, shown)
    if name == "check_spec":
        output: list[str] = []
        log = svc._log(job_id)

        def on_line(line: str) -> None:
            output.append(line)
            log(line)

        code = await svc.run_cmd(
            job_id,
            [str(work / "check-spec")],
            cwd=work,
            log_file=svc.folder(job_id) / "log.txt",
            on_line=on_line,
            timeout=STAGE_TIMEOUT,
        )
        if code == -1:
            raise asyncio.CancelledError
        return await asyncio.to_thread(report_summary, work, output)
    fn = FILE_TOOLS.get(name)
    if fn is None:
        raise ToolError(f"unknown tool {name}")
    return await asyncio.to_thread(fn, work, args)


async def run_stage(
    svc: Any, job_id: str, stage: str, prompt: str, *, resume: bool, work: Path, model_id: str
) -> tuple[Any, int]:
    """One stage on a provider model. Returns ``(stream, code)`` like the Claude Code stage:
    0 done (the reply's last line says DONE/FAILED), -1 cancelled, -2 timed out, 1 failed."""
    from agents.llm_base import LLMMessage

    from playground.api.chat import _provider_error
    from playground.api.claude_harness import SKILL_DIR, _Stream
    from playground.api.routes_models import resolve_provider

    stream = _Stream(svc, job_id, stage)
    started = time.monotonic()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STAGE_TIMEOUT
    provider = await resolve_provider(svc.pg, model_id)
    messages = (await asyncio.to_thread(load_transcript, work)) if resume else None
    if not messages:
        messages = [LLMMessage(role="system", content=system_prompt(SKILL_DIR))]
    messages = compact(messages)
    messages.append(LLMMessage(role="user", content=prompt))
    final, code, failed = "", 1, ""
    tokens = 0

    def cancelled() -> bool:
        return job_id in svc._cancelling

    try:
        for _turn in range(TURN_CAP):
            if cancelled():
                code = -1
                break
            call = asyncio.ensure_future(
                asyncio.to_thread(provider.chat_with_tools, messages, TOOLS)
            )
            while not call.done():
                left = deadline - loop.time()
                if left <= 0 or cancelled():
                    break
                await asyncio.wait({call}, timeout=min(POLL_SECONDS, left))
            if not call.done():
                # The thread finishes on its own; its answer is dropped.
                call.cancel()
                code = -1 if cancelled() else -2
                break
            try:
                response = call.result()
            except Exception as exc:  # noqa: BLE001 - provider errors end the stage
                failed = f"The model call failed: {_provider_error(exc)}"
                break
            stream.turns += 1
            if response.usage is not None and response.usage.total_tokens:
                tokens += int(response.usage.total_tokens)
            if response.content and response.content.strip():
                svc._note(job_id, f"· {response.content.strip().splitlines()[0][:200]}")
            if not response.tool_calls:
                final, code = (response.content or "").strip(), 0
                messages.append(LLMMessage(role="assistant", content=response.content))
                break
            messages.append(
                LLMMessage(
                    role="assistant", content=response.content, tool_calls=response.tool_calls
                )
            )
            for tc in response.tool_calls:
                try:
                    result = await _call_tool(
                        svc, job_id, work, stream, tc.name, tc.arguments or {}
                    )
                except ToolError as exc:
                    result = f"Error: {exc}"
                except (OSError, ValueError, TypeError) as exc:
                    result = f"Error: {type(exc).__name__}: {exc}"
                messages.append(
                    LLMMessage(role="tool", content=result, tool_call_id=tc.id, name=tc.name)
                )
        else:
            stream.capped = True
    except asyncio.CancelledError:
        if not cancelled():
            raise
        code = -1
    finally:
        await asyncio.to_thread(save_transcript, work, messages)

    stream.result = {
        "result": final or failed,
        "is_error": bool(failed) or code not in (0, -1, -2),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "tokens": tokens or None,
    }
    if failed:
        code = 1
    return stream, code
