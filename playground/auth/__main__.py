# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""``python -m playground.auth hash``: read a password (no echo) and print its scrypt hash, for
the admin password secret file when the plain password shouldn't sit on disk."""

from __future__ import annotations

import getpass
import sys

from playground.auth import passwords


def main(argv: list[str]) -> int:
    if argv[:1] != ["hash"]:
        print("usage: python -m playground.auth hash", file=sys.stderr)
        return 2
    first = getpass.getpass("Password: ")
    problem = passwords.policy_problem(first)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != first:
        print("The passwords don't match.", file=sys.stderr)
        return 1
    print(passwords.hash_password(first))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
