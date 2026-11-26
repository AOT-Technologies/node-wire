# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Chat routes: chats, messages (+ SSE), stop, tool-call retry, and model connections."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

from playground.api import models, sse, vault
from playground.api.data import dumps, new_id, now
from playground.api.errors import not_found, validation
from playground.api.state import Playground, tenant_of


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()
    chat = pg.chat

    async def connections() -> list[Any]:
        return await pg.db.all("SELECT * FROM local_models ORDER BY name")

    async def model_options() -> dict[str, Any]:
        rows = await connections()
        options = models.options(rows)
        return {
            "options": options,
            "default": options[0]["id"] if options else None,
            "kinds": models.PROVIDERS,
            "local_models": [models.connection_view(x) for x in rows],
        }

    async def connection_ids() -> set[str]:
        return {x["id"] for x in await pg.db.all("SELECT id FROM local_models")}

    @r.get("/models")
    async def list_models() -> dict[str, Any]:
        return await model_options()

    @r.post("/local-models/discover")
    async def discover(body: dict = Body(...)) -> dict[str, Any]:
        """Try a connection before saving it: the provider's model list for this key."""
        return await models.discover(
            str(body.get("kind") or "ollama"),
            str(body.get("endpoint") or ""),
            str(body.get("api_key") or ""),
        )

    @r.post("/local-models", status_code=201)
    async def add_connection(body: dict = Body(...)) -> dict[str, Any]:
        """Add a model connection. The API key is encrypted before it is stored."""
        kind = str(body.get("kind") or "ollama")
        name = str(body.get("name") or "").strip()
        endpoint = str(body.get("endpoint") or "").strip()
        api_key = str(body.get("api_key") or "")
        if kind not in models.KINDS:
            raise validation(f"Unknown provider {kind}")
        if not name:
            raise validation("name is required")
        if kind == "ollama" and not endpoint:
            raise validation("endpoint is required")
        found = await models.discover(kind, endpoint, api_key)
        if found["error"]:
            raise validation(found["error"])
        enc = vault.encrypt(api_key.strip()) if api_key.strip() else None
        lm_id = new_id("lm")
        try:
            await pg.db.execute(
                "INSERT INTO local_models (id, name, kind, endpoint, models, api_key_enc, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (lm_id, name[:60], kind, found["base_url"], dumps(found["models"]), enc, now()),
            )
        except Exception:  # sqlite3.IntegrityError: name taken
            raise validation(f"A model connection named {name} already exists") from None
        row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (lm_id,))
        return models.connection_view(row)

    @r.post("/local-models/{lm_id}/refresh")
    async def refresh_connection(lm_id: str, body: dict = Body(default={})) -> dict[str, Any]:
        """Re-read the provider's model list; a new ``api_key`` replaces the saved one."""
        row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (lm_id,))
        if row is None:
            raise not_found("model connection")
        new_key = str(body.get("api_key") or "").strip()
        try:
            key = new_key or (vault.decrypt(row["api_key_enc"]) if row["api_key_enc"] else "")
        except ValueError as exc:
            raise validation(str(exc)) from None
        found = await models.discover(row["kind"], row["endpoint"], key)
        if found["error"]:
            raise validation(found["error"])
        enc = vault.encrypt(new_key) if new_key else row["api_key_enc"]
        await pg.db.execute(
            "UPDATE local_models SET models=?, api_key_enc=? WHERE id=?",
            (dumps(found["models"]), enc, lm_id),
        )
        row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (lm_id,))
        return models.connection_view(row)

    @r.delete("/local-models/{lm_id}")
    async def delete_local_model(lm_id: str) -> dict[str, Any]:
        if not await pg.db.execute("DELETE FROM local_models WHERE id=?", (lm_id,)):
            raise not_found("model connection")
        return {"deleted": lm_id}

    @r.get("/chats")
    async def list_chats() -> dict[str, Any]:
        rows = await pg.db.all(
            "SELECT id, title, model, updated_at, created_at FROM chats ORDER BY updated_at DESC"
        )
        return {"items": [{**x, "working": chat.busy(x["id"])} for x in rows]}

    @r.post("/chats", status_code=201)
    async def create_chat(body: dict = Body(default={})) -> dict[str, Any]:
        opts = await model_options()
        model = body.get("model") or opts["default"]
        if body.get("model"):
            problem = models.check_model_id(str(model), await connection_ids())
            if problem:
                raise validation(problem)
        chat_id, stamp = new_id("chat"), now()
        await pg.db.execute(
            "INSERT INTO chats (id, title, model, connector_switches, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (chat_id, "New chat", model, dumps(body.get("connector_switches") or {}), stamp, stamp),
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
            problem = models.check_model_id(model_id, await connection_ids())
            if problem:
                raise validation(problem)
            sets.append("model=?")
            params.append(model_id)
        if "connector_switches" in body:
            if not isinstance(body["connector_switches"], dict):
                raise validation("connector_switches must be an object")
            sets.append("connector_switches=?")
            params.append(dumps(body["connector_switches"]))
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
        """Connectors this chat may use for the tenant (settings dialog): set up + switch state."""
        tenant = tenant_of(request)
        view = await chat.chat_view(chat_id)
        switches = view["connector_switches"]
        records = await asyncio.to_thread(pg.factory().store.list, tenant)
        configured = {c["connector_id"] for c in records}
        defaults = {c["connector_id"]: c["name"] for c in records if c.get("default")}
        items = []
        for cid in await asyncio.to_thread(pg.catalog.connector_ids):
            s = await asyncio.to_thread(pg.catalog.static_summary, cid)
            items.append(
                {
                    "id": cid,
                    "name": s["name"],
                    "monogram": s["monogram"],
                    "set_up": cid in configured,
                    "default_config": defaults.get(cid),
                    "enabled": cid in configured and switches.get(cid, True),
                }
            )
        return {"tenant": tenant, "transport": chat.transport(), "items": items}

    return r
