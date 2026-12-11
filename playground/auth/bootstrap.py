# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The first admin, from a mounted secret file.

On start, when the database has no users, ``NW_PLAYGROUND_ADMIN_USERNAME`` (default ``admin``) is
created with the password in ``NW_PLAYGROUND_ADMIN_PASSWORD_FILE`` (default
``/run/secrets/nw_playground_admin_password``): a plain password, or a ``scrypt$`` hash made by
``python -m playground.auth hash``. With users present the file is ignored (and can be removed),
except with ``NW_PLAYGROUND_ADMIN_RESET=true``: then that admin's password is reset from the file,
their two-factor cleared (set up again at sign-in) and the account re-enabled, the way back in
when every admin is locked out.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import uuid
from pathlib import Path

from playground.auth import passwords, permissions
from playground.auth.store import AuthStore, _iso, check_password, check_username

logger = logging.getLogger("playground.auth")

USERNAME_ENV = "NW_PLAYGROUND_ADMIN_USERNAME"
PASSWORD_FILE_ENV = "NW_PLAYGROUND_ADMIN_PASSWORD_FILE"  # nosec B105 - env var name
RESET_ENV = "NW_PLAYGROUND_ADMIN_RESET"
DEFAULT_PASSWORD_FILE = Path("/run/secrets/nw_playground_admin_password")  # nosec B105


class BootstrapError(RuntimeError):
    pass


def _password_file() -> Path:
    raw = os.environ.get(PASSWORD_FILE_ENV, "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_PASSWORD_FILE


def _read_password_hash(username: str) -> str:
    path = _password_file()
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise BootstrapError(
            f"No users yet and no admin password at {path}. Mount the first admin's password as a "
            f"secret file and point {PASSWORD_FILE_ENV} at it."
        ) from None
    except OSError as exc:
        raise BootstrapError(f"Can't read the admin password at {path}: {exc.strerror}") from None
    if passwords.is_hash(value):
        return value
    try:
        check_password(value, username)
    except Exception as exc:  # AuthError: say which file is wrong
        raise BootstrapError(f"The admin password in {path} is too weak: {exc}") from None
    return passwords.hash_password(value)


async def ensure_admin(store: AuthStore) -> str | None:
    """Create (or, with the reset flag, reset) the bootstrap admin. Returns what it did."""
    username = check_username(os.environ.get(USERNAME_ENV, "").strip() or "admin")
    reset = os.environ.get(RESET_ENV, "").strip().lower() in ("1", "true", "yes", "on")
    if await store.count_users() and not reset:
        return None
    hashed = await asyncio.to_thread(_read_password_hash, username)

    def apply(c: sqlite3.Connection) -> str:
        stamp = _iso()
        row = c.execute("SELECT id FROM auth_users WHERE username=?", (username,)).fetchone()
        if row is None:
            if c.execute("SELECT 1 FROM auth_users LIMIT 1").fetchone() and not reset:
                return "skipped"
            c.execute(
                "INSERT INTO auth_users (id, username, password_hash, role, disabled,"
                " must_change_password, created_at, updated_at, password_changed_at)"
                " VALUES (?,?,?,?,0,0,?,?,?)",
                (
                    "usr_" + uuid.uuid4().hex[:16],
                    username,
                    hashed,
                    permissions.ADMIN,
                    stamp,
                    stamp,
                    stamp,
                ),
            )
            store._audit(c, "admin.bootstrap", actor="system", target=username)
            return "created"
        c.execute(
            "UPDATE auth_users SET password_hash=?, role=?, disabled=0, must_change_password=0,"
            " totp_secret_enc=NULL, totp_pending_enc=NULL, totp_enabled_at=NULL,"
            " totp_last_step=0, password_changed_at=?, updated_at=? WHERE id=?",
            (hashed, permissions.ADMIN, stamp, stamp, row["id"]),
        )
        c.execute("DELETE FROM auth_recovery_codes WHERE user_id=?", (row["id"],))
        c.execute("DELETE FROM auth_sessions WHERE user_id=?", (row["id"],))
        c.execute("DELETE FROM auth_throttle")
        store._audit(c, "admin.reset", actor="system", target=username)
        return "reset"

    did = await store.db.write(apply)
    if did == "created":
        logger.info("playground: created the first admin %r from %s", username, _password_file())
    elif did == "reset":
        logger.warning(
            "playground: %s is set; reset admin %r from %s. Unset it now.",
            RESET_ENV,
            username,
            _password_file(),
        )
    return did
