# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Roles and what they may do.

Routes check a permission, never a role name, so a new role is one more entry here. Today there
are two roles: ``admin`` (everything) and ``user`` (the playground: chats, circuits, builds and
running connectors with the configs and providers an admin set up).
"""

from __future__ import annotations

import re

USE_PLAYGROUND = "playground:use"
MANAGE_SETTINGS = "settings:manage"
MANAGE_USERS = "admin:users"
VIEW_SECURITY = "admin:security"

ADMIN = "admin"
USER = "user"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ADMIN: frozenset({USE_PLAYGROUND, MANAGE_SETTINGS, MANAGE_USERS, VIEW_SECURITY}),
    USER: frozenset({USE_PLAYGROUND}),
}

ROLES = tuple(ROLE_PERMISSIONS)

# Shared server settings: every user's tenants, connector configs and secrets (node-wire's own
# ``/v1`` writes, all of them), and the AI model providers with their endpoints and keys.
# Importing a connector runs someone else's code in the server, so it belongs here too. Any
# write under these paths needs MANAGE_SETTINGS; reading them and *using* them doesn't.
_SETTINGS_WRITE_PREFIXES = (
    "/v1/",
    "/playground/api/tenants",
    "/playground/api/local-models",
    "/playground/api/cli/",
    "/playground/api/imports",
)
_EXPORT = re.compile(r"/playground/api/connectors/[^/]+/export/")
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def permissions_of(role: str) -> frozenset[str]:
    return ROLE_PERMISSIONS.get(role, frozenset())


def has(role: str, permission: str) -> bool:
    return permission in permissions_of(role)


def required_for(method: str, path: str) -> str | None:
    """The permission a request needs beyond being signed in, or ``None``."""
    p = path.rstrip("/") + "/"
    if _EXPORT.fullmatch(p):
        return MANAGE_SETTINGS  # a read, but it hands the connector's code and settings out
    if method.upper() in _READ_METHODS:
        return None
    for prefix in _SETTINGS_WRITE_PREFIXES:
        if p.startswith(prefix if prefix.endswith("/") else prefix + "/"):
            return MANAGE_SETTINGS
    return None
