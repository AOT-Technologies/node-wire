# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Stopping a child process and everything it started, on POSIX and Windows.

POSIX children run in their own session (``start_new_session=True``), so killing the process
group gets them all. Windows has no process groups to kill: ``proc.kill()`` stops only the direct
child, and that is often a shim (``claude.cmd`` / ``pnpm.cmd`` run through cmd.exe, ``uv run``)
whose real process keeps running and keeps the console and our pipes open. ``taskkill /T /F``
ends the whole tree.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys


def kill_tree(pid: int, *, posix_signal: int | None = None) -> None:
    """End ``pid`` and its descendants. Never raises: the process may already be gone.

    ``posix_signal`` defaults to SIGKILL, looked up here rather than as the default value:
    Windows has no ``signal.SIGKILL``, and a default would break importing this module there.
    """
    if sys.platform == "win32":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # nosec B603 B607 - fixed argv, pid is an int
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        return
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(pid, signal.SIGKILL if posix_signal is None else posix_signal)
