# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Local or deployed: the one switch every deployment gate reads.

``NW_PLAYGROUND_MODE=deployed`` is a shared server: a mounted master key, logins, and no feature
that only works on the developer's own machine. ``local`` (the default) is a checkout on a laptop.
An unknown value is treated as ``deployed``: a typo in a security switch must not open things up.
"""

from __future__ import annotations

import os

MODE_ENV = "NW_PLAYGROUND_MODE"
LOCAL = "local"
DEPLOYED = "deployed"


def mode() -> str:
    raw = os.environ.get(MODE_ENV, "").strip().lower()
    if raw in ("", LOCAL):
        return LOCAL
    return DEPLOYED


def is_deployed() -> bool:
    return mode() == DEPLOYED
