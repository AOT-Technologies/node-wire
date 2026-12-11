# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Encryption for the API keys of AI model providers (``local_models.api_key_enc``).

AES-256-GCM under a subkey of the master key (:mod:`playground.crypto`), bound to the provider
row, so a copied ``playground.db`` alone reveals nothing and a key can't be moved to another row.
"""

from __future__ import annotations

import logging
from typing import Any

from playground import crypto

logger = logging.getLogger("playground.vault")


def provider_context(provider_id: str) -> str:
    return f"local_models:{provider_id}:api_key"


def encrypt(value: str, *, provider_id: str) -> str:
    return crypto.seal(value, context=provider_context(provider_id))


def decrypt(token: str, *, provider_id: str) -> str:
    """The stored key. Raises ``ValueError`` when it can't be decrypted (re-enter the API key)."""
    try:
        return crypto.unseal(token, context=provider_context(provider_id))
    except crypto.DecryptError as exc:
        raise ValueError(f"The saved API key can't be used: {exc}") from None


def migrate_legacy(conn: Any) -> int:
    """Re-encrypt pre-v1 (Fernet) provider keys in place. Returns how many were converted.

    Runs on the database writer thread with a plain ``sqlite3`` connection. A token the legacy
    key can't open is left as is; using that provider then asks for the key again.
    """
    rows = conn.execute(
        "SELECT id, api_key_enc FROM local_models WHERE api_key_enc IS NOT NULL"
    ).fetchall()
    converted = 0
    for row in rows:
        token = row["api_key_enc"]
        if crypto.is_current(token):
            continue
        plain = crypto.legacy_unseal(token)
        if plain is None:
            logger.warning("provider %s: saved API key can't be migrated; re-enter it", row["id"])
            continue
        conn.execute(
            "UPDATE local_models SET api_key_enc=? WHERE id=?",
            (encrypt(plain, provider_id=row["id"]), row["id"]),
        )
        converted += 1
    return converted
