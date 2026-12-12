# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""The build-job lifecycle: which step may start from which (stage, status), and where it ends.

A job has a ``stage`` (where it is in its flow) and a ``status`` (how the last step went). Every
change to either goes through :func:`start`, :func:`apply` or :func:`finish`; nothing else
assigns them. ``running`` blocks every other step on that job. ``discarded`` is the only
terminal status: Discard stops whatever runs and reverts the build's edits, from any state.
A published build can run again (regenerate, re-review); Publish itself only starts from the
``publish`` stage, which only a passing Test reaches, so nothing is published twice untested.

CLI:  generate → expose → test → publish → done
AI:   resources → review → build → test → publish → done
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from playground.api.errors import PLAYGROUND_BUSY, PlaygroundError, validation

IDLE, RUNNING, SUCCEEDED, FAILED, CANCELLED = "idle", "running", "succeeded", "failed", "cancelled"
PUBLISHED, DISCARDED = "published", "discarded"
TERMINAL = frozenset({DISCARDED})


@dataclass(frozen=True)
class Step:
    """One user action. ``stages``: where it may start (None = any stage, ``done`` included).

    A background step (``runs``) moves to ``running_stage`` while it runs and to ``ok_stage``
    when it succeeds; a failed or cancelled step keeps its stage. An instant step moves straight
    to ``ok_stage``/``ok_status``.
    """

    stages: frozenset[str] | None
    running_stage: str | None = None  # None = keep the stage
    ok_stage: str | None = None  # None = keep the stage
    ok_status: str = SUCCEEDED
    runs: bool = True


def _s(*stages: str) -> frozenset[str]:
    return frozenset(stages)


FLOWS: dict[str, dict[str, Step]] = {
    "cli": {
        "set_spec": Step(None, ok_stage="generate", ok_status=IDLE, runs=False),
        "generate": Step(None, running_stage="generate", ok_stage="expose"),
        # AI repair of a spec the generator rejected: back to idle, the result is in state["spec_fix"].
        "ai_fix": Step(
            _s("generate"), running_stage="generate", ok_stage="generate", ok_status=IDLE
        ),
        "expose": Step(_s("expose", "test", "publish", "done"), ok_stage="test"),
        # "All actions": drops any saved profile, so the checks must run again.
        "skip_expose": Step(
            _s("expose", "test", "publish", "done"), ok_stage="test", ok_status=IDLE, runs=False
        ),
        "test": Step(
            _s("expose", "test", "publish", "done"), running_stage="test", ok_stage="publish"
        ),
        "publish": Step(
            _s("publish"), running_stage="publish", ok_stage="done", ok_status=PUBLISHED
        ),
    },
    "ai": {
        # Editing resources/notes keeps the stage and status; Review re-reads them.
        "edit": Step(None, runs=False, ok_status=""),
        "review": Step(None, running_stage="review", ok_stage="review"),
        "answers": Step(
            _s("review", "build", "test", "publish", "done"),
            running_stage="build",
            ok_stage="build",
        ),
        # Leaving actions out changes the connector: back to Build, so the tests run again.
        "actions": Step(
            _s("build", "test", "publish", "done"), running_stage="build", ok_stage="build"
        ),
        "test": Step(
            _s("build", "test", "publish", "done"), running_stage="test", ok_stage="publish"
        ),
        # Fix ends with a re-test, so it succeeds into Publish like Test does.
        "fix": Step(_s("test"), running_stage="test", ok_stage="publish"),
        "publish": Step(
            _s("publish"), running_stage="publish", ok_stage="done", ok_status=PUBLISHED
        ),
    },
}


def _step(job: dict[str, Any], event: str) -> Step:
    step = FLOWS[job["kind"]].get(event)
    if step is None:
        raise validation(f"A {job['kind']} build has no {event} step.")
    return step


def refusal(job: dict[str, Any], event: str) -> str | None:
    """Why ``event`` can't happen now, or None when it can."""
    step = FLOWS[job["kind"]].get(event)
    if step is None:
        return f"A {job['kind']} build has no {event} step."
    status, stage = job["status"], job["stage"]
    if status == DISCARDED:
        return "This build was discarded; start a new one."
    if status == RUNNING:
        return "This build is running a step. Wait for it or cancel it."
    allowed = step.stages
    if allowed is not None and stage not in allowed:
        return f"Can't {event.replace('_', ' ')} at the {stage} stage."
    return None


def check(job: dict[str, Any], event: str) -> Step:
    reason = refusal(job, event)
    if reason is None:
        return _step(job, event)
    if job["status"] == RUNNING:
        raise PlaygroundError(PLAYGROUND_BUSY, reason)
    raise validation(reason)


def start(job: dict[str, Any], event: str) -> None:
    """Begin a background step: ``running`` at its running stage. Records the step for finish."""
    step = check(job, event)
    if not step.runs:
        raise ValueError(f"{event} is an instant step; use apply()")
    if step.running_stage:
        job["stage"] = step.running_stage
    job["status"] = RUNNING
    job["state"]["step"] = event
    job["state"]["error"] = None


def apply(job: dict[str, Any], event: str) -> None:
    """An instant step (no background work)."""
    step = check(job, event)
    if step.runs:
        raise ValueError(f"{event} runs in the background; use start()")
    if step.ok_stage:
        job["stage"] = step.ok_stage
    if step.ok_status:
        job["status"] = step.ok_status


def finish(job: dict[str, Any], outcome: str, error: str | None = None) -> None:
    """End the running step: ``outcome`` is ``ok``, ``failed`` or ``cancelled``."""
    if job["status"] != RUNNING:
        return  # already settled (or discarded meanwhile)
    event = job["state"].get("step")
    step = FLOWS[job["kind"]].get(event or "")
    if outcome == "ok":
        if step is not None and step.ok_stage:
            job["stage"] = step.ok_stage
        job["status"] = step.ok_status if step is not None else SUCCEEDED
        job["state"]["error"] = None
    elif outcome == "cancelled":
        job["status"] = CANCELLED
        job["state"]["error"] = error or "Cancelled."
    else:
        job["status"] = FAILED
        job["state"]["error"] = error


def discard(job: dict[str, Any]) -> None:
    if job["status"] == DISCARDED:
        raise validation("This build was already discarded.")
    job["status"] = DISCARDED


def allowed(job: dict[str, Any], *, slot_free: bool) -> list[str]:
    """The steps the screen may offer now (``cancel``/``discard`` included)."""
    out = [e for e in FLOWS[job["kind"]] if refusal(job, e) is None and slot_free]
    if job["status"] == RUNNING:
        out.append("cancel")
    if job["status"] != DISCARDED:
        out.append("discard")
    return out
