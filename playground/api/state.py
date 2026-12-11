# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The playground's process-wide state: database, SSE hub, catalogue, engine, chat, builds."""

from __future__ import annotations

import logging
from typing import Any, Callable

from fastapi import Request

from node_wire_runtime.config_store import DEFAULT_TENANT
from node_wire_runtime.identity import (
    MissingTenantError,
    TenantIdentityMismatchError,
    is_multitenancy_enabled,
    resolve_tenant_id,
)

from playground.api.catalog import Catalog
from playground.api.data import Database, dumps, loads
from playground.api.errors import PlaygroundError
from playground.api.sse import Hub
from playground.engine import Engine

logger = logging.getLogger("playground")


class DbRunStore:
    """:class:`playground.engine.RunStore` over SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def next_run_number(self, circuit_id: str) -> int:
        row = await self.db.one(
            "SELECT COALESCE(MAX(number), 0) + 1 AS n FROM runs WHERE circuit_id=?", (circuit_id,)
        )
        return int(row["n"]) if row else 1

    async def create_run(self, run: dict[str, Any], steps: list[dict[str, Any]]) -> None:
        def write(c: Any) -> None:
            c.execute(
                "INSERT INTO runs (id, circuit_id, number, status, tenant, inputs, definition, retry_of,"
                " from_step, handled_errors, started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run["id"],
                    run["circuit_id"],
                    run["number"],
                    run["status"],
                    run["tenant"],
                    dumps(run["inputs"]),
                    dumps(run["definition"]),
                    run["retry_of"],
                    run["from_step"],
                    0,
                    run["started_at"],
                ),
            )
            c.executemany(
                "INSERT INTO run_steps (run_id, step_id, ord, status) VALUES (?,?,?,?)",
                [(run["id"], s["step_id"], s["ord"], s["status"]) for s in steps],
            )

        await self.db.write(write)

    async def save_step(self, run_id: str, step: dict[str, Any]) -> None:
        cols = {
            "status": step.get("status"),
            "started_at": step.get("started_at"),
            "finished_at": step.get("finished_at"),
            "duration_ms": step.get("duration_ms"),
            "inputs": dumps(step["inputs"]) if "inputs" in step else None,
            "output": dumps(step["output"]) if step.get("output") is not None else None,
            "error": dumps(step["error"]) if step.get("error") else None,
            "result": None if step.get("result") is None else int(bool(step["result"])),
            "handled": int(bool(step.get("handled"))),
            "config_used": step.get("config_used"),
            "trace_id": step.get("trace_id"),
            "reused_from_run": step.get("reused_from_run"),
            "note": step.get("note"),
        }
        keep = {k: v for k, v in cols.items() if v is not None or k in ("status",)}
        sets = ", ".join(f"{k}=?" for k in keep)
        await self.db.execute(
            f"UPDATE run_steps SET {sets} WHERE run_id=? AND step_id=?",  # nosec B608 - fixed column names
            (*keep.values(), run_id, step["step_id"]),
        )

    async def finish_run(self, run_id: str, fields: dict[str, Any]) -> None:
        await self.db.execute(
            "UPDATE runs SET status=?, handled_errors=?, failed_step=?, message=?, finished_at=? WHERE id=?",
            (
                fields["status"],
                fields["handled_errors"],
                fields["failed_step"],
                fields["message"],
                fields["finished_at"],
                run_id,
            ),
        )

    async def load_run(self, run_id: str) -> dict[str, Any] | None:
        row = await self.db.one("SELECT * FROM runs WHERE id=?", (run_id,))
        if row is None:
            return None
        steps = await self.db.all("SELECT * FROM run_steps WHERE run_id=? ORDER BY ord", (run_id,))
        return run_view(row, steps)


def step_view(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "step_id": s["step_id"],
        "run_id": s.get("run_id"),
        "ord": s["ord"],
        "status": s["status"],
        "started_at": s.get("started_at"),
        "finished_at": s.get("finished_at"),
        "duration_ms": s.get("duration_ms"),
        "inputs": loads(s.get("inputs")),
        "output": loads(s.get("output")),
        "error": loads(s.get("error")),
        "result": None if s.get("result") is None else bool(s["result"]),
        "handled": bool(s.get("handled")),
        "config_used": s.get("config_used"),
        "trace_id": s.get("trace_id"),
        "reused_from_run": s.get("reused_from_run"),
        "note": s.get("note"),
    }


def run_view(row: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out = {
        "id": row["id"],
        "circuit_id": row["circuit_id"],
        "number": row["number"],
        "status": row["status"],
        "tenant": row["tenant"],
        "inputs": loads(row["inputs"], {}),
        "retry_of": row["retry_of"],
        "from_step": row["from_step"],
        "handled_errors": row["handled_errors"],
        "failed_step": row["failed_step"],
        "message": row["message"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if steps is not None:
        out["definition"] = loads(row["definition"], {})
        out["steps"] = [step_view(s) for s in steps]
    return out


class Playground:
    def __init__(
        self, factory_getter: Callable[[], Any], exposure_getter: Callable[[], Any]
    ) -> None:
        self.factory = factory_getter
        self.exposure = exposure_getter
        self.db = Database()
        self.hub = Hub()
        self.catalog = Catalog(factory_getter, exposure_getter)
        self.runs = DbRunStore(self.db)
        self.engine = Engine(
            factory_getter,
            self.runs,
            self._emit_run,
            on_finished=self._run_finished,
            llm_resolver=self._llm_provider,
        )
        self.chat: Any = None  # playground.api.chat.ChatService, set in mount
        self.builds: Any = None  # playground.api.builds.BuildService, set in mount

    async def _llm_provider(self, model_id: str) -> Any:
        """A circuit LLM step's model from AI models: the provider behind ``local/<p>/<model>``;
        for Claude Code (``claude/<model>``) only the check that the model is turned on."""
        from playground.api.errors import validation
        from playground.api.routes_models import check_model, resolve_provider

        if model_id.startswith("local/"):
            return await resolve_provider(self, model_id)
        problem = await check_model(self, model_id, allow_claude=True)
        if problem:
            raise validation(problem)
        return None

    def _emit_run(self, run_id: str, event: str, data: dict[str, Any]) -> None:
        self.hub.publish(f"run:{run_id}", event, data)
        if event == "run_finished":
            self.hub.close(f"run:{run_id}")

    async def _run_finished(self, run_id: str) -> None:
        import asyncio

        try:
            await asyncio.to_thread(self.db.prune)
        except Exception:  # noqa: BLE001
            logger.exception("playground retention prune failed")

    async def startup(self) -> None:
        import asyncio

        await asyncio.to_thread(self.db.open)
        interrupted = await asyncio.to_thread(self.db.mark_interrupted)
        if interrupted:
            logger.info("playground: %d interrupted run(s) marked failed", interrupted)
        await asyncio.to_thread(self.db.prune)
        from playground.api import vault

        migrated = await self.db.write(vault.migrate_legacy)
        if migrated:
            logger.info(
                "playground: re-encrypted %d provider API key(s) with the master key", migrated
            )

    async def shutdown(self) -> None:
        await self.engine.shutdown()
        if self.chat is not None:
            await self.chat.shutdown()
        if self.builds is not None:
            await self.builds.shutdown()


def tenant_of(request: Request) -> str:
    """The header tenant (``X-Tenant-ID``); ``__default__`` when multitenancy is off."""
    try:
        return resolve_tenant_id(headers=request.headers)
    except MissingTenantError:
        raise PlaygroundError(
            "MISSING_TENANT",
            "Pick a tenant first (X-Tenant-ID header).",
            category="AUTH",
            status=400,
        ) from None
    except TenantIdentityMismatchError as exc:
        raise PlaygroundError("TENANT_MISMATCH", str(exc), category="AUTH", status=403) from None
    except Exception as exc:  # TenantRejectedError
        raise PlaygroundError("TENANT_NOT_ALLOWED", str(exc), category="AUTH", status=403) from None


def multitenant() -> bool:
    return is_multitenancy_enabled()


__all__ = ["Playground", "tenant_of", "multitenant", "DEFAULT_TENANT", "run_view", "step_view"]
