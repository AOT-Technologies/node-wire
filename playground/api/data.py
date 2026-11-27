# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground state in SQLite: one module, one writer thread, numbered migrations.

Writes run on a single dedicated thread (the event loop never blocks on SQLite and writes
never contend); reads open their own WAL connection per thread. Plain SQL, no ORM.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")

PLAYGROUND_DIR = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = PLAYGROUND_DIR / "migrations"


class DatabaseTooNew(RuntimeError):
    """The database was written by a newer playground than this checkout."""


def data_dir() -> Path:
    raw = os.environ.get("NW_PLAYGROUND_DATA_DIR", "").strip()
    return Path(raw).expanduser().resolve() if raw else PLAYGROUND_DIR / ".data"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)


def loads(value: str | None, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    return json.loads(value)


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def _migrations() -> list[tuple[int, Path]]:
    found = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        head = path.name.split("_", 1)[0]
        if head.isdigit():
            found.append((int(head), path))
    return found


def code_schema_version() -> int:
    return max((n for n, _ in _migrations()), default=0)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


class Database:
    """SQLite access for the playground. ``write``/``read`` are the async entry points."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir()
        self.path = self.root / "playground.db"
        self.jobs_dir = self.root / "jobs"
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nw-playground-db")
        self._wconn: sqlite3.Connection | None = None
        self._local = threading.local()
        self._opened = False

    # ---- lifecycle -------------------------------------------------------------------
    def open(self) -> None:
        """Create the folder, migrate, and refuse a database newer than the code."""
        if self._opened:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._writer.submit(self._open_writer).result()
        self._opened = True

    def _open_writer(self) -> None:
        conn = _connect(self.path)
        conn.execute("PRAGMA journal_mode = WAL")
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        latest = code_schema_version()
        if current > latest:
            conn.close()
            raise DatabaseTooNew(
                f"{self.path} is at schema version {current}, but this playground only knows "
                f"{latest}. Update your checkout, or point NW_PLAYGROUND_DATA_DIR elsewhere."
            )
        for number, path in _migrations():
            if number <= current:
                continue
            conn.execute("BEGIN")
            try:
                for statement in _split_sql(path.read_text(encoding="utf-8")):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._wconn = conn

    def close(self) -> None:
        if self._wconn is not None:
            self._writer.submit(self._wconn.close).result()
            self._wconn = None
        self._writer.shutdown(wait=True)
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
        self._opened = False

    def schema_version(self) -> int:
        return int(self.read_sync(lambda c: c.execute("PRAGMA user_version").fetchone()[0]))

    # ---- access ----------------------------------------------------------------------
    def _reader(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = _connect(self.path)
            conn.execute("PRAGMA query_only = ON")
            self._local.conn = conn
        return conn

    def write_sync(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        def run() -> T:
            assert self._wconn is not None, "database not open"
            conn = self._wconn
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(conn)
                conn.execute("COMMIT")
                return result
            except BaseException:
                conn.execute("ROLLBACK")
                raise

        return self._writer.submit(run).result()

    def read_sync(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        return fn(self._reader())

    async def write(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        return await asyncio.to_thread(self.write_sync, fn)

    async def read(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        return await asyncio.to_thread(self.read_sync, fn)

    # ---- helpers ---------------------------------------------------------------------
    async def one(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        row = await self.read(lambda c: c.execute(sql, tuple(params)).fetchone())
        return dict(row) if row is not None else None

    async def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        rows = await self.read(lambda c: c.execute(sql, tuple(params)).fetchall())
        return [dict(r) for r in rows]

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        return await self.write(lambda c: c.execute(sql, tuple(params)).rowcount)

    def job_folder(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    # ---- startup housekeeping ----------------------------------------------------------
    def mark_interrupted(self) -> int:
        """Runs (and chat turns, builds) left running by a previous process are failed."""

        def fix(c: sqlite3.Connection) -> int:
            stamp = now()
            n = c.execute(
                "UPDATE runs SET status='failed', message='interrupted: the server stopped', "
                "finished_at=? WHERE status='running'",
                (stamp,),
            ).rowcount
            c.execute(
                "UPDATE run_steps SET status='not_run', note='interrupted: the server stopped' "
                "WHERE status IN ('running','waiting') AND run_id IN "
                "(SELECT id FROM runs WHERE status != 'running')"
            )
            c.execute(
                "UPDATE chat_messages SET status='stopped' WHERE status='working'",
            )
            c.execute(
                "UPDATE chat_tool_calls SET status='failed', "
                'error=\'{"code":"INTERRUPTED","category":"FATAL",'
                '"message":"interrupted: the server stopped"}\' WHERE status=\'running\''
            )
            c.execute(
                "UPDATE build_jobs SET status='failed', finished_at=?, "
                "state=json_set(state, '$.error', 'Interrupted: the server stopped. Retry the step.')"
                " WHERE status='running'",
                (stamp,),
            )
            return int(n)

        return self.write_sync(fix)

    def prune(self) -> dict[str, int]:
        """Retention: latest N runs per circuit (plus runs a kept retry links to), and
        finished build jobs older than D days (row + folder)."""
        keep_runs = _env_int("NW_PLAYGROUND_KEEP_RUNS", 50)
        keep_days = _env_int("NW_PLAYGROUND_KEEP_JOB_DAYS", 30)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()

        def prune(c: sqlite3.Connection) -> tuple[int, list[str]]:
            removed = c.execute(
                """
                DELETE FROM runs WHERE status != 'running' AND id IN (
                  SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (PARTITION BY circuit_id ORDER BY number DESC) rn
                    FROM runs
                  ) WHERE rn > ?
                ) AND id NOT IN (
                  SELECT retry_of FROM (
                    SELECT retry_of, ROW_NUMBER() OVER (PARTITION BY circuit_id ORDER BY number DESC) rn
                    FROM runs WHERE retry_of IS NOT NULL
                  ) WHERE rn <= ?
                )
                """,
                (keep_runs, keep_runs),
            ).rowcount
            old = [
                r[0]
                for r in c.execute(
                    "SELECT id FROM build_jobs WHERE status NOT IN ('running') "
                    "AND COALESCE(finished_at, updated_at) < ?",
                    (cutoff,),
                ).fetchall()
            ]
            for job_id in old:
                c.execute("DELETE FROM build_jobs WHERE id=?", (job_id,))
            return int(removed), old

        removed, jobs = self.write_sync(prune)
        for job_id in jobs:
            shutil.rmtree(self.job_folder(job_id), ignore_errors=True)
        return {"runs": removed, "jobs": len(jobs)}


def _split_sql(script: str) -> list[str]:
    """Split a migration into statements (``sqlite3.complete_statement`` decides the ends)."""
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
