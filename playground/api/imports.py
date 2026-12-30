# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Import a connector someone exported (``nw export``): preview, install, undo, and keep it.

An import is a build job (kind ``import``): it shares the build slot, log, Cancel and edit record.
The work is ``nw import`` in a child process, then the same hot-load as Publish.

Deployed, connector files live in the container image and ``NW_ALLOWED_CONNECTORS`` comes from the
start script, so neither outlives the container. Each imported file is therefore also kept in the
data folder and put back when the server starts (:func:`restore_saved`). A connector published from
a build is exported and kept the same way (:func:`keep_published`).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any

from nw_cli.bundle import (
    MAX_ZIP,
    BundleError,
    Inspected,
    allow_in_env,
    export_connector,
    import_connector,
    inspect_bundle,
)

from node_wire_runtime.log_sanitization import single_line
from playground import mode
from playground.api import build_flow
from playground.api.build_cmds import uv_argv
from playground.api.data import data_dir, dumps, new_id, now
from playground.api.errors import validation
from playground.api.jobs import (
    REPO,
    WIRED_FILES,
    EditLog,
    connector_dirs,
    revert,
    snapshot_after,
    snapshot_before,
)

logger = logging.getLogger("playground.imports")

TIMEOUT = 10 * 60.0
# Restoring holds up the server's start, and kubernetes.yaml's liveness probe gives up after about
# 90 s. A connector takes 5 to 8 s on one CPU.
RESTORE_EACH = 30.0
RESTORE_ALL = 45.0


def _bundle(svc: Any, job_id: str) -> Path:
    return svc.folder(job_id) / "connector.zip"


def _dirs(cid: str) -> list[str]:
    return connector_dirs(cid)[:2]  # the package and the source; an import writes no others


async def create(svc: Any, body: dict[str, Any]) -> dict[str, Any]:
    """Check the uploaded file and show what is in it. Runs none of its code, changes nothing."""
    raw = str(body.get("content_b64") or "")
    if len(raw) > MAX_ZIP * 4 // 3 + 4:
        raise validation(f"Connector files are limited to {MAX_ZIP // 1024**2} MB.")
    try:
        data = base64.b64decode(raw, validate=True)
    except ValueError:
        raise validation("content_b64 isn't valid base64") from None
    info = await _inspect(data)
    job_id, stamp = new_id("build"), now()
    folder = svc.folder(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    _bundle(svc, job_id).write_bytes(data)
    await svc.pg.db.execute(
        "INSERT INTO build_jobs (id, kind, connector_id, stage, status, folder, touched, state,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            job_id,
            "import",
            info.connector_id,
            "preview",
            build_flow.IDLE,
            str(folder),
            "[]",
            dumps({"bundle": info.view(), "publish": None, "error": None, "edits": {}}),
            stamp,
            stamp,
        ),
    )
    return svc.view(await svc.load(job_id))


async def _inspect(data: bytes) -> Inspected:
    try:
        return await asyncio.to_thread(inspect_bundle, REPO, data)
    except BundleError as exc:
        raise validation(f"Can't import this file: {exc}") from None


async def _job(svc: Any, job_id: str) -> dict[str, Any]:
    job = await svc.load(job_id)
    if job["kind"] != "import":
        raise validation("This build isn't an import.")
    return job


async def install(svc: Any, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
    job = await _job(svc, job_id)
    svc._guard(job, "install")
    # Again, not from the preview: the checkout may have changed since.
    info = await _inspect(_bundle(svc, job_id).read_bytes())
    job["state"]["bundle"] = info.view()
    if info.problems:
        raise validation(" ".join(info.problems))
    if info.exists and not body.get("replace"):
        raise validation(f"{info.connector_id} already exists. Tick Replace to overwrite it.")
    svc._clear_log(job_id)
    return await svc._launch(job, "install", lambda: _run(svc, job_id, replace=info.exists))


async def _run(svc: Any, job_id: str, *, replace: bool) -> None:
    job = await svc.load(job_id)
    cid = job["connector_id"]
    edits = EditLog()
    await asyncio.to_thread(
        snapshot_before,
        edits,
        svc.folder(job_id) / "backup",
        list(WIRED_FILES),
        _dirs(cid),
        replace=replace,
    )
    job["state"]["edits"] = edits.as_dict()
    await svc.save(job)  # recorded before it runs, so Discard cleans up even a crash
    argv = uv_argv("nw", "import", str(_bundle(svc, job_id)), "--yes")
    svc._note(job_id, "$ uv run nw import connector.zip --yes" + (" --force" if replace else ""))
    code = await svc.run_cmd(
        job_id,
        argv + (["--force"] if replace else []),
        cwd=REPO,
        log_file=svc.folder(job_id) / "log.txt",
        on_line=svc._log(job_id),
        timeout=TIMEOUT,
    )
    if code != 0 or job_id in svc._cancelling:
        await _undo(svc, job_id)
        await svc._finish_step(
            job_id, ok=False, error="The import failed and nothing was changed. The log shows why."
        )
        return
    job = await svc.load(job_id)
    await asyncio.to_thread(snapshot_after, edits)
    job["state"]["edits"] = edits.as_dict()
    job["touched"] = edits.touched()
    await svc.save(job)

    from playground.api.builds import hot_load

    factory = svc.pg.factory()
    try:
        await asyncio.to_thread(hot_load, factory, cid)
    except Exception as exc:  # noqa: BLE001 - any failure to load undoes the import
        logger.exception("import: %s didn't load", single_line(cid))
        await _undo(svc, job_id)
        if replace:
            with contextlib.suppress(Exception):  # back to the version it replaced
                await asyncio.to_thread(hot_load, factory, cid)
        await svc._finish_step(
            job_id, ok=False, error=f"It didn't load, so the import was undone: {exc}"
        )
        return
    svc.pg.catalog.clear(cid)
    if svc.pg.chat is not None:
        svc.pg.chat.reset_tools()
    allowed = mode.is_deployed() or await asyncio.to_thread(allow_in_env, REPO / ".env", cid)
    note = (
        "Public REST routes and /docs list it after the next restart."
        if allowed
        else f"Add {cid} to NW_ALLOWED_CONNECTORS, or it won't load after a restart."
    )
    try:
        await asyncio.to_thread(_keep, svc, job_id, cid, _bundle(svc, job_id).read_bytes())
    except Exception:  # noqa: BLE001 - as in Publish: it is loaded and works; only the copy is missing
        logger.exception("import: couldn't keep a copy of %s", single_line(cid))
        note = "It couldn't be saved, so it will be gone after a restart. The server log says why."
    job = await svc.load(job_id)
    job["state"]["publish"] = {
        "tenants": [],
        "published_at": now(),
        "restart_note": note,
        "profile_hint": None,
    }
    await svc._finish_step(job, ok=True)


async def _undo(svc: Any, job_id: str) -> None:
    job = await svc.load(job_id)
    await asyncio.to_thread(_settle_swap, job["connector_id"])
    await asyncio.to_thread(revert, EditLog.from_dict(job["state"].get("edits")))
    job["state"]["edits"] = {}
    job["touched"] = []
    await svc.save(job)


def _settle_swap(cid: str) -> None:
    """Finish a folder swap that was killed halfway: put the moved-aside originals back."""
    for rel in _dirs(cid):
        folder = REPO / rel
        shutil.rmtree(folder.with_name(folder.name + ".promoting"), ignore_errors=True)
        old = folder.with_name(folder.name + ".bak")
        if old.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            old.rename(folder)


async def discard(svc: Any, job_id: str) -> dict[str, Any]:
    job = await _job(svc, job_id)
    if job["status"] != build_flow.DISCARDED:
        await svc._stop(job_id, force=True)
        if job["state"].get("edits"):
            await asyncio.to_thread(_settle_swap, job["connector_id"])
    return await svc.discard(job_id)


async def cancel(svc: Any, job_id: str) -> dict[str, Any]:
    await _job(svc, job_id)
    return await svc.cancel(job_id)


# ---- deployed: keep connectors across containers ----------------------------------------


def _saved(cid: str) -> Path:
    return data_dir() / "connectors" / f"{cid}.zip"


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _is_mine(svc: Any, job_id: str, saved: Path) -> bool:
    mine = _bundle(svc, job_id)
    return saved.is_file() and mine.is_file() and saved.read_bytes() == mine.read_bytes()


def _keep(svc: Any, job_id: str, cid: str, data: bytes) -> None:
    if not mode.is_deployed():
        return
    saved = _saved(cid)
    # Another job's copy: Discard puts it back. This job's own (published again) is just replaced.
    if saved.is_file() and not _is_mine(svc, job_id, saved):
        shutil.copy2(saved, svc.folder(job_id) / "previous.zip")
    _write(_bundle(svc, job_id), data)
    _write(saved, data)


def keep_published(svc: Any, job_id: str, cid: str) -> None:
    """Deployed: keep the connector a build just published."""
    if mode.is_deployed():
        _keep(svc, job_id, cid, export_connector(REPO, cid).data)


def forget(svc: Any, job_id: str, cid: str) -> None:
    """Discard: drop this job's kept copy, or put back the one it replaced."""
    saved = _saved(cid)
    if not _is_mine(svc, job_id, saved):
        return
    previous = svc.folder(job_id) / "previous.zip"
    if previous.is_file():
        _write(saved, previous.read_bytes())
    else:
        saved.unlink()


def restore_saved() -> None:
    """Put imported and published connectors back into a new container, before the server loads connectors.

    One that no longer fits (a newer image ships its own, a package is gone), hangs, or is left when
    the time is up is logged and skipped: it never stops the server. The next start tries it again.
    """
    deadline = time.monotonic() + RESTORE_ALL
    for saved in sorted((data_dir() / "connectors").glob("*.zip")):
        try:
            data = saved.read_bytes()
            info = inspect_bundle(REPO, data)
            cid = info.connector_id
            if not (info.exists and _current(info, saved)):
                left = deadline - time.monotonic()
                if left <= 0:
                    logger.error(
                        "playground: no time left to restore connector %s; restart to try again",
                        single_line(cid),
                    )
                    continue
                import_connector(REPO, data, force=info.exists, timeout=min(RESTORE_EACH, left))
                logger.info("playground: restored connector %s", single_line(cid))
            allowed = os.environ.get("NW_ALLOWED_CONNECTORS", "")
            ids = [i.strip() for i in allowed.split(",") if i.strip()]
            if cid not in ids:
                os.environ["NW_ALLOWED_CONNECTORS"] = ",".join([*ids, cid])
        except Exception:  # noqa: BLE001 - see the docstring
            logger.exception("playground: couldn't restore the connector in %s", saved.name)


def _current(info: Inspected, saved: Path) -> bool:
    """The checkout already holds this version, or something newer (rebuilt here, or shipped)."""
    logic = REPO / "src" / f"node_wire_{info.connector_id}" / "logic.py"
    if logic.is_file() and logic.stat().st_mtime > saved.stat().st_mtime:
        return True
    return all(
        (REPO / name).is_file() and (REPO / name).read_bytes() == content
        for name, content in info.files.items()
    )
