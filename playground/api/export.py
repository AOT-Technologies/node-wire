# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Admin export: the playground database as one SQL file, with the AI provider keys decrypted.

``POST /playground/api/admin/export`` (deployed only: admins, and the admin's password again).
The file holds plaintext secrets, so the route is audited and never cached.

* A consistent snapshot of the live database (SQLite backup API) is copied first; every change
  below happens on that copy, never on the live data.
* ``local_models.api_key_enc`` is decrypted into ``api_key_plain``. The column is renamed so the
  file can't be loaded back as sealed tokens; this is a one-way export, not a backup to restore.
* Sign-in secrets stay out: sessions, throttling, recovery codes, two-factor secrets and
  password hashes. Tenant connector secrets live outside SQLite and aren't included.
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from playground import mode
from playground.api import vault
from playground.auth import permissions
from playground.auth.middleware import client_ip
from playground.auth.routes import require
from playground.auth.store import AuthError, AuthStore

_CLEARED_TABLES = ("auth_sessions", "auth_throttle", "auth_recovery_codes")
_BLANKED_USER_COLUMNS = ("totp_secret_enc", "totp_pending_enc")


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _dump(snapshot: Path, out: Path) -> int:
    """Decrypt and strip the copy, then write it as SQL. Returns the provider keys left blank."""
    conn = sqlite3.connect(snapshot)
    conn.row_factory = sqlite3.Row
    try:
        tables = _tables(conn)
        blank = 0
        if "local_models" in tables:
            keys = conn.execute(
                "SELECT id, api_key_enc FROM local_models WHERE api_key_enc IS NOT NULL"
            ).fetchall()
            conn.execute("ALTER TABLE local_models RENAME COLUMN api_key_enc TO api_key_plain")
            for row in keys:
                try:
                    plain: str | None = vault.decrypt(row["api_key_enc"], provider_id=row["id"])
                except ValueError:
                    plain, blank = None, blank + 1  # can't be opened with this key: left empty
                conn.execute(
                    "UPDATE local_models SET api_key_plain=? WHERE id=?", (plain, row["id"])
                )
        for table in _CLEARED_TABLES:
            if table in tables:
                conn.execute(f"DELETE FROM {table}")  # nosec B608 - constant names
        if "auth_users" in tables:
            sets = ", ".join(f"{c}=NULL" for c in _BLANKED_USER_COLUMNS)
            conn.execute(f"UPDATE auth_users SET {sets}, password_hash=''")  # nosec B608
        conn.commit()
        with out.open("w", encoding="utf-8", newline="\n") as f:
            f.write(
                "-- node-wire playground export. CONTAINS PLAINTEXT SECRETS (AI provider API\n"
                "-- keys in local_models.api_key_plain). Store it like a password; delete it when done.\n"
                "-- One-way: it is not a backup to restore. Sessions, two-factor secrets and\n"
                "-- password hashes are left out.\n"
            )
            for line in conn.iterdump():
                f.write(line + "\n")
        return blank
    finally:
        conn.close()


def build_router(pg: Any) -> APIRouter:
    r = APIRouter()
    needs_admin = require(permissions.EXPORT_DATA)

    @r.post("/admin/export")
    async def export(request: Request, body: dict = Body(default={})) -> FileResponse:
        # Fails closed: the dump holds plaintext keys, so it needs a signed-in admin, their password
        # and the audit log. A local playground has no sign-in, so it never exports.
        store: AuthStore | None = getattr(request.app.state, "playground_auth", None)
        if not mode.is_deployed() or store is None:
            raise HTTPException(403, "Export is only available on a deployed playground.")
        principal = needs_admin(request)
        ip = client_ip(request.scope)
        password = body.get("password")
        try:
            if not isinstance(password, str) or not password:
                raise AuthError(400, "BAD_REQUEST", "Enter your password to export.")
            await store.check_current_password(principal, password, ip=ip)
        except AuthError:
            await store.audit(
                "admin.export", actor=principal.username, ip=ip, ok=False, detail="password"
            )
            raise
        folder = Path(tempfile.mkdtemp(prefix="nw-export-"))
        try:
            snapshot, out = folder / "snapshot.db", folder / "export.sql"

            def copy(conn: sqlite3.Connection) -> None:
                dest = sqlite3.connect(snapshot)
                try:
                    conn.backup(dest)
                finally:
                    dest.close()

            await pg.db.read(copy)
            blank = await asyncio.to_thread(_dump, snapshot, out)
            snapshot.unlink()
            detail = f"{out.stat().st_size} bytes" + (
                f", {blank} key(s) unreadable" if blank else ""
            )
            # Inside the try: if the audit write fails, nothing is served and the plaintext file goes.
            await store.audit("admin.export", actor=principal.username, ip=ip, detail=detail)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            return FileResponse(
                out,
                media_type="application/sql",
                filename=f"node-wire-export-{stamp}.sql",
                headers={"Cache-Control": "no-store"},
                background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True),
            )
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    return r
