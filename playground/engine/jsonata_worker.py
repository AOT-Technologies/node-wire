# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The JSONata worker process: one JSON request per line on stdin, one JSON reply per line.

Started by :mod:`playground.engine.expressions` as ``python -I jsonata_worker.py``: it imports
nothing from the repository, only ``jsonata`` and the standard library. The parent kills it when
a request overruns. JSONata has no I/O, but a catastrophic regex runs in C and never reaches
JSONata's own time limit, and an expression can allocate a lot, so a killable process is the
only real bound.

Request: ``{"exprs": {field: expression}, "data": <ctx>, "timeout_ms": int, "stack": int,
"max_output": int}``. Each expression sees ``{"ctx": data}``, so paths read ``ctx.steps.…`` as
everywhere else in a circuit.

Reply: ``{"ok": true, "values": {field: value}}`` or ``{"ok": false, "field": field,
"message": str}``.
"""

from __future__ import annotations

import json
import sys

MEMORY_LIMIT = 1 << 30  # 1 GiB address space, where the OS enforces it (Linux)


def _limit_memory() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    except (ImportError, ValueError, OSError):  # Windows has no resource; macOS ignores RLIMIT_AS
        pass


def _answer(request: dict) -> dict:
    import jsonata

    data = {"ctx": request.get("data")}
    values = {}
    for field, expr in (request.get("exprs") or {}).items():
        try:
            value = jsonata.Jsonata(
                expr, timeout=int(request.get("timeout_ms") or 1000), stack=request.get("stack")
            ).evaluate(data)
        except MemoryError:
            return {"ok": False, "field": field, "message": "The expression used too much memory."}
        except RecursionError:
            return {"ok": False, "field": field, "message": "The expression nests too deeply."}
        except Exception as exc:  # noqa: BLE001 - JException and anything else the library raises
            return {"ok": False, "field": field, "message": str(exc) or type(exc).__name__}
        values[field] = value
    return {"ok": True, "values": values}


def main() -> None:
    _limit_memory()
    for line in sys.stdin:
        try:
            request = json.loads(line)
            reply = _answer(request)
            out = json.dumps(reply, default=str, allow_nan=False)
            limit = int(request.get("max_output") or 0)
            if limit and len(out) > limit:
                out = json.dumps(
                    {"ok": False, "field": None, "message": f"The result is over {limit} bytes."}
                )
        except ValueError as exc:  # bad request, or NaN/Infinity in the result
            out = json.dumps({"ok": False, "field": None, "message": f"Bad value: {exc}"})
        except MemoryError:
            out = json.dumps({"ok": False, "field": None, "message": "Out of memory."})
        sys.stdout.write(out + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
