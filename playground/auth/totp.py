# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Authenticator-app codes (TOTP, RFC 6238) and one-time recovery codes, standard library only.

Codes are 6 digits, SHA-1, 30-second steps: what Google Authenticator, Microsoft Authenticator,
1Password and the rest expect by default. A code is accepted one step either side of now (clock
drift) and only for a step later than the last one used (no replay). Recovery codes carry 50 bits
each and are stored as SHA-256 hashes; each works once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1
SECRET_BYTES = 20
ISSUER = "node-wire Playground"
RECOVERY_CODES = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    padded = secret.upper() + "=" * (-len(secret) % 8)
    return base64.b32decode(padded)


def step_at(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def normalize(code: str) -> str:
    return "".join(ch for ch in code if not ch.isspace() and ch != "-").lower()


def match(secret: str, code: str, *, now: float | None = None, after_step: int = 0) -> int | None:
    """The step ``code`` belongs to (within the window, later than ``after_step``), else None."""
    given = normalize(code)
    if len(given) != DIGITS or not given.isdigit():
        return None
    current = step_at(now)
    found = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        # Every candidate is compared, so timing doesn't say which step matched.
        if hmac.compare_digest(code_at(secret, step), given) and step > after_step:
            found = step
    return found


def otpauth_uri(secret: str, username: str) -> str:
    label = quote(f"{ISSUER}:{username}")
    query = urlencode(
        {
            "secret": secret,
            "issuer": ISSUER,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def new_recovery_codes() -> list[str]:
    def one() -> str:
        chars = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        return f"{chars[:5]}-{chars[5:]}"

    return [one() for _ in range(RECOVERY_CODES)]


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(normalize(code).encode("utf-8")).hexdigest()


def looks_like_recovery_code(code: str) -> bool:
    given = normalize(code)
    return len(given) == 10 and all(ch in _RECOVERY_ALPHABET for ch in given)
