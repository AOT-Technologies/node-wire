# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""JSONata expressions for transform fields (``{"$expr": "…"}``).

An expression sees the whole run context as ``ctx`` (``ctx.trigger.x``, ``ctx.steps.<id>.output``)
and can branch, default, filter, map and build objects. Parsing is done here; evaluation runs in
a worker process (:mod:`playground.engine.jsonata_worker`) that is killed and restarted when it
overruns, because a catastrophic regex or a runaway allocation can't be stopped in-process.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

EXPR_MAX_LENGTH = 10_000  # characters per expression
EVAL_TIMEOUT_MS = 1_000  # JSONata's own limit, per expression
STACK_LIMIT = 200  # JSONata call depth
MAX_OUTPUT = 5_000_000  # bytes of JSON per transform step
STARTUP_SECONDS = 15.0  # the first request also starts the worker
WORKER = Path(__file__).with_name("jsonata_worker.py")

# ctx paths an expression reads, cut to what validation checks: the step or trigger input.
_CTX_PATH = re.compile(r"\bctx\.(steps\.[A-Za-z0-9_]+|trigger\.[A-Za-z0-9_]+|tenant|error)\b")


class ExpressionError(Exception):
    """An expression failed (``field`` is None when it's not one field's fault)."""

    def __init__(self, field: str | None, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.field = field
        self.message = message
        self.timeout = timeout


def is_expr(value: Any) -> bool:
    return (
        isinstance(value, Mapping) and set(value) == {"$expr"} and isinstance(value["$expr"], str)
    )


def expression_refs(expr: str) -> list[str]:
    """``ctx.steps.<id>`` / ``ctx.trigger.<key>`` / ``ctx.tenant`` / ``ctx.error`` for every ctx
    path it reads."""
    return [f"ctx.{m.group(1)}" for m in _CTX_PATH.finditer(expr)]


def syntax_error(expr: str) -> str | None:
    """Why ``expr`` isn't valid JSONata (None when it parses)."""
    if not expr.strip():
        return "Write an expression."
    if len(expr) > EXPR_MAX_LENGTH:
        return f"Expressions are limited to {EXPR_MAX_LENGTH} characters."
    import jsonata

    try:
        jsonata.Jsonata(expr)
    except RecursionError:
        return "The expression nests too deeply."
    except Exception as exc:  # noqa: BLE001 - JException, plus parser bugs on odd input
        return str(exc) or type(exc).__name__
    return None


class ExpressionWorker:
    """One worker process, one request at a time; killed and restarted when a request overruns."""

    def __init__(self, *, timeout_ms: int = EVAL_TIMEOUT_MS) -> None:
        self.timeout_ms = timeout_ms
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def _bind(self) -> None:
        """A subprocess belongs to the loop that started it: on a new loop, start afresh."""
        loop = asyncio.get_running_loop()
        if self._loop is loop:
            return
        if self._proc is not None and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.kill()
        self._proc, self._lock, self._loop = None, asyncio.Lock(), loop

    async def _start(self) -> asyncio.subprocess.Process:
        if self._proc is None or self._proc.returncode is not None:
            # -I: no PYTHONPATH, no user site, no script directory on sys.path. The worker needs
            # only jsonata (in this interpreter's site-packages) and the standard library.
            self._proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(WORKER),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=MAX_OUTPUT * 2,
            )
        return self._proc

    async def evaluate(self, exprs: Mapping[str, str], data: Any) -> dict[str, Any]:
        """Each expression's value against ``{"ctx": data}``. Raises :class:`ExpressionError`."""
        if not exprs:
            return {}
        request = json.dumps(
            {
                "exprs": dict(exprs),
                "data": data,
                "timeout_ms": self.timeout_ms,
                "stack": STACK_LIMIT,
                "max_output": MAX_OUTPUT,
            },
            default=str,
        )
        # JSONata's own limit per expression, plus slack for the IPC and a cold start.
        budget = self.timeout_ms / 1000 * len(exprs) + 1.0
        self._bind()
        async with self._lock:
            starting = self._proc is None or self._proc.returncode is not None
            proc = await self._start()
            if proc.stdin is None or proc.stdout is None:  # started with both pipes
                raise ExpressionError(None, "The expression worker has no pipes.")
            try:
                proc.stdin.write(request.encode() + b"\n")
                await proc.stdin.drain()
                line = await asyncio.wait_for(
                    proc.stdout.readline(), budget + (STARTUP_SECONDS if starting else 0)
                )
            except asyncio.TimeoutError:
                await self._kill()
                raise ExpressionError(
                    None,
                    f"The expressions didn't finish within {budget:.0f} s and were stopped "
                    "(an infinite loop, a very slow regex or a huge result?).",
                    timeout=True,
                ) from None
            except (BrokenPipeError, ConnectionResetError, asyncio.CancelledError):
                await self._kill()
                raise
            if not line:  # the worker died (out of memory, killed by the OS)
                await self._kill()
                raise ExpressionError(None, "The expression worker stopped (out of memory?).")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise ExpressionError(reply.get("field"), str(reply.get("message") or "failed"))
        return dict(reply.get("values") or {})

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()

    async def close(self) -> None:
        self._bind()
        async with self._lock:
            await self._kill()


_shared: ExpressionWorker | None = None


def shared_worker() -> ExpressionWorker:
    """The process-wide worker (started on first use)."""
    global _shared
    if _shared is None:
        _shared = ExpressionWorker()
    return _shared
