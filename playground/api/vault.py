# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Encryption for the API keys of chat model connections.

Keys are encrypted with Fernet before they reach SQLite. The Fernet key lives in its own file
(mode 0600) in ``NW_PLAYGROUND_SECRETS_DIR`` (default ``~/.node-wire/playground``), outside the
repository and apart from the database, so a copied ``playground.db`` alone reveals nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

KEY_FILE = "chat-keys.key"


def secrets_dir() -> Path:
    raw = os.environ.get("NW_PLAYGROUND_SECRETS_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".node-wire" / "playground"


def _fernet():  # type: ignore[no-untyped-def]
    from cryptography.fernet import Fernet

    folder = secrets_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / KEY_FILE
    if not path.is_file():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:  # created concurrently
            pass
        else:
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
    return Fernet(path.read_bytes().strip())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    """The stored key. Raises ``ValueError`` if the key file changed (re-enter the API key)."""
    from cryptography.fernet import InvalidToken

    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise ValueError(
            "The saved API key can't be decrypted (the key file changed). Enter the key again."
        ) from None
