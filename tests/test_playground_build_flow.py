# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground lifecycles: the build-flow table, the build slot and Cancel, chat turn claims, and
the startup sweep."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from playground.api import build_flow  # noqa: E402
from playground.api import builds as builds_mod  # noqa: E402
from playground.api import jobs as jobs_mod  # noqa: E402
from playground.api.builds import BuildService  # noqa: E402
from playground.api.chat import ChatService  # noqa: E402
from playground.api.data import Database, dumps, now  # noqa: E402
from playground.api.errors import PlaygroundError  # noqa: E402
from playground.api.sse import Hub  # noqa: E402


def job(kind: str = "cli", stage: str = "generate", status: str = "idle") -> dict[str, Any]:
    return {"id": "build_x", "kind": kind, "stage": stage, "status": status, "state": {}}


# ---- the table --------------------------------------------------------------------------


def test_cli_happy_path_moves_through_every_stage() -> None:
    j = job()
    for event, running_stage, ok_stage, ok_status in [
        ("generate", "generate", "expose", "succeeded"),
        ("expose", "expose", "test", "succeeded"),
        ("test", "test", "publish", "succeeded"),
        ("publish", "publish", "done", "published"),
    ]:
        build_flow.start(j, event)
        assert (j["stage"], j["status"]) == (running_stage, "running")
        build_flow.finish(j, "ok")
        assert (j["stage"], j["status"]) == (ok_stage, ok_status)


def test_failed_and_cancelled_steps_keep_their_stage() -> None:
    j = job(stage="expose", status="succeeded")
    build_flow.start(j, "test")
    build_flow.finish(j, "failed", "boom")
    assert (j["stage"], j["status"], j["state"]["error"]) == ("test", "failed", "boom")
    build_flow.start(j, "test")
    build_flow.finish(j, "cancelled")
    assert (j["stage"], j["status"], j["state"]["error"]) == ("test", "cancelled", "Cancelled.")


def test_running_blocks_every_step_with_busy() -> None:
    j = job(stage="expose", status="running")
    with pytest.raises(PlaygroundError) as err:
        build_flow.check(j, "skip_expose")
    assert err.value.code == "PLAYGROUND_BUSY"


def test_a_published_build_can_run_again_but_not_publish_untested() -> None:
    j = job(stage="done", status="published")
    assert build_flow.refusal(j, "publish") is not None  # only a passing Test reaches Publish
    assert set(build_flow.allowed(j, slot_free=True)) == {
        "set_spec",
        "generate",
        "expose",
        "skip_expose",
        "test",
        "discard",
    }
    build_flow.start(j, "generate")
    build_flow.finish(j, "ok")
    assert (j["stage"], j["status"]) == ("expose", "succeeded")
    ai = job("ai", stage="done", status="published")
    assert build_flow.refusal(ai, "review") is None and build_flow.refusal(ai, "answers") is None


def test_discarded_is_the_only_terminal_status() -> None:
    j = job(stage="test", status="failed")
    build_flow.discard(j)
    assert build_flow.allowed(j, slot_free=True) == []
    with pytest.raises(PlaygroundError):
        build_flow.discard(j)


def test_steps_refused_outside_their_stages() -> None:
    assert build_flow.refusal(job(stage="generate", status="succeeded"), "skip_expose")
    assert build_flow.refusal(job(stage="test", status="failed"), "publish")
    assert build_flow.refusal(job("ai", stage="resources"), "fix")
    assert build_flow.refusal(job("ai", stage="review", status="succeeded"), "answers") is None


def test_a_finished_step_is_not_settled_twice() -> None:
    j = job(stage="expose", status="cancelled")
    build_flow.finish(j, "ok")
    assert j["status"] == "cancelled"


# ---- the build service ------------------------------------------------------------------


@pytest.fixture()
def svc(tmp_path: Path) -> BuildService:
    db = Database(tmp_path)
    db.open()
    pg = SimpleNamespace(db=db, hub=Hub(), chat=None)
    yield BuildService(pg)
    db.close()


async def _job(svc: BuildService, stage: str, status: str) -> dict[str, Any]:
    view = await svc.create("cli", "demo")
    await svc.pg.db.execute(
        "UPDATE build_jobs SET stage=?, status=? WHERE id=?", (stage, status, view["id"])
    )
    return await svc.load(view["id"])


async def test_cancel_between_commands_settles_cancelled_and_runs_nothing_more(
    svc: BuildService,
) -> None:
    started: list[str] = []
    gap = asyncio.Event()

    async def fake_run(job_id: str, argv: list[str], **_: Any) -> int:
        started.append(argv[0])
        return 0

    svc.runner.run = fake_run  # type: ignore[method-assign]
    j = await _job(svc, "expose", "succeeded")

    async def work() -> None:
        await svc.run_cmd(j["id"], ["first"])
        await gap.wait()  # between commands: no subprocess to kill
        code = await svc.run_cmd(j["id"], ["second"])
        await svc._finish_step(j["id"], ok=code == 0, error=f"exited with {code}")

    await svc._launch(j, "test", work)
    await asyncio.sleep(0.01)
    cancel = asyncio.create_task(svc.cancel(j["id"]))
    await asyncio.sleep(0.01)
    gap.set()
    view = await cancel
    assert started == ["first"]
    assert (view["status"], view["error"]) == ("cancelled", "Cancelled.")
    assert svc._owner is None and not svc._cancelling


async def test_one_build_step_at_a_time_across_jobs(svc: BuildService) -> None:
    hold = asyncio.Event()

    async def work() -> None:
        await hold.wait()
        await svc._finish_step(a["id"], ok=True)

    a = await _job(svc, "expose", "succeeded")
    b = await _job(svc, "expose", "succeeded")
    await svc._launch(a, "test", work)
    with pytest.raises(PlaygroundError) as err:
        await svc._launch(b, "test", work)
    assert err.value.code == "PLAYGROUND_BUSY"
    with pytest.raises(PlaygroundError):
        await svc.skip_expose(a["id"])  # nothing changes a job under its running step
    hold.set()
    await svc._tasks[a["id"]]
    assert (await svc.load(a["id"]))["status"] == "succeeded"


async def test_the_last_view_a_step_sends_offers_publish(svc: BuildService) -> None:
    """The settled view is sent while the step still holds the slot; the page only learns that
    Publish is allowed from a view sent after the slot is released."""
    j = await _job(svc, "test", "succeeded")
    queue = svc.pg.hub.subscribe(f"build:{j['id']}")

    async def work() -> None:
        await svc._finish_step(j["id"], ok=True)

    await svc._launch(j, "test", work)
    await svc._tasks[j["id"]]
    views = []
    while not queue.empty():
        _event, data = queue.get_nowait()
        if isinstance(data, dict) and "can" in data:
            views.append(data)
    assert views[-1]["stage"] == "publish" and "publish" in views[-1]["can"]
    assert views[-1]["busy"] is False


async def test_a_step_that_returns_unsettled_fails_instead_of_running_forever(
    svc: BuildService,
) -> None:
    j = await _job(svc, "expose", "succeeded")

    async def work() -> None:
        return None

    await svc._launch(j, "test", work)
    await svc._tasks[j["id"]]
    after = await svc.load(j["id"])
    assert after["status"] == "failed" and svc._owner is None


async def test_skip_expose_from_test_drops_the_profile_and_the_checks(svc: BuildService) -> None:
    j = await _job(svc, "publish", "succeeded")
    j["state"].update({"expose": {"profile": "ro"}, "checks_passed": True})
    await svc.save(j)
    view = await svc.skip_expose(j["id"])
    assert (view["stage"], view["status"], view["expose"], view["checks_passed"]) == (
        "test",
        "idle",
        None,
        None,
    )


async def test_publish_twice_is_refused(svc: BuildService) -> None:
    j = await _job(svc, "done", "published")
    with pytest.raises(PlaygroundError):
        await svc.publish(j["id"], {})


async def test_discard_stops_a_stuck_step_and_reverts(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(builds_mod, "STOP_GRACE", 0.05)
    j = await _job(svc, "expose", "succeeded")

    async def stuck() -> None:
        await asyncio.sleep(3600)  # not a subprocess: Cancel alone can't reach it

    await svc._launch(j, "test", stuck)
    view = await svc.discard(j["id"])
    assert view["status"] == "discarded"
    assert svc._owner is None and j["id"] not in svc._tasks


def test_revert_settles_edits_a_killed_command_never_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs_mod, "REPO", tmp_path)
    (tmp_path / "config").mkdir()
    wired = tmp_path / "config" / "connectors.yaml"
    wired.write_text("before\n")
    log = jobs_mod.EditLog()
    jobs_mod.snapshot_before(
        log, tmp_path / "backup", ["config/connectors.yaml"], ["packages/new"], replace=False
    )
    # The command writes, then the server stops: snapshot_after never runs.
    wired.write_text("half-written\n")
    (tmp_path / "packages" / "new").mkdir(parents=True)
    (tmp_path / "packages" / "new" / "x.py").write_text("x")
    saved = jobs_mod.EditLog.from_dict(json.loads(json.dumps(log.as_dict())))  # via the DB
    result = jobs_mod.revert(saved)
    assert wired.read_text() == "before\n"
    assert not (tmp_path / "packages" / "new").exists()
    assert set(result["reverted"]) == {"config/connectors.yaml", "packages/new/"}


def test_revert_after_a_second_run_reverts_that_run_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs_mod, "REPO", tmp_path)
    wired = tmp_path / "sample.env"
    wired.write_text("before\n")
    log = jobs_mod.EditLog()
    jobs_mod.snapshot_before(log, tmp_path / "backup", ["sample.env"], [], replace=False)
    wired.write_text("run 1\n")
    jobs_mod.snapshot_after(log)
    jobs_mod.snapshot_before(log, tmp_path / "backup", ["sample.env"], [], replace=False)
    wired.write_text("run 2, killed\n")  # Run again, interrupted
    jobs_mod.revert(log)
    assert wired.read_text() == "before\n"


def test_hot_load_replaces_an_earlier_version(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("node_wire_zz", "node_wire_zz.logic", "node_wire_zz.schema", "node_wire_zzz"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    dropped: list[tuple[str, str, list[str]]] = []
    factory = SimpleNamespace(
        _instances={("acme", "zz", "default"): 1, ("acme", "other", "default"): 2},
        invalidate_configs=lambda t, c, n: dropped.append((t, c, n)),
        register_connector=lambda cid: dropped.append(("loaded", cid, [])),
    )
    builds_mod.hot_load(factory, "zz")
    assert not {"node_wire_zz", "node_wire_zz.logic", "node_wire_zz.schema"} & set(sys.modules)
    assert "node_wire_zzz" in sys.modules  # a different connector that shares the prefix
    assert dropped == [("acme", "zz", ["default"]), ("loaded", "zz", [])]


def test_startup_sweep_gives_interrupted_builds_an_error(tmp_path: Path) -> None:
    db = Database(tmp_path)
    db.open()
    stamp = now()
    db.write_sync(
        lambda c: c.execute(
            "INSERT INTO build_jobs (id, kind, connector_id, stage, status, folder, state,"
            " created_at, updated_at) VALUES ('b1','ai','x','build','running','f',?,?,?)",
            (dumps({"error": None}), stamp, stamp),
        )
    )
    db.mark_interrupted()
    row = db.read_sync(lambda c: c.execute("SELECT status, state FROM build_jobs").fetchone())
    assert row[0] == "failed"
    assert json.loads(row[1])["error"].startswith("Interrupted")
    db.close()


# ---- chat ---------------------------------------------------------------------------------


@pytest.fixture()
def chat(tmp_path: Path) -> ChatService:
    db = Database(tmp_path)
    db.open()
    yield ChatService(SimpleNamespace(db=db, hub=Hub()))
    db.close()


async def test_two_quick_sends_start_one_turn(chat: ChatService) -> None:
    async def slow_send(chat_id: str, *_: Any) -> dict[str, Any]:
        await asyncio.sleep(0.01)  # the real one awaits the DB before the turn exists
        return {"message_id": "m"}

    chat._send = slow_send  # type: ignore[method-assign]
    results = await asyncio.gather(
        chat.send("c1", "acme", "hi", []),
        chat.send("c1", "acme", "hi", []),
        return_exceptions=True,
    )
    assert sum(isinstance(r, PlaygroundError) for r in results) == 1
    assert not chat.busy("c1")


async def test_stop_during_a_tool_call_settles_the_call(chat: ChatService) -> None:
    stamp = now()

    def seed(c: Any) -> None:
        c.execute(
            "INSERT INTO chats (id, title, created_at, updated_at) VALUES ('c1','t',?,?)",
            (stamp, stamp),
        )
        c.execute(
            "INSERT INTO chat_messages (id, chat_id, ord, role, status, created_at)"
            " VALUES ('m1','c1',1,'assistant','working',?)",
            (stamp,),
        )

    chat.pg.db.write_sync(seed)
    chat._split = lambda name: (None, None)  # type: ignore[method-assign]

    async def hang(*_: Any) -> Any:
        await asyncio.sleep(10)

    chat.call_tool = hang  # type: ignore[method-assign]
    task = asyncio.create_task(chat._run_call("c1", "m1", "acme", "tool", {"api_key": "real"}, 1))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    row = await chat.pg.db.one("SELECT id, status, error, input FROM chat_tool_calls")
    assert row is not None and row["status"] == "failed"
    assert json.loads(row["error"])["code"] == "CANCELLED"
    # The stored input is masked; a retry uses the real one kept in memory.
    assert json.loads(row["input"])["api_key"] != "real"
    assert chat._raw_args[row["id"]] == {"api_key": "real"}


# ---- a spec host the egress allowlist refuses ---------------------------------------------


def test_add_allowed_host_edits_the_file_and_this_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    monkeypatch.setenv("NW_REST_ALLOWED_HOSTS", "stale.example")
    # The file's list is the base (a host added by hand since start-up is kept); CRLF is kept.
    env.write_bytes(b"A=1\r\nNW_REST_ALLOWED_HOSTS=a.example\r\nB=2\r\n")
    builds_mod.add_allowed_host("api.apis.guru", env)
    assert env.read_bytes() == b"A=1\r\nNW_REST_ALLOWED_HOSTS=a.example,api.apis.guru\r\nB=2\r\n"
    assert os.environ["NW_REST_ALLOWED_HOSTS"] == "a.example,api.apis.guru"
    builds_mod.add_allowed_host("api.apis.guru", env)  # already listed: no change
    assert env.read_bytes().count(b"api.apis.guru") == 1
    env.write_text("A=1", encoding="utf-8")  # no line yet: seeded from the process value
    builds_mod.add_allowed_host("b.example", env)
    assert (
        env.read_text(encoding="utf-8")
        == "A=1\nNW_REST_ALLOWED_HOSTS=a.example,api.apis.guru,b.example\n"
    )


async def test_a_blocked_spec_host_is_offered_then_added_and_the_build_re_runs(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(builds_mod, "REPO", tmp_path)
    monkeypatch.setenv("NW_REST_ALLOWED_HOSTS", "a.example")
    (tmp_path / ".env").write_text("NW_REST_ALLOWED_HOSTS=a.example\n", encoding="utf-8")
    exit_code = {"value": 1}

    async def fake_run(job_id: str, argv: list[str], **kw: Any) -> int:
        if "gen-all" in argv:
            kw["log_file"].parent.mkdir(parents=True, exist_ok=True)
            with kw["log_file"].open("a", encoding="utf-8") as f:
                f.write("error: url host is not on the egress allowlist\n")
            return exit_code["value"]
        return 0

    svc.runner.run = fake_run  # type: ignore[method-assign]
    j = await _job(svc, "generate", "idle")
    with pytest.raises(PlaygroundError):  # nothing blocked yet
        await svc.allow_host(j["id"])
    j["state"]["spec"] = {"url": "https://api.apis.guru/v2/specs/x/swagger.json", "path": "u"}
    await svc.save(j)
    await svc.generate(j["id"], {"connector_id": "demo", "options": {}})
    await svc._tasks[j["id"]]
    assert (await svc.load(j["id"]))["state"]["blocked_host"] == "api.apis.guru"

    exit_code["value"] = 0
    await svc.allow_host(j["id"])
    await svc._tasks[j["id"]]
    after = await svc.load(j["id"])
    assert after["state"]["blocked_host"] is None
    assert (tmp_path / ".env").read_text(encoding="utf-8") == (
        "NW_REST_ALLOWED_HOSTS=a.example,api.apis.guru\n"
    )


# ---- AI repair of a spec the generator rejected --------------------------------------------

_SPEC = '{"openapi":"3.0.0","paths":{"/a":{"get":{}},"/b":{"post":{}}}}'


async def _failed_upload_job(svc: BuildService, tmp_path: Path) -> dict[str, Any]:
    spec = tmp_path / "spec.json"
    spec.write_text(_SPEC, encoding="utf-8")
    j = await _job(svc, "generate", "failed")
    j["state"].update({"spec": {"source": "upload", "path": str(spec)}, "error": "exited 1"})
    await svc.save(j)
    return j


def _fake_agent(
    monkeypatch: pytest.MonkeyPatch, svc: BuildService, *, answer: str, gate_ok: bool = True
) -> list[list[str]]:
    """The agent answers ``answer``; the server's check-only run passes iff ``gate_ok``."""
    runs: list[list[str]] = []

    async def fake_agent(
        s: Any, job_id: str, text: str, evidence: str
    ) -> tuple[list[str], str | None]:
        if answer != "fixed":
            return [], answer
        fixed = text.replace('"post":{}', '"post":{},"put":{}')
        (s.folder(job_id) / "spec-fixed.yaml").write_text(fixed, encoding="utf-8")
        return ["/paths/~1b: added a response (Tier 1) — error line"], None

    async def fake_run(job_id: str, argv: list[str], **_: Any) -> int:
        runs.append(argv)
        if "--report-path" in argv:
            report = Path(argv[argv.index("--report-path") + 1])
            report.write_text(json.dumps({"gate": {"ok": gate_ok, "message": "boom"}}), "utf-8")
        return 0

    monkeypatch.setattr(builds_mod.claude_harness, "available", lambda: True)
    monkeypatch.setattr(builds_mod.claude_harness, "run_spec_fix", fake_agent)
    svc.runner.run = fake_run  # type: ignore[method-assign]
    return runs


async def test_ai_fix_offers_the_repaired_copy_and_yes_runs_the_build_on_it(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = _fake_agent(monkeypatch, svc, answer="fixed")
    j = await _failed_upload_job(svc, tmp_path)
    await svc.ai_fix(j["id"])
    await svc._tasks[j["id"]]
    after = await svc.load(j["id"])
    assert (after["status"], after["state"]["spec_fix"]["status"]) == ("idle", "fixed")
    assert after["state"]["spec_fix"]["error"] == "exited 1"  # the original error is kept
    await svc.apply_spec_fix(j["id"])
    await svc._tasks[j["id"]]
    gen_all = next(a for a in runs if "gen-all" in a)
    assert gen_all[gen_all.index("--path") + 1].endswith("spec-fixed.yaml")
    assert (await svc.load(j["id"]))["state"]["spec_fix"] is None


@pytest.mark.parametrize(
    ("answer", "gate_ok", "expected"),
    [
        ("Tier 3: the server URL is relative", True, "Tier 3"),
        ("fixed", False, "still fails the check"),
    ],
)
async def test_ai_fix_that_cannot_be_trusted_is_reported_not_offered(
    svc: BuildService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    gate_ok: bool,
    expected: str,
) -> None:
    _fake_agent(monkeypatch, svc, answer=answer, gate_ok=gate_ok)
    j = await _failed_upload_job(svc, tmp_path)
    await svc.ai_fix(j["id"])
    await svc._tasks[j["id"]]
    fix = (await svc.load(j["id"]))["state"]["spec_fix"]
    assert fix["status"] == "cannot" and expected in fix["reason"]
    assert not (svc.folder(j["id"]) / "spec-fixed.yaml").exists()
    with pytest.raises(PlaygroundError):
        await svc.apply_spec_fix(j["id"])


def test_a_repair_that_drops_operations_is_counted() -> None:
    assert builds_mod._operations(_SPEC) == 2
    assert builds_mod._operations('{"openapi":"3.0.0","paths":{"/a":{"get":{}}}}') == 1
    assert builds_mod._operations("not: [valid") == 0
