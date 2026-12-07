# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Running circuits: sequential, joins on any taken edge, background tasks, cancel, retry.

The engine knows nothing about HTTP or SQLite. It talks to a :class:`RunStore` (persist a run
and each step as it settles) and an ``emit(run_id, event, data)`` callback (live progress), and
calls connectors only through ``ConnectorFactory`` + ``run()``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Protocol

from playground.engine import llm as llm_step
from playground.engine.actions import call_action, error_view
from playground.engine.expressions import ExpressionError, ExpressionWorker, is_expr, shared_worker
from playground.engine.model import (
    TRIGGER,
    DefinitionError,
    Graph,
    MissingPath,
    is_ref,
    is_template,
    lookup,
    render_template,
    signature,
)

logger = logging.getLogger("playground.engine")

CONNECTOR_TIMEOUT_SECONDS = 300.0
_SECRETISH = re.compile(r"secret|token|password|passwd|api[_-]?key|authorization|private", re.I)
MASK = "••••••"


class RunStore(Protocol):
    async def next_run_number(self, circuit_id: str) -> int:
        """The next run number for ``circuit_id`` (1, 2, …)."""

    async def create_run(self, run: dict[str, Any], steps: list[dict[str, Any]]) -> None:
        """Record a new run and its steps."""

    async def save_step(self, run_id: str, step: dict[str, Any]) -> None:
        """Record one step's latest state."""

    async def finish_run(self, run_id: str, fields: dict[str, Any]) -> None:
        """Record how the run ended."""

    async def load_run(self, run_id: str) -> dict[str, Any] | None:
        """The run with its steps, or None."""


Emit = Callable[[str, str, dict[str, Any]], None]


class EngineBusy(RuntimeError):
    """The circuit already has an active run."""


class RetryNotPossible(RuntimeError):
    pass


def mask(value: Any, key: str = "") -> Any:
    """Mask secret-looking keys before anything is stored."""
    if key and _SECRETISH.search(key) and value not in (None, ""):
        return MASK
    if isinstance(value, Mapping):
        return {k: mask(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


@dataclass
class StepFailure(Exception):
    error: dict[str, Any]
    output: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Active:
    task: asyncio.Task[None]
    run_id: str
    current: str | None = None
    cancelled: bool = False


@dataclass
class RetryPlan:
    reuse: dict[str, dict[str, Any]] = field(default_factory=dict)  # step → previous step record
    rerun: dict[str, str] = field(default_factory=dict)  # step → reason
    possible: bool = True
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "possible": self.possible,
            "reason": self.reason,
            "reuse": sorted(self.reuse),
            "rerun": [{"step": k, "why": v} for k, v in self.rerun.items()],
        }


class Engine:
    def __init__(
        self,
        factory_getter: Callable[[], Any],
        store: RunStore,
        emit: Emit,
        *,
        connector_timeout: float = CONNECTOR_TIMEOUT_SECONDS,
        llm_timeout: float = llm_step.LLM_TIMEOUT_SECONDS,
        on_finished: Callable[[str], Awaitable[None]] | None = None,
        llm_resolver: llm_step.ProviderResolver | None = None,
        expressions: ExpressionWorker | None = None,
    ) -> None:
        self._factory = factory_getter
        # Evaluates transform fields written in JSONata (a killable worker process).
        self.expressions = expressions
        # Turns ``local/<provider>/<model>`` into a provider (AI models); None = Claude Code only.
        self.llm_resolver = llm_resolver
        self._store = store
        self._emit = emit
        self._active: dict[str, _Active] = {}  # circuit id → active run
        # Circuits whose run is being set up (awaiting the store) but has no task yet.
        self._starting: set[str] = set()
        self.connector_timeout = connector_timeout
        self.llm_timeout = llm_timeout
        self._on_finished = on_finished

    # ---- public interface --------------------------------------------------------------
    def active_run(self, circuit_id: str) -> str | None:
        a = self._active.get(circuit_id)
        return a.run_id if a else None

    async def start_run(
        self,
        circuit_id: str,
        definition: Mapping[str, Any],
        *,
        tenant: str,
        inputs: Mapping[str, Any] | None = None,
        retry_of: dict[str, Any] | None = None,
        from_step: str | None = None,
    ) -> dict[str, Any]:
        """Persist a new run and start it in the background. Returns the run record."""
        if circuit_id in self._active or circuit_id in self._starting:
            raise EngineBusy("This circuit is already running. Wait for it or cancel it.")
        # Claimed before the first await, so two quick starts can't both get past the check.
        self._starting.add(circuit_id)
        try:
            return await self._start_run(
                circuit_id,
                definition,
                tenant=tenant,
                inputs=inputs,
                retry_of=retry_of,
                from_step=from_step,
            )
        finally:
            self._starting.discard(circuit_id)

    async def _start_run(
        self,
        circuit_id: str,
        definition: Mapping[str, Any],
        *,
        tenant: str,
        inputs: Mapping[str, Any] | None,
        retry_of: dict[str, Any] | None,
        from_step: str | None,
    ) -> dict[str, Any]:
        graph = Graph.from_definition(definition)
        order = graph.order()
        plan = RetryPlan()
        if retry_of is not None:
            assert from_step is not None
            plan = self.retry_plan(definition, retry_of, from_step)
            if not plan.possible:
                raise RetryNotPossible(plan.reason or "retry isn't possible; run again instead")
        run_inputs = dict(retry_of["inputs"]) if retry_of else dict(inputs or {})
        for spec in (definition.get("trigger") or {}).get("inputs") or []:
            # Declared but not given: null, so ctx paths to optional inputs resolve.
            run_inputs.setdefault(str(spec.get("key")), None)
        number = await self._store.next_run_number(circuit_id)
        run = {
            "id": f"run_{uuid.uuid4().hex[:12]}",
            "circuit_id": circuit_id,
            "number": number,
            "status": "running",
            "tenant": retry_of["tenant"] if retry_of else tenant,
            "inputs": mask(run_inputs),
            "definition": dict(definition),
            "retry_of": retry_of["id"] if retry_of else None,
            "from_step": from_step,
            "handled_errors": 0,
            "failed_step": None,
            "message": None,
            "started_at": _now(),
            "finished_at": None,
        }
        steps = [{"step_id": sid, "ord": i, "status": "waiting"} for i, sid in enumerate(order)]
        await self._store.create_run(run, steps)
        task = asyncio.create_task(
            self._execute(run, graph, order, run_inputs, plan), name=f"nw-run-{run['id']}"
        )
        self._active[circuit_id] = _Active(task=task, run_id=run["id"])
        return run

    async def cancel(self, run_id: str) -> bool:
        for active in self._active.values():
            if active.run_id == run_id:
                active.cancelled = True
                active.task.cancel()
                try:
                    await active.task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
                return True
        return False

    async def shutdown(self) -> None:
        for active in list(self._active.values()):
            active.task.cancel()
        for active in list(self._active.values()):
            try:
                await active.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    def retry_plan(
        self, definition: Mapping[str, Any], previous: Mapping[str, Any], from_step: str
    ) -> RetryPlan:
        """Which steps a retry from ``from_step`` reuses, and why the rest rerun.

        Reused: ok in the previous run, not ``from_step`` or downstream of it, and unchanged
        (same kind/action/config/inputs). Conditions always re-evaluate.
        """
        plan = RetryPlan()
        graph = Graph.from_definition(definition)
        if from_step not in graph.steps:
            return RetryPlan(possible=False, reason=f"{from_step} was removed from the circuit")
        old_graph = Graph.from_definition(previous.get("definition") or {})
        old_steps = {s["step_id"]: s for s in previous.get("steps") or []}
        downstream = graph.descendants(from_step) | {from_step}
        for sid, step in graph.steps.items():
            old = old_graph.steps.get(sid)
            rec = old_steps.get(sid)
            if sid in downstream:
                plan.rerun[sid] = "retried step" if sid == from_step else f"after {from_step}"
            elif step.get("kind") == "condition":
                plan.rerun[sid] = "conditions always re-evaluate"
            elif old is None:
                plan.rerun[sid] = "new step"
            elif signature(old) != signature(step):
                plan.rerun[sid] = "changed since that run"
            elif rec is None or rec.get("status") != "ok":
                plan.rerun[sid] = "didn't succeed in that run"
            else:
                plan.reuse[sid] = rec
        # A rerun step that reads a removed/retyped upstream step can't be satisfied.
        for sid in plan.rerun:
            for ref_target in _ref_targets(graph.steps[sid]):
                if ref_target not in graph.steps and ref_target != TRIGGER:
                    return RetryPlan(
                        possible=False, reason=f"{sid} reads {ref_target}, which was removed"
                    )
                old_t, new_t = old_graph.steps.get(ref_target), graph.steps.get(ref_target)
                if old_t and new_t and old_t.get("kind") != new_t.get("kind"):
                    return RetryPlan(
                        possible=False, reason=f"{ref_target} changed type since that run"
                    )
        return plan

    # ---- execution ---------------------------------------------------------------------
    async def _execute(
        self,
        run: dict[str, Any],
        graph: Graph,
        order: list[str],
        inputs: dict[str, Any],
        plan: RetryPlan,
    ) -> None:
        run_id = run["id"]
        tenant = run["tenant"]
        ctx: dict[str, Any] = {"tenant": tenant, "trigger": dict(inputs), "steps": {}}
        records: dict[str, dict[str, Any]] = {}
        stopped: str | None = None  # "failed" | "cancelled"
        handled = 0
        failed_step: str | None = None
        t_run = time.monotonic()
        active = self._active[run["circuit_id"]]
        try:
            for ord_, sid in enumerate(order):
                if stopped:
                    await self._settle(
                        run_id,
                        records,
                        sid,
                        ord_,
                        status="not_run",
                        note="not run (cancelled)" if stopped == "cancelled" else "not run",
                    )
                    continue
                if sid == TRIGGER:
                    await self._settle(
                        run_id, records, sid, ord_, status="ok", output=mask(inputs), duration_ms=0
                    )
                    ctx["steps"][TRIGGER] = {"status": "ok", "output": inputs}
                    continue
                incoming = graph.incoming(sid)
                if not any(self._taken(e, records, graph) for e in incoming):
                    note = "not connected" if not incoming else _skip_note(incoming, records, graph)
                    await self._settle(run_id, records, sid, ord_, status="skipped", note=note)
                    ctx["steps"][sid] = {"status": "skipped", "output": None}
                    continue
                step = graph.steps[sid]
                if sid in plan.reuse:
                    prev = plan.reuse[sid]
                    rec = {
                        k: prev.get(k)
                        for k in ("inputs", "output", "config_used", "trace_id", "duration_ms")
                    }
                    await self._settle(
                        run_id,
                        records,
                        sid,
                        ord_,
                        status="ok",
                        reused_from_run=prev.get("run_id"),
                        **rec,
                    )
                    ctx["steps"][sid] = {"status": "ok", "output": prev.get("output")}
                    continue
                active.current = sid
                started = _now()
                self._emit(run_id, "step_started", {"step_id": sid, "started_at": started})
                await self._store.save_step(
                    run_id,
                    {"step_id": sid, "ord": ord_, "status": "running", "started_at": started},
                )
                t0 = time.monotonic()
                try:
                    result = await self._run_step(step, ctx, tenant)
                except StepFailure as failure:
                    can_handle = step.get("on_error") == "error_output" and any(
                        e["port"] == "error" for e in graph.outgoing(sid)
                    )
                    ctx["steps"][sid] = {
                        "status": "failed",
                        "output": failure.output,
                        "error": failure.error,
                    }
                    # The latest failure, for a handler reached from several error outputs.
                    ctx["error"] = {"step": sid, **failure.error}
                    extra = dict(getattr(failure, "extra", {}) or {})
                    await self._settle(
                        run_id,
                        records,
                        sid,
                        ord_,
                        status="failed",
                        started_at=started,
                        duration_ms=_ms(t0),
                        error=failure.error,
                        handled=can_handle,
                        trace_id=failure.error.get("trace_id"),
                        **extra,
                    )
                    if can_handle:
                        handled += 1
                    else:
                        failed_step = sid
                        stopped = "failed"
                    continue
                finally:
                    active.current = None
                entry = {"status": "ok", "output": result.get("output")}
                if "result" in result:
                    entry["result"] = result["result"]
                ctx["steps"][sid] = entry
                await self._settle(
                    run_id,
                    records,
                    sid,
                    ord_,
                    status="ok",
                    started_at=started,
                    duration_ms=_ms(t0),
                    **result,
                )
            status = stopped or "succeeded"
            message = None
        except asyncio.CancelledError:
            status, message = "cancelled", "cancelled"
            for ord_, sid in enumerate(order):
                if sid not in records or records[sid]["status"] == "running":
                    await self._settle(
                        run_id, records, sid, ord_, status="not_run", note="not run (cancelled)"
                    )
        except Exception as exc:  # noqa: BLE001 - an engine bug must still end the run
            status, message = "failed", f"engine error: {type(exc).__name__}"
            logger.exception("circuit run %s: engine error", run_id)
            try:
                for ord_, sid in enumerate(order):
                    if sid not in records or records[sid]["status"] == "running":
                        await self._settle(
                            run_id,
                            records,
                            sid,
                            ord_,
                            status="not_run",
                            note="not run (engine error)",
                        )
            except Exception:  # noqa: BLE001 - the startup sweep settles what's left
                logger.exception("circuit run %s: settling steps failed", run_id)
        finally:
            self._active.pop(run["circuit_id"], None)
        fields = {
            "status": status,
            "handled_errors": handled,
            "failed_step": failed_step,
            "message": message,
            "finished_at": _now(),
            "duration_ms": _ms(t_run),
        }
        await self._store.finish_run(run_id, fields)
        self._emit(run_id, "run_finished", {"run_id": run_id, **fields})
        if self._on_finished is not None:
            await self._on_finished(run_id)

    async def _settle(
        self,
        run_id: str,
        records: dict[str, dict[str, Any]],
        sid: str,
        ord_: int,
        *,
        status: str,
        **fields: Any,
    ) -> dict[str, Any]:
        rec = {"step_id": sid, "ord": ord_, "status": status, **fields}
        if status in ("ok", "failed") and "finished_at" not in rec:
            rec["finished_at"] = _now()
        records[sid] = rec
        await self._store.save_step(run_id, rec)
        self._emit(run_id, "step_finished", rec)
        return rec

    @staticmethod
    def _taken(
        edge: Mapping[str, str], records: Mapping[str, dict[str, Any]], graph: Graph
    ) -> bool:
        src = records.get(edge["from"])
        if src is None:
            return False
        port = edge["port"]
        if src["status"] == "ok":
            if "result" in src and src.get("result") is not None:
                return port == ("true" if src["result"] else "false")
            return port == "ok"
        if src["status"] == "failed" and src.get("handled"):
            return port == "error"
        return False

    async def _run_step(
        self, step: Mapping[str, Any], ctx: dict[str, Any], tenant: str
    ) -> dict[str, Any]:
        kind = step.get("kind")
        if kind == "condition":
            return _condition(step, ctx)
        if kind == "transform":
            return await _transform(step, ctx, self.expressions or shared_worker())
        if kind == "llm":
            safe_ctx = mask(ctx)
            template = str(step.get("prompt") or "")
            try:
                prompt = render_template(template, safe_ctx)
                # What the model gets: each filled-in value fenced as untrusted data.
                fenced = render_template(template, safe_ctx, wrap=llm_step.inline_untrusted)
            except MissingPath as exc:
                raise StepFailure(
                    _error(
                        "VALIDATION_ERROR",
                        "BUSINESS",
                        f"prompt: {exc.args[0]} doesn't exist in ctx",
                    )
                ) from None
            # The model sees the prompt and ctx only; the run keeps the prompt as the step's input.
            payload = {"prompt": prompt}
            try:
                out = await asyncio.wait_for(
                    llm_step.run_llm(
                        fenced,
                        str(step.get("reply") or "text"),
                        str(step.get("model") or llm_step.DEFAULT_MODEL),
                        safe_ctx,
                        timeout=self.llm_timeout,
                        resolve=self.llm_resolver,
                        schema=step["schema"] if isinstance(step.get("schema"), dict) else None,
                    ),
                    timeout=self.llm_timeout * llm_step.MAX_ATTEMPTS + 30,
                )
            except llm_step.LlmError as exc:
                failure = StepFailure(
                    _error(
                        exc.code,
                        exc.category,
                        exc.message,
                        attempts=exc.attempts,
                        retried=exc.attempts > 1,
                    )
                )
                failure.extra = {"inputs": mask(payload)}
                raise failure from None
            except asyncio.TimeoutError:
                raise _timeout(payload, self.llm_timeout) from None
            return {"output": out, "inputs": mask(payload)}
        payload = _resolve_inputs(step.get("inputs") or {}, ctx)
        # connector
        try:
            response, used = await asyncio.wait_for(
                call_action(
                    self._factory(),
                    connector_id=str(step.get("connector_id")),
                    action=str(step.get("action")),
                    payload=payload,
                    tenant=tenant,
                    config=step.get("config"),
                ),
                timeout=self.connector_timeout,
            )
        except asyncio.TimeoutError:
            raise _timeout(payload, self.connector_timeout) from None
        config_used = f"{tenant}/{used}" if used else None
        if not response.success:
            failure = StepFailure(error_view(response))
            failure.extra = {"inputs": mask(payload), "config_used": config_used}
            raise failure
        data = response.data
        if hasattr(data, "model_dump"):
            data = data.model_dump(mode="json")
        return {
            "output": data,
            "inputs": mask(payload),
            "config_used": config_used,
            "trace_id": response.trace_id,
        }


# ---- step kinds ---------------------------------------------------------------------------


def _error(
    code: str,
    category: str,
    message: str,
    *,
    attempts: int = 1,
    retried: bool = False,
    details: Any = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "category": category,
        "message": message,
        "details": details,
        "attempts": attempts,
        "retried": retried,
        "trace_id": uuid.uuid4().hex,
        "vendor_code": None,
    }


def _timeout(payload: Mapping[str, Any], seconds: float) -> StepFailure:
    failure = StepFailure(
        _error("STEP_TIMEOUT", "FATAL", f"The step didn't finish within {int(seconds)} s.")
    )
    failure.extra = {"inputs": mask(payload)}
    return failure


def _resolve(value: Any, ctx: Mapping[str, Any]) -> Any:
    if is_ref(value):
        try:
            return lookup(ctx, value["$ref"])
        except MissingPath:
            return None
    return value


def _resolve_inputs(inputs: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Literals as-is, refs to whole ctx paths; no coercion. Missing/null values are omitted so
    the action's own validation decides (a required one fails with VALIDATION_ERROR)."""
    out = {}
    for key, value in inputs.items():
        if value is None or value == "":
            continue
        resolved = _resolve(value, ctx)
        if resolved is not None:
            out[key] = resolved
    return out


async def _transform(
    step: Mapping[str, Any], ctx: Mapping[str, Any], worker: ExpressionWorker
) -> dict[str, Any]:
    fields = step.get("fields") or {}
    exprs = {name: v["$expr"] for name, v in fields.items() if is_expr(v)}
    try:
        # One round trip to the worker for all of the step's expressions.
        computed = await worker.evaluate(exprs, ctx) if exprs else {}
    except ExpressionError as exc:
        where = f"{exc.field}: " if exc.field else ""
        if exc.timeout:
            raise StepFailure(_error("STEP_TIMEOUT", "FATAL", f"{where}{exc.message}")) from None
        raise StepFailure(_error("EXPRESSION_ERROR", "BUSINESS", f"{where}{exc.message}")) from None
    out: dict[str, Any] = {}
    for name, value in fields.items():
        try:
            if name in computed:
                out[name] = computed[name]
            elif is_ref(value):
                out[name] = lookup(ctx, value["$ref"])
            elif is_template(value):
                out[name] = render_template(value["$template"], ctx)
            else:
                out[name] = value
        except MissingPath as exc:
            raise StepFailure(
                _error(
                    "VALIDATION_ERROR", "BUSINESS", f"{name}: {exc.args[0]} doesn't exist in ctx"
                )
            ) from None
    return {"output": out}


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _coerce_right(left: Any, right: Any) -> Any:
    import json

    if isinstance(right, str) and not isinstance(left, str):
        try:
            return json.loads(right)
        except json.JSONDecodeError:
            return right
    return right


def _rule(rule: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    left_path = rule.get("left")
    if is_ref(left_path):
        left_path = left_path["$ref"]
    try:
        left = lookup(ctx, str(left_path)) if left_path else None
    except MissingPath:
        left = None
    op = rule.get("op")
    right = _resolve(rule.get("right"), ctx)
    if op == "is empty":
        return _is_empty(left)
    if op == "is not empty":
        return not _is_empty(left)
    right = _coerce_right(left, right)
    if op == "equals":
        return left == right or (isinstance(left, str) and str(right) == left)
    if op == "not equals":
        return not (left == right or (isinstance(left, str) and str(right) == left))
    if op == "contains":
        if isinstance(left, str):
            return str(right) in left
        if isinstance(left, (list, tuple)):
            return right in left
        if isinstance(left, Mapping):
            return str(right) in left
        raise ValueError(f"{left_path} can't contain a value")
    if op == "greater than":
        try:
            return float(left) > float(right)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ValueError(f"{left_path} isn't a number") from None
    raise ValueError(f"unknown operator {op!r}")


def _condition(step: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any]:
    rules = step.get("rules") or []
    try:
        results = [_rule(r, ctx) for r in rules]
    except ValueError as exc:
        raise StepFailure(
            _error("VALIDATION_ERROR", "BUSINESS", f"rule can't be evaluated: {exc}")
        ) from None
    value = any(results) if step.get("match") == "any" else all(results)
    return {"result": bool(value), "output": None}


def _ref_targets(step: Mapping[str, Any]) -> set[str]:
    from playground.engine.model import ref_step, step_refs

    return {t for _, p in step_refs(step) if (t := ref_step(p))}


def _skip_note(
    incoming: list[dict[str, str]], records: Mapping[str, dict[str, Any]], graph: Graph
) -> str:
    for e in incoming:
        src = records.get(e["from"])
        step = graph.steps.get(e["from"]) or {}
        if src and step.get("kind") == "condition" and src.get("result") is not None:
            taken = "true" if src["result"] else "false"
            return f"Not run: the condition {e['from']} was {taken}, so the {e['port']} branch was skipped"
    return "Not run: no incoming path was taken"


__all__ = ["Engine", "EngineBusy", "RetryNotPossible", "RunStore", "DefinitionError", "mask"]
