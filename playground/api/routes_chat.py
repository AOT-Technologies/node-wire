# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Chat routes: chats, messages (+ SSE), stop, tool-call retry, models and local models."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

from playground.api import models, sse
from playground.api.data import dumps, loads, new_id, now
from playground.api.errors import not_found, validation
from playground.api.state import Playground, tenant_of


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()
    chat = pg.chat

    async def model_options() -> dict[str, Any]:
        options = models.env_models()
        for lm in await pg.db.all("SELECT * FROM local_models ORDER BY name"):
            for m in loads(lm["models"], []):
                options.append(
                    {
                        "id": f"local/{lm['id']}/{m}",
                        "label": f"{lm['name']} · {m}",
                        "provider": "local",
                        "model": m,
                        "note": "Tool calling may be limited on local models.",
                        "source": "local",
                    }
                )
        return {
            "options": options,
            "default": models.default_model(options),
            "providers": models.provider_rows(),
        }

    @r.get("/models")
    async def list_models() -> dict[str, Any]:
        out = await model_options()
        out["local_models"] = [
            {
                "id": x["id"],
                "name": x["name"],
                "endpoint": x["endpoint"],
                "models": loads(x["models"], []),
            }
            for x in await pg.db.all("SELECT * FROM local_models ORDER BY name")
        ]
        return out

    @r.post("/local-models/discover")
    async def discover(body: dict = Body(...)) -> dict[str, Any]:
        return await discover_ollama(str(body.get("endpoint") or ""))

    @r.post("/local-models", status_code=201)
    async def add_local_model(body: dict = Body(...)) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        endpoint = str(body.get("endpoint") or "").strip()
        if not name or not endpoint:
            raise validation("name and endpoint are required")
        found = await discover_ollama(endpoint)
        if found["error"]:
            raise validation(found["error"])
        lm_id = new_id("lm")
        try:
            await pg.db.execute(
                "INSERT INTO local_models (id, name, endpoint, models, created_at) VALUES (?,?,?,?,?)",
                (lm_id, name[:60], found["base_url"], dumps(found["models"]), now()),
            )
        except Exception:  # sqlite3.IntegrityError: name taken
            raise validation(f"A local model named {name} already exists") from None
        return {"id": lm_id, "name": name, "endpoint": found["base_url"], "models": found["models"]}

    @r.delete("/local-models/{lm_id}")
    async def delete_local_model(lm_id: str) -> dict[str, Any]:
        if not await pg.db.execute("DELETE FROM local_models WHERE id=?", (lm_id,)):
            raise not_found("local model")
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
            sets.append("model=?")
            params.append(body["model"])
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


async def discover_ollama(endpoint: str) -> dict[str, Any]:
    """Model tags from an Ollama server. The configured Ollama (``OLLAMA_BASE_URL``, default
    local) is trusted; any other URL goes through the SSRF guard like every outbound call."""
    import os

    import httpx

    from agents.llm_factory import (
        normalize_openai_compatible_base_url,
        ollama_origin_from_base_url,
        resolve_ollama_base_url,
    )
    from node_wire_runtime.http_safety import assert_safe_destination

    try:
        base = normalize_openai_compatible_base_url(endpoint or resolve_ollama_base_url())
        origin = ollama_origin_from_base_url(base)
    except ValueError:
        return {"models": [], "base_url": None, "error": "Invalid URL. Use http or https."}
    configured = ollama_origin_from_base_url(
        resolve_ollama_base_url(os.environ.get("OLLAMA_BASE_URL") or None)
    )
    if origin.rstrip("/") != configured.rstrip("/"):
        try:
            await assert_safe_destination(f"{origin}/api/tags")
        except Exception:  # noqa: BLE001 - SsrfBlockedError
            return {
                "models": [],
                "base_url": None,
                "error": "Blocked destination: only public hosts, or the server's OLLAMA_BASE_URL.",
            }
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{origin.rstrip('/')}/api/tags")
            resp.raise_for_status()
            payload = resp.json()
    except Exception:  # noqa: BLE001
        return {
            "models": [],
            "base_url": base,
            "error": "Couldn't reach it. Check the URL and that Ollama is running.",
        }
    names = sorted(
        str(m.get("name")).strip()
        for m in payload.get("models") or []
        if isinstance(m, dict) and m.get("name")
    )
    return {
        "models": names,
        "base_url": base,
        "error": None if names else "No models found on that server.",
    }
