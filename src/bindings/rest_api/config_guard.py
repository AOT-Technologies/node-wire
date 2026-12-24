#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Saved credentials only ever go where they were entered for.

A config update that changes where the connector connects (a base URL, host, endpoint, token
URL…) while keeping the config's saved secrets would let anyone who may edit configs, but can't
read secrets, point the connector at their own server and receive those secrets on the next call.
So such an update must supply every saved secret again (``secrets`` in the body).

"Where it connects" is any value under ``config``, ``auth``, ``auth_schemes`` or a top-level
``base_url`` whose key names an address (url, uri, host, endpoint, server, domain, origin, base, instance) or whose value is an http(s)/ws(s)
URL, except identifiers that are written as URLs (scopes, schemas, issuers, audiences, links).
Nested objects and lists are followed.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping

ADDRESS_KEY = re.compile(
    r"(url|uri|host|endpoint|server|domain|origin|base|instance)", re.IGNORECASE
)
URL_VALUE = re.compile(r"^\s*(https?|wss?)://", re.IGNORECASE)
# Written as URLs, but identifiers, not places credentials are sent (OAuth scopes such as
# https://www.googleapis.com/auth/drive, JSON-schema ids, token issuers/audiences, links).
NOT_ADDRESS_KEY = re.compile(
    r"(scope|schema|namespace|issuer|audience|homepage|docs?$|documentation|logo|icon)",
    re.IGNORECASE,
)
BLOCKS = ("config", "auth", "auth_schemes", "base_url")


def _walk(value: Any, path: str, key: str, out: Dict[str, str]) -> None:
    if isinstance(value, Mapping):
        for k, v in value.items():
            _walk(v, f"{path}.{k}", str(k), out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _walk(v, f"{path}[{i}]", key, out)
    elif value is not None and not isinstance(value, bool):
        text = str(value)
        if NOT_ADDRESS_KEY.search(key):
            return
        if ADDRESS_KEY.search(key) or URL_VALUE.match(text):
            out[path] = text.strip()


def address_values(doc: Mapping[str, Any] | None) -> Dict[str, str]:
    """``{"config.base_url": "https://…", …}`` for every address-like value in ``doc``."""
    out: Dict[str, str] = {}
    for block in BLOCKS:
        if doc and block in doc:
            _walk(doc[block], block, block, out)
    return out


def changed_addresses(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> List[str]:
    """Paths whose address changed, was added or was removed (case-insensitive compare)."""
    a, b = address_values(old), address_values(new)
    return sorted(p for p in set(a) | set(b) if a.get(p, "").lower() != b.get(p, "").lower())


def secrets_to_resupply(
    saved_keys: Iterable[str], supplied: Mapping[str, Any] | None, changed: List[str]
) -> List[str]:
    """Saved secrets the update must send again: all of them when an address changed."""
    if not changed:
        return []
    given = set(supplied or {})
    return sorted(k for k in saved_keys if k not in given)


def message(changed: List[str], count: int) -> str:
    """The error message. It names the changed addresses only: the secrets' names go in the
    error's ``details`` (``secrets_required``), which the server never logs."""
    shown = ", ".join(changed[:3]) + ("…" if len(changed) > 3 else "")
    return (
        f"Changing {shown} would send this config's saved credentials to a new address. "
        f"Enter its {count} saved secret(s) again in the same update."
    )


def details(changed: List[str], missing: List[str]) -> Dict[str, Any]:
    return {"addresses_changed": list(changed), "secrets_required": list(missing)}
