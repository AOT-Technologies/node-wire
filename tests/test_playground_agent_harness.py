# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Build with AI on a provider model: the work-folder tools refuse every path outside the folder
and every write outside the three outputs, the transcript carries Review into Build, and a stage
runs, reports DONE/FAILED, caps, times out and cancels like the Claude Code stage."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from agents.llm_base import LLMMessage, LLMResponse, ToolCall  # noqa: E402
from playground import mode  # noqa: E402
from playground.api import agent_harness as ah  # noqa: E402
from playground.api import claude_harness, routes_models  # noqa: E402
from playground.api.builds import BuildService  # noqa: E402
from playground.api.data import Database, dumps, now  # noqa: E402
from playground.api.sse import Hub  # noqa: E402

MODEL = "local/team/some-model"


# ---- the tools ----------------------------------------------------------------------------


@pytest.fixture()
def work(tmp_path: Path) -> Path:
    w = tmp_path / "work"
    (w / "resources").mkdir(parents=True)
    (w / "resources" / "api.json").write_text(
        '{\n  "base": "https://api.example.com",\n  "auth": "Bearer"\n}\n'
    )
    (w / "resources" / "doc.pdf").write_bytes(b"%PDF-1.4 ...")
    (w / ".agent").mkdir()
    (w / ".agent" / "messages.json").write_text('[{"secret": "Bearer in transcript"}]')
    (tmp_path / "outside.txt").write_text("server secret")
    return w


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "../outside.txt",
        "resources/../../outside.txt",
        "~/.ssh/id_rsa",
        "C:\\x",
        "a\x00b",
        "",
    ],
)
def test_paths_outside_the_folder_are_refused(work: Path, path: str) -> None:
    with pytest.raises(ah.ToolError):
        ah.read_file(work, {"path": path})


def test_symlinks_out_of_the_folder_are_refused(work: Path) -> None:
    (work / "resources" / "link.txt").symlink_to(work.parent / "outside.txt")
    with pytest.raises(ah.ToolError, match="outside the work folder"):
        ah.read_file(work, {"path": "resources/link.txt"})
    out = ah.grep(work, {"text": "secret"})
    assert "server secret" not in out


def test_read_pages_and_pdf(work: Path) -> None:
    out = ah.read_file(work, {"path": "resources/api.json", "offset": 2, "limit": 1})
    assert out.splitlines() == [
        "resources/api.json: lines 2-2 of 4",
        '  "base": "https://api.example.com",',
    ]
    with pytest.raises(ah.ToolError, match="PDFs can't be read"):
        ah.read_file(work, {"path": "resources/doc.pdf"})


def test_list_and_grep_skip_internal_folders(work: Path) -> None:
    listing = ah.list_files(work, {})
    assert "resources/api.json" in listing and ".agent" not in listing
    hits = ah.grep(work, {"text": "BEARER"})
    assert "resources/api.json:3:" in hits and "transcript" not in hits


@pytest.mark.parametrize(
    "name",
    ["resources/api.json", "check-spec", "notes.md", ".agent/messages.json", "x/review.json"],
)
def test_only_the_outputs_can_be_written(work: Path, name: str) -> None:
    with pytest.raises(ah.ToolError, match="can be written"):
        ah.write_file(work, {"path": name, "content": "x"})


def test_write_and_edit_outputs(work: Path) -> None:
    ah.write_file(work, {"path": "draft-openapi.yaml", "content": "a: 1\nb: 1\n"})
    with pytest.raises(ah.ToolError, match="occurs 2 times"):
        ah.edit_file(work, {"path": "draft-openapi.yaml", "old_string": "1", "new_string": "2"})
    ah.edit_file(work, {"path": "draft-openapi.yaml", "old_string": "a: 1", "new_string": "a: 3"})
    ah.edit_file(
        work,
        {"path": "./draft-openapi.yaml", "old_string": "1", "new_string": "9", "replace_all": True},
    )
    assert (work / "draft-openapi.yaml").read_text() == "a: 3\nb: 9\n"
    with pytest.raises(ah.ToolError, match="limited"):
        ah.write_file(work, {"path": "review.json", "content": "x" * (ah.WRITE_BYTES + 1)})


def test_transcript_round_trip_and_compaction(work: Path) -> None:
    msgs = [
        LLMMessage(role="system", content="s"),
        LLMMessage(
            role="assistant",
            content=None,
            tool_calls=[ToolCall(id="1", name="read_file", arguments={"path": "a"})],
        ),
        LLMMessage(
            role="tool",
            content="x" * (ah.TRANSCRIPT_CHARS + 10),
            tool_call_id="1",
            name="read_file",
        ),
    ] + [LLMMessage(role="user", content=f"m{i}") for i in range(ah.KEEP_RECENT)]
    ah.save_transcript(work, msgs)
    back = ah.load_transcript(work)
    assert back is not None and back[1].tool_calls[0].arguments == {"path": "a"}
    ah.compact(back)
    assert back[2].content.startswith("[earlier tool output elided")
    assert back[-1].content == f"m{ah.KEEP_RECENT - 1}"


def test_system_prompt_inlines_the_skill_and_references() -> None:
    text = ah.system_prompt(claude_harness.SKILL_DIR)
    assert "Build a node-wire connector" in text and "references/generator.md" in text
    assert "write only `review.json`" in text


# ---- routing ------------------------------------------------------------------------------


@pytest.fixture()
def svc(tmp_path: Path) -> Iterator[BuildService]:
    db = Database(tmp_path / "data")
    db.open()
    pg = SimpleNamespace(db=db, hub=Hub(), chat=None)
    yield BuildService(pg)
    db.close()


def _provider_row(svc: BuildService, pid: str, kind: str) -> None:
    stamp = now()
    svc.pg.db.write_sync(
        lambda c: c.execute(
            "INSERT INTO local_models (id, name, kind, endpoint, models, catalog, status, checked_at,"
            " api_key_enc, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, pid, kind, "https://x", dumps(["m"]), dumps(["m"]), "ok", stamp, None, stamp),
        )
    )


async def test_routing(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> None:
    _provider_row(svc, "ant", "anthropic")
    _provider_row(svc, "oai", "openai")
    monkeypatch.setattr(claude_harness, "available", lambda: True)
    assert await claude_harness.runs_on_claude_code(svc.pg, "claude/sonnet")
    assert await claude_harness.runs_on_claude_code(svc.pg, "local/ant/m")
    assert not await claude_harness.runs_on_claude_code(svc.pg, "local/oai/m")
    monkeypatch.setattr(claude_harness, "available", lambda: False)
    assert not await claude_harness.runs_on_claude_code(svc.pg, "local/ant/m")
    assert claude_harness.default_model() == ""


async def test_deployed_has_no_claude_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mode.MODE_ENV, "deployed")
    assert claude_harness.default_model() == ""


# ---- a stage on a fake provider -----------------------------------------------------------


class Scripted:
    """Answers from a list; a ``threading.Event`` entry blocks until set (a slow model)."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.seen: list[list[LLMMessage]] = []

    def chat_with_tools(
        self, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        assert {t["name"] for t in tools} == {
            "list_files",
            "read_file",
            "grep",
            "write_file",
            "edit_file",
            "check_spec",
        }
        self.seen.append(list(messages))
        step = self.script.pop(0) if self.script else LLMResponse(content="DONE")
        if isinstance(step, threading.Event):
            step.wait(10)
            return LLMResponse(content="DONE")
        if isinstance(step, Exception):
            raise step
        return step


def calls(*pairs: tuple[str, dict[str, Any]]) -> LLMResponse:
    return LLMResponse(
        content="working",
        tool_calls=[ToolCall(id=f"c{i}", name=n, arguments=a) for i, (n, a) in enumerate(pairs)],
        stop_reason="tool_calls",
    )


async def _job(svc: BuildService, monkeypatch: pytest.MonkeyPatch, provider: Scripted) -> str:
    async def resolve(pg: Any, model_id: str) -> Any:
        assert model_id == MODEL
        return provider

    monkeypatch.setattr(routes_models, "resolve_provider", resolve)
    monkeypatch.setattr(claude_harness, "available", lambda: False)
    view = await svc.create("ai", "demo_agent")
    job_id = view["id"]
    await svc._patch_state(job_id, {"model": MODEL})  # a patched key: save() keeps the stored one
    job = await svc.load(job_id)
    job["state"]["resources"] = [
        {"name": "api.json", "size": 2, "kind": "json", "status": "waiting", "findings": []}
    ]
    await svc.save(job)
    (svc.folder(job_id) / "resources").mkdir(parents=True)
    (svc.folder(job_id) / "resources" / "api.json").write_text('{"auth": "Bearer"}')
    return job_id


async def _review(svc: BuildService, job_id: str) -> dict[str, Any]:
    job = await svc.load(job_id)
    try:
        await svc._launch(job, "review", lambda: claude_harness.run_review(svc, job_id))
        await svc._tasks[job_id]
    finally:
        pass
    return await svc.load(job_id)


REVIEW = {
    "summary": "s",
    "resources": [{"name": "api.json", "findings": ["Bearer auth"]}],
    "coverage": [],
    "questions": [],
}


async def test_review_stage_runs_on_a_provider(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = Scripted(
        [
            calls(
                ("read_file", {"path": "resources/api.json"}),
                ("read_file", {"path": "/etc/passwd"}),
            ),
            calls(("write_file", {"path": "review.json", "content": json.dumps(REVIEW)})),
            LLMResponse(content="Reviewed.\nDONE"),
        ]
    )
    job_id = await _job(svc, monkeypatch, provider)
    try:
        job = await _review(svc, job_id)
        assert job["status"] == "succeeded", job["state"].get("error")
        assert job["state"]["review"]["summary"] == "s"
        assert job["state"]["resources"][0]["findings"] == ["Bearer auth"]
        assert "read" in job["state"]["checklist"]
        tool_results = [m.content for m in provider.seen[1] if m.role == "tool"]
        assert tool_results[0].startswith("resources/api.json") and tool_results[1].startswith(
            "Error:"
        )
        assert provider.seen[0][0].role == "system" and "Review mode" in provider.seen[0][1].content
        work = Path(job["state"]["workdir"])
        assert (work / ah.TRANSCRIPT).is_file()

        # Build continues the same conversation.
        provider.script = [
            calls(("write_file", {"path": "draft-openapi.yaml", "content": "openapi: 3.0.3\n"})),
            LLMResponse(content="FAILED: no endpoints in the resources"),
        ]
        job = await svc.load(job_id)
        await svc._launch(job, "answers", lambda: claude_harness.run_build(svc, job_id))
        await svc._tasks[job_id]
        job = await svc.load(job_id)
        assert (
            job["status"] == "failed" and job["state"]["error"] == "no endpoints in the resources"
        )
        resumed = provider.seen[-2]
        assert any("Review mode" in (m.content or "") for m in resumed), (
            "Build sees the Review turn"
        )
    finally:
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_provider_error_fails_the_stage(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _job(svc, monkeypatch, Scripted([RuntimeError("rate limited")]))
    try:
        job = await _review(svc, job_id)
        assert job["status"] == "failed" and "model call failed" in job["state"]["error"]
    finally:
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_turn_cap(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ah, "TURN_CAP", 3)
    job_id = await _job(svc, monkeypatch, Scripted([calls(("list_files", {}))] * 5))
    try:
        job = await _review(svc, job_id)
        assert job["status"] == "failed" and "more than" in job["state"]["error"]
    finally:
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_stage_timeout(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ah, "STAGE_TIMEOUT", 0.3)
    gate = threading.Event()
    job_id = await _job(svc, monkeypatch, Scripted([gate]))
    try:
        job = await _review(svc, job_id)
        assert job["status"] == "failed" and "took too long" in job["state"]["error"]
    finally:
        gate.set()
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_cancel_does_not_wait_for_the_model(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    job_id = await _job(svc, monkeypatch, Scripted([gate]))
    try:
        job = await svc.load(job_id)
        await svc._launch(job, "review", lambda: claude_harness.run_review(svc, job_id))
        await asyncio.sleep(0.2)
        await asyncio.wait_for(svc.cancel(job_id), timeout=5)
        await asyncio.wait_for(
            asyncio.shield(svc._tasks.get(job_id) or asyncio.sleep(0)), timeout=5
        )
        job = await svc.load(job_id)
        assert job["status"] == "cancelled", job["status"]
    finally:
        gate.set()
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_check_spec_tool_reports_the_gate(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def fake_run(job_id: str, argv: list[str], *, cwd: Path, on_line: Any, **_: Any) -> int:
        seen["argv"] = argv
        on_line("generating…")
        (cwd / "report.json").write_text(
            json.dumps({"gate": {"ok": False, "message": "pytest failed"}, "operations": [1, 2]})
        )
        return 1

    svc.runner.run = fake_run  # type: ignore[method-assign]
    provider = Scripted(
        [
            calls(
                ("write_file", {"path": "review.json", "content": json.dumps(REVIEW)}),
                ("check_spec", {}),
            ),
            LLMResponse(content="DONE"),
        ]
    )
    job_id = await _job(svc, monkeypatch, provider)
    try:
        job = await _review(svc, job_id)
        assert job["status"] == "succeeded", job["state"].get("error")
        assert Path(seen["argv"][0]).name == "check-spec"
        result = [m.content for m in provider.seen[1] if m.role == "tool"][-1]
        assert '"ok": false' in result and "pytest failed" in result and "generating" in result
        assert '"operations": 2' in result
    finally:
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)


async def test_review_needs_a_model(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> None:
    from playground.api.errors import PlaygroundError

    monkeypatch.setattr(claude_harness, "available", lambda: False)
    view = await svc.create("ai", "no_model")
    assert view["state"]["model"] == "" if "state" in view else True
    job = await svc.load(view["id"])
    job["state"]["resources"] = [
        {"name": "a.json", "size": 1, "kind": "json", "status": "waiting", "findings": []}
    ]
    await svc.save(job)
    with pytest.raises(PlaygroundError, match="Pick a model"):
        await svc.review(view["id"])
