# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The circuit engine: pure Python, no FastAPI or UI imports.

Interface: :func:`validate`, :meth:`Engine.start_run` (background, events via ``emit``),
:meth:`Engine.retry_plan` / ``start_run(retry_of=…)``, :meth:`Engine.cancel`. Depends only on
``ConnectorFactory`` + ``run()`` and, for LLM steps, the Claude Code CLI.
"""

from playground.engine.model import DefinitionError, Graph, validate
from playground.engine.runner import Engine, EngineBusy, RetryNotPossible, RunStore

__all__ = [
    "DefinitionError",
    "Engine",
    "EngineBusy",
    "Graph",
    "RetryNotPossible",
    "RunStore",
    "validate",
]
