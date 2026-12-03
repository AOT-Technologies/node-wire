# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Chat routes: chats, messages (+ SSE), stop, tool-call retry. Providers: routes_models."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

from playground.api import models, sse
from playground.api.data import dumps, new_id, now
from playground.api.errors import not_found, validation
from playground.api.routes_connectors import tenant_state
from playground.api.routes_models import check_model, claude_models
from playground.api.state import Playground, tenant_of


MAX_CONFIG_NAME = 128


def _connector_configs(raw: Any) -> dict[str, dict[str, str]]:
    """``{tenant: {connector_id: config name}}``; an empty name (or null) means the default."""
    if not isinstance(raw, dict):
        raise validation("connector_configs must be an object of tenant -> {connector: config}")
    out: dict[str, dict[str, str]] = {}
    for tenant, picks in raw.items():
        if not isinstance(picks, dict):
            raise validation("connector_configs must be an object of tenant -> {connector: config}")
        clean = {}
        for cid, name in picks.items():
            if name is None or name == "":
                continue
            if not isinstance(name, str) or len(name) > MAX_CONFIG_NAME:
                raise validation(f"connector_configs: bad config name for {cid}")
            clean[str(cid)] = name
        if clean:
            out[str(tenant)] = clean
    return out


def _health(entry: dict[str, Any] | None) -> str | None:
    """ready / failed / untested for a set-up connector (None when it has no config)."""
    if not entry:
        return None
    if entry["ready"]:
        return "ready"
    return "failed" if entry["failed_count"] else "untested"


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()
    chat = pg.chat

    async def default_model() -> str | None:
        from playground.engine import llm

        claude = await claude_models(pg) if llm.claude_bin() else []
        rows = await pg.db.all("SELECT * FROM local_models ORDER BY name")
        options = models.options(rows, claude)
        return options[0]["id"] if options else None

    @r.get("/chats")
    async def list_chats() -> dict[str, Any]:
        rows = await pg.db.all(
            "SELECT id, title, model, updated_at, created_at FROM chats ORDER BY updated_at DESC"
        )
        return {"items": [{**x, "working": chat.busy(x["id"])} for x in rows]}

    @r.post("/chats", status_code=201)
    async def create_chat(body: dict = Body(default={})) -> dict[str, Any]:
        model = body.get("model") or await default_model()
        if body.get("model"):
            problem = await check_model(pg, str(model), allow_claude=True)
            if problem:
                raise validation(problem)
        configs = _connector_configs(body.get("connector_configs") or {})
        chat_id, stamp = new_id("chat"), now()
        await pg.db.execute(
            "INSERT INTO chats (id, title, model, connector_switches, connector_configs, created_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?)",
            (
                chat_id,
                "New chat",
                model,
                dumps(body.get("connector_switches") or {}),
                dumps(configs),
                stamp,
                stamp,
            ),
        )
        return await chat.chat_view(chat_id)

    @r.get("/chats/{chat_id}")
    async def get_chat(chat_id: str) -> dict[str, Any]:
        return await chat.chat_view(chat_id)

    @r.patch("/chats/{chat_id}")
    async def update_chat(chat_id: str, body: dict = Body(...)) -> dict[str, Any]:
        sets, params = [], []
        if "title" in body:
            title = str(body["title"] or "").strip()
            if not title:
                raise validation("title can't be empty")
            sets.append("title=?")
            params.append(title[:80])
        if "model" in body:
            model_id = str(body["model"] or "").strip()
            problem = await check_model(pg, model_id, allow_claude=True)
            if problem:
                raise validation(problem)
            sets.append("model=?")
            params.append(model_id)
        if "connector_switches" in body:
            if not isinstance(body["connector_switches"], dict):
                raise validation("connector_switches must be an object")
            sets.append("connector_switches=?")
            params.append(dumps(body["connector_switches"]))
        if "connector_configs" in body:
            sets.append("connector_configs=?")
            params.append(dumps(_connector_configs(body["connector_configs"])))
        if sets:
            n = await pg.db.execute(
                f"UPDATE chats SET {', '.join(sets)}, updated_at=? WHERE id=?",  # nosec B608
                (*params, now(), chat_id),
            )
            if not n:
                raise not_found("chat")
        return await chat.chat_view(chat_id)

    @r.delete("/chats/{chat_id}")
    async def delete_chat(chat_id: str) -> dict[str, Any]:
        await chat.stop(chat_id)
        if not await pg.db.execute("DELETE FROM chats WHERE id=?", (chat_id,)):
            raise not_found("chat")
        return {"deleted": chat_id}

    @r.post("/chats/{chat_id}/messages", status_code=201)
    async def send(request: Request, chat_id: str, body: dict = Body(...)) -> dict[str, Any]:
        tenant = tenant_of(request)
        return await chat.send(
            chat_id, tenant, str(body.get("text") or ""), body.get("attachments") or []
        )

    @r.get("/chats/{chat_id}/events")
    async def events(request: Request, chat_id: str) -> StreamingResponse:
        await chat.chat_view(chat_id)
        return sse.stream(
            request,
            pg.hub,
            f"chat:{chat_id}",
            lambda: chat.chat_view(chat_id),
            finished=lambda snap: not snap["working"],
            final_events=frozenset({"turn_finished"}),
        )

    @r.post("/chats/{chat_id}/stop")
    async def stop(chat_id: str) -> dict[str, Any]:
        return {"stopped": await chat.stop(chat_id)}

    @r.post("/chats/{chat_id}/tool-calls/{call_id}/retry", status_code=201)
    async def retry(request: Request, chat_id: str, call_id: str) -> dict[str, Any]:
        return await chat.retry_tool_call(chat_id, call_id, tenant_of(request))

    @r.get("/chats/{chat_id}/tools")
    async def tools(request: Request, chat_id: str) -> dict[str, Any]:
        """Connectors this chat may use for the tenant (settings dialog): set up, switch state, the
        tenant's configs and the one picked in this chat (None = the default; a picked config
        that was since deleted reads as None too, as calls fall back to the default), and
        ``health``: ready (a config passed its connection test), failed or untested, as on the
        Connectors page."""
        tenant = tenant_of(request)
        switches = await chat.switches(chat_id)
        picked = await chat.configs(chat_id, tenant)
        records = await asyncio.to_thread(pg.factory().store.list, tenant)
        names: dict[str, list[str]] = {}
        for c in records:
            names.setdefault(c["connector_id"], []).append(c["name"])
        defaults = {c["connector_id"]: c["name"] for c in records if c.get("default")}
        state = await tenant_state(pg, tenant)
        items = []
        for cid in await asyncio.to_thread(pg.catalog.connector_ids):
            s = await asyncio.to_thread(pg.catalog.static_summary, cid)
            configs = names.get(cid, [])
            choice = picked.get(cid)
            items.append(
                {
                    "id": cid,
                    "name": s["name"],
                    "monogram": s["monogram"],
                    "set_up": cid in names,
                    "default_config": defaults.get(cid),
                    "configs": configs,
                    "config": choice if choice in configs else None,
                    "health": _health(state.get(cid)),
                    "enabled": cid in names and switches.get(cid, True),
                }
            )
        return {"tenant": tenant, "transport": chat.transport(), "items": items}

    return r
