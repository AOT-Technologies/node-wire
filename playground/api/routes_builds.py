# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Build routes (CLI, AI and import flows) + SSE."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse, StreamingResponse

from playground.api import imports, sse
from playground.api.errors import validation
from playground.api.state import Playground


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()
    svc = pg.builds

    @r.post("/builds", status_code=201)
    async def create(body: dict = Body(default={})) -> dict[str, Any]:
        return await svc.create(str(body.get("kind") or "cli"), str(body.get("connector_id") or ""))

    @r.get("/builds")
    async def list_builds() -> dict[str, Any]:
        return {"items": await svc.list(), "busy": svc._owner}

    @r.get("/builds/{job_id}")
    async def get(job_id: str) -> dict[str, Any]:
        return svc.view(await svc.load(job_id))

    @r.get("/builds/{job_id}/events")
    async def events(request: Request, job_id: str) -> StreamingResponse:
        await svc.load(job_id)

        async def snap() -> dict[str, Any]:
            return svc.view(await svc.load(job_id))

        return sse.stream(
            request,
            pg.hub,
            f"build:{job_id}",
            snap,
            finished=lambda s: s["status"] in ("discarded",),
            final_events=frozenset(),
        )

    @r.put("/builds/{job_id}/spec")
    async def set_spec(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.set_spec(job_id, body)

    @r.get("/builds/{job_id}/spec")
    async def download_spec(job_id: str) -> FileResponse:
        path = await svc.spec_file(job_id)
        job = await svc.load(job_id)
        name = f"{job['connector_id'] or 'connector'}-openapi{path.suffix}"
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @r.post("/builds/{job_id}/generate")
    async def generate(job_id: str, body: dict = Body(default={})) -> dict[str, Any]:
        return await svc.generate(job_id, body)

    @r.post("/builds/{job_id}/allow-host")
    async def allow_host(job_id: str) -> dict[str, Any]:
        return await svc.allow_host(job_id)

    @r.post("/builds/{job_id}/expose/preview")
    async def expose_preview(job_id: str, body: dict = Body(default={})) -> dict[str, Any]:
        return await svc.expose_preview(job_id, body)

    @r.post("/builds/{job_id}/expose")
    async def expose(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        if body.get("skip"):
            return await svc.skip_expose(job_id)
        return await svc.expose_save(job_id, body)

    @r.post("/builds/{job_id}/test")
    async def test(job_id: str) -> dict[str, Any]:
        return await svc.test(job_id)

    @r.post("/builds/{job_id}/fix")
    async def fix(job_id: str) -> dict[str, Any]:
        return await svc.fix(job_id)

    @r.post("/builds/{job_id}/publish")
    async def publish(job_id: str, body: dict = Body(default={})) -> dict[str, Any]:
        return await svc.publish(job_id, body)

    async def _not_import(job_id: str) -> None:
        # Deployed, only admins import; permissions go by path, so imports have their own.
        if (await svc.load(job_id))["kind"] == "import":
            raise validation("This is an import: use /imports.")

    @r.post("/builds/{job_id}/discard")
    async def discard(job_id: str) -> dict[str, Any]:
        await _not_import(job_id)
        return await svc.discard(job_id)

    @r.post("/builds/{job_id}/cancel")
    async def cancel(job_id: str) -> dict[str, Any]:
        await _not_import(job_id)
        return await svc.cancel(job_id)

    # Import a connector (its view and events are the build routes above)
    @r.post("/imports", status_code=201)
    async def create_import(body: dict = Body(...)) -> dict[str, Any]:
        return await imports.create(svc, body)

    @r.post("/imports/{job_id}/install")
    async def install_import(job_id: str, body: dict = Body(default={})) -> dict[str, Any]:
        return await imports.install(svc, job_id, body)

    @r.post("/imports/{job_id}/cancel")
    async def cancel_import(job_id: str) -> dict[str, Any]:
        return await imports.cancel(svc, job_id)

    @r.post("/imports/{job_id}/discard")
    async def discard_import(job_id: str) -> dict[str, Any]:
        return await imports.discard(svc, job_id)

    # Build with AI
    @r.patch("/builds/{job_id}")
    async def update(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.update_ai(job_id, body)

    @r.post("/builds/{job_id}/resources")
    async def add_resource(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.add_resource(job_id, body)

    @r.delete("/builds/{job_id}/resources/{name}")
    async def remove_resource(job_id: str, name: str) -> dict[str, Any]:
        return await svc.remove_resource(job_id, name)

    @r.post("/builds/{job_id}/links")
    async def add_link(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.add_link(job_id, str(body.get("url") or ""))

    @r.post("/builds/{job_id}/review")
    async def review(job_id: str) -> dict[str, Any]:
        return await svc.review(job_id)

    @r.post("/builds/{job_id}/answers")
    async def answers(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.answers(job_id, body)

    @r.post("/builds/{job_id}/actions")
    async def actions(job_id: str, body: dict = Body(...)) -> dict[str, Any]:
        return await svc.set_actions(job_id, body)

    return r
