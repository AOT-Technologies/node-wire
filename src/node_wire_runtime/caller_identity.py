#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Transport-neutral caller identity for connector execution and policy hooks."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import jwt

from node_wire_runtime.config_store import DEFAULT_TENANT

logger = logging.getLogger("runtime.caller_identity")

API_KEYS_FILE_ENV = "NW_API_KEYS_FILE"

JWT_AUDIENCE_ENV = "NW_JWT_AUDIENCE"
JWT_ISSUER_ENV = "NW_JWT_ISSUER"


@dataclass(frozen=True)
class CallerIdentity:
    """Who is calling ``connector.run`` (REST, MCP, or other bindings)."""

    principal: str
    tenant_id: str | None
    scopes: tuple[str, ...]
    claims: Mapping[str, Any]
    auth_type: str


def build_caller_identity(claims: Mapping[str, Any], auth_type: str) -> CallerIdentity:
    """Build identity from JWT-style claims (``sub``, ``tenant_id``, ``scopes`` / ``scope``)."""
    principal = str(claims.get("sub") or claims.get("client_id") or "unknown")
    tenant_val = claims.get("tenant_id")
    tenant_id = str(tenant_val) if tenant_val is not None else None
    raw_scopes = claims.get("scopes")
    if raw_scopes is None:
        raw_scopes = claims.get("scope")
    if isinstance(raw_scopes, str):
        scopes = tuple(s for s in raw_scopes.split(" ") if s)
    elif isinstance(raw_scopes, (list, tuple, set)):
        scopes = tuple(str(s) for s in raw_scopes if str(s).strip())
    else:
        scopes = tuple()
    return CallerIdentity(
        principal=principal,
        tenant_id=tenant_id,
        scopes=scopes,
        claims=dict(claims),
        auth_type=auth_type,
    )


def parse_api_key_scopes_from_env(env_var: str) -> tuple[str, ...]:
    """
    Parse scopes for shared API keys (MCP / REST), e.g. ``NW_MCP_API_KEY_SCOPES``.

    Accepts:

    - JSON array: ``["mcp:smtp.send_email","mcp:other"]``
    - Whitespace or comma separated tokens: ``mcp:a mcp:b`` or ``mcp:a,mcp:b``

    Empty / unset means **no** scopes (not wildcard).
    """
    raw = os.environ.get(env_var)
    if raw is None or not str(raw).strip():
        return tuple()
    raw = str(raw).strip()
    if raw.startswith("["):
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError(f"{env_var} JSON must be an array of strings")
        return tuple(str(s).strip() for s in parsed if str(s).strip())
    return tuple(p for p in re.split(r"[\s,]+", raw) if p)


def api_key_matches(token: str, api_key: str) -> bool:
    """Constant-time comparison of presented token and configured API key."""
    return hmac.compare_digest(token, api_key)


def api_key_registry_configured() -> bool:
    return bool(os.environ.get(API_KEYS_FILE_ENV, "").strip())


# Registry hashes are scrypt with a fixed, published salt, so a presented key maps to exactly one
# hash and the lookup stays one dict probe (a per-entry salt would mean one scrypt per entry).
# The keys are random 256-bit secrets, which a salt would not make any harder to guess.
API_KEY_HASH_PREFIX = "scrypt$"
_SCRYPT_SALT = b"node-wire/api-key-registry/v1"
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_LEN = 2**14, 8, 1, 32
_REGISTRY_HASH = re.compile(r"scrypt\$[0-9a-fA-F]{64}")


def hash_api_key(key: str) -> str:
    """The registry ``hash`` for ``key``: ``scrypt$`` + 64 hex characters.

    ``python -c "from node_wire_runtime.caller_identity import hash_api_key; print(hash_api_key(input()))"``
    reads a key on stdin and prints the value to store.
    """
    digest = hashlib.scrypt(
        key.encode("utf-8"),
        salt=_SCRYPT_SALT,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_LEN,
    )
    return API_KEY_HASH_PREFIX + digest.hex()


# scrypt costs CPU, and anyone can present a token. So: a token matching no entry's ``prefix`` is
# never hashed; hashing has its own two threads, never the event loop or a shared pool; only a few
# hashes may wait; and only accepted keys are remembered, so junk can't push them out.
API_KEY_PREFIX_LEN = 8
_KEY_HASH_WORKERS = 2
_KEY_HASH_LIMIT = 8  # running + waiting
_key_hash_pool = ThreadPoolExecutor(_KEY_HASH_WORKERS, thread_name_prefix="nw-key-hash")
_key_hash_lock = threading.Lock()
_key_hashes_running: dict[str, Future[str]] = {}
_accepted_key_hashes: dict[str, str] = {}


class AuthBusyError(RuntimeError):
    """Too many unknown keys are being checked at once: refuse, the caller can retry."""


def _start_key_hash(token: str) -> Future[str]:
    """Hash ``token`` on the key-hash threads; concurrent calls with one token share the work."""
    with _key_hash_lock:
        running = _key_hashes_running.get(token)
        if running is not None:
            return running
        if len(_key_hashes_running) >= _KEY_HASH_LIMIT:
            raise AuthBusyError("Too many API keys are being checked; try again shortly")
        future = _key_hash_pool.submit(hash_api_key, token)
        _key_hashes_running[token] = future

    def done(_: Future[str]) -> None:
        with _key_hash_lock:
            _key_hashes_running.pop(token, None)

    future.add_done_callback(done)  # outside the lock: it may run right here
    return future


def _registry_entry(index: int, entry: Any) -> dict[str, Any]:
    """One validated, normalised registry entry. Errors name the entry and never echo its hash."""
    where = f"{API_KEYS_FILE_ENV}: entry {index}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where} must be a JSON object")
    for field in ("key_id", "hash", "tenant"):
        value = entry.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{where} needs a non-empty string {field!r}")
    key_id, digest, tenant = (entry[field].strip() for field in ("key_id", "hash", "tenant"))
    if not _REGISTRY_HASH.fullmatch(digest):
        raise ValueError(
            f"{where} ({key_id!r}): 'hash' must be {API_KEY_HASH_PREFIX}<64 hex> "
            "from hash_api_key() (plain SHA-256 hashes are no longer accepted)"
        )
    # A blank tenant would make a tenant-less key, which can pick any tenant by header.
    if tenant == DEFAULT_TENANT:
        raise ValueError(f"{where} ({key_id!r}) cannot bind {DEFAULT_TENANT!r}")
    scopes = entry.get("scopes", [])
    if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
        raise ValueError(f"{where} ({key_id!r}): 'scopes' must be a list of strings")
    prefix = entry.get("prefix")
    if prefix is not None and (
        not isinstance(prefix, str) or not re.fullmatch(rf"\S{{{API_KEY_PREFIX_LEN}}}", prefix)
    ):
        raise ValueError(
            f"{where} ({key_id!r}): 'prefix' must be the key's first {API_KEY_PREFIX_LEN} characters"
        )
    digest = API_KEY_HASH_PREFIX + digest[len(API_KEY_HASH_PREFIX) :].lower()
    return {
        "key_id": key_id,
        "hash": digest,
        "tenant": tenant,
        "scopes": scopes,
        "prefix": prefix,
    }


@lru_cache(maxsize=None)
def _read_api_key_registry(path: str) -> tuple[Mapping[str, Any], ...]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise ValueError(
            f"{API_KEYS_FILE_ENV}: cannot read the key registry ({type(exc).__name__})"
        ) from exc
    if not isinstance(raw, list):
        raise ValueError(f"{API_KEYS_FILE_ENV} must contain a JSON array")
    entries = [_registry_entry(index, entry) for index, entry in enumerate(raw)]
    # The same key twice would bind it to whichever tenant comes first.
    for field in ("hash", "key_id"):
        values = [entry[field] for entry in entries]
        if len(set(values)) != len(values):
            raise ValueError(f"{API_KEYS_FILE_ENV}: two entries share the same {field!r}")
    return tuple(entries)


def load_api_key_registry() -> tuple[Mapping[str, Any], ...]:
    """Tenant-bound keys from ``NW_API_KEYS_FILE``: ``[{key_id, hash, tenant, scopes, prefix}]``.

    Every entry is validated here (non-blank ``key_id`` / ``hash`` / ``tenant``, a
    ``scrypt$<hex>`` ``hash``, ``scopes`` a list, no ``__default__``, no duplicates) so a typo in
    the file fails startup naming the entry, instead of becoming a tenant-less key or a
    ``KeyError`` per request.

    ``hash`` is :func:`hash_api_key` of the key; the key itself is never stored. ``prefix``
    (optional) is its first characters, so other tokens are refused without hashing. Simplified: read
    once per path and cached; changes need a restart.
    """
    return _read_api_key_registry(os.environ[API_KEYS_FILE_ENV].strip())


@lru_cache(maxsize=None)
def _api_key_registry_index(path: str) -> Mapping[str, Mapping[str, Any]]:
    """Registry entries by hash; unique, because the loader rejects duplicate hashes."""
    return MappingProxyType({entry["hash"]: entry for entry in _read_api_key_registry(path)})


@lru_cache(maxsize=None)
def _api_key_registry_prefixes(path: str) -> frozenset[str] | None:
    """Every entry's ``prefix``, or ``None`` when one has none: any token could be that key."""
    prefixes = [entry["prefix"] for entry in _read_api_key_registry(path)]
    return None if None in prefixes else frozenset(prefixes)


def _needs_key_hash(token: str) -> bool:
    """Could ``token`` be a registry key that hasn't been accepted before?"""
    if not api_key_registry_configured() or token in _accepted_key_hashes:
        return False
    prefixes = _api_key_registry_prefixes(os.environ[API_KEYS_FILE_ENV].strip())
    return prefixes is None or token[:API_KEY_PREFIX_LEN] in prefixes


async def registry_key_digest(token: str, jwt_secret: str | None) -> str | None:
    """The hash an async binding passes on as ``key_digest``, worked out off the event loop.

    ``None`` when checking ``token`` needs none. Raises :class:`AuthBusyError`.
    """
    if not _needs_key_hash(token) or _jwt_claims(token, jwt_secret) is not None:
        return None
    # Shielded: a caller that disconnects must not cancel the hash others are waiting for.
    return await asyncio.shield(asyncio.wrap_future(_start_key_hash(token)))


def api_key_registry_claims(
    token: str, *, key_digest: str | None = None, remember: bool = False
) -> dict[str, Any] | None:
    """JWT-style claims for a registry key matching ``token``, else ``None``.

    Without ``key_digest`` (see :func:`registry_key_digest`) an unknown key is hashed here, and
    this thread waits. ``remember`` keeps the hash of a token that is accepted some other way.
    """
    if not api_key_registry_configured():
        return None
    digest = _accepted_key_hashes.get(token) or key_digest
    if digest is None:
        if not _needs_key_hash(token):
            return None
        digest = _start_key_hash(token).result()
    # One dict probe instead of scanning every key. The probe key is a scrypt hash, so its timing
    # reveals nothing usable.
    entry = _api_key_registry_index(os.environ[API_KEYS_FILE_ENV].strip()).get(digest)
    found = entry is not None and hmac.compare_digest(digest, entry["hash"])
    if found or remember:
        _accepted_key_hashes[token] = digest
    if entry is None or not found:
        return None
    return {
        "sub": entry["key_id"],
        "tenant_id": entry["tenant"],
        "scopes": entry["scopes"],
    }


class JwtVerificationNotConfigured(jwt.InvalidTokenError):
    """Raised when a JWT secret is used but ``NW_JWT_AUDIENCE`` / ``NW_JWT_ISSUER`` are unset."""


def load_jwt_audience_issuer_from_env() -> tuple[str, str] | None:
    """Return ``(audience, issuer)`` when both shared JWT env vars are set."""
    audience = os.environ.get(JWT_AUDIENCE_ENV)
    issuer = os.environ.get(JWT_ISSUER_ENV)
    if not audience or not str(audience).strip():
        return None
    if not issuer or not str(issuer).strip():
        return None
    return str(audience).strip(), str(issuer).strip()


@lru_cache(maxsize=None)
def warn_jwt_audience_issuer_not_configured() -> None:
    """Warn once per process; ``lru_cache`` suppresses repeats."""
    logger.warning(
        "JWT secret is configured but %s and %s are not set; JWT verification will fail",
        JWT_AUDIENCE_ENV,
        JWT_ISSUER_ENV,
    )


def decode_binding_jwt(token: str, secret: str) -> dict[str, Any]:
    """
    Verify an HS256 ingress JWT for MCP / REST / gRPC bindings.

    Requires ``exp`` and ``iat`` claims and validates ``aud`` / ``iss`` against env.
    """
    aud_iss = load_jwt_audience_issuer_from_env()
    if aud_iss is None:
        warn_jwt_audience_issuer_not_configured()
        raise JwtVerificationNotConfigured(
            f"{JWT_AUDIENCE_ENV} and {JWT_ISSUER_ENV} must be set when JWT authentication is enabled"
        )
    audience, issuer = aud_iss
    return jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        audience=audience,
        issuer=issuer,
        options={"require": ["exp", "iat"]},
    )


def _jwt_claims(token: str, secret: str | None) -> dict[str, Any] | None:
    """Claims of a valid ingress JWT, else ``None``."""
    if not secret or token.count(".") != 2:
        return None
    try:
        return decode_binding_jwt(token, secret)
    except jwt.PyJWTError:
        return None


def verify_bearer_token_and_identity(
    token: str,
    *,
    api_key: str | None,
    jwt_secret: str | None,
    api_key_scopes_env: str,
    api_key_auth_type: str,
    key_digest: str | None = None,
) -> tuple[bool, CallerIdentity | None]:
    """
    Validate a bearer/API-key token and build caller identity.

    Shared by REST and gRPC bindings. API key scopes come from ``api_key_scopes_env``.
    JWTs go first: they are cheap to check, a registry key may not be.
    """
    claims = _jwt_claims(token, jwt_secret)
    if claims is not None:
        return True, build_caller_identity(claims, auth_type="jwt")

    # A key in the registry stays bound to its tenant even if it is also the shared key.
    shared = bool(api_key) and api_key_matches(token, str(api_key))
    registry_claims = api_key_registry_claims(token, key_digest=key_digest, remember=shared)
    if registry_claims is not None:
        return True, build_caller_identity(registry_claims, auth_type=api_key_auth_type)

    if shared:
        scopes = list(parse_api_key_scopes_from_env(api_key_scopes_env))
        ident = build_caller_identity(
            {"sub": "api-key-user", "tenant_id": None, "scopes": scopes},
            auth_type=api_key_auth_type,
        )
        return True, ident

    return False, None
