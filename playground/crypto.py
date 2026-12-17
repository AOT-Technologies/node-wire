# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The playground's one master key, and everything it encrypts.

Deployed (``NW_PLAYGROUND_MODE=deployed``): the operator mounts the key as a secret file
(``NW_PLAYGROUND_MASTER_KEY_FILE``, default ``/run/secrets/nw_playground_master_key``): 32 random
bytes, base64 (``openssl rand -base64 32``). The server refuses to start without it, never creates
one, and refuses a key file inside the data folder (one copied volume must not hold both the data
and its key). Local: the same file if set, else one generated once in ``NW_PLAYGROUND_SECRETS_DIR``.

The master key encrypts nothing itself. HKDF-SHA256 derives one subkey per purpose:

* provider API keys: AES-256-GCM, a random 96-bit nonce per value, and the row it belongs to as
  associated data, so a ciphertext copied onto another row fails to decrypt. Tokens look like
  ``v1.<base64url(nonce + ciphertext + tag)>``; the version leaves room for key rotation later.
* the runtime's tenant-secret file (deployed only): the runtime's own Fernet store, keyed with a
  derived subkey, so there is still one key to manage and no change to the runtime package.

Tokens from the earlier Fernet scheme (``chat-keys.key``) still decrypt with :func:`legacy_unseal`,
and startup re-encrypts them.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playground import mode

logger = logging.getLogger("playground.crypto")

MASTER_KEY_FILE_ENV = "NW_PLAYGROUND_MASTER_KEY_FILE"
DEFAULT_MASTER_KEY_FILE = Path("/run/secrets/nw_playground_master_key")
LOCAL_KEY_FILE = "master.key"
LEGACY_FERNET_FILE = "chat-keys.key"
KEY_BYTES = 32
NONCE_BYTES = 12
TOKEN_PREFIX = "v1."

PURPOSE_PROVIDER_KEYS = "provider-keys/v1"
PURPOSE_RUNTIME_STORE = "runtime-secret-store/v1"
PURPOSE_FINGERPRINT = "fingerprint/v1"

RUNTIME_KEY_ENV = "NW_LOCAL_SECRET_KEY"  # nosec B105 - env var name
RUNTIME_ALLOW_ENV = "NW_ALLOW_LOCAL_SECRET_FILE"  # nosec B105 - env var name
RUNTIME_FILE_ENV = "NW_LOCAL_SECRET_FILE"  # nosec B105 - env var name
RUNTIME_FILE_NAME = "runtime-secrets.enc"


class MasterKeyError(RuntimeError):
    """The master key is missing or unusable. The message says what to fix."""


class DecryptError(ValueError):
    """A stored value can't be decrypted with this key (wrong key, wrong row or tampered)."""


@dataclass(frozen=True)
class MasterKey:
    secret: bytes = field(repr=False)
    source: Path
    generated: bool

    def derive(self, purpose: str) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        return HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_BYTES,
            salt=None,
            info=b"node-wire-playground/" + purpose.encode("ascii"),
        ).derive(self.secret)

    @property
    def fingerprint(self) -> str:
        """Identifies the key without revealing it (a derived value, never the key's own hash)."""
        return hashlib.sha256(self.derive(PURPOSE_FINGERPRINT)).hexdigest()[:16]


def secrets_dir() -> Path:
    raw = os.environ.get("NW_PLAYGROUND_SECRETS_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".node-wire" / "playground"


def _data_dir() -> Path:
    from playground.api.data import data_dir

    return data_dir()


def parse_key(raw: bytes, source: Path) -> bytes:
    text = raw.strip()
    # Standard base64 (openssl rand -base64) or the urlsafe alphabet; nothing else is ignored.
    for altchars in (None, b"-_"):
        try:
            key = base64.b64decode(text, altchars=altchars, validate=True)
        except (binascii.Error, ValueError):
            continue
        if len(key) == KEY_BYTES:
            return key
    raise MasterKeyError(
        f"{source} must hold {KEY_BYTES} random bytes, base64-encoded "
        "(create one with: openssl rand -base64 32)."
    )


def _check_mounted(path: Path) -> None:
    try:
        info = path.stat()
    except FileNotFoundError:
        raise MasterKeyError(
            f"No master key at {path}. Mount one as a secret file (openssl rand -base64 32) "
            f"and point {MASTER_KEY_FILE_ENV} at it."
        ) from None
    except OSError as exc:
        raise MasterKeyError(f"Can't read the master key at {path}: {exc.strerror}") from None
    if not stat.S_ISREG(info.st_mode):
        raise MasterKeyError(f"The master key at {path} is not a regular file.")
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise MasterKeyError(
            f"The master key at {path} is writable by other users; make it read-only."
        )
    data = _data_dir().resolve()
    if path.resolve().is_relative_to(data):
        raise MasterKeyError(
            f"The master key at {path} is inside the data folder {data}. Keep it out: a copy of "
            "the data volume must not also hold its key."
        )


def _generate_local(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # created concurrently
        return
    with os.fdopen(fd, "wb") as fh:
        fh.write(base64.b64encode(os.urandom(KEY_BYTES)) + b"\n")


def _load() -> MasterKey:
    raw = os.environ.get(MASTER_KEY_FILE_ENV, "").strip()
    if raw:
        path = Path(raw).expanduser()
    elif mode.is_deployed():
        path = DEFAULT_MASTER_KEY_FILE
    else:
        path = secrets_dir() / LOCAL_KEY_FILE
        generated = not path.is_file()
        if generated:
            _generate_local(path)
        return MasterKey(parse_key(path.read_bytes(), path), path, generated)
    _check_mounted(path)
    return MasterKey(parse_key(path.read_bytes(), path), path, False)


_lock = threading.Lock()
_cached: MasterKey | None = None


def master_key() -> MasterKey:
    """The master key, read once per process. Raises :class:`MasterKeyError`."""
    global _cached
    with _lock:
        if _cached is None:
            _cached = _load()
        return _cached


def reset() -> None:
    """Forget the cached key (tests, and after the operator remounts it)."""
    global _cached
    with _lock:
        _cached = None


# ---- provider API keys --------------------------------------------------------------------


def _aesgcm() -> Any:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(master_key().derive(PURPOSE_PROVIDER_KEYS))


def seal(plaintext: str, *, context: str) -> str:
    """Encrypt ``plaintext`` for the row named by ``context`` (e.g. ``local_models:<id>``)."""
    if not context:
        raise ValueError("context is required")
    nonce = os.urandom(NONCE_BYTES)
    sealed = _aesgcm().encrypt(nonce, plaintext.encode("utf-8"), context.encode("utf-8"))
    return TOKEN_PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def unseal(token: str, *, context: str) -> str:
    """Decrypt a :func:`seal` token. Raises :class:`DecryptError` on any mismatch."""
    from cryptography.exceptions import InvalidTag

    if not token.startswith(TOKEN_PREFIX):
        raise DecryptError("This value uses an older format. Enter it again.")
    try:
        blob = base64.urlsafe_b64decode(token[len(TOKEN_PREFIX) :].encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise DecryptError("The saved value is corrupt. Enter it again.") from None
    if len(blob) < NONCE_BYTES + 16:
        raise DecryptError("The saved value is corrupt. Enter it again.")
    try:
        plain = _aesgcm().decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], context.encode("utf-8"))
    except InvalidTag:
        raise DecryptError(
            "The saved value can't be decrypted with this server's master key. Enter it again."
        ) from None
    return plain.decode("utf-8")


def is_current(token: str | None) -> bool:
    return bool(token) and str(token).startswith(TOKEN_PREFIX)


def legacy_unseal(token: str) -> str | None:
    """Plaintext of a pre-v1 Fernet token, or ``None`` if there's no legacy key or it fails."""
    from cryptography.fernet import Fernet, InvalidToken

    path = secrets_dir() / LEGACY_FERNET_FILE
    if not path.is_file():
        return None
    try:
        return Fernet(path.read_bytes().strip()).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        return None


# ---- the runtime's tenant-secret store ----------------------------------------------------


def runtime_store_key() -> str:
    """The Fernet key (urlsafe base64 of 32 bytes) for the runtime's local secret file."""
    return base64.urlsafe_b64encode(master_key().derive(PURPOSE_RUNTIME_STORE)).decode("ascii")


def runtime_store_path(data_root: Path) -> Path:
    raw = os.environ.get(RUNTIME_FILE_ENV, "").strip()
    return Path(raw) if raw else data_root / RUNTIME_FILE_NAME


def configure_runtime_store(data_root: Path) -> Path:
    """Point the runtime's encrypted tenant-secret file at a key derived from the master key.

    Deployed only. The runtime reads these variables on every call, so this must run before the
    first tenant secret is read or written. Refuses an operator-set ``NW_LOCAL_SECRET_KEY`` that
    differs: two keys would mean secrets nobody can decrypt later.
    """
    want = runtime_store_key()
    existing = os.environ.get(RUNTIME_KEY_ENV, "").strip()
    if existing and existing != want:
        raise MasterKeyError(
            f"{RUNTIME_KEY_ENV} is set, but deployed mode derives it from the master key. "
            f"Remove {RUNTIME_KEY_ENV} from the environment."
        )
    path = runtime_store_path(data_root)
    os.environ[RUNTIME_KEY_ENV] = want
    os.environ[RUNTIME_ALLOW_ENV] = "true"
    os.environ[RUNTIME_FILE_ENV] = str(path)
    return path


def status(data_root: Path | None = None) -> dict[str, Any]:
    """What the Admin section shows: loaded or not, where from, and a fingerprint."""
    try:
        key = master_key()
    except MasterKeyError as exc:
        return {"loaded": False, "error": str(exc), "mode": mode.mode()}
    root = data_root or _data_dir()
    runtime_file = runtime_store_path(root)
    return {
        "loaded": True,
        "mode": mode.mode(),
        "source": str(key.source),
        "generated": key.generated,
        "fingerprint": key.fingerprint,
        "algorithm": "AES-256-GCM (HKDF-SHA256 subkeys)",
        "runtime_store": str(runtime_file) if mode.is_deployed() else None,
        "runtime_store_exists": runtime_file.is_file() if mode.is_deployed() else None,
    }
