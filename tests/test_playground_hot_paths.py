# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground hot paths: build-step file work and secret reads stay off the event loop, the build
log tail, the chat snapshot, the circuit graph lookups, and concurrent build-state writes."""

from __future__ import annotations

import asyncio
import json
import random
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from playground.api import builds as builds_mod  # noqa: E402
from playground.api import claude_harness  # noqa: E402
from playground.api import data as data_mod  # noqa: E402
from playground.api import jobs as jobs_mod  # noqa: E402
from playground.api.builds import BuildService  # noqa: E402
from playground.api.chat import ChatService  # noqa: E402
from playground.api.data import Database, dumps  # noqa: E402
from playground.api.sse import Hub  # noqa: E402
from playground.engine.model import TRIGGER, Graph  # noqa: E402

H = {"X-Tenant-ID": "acme"}


@pytest.fixture()
def svc(tmp_path: Path) -> Any:
    db = Database(tmp_path / "data")
    db.open()
    pg = SimpleNamespace(db=db, hub=Hub(), chat=None)
    yield BuildService(pg)
    db.close()


@pytest.fixture()
def chat(tmp_path: Path) -> Any:
    db = Database(tmp_path / "data")
    db.open()
    yield ChatService(SimpleNamespace(db=db, hub=Hub()))
    db.close()


class LoopWatch:
    """Counts event-loop ticks while blocking work runs; a blocked loop gets almost none."""

    def __init__(self) -> None:
        self.ticks = 0
        self._task: asyncio.Task[None] | None = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(0.01)
            self.ticks += 1

    def __enter__(self) -> "LoopWatch":
        self._task = asyncio.get_running_loop().create_task(self._run())
        return self

    def __exit__(self, *_: Any) -> None:
        assert self._task is not None
        self._task.cancel()


def slow(fn: Callable[..., Any], seconds: float = 0.25) -> Callable[..., Any]:
    def wrapped(*args: Any, **kw: Any) -> Any:
        time.sleep(seconds)  # stands in for a large copytree / rmtree / hash
        return fn(*args, **kw)

    return wrapped


# ---- build steps: file work -------------------------------------------------------------


async def _generate_with_fake_gen_all(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> str:
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    monkeypatch.setattr(jobs_mod, "REPO", repo)
    monkeypatch.setattr(builds_mod, "REPO", repo)
    monkeypatch.setattr(jobs_mod, "WIRED_FILES", ("config/connectors.yaml",))
    monkeypatch.setattr(builds_mod, "WIRED_FILES", ("config/connectors.yaml",))
    (repo / "config" / "connectors.yaml").write_text("orig\n")

    async def fake_run(job_id: str, argv: list[str], **_: Any) -> int:
        (repo / "config" / "connectors.yaml").write_text("wired\n")
        (repo / "src" / "node_wire_demo").mkdir(parents=True)
        (repo / "src" / "node_wire_demo" / "connector.py").write_text("x = 1\n")
        return 0

    async def no_actions(*_: Any) -> list[dict[str, Any]]:
        return []

    svc.runner.run = fake_run  # type: ignore[method-assign]
    svc._actions = no_actions  # type: ignore[method-assign]
    view = await svc.create("cli", "demo")
    job = await svc.load(view["id"])
    opts = {"wiring": True, "mcp": False, "wheels": False, "replace": False}
    await svc._launch(job, "generate", lambda: svc._run_generate(view["id"], ["gen"], opts))
    await svc._tasks[view["id"]]
    return view["id"]


async def test_generate_records_its_edits_and_discard_reverts_them(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _generate_with_fake_gen_all(svc, tmp_path, monkeypatch)
    repo = jobs_mod.REPO
    job = await svc.load(job_id)
    assert job["status"] == "succeeded"
    assert "config/connectors.yaml" in job["touched"]
    assert any(t.startswith("src/node_wire_demo") for t in job["touched"])
    view = await svc.discard(job_id)
    assert view["status"] == "discarded"
    assert (repo / "config" / "connectors.yaml").read_text() == "orig\n"
    assert not (repo / "src" / "node_wire_demo").exists()


async def test_generate_and_discard_file_work_leaves_the_loop_free(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(builds_mod, "snapshot_before", slow(jobs_mod.snapshot_before))
    monkeypatch.setattr(builds_mod, "snapshot_after", slow(jobs_mod.snapshot_after))
    monkeypatch.setattr(builds_mod, "revert", slow(jobs_mod.revert))
    with LoopWatch() as watch:
        job_id = await _generate_with_fake_gen_all(svc, tmp_path, monkeypatch)
        await svc.discard(job_id)
    # Three 0.25 s blocking calls: a free loop ticks ~75 times, a blocked one only a handful.
    assert watch.ticks >= 40, watch.ticks


async def _ai_review(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> str:
    # The runner is faked below, so the binary is never executed; CI has no `claude` on PATH.
    monkeypatch.setattr(claude_harness, "claude_bin", lambda: "/usr/bin/claude")
    monkeypatch.setattr(claude_harness, "available", lambda: True)

    async def model(pg: Any, model_id: str) -> tuple[str, dict[str, str]]:
        return "sonnet", {}

    async def fake_run(job_id: str, argv: list[str], *, cwd: Path, **_: Any) -> int:
        (cwd / "review.json").write_text(json.dumps({"questions": [], "resources": []}))
        return 0

    monkeypatch.setattr(claude_harness, "agent_model", model)
    svc.runner.run = fake_run  # type: ignore[method-assign]
    view = await svc.create("ai", "demo_ai")
    job_id = view["id"]
    # Not the machine's default (Claude Code may be absent); a patched key, so not via save().
    await svc._patch_state(job_id, {"model": "claude/sonnet"})
    job = await svc.load(job_id)
    job["state"]["resources"] = [
        {"name": "a.json", "size": 2, "kind": "json", "status": "waiting", "findings": []}
    ]
    await svc.save(job)
    (svc.folder(job_id) / "resources").mkdir(parents=True)
    (svc.folder(job_id) / "resources" / "a.json").write_text("{}")
    job = await svc.load(job_id)
    try:
        await svc._launch(job, "review", lambda: claude_harness.run_review(svc, job_id))
        await svc._tasks[job_id]
    finally:
        shutil.rmtree(claude_harness.ai_workdir(job_id), ignore_errors=True)
    return job_id


async def test_ai_review_prepares_the_workdir_and_copies_the_review_back(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    real = claude_harness.prepare_workdir

    def spy(s: Any, job: dict[str, Any]) -> Path:
        work = real(s, job)
        seen["skill"] = (work / ".claude" / "skills" / "build-node-wire-connector").is_dir()
        seen["resource"] = (work / "resources" / "a.json").is_file()
        return work

    monkeypatch.setattr(claude_harness, "prepare_workdir", spy)
    job_id = await _ai_review(svc, monkeypatch)
    job = await svc.load(job_id)
    assert job["status"] == "succeeded", job["state"].get("error")
    assert seen == {"skill": True, "resource": True}
    assert (svc.folder(job_id) / "review.json").is_file()
    assert job["state"]["review"] == {"questions": [], "resources": []}


async def test_ai_stage_file_work_leaves_the_loop_free(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(claude_harness, "prepare_workdir", slow(claude_harness.prepare_workdir))
    monkeypatch.setattr(claude_harness, "_copy_back", slow(claude_harness._copy_back))
    with LoopWatch() as watch:
        await _ai_review(svc, monkeypatch)
    assert watch.ticks >= 25, watch.ticks


# ---- Test connection: secret reads ------------------------------------------------------


class _Secrets:
    def __init__(self, values: dict[str, str], *, blocking_io: bool) -> None:
        self.values = values
        self.blocking_io = blocking_io
        self.threads: list[threading.Thread] = []

    def get_secret(self, key: str) -> str:
        self.threads.append(threading.current_thread())
        if key not in self.values:
            raise KeyError(key)
        return self.values[key]


def _test_pg(secrets: _Secrets) -> tuple[Any, Any]:
    record = SimpleNamespace(name="default", raw={"config": {}})
    instance = SimpleNamespace(_secret_provider=secrets)

    async def get(cid: str, **_: Any) -> Any:
        return instance

    factory = SimpleNamespace(store=SimpleNamespace(resolve=lambda *a: record), get=get)
    fields = {
        "settings": [],
        "secrets": [{"key": "DEMO_TOKEN", "label": "Demo token", "required": True}],
    }
    pg = SimpleNamespace(
        factory=lambda: factory, catalog=SimpleNamespace(config_fields=lambda cid: fields)
    )
    cls = SimpleNamespace(sdk_action_metas=lambda: {})
    return pg, cls


async def test_test_connection_reports_a_missing_secret() -> None:
    from playground.api.routes_connectors import _test

    pg, cls = _test_pg(_Secrets({}, blocking_io=False))
    result = await _test(pg, cls, "acme", "demo_nothing", "default")
    assert (result["passed"], result["stage"], result["error_code"]) == (
        False,
        "complete",
        "CONFIG_INVALID",
    )
    assert "add the secret DEMO_TOKEN" in result["message"]


async def test_test_connection_passes_with_the_secret_and_no_probe() -> None:
    from playground.api.routes_connectors import _test

    secrets = _Secrets({"DEMO_TOKEN": "t"}, blocking_io=False)
    pg, cls = _test_pg(secrets)
    result = await _test(pg, cls, "acme", "demo_nothing", "default")
    assert result["passed"] and result["message"] == "configuration valid · no live call"
    assert secrets.threads == [threading.current_thread()]  # in-memory providers stay inline


async def test_test_connection_reads_network_secrets_off_the_loop() -> None:
    from playground.api.routes_connectors import _test

    secrets = _Secrets({"DEMO_TOKEN": "t"}, blocking_io=True)
    pg, cls = _test_pg(secrets)
    result = await _test(pg, cls, "acme", "demo_nothing", "default")
    assert result["passed"]
    assert secrets.threads and threading.current_thread() not in secrets.threads


# ---- build view: the log tail -----------------------------------------------------------


def _reference_tail(path: Path, lines: int) -> list[str]:
    """The tail as view() computed it before: read everything, keep the last ``lines``."""
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "one line, no newline",
        "a\nb\nc\n",
        "\n".join(f"line {i}" for i in range(1000)) + "\n",
        "\n".join("x" * 300 + f" {i}" for i in range(2000)),  # 400 lines > 64 KB
        "\r\n".join(f"crlf {i} é ✓" for i in range(900)) + "\r\n",
        ("ü" * 70_000) + "\n" + "\n".join(f"t {i}" for i in range(10)),  # one huge line
        "\n" * 1000,
    ],
    # Short ids: by default pytest would use the content itself, and on Windows the test id goes
    # into PYTEST_CURRENT_TEST, which can't exceed 32,767 characters.
    ids=[
        "empty",
        "one-line",
        "three-lines",
        "1000-lines",
        "over-64kb",
        "crlf",
        "huge-line",
        "blank-lines",
    ],
)
async def test_view_log_tail_matches_reading_the_whole_file(
    svc: BuildService, content: str
) -> None:
    view = await svc.create("cli", "demo")
    log = svc.folder(view["id"]) / "log.txt"
    log.write_text(content, encoding="utf-8", newline="")
    got = svc.view(await svc.load(view["id"]))["log"]
    assert got == _reference_tail(log, builds_mod.LOG_TAIL)


async def test_view_without_a_log_has_an_empty_tail(svc: BuildService) -> None:
    view = await svc.create("cli", "demo")
    assert view["log"] == []


def test_log_tail_handles_random_content(tmp_path: Path) -> None:
    rng = random.Random(7)
    alphabet = "ab\n\r é€\t"
    for n in range(60):
        path = tmp_path / f"log{n}.txt"
        size = rng.choice([0, 1, 50, 5_000, 70_000, 200_000])
        path.write_text("".join(rng.choice(alphabet) for _ in range(size)), newline="")
        for keep in (1, 3, 400):
            assert builds_mod.log_tail(path, keep) == _reference_tail(path, keep), (n, keep)


# ---- chat snapshot ----------------------------------------------------------------------


def _seed_chat(chat: ChatService) -> None:
    stamp = "2026-12-02T00:00:00.000+00:00"
    attachment = {
        "name": "notes.txt",
        "size": 9,
        "content": "the notes",
        "safety": [{"kind": "k", "severity": "high", "label": "L", "excerpt": "e"}],
    }

    def seed(c: Any) -> None:
        # Whichever layout the database has: file content inline (before migration 006) or in
        # chat_attachments (after). The views and the model's history must not differ.
        side = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_attachments'"
        ).fetchone()
        inline = [{k: v for k, v in attachment.items() if not (side and k == "content")}]
        c.execute(
            "INSERT INTO chats (id, title, model, connector_switches, created_at, updated_at)"
            " VALUES ('c1','T','local/p/m','{\"slack\":false}',?,?)",
            (stamp, stamp),
        )
        c.execute(
            "INSERT INTO chat_messages (id, chat_id, ord, role, tenant, text, attachments, tokens,"
            " status, created_at) VALUES ('m1','c1',1,'user','acme','hi',?,NULL,'done',?)",
            (dumps(inline), stamp),
        )
        if side:
            c.execute(
                "INSERT INTO chat_attachments (message_id, ord, content) VALUES ('m1', 0, ?)",
                (attachment["content"],),
            )
        c.execute(
            "INSERT INTO chat_messages (id, chat_id, ord, role, tenant, text, tokens, status,"
            " created_at) VALUES ('m2','c1',2,'assistant','acme','done.',42,'done',?)",
            (stamp,),
        )
        c.execute(
            "INSERT INTO chat_messages (id, chat_id, ord, role, tenant, text, status, created_at)"
            " VALUES ('m3','c1',3,'system','beta','Switched to beta.','done',?)",
            (stamp,),
        )
        for ord_, status, output, error, safety in [
            (2, "failed", None, {"code": "X"}, None),
            (1, "ok", {"rows": [1, 2]}, None, []),
        ]:
            c.execute(
                "INSERT INTO chat_tool_calls (id, message_id, ord, tool, connector_id, action,"
                " tenant, config, input, output, error, status, duration_ms, created_at, safety)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"t{ord_}",
                    "m2",
                    ord_,
                    "slack_list",
                    "slack",
                    "list",
                    "acme",
                    "default",
                    dumps({"q": 1}),
                    dumps(output) if output is not None else None,
                    dumps(error) if error is not None else None,
                    status,
                    5,
                    stamp,
                    dumps(safety) if safety is not None else None,
                ),
            )

    chat.pg.db.write_sync(seed)


async def test_chat_view_snapshot_is_unchanged(chat: ChatService) -> None:
    _seed_chat(chat)
    view = await chat.chat_view("c1")
    stamp = "2026-12-02T00:00:00.000+00:00"
    call = {
        "message_id": "m2",
        "tool": "slack_list",
        "connector_id": "slack",
        "action": "list",
        "tenant": "acme",
        "config": "default",
        "input": {"q": 1},
        "duration_ms": 5,
        "created_at": stamp,
    }
    assert view == {
        "id": "c1",
        "title": "T",
        "model": "local/p/m",
        "connector_switches": {"slack": False},
        "connector_configs": {},
        "created_at": stamp,
        "updated_at": stamp,
        "working": False,
        "transport": chat.transport(),
        "messages": [
            {
                "id": "m1",
                "role": "user",
                "tenant": "acme",
                "text": "hi",
                "attachments": [
                    {
                        "name": "notes.txt",
                        "size": 9,
                        "safety": [{"kind": "k", "severity": "high", "label": "L", "excerpt": "e"}],
                    }
                ],
                "tokens": None,
                "status": "done",
                "created_at": stamp,
                "tool_calls": [],
            },
            {
                "id": "m2",
                "role": "assistant",
                "tenant": "acme",
                "text": "done.",
                "attachments": [],
                "tokens": 42,
                "status": "done",
                "created_at": stamp,
                "tool_calls": [
                    {
                        "id": "t1",
                        **call,
                        "output": {"rows": [1, 2]},
                        "error": None,
                        "safety": [],
                        "status": "ok",
                    },
                    {
                        "id": "t2",
                        **call,
                        "output": None,
                        "error": {"code": "X"},
                        "safety": [],
                        "status": "failed",
                    },
                ],
            },
            {
                "id": "m3",
                "role": "system",
                "tenant": "beta",
                "text": "Switched to beta.",
                "attachments": [],
                "tokens": None,
                "status": "done",
                "created_at": stamp,
                "tool_calls": [],
            },
        ],
    }


async def test_chat_history_gives_the_model_the_attachment_content(chat: ChatService) -> None:
    _seed_chat(chat)
    history = await chat._history("c1", "none")
    assert [m.role for m in history] == ["user", "assistant", "user"]
    assert "Attached file notes.txt" in history[0].content and "the notes" in history[0].content


def test_chat_tools_lists_connectors_with_the_chats_switches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    import bindings.rest_api.app as rest_app

    monkeypatch.setenv("NW_MULTITENANCY_ENABLED", "true")
    with TestClient(rest_app.app) as client:
        client.post(
            "/v1/connectors/slack/configs",
            json={
                "name": "default",
                "default": True,
                "config": {},
                "secrets": {
                    "SLACK_BOT_TOKEN": "xoxb-test-000000000000-000000000000-abcdefabcdefabcdefabcdef"
                },
            },
            headers=H,
        )
        made = client.post(
            "/playground/api/chats", json={"connector_switches": {"slack": False}}
        ).json()
        tools = client.get(f"/playground/api/chats/{made['id']}/tools", headers=H).json()
        slack = next(i for i in tools["items"] if i["id"] == "slack")
        assert (slack["set_up"], slack["enabled"], slack["default_config"]) == (
            True,
            False,
            "default",
        )
        client.patch(f"/playground/api/chats/{made['id']}", json={"connector_switches": {}})
        tools = client.get(f"/playground/api/chats/{made['id']}/tools", headers=H).json()
        assert next(i for i in tools["items"] if i["id"] == "slack")["enabled"] is True
        missing = client.get("/playground/api/chats/chat_nope/tools", headers=H)
        assert missing.status_code == 404


# ---- circuit graph ----------------------------------------------------------------------


def _ref_incoming(g: Graph, sid: str) -> list[dict[str, str]]:
    return [e for e in g.edges if e["to"] == sid]


def _ref_outgoing(g: Graph, sid: str) -> list[dict[str, str]]:
    return [e for e in g.edges if e["from"] == sid]


def _ref_walk(g: Graph, sid: str, near: str, far: str) -> set[str]:
    out: set[str] = set()
    stack = [sid]
    while stack:
        cur = stack.pop()
        for e in g.edges:
            if e[near] == cur and e[far] not in out:
                out.add(e[far])
                stack.append(e[far])
    return out


def _random_definition(rng: random.Random, n: int) -> dict[str, Any]:
    ids = [f"s{i}" for i in range(n)]
    edges = []
    for i, sid in enumerate(ids):
        sources = [TRIGGER, *ids[:i]]
        for src in rng.sample(sources, k=min(len(sources), rng.randint(0, 3))):
            edges.append({"from": src, "to": sid, "port": rng.choice(["ok", "error", "true"])})
    if edges:
        edges.append(dict(edges[0]))  # a duplicate edge
    layout = {sid: {"x": rng.randint(0, 500), "y": rng.randint(0, 500)} for sid in ids}
    return {
        "steps": [{"id": sid, "kind": "transform"} for sid in ids],
        "edges": edges,
        "layout": layout,
    }


def test_graph_lookups_match_scanning_every_edge() -> None:
    rng = random.Random(11)
    for n in [0, 1, 2, 5, 12, 40]:
        for _ in range(5):
            g = Graph.from_definition(_random_definition(rng, n))
            for sid in [TRIGGER, *g.steps]:
                assert g.incoming(sid) == _ref_incoming(g, sid)
                assert g.outgoing(sid) == _ref_outgoing(g, sid)
                assert g.ancestors(sid) == _ref_walk(g, sid, "to", "from")
                assert g.descendants(sid) == _ref_walk(g, sid, "from", "to")
            assert sorted(g.order()) == sorted([TRIGGER, *g.steps])


def test_graph_order_and_validation_are_stable_for_the_templates() -> None:
    from playground.api.routes_circuits import load_templates
    from playground.engine.model import validate

    expected = {
        "active_patient_summary": None,
        "cerner_visit_note": None,
        "epic_visit_note": None,
        "external_patient_viewer": None,
        "incident_to_webhook": None,
    }
    for tpl in load_templates():
        d = tpl["definition"]
        g = Graph.from_definition(d)
        expected[tpl["id"]] = (g.order(), [i.as_dict() for i in validate(d)])
    # Pinned from the edge-scanning implementation the lookups replaced.
    snap = Path(__file__).parent / "fixtures" / "playground_template_graphs.json"
    assert json.loads(json.dumps(expected)) == json.loads(snap.read_text())


# ---- build state: concurrent writes -----------------------------------------------------


async def _ai_job(svc: BuildService, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(claude_harness, "available", lambda: True)
    view = await svc.create("ai", "demo_ai")
    await svc.pg.db.execute(
        "UPDATE build_jobs SET stage='build', status='running' WHERE id=?", (view["id"],)
    )
    return view["id"]


def _patch_after_first_load(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any]
) -> None:
    """A request's patch lands right after the step's (first) load: the race window."""
    real = svc.load
    done = False

    async def load(job_id: str) -> dict[str, Any]:
        nonlocal done
        job = await real(job_id)
        if not done:
            done = True
            await svc._patch_state(job_id, fields)
        return job

    monkeypatch.setattr(svc, "load", load)


async def test_a_patch_between_a_steps_load_and_save_survives(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _ai_job(svc, monkeypatch)
    pending = {"leave_out": ["delete_pet"], "restore": []}
    _patch_after_first_load(
        svc, monkeypatch, {"notes": "use v2", "model": "claude/opus", "pending_actions": pending}
    )
    job = await svc.load(job_id)
    job["state"]["workdir"] = "/tmp/w"
    view = await svc.save(job)
    stored = (await svc.load(job_id))["state"]
    assert stored["workdir"] == "/tmp/w"  # the step's own change lands
    assert (stored["notes"], stored["model"], stored["pending_actions"]) == (
        "use v2",
        "claude/opus",
        pending,
    )
    assert view["pending_actions"] == pending  # the view sent out says so too


async def test_progress_marks_keep_a_leave_out_request_sent_meanwhile(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _ai_job(svc, monkeypatch)
    pending = {"leave_out": ["delete_pet"], "restore": []}
    _patch_after_first_load(svc, monkeypatch, {"pending_actions": pending})
    stream = claude_harness._Stream(svc, job_id, "build")
    await stream.mark("draft")
    stored = (await svc.load(job_id))["state"]
    assert stored["checklist"] == ["draft"]
    assert stored["pending_actions"] == pending


async def _apply(svc: BuildService, monkeypatch: pytest.MonkeyPatch, job_id: str) -> None:
    async def build_like(s: Any, jid: str, prompt: str, *, stage: str, **_: Any) -> None:
        await s._finish_step(jid, ok=True)

    monkeypatch.setattr(claude_harness, "_build_like", build_like)
    await claude_harness.apply_actions(svc, job_id)


async def test_apply_actions_consumes_the_pending_request(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _ai_job(svc, monkeypatch)
    await svc._patch_state(job_id, {"pending_actions": {"leave_out": ["a"], "restore": []}})
    await _apply(svc, monkeypatch, job_id)
    stored = (await svc.load(job_id))["state"]
    assert stored["pending_actions"] is None
    assert stored["left_out"] == [{"name": "a", "why": "left out by you"}]


async def test_apply_actions_keeps_a_request_that_arrived_after_it_read_pending(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _ai_job(svc, monkeypatch)
    await svc._patch_state(job_id, {"pending_actions": {"leave_out": ["a"], "restore": []}})
    newer = {"leave_out": ["a", "b"], "restore": []}
    _patch_after_first_load(svc, monkeypatch, {"pending_actions": newer})
    await _apply(svc, monkeypatch, job_id)
    assert (await svc.load(job_id))["state"]["pending_actions"] == newer


# ---- chat attachments: content in its own table -----------------------------------------


def _old_layout_db(root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Database:
    """A database at schema 5 (attachment content inline), as an older checkout left it."""
    old = tmp_path / "migrations_v5"
    old.mkdir()
    for path in sorted(data_mod.MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= 5:
            shutil.copy(path, old / path.name)
    monkeypatch.setattr(data_mod, "MIGRATIONS_DIR", old)
    db = Database(root)
    db.open()
    monkeypatch.undo()
    return db


async def test_migration_moves_attachment_content_and_keeps_views_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat: ChatService
) -> None:
    root = tmp_path / "old"
    db = _old_layout_db(root, monkeypatch, tmp_path)
    assert db.schema_version() == 5
    old = ChatService(SimpleNamespace(db=db, hub=Hub()))
    _seed_chat(old)
    db.close()
    # The same chat written by this code from the start: what the view and the model must see
    # after migrating. (Not a view of the old database: this code reads columns added since.)
    _seed_chat(chat)
    view_before = await chat.chat_view("c1")
    history_native = [(m.role, m.content) for m in await chat._history("c1", "none")]
    assert "the notes" in history_native[0][1]

    db = Database(root)
    db.open()
    try:
        assert db.schema_version() == data_mod.code_schema_version() >= 6
        new = ChatService(SimpleNamespace(db=db, hub=Hub()))
        assert await new.chat_view("c1") == view_before
        history = [(m.role, m.content) for m in await new._history("c1", "none")]
        assert history == history_native
        raw = await db.one("SELECT attachments FROM chat_messages WHERE id='m1'")
        assert raw is not None and "the notes" not in raw["attachments"]
        assert json.loads(raw["attachments"])[0]["name"] == "notes.txt"
        moved = await db.all("SELECT message_id, ord, content FROM chat_attachments")
        assert moved == [{"message_id": "m1", "ord": 0, "content": "the notes"}]
    finally:
        db.close()


async def test_sent_attachments_keep_their_content_out_of_chat_messages(
    chat: ChatService,
) -> None:
    stamp = "2026-12-02T00:00:00.000+00:00"
    chat.pg.db.write_sync(
        lambda c: c.execute(
            "INSERT INTO chats (id, title, model, created_at, updated_at)"
            " VALUES ('c1','New chat','local/p/m',?,?)",
            (stamp, stamp),
        )
    )
    chat._start = lambda *a, **k: None  # type: ignore[method-assign]  # no model turn
    files = [{"name": "a.txt", "content": "alpha body"}, {"name": "b.md", "content": "beta body"}]
    sent = await chat.send("c1", "acme", "read these", files)
    raw = await chat.pg.db.one(
        "SELECT attachments FROM chat_messages WHERE id=?", (sent["user_message_id"],)
    )
    assert raw is not None and "body" not in raw["attachments"]
    view = await chat.chat_view("c1")
    user = next(m for m in view["messages"] if m["role"] == "user")
    assert [(a["name"], a["size"]) for a in user["attachments"]] == [("a.txt", 10), ("b.md", 9)]
    history = await chat._history("c1", "none")
    assert "alpha body" in history[0].content and "beta body" in history[0].content
    assert history[0].content.index("a.txt") < history[0].content.index("b.md")
    await chat.pg.db.execute("DELETE FROM chats WHERE id='c1'")
    assert await chat.pg.db.all("SELECT * FROM chat_attachments") == []
