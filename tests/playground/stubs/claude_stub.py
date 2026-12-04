#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""A stand-in for the Claude Code CLI in e2e tests (NW_CLAUDE_BIN).

LLM step and chat (``--output-format json``): prints one JSON result (chat: a tool call, then an
answer); "sleep-for-cancel" in the prompt
makes it hang so a run can be cancelled. Build with AI (``stream-json``): Review mode writes
review.json; Build mode copies the widgets fixture spec to draft-openapi.yaml and applies
"Leave these actions out" by dropping those operations.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "widgets-openapi.yaml"
args = sys.argv[1:]
if "--version" in args:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
prompt = sys.stdin.read()
fmt = args[args.index("--output-format") + 1] if "--output-format" in args else "text"


def emit(ev: dict) -> None:
    sys.stdout.write(json.dumps(ev) + "\n")
    sys.stdout.flush()


if fmt == "json":
    if "sleep-for-cancel" in prompt:
        time.sleep(120)
    if "tool-calling loop" in prompt:
        # Chat: call the first listed tool once, then answer from its result.
        listing = re.search(r"Tools:\n(\[.*?\n\])", prompt, re.S)
        tools = json.loads(listing.group(1)) if listing else []
        if tools and '"tool_result"' not in prompt:
            reply = {"tool_calls": [{"name": tools[0]["name"], "arguments": {}}]}
        else:
            reply = {"answer": "Stub chat answer."}
        print(
            json.dumps(
                {
                    "type": "result",
                    "is_error": False,
                    "result": json.dumps(reply),
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                }
            )
        )
        sys.exit(0)
    if "Reply with one JSON value only" in prompt:
        print(
            json.dumps(
                {
                    "type": "result",
                    "is_error": False,
                    "result": '{"name": "stub"}',
                    "total_cost_usd": 0.0,
                }
            )
        )
    else:
        print(
            json.dumps(
                {
                    "type": "result",
                    "is_error": False,
                    "result": "Stub summary of the input.",
                    "total_cost_usd": 0.0,
                }
            )
        )
    sys.exit(0)

session = "stub-session"
emit({"type": "system", "subtype": "init", "session_id": session})
cwd = Path(os.getcwd())
if "Review mode" in prompt:
    names = sorted(p.name for p in (cwd / "resources").iterdir())
    for n in names:
        emit(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Read",
                            "input": {"file_path": str(cwd / "resources" / n)},
                        }
                    ]
                },
            }
        )
    (cwd / "review.json").write_text(
        json.dumps(
            {
                "summary": "A small widgets API.",
                "resources": [
                    {"name": n, "findings": ["4 requests", "Bearer auth"]} for n in names
                ],
                "coverage": [
                    {"area": "auth", "level": "good", "note": "Bearer"},
                    {"area": "pagination", "level": "missing", "note": "none seen"},
                ],
                "questions": [
                    {
                        "id": "deletes",
                        "question": "Include delete?",
                        "reason": "It's destructive.",
                        "options": [
                            {"value": "yes", "label": "Include"},
                            {"value": "no", "label": "Leave out"},
                        ],
                        "allow_free": True,
                    }
                ],
            }
        )
    )
else:
    spec = (
        (cwd / "draft-openapi.yaml").read_text()
        if (cwd / "draft-openapi.yaml").exists()
        else FIXTURE.read_text()
    )
    m = re.search(r"Leave these actions out.*?\n((?:- .*\n)+)", prompt, re.S)
    if m:
        for name in re.findall(r"- (\w+)", m.group(1)):
            spec = re.sub(
                rf"\n    (get|post|put|delete|patch):\n      operationId: {name}\n(?:      .*\n|        .*\n|          .*\n|            .*\n|              .*\n)*",
                "\n",
                spec,
            )
    emit(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Write",
                        "input": {"file_path": str(cwd / "draft-openapi.yaml")},
                    }
                ]
            },
        }
    )
    (cwd / "draft-openapi.yaml").write_text(spec)
    (cwd / "build-summary.md").write_text(
        "# Widgets\n\n## Left out\n\n" + ("- delete_widget\n" if m else "(nothing)\n")
    )
    emit(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": "./check-spec"}}
                ]
            },
        }
    )
emit(
    {
        "type": "result",
        "is_error": False,
        "result": "DONE",
        "total_cost_usd": 0.02,
        "duration_ms": 1500,
        "session_id": session,
    }
)
