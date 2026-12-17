# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Background subprocesses for build jobs, and the record of what a build changed.

Commands always run from a fixed argv (never a shell string), one at a time, in their own
process group so Cancel kills everything they started. Output is streamed line by line with ANSI
escapes stripped, appended to ``jobs/<id>/log.txt`` and published as ``log_line`` events.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import re
import shutil
import signal
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")
REPO = Path(__file__).resolve().parents[2]


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text)


# What a build subprocess inherits in deployed mode. A build runs a generator and the tests it
# wrote from a user-supplied spec, so it gets the basics to find uv, Python and the network,
# and no server secret: no master-key-derived runtime key, no provider or connector credentials.
_CHILD_ENV_EXACT = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        "VIRTUAL_ENV",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
)
_CHILD_ENV_PREFIXES = ("LC_", "UV_", "XDG_")


def child_base_env() -> dict[str, str]:
    """The environment a build subprocess starts from (before the job's own ``env``)."""
    from playground import mode

    if not mode.is_deployed():
        return dict(os.environ)
    return {
        k: v
        for k, v in os.environ.items()
        if k in _CHILD_ENV_EXACT or k.startswith(_CHILD_ENV_PREFIXES)
    }


class Busy(RuntimeError):
    pass


@dataclass
class Running:
    job_id: str
    proc: asyncio.subprocess.Process
    cancelled: bool = False


class JobRunner:
    """One build subprocess at a time across the playground."""

    def __init__(self) -> None:
        self.current: Running | None = None
        self._lock = asyncio.Lock()

    def busy(self) -> str | None:
        return self.current.job_id if self.current else None

    async def run(
        self,
        job_id: str,
        argv: list[str],
        *,
        cwd: Path,
        log_file: Path,
        on_line: Callable[[str], None],
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        stdin: bytes | None = None,
        on_stdout_line: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> int:
        """Run ``argv``; return its exit code (``-1`` cancelled, ``-2`` timed out)."""
        if self._lock.locked():
            raise Busy("Another build is running. Wait for it or cancel it.")
        async with self._lock:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                env={
                    **child_base_env(),
                    **(env or {}),
                    "NO_COLOR": "1",
                    "TERM": "dumb",
                    "PYTHONUNBUFFERED": "1",
                    # Simplified: a piped Python on Windows writes cp1252, which cannot print
                    # characters like "→" that generator output holds; the pump reads UTF-8.
                    "PYTHONUTF8": "1",
                },
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                # Simplified: the default 64 KiB line limit breaks on one JSON line (971 actions
                # are ~180 KB); 4 MiB covers ~20,000 actions and still bounds a runaway line.
                limit=4 * 1024 * 1024,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            self.current = Running(job_id, proc)
            try:
                if stdin is not None and proc.stdin is not None:
                    proc.stdin.write(stdin)
                    await proc.stdin.drain()
                    proc.stdin.close()
                read = asyncio.create_task(self._pump(proc, log_file, on_line, on_stdout_line))
                try:
                    await asyncio.wait_for(asyncio.shield(read), timeout=timeout)
                    code = await proc.wait()
                except asyncio.TimeoutError:
                    self._kill(proc)
                    await proc.wait()
                    read.cancel()
                    return -2
                if self.current and self.current.cancelled:
                    return -1
                return code
            except asyncio.CancelledError:
                self._kill(proc)
                await proc.wait()
                raise
            finally:
                self.current = None

    async def _pump(
        self,
        proc: asyncio.subprocess.Process,
        log_file: Path,
        on_line: Callable[[str], None],
        on_stdout_line: Callable[[str], Awaitable[None] | None] | None,
    ) -> None:
        assert proc.stdout is not None
        with log_file.open("a", encoding="utf-8") as log:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = strip_ansi(raw.decode(errors="replace").rstrip("\n"))
                if on_stdout_line is not None:
                    res = on_stdout_line(line)
                    if asyncio.iscoroutine(res):
                        await res
                    continue
                log.write(line + "\n")
                log.flush()
                on_line(line)

    def cancel(self, job_id: str) -> bool:
        if self.current is None or self.current.job_id != job_id:
            return False
        self.current.cancelled = True
        self._kill(self.current.proc)
        return True

    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        # The whole tree: on Windows a job is often `uv run …`, whose real process outlives uv.
        from playground.engine.proc import kill_tree

        kill_tree(proc.pid, posix_signal=signal.SIGTERM)
        with contextlib.suppress(ProcessLookupError):  # already gone
            proc.kill()


# ---- recorded edits (for Discard) -------------------------------------------------------

WIRED_FILES = ("config/connectors.yaml", "sample.env", "scripts/build-packages.sh")


def connector_dirs(connector_id: str) -> list[str]:
    from_names = f"nw-mcp-builder/out/{connector_id.replace('_', '-')}-nw-mcp"
    return [
        f"packages/connectors/{connector_id}",
        f"src/node_wire_{connector_id}",
        f"expose/{connector_id}",
        from_names,
    ]


def _digest(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class EditLog:
    """What one build changed in the repo: files edited (with originals) and folders created."""

    files: dict[str, dict[str, Any]] = field(default_factory=dict)  # rel → {before, after, backup}
    dirs: dict[str, dict[str, Any]] = field(default_factory=dict)  # rel → {existed, backup}

    def as_dict(self) -> dict[str, Any]:
        return {"files": self.files, "dirs": self.dirs}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "EditLog":
        d = d or {}
        return cls(files=dict(d.get("files") or {}), dirs=dict(d.get("dirs") or {}))

    def touched(self) -> list[str]:
        out = [rel for rel, f in self.files.items() if f.get("before") != f.get("after")]
        out += [rel + "/" for rel, d in self.dirs.items() if d.get("created") or d.get("replaced")]
        return sorted(out)


def snapshot_before(
    log: EditLog, backup_dir: Path, rel_files: list[str], rel_dirs: list[str], *, replace: bool
) -> None:
    """Back up files/dirs a command may change, unless an earlier step already did.

    Every entry the command may touch is marked unsettled until :func:`snapshot_after` runs; if
    it never does (server stopped, step killed), :func:`revert` settles it from the disk.
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    for rel in rel_files:
        if rel in log.files:
            log.files[rel]["settled"] = False  # this command may change it again
            continue
        src = REPO / rel
        entry: dict[str, Any] = {
            "before": _digest(src),
            "after": None,
            "backup": None,
            "settled": False,
        }
        if src.is_file():
            dst = backup_dir / "files" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            entry["backup"] = str(dst)
        log.files[rel] = entry
    for rel in rel_dirs:
        if rel in log.dirs:
            log.dirs[rel]["settled"] = False
            continue
        src = REPO / rel
        entry = {
            "existed": src.exists(),
            "backup": None,
            "created": False,
            "replaced": False,
            "settled": False,
        }
        if src.is_dir() and replace:
            dst = backup_dir / "dirs" / rel
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "build", "dist"))
            entry["backup"] = str(dst)
        log.dirs[rel] = entry


def snapshot_after(log: EditLog, *, only_unsettled: bool = False) -> None:
    """Record what the command left. ``only_unsettled``: just the entries a command started on
    but never recorded (records written before ``settled`` existed count as settled)."""
    for rel, entry in log.files.items():
        if only_unsettled and entry.get("settled", True):
            continue
        entry["after"] = _digest(REPO / rel)
        entry["settled"] = True
    for rel, entry in log.dirs.items():
        if only_unsettled and entry.get("settled", True):
            continue
        exists = (REPO / rel).exists()
        entry["created"] = exists and not entry["existed"]
        entry["replaced"] = exists and entry["existed"] and entry["backup"] is not None
        entry["settled"] = True


def revert(log: EditLog) -> dict[str, list[str]]:
    """Undo this build's recorded edits only. A file changed again since is left alone.

    Entries a command never recorded the end of (it was killed, or the server stopped) are
    settled from the disk first: whatever is there now is the build's doing, so it goes too.
    """
    snapshot_after(log, only_unsettled=True)
    reverted, skipped = [], []
    for rel, entry in log.files.items():
        if entry.get("before") == entry.get("after"):
            continue
        path = REPO / rel
        if _digest(path) != entry.get("after"):
            skipped.append(f"{rel} (changed since this build; left as is)")
            continue
        if entry.get("backup") and Path(entry["backup"]).is_file():
            shutil.copy2(entry["backup"], path)
        elif entry.get("before") is None:
            path.unlink(missing_ok=True)
        reverted.append(rel)
    for rel, entry in log.dirs.items():
        path = REPO / rel
        if entry.get("created"):
            shutil.rmtree(path, ignore_errors=True)
            reverted.append(rel + "/")
        elif entry.get("replaced") and entry.get("backup") and Path(entry["backup"]).is_dir():
            shutil.rmtree(path, ignore_errors=True)
            shutil.copytree(entry["backup"], path)
            reverted.append(rel + "/")
    return {"reverted": reverted, "skipped": skipped}
