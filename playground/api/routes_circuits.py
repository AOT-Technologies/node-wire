# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Circuits, templates and runs (+ SSE, retry from step, cancel)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

from playground.api import sse
from playground.api.data import dumps, loads, new_id, now
from playground.api.errors import (
    PLAYGROUND_BUSY,
    PLAYGROUND_VERSION_CONFLICT,
    PlaygroundError,
    not_found,
    validation,
)
from playground.api.state import Playground, run_view, tenant_of
from playground.engine import DefinitionError, EngineBusy, RetryNotPossible, validate
from playground.engine.model import limit_problem, normalize_definition

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
BLANK = {
    "trigger": {"kind": "manual", "inputs": []},
    "steps": [],
    "edges": [],
    "layout": {"trigger": {"x": 240, "y": 40}},
}


def load_templates() -> list[dict[str, Any]]:
    out = []
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    return out


def _connectors_used(definition: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    for s in definition.get("steps") or []:
        cid = (
            s.get("connector_id")
            if s.get("kind") == "connector"
            else ("llm" if s.get("kind") == "llm" else None)
        )
        if cid and cid not in seen:
            seen.append(cid)
    return seen


def stored_definition(row: Any) -> dict[str, Any]:
    """A circuit's stored definition with titles and step ids made to conform (circuits saved
    before titles were required get them on read; the next save stores them)."""
    return normalize_definition(loads(row["definition"], {}))


def circuit_view(row: dict[str, Any], *, full: bool = True) -> dict[str, Any]:
    definition = stored_definition(row)
    out = {
        "id": row["id"],
        "name": row["name"],
        "version": row["version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "step_count": len(definition.get("steps") or []),
        "connectors": _connectors_used(definition),
    }
    if full:
        out["definition"] = definition
    return out


def _check_definition(definition: Any) -> dict[str, Any]:
    if not isinstance(definition, dict):
        raise validation("definition must be a JSON object")
    for key in ("trigger", "steps", "edges"):
        definition.setdefault(key, BLANK[key] if key != "trigger" else dict(BLANK["trigger"]))
    definition.setdefault("layout", {})
    # Check the shape before normalizing (it assumes steps, rules and edges are objects), and
    # again after, since an old LLM step's generated prompt counts against the limits too.
    for normalize in (False, True):
        if normalize:
            normalize_definition(definition)
        problem = limit_problem(definition)
        if problem:
            raise validation(problem)
    blocking = [i for i in validate(definition) if i.blocking]
    if blocking and blocking[0].kind in ("cycle", "edge"):
        raise validation(blocking[0].message, [i.as_dict() for i in blocking])
    return definition


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()

    @r.get("/templates")
    async def templates() -> dict[str, Any]:
        items = []
        for t in load_templates():
            d = t["definition"]
            items.append(
                {
                    "id": t["id"],
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "step_count": len(d.get("steps") or []),
                    "connectors": _connectors_used(d),
                }
            )
        return {"items": items}

    @r.get("/circuits")
    async def list_circuits() -> dict[str, Any]:
        rows = await pg.db.all("SELECT * FROM circuits ORDER BY updated_at DESC")
        last = await pg.db.all(
            "SELECT r.* FROM runs r JOIN (SELECT circuit_id, MAX(number) n FROM runs GROUP BY circuit_id) m"
            " ON m.circuit_id = r.circuit_id AND m.n = r.number"
        )
        by_circuit = {x["circuit_id"]: run_view(x) for x in last}
        items = []
        for row in rows:
            v = circuit_view(row, full=False)
            v["last_run"] = by_circuit.get(row["id"])
            v["running"] = pg.engine.active_run(row["id"])
            items.append(v)
        return {"items": items}

    @r.post("/circuits", status_code=201)
    async def create_circuit(body: dict = Body(default={})) -> dict[str, Any]:
        source = body.get("from") or "blank"
        name = str(body.get("name") or "").strip()
        if source == "template":
            tpl = next((t for t in load_templates() if t["id"] == body.get("template")), None)
            if tpl is None:
                raise not_found(f"template {body.get('template')}")
            definition, name = tpl["definition"], name or tpl["name"]
        elif source == "copy":
            row = await pg.db.one("SELECT * FROM circuits WHERE id=?", (body.get("circuit_id"),))
            if row is None:
                raise not_found("circuit")
            definition, name = stored_definition(row), name or f"{row['name']} (copy)"
        elif source == "blank":
            definition, name = json.loads(json.dumps(BLANK)), name or "Untitled circuit"
        else:
            raise validation("from must be blank, template or copy")
        definition = _check_definition(definition)
        cid, stamp = new_id("cir"), now()
        await pg.db.execute(
            "INSERT INTO circuits (id, name, definition, version, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (cid, name[:120], dumps(definition), 1, stamp, stamp),
        )
        row = await pg.db.one("SELECT * FROM circuits WHERE id=?", (cid,))
        assert row is not None
        return circuit_view(row)

    async def _circuit(cid: str) -> dict[str, Any]:
        row = await pg.db.one("SELECT * FROM circuits WHERE id=?", (cid,))
        if row is None:
            raise not_found("circuit")
        return row

    @r.get("/circuits/{cid}")
    async def get_circuit(cid: str) -> dict[str, Any]:
        v = circuit_view(await _circuit(cid))
        v["running"] = pg.engine.active_run(cid)
        return v

    @r.put("/circuits/{cid}")
    async def save_circuit(cid: str, body: dict = Body(...)) -> dict[str, Any]:
        """Autosave. ``version`` must match the stored one (else 409 and the editor reloads)."""
        version = body.get("version")
        fields: dict[str, Any] = {}
        if "name" in body:
            name = str(body["name"] or "").strip()
            if not name:
                raise validation("name can't be empty")
            fields["name"] = name[:120]
        if "definition" in body:
            fields["definition"] = dumps(_check_definition(body["definition"]))

        def write(c: Any) -> dict[str, Any] | None:
            row = c.execute("SELECT version FROM circuits WHERE id=?", (cid,)).fetchone()
            if row is None:
                return None
            if version is not None and int(version) != row["version"]:
                return {"conflict": row["version"]}
            sets = ", ".join(f"{k}=?" for k in fields)
            c.execute(
                f"UPDATE circuits SET {sets}{', ' if sets else ''}version=version+1, updated_at=? WHERE id=?",  # nosec B608
                (*fields.values(), now(), cid),
            )
            return dict(c.execute("SELECT * FROM circuits WHERE id=?", (cid,)).fetchone())

        row = await pg.db.write(write)
        if row is None:
            raise not_found("circuit")
        if "conflict" in row:
            raise PlaygroundError(
                PLAYGROUND_VERSION_CONFLICT,
                "This circuit changed somewhere else; reload to get the latest.",
                details={"version": row["conflict"]},
            )
        return circuit_view(row)

    @r.delete("/circuits/{cid}")
    async def delete_circuit(cid: str) -> dict[str, Any]:
        if pg.engine.active_run(cid):
            raise PlaygroundError(
                PLAYGROUND_BUSY, "Cancel the running run before deleting the circuit."
            )
        n = await pg.db.execute("DELETE FROM circuits WHERE id=?", (cid,))
        if not n:
            raise not_found("circuit")
        return {"deleted": cid}

    @r.post("/circuits/{cid}/validate")
    async def validate_circuit(request: Request, cid: str) -> dict[str, Any]:
        row = await _circuit(cid)
        tenant = tenant_of(request)
        definition = stored_definition(row)
        return {"issues": [i.as_dict() for i in await _issues(pg, definition, tenant)]}

    @r.post("/circuits/rename-config")
    async def rename_config(body: dict = Body(...)) -> dict[str, Any]:
        """A renamed config (delete + create in /v1): repoint circuit steps pinned to the old name."""
        cid, old, new = body.get("connector_id"), body.get("from"), body.get("to")
        if not (cid and old and new):
            raise validation("connector_id, from and to are required")

        def write(c: Any) -> int:
            changed = 0
            for row in c.execute("SELECT id, definition FROM circuits").fetchall():
                d = loads(row["definition"], {})
                hit = False
                for s in d.get("steps") or []:
                    if (
                        s.get("kind") == "connector"
                        and s.get("connector_id") == cid
                        and s.get("config") == old
                    ):
                        s["config"] = new
                        hit = True
                if hit:
                    changed += 1
                    c.execute(
                        "UPDATE circuits SET definition=?, version=version+1, updated_at=? WHERE id=?",
                        (dumps(d), now(), row["id"]),
                    )
            return changed

        return {"circuits_updated": await pg.db.write(write)}

    # ---- runs ------------------------------------------------------------------------
    @r.post("/circuits/{cid}/runs", status_code=201)
    async def start_run(
        request: Request, cid: str, body: dict = Body(default={})
    ) -> dict[str, Any]:
        row = await _circuit(cid)
        tenant = tenant_of(request)
        definition = stored_definition(row)
        inputs = body.get("inputs") or {}
        if not isinstance(inputs, dict):
            raise validation("inputs must be a JSON object")
        missing = [
            i["key"]
            for i in (definition.get("trigger") or {}).get("inputs") or []
            if i.get("required") and inputs.get(i["key"]) in (None, "")
        ]
        if missing:
            raise validation(f"run input required: {', '.join(missing)}", {"missing": missing})
        blocking = [i for i in validate(definition) if i.blocking]
        if blocking:
            raise validation(blocking[0].message, [i.as_dict() for i in blocking])
        try:
            run = await pg.engine.start_run(cid, definition, tenant=tenant, inputs=inputs)
        except EngineBusy as exc:
            raise PlaygroundError(PLAYGROUND_BUSY, str(exc)) from None
        except DefinitionError as exc:
            raise validation(str(exc)) from None
        return {k: v for k, v in run.items() if k != "definition"}

    @r.get("/circuits/{cid}/runs")
    async def list_runs(cid: str) -> dict[str, Any]:
        await _circuit(cid)
        rows = await pg.db.all("SELECT * FROM runs WHERE circuit_id=? ORDER BY number DESC", (cid,))
        return {"items": [run_view(x) for x in rows]}

    async def _run(run_id: str) -> dict[str, Any]:
        full = await pg.runs.load_run(run_id)
        if full is None:
            raise not_found("run")
        return full

    @r.get("/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        return await _run(run_id)

    @r.get("/runs/{run_id}/events")
    async def run_events(request: Request, run_id: str) -> StreamingResponse:
        await _run(run_id)
        return sse.stream(
            request,
            pg.hub,
            f"run:{run_id}",
            lambda: _run(run_id),
            finished=lambda snap: snap["status"] != "running",
            final_events=frozenset({"run_finished"}),
        )

    @r.post("/runs/{run_id}/retry")
    async def retry(run_id: str, body: dict = Body(...)) -> dict[str, Any]:
        """``preview: true`` → the reuse plan; otherwise a new linked run on the current definition."""
        prev = await _run(run_id)
        from_step = str(body.get("from_step") or "")
        circuit = await _circuit(prev["circuit_id"])
        definition = stored_definition(circuit)
        prev_for_plan = {**prev, "steps": [{**s, "run_id": prev["id"]} for s in prev["steps"]]}
        plan = pg.engine.retry_plan(definition, prev_for_plan, from_step)
        if body.get("preview"):
            return {"plan": plan.as_dict(), "run": {"id": prev["id"], "number": prev["number"]}}
        try:
            run = await pg.engine.start_run(
                prev["circuit_id"],
                definition,
                tenant=prev["tenant"],
                retry_of=prev_for_plan,
                from_step=from_step,
            )
        except EngineBusy as exc:
            raise PlaygroundError(PLAYGROUND_BUSY, str(exc)) from None
        except RetryNotPossible as exc:
            raise validation(str(exc), {"plan": plan.as_dict()}) from None
        return {k: v for k, v in run.items() if k != "definition"}

    @r.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str) -> dict[str, Any]:
        run = await _run(run_id)
        if run["status"] != "running":
            return {"cancelled": False, "status": run["status"]}
        await pg.engine.cancel(run_id)
        return {"cancelled": True}

    return r


async def _issues(pg: Playground, definition: dict[str, Any], tenant: str) -> list[Any]:
    import asyncio

    factory = pg.factory()
    configs: dict[str, list[str]] = {}
    for c in await asyncio.to_thread(factory.store.list, tenant):
        configs.setdefault(c["connector_id"], []).append(c["name"])
    required: dict[tuple[str, str], list[str]] = {}
    for s in definition.get("steps") or []:
        if s.get("kind") != "connector" or not s.get("action"):
            continue
        schema = await asyncio.to_thread(
            pg.catalog.action_schema, s.get("connector_id"), s["action"]
        )
        if schema:
            required[(s["connector_id"], s["action"])] = list(
                schema["input_schema"].get("required") or []
            )
    return validate(definition, required_inputs=required, configs=configs, tenant=tenant)
