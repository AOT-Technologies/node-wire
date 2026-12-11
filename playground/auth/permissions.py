# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Roles and what they may do.

Routes check a permission, never a role name, so a new role is one more entry here. Today there
are two roles: ``admin`` (everything) and ``user`` (the playground, not the Admin section).
"""

from __future__ import annotations

USE_PLAYGROUND = "playground:use"
MANAGE_USERS = "admin:users"
VIEW_SECURITY = "admin:security"

ADMIN = "admin"
USER = "user"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ADMIN: frozenset({USE_PLAYGROUND, MANAGE_USERS, VIEW_SECURITY}),
    USER: frozenset({USE_PLAYGROUND}),
}

ROLES = tuple(ROLE_PERMISSIONS)


def permissions_of(role: str) -> frozenset[str]:
    return ROLE_PERMISSIONS.get(role, frozenset())


def has(role: str, permission: str) -> bool:
    return permission in permissions_of(role)
