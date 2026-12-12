# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Build with AI: each stage is a headless Claude Code run with the build-node-wire-connector skill.

Containment: the run's working folder is outside the repo (no repo CLAUDE.md, skills or settings
load); only the project setting source is read, from that folder, so the only skill is ours and
the permissions are ours: read/write inside the folder and one command, ``./check-spec`` (a
check-only generator run). No web, shell or MCP. ``--permission-mode dontAsk`` denies anything
else. Each stage has a 10-minute limit and a turn cap. Review → ``review.json``; Build (a resumed
session) → ``draft-openapi.yaml`` + ``build-summary.md``. The developer's own Claude Code login.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
from pathlib import Path
from typing import Any

from playground.api.build_cmds import ai_workdir, read_gate, read_repairs, uv_argv
from playground.api.jobs import REPO
from playground.engine.llm import claude_bin

STAGE_TIMEOUT = 600.0
TURN_CAP = 80
DEFAULT_MODEL = "claude/sonnet"
SKILL_DIR = REPO / "nw-connector-builder" / "skills" / "build-node-wire-connector"
CHECKLIST = [
    {"id": "read", "label": "Read the resources"},
    {"id": "auth", "label": "Work out authentication"},
    {"id": "draft", "label": "Draft the OpenAPI spec"},
    {"id": "generate", "label": "Generate the connector (check-only)"},
    {"id": "done", "label": "Done"},
]


def available() -> bool:
    return claude_bin() is not None


def prepare_workdir(svc: Any, job: dict[str, Any]) -> Path:

    work = ai_workdir(job["id"])
    (work / ".claude" / "skills").mkdir(parents=True, exist_ok=True)
    skill_dst = work / ".claude" / "skills" / "build-node-wire-connector"
    shutil.rmtree(skill_dst, ignore_errors=True)
    shutil.copytree(SKILL_DIR, skill_dst, symlinks=False)
    settings = {
        "permissions": {
            "allow": [
                "Read(./**)",
                "Edit(./**)",
                "Write(./**)",
                "Glob",
                "Grep",
                "Bash(./check-spec)",
                "Skill(build-node-wire-connector)",
            ],
            "deny": ["WebFetch", "WebSearch", "Task", "Agent", "NotebookEdit"],
            "defaultMode": "dontAsk",
        },
        "enableAllProjectMcpServers": False,
    }
    (work / ".claude" / "settings.json").write_text(
        json.dumps(settings, indent=2), encoding="utf-8"
    )
    res_src = svc.folder(job["id"]) / "resources"
    res_dst = work / "resources"
    shutil.rmtree(res_dst, ignore_errors=True)
    if res_src.is_dir():
        shutil.copytree(res_src, res_dst)
    else:
        res_dst.mkdir()
    (work / "notes.md").write_text(job["state"].get("notes") or "(no notes)", encoding="utf-8")
    # The one command the agent may run: codegen + gate into ./scratch, nothing into the repo.
    gen = check_only_argv("draft-openapi.yaml", job["connector_id"], "scratch", "report.json")
    script = work / "check-spec"
    script.write_text(
        "#!/bin/sh\n# Check-only generator run: codegen + gate into ./scratch.\nexec "
        + " ".join(_sh(a) for a in gen)
        + "\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    return work


def check_only_argv(spec: str, connector_id: str, scratch: str, report: str) -> list[str]:
    """The check-only generator run (codegen + gate, nothing into the repo)."""
    return uv_argv(
        "nw-connector-builder",
        "from-openapi",
        "--check-only",
        "--path",
        spec,
        "--id",
        connector_id,
        "--scratch-dir",
        scratch,
        "--report-path",
        report,
        "--no-mcp",
    )


def _sh(arg: str) -> str:
    return "'" + arg.replace("'", "'\"'\"'") + "'"


def argv_for(model: str, session_id: str | None) -> list[str]:
    binary = claude_bin()
    assert binary is not None
    argv = [
        binary,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        model,
        "--tools",
        "Read,Write,Edit,Glob,Grep,Bash,Skill",
        "--allowedTools",
        "Read(./**) Write(./**) Edit(./**) Glob Grep Bash(./check-spec) Skill",
        "--disallowedTools",
        "WebFetch WebSearch",
        "--permission-mode",
        "dontAsk",
        "--strict-mcp-config",
        "--setting-sources",
        "project",
    ]
    if session_id:
        argv += ["--resume", session_id]
    return argv


class _Stream:
    """Turns stream-json events into checklist/resource updates and log lines."""

    def __init__(self, svc: Any, job_id: str, stage: str) -> None:
        self.svc, self.job_id, self.stage = svc, job_id, stage
        self.session_id: str | None = None
        self.result: dict[str, Any] | None = None
        self.turns = 0
        self.reading: list[str] = []
        self.marks: set[str] = set()
        self.capped = False

    async def on_line(self, line: str) -> None:
        if not line.strip().startswith("{"):
            if line.strip():
                self.svc._note(self.job_id, line)
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self.session_id = ev.get("session_id") or self.session_id
        elif kind == "assistant":
            self.turns += 1
            if self.turns > TURN_CAP and not self.capped:
                self.capped = True
                self.svc.runner.cancel(self.job_id)
                self.svc._note(self.job_id, f"stopped: more than {TURN_CAP} turns")
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    await self._tool(block.get("name", ""), block.get("input") or {})
                elif block.get("type") == "text" and block.get("text", "").strip():
                    first = block["text"].strip().splitlines()[0]
                    self.svc._note(self.job_id, f"· {first[:200]}")
        elif kind == "result":
            self.result = ev
            self.session_id = ev.get("session_id") or self.session_id

    async def _tool(self, name: str, args: dict[str, Any]) -> None:
        path = str(
            args.get("file_path")
            or args.get("path")
            or args.get("pattern")
            or args.get("command")
            or ""
        )
        rel = (
            path.split("/resources/", 1)[1]
            if "/resources/" in path
            else (path[10:] if path.startswith("resources/") else None)
        )
        self.svc._note(self.job_id, f"→ {name} {Path(path).name if path else ''}".rstrip())
        if rel:
            await self._resource(rel, "reading")
            await self.mark("read")
        if name in ("Write", "Edit") and path.endswith("draft-openapi.yaml"):
            await self.mark("auth")
            await self.mark("draft")
        if name == "Bash" and "check-spec" in path:
            await self.mark("draft")
            await self.mark("generate")

    async def mark(self, item: str) -> None:
        if item in self.marks:
            return
        self.marks.add(item)
        self.svc.pg.hub.publish(
            f"build:{self.job_id}", "progress", {"stage": self.stage, "marks": sorted(self.marks)}
        )
        # Persist (awaited, so it can't land after the stage's final save), so a refresh
        # mid-build keeps the checklist.
        job = await self.svc.load(self.job_id)
        job["state"]["checklist"] = sorted(set(job["state"].get("checklist") or []) | self.marks)
        await self.svc.save(job, event="progress")

    async def _resource(self, name: str, status: str) -> None:
        if name in self.reading:
            return
        self.reading.append(name)
        job = await self.svc.load(self.job_id)
        for r in job["state"].get("resources") or []:
            if r["name"] == name and r["status"] == "waiting":
                r["status"] = status
        await self.svc.save(job, event="progress")


async def _run_stage(
    svc: Any, job_id: str, stage: str, prompt: str, *, resume: bool
) -> tuple[_Stream, int]:
    job = await svc.load(job_id)
    work = (
        # Copies the skill and the resources: off the event loop.
        await asyncio.to_thread(prepare_workdir, svc, job)
        if not resume or not job["state"].get("workdir")
        else Path(job["state"]["workdir"])
    )
    if resume:
        # Refresh what the agent may read (resources, notes); keep its outputs.
        (work / "notes.md").write_text(job["state"].get("notes") or "(no notes)", encoding="utf-8")
    job["state"]["workdir"] = str(work)
    await svc.save(job)
    stream = _Stream(svc, job_id, stage)
    cli_model, key_env = await agent_model(svc.pg, job["state"].get("model") or DEFAULT_MODEL)
    argv = argv_for(cli_model, job.get("session_id") if resume else None)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("NW_", "OPENAI", "GROQ", "STRIPE", "SLACK"))
    }
    code = await svc.run_cmd(
        job_id,
        argv,
        cwd=work,
        log_file=svc.folder(job_id) / "log.txt",
        on_line=svc._log(job_id),
        timeout=STAGE_TIMEOUT,
        stdin=prompt.encode(),
        on_stdout_line=stream.on_line,
        env={**_clean_env(env), **key_env},
    )
    return stream, code


async def agent_model(pg: Any, model_id: str) -> tuple[str, dict[str, str]]:
    """``(--model value, extra env)`` for the agent's model.

    ``claude/<model>`` runs on the server's Claude Code login. ``local/<provider>/<model>`` must be
    an Anthropic provider from AI models: Claude Code then runs with that provider's API key.
    """
    from playground.api import models, vault
    from playground.api.errors import validation
    from playground.api.routes_models import check_model

    problem = await check_model(pg, model_id, allow_claude=True, anthropic_only=True)
    if problem:
        raise validation(problem)
    cli = models.claude_cli_model(model_id)
    if cli:
        return cli, {}
    pid, model = models.split_local(model_id) or ("", "")
    row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (pid,))
    key = vault.decrypt(row["api_key_enc"]) if row and row["api_key_enc"] else ""
    if not key:
        raise validation(f"{pid} has no API key saved. Add it in AI models.")
    return model, {"ANTHROPIC_API_KEY": key}


def _clean_env(env: dict[str, str]) -> dict[str, str]:
    # JobRunner merges os.environ; blank the secrets the agent must not see.
    blank = {
        k: ""
        for k in os.environ
        if k.startswith(
            (
                "NW_",
                # .env's Anthropic settings are for providers; Claude Code would put an
                # ANTHROPIC_API_KEY ahead of the login. A provider's key comes back via key_env.
                "ANTHROPIC_",
                "OPENAI",
                "GROQ",
                "STRIPE",
                "SLACK",
                "EPIC",
                "CERNER",
                "SALESFORCE",
                "GOOGLE",
                "SMTP",
                "NVIDIA",
                "OPENROUTER",
            )
        )
    }
    return {**env, **blank}


def _copy_back(svc: Any, job_id: str, work: Path, names: list[str]) -> None:
    dst = svc.folder(job_id)
    for n in names:
        src = work / n
        if src.is_file():
            shutil.copy2(src, dst / n)


def _outcome(stream: _Stream, code: int) -> str | None:
    """``None`` when the stage worked, else the reason it didn't."""
    if code == -2:
        return "stopped: took too long (10 minutes)"
    if stream.capped:
        return f"stopped: more than {TURN_CAP} turns"
    if code == -1:
        return "cancelled"
    res = stream.result or {}
    text = str(res.get("result") or "").strip()
    last = text.splitlines()[-1].strip() if text else ""
    if last.startswith("FAILED:"):
        return last[len("FAILED:") :].strip() or "the agent reported a failure"
    if res.get("is_error") or code != 0:
        return text[:300] or f"Claude Code exited with code {code}"
    return None


async def _finish(svc: Any, job_id: str, stream: _Stream) -> dict[str, Any]:
    """The job with this stage's session id, cost and time added (stage/status untouched)."""
    job = await svc.load(job_id)
    res = stream.result or {}
    if stream.session_id:
        job["session_id"] = stream.session_id
    if res.get("total_cost_usd") is not None:
        job["cost_usd"] = round(float(job.get("cost_usd") or 0) + float(res["total_cost_usd"]), 4)
    if res.get("duration_ms") is not None:
        job["duration_ms"] = int(job.get("duration_ms") or 0) + int(res["duration_ms"])
    return job


async def run_review(svc: Any, job_id: str) -> None:
    job = await svc.load(job_id)
    st = job["state"]
    names = [r["name"] for r in st["resources"]]
    prompt = (
        "Use the build-node-wire-connector skill in Review mode.\n"
        f"Connector id: {job['connector_id']}\n"
        f"Resources (in ./resources): {', '.join(names)}\n"
        "Notes for the agent are in ./notes.md.\n"
        "Write ./review.json exactly as the skill's Review contract describes (at most 4 questions). "
        "End your reply with the line DONE, or FAILED: <reason>."
    )
    stream, code = await _run_stage(svc, job_id, "review", prompt, resume=False)
    work = Path((await svc.load(job_id))["state"]["workdir"])
    reason = _outcome(stream, code)
    review = None
    if reason is None:
        try:
            review = json.loads((work / "review.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            reason = "the agent didn't write a valid review.json"
    await asyncio.to_thread(_copy_back, svc, job_id, work, ["review.json"])
    job = await _finish(svc, job_id, stream)
    st = job["state"]
    if reason:
        await svc._finish_step(job, ok=False, error=reason)
    else:
        assert review is not None
        review["questions"] = (review.get("questions") or [])[:4]
        st["review"] = review
        found = {r.get("name"): r for r in review.get("resources") or []}
        for r in st["resources"]:
            f = found.get(r["name"]) or {}
            r["status"] = "done"
            r["findings"] = list(f.get("findings") or [])[:6]
        await svc._finish_step(job, ok=True)


async def run_build(svc: Any, job_id: str) -> None:
    job = await svc.load(job_id)
    st = job["state"]
    answers = st.get("answers") or {}
    lines = [f"- {k}: {v}" for k, v in answers.items()] or ["- (no answers)"]
    prompt = (
        "Continue with the build-node-wire-connector skill in Build mode.\n"
        "Answers to your review questions:\n"
        + "\n".join(lines)
        + "\n"
        + (
            "Let the agent decide the rest: yes — decide any unanswered question yourself and record the "
            "decision in build-summary.md.\n"
            if st.get("let_agent_decide")
            else ""
        )
        + "Write ./draft-openapi.yaml and ./build-summary.md, then run ./check-spec and iterate until "
        "./report.json shows the gate passed. End with DONE, or FAILED: <reason>."
    )
    await _build_like(svc, job_id, prompt, stage="build")


async def apply_actions(svc: Any, job_id: str) -> None:
    job = await svc.load(job_id)
    read = job["state"].get("pending_actions")
    pending = read or {}
    leave, restore = pending.get("leave_out") or [], pending.get("restore") or []
    if not leave and not restore:
        await svc._finish_step(job, ok=True)
        return
    acts = {a["name"]: a for a in job["state"].get("actions") or []}

    def describe(n: str) -> str:
        return f"{n} ({(acts.get(n) or {}).get('method') or '?'} {(acts.get(n) or {}).get('path') or '?'})"

    prompt = "Continue in Build mode.\n"
    if leave:
        prompt += (
            "Leave these actions out: remove their operations from ./draft-openapi.yaml and list them "
            "under 'Left out' in ./build-summary.md with the reason 'left out by the user':\n"
            + "\n".join(f"- {describe(n)}" for n in leave)
            + "\n"
        )
    if restore:
        prompt += (
            "Restore these actions you removed earlier (add their operations back):\n"
            + "\n".join(f"- {n}" for n in restore)
            + "\n"
        )
    prompt += "Then run ./check-spec again. End with DONE, or FAILED: <reason>."
    job["state"]["pending_actions"] = None
    left = {x["name"]: x for x in job["state"].get("left_out") or []}
    for n in leave:
        left[n] = {"name": n, "why": "left out by you"}
    for n in restore:
        left.pop(n, None)
    job["state"]["left_out"] = list(left.values())
    # The step is already running (BuildService._launch). Clears only the request it read: one
    # sent since stays pending for the next step.
    await svc.save(job, consumed={"pending_actions": read})
    await _build_like(svc, job_id, prompt, stage=job["stage"])


async def run_fix(svc: Any, job_id: str, failed: list[dict[str, Any]]) -> None:
    prompt = (
        "Continue in Build mode. These credential-free checks failed on the generated connector:\n"
        + "\n".join(f"- {c['label']}: {c.get('detail') or ''}" for c in failed)
        + "\nFix ./draft-openapi.yaml so they pass, run ./check-spec again, and note the fix in "
        "./build-summary.md. End with DONE, or FAILED: <reason>."
    )
    await _build_like(svc, job_id, prompt, stage="test", retest=True)


async def run_spec_fix(
    svc: Any, job_id: str, text: str, evidence: str
) -> tuple[list[str], str | None]:
    """Let the agent repair ``text``, a spec the generator rejected. ``(changes, None)`` when it
    says FIXED (the copy is saved as ``spec-fixed.yaml``), else ``([], reason)``.

    Simplified: only the agent's own answer is read here; the caller re-checks the copy itself.
    """
    job = await svc.load(job_id)
    work = await asyncio.to_thread(prepare_workdir, svc, job)
    (work / "draft-openapi.yaml").write_text(text, encoding="utf-8")
    job["state"]["workdir"] = str(work)
    await svc.save(job)
    prompt = (
        "./draft-openapi.yaml is an OpenAPI spec that the node-wire connector generator rejected. "
        "Its last output was:\n"
        + evidence
        + "\n\nDo not use any skill. Repair the spec only if the cause is a defect in the spec "
        "itself:\n"
        "- Tier 1: one obvious fix (a missing response description, a stray path parameter, an "
        "unknown keyword).\n"
        "- Tier 2: a reasonable guess from the surrounding spec; say it is a guess. For example, "
        'when the first server URL is relative (such as "/") and the spec\'s own servers list '
        "has an absolute URL, remove the relative entry so the spec's own absolute server is "
        "used, and say if that host looks like a placeholder (.local, localhost, example).\n"
        "- Tier 3, change nothing: a host or base URL that is not already in the spec (never "
        "invent one), authentication, credentials, removing or adding operations, anything the "
        "output above does not point to.\n"
        "Every change needs evidence: find the exact spot in the spec first (Grep/Read), never "
        "edit from memory, and name the output line or OpenAPI rule it breaks. No evidence means "
        "Tier 3. Never delete an operation. Edit ./draft-openapi.yaml, run ./check-spec, and repeat "
        "until ./report.json shows the gate passed. End with either\n"
        "FIXED:\n- <JSON pointer>: <the change> (Tier 1|2) — <evidence>   (one line per change)\n"
        "or CANNOT_FIX: <reason>."
    )
    stream, code = await _run_stage(svc, job_id, "fix", prompt, resume=True)
    reason = _outcome(stream, code)
    await svc.save(await _finish(svc, job_id, stream))
    lines = [x.strip() for x in str((stream.result or {}).get("result") or "").splitlines()]
    start = next((i for i, x in enumerate(lines) if x.startswith(("FIXED:", "CANNOT_FIX:"))), None)
    if reason is None and start is None:
        reason = "the agent gave neither FIXED nor CANNOT_FIX"
    elif reason is None and lines[start or 0].startswith("CANNOT_FIX:"):
        reason = lines[start or 0][len("CANNOT_FIX:") :].strip() or "the agent could not fix it"
    changes = [x[1:].strip() for x in lines[(start or 0) + 1 :] if x.startswith("-")]
    if reason is None and not changes:
        reason = "the agent listed no changes"
    if reason is not None:
        return [], reason
    shutil.copy2(work / "draft-openapi.yaml", svc.folder(job_id) / "spec-fixed.yaml")
    return changes, None


async def _build_like(
    svc: Any, job_id: str, prompt: str, *, stage: str, retest: bool = False
) -> None:
    stream, code = await _run_stage(svc, job_id, stage, prompt, resume=True)
    job = await svc.load(job_id)
    work = Path(job["state"]["workdir"])
    reason = _outcome(stream, code)
    if reason is None and not (work / "draft-openapi.yaml").is_file():
        reason = "the agent didn't write draft-openapi.yaml"
    await asyncio.to_thread(
        _copy_back, svc, job_id, work, ["draft-openapi.yaml", "build-summary.md", "review.json"]
    )
    job = await _finish(svc, job_id, stream)
    if reason:
        await svc._finish_step(job, ok=False, error=reason)
        return
    await svc.save(job)
    # The server's own check-only run: the report and action list the screen shows.

    scratch = svc.folder(job_id) / "scratch"
    report = svc.folder(job_id) / "report.json"
    argv = check_only_argv(
        str(svc.folder(job_id) / "draft-openapi.yaml"),
        job["connector_id"],
        str(scratch),
        str(report),
    )
    svc._note(job_id, "$ nw-connector-builder from-openapi --check-only (scratch)")
    gen_code = await svc.run_cmd(
        job_id,
        argv,
        cwd=svc.folder(job_id),
        log_file=svc.folder(job_id) / "log.txt",
        on_line=svc._log(job_id),
        timeout=600,
    )
    job = await svc.load(job_id)
    st = job["state"]
    st["gate"] = read_gate(report)
    st["repairs"] = read_repairs(report)
    st["scratch"] = str(scratch)
    st["scratch_report"] = str(report)
    if gen_code != 0 or not (st["gate"] or {}).get("ok"):
        await svc._finish_step(
            job,
            ok=False,
            error="The check-only generator run failed: "
            + str((st["gate"] or {}).get("message") or gen_code),
        )
        return
    st["actions"] = await svc._actions(job_id, job["connector_id"], str(scratch))
    # "Left out" only holds actions the agent really removed from the spec.
    present = {a["name"] for a in st["actions"]}
    kept = [x["name"] for x in st.get("left_out") or [] if x["name"] in present]
    st["left_out"] = [x for x in st.get("left_out") or [] if x["name"] not in present]
    if kept:
        svc._note(job_id, f"Still in the spec (the agent didn't remove them): {', '.join(kept)}")
    summary = svc.folder(job_id) / "build-summary.md"
    st["summary"] = summary.read_text(encoding="utf-8")[:20000] if summary.is_file() else ""
    st["checklist_done"] = True
    if retest:
        await svc.save(job)  # still running: the re-test settles the step
        await svc._run_checks(job_id)
        return
    # Leave-out requests queued meanwhile run next (BuildService._apply_pending).
    await svc._finish_step(job, ok=True)
