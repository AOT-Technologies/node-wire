# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The playground's circuit engine: ordering, joins, skips, on-error, attempts, retry, cancel."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from node_wire_runtime import ConnectorResponse  # noqa: E402
from node_wire_runtime.config_store import ConfigNotFoundError  # noqa: E402
from node_wire_runtime.models import ErrorCategory  # noqa: E402
from playground.engine import Engine, EngineBusy, Graph, validate  # noqa: E402
from playground.engine.model import DefinitionError, lookup, render_template  # noqa: E402

R = lambda p: {"$ref": p}  # noqa: E731


class FakeConnector:
    def __init__(self, behaviour: dict[str, Any]) -> None:
        self.behaviour = behaviour
        self.calls: list[dict[str, Any]] = []

    async def run(self, payload: dict[str, Any], **_: Any) -> ConnectorResponse:
        self.calls.append(payload)
        b = self.behaviour.get(payload["action"], {"ok": {"echo": payload}})
        if "sleep" in b:
            await asyncio.sleep(b["sleep"])
        if "fail" in b:
            code, cat = b["fail"]
            return ConnectorResponse(
                success=False,
                error_code=code,
                error_category=cat,
                message="boom",
                trace_id="t-1",
                details={"vendor_code": "channel_not_found"},
            )
        return ConnectorResponse(success=True, data=b["ok"], trace_id="t-ok")


class FakeRecord:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeStore:
    def __init__(self, configs: dict[tuple[str, str], list[str]]) -> None:
        self.configs = configs

    def resolve(self, tenant: str, cid: str, name: str | None) -> FakeRecord:
        names = self.configs.get((tenant, cid)) or []
        if not names or (name is not None and name not in names):
            raise ConfigNotFoundError("missing")
        return FakeRecord(name or names[0])


class FakeFactory:
    def __init__(
        self, behaviour: dict[str, Any], configs: dict[tuple[str, str], list[str]] | None = None
    ):
        self.connector = FakeConnector(behaviour)
        self.store = FakeStore(configs if configs is not None else {("acme", "svc"): ["default"]})

    async def get(
        self, cid: str, *, tenant_id: str, config_name: str | None = None
    ) -> FakeConnector:
        self.store.resolve(tenant_id, cid, config_name)
        return self.connector


class MemoryStore:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.steps: dict[str, dict[str, dict[str, Any]]] = {}

    async def next_run_number(self, circuit_id: str) -> int:
        return 1 + sum(1 for r in self.runs.values() if r["circuit_id"] == circuit_id)

    async def create_run(self, run: dict[str, Any], steps: list[dict[str, Any]]) -> None:
        self.runs[run["id"]] = dict(run)
        self.steps[run["id"]] = {s["step_id"]: dict(s) for s in steps}

    async def save_step(self, run_id: str, step: dict[str, Any]) -> None:
        self.steps[run_id][step["step_id"]].update({k: v for k, v in step.items() if v is not None})

    async def finish_run(self, run_id: str, fields: dict[str, Any]) -> None:
        self.runs[run_id].update(fields)

    async def load_run(self, run_id: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if run is None:
            return None
        return {**run, "steps": [{**s, "run_id": run_id} for s in self.steps[run_id].values()]}


def conn(
    sid: str,
    action: str,
    inputs: dict[str, Any] | None = None,
    on_error: str = "stop",
    config: str = "tenant_default",
) -> dict[str, Any]:
    return {
        "id": sid,
        "kind": "connector",
        "connector_id": "svc",
        "action": action,
        "config": config,
        "inputs": inputs or {},
        "on_error": on_error,
    }


def edge(a: str, b: str, port: str = "ok") -> dict[str, str]:
    return {"from": a, "port": port, "to": b}


def circuit(
    steps: list[dict[str, Any]], edges: list[dict[str, str]], inputs: list[str] | None = None
) -> dict[str, Any]:
    return {
        "trigger": {
            "kind": "manual",
            "inputs": [{"key": k, "type": "string", "required": False} for k in inputs or []],
        },
        "steps": steps,
        "edges": edges,
        "layout": {},
    }


async def run(
    engine: Engine, store: MemoryStore, definition: dict[str, Any], **kw: Any
) -> dict[str, Any]:
    started = await engine.start_run("c1", definition, tenant=kw.pop("tenant", "acme"), **kw)
    for _ in range(500):
        if store.runs[started["id"]]["status"] != "running":
            break
        await asyncio.sleep(0.01)
    full = await store.load_run(started["id"])
    assert full is not None
    full["by"] = {s["step_id"]: s for s in full["steps"]}
    return full


def make(
    behaviour: dict[str, Any], **kw: Any
) -> tuple[Engine, MemoryStore, FakeFactory, list[tuple[str, str]]]:
    factory = FakeFactory(behaviour, kw.pop("configs", None))
    store = MemoryStore()
    events: list[tuple[str, str]] = []
    engine = Engine(
        lambda: factory,
        store,
        lambda rid, ev, data: events.append((ev, data.get("step_id", ""))),
        **kw,
    )
    return engine, store, factory, events


def test_order_follows_true_branch_first_and_refuses_cycles() -> None:
    d = circuit(
        [
            conn("a", "x"),
            {"id": "check", "kind": "condition", "match": "all", "rules": []},
            conn("t1", "x"),
            conn("t2", "x"),
            conn("f1", "x"),
        ],
        [
            edge("trigger", "a"),
            edge("a", "check"),
            edge("check", "f1", "false"),
            edge("check", "t1", "true"),
            edge("t1", "t2"),
        ],
    )
    assert Graph.from_definition(d).order() == ["trigger", "a", "check", "t1", "t2", "f1"]
    d["edges"].append(edge("t2", "a"))
    with pytest.raises(DefinitionError):
        Graph.from_definition(d).order()
    assert validate(d)[0].kind == "cycle"


def test_ctx_paths_and_templates() -> None:
    ctx = {"tenant": "acme", "steps": {"a": {"output": {"items": [{"id": 7}]}}}}
    assert lookup(ctx, "ctx.steps.a.output.items[0].id") == 7
    assert lookup(ctx, "ctx.steps.a.output.items.0.id") == 7
    assert render_template("{{ ctx.tenant }}/{{ctx.steps.a.output.items[0].id}}", ctx) == "acme/7"


async def test_inputs_are_refs_without_coercion_and_condition_branches() -> None:
    engine, store, factory, _ = make({"read": {"ok": {"active": True, "n": 3}}})
    d = circuit(
        [
            conn("read", "read", {"pid": R("ctx.trigger.pid")}),
            {
                "id": "check",
                "kind": "condition",
                "match": "all",
                "rules": [
                    {"left": "ctx.steps.read.output.active", "op": "equals", "right": "true"},
                    {"left": "ctx.steps.read.output.n", "op": "greater than", "right": "2"},
                ],
            },
            conn("yes", "post", {"n": R("ctx.steps.read.output.n")}),
            conn("no", "post"),
        ],
        [
            edge("trigger", "read"),
            edge("read", "check"),
            edge("check", "yes", "true"),
            edge("check", "no", "false"),
        ],
        inputs=["pid"],
    )
    r = await run(engine, store, d, inputs={"pid": "p-1"})
    assert r["status"] == "succeeded"
    assert r["by"]["check"]["result"] is True
    assert r["by"]["no"]["status"] == "skipped"
    assert "condition check was true" in r["by"]["no"]["note"]
    assert factory.connector.calls[0] == {"pid": "p-1", "action": "read"}
    assert factory.connector.calls[1] == {"n": 3, "action": "post"}  # the int is passed as-is


async def test_join_runs_once_when_any_branch_was_taken() -> None:
    engine, store, factory, _ = make({})
    d = circuit(
        [
            {
                "id": "check",
                "kind": "condition",
                "match": "all",
                "rules": [{"left": "ctx.tenant", "op": "is not empty"}],
            },
            conn("t", "a"),
            conn("f", "b"),
            {"id": "join", "kind": "transform", "fields": {"done": True}},
        ],
        [
            edge("trigger", "check"),
            edge("check", "t", "true"),
            edge("check", "f", "false"),
            edge("t", "join"),
            edge("f", "join"),
        ],
    )
    r = await run(engine, store, d)
    assert r["by"]["join"]["status"] == "ok"
    assert r["by"]["f"]["status"] == "skipped"
    assert len(factory.connector.calls) == 1


async def test_failed_step_stops_and_infers_attempts() -> None:
    engine, store, _, _ = make(
        {
            "post": {"fail": ("SLACK_MESSAGE_ERROR", ErrorCategory.BUSINESS)},
            "flaky": {"fail": ("HTTP_503", ErrorCategory.RETRYABLE)},
        }
    )
    r = await run(
        engine,
        store,
        circuit(
            [conn("p", "post"), conn("after", "x")], [edge("trigger", "p"), edge("p", "after")]
        ),
    )
    assert r["status"] == "failed" and r["failed_step"] == "p"
    err = r["by"]["p"]["error"]
    assert (err["code"], err["category"], err["attempts"], err["retried"]) == (
        "SLACK_MESSAGE_ERROR",
        "BUSINESS",
        1,
        False,
    )
    assert err["vendor_code"] == "channel_not_found"
    assert "traceback" not in str(err).lower()
    assert r["by"]["after"]["status"] == "not_run"
    engine2, store2, _, _ = make({"flaky": {"fail": ("HTTP_503", ErrorCategory.RETRYABLE)}})
    r2 = await run(engine2, store2, circuit([conn("p", "flaky")], [edge("trigger", "p")]))
    assert r2["by"]["p"]["error"]["attempts"] == 3


async def test_handled_error_succeeds_with_count_and_unconnected_error_output_stops() -> None:
    engine, store, _, _ = make({"post": {"fail": ("X", ErrorCategory.BUSINESS)}})
    d = circuit(
        [
            conn("p", "post", on_error="error_output"),
            {"id": "h", "kind": "transform", "fields": {"code": R("ctx.steps.p.error.code")}},
        ],
        [edge("trigger", "p"), edge("p", "h", "error")],
    )
    r = await run(engine, store, d)
    assert r["status"] == "succeeded" and r["handled_errors"] == 1
    assert r["by"]["h"]["output"] == {"code": "X"}
    engine2, store2, _, _ = make({"post": {"fail": ("X", ErrorCategory.BUSINESS)}})
    d2 = circuit([conn("p", "post", on_error="error_output")], [edge("trigger", "p")])
    assert any(i.kind == "errout" for i in validate(d2))
    assert (await run(engine2, store2, d2))["status"] == "failed"


async def test_missing_config_fails_the_step_with_config_not_found() -> None:
    engine, store, _, _ = make({}, configs={})
    r = await run(
        engine, store, circuit([conn("p", "x", config="sandbox")], [edge("trigger", "p")])
    )
    assert r["by"]["p"]["error"]["code"] == "CONFIG_NOT_FOUND"
    assert "config missing: sandbox" in r["by"]["p"]["error"]["message"]


async def test_step_timeout_is_not_retried() -> None:
    engine, store, _, _ = make({"slow": {"sleep": 1.0, "ok": {}}}, connector_timeout=0.05)
    r = await run(engine, store, circuit([conn("p", "slow")], [edge("trigger", "p")]))
    err = r["by"]["p"]["error"]
    assert err["code"] == "STEP_TIMEOUT" and err["attempts"] == 1 and not err["retried"]


async def test_cancel_marks_the_rest_not_run_and_one_run_per_circuit() -> None:
    engine, store, _, _ = make({"slow": {"sleep": 5, "ok": {}}})
    d = circuit([conn("p", "slow"), conn("q", "x")], [edge("trigger", "p"), edge("p", "q")])
    started = await engine.start_run("c1", d, tenant="acme")
    await asyncio.sleep(0.05)
    with pytest.raises(EngineBusy):
        await engine.start_run("c1", d, tenant="acme")
    assert await engine.cancel(started["id"])
    run_ = await store.load_run(started["id"])
    assert run_ is not None and run_["status"] == "cancelled"
    assert {s["step_id"]: s["status"] for s in run_["steps"]}["q"] == "not_run"


async def test_two_quick_starts_of_one_circuit_start_only_one_run() -> None:
    engine, store, _, _ = make({"slow": {"sleep": 5, "ok": {}}})
    d = circuit([conn("p", "slow")], [edge("trigger", "p")])
    numbering = store.next_run_number

    async def slow_number(circuit_id: str) -> int:
        await asyncio.sleep(0.01)  # a real store awaits the DB here
        return await numbering(circuit_id)

    store.next_run_number = slow_number  # type: ignore[method-assign]
    results = await asyncio.gather(
        engine.start_run("c1", d, tenant="acme"),
        engine.start_run("c1", d, tenant="acme"),
        return_exceptions=True,
    )
    started = [r for r in results if isinstance(r, dict)]
    assert len(started) == 1 and sum(isinstance(r, EngineBusy) for r in results) == 1
    assert len(store.runs) == 1
    await engine.cancel(started[0]["id"])


async def test_an_engine_error_settles_every_step() -> None:
    engine, store, _, _ = make({})

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("engine bug")

    engine._run_step = broken  # type: ignore[method-assign]
    d = circuit([conn("p", "x"), conn("q", "y")], [edge("trigger", "p"), edge("p", "q")])
    r = await run(engine, store, d)
    assert r["status"] == "failed" and r["message"] == "engine error: RuntimeError"
    assert {s["status"] for s in r["steps"] if s["step_id"] != "trigger"} == {"not_run"}


async def test_retry_from_step_reuses_only_unchanged_upstream_ok_steps() -> None:
    engine, store, factory, _ = make({"post": {"fail": ("X", ErrorCategory.BUSINESS)}})
    d = circuit(
        [conn("read", "read"), conn("other", "read2"), conn("post", "post", {"ch": "#a"})],
        [edge("trigger", "read"), edge("read", "other"), edge("other", "post")],
    )
    first = await run(engine, store, d)
    assert first["status"] == "failed"
    # Edit: change `other` and the failing step's input, and make the action succeed.
    factory.connector.behaviour = {}
    d2 = circuit(
        [
            conn("read", "read"),
            conn("other", "read2", {"x": 1}),
            conn("post", "post", {"ch": "#b"}),
        ],
        d["edges"],
    )
    plan = engine.retry_plan(d2, first, "post")
    assert sorted(plan.reuse) == ["read"]
    assert plan.rerun["other"] == "changed since that run" and plan.rerun["post"] == "retried step"
    calls_before = len(factory.connector.calls)
    second = await run(engine, store, d2, retry_of=first, from_step="post")
    assert second["status"] == "succeeded"
    assert second["by"]["read"]["reused_from_run"] == first["id"]
    assert len(factory.connector.calls) - calls_before == 2  # other + post, not read
    d3 = circuit(
        [conn("post", "post", {"v": R("ctx.steps.gone.output")})], [edge("trigger", "post")]
    )
    assert not engine.retry_plan(d3, first, "post").possible


def test_claude_login_runs_never_see_dotenv_anthropic_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A placeholder ANTHROPIC_API_KEY in .env made Claude Code skip the login and fail with 401."""
    from playground.engine import llm

    monkeypatch.setenv("ANTHROPIC_API_KEY", "your-anthropic-api-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://localhost:PORT")
    monkeypatch.setenv("NW_SECRET", "x")
    monkeypatch.setenv("PATH_LIKE_KEEP", "kept")
    env = llm.login_run_env()
    assert not any(k.startswith(("ANTHROPIC_", "NW_")) for k in env)
    assert env["PATH_LIKE_KEEP"] == "kept"
    err = llm._classify('{"result": "Invalid API key · Fix external API key"}', "", 1)
    assert err.code == "LLM_AUTH" and "401" in err.message


# ---- titles name the ctx path ----------------------------------------------------------


def test_normalize_titles_names_steps_by_title_and_rewrites_every_reference() -> None:
    from playground.engine.model import normalize_titles, title_id

    assert title_id("Fetch  users!") == "fetch_users"
    assert title_id("2nd call") == "s_2nd_call"
    d = {
        "trigger": {"kind": "manual", "inputs": []},
        "steps": [
            # Untitled (saved before titles were required): titled from its id, id kept.
            {"id": "http_generic", "kind": "connector", "inputs": {}},
            # Titled, id from the old numbering: renamed to the title's id.
            {
                "id": "http_generic_2",
                "kind": "connector",
                "title": "Fetch users",
                "inputs": {"u": {"$ref": "ctx.steps.http_generic.output"}},
            },
            # Same title as an earlier step: numbered.
            {"id": "x", "kind": "connector", "title": "fetch users", "inputs": {}},
            {
                "id": "note",
                "kind": "transform",
                "title": "Note",
                "fields": {"t": {"$template": "{{ ctx.steps.http_generic_2.output.id }}"}},
            },
            {
                "id": "check",
                "kind": "condition",
                "title": "Check",
                "rules": [{"left": "ctx.steps.x.output.ok", "op": "equals"}],
            },
        ],
        "edges": [
            {"from": "trigger", "port": "ok", "to": "http_generic"},
            {"from": "http_generic", "port": "ok", "to": "http_generic_2"},
            {"from": "http_generic_2", "port": "ok", "to": "x"},
        ],
        "layout": {"http_generic_2": {"x": 1, "y": 2}},
    }
    out = normalize_titles(d)
    assert [(s["id"], s["title"]) for s in out["steps"]] == [
        ("http_generic", "Http generic"),
        ("fetch_users", "Fetch users"),
        ("fetch_users_2", "fetch users 2"),
        ("note", "Note"),
        ("check", "Check"),
    ]
    assert out["steps"][1]["inputs"]["u"] == {"$ref": "ctx.steps.http_generic.output"}
    assert out["steps"][3]["fields"]["t"] == {"$template": "{{ ctx.steps.fetch_users.output.id }}"}
    assert out["steps"][4]["rules"][0]["left"] == "ctx.steps.fetch_users_2.output.ok"
    assert {"from": "fetch_users", "port": "ok", "to": "fetch_users_2"} in out["edges"]
    assert out["layout"] == {"fetch_users": {"x": 1, "y": 2}}
    assert validate(out) == [] or all(not i.blocking for i in validate(out))
    # Conforming definitions are left as they are.
    before = repr(out)
    assert repr(normalize_titles(out)) == before


# ---- JSONata expressions in transform fields --------------------------------------------

X = lambda e: {"$expr": e}  # noqa: E731


def transform(sid: str, fields: dict[str, Any], on_error: str = "stop") -> dict[str, Any]:
    return {"id": sid, "kind": "transform", "title": sid, "fields": fields, "on_error": on_error}


async def test_transform_expressions_branch_filter_and_build_objects() -> None:
    from playground.engine.expressions import ExpressionWorker

    worker = ExpressionWorker()
    engine, store, _, _ = make(
        {"read": {"ok": {"items": [{"email": "a@x", "on": True}, {"email": "b@x", "on": False}]}}},
        expressions=worker,
    )
    d = circuit(
        [
            conn("read", "read"),
            transform(
                "shape",
                {
                    "channel": X('ctx.trigger.sev = "high" ? "#oncall" : "#alerts"'),
                    "emails": X("[ctx.steps.read.output.items[on].email]"),
                    "summary": X(
                        '{"count": $count(ctx.steps.read.output.items), "tenant": ctx.tenant}'
                    ),
                    "fallback": X('$exists(ctx.trigger.missing) ? ctx.trigger.missing : "none"'),
                    "plain": R("ctx.trigger.sev"),
                },
            ),
        ],
        [edge("trigger", "read"), edge("read", "shape")],
        inputs=["sev"],
    )
    try:
        r = await run(engine, store, d, inputs={"sev": "high"})
    finally:
        await worker.close()
    assert r["status"] == "succeeded", r["by"]["shape"]
    assert r["by"]["shape"]["output"] == {
        "channel": "#oncall",
        "emails": ["a@x"],
        "summary": {"count": 2, "tenant": "acme"},
        "fallback": "none",
        "plain": "high",
    }


async def test_a_failing_expression_fails_the_step_or_follows_its_error_output() -> None:
    from playground.engine.expressions import ExpressionWorker

    worker = ExpressionWorker()
    engine, store, factory, _ = make({}, expressions=worker)
    d = circuit(
        [
            transform("bad", {"x": X('$number("not a number") + 1')}, on_error="error_output"),
            conn("handle", "notify", {"why": R("ctx.steps.bad.error.message")}),
        ],
        [edge("trigger", "bad"), edge("bad", "handle", "error")],
    )
    try:
        r = await run(engine, store, d)
    finally:
        await worker.close()
    err = r["by"]["bad"]["error"]
    assert err["code"] == "EXPRESSION_ERROR" and err["message"].startswith("x: ")
    assert r["by"]["handle"]["status"] == "ok"
    assert factory.connector.calls[0]["why"] == err["message"]


async def test_a_runaway_expression_is_stopped_and_the_worker_restarts() -> None:
    from playground.engine.expressions import ExpressionError, ExpressionWorker

    worker = ExpressionWorker(timeout_ms=100)
    try:
        assert await worker.evaluate({"warm": "1"}, {}) == {"warm": 1}  # started: no cold budget
        # A catastrophic regex runs in C, out of reach of JSONata's own time limit.
        with pytest.raises(ExpressionError) as exc:
            await worker.evaluate({"x": '$match("' + "a" * 40 + '!", /(a+)+$/)'}, {})
        assert exc.value.timeout
        # An infinite loop hits JSONata's own limit; the worker is still usable afterwards.
        with pytest.raises(ExpressionError) as loop:
            await worker.evaluate({"y": "($f := function($v){ $f($v) }; $f(1))"}, {})
        assert loop.value.field == "y" and not loop.value.timeout
        assert await worker.evaluate({"z": "ctx.a * 2"}, {"a": 21}) == {"z": 42}
    finally:
        await worker.close()


def test_expressions_are_checked_renamed_and_read_for_upstream_refs() -> None:
    from playground.engine.model import normalize_titles

    d = circuit(
        [
            conn("read", "read"),
            transform("shape", {"a": X("ctx.steps.read.output.id &"), "b": X("ctx.steps.later.x")}),
            transform("later", {"c": X("ctx.trigger.nope")}),
        ],
        [edge("trigger", "read"), edge("read", "shape"), edge("shape", "later")],
    )
    issues = {(i.step, i.kind, i.blocking): i.message for i in validate(d)}
    assert any(k == ("shape", "expr", True) and m.startswith("a: ") for k, m in issues.items())
    assert issues[("shape", "ref", False)] == "b: later is not upstream"
    assert issues[("later", "ref", False)] == "c: trigger has no input 'nope'"
    d["steps"][0]["title"] = "Read patient"
    normalize_titles(d)
    assert d["steps"][1]["fields"]["a"] == X("ctx.steps.read_patient.output.id &")
