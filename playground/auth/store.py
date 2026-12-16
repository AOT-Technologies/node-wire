# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Users, sessions, login throttling and the audit log, in the playground's SQLite database.

The auth package keeps its own schema version (``auth_schema``) and migrations
(``playground/auth/migrations``), so it can move without renumbering the playground's.
Every rule that must hold under concurrency (the last active admin, a unique username) is checked
inside the write transaction that would break it.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from playground.auth import passwords, permissions, totp

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# A session that passed the password but not yet the second factor ('mfa'), or that must set
# two-factor up first ('enroll'), lives only this long and can do nothing else.
MFA_SESSION_SECONDS = 5 * 60
ENROLL_SESSION_SECONDS = 30 * 60
MFA_ATTEMPTS = 5
FULL, MFA, ENROLL = "full", "mfa", "enroll"

SESSION_IDLE_SECONDS = 8 * 3600
SESSION_ABSOLUTE_SECONDS = 7 * 24 * 3600
TOUCH_EVERY_SECONDS = 60

THROTTLE_WINDOW_SECONDS = 15 * 60
LOCK_SECONDS = 15 * 60
# Failures allowed per window before a lock: per (username, IP), per IP, and per username from
# anywhere (high, so a stranger can't lock the admin out, but spraying still stalls).
LIMIT_USER_IP = 10
LIMIT_IP = 30
LIMIT_USER = 100

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{2,63}$")


class AuthError(Exception):
    """A refused auth or admin operation. ``status`` and ``code`` go to the client."""

    def __init__(self, status: int, code: str, message: str, retry_after: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def bad_request(message: str) -> AuthError:
    return AuthError(400, "VALIDATION_ERROR", message)


def conflict(message: str) -> AuthError:
    return AuthError(409, "AUTH_CONFLICT", message)


def not_found() -> AuthError:
    return AuthError(404, "AUTH_USER_NOT_FOUND", "User not found")


@dataclass(frozen=True)
class Principal:
    user_id: str
    username: str
    role: str
    must_change_password: bool
    session_hash: str
    stage: str = FULL
    totp_enabled: bool = False

    @property
    def permissions(self) -> frozenset[str]:
        # A half-open session (second factor pending or not set up) holds no permission.
        return permissions.permissions_of(self.role) if self.stage == FULL else frozenset()

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _split_sql(script: str) -> list[str]:
    statements, buf = [], ""
    for line in script.splitlines(keepends=True):
        if not buf and line.strip().startswith("--"):
            continue
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                statements.append(buf.strip())
            buf = ""
    if buf.strip():
        statements.append(buf.strip())
    return statements


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending auth migrations inside the caller's transaction. Returns the version."""
    conn.execute("CREATE TABLE IF NOT EXISTS auth_schema (version INTEGER NOT NULL)")
    row = conn.execute("SELECT version FROM auth_schema").fetchone()
    current = row[0] if row else 0
    if row is None:
        conn.execute("INSERT INTO auth_schema (version) VALUES (0)")
    found = sorted(
        (int(p.name.split("_", 1)[0]), p)
        for p in MIGRATIONS_DIR.glob("*.sql")
        if p.name.split("_", 1)[0].isdigit()
    )
    latest = max((n for n, _ in found), default=0)
    if current > latest:
        raise RuntimeError(
            f"The auth schema is at version {current}, newer than this playground ({latest})."
        )
    for number, path in found:
        if number > current:
            for statement in _split_sql(path.read_text(encoding="utf-8")):
                conn.execute(statement)
            conn.execute("UPDATE auth_schema SET version=?", (number,))
            current = number
    return current


def user_view(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "disabled": bool(row["disabled"]),
        "must_change_password": bool(row["must_change_password"]),
        "totp_enabled": bool(row["totp_secret_enc"]),
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }


def check_username(username: str) -> str:
    name = username.strip()
    if not USERNAME_RE.match(name):
        raise bad_request(
            "Usernames are 3 to 64 characters: letters, digits, '.', '_', '@' or '-', "
            "starting with a letter or digit."
        )
    return name


def check_role(role: str) -> str:
    if role not in permissions.ROLES:
        raise bad_request(f"Role must be one of: {', '.join(permissions.ROLES)}.")
    return role


def check_password(password: str, username: str) -> None:
    problem = passwords.policy_problem(password, username)
    if problem:
        raise bad_request(problem)


def _active_admins(conn: sqlite3.Connection, excluding: str | None = None) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM auth_users WHERE role=? AND disabled=0 AND id IS NOT ?",
            (permissions.ADMIN, excluding),
        ).fetchone()[0]
    )


class AuthStore:
    """Async access over the playground ``Database`` (``read``/``write`` take a sync function)."""

    def __init__(self, db: Any, *, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.clock = clock

    async def migrate(self) -> int:
        return int(await self.db.write(migrate))

    # ---- audit ---------------------------------------------------------------------------

    @staticmethod
    def _audit(
        conn: sqlite3.Connection,
        action: str,
        *,
        actor: str | None,
        target: str | None = None,
        ip: str | None = None,
        ok: bool = True,
        detail: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO auth_audit (at, actor, action, target, ip, ok, detail)"
            " VALUES (?,?,?,?,?,?,?)",
            (_iso(), actor, action, target, ip, int(ok), detail),
        )

    async def audit(self, action: str, **kw: Any) -> None:
        await self.db.write(lambda c: self._audit(c, action, **kw))

    async def recent_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = await self.db.all(
            "SELECT at, actor, action, target, ip, ok, detail FROM auth_audit"
            " ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        )
        return [{**r, "ok": bool(r["ok"])} for r in rows]

    # ---- users ---------------------------------------------------------------------------

    async def count_users(self) -> int:
        row = await self.db.one("SELECT COUNT(*) AS n FROM auth_users")
        return int(row["n"]) if row else 0

    async def list_users(self) -> list[dict[str, Any]]:
        rows = await self.db.all("SELECT * FROM auth_users ORDER BY username COLLATE NOCASE")
        return [user_view(r) for r in rows]

    async def get_user(self, user_id: str) -> dict[str, Any]:
        row = await self.db.one("SELECT * FROM auth_users WHERE id=?", (user_id,))
        if row is None:
            raise not_found()
        return user_view(row)

    async def create_user(
        self,
        username: str,
        password: str,
        role: str,
        *,
        must_change_password: bool,
        actor: str | None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        import asyncio

        name = check_username(username)
        check_role(role)
        check_password(password, name)
        hashed = await asyncio.to_thread(passwords.hash_password, password)
        user_id = "usr_" + uuid.uuid4().hex[:16]

        def insert(c: sqlite3.Connection) -> None:
            if c.execute("SELECT 1 FROM auth_users WHERE username=?", (name,)).fetchone():
                raise conflict(f"There's already a user called {name}.")
            stamp = _iso()
            c.execute(
                "INSERT INTO auth_users (id, username, password_hash, role, disabled,"
                " must_change_password, created_at, updated_at, password_changed_at)"
                " VALUES (?,?,?,?,0,?,?,?,?)",
                (user_id, name, hashed, role, int(must_change_password), stamp, stamp, stamp),
            )
            self._audit(c, "user.create", actor=actor, target=name, ip=ip, detail=f"role={role}")

        await self.db.write(insert)
        return await self.get_user(user_id)

    async def update_user(
        self,
        user_id: str,
        *,
        actor: Principal,
        role: str | None = None,
        disabled: bool | None = None,
        ip: str | None = None,
    ) -> dict[str, Any]:
        if role is not None:
            check_role(role)

        def update(c: sqlite3.Connection) -> None:
            row = c.execute("SELECT * FROM auth_users WHERE id=?", (user_id,)).fetchone()
            if row is None:
                raise not_found()
            new_role = role if role is not None else row["role"]
            new_disabled = bool(disabled) if disabled is not None else bool(row["disabled"])
            if user_id == actor.user_id and (new_disabled or new_role != row["role"]):
                raise conflict("You can't disable yourself or change your own role.")
            loses_admin = row["role"] == permissions.ADMIN and not row["disabled"]
            loses_admin = loses_admin and (new_disabled or new_role != permissions.ADMIN)
            if loses_admin and _active_admins(c, excluding=user_id) == 0:
                raise conflict("This is the last active admin; add another admin first.")
            c.execute(
                "UPDATE auth_users SET role=?, disabled=?, updated_at=? WHERE id=?",
                (new_role, int(new_disabled), _iso(), user_id),
            )
            if new_disabled or new_role != row["role"]:
                c.execute("DELETE FROM auth_sessions WHERE user_id=?", (user_id,))
            changes = []
            if new_role != row["role"]:
                changes.append(f"role={new_role}")
            if new_disabled != bool(row["disabled"]):
                changes.append("disabled" if new_disabled else "enabled")
            self._audit(
                c,
                "user.update",
                actor=actor.username,
                target=row["username"],
                ip=ip,
                detail=", ".join(changes) or "no change",
            )

        await self.db.write(update)
        return await self.get_user(user_id)

    async def delete_user(self, user_id: str, *, actor: Principal, ip: str | None = None) -> None:
        def delete(c: sqlite3.Connection) -> None:
            row = c.execute("SELECT * FROM auth_users WHERE id=?", (user_id,)).fetchone()
            if row is None:
                raise not_found()
            if user_id == actor.user_id:
                raise conflict("You can't delete yourself.")
            if (
                row["role"] == permissions.ADMIN
                and not row["disabled"]
                and _active_admins(c, excluding=user_id) == 0
            ):
                raise conflict("This is the last active admin; add another admin first.")
            c.execute("DELETE FROM auth_users WHERE id=?", (user_id,))
            self._audit(c, "user.delete", actor=actor.username, target=row["username"], ip=ip)

        await self.db.write(delete)

    async def set_password(
        self,
        user_id: str,
        password: str,
        *,
        must_change_password: bool,
        actor: str | None,
        action: str,
        ip: str | None = None,
        keep_session: str | None = None,
    ) -> None:
        """Replace a password and end the user's sessions (except ``keep_session``, a hash)."""
        import asyncio

        user = await self.get_user(user_id)
        check_password(password, user["username"])
        hashed = await asyncio.to_thread(passwords.hash_password, password)

        def update(c: sqlite3.Connection) -> None:
            stamp = _iso()
            c.execute(
                "UPDATE auth_users SET password_hash=?, must_change_password=?,"
                " password_changed_at=?, updated_at=? WHERE id=?",
                (hashed, int(must_change_password), stamp, stamp, user_id),
            )
            c.execute(
                "DELETE FROM auth_sessions WHERE user_id=? AND id_hash IS NOT ?",
                (user_id, keep_session),
            )
            self._audit(c, action, actor=actor, target=user["username"], ip=ip)

        await self.db.write(update)

    async def check_current_password(
        self, principal: Principal, password: str, *, ip: str | None = None
    ) -> None:
        """Before a password change: the session holder must know the current password.

        Throttled and counted like a sign-in, so a stolen session can't guess the password:
        a wrong one counts against the same limits, and enough of them end the session.
        """
        import asyncio

        keys = self._throttle_keys(principal.username, ip or "")
        attempt = await self.db.write(
            lambda c: self._reserve_attempt(c, keys, principal.session_hash)
        )
        row = await self.db.one(
            "SELECT password_hash FROM auth_users WHERE id=?", (principal.user_id,)
        )
        stored = row["password_hash"] if row else passwords.dummy_hash()
        ok = await asyncio.to_thread(passwords.verify_password, password[:1024], stored)
        if ok and row is not None:
            await self.db.write(lambda c: self._refund_attempt(c, keys, principal.session_hash))
            return

        def fail(c: sqlite3.Connection) -> bool:
            ended = self._end_if_last_attempt(c, principal, attempt)
            self._audit(c, "password.change", actor=principal.username, ip=ip, ok=False)
            return ended

        if await self.db.write(fail):
            raise AuthError(401, "AUTH_REQUIRED", "Too many wrong attempts. Sign in again.")
        raise AuthError(400, "AUTH_INVALID_CREDENTIALS", "The current password is wrong.")

    # ---- login ---------------------------------------------------------------------------

    def _throttle_keys(self, username: str, ip: str) -> list[tuple[str, int]]:
        user = username.strip().lower()[:64]
        return [
            (f"user-ip:{user}|{ip}", LIMIT_USER_IP),
            (f"ip:{ip}", LIMIT_IP),
            (f"user:{user}", LIMIT_USER),
        ]

    # Every password or code check is counted as a failure *before* it is verified, in the same
    # write that checks the locks, and given back if it passes. Checking the locks first and
    # counting afterwards would let a burst of parallel guesses all pass the "not locked" check
    # before any of them was counted.

    def _reserve_attempt(
        self,
        c: sqlite3.Connection,
        keys: list[tuple[str, int]],
        session_hash: str | None = None,
    ) -> int:
        """Inside a write: count one attempt against ``keys`` and, with ``session_hash``, the
        session's own limit. Raises while locked (nothing counted). Returns the session's attempt
        number (0 without a session)."""
        now = self.clock()
        names = [k for k, _ in keys]
        marks = ",".join("?" * len(names))
        until = max(
            (
                r["locked_until"]
                for r in c.execute(
                    f"SELECT locked_until FROM auth_throttle WHERE key IN ({marks})",  # nosec B608
                    names,
                )
            ),
            default=0,
        )
        wait = max(0, int(until - now + 0.999))
        if wait:
            raise AuthError(
                429,
                "AUTH_THROTTLED",
                "Too many failed sign-ins. Try again later.",
                retry_after=wait,
            )
        attempt = 0
        if session_hash is not None:
            row = c.execute(
                "UPDATE auth_sessions SET mfa_failures = mfa_failures + 1"
                " WHERE id_hash=? AND mfa_failures < ? RETURNING mfa_failures",
                (session_hash, MFA_ATTEMPTS),
            ).fetchone()
            if row is None:  # gone, or every attempt it has is already in flight
                raise AuthError(401, "AUTH_REQUIRED", "Too many wrong attempts. Sign in again.")
            attempt = row[0]
        self._record_failure(c, keys)
        return attempt

    def _refund_attempt(
        self,
        c: sqlite3.Connection,
        keys: list[tuple[str, int]],
        session_hash: str | None = None,
    ) -> None:
        """Inside a write: the reserved attempt passed, so it no longer counts as a failure."""
        for key, limit in keys:
            row = c.execute(
                "SELECT failures, locked_until FROM auth_throttle WHERE key=?", (key,)
            ).fetchone()
            if row is None or row["failures"] <= 0:
                continue
            failures = row["failures"] - 1
            c.execute(
                "UPDATE auth_throttle SET failures=?, locked_until=? WHERE key=?",
                (failures, row["locked_until"] if failures >= limit else 0, key),
            )
        if session_hash is not None:
            c.execute(
                "UPDATE auth_sessions SET mfa_failures = MAX(mfa_failures - 1, 0) WHERE id_hash=?",
                (session_hash,),
            )

    def _end_if_last_attempt(
        self, c: sqlite3.Connection, principal: Principal, attempt: int
    ) -> bool:
        """Inside a write: a reserved attempt failed. Ends the session if it was the last one."""
        if attempt >= MFA_ATTEMPTS:
            c.execute("DELETE FROM auth_sessions WHERE id_hash=?", (principal.session_hash,))
            return True
        return False

    def _record_failure(self, c: sqlite3.Connection, keys: list[tuple[str, int]]) -> None:
        now = self.clock()
        for key, limit in keys:
            row = c.execute(
                "SELECT failures, window_start, locked_until FROM auth_throttle WHERE key=?",
                (key,),
            ).fetchone()
            if (
                row is None
                or now - row["window_start"] > THROTTLE_WINDOW_SECONDS
                or 0 < row["locked_until"] <= now  # a lock that has run out starts afresh
            ):
                failures, start = 1, now
            else:
                failures, start = row["failures"] + 1, row["window_start"]
            locked = now + LOCK_SECONDS if failures >= limit else 0
            c.execute(
                "INSERT INTO auth_throttle (key, failures, window_start, locked_until)"
                " VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET failures=excluded.failures,"
                " window_start=excluded.window_start, locked_until=excluded.locked_until",
                (key, failures, start, locked),
            )

    async def login(
        self, username: str, password: str, *, ip: str, user_agent: str = ""
    ) -> tuple[Principal, str]:
        """Check the credentials and open a session. Returns ``(principal, raw token)``.

        Every refusal says the same thing, whether the user exists, is disabled or typed the
        wrong password, and an unknown user costs the same hash as a known one.
        """
        import asyncio

        keys = self._throttle_keys(username, ip)
        try:
            await self.db.write(lambda c: self._reserve_attempt(c, keys))
        except AuthError:
            await self.audit("login", actor=username[:64], ip=ip, ok=False, detail="throttled")
            raise
        row = await self.db.one(
            "SELECT * FROM auth_users WHERE username=?", (username.strip()[:64],)
        )
        stored = row["password_hash"] if row else passwords.dummy_hash()
        ok = await asyncio.to_thread(passwords.verify_password, password[:1024], stored)
        if not ok or row is None or row["disabled"]:
            reason = "disabled" if ok and row is not None else "bad credentials"

            def fail(c: sqlite3.Connection) -> None:  # the attempt is already counted
                self._audit(c, "login", actor=username[:64], ip=ip, ok=False, detail=reason)

            await self.db.write(fail)
            raise AuthError(401, "AUTH_INVALID_CREDENTIALS", "Wrong username or password.")

        token = new_token()
        token_hash = hash_token(token)
        now = self.clock()
        # Made with an older (weaker) cost: re-hash now, while the plain password is at hand.
        upgraded = (
            await asyncio.to_thread(passwords.hash_password, password[:1024])
            if passwords.needs_rehash(row["password_hash"])
            else None
        )
        # The password alone never opens a full session: the code comes next, or, for an
        # account without two-factor yet, setting it up. Only this attempt is given back: the
        # earlier failures stay until the second factor passes, so a known password can't reset
        # them between code guesses.
        stage = MFA if row["totp_secret_enc"] else ENROLL
        lifetime = MFA_SESSION_SECONDS if stage == MFA else ENROLL_SESSION_SECONDS

        def open_session(c: sqlite3.Connection) -> None:
            self._refund_attempt(c, keys)
            if upgraded:
                c.execute(
                    "UPDATE auth_users SET password_hash=? WHERE id=? AND password_hash=?",
                    (upgraded, row["id"], row["password_hash"]),
                )
            c.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
            c.execute(
                "INSERT INTO auth_sessions (id_hash, user_id, created_at, last_seen_at,"
                " expires_at, ip, user_agent, stage) VALUES (?,?,?,?,?,?,?,?)",
                (token_hash, row["id"], now, now, now + lifetime, ip, user_agent[:200], stage),
            )
            self._audit(c, "login.password", actor=row["username"], ip=ip, ok=True, detail=stage)

        await self.db.write(open_session)
        principal = Principal(
            row["id"],
            row["username"],
            row["role"],
            bool(row["must_change_password"]),
            token_hash,
            stage,
            stage == MFA,
        )
        return principal, token

    def _upgrade_session(self, c: sqlite3.Connection, principal: Principal) -> tuple[str, str]:
        """Inside a write: replace the session id and make the session full. ``(token, hash)``."""
        token = new_token()
        token_hash = hash_token(token)
        now = self.clock()
        # The session must still be there, at the stage it was checked in: a wrong guess may
        # have ended it meanwhile, or a parallel request already upgraded it. Raising rolls
        # back the whole write (the code stays unused, the counters stay).
        if not c.execute(
            "UPDATE auth_sessions SET id_hash=?, stage=?, mfa_failures=0, created_at=?,"
            " last_seen_at=?, expires_at=? WHERE id_hash=? AND stage=?",
            (
                token_hash,
                FULL,
                now,
                now,
                now + SESSION_ABSOLUTE_SECONDS,
                principal.session_hash,
                principal.stage,
            ),
        ).rowcount:
            raise AuthError(401, "AUTH_REQUIRED", "Sign in again.")
        c.execute("UPDATE auth_users SET last_login_at=? WHERE id=?", (_iso(), principal.user_id))
        return token, token_hash

    async def rotate_session(self, principal: Principal) -> tuple[Principal, str]:
        """Swap the caller's session id for a fresh one (after a password change)."""
        token = new_token()
        token_hash = hash_token(token)
        await self.db.execute(
            "UPDATE auth_sessions SET id_hash=? WHERE id_hash=?",
            (token_hash, principal.session_hash),
        )
        user = await self.get_user(principal.user_id)
        return (
            Principal(
                principal.user_id,
                user["username"],
                user["role"],
                user["must_change_password"],
                token_hash,
                principal.stage,
                user["totp_enabled"],
            ),
            token,
        )

    async def principal_for(self, token: str) -> Principal | None:
        """The signed-in user for a session cookie, or ``None`` (expired, revoked, disabled)."""
        if not token or len(token) > 128:
            return None
        token_hash = hash_token(token)
        row = await self.db.one(
            "SELECT s.last_seen_at, s.expires_at, s.stage, u.id, u.username, u.role, u.disabled,"
            " u.must_change_password, u.totp_secret_enc IS NOT NULL AS totp_on"
            " FROM auth_sessions s JOIN auth_users u ON u.id = s.user_id WHERE s.id_hash=?",
            (token_hash,),
        )
        now = self.clock()
        if row is None:
            return None
        if (
            row["disabled"]
            or now > row["expires_at"]
            or now - row["last_seen_at"] > SESSION_IDLE_SECONDS
        ):
            await self.db.execute("DELETE FROM auth_sessions WHERE id_hash=?", (token_hash,))
            return None
        if now - row["last_seen_at"] > TOUCH_EVERY_SECONDS:
            await self.db.execute(
                "UPDATE auth_sessions SET last_seen_at=? WHERE id_hash=?", (now, token_hash)
            )
        return Principal(
            row["id"],
            row["username"],
            row["role"],
            bool(row["must_change_password"]),
            token_hash,
            row["stage"],
            bool(row["totp_on"]),
        )

    async def logout(self, principal: Principal, *, ip: str | None = None) -> None:
        def end(c: sqlite3.Connection) -> None:
            c.execute("DELETE FROM auth_sessions WHERE id_hash=?", (principal.session_hash,))
            self._audit(c, "logout", actor=principal.username, ip=ip)

        await self.db.write(end)

    async def active_sessions(self) -> int:
        row = await self.db.one(
            "SELECT COUNT(*) AS n FROM auth_sessions WHERE expires_at > ?", (self.clock(),)
        )
        return int(row["n"]) if row else 0

    # ---- two-factor ----------------------------------------------------------------------

    @staticmethod
    def _totp_context(user_id: str) -> str:
        return f"auth_users:{user_id}:totp"

    def _seal(self, user_id: str, secret: str) -> str:
        from playground import crypto

        return crypto.seal(secret, context=self._totp_context(user_id))

    def _unseal(self, user_id: str, token: str) -> str:
        from playground import crypto

        return crypto.unseal(token, context=self._totp_context(user_id))

    def _store_recovery_codes(self, c: sqlite3.Connection, user_id: str) -> list[str]:
        codes = totp.new_recovery_codes()
        c.execute("DELETE FROM auth_recovery_codes WHERE user_id=?", (user_id,))
        c.executemany(
            "INSERT INTO auth_recovery_codes (user_id, code_hash) VALUES (?, ?)",
            [(user_id, totp.hash_recovery_code(x)) for x in codes],
        )
        return codes

    async def recovery_codes_left(self, user_id: str) -> int:
        row = await self.db.one(
            "SELECT COUNT(*) AS n FROM auth_recovery_codes WHERE user_id=? AND used_at IS NULL",
            (user_id,),
        )
        return int(row["n"]) if row else 0

    async def totp_setup(self, principal: Principal) -> dict[str, str]:
        """A new secret to scan, kept pending until a code from it is confirmed."""
        if principal.totp_enabled:
            raise conflict("Two-factor is already set up. Ask an admin to reset it.")
        secret = totp.new_secret()
        sealed = self._seal(principal.user_id, secret)
        await self.db.execute(
            "UPDATE auth_users SET totp_pending_enc=? WHERE id=?", (sealed, principal.user_id)
        )
        return {"secret": secret, "otpauth_uri": totp.otpauth_uri(secret, principal.username)}

    async def totp_enable(
        self, principal: Principal, code: str, *, ip: str
    ) -> tuple[Principal, str, list[str]]:
        """Confirm the pending secret with a code: two-factor on, recovery codes issued, and
        the (enroll) session becomes a full one with a new id."""
        row = await self.db.one(
            "SELECT totp_pending_enc, totp_secret_enc FROM auth_users WHERE id=?",
            (principal.user_id,),
        )
        if row is None or row["totp_secret_enc"]:
            raise conflict("Two-factor is already set up.")
        if not row["totp_pending_enc"]:
            raise bad_request("Start the setup first.")
        secret = self._unseal(principal.user_id, row["totp_pending_enc"])
        step = totp.match(secret, code, now=self.clock())
        if step is None:
            await self.audit("2fa.enable", actor=principal.username, ip=ip, ok=False)
            raise AuthError(
                400, "AUTH_INVALID_CODE", "That code doesn't match. Check the app and try again."
            )

        def enable(c: sqlite3.Connection) -> tuple[str, str, list[str]]:
            # Atomic: of two enable calls at once, only one sets two-factor up; the other
            # rolls back rather than replacing the recovery codes the first one handed out.
            if not c.execute(
                "UPDATE auth_users SET totp_secret_enc=totp_pending_enc, totp_pending_enc=NULL,"
                " totp_enabled_at=?, totp_last_step=?, updated_at=? WHERE id=? AND"
                " totp_secret_enc IS NULL AND totp_pending_enc IS NOT NULL",
                (_iso(), step, _iso(), principal.user_id),
            ).rowcount:
                raise conflict("Two-factor is already set up.")
            codes = self._store_recovery_codes(c, principal.user_id)
            # Any other session of this user was opened without two-factor: end it.
            c.execute(
                "DELETE FROM auth_sessions WHERE user_id=? AND id_hash != ?",
                (principal.user_id, principal.session_hash),
            )
            token, token_hash = self._upgrade_session(c, principal)
            self._audit(c, "2fa.enable", actor=principal.username, ip=ip)
            self._audit(c, "login", actor=principal.username, ip=ip, detail="two-factor set up")
            return token, token_hash, codes

        token, token_hash, codes = await self.db.write(enable)
        fresh = Principal(
            principal.user_id,
            principal.username,
            principal.role,
            principal.must_change_password,
            token_hash,
            FULL,
            True,
        )
        return fresh, token, codes

    async def totp_verify(
        self, principal: Principal, code: str, *, ip: str
    ) -> tuple[Principal, str]:
        """The second step of sign-in: an authenticator code or an unused recovery code."""
        keys = self._throttle_keys(principal.username, ip)
        row = await self.db.one(
            "SELECT totp_secret_enc, totp_last_step FROM auth_users WHERE id=?",
            (principal.user_id,),
        )
        if row is None or not row["totp_secret_enc"]:
            raise AuthError(401, "AUTH_REQUIRED", "Sign in again.")
        attempt = await self.db.write(
            lambda c: self._reserve_attempt(c, keys, principal.session_hash)
        )
        secret = self._unseal(principal.user_id, row["totp_secret_enc"])
        step = totp.match(secret, code, now=self.clock(), after_step=row["totp_last_step"])
        recovery = (
            totp.hash_recovery_code(code)
            if step is None and totp.looks_like_recovery_code(code)
            else None
        )

        def settle(c: sqlite3.Connection) -> tuple[str, str] | None:
            used = None
            if step is not None:
                # Atomic: two requests with the same code can't both pass.
                if c.execute(
                    "UPDATE auth_users SET totp_last_step=? WHERE id=? AND totp_last_step < ?",
                    (step, principal.user_id, step),
                ).rowcount:
                    used = "code"
            elif recovery is not None:
                if c.execute(
                    "UPDATE auth_recovery_codes SET used_at=? WHERE user_id=? AND code_hash=?"
                    " AND used_at IS NULL",
                    (_iso(), principal.user_id, recovery),
                ).rowcount:
                    used = "recovery code"
            if used is None:  # the attempt is already counted
                self._end_if_last_attempt(c, principal, attempt)
                self._audit(
                    c, "login", actor=principal.username, ip=ip, ok=False, detail="wrong code"
                )
                return None
            # Signed in: this user's counters start over; the per-IP one only gets this
            # attempt back (other users behind the same address may be failing).
            self._refund_attempt(c, [keys[1]])
            c.execute("DELETE FROM auth_throttle WHERE key IN (?, ?)", (keys[0][0], keys[2][0]))
            token, token_hash = self._upgrade_session(c, principal)
            self._audit(c, "login", actor=principal.username, ip=ip, detail=f"with {used}")
            return token, token_hash

        done = await self.db.write(settle)
        if done is None:
            raise AuthError(401, "AUTH_INVALID_CODE", "That code doesn't match.")
        token, token_hash = done
        fresh = Principal(
            principal.user_id,
            principal.username,
            principal.role,
            principal.must_change_password,
            token_hash,
            FULL,
            True,
        )
        return fresh, token

    async def regenerate_recovery_codes(
        self, principal: Principal, code: str, *, ip: str
    ) -> list[str]:
        """New recovery codes (the old ones stop working), confirmed with a current code.

        Throttled and counted like the sign-in code check: a stolen session can't guess its
        way to a fresh set of recovery codes.
        """
        keys = self._throttle_keys(principal.username, ip)
        row = await self.db.one(
            "SELECT totp_secret_enc, totp_last_step FROM auth_users WHERE id=?",
            (principal.user_id,),
        )
        if row is None or not row["totp_secret_enc"]:
            raise bad_request("Two-factor isn't set up.")
        attempt = await self.db.write(
            lambda c: self._reserve_attempt(c, keys, principal.session_hash)
        )
        secret = self._unseal(principal.user_id, row["totp_secret_enc"])
        step = totp.match(secret, code, now=self.clock(), after_step=row["totp_last_step"])

        def regenerate(c: sqlite3.Connection) -> list[str] | bool:
            # Atomic: two requests with the same code can't both pass.
            if (
                step is not None
                and c.execute(
                    "UPDATE auth_users SET totp_last_step=? WHERE id=? AND totp_last_step < ?",
                    (step, principal.user_id, step),
                ).rowcount
            ):
                self._refund_attempt(c, keys, principal.session_hash)
                codes = self._store_recovery_codes(c, principal.user_id)
                self._audit(c, "2fa.recovery_codes", actor=principal.username, ip=ip)
                return codes
            ended = self._end_if_last_attempt(c, principal, attempt)
            self._audit(c, "2fa.recovery_codes", actor=principal.username, ip=ip, ok=False)
            return ended

        result = await self.db.write(regenerate)
        if isinstance(result, list):
            return result
        if result:
            raise AuthError(401, "AUTH_REQUIRED", "Too many wrong codes. Sign in again.")
        raise AuthError(400, "AUTH_INVALID_CODE", "That code doesn't match.")

    async def reset_two_factor(
        self, user_id: str, *, actor: Principal, ip: str | None = None
    ) -> None:
        """Admin: clear a user's two-factor; they set it up again at their next sign-in."""
        if user_id == actor.user_id:
            raise conflict("You can't reset your own two-factor. Ask another admin.")

        def reset(c: sqlite3.Connection) -> None:
            row = c.execute("SELECT username FROM auth_users WHERE id=?", (user_id,)).fetchone()
            if row is None:
                raise not_found()
            c.execute(
                "UPDATE auth_users SET totp_secret_enc=NULL, totp_pending_enc=NULL,"
                " totp_enabled_at=NULL, totp_last_step=0, updated_at=? WHERE id=?",
                (_iso(), user_id),
            )
            c.execute("DELETE FROM auth_recovery_codes WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM auth_sessions WHERE user_id=?", (user_id,))
            self._audit(c, "2fa.reset", actor=actor.username, target=row["username"], ip=ip)

        await self.db.write(reset)
