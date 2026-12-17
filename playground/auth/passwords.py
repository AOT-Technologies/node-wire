# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Password hashing with the standard library's scrypt (no extra dependency).

Stored as ``scrypt$<log2 n>$<r>$<p>$<salt b64>$<hash b64>``, so the cost can be raised and old
hashes still verify (:func:`needs_rehash` tells sign-in to upgrade them). The cost follows OWASP's
scrypt minimum (N=2^17, r=8, p=1): ~128 MiB and a few hundred milliseconds per hash by design, so
call it off the event loop.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import threading
from functools import lru_cache

LOG2_N = 17
R = 8
P = 1
DKLEN = 32
SALT_BYTES = 16
MAXMEM = 256 * 1024 * 1024  # 128 * N * r = 128 MiB, plus headroom
MIN_LENGTH = 12
MAX_LENGTH = 256
PREFIX = "scrypt$"
# Each hash holds ~128 MiB: at most this many at once, so a burst of sign-ins queues instead of
# exhausting memory.
_SLOTS = threading.BoundedSemaphore(2)


def _derive(password: str, salt: bytes, log2_n: int, r: int, p: int) -> bytes:
    with _SLOTS:
        return hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=1 << log2_n, r=r, p=p, maxmem=MAXMEM, dklen=DKLEN
        )


def hash_password(password: str) -> str:
    salt = os.urandom(SALT_BYTES)
    digest = _derive(password, salt, LOG2_N, R, P)
    b64 = base64.b64encode
    return f"{PREFIX}{LOG2_N}${R}${P}${b64(salt).decode()}${b64(digest).decode()}"


def needs_rehash(stored: str) -> bool:
    """True when ``stored`` was made with weaker settings than today's."""
    try:
        _, log2_n, r, p, _, _ = stored.split("$")
        return (int(log2_n), int(r), int(p)) != (LOG2_N, R, P)
    except ValueError:
        return True


def is_hash(value: str) -> bool:
    return value.startswith(PREFIX) and value.count("$") == 5


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check. A malformed or unknown hash never matches."""
    try:
        _, log2_n, r, p, salt, digest = stored.split("$")
        log2_n_i, r_i, p_i = int(log2_n), int(r), int(p)
        if not (10 <= log2_n_i <= 20 and 1 <= r_i <= 32 and 1 <= p_i <= 16):
            return False
        expected = base64.b64decode(digest, validate=True)
        got = _derive(password, base64.b64decode(salt, validate=True), log2_n_i, r_i, p_i)
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(got, expected)


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """A real hash to verify against for unknown usernames, so timing doesn't reveal them."""
    return hash_password(os.urandom(16).hex())


def policy_problem(password: str, username: str = "") -> str | None:
    """Why ``password`` isn't acceptable, or ``None``."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if username and password.strip().lower() == username.strip().lower():
        return "The password can't be the username."
    if len(set(password)) < 4:
        return "Use more varied characters."
    return None
