# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""AI models routes: the providers every agent shares (Chat, circuit LLM steps, Build with AI).

``GET /models`` is the one read the browser's model pickers use; the provider routes keep the
``/local-models`` paths so existing clients keep working.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from playground.api import models, vault
from playground.api.data import dumps, now
from playground.api.errors import not_found, validation
from playground.api.state import Playground

MAX_MODEL_ID = 200


async def claude_models(pg: Playground) -> list[str]:
    """The Claude Code models turned on (every built-in one until the user changes it)."""
    from playground.api.data import loads

    row = await pg.db.one("SELECT models FROM cli_connections WHERE id=?", (models.CLAUDE_CLI,))
    return loads(row["models"], []) if row else list(models.CLAUDE_CATALOG)


async def claude_view(pg: Playground) -> dict[str, Any]:
    from playground.engine import llm

    row = await pg.db.one("SELECT * FROM cli_connections WHERE id=?", (models.CLAUDE_CLI,))
    binary = llm.claude_bin()
    version = await llm.claude_version(binary) if binary else None
    return models.cli_view(row, binary=binary, version=version)


async def _save_cli(pg: Playground, **fields: Any) -> None:
    """Upsert the Claude Code row, starting from the defaults."""
    from playground.api.data import dumps

    await pg.db.execute(
        "INSERT OR IGNORE INTO cli_connections (id, models) VALUES (?, ?)",
        (models.CLAUDE_CLI, dumps(models.CLAUDE_CATALOG)),
    )
    sets = ", ".join(f"{k}=?" for k in fields)
    await pg.db.execute(
        f"UPDATE cli_connections SET {sets} WHERE id=?",  # nosec B608 - fixed column names
        (*fields.values(), models.CLAUDE_CLI),
    )


async def provider_rows(pg: Playground) -> dict[str, Any]:
    """Provider id → row, for :func:`models.check_model_id`."""
    return {r["id"]: r for r in await pg.db.all("SELECT * FROM local_models")}


async def check_model(pg: Playground, model_id: str, **kw: bool) -> str | None:
    return models.check_model_id(
        model_id, await provider_rows(pg), claude_models=await claude_models(pg), **kw
    )


async def resolve_provider(pg: Playground, model_id: str) -> Any:
    """The provider behind a model id: ``local/<provider>/<model>`` (key decrypted here only) or
    ``claude/<model>`` (Claude Code on this server, behind the same ``chat_with_tools`` contract).

    Raises a validation error when the provider was removed or the model is turned off.
    """
    problem = await check_model(pg, model_id, allow_claude=True)
    if problem:
        raise validation(problem)
    cli = models.claude_cli_model(model_id)
    if cli:
        from playground.engine import llm
        from playground.engine.claude_chat import ClaudeCodeProvider

        if llm.claude_bin() is None:
            raise validation(
                "Claude Code isn't installed on the server (put `claude` on PATH or set "
                "NW_CLAUDE_BIN). Pick a model from a provider."
            )
        return ClaudeCodeProvider(cli)
    pid, model = models.split_local(model_id) or ("", "")
    row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (pid,))
    try:
        return models.build_provider(row, model)
    except ValueError as exc:
        raise validation(str(exc)) from None


def build_router(pg: Playground) -> APIRouter:
    r = APIRouter()

    async def one(pid: str) -> Any:
        row = await pg.db.one("SELECT * FROM local_models WHERE id=?", (pid,))
        if row is None:
            raise not_found("provider")
        return row

    @r.get("/models")
    async def list_models() -> dict[str, Any]:
        rows = await pg.db.all("SELECT * FROM local_models ORDER BY name")
        claude = await claude_view(pg)
        options = models.options(rows, claude["models"] if claude["installed"] else [])
        return {
            "options": options,
            "default": options[0]["id"] if options else None,
            "kinds": models.PROVIDERS,
            "local_models": [models.connection_view(x) for x in rows],
            # Claude Code: the CLI on this server, with its own login (no API key).
            "cli": [claude],
            "claude": [
                {"id": f"claude/{m}", "label": models.claude_label(m)} for m in claude["models"]
            ],
            "claude_available": claude["installed"],
        }

    @r.post("/cli/claude/test")
    async def test_claude() -> dict[str, Any]:
        """Check Claude Code's login with one tiny prompt (no tools); saves the result."""
        from playground.engine import llm

        problem = await llm.check_login()
        await _save_cli(pg, status="fail" if problem else "ok", detail=problem, checked_at=now())
        return {**await claude_view(pg), "error": problem}

    @r.patch("/cli/claude")
    async def set_claude_models(body: dict = Body(...)) -> dict[str, Any]:
        """Which Claude models the pickers offer: built-in aliases or full model ids."""
        raw = body.get("models")
        if not isinstance(raw, list):
            raise validation("models must be a list of model ids")
        out: list[str] = []
        for m in raw:
            mid = str(m or "").strip()
            if not mid or any(ch.isspace() for ch in mid) or "/" in mid or len(mid) > MAX_MODEL_ID:
                raise validation("Model ids can't be empty or contain spaces or slashes.")
            if mid not in out:
                out.append(mid)
        await _save_cli(pg, models=dumps(out))
        return await claude_view(pg)

    @r.post("/local-models/discover")
    async def discover(body: dict = Body(...)) -> dict[str, Any]:
        """Try a provider before saving it: the service's model list for these credentials."""
        return await models.discover(
            str(body.get("kind") or "ollama"),
            str(body.get("endpoint") or ""),
            str(body.get("api_key") or ""),
        )

    @r.post("/local-models", status_code=201)
    async def add_provider(body: dict = Body(...)) -> dict[str, Any]:
        """Test the credentials, then save the provider (key encrypted) with a few models on."""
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
        rows = await pg.db.all("SELECT id, name FROM local_models")
        if any(x["name"] == name[:60] for x in rows):
            raise validation(f"There's already a provider called {name}.")
        found = await models.discover(kind, endpoint, api_key)
        if found["error"]:
            raise validation(found["error"])
        pid = models.provider_id_for(name, {x["id"] for x in rows})
        catalog = found["models"]
        enc = vault.encrypt(api_key.strip()) if api_key.strip() else None
        stamp = now()
        try:
            await pg.db.execute(
                "INSERT INTO local_models (id, name, kind, endpoint, models, catalog, status,"
                " checked_at, api_key_enc, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    name[:60],
                    kind,
                    found["base_url"],
                    dumps(models.default_enabled(kind, catalog)),
                    dumps(catalog),
                    "ok",
                    stamp,
                    enc,
                    stamp,
                ),
            )
        except Exception:  # sqlite3.IntegrityError: a concurrent add took the name
            raise validation(f"There's already a provider called {name}.") from None
        return models.connection_view(await one(pid))

    @r.post("/local-models/{pid}/refresh")
    async def test_provider(pid: str, body: dict = Body(default={})) -> dict[str, Any]:
        """Test the connection and re-read what the service serves.

        With a new ``api_key`` and/or ``endpoint`` (editing credentials) a failed test changes
        nothing and answers 400. Without, the result is saved as the provider's status and the
        reason comes back in ``error``.
        """
        row = await one(pid)
        new_key = str(body.get("api_key") or "").strip()
        new_endpoint = str(body.get("endpoint") or "").strip()
        editing = bool(new_key or new_endpoint)
        meta = models.KINDS.get(row["kind"]) or {}
        if new_endpoint and not meta.get("editable"):
            raise validation(f"The {meta.get('label', row['kind'])} endpoint can't change.")
        try:
            key = new_key or (vault.decrypt(row["api_key_enc"]) if row["api_key_enc"] else "")
        except ValueError as exc:
            raise validation(str(exc)) from None
        found = await models.discover(row["kind"], new_endpoint or row["endpoint"], key)
        stamp = now()
        if found["error"]:
            if editing:
                raise validation(found["error"])
            await pg.db.execute(
                "UPDATE local_models SET status='fail', checked_at=? WHERE id=?", (stamp, pid)
            )
            return {**models.connection_view(await one(pid)), "error": found["error"]}
        enc = vault.encrypt(new_key) if new_key else row["api_key_enc"]
        await pg.db.execute(
            "UPDATE local_models SET catalog=?, endpoint=?, api_key_enc=?, status='ok',"
            " checked_at=? WHERE id=?",
            (dumps(found["models"]), found["base_url"] or row["endpoint"], enc, stamp, pid),
        )
        return {**models.connection_view(await one(pid)), "error": None}

    @r.patch("/local-models/{pid}")
    async def set_models(pid: str, body: dict = Body(...)) -> dict[str, Any]:
        """Which models the pickers offer (``models``): any listed model or a typed model id."""
        await one(pid)
        raw = body.get("models")
        if not isinstance(raw, list):
            raise validation("models must be a list of model ids")
        out: list[str] = []
        for m in raw:
            mid = str(m or "").strip()
            if not mid or any(ch.isspace() for ch in mid) or len(mid) > MAX_MODEL_ID:
                raise validation("Model ids can't be empty or contain spaces.")
            if mid not in out:
                out.append(mid)
        await pg.db.execute("UPDATE local_models SET models=? WHERE id=?", (dumps(out), pid))
        return models.connection_view(await one(pid))

    @r.delete("/local-models/{pid}")
    async def delete_provider(pid: str) -> dict[str, Any]:
        if not await pg.db.execute("DELETE FROM local_models WHERE id=?", (pid,)):
            raise not_found("provider")
        return {"deleted": pid}

    return r
