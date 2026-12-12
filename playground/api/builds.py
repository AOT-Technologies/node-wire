# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Build a connector (CLI) and Build with AI: jobs, stages, checks, publish, discard.

CLI flow: spec (upload or server-fetched URL) → ``nw gen-all`` → optional exposure profile
(``nw expose new``) → credential-free checks → Publish (hot-load). AI flow: resources → Review
(Claude Code + the ``build-node-wire-connector`` skill writes ``review.json``) → Build (resumed
session writes ``draft-openapi.yaml``; every iteration is a check-only generator run) → Test →
Publish (real ``nw gen-all`` + hot-load). The playground never commits; Discard reverts only the
edits a build recorded. No sandbox credentials anywhere.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from node_wire_runtime.log_sanitization import single_line
from playground.api import build_flow, claude_harness
from playground.api.build_cmds import read_gate, read_repairs, uv_argv
from playground.api.data import dumps, loads, new_id, now
from playground.api.errors import (
    PLAYGROUND_BUSY,
    PLAYGROUND_CLAUDE_UNAVAILABLE,
    PlaygroundError,
    not_found,
    validation,
)
from playground.api.jobs import (
    REPO,
    WIRED_FILES,
    EditLog,
    JobRunner,
    connector_dirs,
    revert,
    snapshot_after,
    snapshot_before,
)

logger = logging.getLogger("playground.builds")

CONNECTOR_ID = re.compile(r"^[a-z][a-z0-9_]*$")
PROFILE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SPEC_MAX = 10 * 1024 * 1024
RESOURCE_MAX = 20 * 1024 * 1024
BUILD_MAX = 50 * 1024 * 1024
MAX_LINKS = 10
PDF_MAX_PAGES = 100
RESOURCE_EXTS = (".json", ".txt", ".http", ".har", ".pdf", ".yaml", ".yml", ".md")
LOG_TAIL = 400
GEN_TIMEOUT = 30 * 60.0
STOP_GRACE = 15.0  # seconds a step gets to stop on Cancel/Discard
# State keys requests set while a step runs (_patch_state: update_ai, set_actions). A step's
# save never writes them from its own, possibly stale, copy (see BuildService.save).
PATCHED_KEYS = ("notes", "model", "pending_actions")


def display_command(argv: list[str]) -> str:
    """The command as a person would type it (``uv run nw gen-all …``)."""
    try:
        i = argv.index("--project")
        rest = argv[i + 2 :]
    except ValueError:
        rest = argv[3:]
    shown = []
    for a in rest:
        if a.startswith(str(REPO)):
            a = os.path.relpath(a, REPO)
        shown.append(a if re.fullmatch(r"[\w@%+=:,./-]+", a) else json.dumps(a))
    return "uv run " + " ".join(shown)


class BuildService:
    def __init__(self, pg: Any) -> None:
        self.pg = pg
        self.runner = JobRunner()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        # The one job whose background step holds the build slot, from the request that starts
        # it until its task ends (across every subprocess it runs, and the gaps between them).
        self._owner: str | None = None
        self._cancelling: set[str] = set()

    async def shutdown(self) -> None:
        for job_id in list(self._tasks):
            self.runner.cancel(job_id)
            self._tasks[job_id].cancel()

    # ---- persistence -------------------------------------------------------------------
    def folder(self, job_id: str) -> Path:
        return self.pg.db.job_folder(job_id)

    async def _row(self, job_id: str) -> dict[str, Any]:
        row = await self.pg.db.one("SELECT * FROM build_jobs WHERE id=?", (job_id,))
        if row is None:
            raise not_found("build")
        return row

    async def load(self, job_id: str) -> dict[str, Any]:
        row = await self._row(job_id)
        state = loads(row["state"], {})
        return {**row, "state": state, "touched": loads(row["touched"], [])}

    async def save(
        self,
        job: dict[str, Any],
        *,
        event: str = "stage_changed",
        consumed: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write ``job``. Keys requests patch while a step runs (:data:`PATCHED_KEYS`) keep their
        stored value, read in the same transaction, so a step saving the copy it loaded earlier
        can't undo a patch that landed in between. ``consumed`` names patched keys this save
        replaces on purpose, with the value the step read: the replacement lands only if the key
        hasn't changed since (a newer request stays for the next step)."""
        stamp = now()
        state = job["state"]

        def write(c: Any) -> None:
            row = c.execute("SELECT state FROM build_jobs WHERE id=?", (job["id"],)).fetchone()
            stored = loads(row["state"], {}) if row is not None else {}
            for key in PATCHED_KEYS:
                if key not in stored:
                    continue
                if consumed is not None and key in consumed and stored[key] == consumed[key]:
                    continue
                state[key] = stored[key]
            c.execute(
                "UPDATE build_jobs SET stage=?, status=?, argv=?, session_id=?, touched=?, state=?,"
                " cost_usd=?, duration_ms=?, updated_at=?, finished_at=? WHERE id=?",
                (
                    job["stage"],
                    job["status"],
                    job.get("argv"),
                    job.get("session_id"),
                    dumps(job.get("touched") or []),
                    dumps(state),
                    job.get("cost_usd"),
                    job.get("duration_ms"),
                    stamp,
                    job.get("finished_at"),
                    job["id"],
                ),
            )

        await self.pg.db.write(write)
        job["updated_at"] = stamp
        view = self.view(job)
        self.pg.hub.publish(f"build:{job['id']}", event, view)
        return view

    def view(self, job: dict[str, Any]) -> dict[str, Any]:
        st = job["state"]
        tail = log_tail(self.folder(job["id"]) / "log.txt", LOG_TAIL)
        return {
            "id": job["id"],
            "kind": job["kind"],
            "connector_id": job["connector_id"],
            "stage": job["stage"],
            "status": job["status"],
            "busy": self._owner == job["id"],
            "can": build_flow.allowed(job, slot_free=self._owner is None),
            "created_at": job["created_at"],
            "updated_at": job.get("updated_at"),
            "finished_at": job.get("finished_at"),
            "cost_usd": job.get("cost_usd"),
            "duration_ms": job.get("duration_ms"),
            "touched": job.get("touched") or [],
            "log": tail,
            **{k: v for k, v in st.items() if k not in ("edits",)},
        }

    # ---- create ------------------------------------------------------------------------
    async def create(self, kind: str, connector_id: str) -> dict[str, Any]:
        if kind not in ("cli", "ai"):
            raise validation("kind must be cli or ai")
        connector_id = (connector_id or "").strip()
        if connector_id and not CONNECTOR_ID.match(connector_id):
            raise validation("Connector id: lowercase letters, digits and _; starts with a letter.")
        if kind == "ai" and not claude_harness.available():
            raise PlaygroundError(
                PLAYGROUND_CLAUDE_UNAVAILABLE,
                "Build with AI needs Claude Code: install it (or set NW_CLAUDE_BIN) and log in.",
            )
        job_id, stamp = new_id("build"), now()
        folder = self.folder(job_id)
        folder.mkdir(parents=True, exist_ok=True)
        state: dict[str, Any] = {
            # MCP host and wheels off by default (the page defaults to the same): the playground
            # serves connectors over its in-process MCP server, so neither is needed to use them.
            "options": {"wiring": True, "mcp": False, "wheels": False, "replace": False},
            "spec": None,
            "command": None,
            "actions": [],
            "expose": None,
            "checks": [],
            "not_checked": [],
            "gate": None,
            "repairs": [],
            "blocked_host": None,
            "spec_fix": None,
            "checks_passed": None,
            "publish": None,
            "error": None,
            "edits": {},
        }
        if kind == "ai":
            state.update(
                {
                    "resources": [],
                    "links": [],
                    "notes": "",
                    "model": claude_harness.DEFAULT_MODEL,
                    "review": None,
                    "answers": {},
                    "let_agent_decide": False,
                    "checklist": [],
                    "left_out": [],
                    "pending_actions": None,
                    "workdir": None,
                }
            )
        await self.pg.db.execute(
            "INSERT INTO build_jobs (id, kind, connector_id, stage, status, folder, touched, state, created_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                kind,
                connector_id,
                "generate" if kind == "cli" else "resources",
                "idle",
                str(folder),
                "[]",
                dumps(state),
                stamp,
                stamp,
            ),
        )
        return self.view(await self.load(job_id))

    async def list(self) -> list[dict[str, Any]]:
        rows = await self.pg.db.all(
            "SELECT id, kind, connector_id, stage, status, created_at, updated_at FROM build_jobs"
            " ORDER BY created_at DESC LIMIT 50"
        )
        return rows

    def _slot_free(self) -> None:
        if self._owner is not None or self.runner.busy():
            raise PlaygroundError(
                PLAYGROUND_BUSY, "Another build step is running. Wait for it or cancel it."
            )

    def _guard(self, job: dict[str, Any], event: str) -> None:
        """An instant edit: the slot must be free and the flow must allow ``event``."""
        self._slot_free()
        build_flow.check(job, event)

    async def _launch(self, job: dict[str, Any], event: str, work: Any) -> dict[str, Any]:
        """Start a background step: claim the slot (no await between check and claim), mark the
        job running, save, then run ``work()`` (a coroutine factory) as the job's task."""
        build_flow.check(job, event)
        self._slot_free()
        job_id = job["id"]
        self._owner = job_id
        self._cancelling.discard(job_id)
        try:
            build_flow.start(job, event)
            job["state"]["run_started_at"] = now()
            view = await self.save(job)
        except BaseException:
            self._owner = None
            raise
        self._start(job_id, work)
        return view

    def _start(self, job_id: str, work: Any) -> None:
        async def wrapped() -> None:
            try:
                await work()
            except asyncio.CancelledError:
                pass  # shutdown: the next start marks it interrupted
            except Exception as exc:  # noqa: BLE001 - surface as a failed step
                logger.exception("build step failed")
                await self._finish_step(job_id, ok=False, error=f"{type(exc).__name__}: {exc}")
            finally:
                # A step that returned without settling (or was cancelled between commands).
                try:
                    job = await self.load(job_id)
                    if job["status"] == build_flow.RUNNING:
                        await self._finish_step(job_id, ok=False, error="The step stopped.")
                except Exception:  # noqa: BLE001
                    logger.exception("build step settle failed")
                self._cancelling.discard(job_id)
                self._tasks.pop(job_id, None)
                if self._owner == job_id:
                    self._owner = None
            # The settled view went out while this step still held the slot, so its `can`
            # left out the steps that need it (Publish after Test): send it again now.
            await self._rebroadcast(job_id)
            await self._apply_pending(job_id)

        self._tasks[job_id] = asyncio.create_task(wrapped(), name=f"nw-build-{job_id}")

    async def _rebroadcast(self, job_id: str) -> None:
        try:
            job = await self.load(job_id)
        except PlaygroundError:
            return
        self.pg.hub.publish(f"build:{job_id}", "stage_changed", self.view(job))

    async def _finish_step(
        self,
        job_or_id: dict[str, Any] | str,
        *,
        ok: bool,
        error: str | None = None,
        event: str = "build_finished",
    ) -> dict[str, Any]:
        """Settle the running step: ok, or cancelled when a Cancel was asked for, else failed."""
        job = await self.load(job_or_id) if isinstance(job_or_id, str) else job_or_id
        if ok:
            outcome = "ok"
        elif job["id"] in self._cancelling:
            outcome, error = "cancelled", "Cancelled."
        else:
            outcome = "failed"
        build_flow.finish(job, outcome, error)
        if job["status"] == build_flow.PUBLISHED:
            job["finished_at"] = now()
        return await self.save(job, event=event)

    async def run_cmd(self, job_id: str, argv: list[str], **kw: Any) -> int:
        """Run one command for ``job_id``'s step; ``-1`` without starting it once Cancel was asked."""
        if job_id in self._cancelling:
            return -1
        code = await self.runner.run(job_id, argv, **kw)
        return -1 if job_id in self._cancelling else code

    async def _apply_pending(self, job_id: str) -> None:
        """Leave-out/restore requests that arrived while a step ran apply once it ends."""
        try:
            job = await self.load(job_id)
        except PlaygroundError:
            return
        pending = job["state"].get("pending_actions") or {}
        if job["kind"] != "ai" or not (pending.get("leave_out") or pending.get("restore")):
            return
        if job["status"] != build_flow.SUCCEEDED:
            return  # a failed/cancelled step: the user decides what runs next
        if self._owner is not None or build_flow.refusal(job, "actions") is not None:
            return
        # Refused (the slot was taken meanwhile): the request stays pending for the next step.
        with contextlib.suppress(PlaygroundError):
            await self._launch(job, "actions", lambda: claude_harness.apply_actions(self, job_id))

    def _log(self, job_id: str) -> Any:
        def on_line(line: str) -> None:
            self.pg.hub.publish(f"build:{job_id}", "log_line", {"line": line})

        return on_line

    def _clear_log(self, job_id: str) -> None:
        """A new run starts with an empty Output: drop the previous run's log."""
        (self.folder(job_id) / "log.txt").unlink(missing_ok=True)
        self.pg.hub.publish(f"build:{job_id}", "log_cleared", {})

    def _note(self, job_id: str, line: str) -> None:
        log_file = self.folder(job_id) / "log.txt"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        self.pg.hub.publish(f"build:{job_id}", "log_line", {"line": line})

    # ---- spec (CLI) --------------------------------------------------------------------
    async def set_spec(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "set_spec")
        folder = self.folder(job_id)
        for old in folder.glob("spec*"):  # spec.* and the AI-repaired spec-fixed.yaml
            old.unlink()
        if body.get("url"):
            # The CLI downloads it (and any files a split spec refers to) through its own
            # destination checks; the playground only keeps the URL.
            url = str(body["url"]).strip()
            if not url.lower().startswith("https://"):
                raise validation("Links must be https:// URLs.")
            path_or_url, size = url, None
            filename = Path(raw_spec_url(url).split("?", 1)[0]).name or "openapi"
            source = {"source": "url", "url": url}
        else:
            filename = Path(str(body.get("filename") or "spec.yaml")).name
            if not filename.lower().endswith((".json", ".yaml", ".yml")):
                raise validation("Spec files are .json or .yaml")
            content = str(body.get("content") or "")
            if not content.strip():
                raise validation("The spec is empty.")
            if len(content.encode()) > SPEC_MAX:
                raise validation("Specs are limited to 10 MB.")
            problem = await asyncio.to_thread(spec_problem, content)
            if problem:
                raise validation(problem)
            refs = file_refs(await asyncio.to_thread(parse_spec, content))
            if refs:
                raise validation(
                    f"This spec refers to other files ({', '.join(sorted(refs)[:3])}…). Give "
                    "its URL instead (the CLI fetches them), or upload a single-file spec."
                )
            ext = ".json" if content.lstrip().startswith("{") else ".yaml"
            local = folder / f"spec{ext}"
            local.write_text(content, encoding="utf-8")
            path_or_url, size = str(local), len(content.encode())
            source = {"source": "upload"}
        # Replacing the spec clears the last run.
        (folder / "log.txt").unlink(missing_ok=True)
        st = job["state"]
        st.update(
            {
                "spec": {
                    "filename": filename,
                    "size": size,
                    "path": path_or_url,
                    **source,
                },
                "actions": [],
                "checks": [],
                "not_checked": [],
                "gate": None,
                "repairs": [],
                "blocked_host": None,
                "spec_fix": None,
                "checks_passed": None,
                "error": None,
                "command": None,
            }
        )
        build_flow.apply(job, "set_spec")
        return await self.save(job)

    def existing(self, connector_id: str) -> list[str]:
        return [rel for rel in connector_dirs(connector_id) if (REPO / rel).exists()]

    def gen_all_argv(self, connector_id: str, spec_path: str, opts: dict[str, Any]) -> list[str]:
        argv = uv_argv("nw", "gen-all", "--connector-id", connector_id, "--path", spec_path)
        if not opts.get("wheels"):
            argv.append("--no-wheel")
        if not opts.get("mcp"):
            argv.append("--no-mcp")
        if not opts.get("wiring", True):
            argv.append("--no-wire")
        if opts.get("replace"):
            argv.append("--force")
        return argv

    async def generate(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "generate")
        st = job["state"]
        cid = str(body.get("connector_id") or job["connector_id"] or "").strip()
        if not CONNECTOR_ID.match(cid):
            raise validation("Connector id: lowercase letters, digits and _; starts with a letter.")
        if not st.get("spec"):
            raise validation("Add a spec first (upload a file or paste a URL).")
        opts = {
            **st["options"],
            **{
                k: bool(v)
                for k, v in (body.get("options") or {}).items()
                if k in ("mcp", "wheels", "replace")
            },
        }
        opts["wiring"] = True  # config wiring is always on (no longer an option)
        if opts["mcp"]:
            # The MCP host bundles the connector's wheels: gen-all refuses --no-wheel without them.
            opts["wheels"] = True
        existing = self.existing(cid)
        if existing and not opts["replace"]:
            raise validation(
                f"{cid} already exists. Tick Replace existing to overwrite it.",
                {"existing": existing},
            )
        job["connector_id"] = cid
        await self.pg.db.execute("UPDATE build_jobs SET connector_id=? WHERE id=?", (cid, job_id))
        argv = self.gen_all_argv(cid, st["spec"]["path"], opts)
        st.update(
            {
                "options": opts,
                "command": display_command(argv),
                "error": None,
                "blocked_host": None,
                "spec_fix": None,
            }
        )
        job["argv"] = dumps(argv)
        self._clear_log(job_id)
        return await self._launch(job, "generate", lambda: self._run_generate(job_id, argv, opts))

    async def allow_host(self, job_id: str) -> dict[str, Any]:
        """Add the spec's blocked host to the egress allowlist (after the user said yes), re-run."""
        job = await self.load(job_id)
        st = job["state"]
        host = st.get("blocked_host")
        if not host or not _HOSTNAME.fullmatch(host):
            raise validation("There is no blocked host to add.")
        add_allowed_host(host, REPO / ".env")
        return await self.generate(
            job_id, {"connector_id": job["connector_id"], "options": st["options"]}
        )

    async def ai_fix(self, job_id: str) -> dict[str, Any]:
        """Ask the agent to repair a spec the generator rejected (a Tier 1/2 defect)."""
        job = await self.load(job_id)
        st = job["state"]
        if not claude_harness.available():
            raise PlaygroundError(
                PLAYGROUND_CLAUDE_UNAVAILABLE,
                "Fixing a spec with AI needs Claude Code: install it (or set NW_CLAUDE_BIN) and log in.",
            )
        if job["status"] != build_flow.FAILED or not st.get("spec") or st.get("blocked_host"):
            raise validation("Only a failed build with a spec can be fixed with AI.")
        evidence = "\n".join(log_tail(self.folder(job_id) / "log.txt", 25))
        # start() clears the error; keep it to show (the log's own "error:" line says the cause).
        cause = next((x for x in reversed(evidence.splitlines()) if x.startswith("error:")), None)
        st["spec_fix"] = {"error": cause or st.get("error")}
        return await self._launch(job, "ai_fix", lambda: self._run_ai_fix(job_id, evidence))

    async def _run_ai_fix(self, job_id: str, evidence: str) -> None:
        folder = self.folder(job_id)
        try:
            job = await self.load(job_id)
            text = await self._spec_text(job)
            changes, reason = await claude_harness.run_spec_fix(self, job_id, text, evidence)
            if reason is None:
                reason = await self._recheck(job_id, text)
        except PlaygroundError as exc:
            changes, reason = [], str(exc)
        job = await self.load(job_id)
        if job_id in self._cancelling:
            job["state"]["spec_fix"] = None
            await self._finish_step(job, ok=False)
            return
        fix = job["state"]["spec_fix"] or {}
        job["state"]["spec_fix"] = (
            {**fix, "status": "cannot", "reason": reason}
            if reason
            else {**fix, "status": "fixed", "changes": changes}
        )
        if reason:
            (folder / "spec-fixed.yaml").unlink(missing_ok=True)
        await self._finish_step(job, ok=True)

    async def _spec_text(self, job: dict[str, Any]) -> str:
        spec = job["state"]["spec"]
        if spec.get("source") == "url":
            text, _ = await fetch_text(spec["url"], SPEC_MAX)
        else:
            text = await asyncio.to_thread(Path(spec["path"]).read_text, encoding="utf-8")
        try:
            refs = file_refs(await asyncio.to_thread(parse_spec, text))
        except Exception:  # noqa: BLE001 - a YAML/JSON syntax error
            raise validation("The spec can't be parsed, so it can't be repaired here.") from None
        if refs:
            raise validation("This spec refers to other files, so it can't be repaired here.")
        return text

    async def _recheck(self, job_id: str, original: str) -> str | None:
        """Why the repaired copy can't be trusted (None = it can): it must pass the same
        check-only run, and must still have every operation the original had."""
        folder = self.folder(job_id)
        job = await self.load(job_id)
        report, scratch = folder / "report-fixed.json", folder / "scratch-fixed"
        code = await self.run_cmd(
            job_id,
            claude_harness.check_only_argv(
                str(folder / "spec-fixed.yaml"), job["connector_id"], str(scratch), str(report)
            ),
            cwd=folder,
            log_file=folder / "log.txt",
            on_line=self._log(job_id),
            timeout=600,
        )
        gate = read_gate(report)
        shutil.rmtree(scratch, ignore_errors=True)
        if code != 0 or not (gate or {}).get("ok"):
            return "the repaired spec still fails the check: " + str(
                (gate or {}).get("message") or f"exit code {code}"
            )
        fixed = (folder / "spec-fixed.yaml").read_text(encoding="utf-8")
        before, after = _operations(original), _operations(fixed)
        return (
            f"the repair removed operations ({before} before, {after} after)"
            if after < before
            else None
        )

    async def apply_spec_fix(self, job_id: str) -> dict[str, Any]:
        """The user said yes: run the build again on the repaired copy (the original is kept)."""
        job = await self.load(job_id)
        st = job["state"]
        fixed = self.folder(job_id) / "spec-fixed.yaml"
        if (st.get("spec_fix") or {}).get("status") != "fixed" or not fixed.is_file():
            raise validation("There is no repaired spec to run.")
        st["spec"] = {**st["spec"], "path": str(fixed), "repaired": True}
        await self.save(job)
        return await self.generate(
            job_id, {"connector_id": job["connector_id"], "options": st["options"]}
        )

    async def _run_generate(self, job_id: str, argv: list[str], opts: dict[str, Any]) -> None:
        job = await self.load(job_id)
        cid = job["connector_id"]
        edits = EditLog.from_dict(job["state"].get("edits"))
        # Copies and hashes whole packages: off the event loop (SSE streams keep flowing).
        await asyncio.to_thread(
            snapshot_before,
            edits,
            self.folder(job_id) / "backup",
            list(WIRED_FILES),
            connector_dirs(cid),
            replace=bool(opts.get("replace")),
        )
        job["state"]["edits"] = edits.as_dict()
        await self.save(job)
        self._note(job_id, f"$ {display_command(argv)}")
        t0 = time.monotonic()
        code = await self.run_cmd(
            job_id,
            argv,
            cwd=REPO,
            log_file=self.folder(job_id) / "log.txt",
            on_line=self._log(job_id),
            timeout=GEN_TIMEOUT,
        )
        job = await self.load(job_id)
        await asyncio.to_thread(snapshot_after, edits)
        job["state"]["edits"] = edits.as_dict()
        job["touched"] = edits.touched()
        job["duration_ms"] = int((time.monotonic() - t0) * 1000)
        if code != 0:
            error = {-2: "Timed out after 30 minutes."}.get(
                code, f"nw gen-all exited with code {code}. The log shows why."
            )
            # The log line names no host: it is the spec URL's (split-spec files share it).
            spec_url = (job["state"].get("spec") or {}).get("url") or ""
            if "not on the egress allowlist" in "\n".join(
                log_tail(self.folder(job_id) / "log.txt", 20)
            ):
                job["state"]["blocked_host"] = urlsplit(spec_url).hostname
            await self._finish_step(job, ok=False, error=error)
            return
        await self.save(job)  # the edit record must survive for Discard
        actions = await self._actions(job_id, cid, None)
        job = await self.load(job_id)
        report = REPO / "packages" / "connectors" / cid / "report.json"
        job["state"]["gate"] = read_gate(report)
        job["state"]["repairs"] = read_repairs(report)
        job["state"]["actions"] = actions
        await self._finish_step(job, ok=job_id not in self._cancelling)

    async def _actions(self, job_id: str, cid: str, src: str | None) -> list[dict[str, Any]]:
        out = await self._child_json(
            job_id,
            ["actions", "--connector-id", cid] + (["--src", src] if src else []),
            env=self._check_env(cid, None, src),
        )
        if isinstance(out, list):
            (self.folder(job_id) / "actions.json").write_text(json.dumps(out), encoding="utf-8")
            return out
        return []

    def _check_env(self, cid: str, profile: str | None, src: str | None) -> dict[str, str]:
        env = {
            "NW_ALLOWED_CONNECTORS": cid,
            "NW_MULTITENANCY_ENABLED": "true",
            "NW_REST_LOAD_DOTENV": "false",
            "NW_CONFIG_BOOTSTRAP_YAML": "true",
            "NW_RATE_LIMIT_DISABLED": "true",
            "PYTHONPATH": os.pathsep.join([str(REPO / "src"), str(REPO)]),
        }
        if src:
            yaml_path = Path(src).parent / "check-connectors.yaml"
            yaml_path.write_text(
                f'connectors:\n  {cid}:\n    enabled: true\n    exposed_via: ["rest", "mcp"]\n',
                encoding="utf-8",
            )
            env["NW_CONFIG_PATH"] = str(yaml_path)
            env["PYTHONPATH"] = os.pathsep.join([str(Path(src) / "src"), env["PYTHONPATH"]])
        else:
            env["NW_CONFIG_PATH"] = str(REPO / "config" / "connectors.yaml")
        if profile:
            env["NW_EXPOSE_PROFILE"] = profile
        else:
            env["NW_EXPOSE_PROFILE"] = ""
        return env

    async def _child_json(self, job_id: str, args: list[str], *, env: dict[str, str]) -> Any:
        """Run ``playground.api.build_checks`` in a child process; parse its last JSON line."""
        lines: list[str] = []
        argv = [sys.executable, "-m", "playground.api.build_checks", *args]

        def keep(line: str) -> None:
            lines.append(line)

        code = await self.run_cmd(
            job_id,
            argv,
            cwd=REPO,
            log_file=self.folder(job_id) / "checks.log",
            on_line=keep,
            env=env,
            timeout=600,
        )
        for line in reversed(lines):
            if line.startswith(("{", "[")):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    break
        self._note(job_id, f"(checks exited with {code}; see checks.log)")
        return None

    # ---- expose (CLI) ------------------------------------------------------------------
    async def expose_preview(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from nw_cli.expose import ExposeError, expand

        folder = self.folder(job_id)
        actions_file = folder / "actions.json"
        if not actions_file.is_file():
            raise validation("Generate the connector first.")
        acts = json.loads(actions_file.read_text(encoding="utf-8"))
        metas = {
            a["name"]: SimpleNamespace(
                http_method=a["method"], http_path=a["path"], tags=tuple(a["tags"])
            )
            for a in acts
        }
        select = [s for s in (body.get("select") or []) if str(s).strip()] or ["name:*"]
        exclude = [s for s in (body.get("exclude") or []) if str(s).strip()]
        if body.get("exclude_delete") and any((a["method"] or "") == "DELETE" for a in acts):
            exclude.append("method:DELETE")
        try:
            chosen = expand(metas, select, exclude)
        except ExposeError as exc:
            return {"ok": False, "error": str(exc), "count": 0, "total": len(acts), "actions": []}
        q = str(body.get("q") or "").lower()
        listed = [a for a in acts if a["name"] in set(chosen) and (not q or q in a["name"].lower())]
        return {
            "ok": True,
            "error": None,
            "count": len(chosen),
            "total": len(acts),
            "select": select,
            "exclude": exclude,
            "actions": listed[:200],
            "deletes": sum(1 for a in acts if (a["method"] or "") == "DELETE"),
        }

    async def expose_save(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "expose")
        profile = str(body.get("profile") or "").strip()
        if not PROFILE_NAME.match(profile):
            raise validation("Profile name: lowercase letters, digits, - and _.")
        preview = await self.expose_preview(job_id, body)
        if not preview["ok"]:
            raise validation(preview["error"])
        self._clear_log(job_id)
        cid = job["connector_id"]
        argv = uv_argv("nw", "expose", "new", cid, profile, "--force")
        for s in preview["select"]:
            argv += ["--select", s]
        for x in preview["exclude"]:
            argv += ["--exclude", x]

        async def run() -> None:
            j = await self.load(job_id)
            edits = EditLog.from_dict(j["state"].get("edits"))
            backup = self.folder(job_id) / "backup"
            rel = f"expose/{cid}/{profile}.yaml"

            def before() -> None:
                snapshot_before(edits, backup, [], [f"expose/{cid}"], replace=False)
                snapshot_before(edits, backup, [rel], [], replace=False)

            await asyncio.to_thread(before)
            j["state"]["edits"] = edits.as_dict()
            await self.save(j)  # recorded before it runs, so Discard cleans up even a crash
            self._note(job_id, f"$ {display_command(argv)}")
            code = await self.run_cmd(
                job_id,
                argv,
                cwd=REPO,
                log_file=self.folder(job_id) / "log.txt",
                on_line=self._log(job_id),
                timeout=300,
            )
            j = await self.load(job_id)
            await asyncio.to_thread(snapshot_after, edits)
            j["state"]["edits"] = edits.as_dict()
            j["touched"] = edits.touched()
            if code == 0:
                j["state"]["expose"] = {
                    "profile": profile,
                    "select": preview["select"],
                    "exclude": preview["exclude"],
                    "count": preview["count"],
                    "total": preview["total"],
                    "hint": f"NW_EXPOSE_PROFILE={profile}",
                }
                await self._finish_step(j, ok=True)
            else:
                await self._finish_step(
                    j, ok=False, error=f"nw expose new exited with code {code}."
                )

        return await self._launch(job, "expose", run)

    async def skip_expose(self, job_id: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "skip_expose")
        job["state"].update({"expose": None, "checks": [], "checks_passed": None})
        build_flow.apply(job, "skip_expose")
        return await self.save(job)

    # ---- test --------------------------------------------------------------------------
    async def test(self, job_id: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "test")
        if job["kind"] == "ai" and not job["state"].get("actions"):
            raise validation("Build the connector first.")
        job["state"]["checks"] = []
        self._clear_log(job_id)
        return await self._launch(job, "test", lambda: self._run_checks(job_id))

    async def _run_checks(self, job_id: str) -> None:
        job = await self.load(job_id)
        cid = job["connector_id"]
        st = job["state"]
        src = st.get("scratch") if job["kind"] == "ai" else None
        report = (
            Path(st["scratch_report"])
            if src and st.get("scratch_report")
            else REPO / "packages" / "connectors" / cid / "report.json"
        )
        gate = read_gate(report)
        checks = [
            {
                "id": "gate",
                "label": "Generator gate: import smoke + generated tests",
                "status": "passed" if gate and gate.get("ok") else "failed",
                "detail": (gate or {}).get("message")
                or ("passed" if gate and gate.get("ok") else "no report.json"),
                "fix": None
                if gate and gate.get("ok")
                else (
                    "Fix and retest"
                    if job["kind"] == "ai"
                    else "Check the spec, then Generate again."
                ),
            }
        ]
        self.pg.hub.publish(f"build:{job_id}", "check_result", checks[0])
        profile = (st.get("expose") or {}).get("profile")
        out = await self._child_json(
            job_id,
            ["checks", "--connector-id", cid]
            + (["--src", src] if src else [])
            + (["--profile", profile] if profile else []),
            env=self._check_env(cid, profile, src),
        )
        for c in (out or {}).get("checks", []):
            checks.append(c)
            self.pg.hub.publish(f"build:{job_id}", "check_result", c)
        if out is None:
            checks.append(
                {
                    "id": "checks",
                    "label": "Connector checks",
                    "status": "failed",
                    "detail": "The check process failed; see checks.log in the job folder.",
                    "fix": None,
                }
            )
        job = await self.load(job_id)
        job["state"]["checks"] = checks
        job["state"]["not_checked"] = (out or {}).get("not_checked", [])
        job["state"]["gate"] = gate
        passed = all(c["status"] == "passed" for c in checks)
        job["state"]["checks_passed"] = passed
        await self._finish_step(
            job,
            ok=passed and job_id not in self._cancelling,
        )  # failed checks show in the list, not as an error

    # ---- publish / discard / cancel ----------------------------------------------------
    async def publish(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "publish")
        if not job["state"].get("checks_passed"):
            raise validation("Every check that ran must pass before Publish.")
        tenants = [str(t) for t in (body.get("tenants") or []) if str(t).strip()]
        self._clear_log(job_id)
        return await self._launch(job, "publish", lambda: self._run_publish(job_id, tenants))

    async def _run_publish(self, job_id: str, tenants: list[str]) -> None:
        job = await self.load(job_id)
        cid = job["connector_id"]
        if job["kind"] == "ai":
            # Nothing touched the repo before Publish: now the real gen-all on the final spec.
            spec = self.folder(job_id) / "draft-openapi.yaml"
            opts = {
                "wiring": True,
                "mcp": False,
                "wheels": False,
                "replace": bool(self.existing(cid)),
            }
            argv = self.gen_all_argv(cid, str(spec), opts)
            edits = EditLog.from_dict(job["state"].get("edits"))
            await asyncio.to_thread(
                snapshot_before,
                edits,
                self.folder(job_id) / "backup",
                list(WIRED_FILES),
                connector_dirs(cid),
                replace=opts["replace"],
            )
            job["state"]["edits"] = edits.as_dict()  # recorded before gen-all runs (see Discard)
            job["state"]["command"] = display_command(argv)
            await self.save(job)
            self._note(job_id, f"$ {display_command(argv)}")
            code = await self.run_cmd(
                job_id,
                argv,
                cwd=REPO,
                log_file=self.folder(job_id) / "log.txt",
                on_line=self._log(job_id),
                timeout=GEN_TIMEOUT,
            )
            job = await self.load(job_id)
            await asyncio.to_thread(snapshot_after, edits)
            job["state"]["edits"] = edits.as_dict()
            job["touched"] = edits.touched()
            if code != 0:
                await self._finish_step(job, ok=False, error=f"nw gen-all exited with code {code}.")
                return
            await self.save(job)  # the edit record must survive for Discard
        if job_id in self._cancelling:
            await self._finish_step(job, ok=False)
            return
        factory = self.pg.factory()
        try:
            await asyncio.to_thread(hot_load, factory, cid)
        except Exception as exc:  # noqa: BLE001
            await self._finish_step(
                job, ok=False, error=f"Hot-load failed: {exc}. Restart the playground to load it."
            )
            return
        self.pg.catalog.clear(cid)
        if self.pg.chat is not None:
            self.pg.chat.reset_tools()
        job = await self.load(job_id)
        job["state"]["publish"] = {
            "tenants": tenants,
            "published_at": now(),
            "restart_note": "Public REST routes and /docs list it after the next restart.",
            "profile_hint": (job["state"].get("expose") or {}).get("hint"),
        }
        # Loaded is loaded: a Cancel that arrives now can't take it back.
        await self._finish_step(job, ok=True)

    async def _stop(self, job_id: str, *, force: bool = False) -> bool:
        """Ask the running step to stop and wait for it; False if it is still running.

        ``force`` (Discard): a step that hasn't stopped after the grace period is cancelled
        outright; its command is killed with it, and Discard settles its half-written edits.
        """
        task = self._tasks.get(job_id)
        if task is None:
            return True
        self._cancelling.add(job_id)
        self.runner.cancel(job_id)
        await asyncio.wait({task}, timeout=STOP_GRACE)
        if not task.done() and force:
            logger.warning("build %s: step didn't stop; cancelling it", single_line(job_id))
            task.cancel()
            await asyncio.wait({task}, timeout=STOP_GRACE)
        if task.done():
            self._cancelling.discard(job_id)  # it may have ended before it saw the request
            return True
        return False

    async def discard(self, job_id: str) -> dict[str, Any]:
        job = await self.load(job_id)
        if job["status"] == build_flow.DISCARDED:
            return self.view(job)  # discarding twice is a no-op
        if not await self._stop(job_id, force=True):
            # Only a step stuck outside Python's reach (a hung thread) gets here; its command
            # is already dead, so reverting now is still the cleanest state we can reach.
            logger.warning(
                "build %s: discarding while its step is still winding down", single_line(job_id)
            )
        job = await self.load(job_id)
        result = await asyncio.to_thread(revert, EditLog.from_dict(job["state"].get("edits")))
        # Published at some point (maybe regenerated since): it is still loaded in this server.
        was_published = bool(job["state"].get("publish"))
        job["state"]["discard"] = {
            **result,
            "note": "The connector stays loaded in this server until it restarts."
            if was_published
            else None,
        }
        job["state"]["edits"] = {}
        job["touched"] = []
        build_flow.discard(job)
        job["finished_at"] = now()
        workdir = job["state"].get("workdir")
        if workdir:
            await asyncio.to_thread(shutil.rmtree, workdir, ignore_errors=True)
        return await self.save(job, event="build_finished")

    async def cancel(self, job_id: str) -> dict[str, Any]:
        """Stop the running step. It settles as ``cancelled`` (never ``failed``) whenever it ends:
        mid-command, between commands, or before its next command starts."""
        await self.load(job_id)
        await self._stop(job_id)
        return self.view(await self.load(job_id))

    async def spec_file(self, job_id: str) -> Path:
        job = await self.load(job_id)
        folder = self.folder(job_id)
        if job["kind"] == "ai":
            path = folder / "draft-openapi.yaml"
        else:
            path = Path((job["state"].get("spec") or {}).get("path") or folder / "missing")
        if not path.is_file():
            raise not_found("spec")
        return path

    # ---- Build with AI -----------------------------------------------------------------
    async def add_resource(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "edit")
        name = Path(str(body.get("name") or "")).name
        if not name.lower().endswith(RESOURCE_EXTS):
            raise validation(f"{name}: use Postman JSON, samples (.json .txt .http), HAR or PDF.")
        try:
            data = base64.b64decode(str(body.get("content_b64") or ""), validate=True)
        except ValueError:
            raise validation("content_b64 isn't valid base64") from None
        if len(data) > RESOURCE_MAX:
            raise validation(f"{name}: files are limited to 20 MB.")
        res = job["state"]["resources"]
        total = sum(r["size"] for r in res if r["name"] != name) + len(data)
        if total > BUILD_MAX:
            raise validation("A build's resources are limited to 50 MB in total.")
        if name.lower().endswith(".pdf") and pdf_pages(data) > PDF_MAX_PAGES:
            raise validation(f"{name}: PDFs are limited to {PDF_MAX_PAGES} pages.")
        folder = self.folder(job_id) / "resources"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        kind = resource_kind(name, data)
        job["state"]["resources"] = [r for r in res if r["name"] != name] + [
            {"name": name, "size": len(data), "kind": kind, "status": "waiting", "findings": []}
        ]
        if not job["connector_id"] and body.get("connector_id"):
            job["connector_id"] = str(body["connector_id"])
        return await self.save(job)

    async def remove_resource(self, job_id: str, name: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "edit")
        (self.folder(job_id) / "resources" / Path(name).name).unlink(missing_ok=True)
        job["state"]["resources"] = [r for r in job["state"]["resources"] if r["name"] != name]
        return await self.save(job)

    async def add_link(self, job_id: str, url: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "edit")
        links = job["state"]["links"]
        if len(links) >= MAX_LINKS:
            raise validation(f"Up to {MAX_LINKS} docs links per build.")
        text, _ = await fetch_text(url, RESOURCE_MAX, html_to_text=True)
        idx = len(links) + 1
        name = f"link-{idx:02d}.txt"
        folder = self.folder(job_id) / "resources"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(f"Source: {url}\n\n{text}", encoding="utf-8")
        links.append({"url": url, "file": name})
        job["state"]["resources"].append(
            {
                "name": name,
                "size": len(text.encode()),
                "kind": "docs link",
                "status": "waiting",
                "findings": [],
                "url": url,
            }
        )
        return await self.save(job)

    async def _patch_state(self, job_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        """Set top-level ``state`` keys in one UPDATE, so a step saving the job concurrently
        neither loses them nor gets its own stage/status overwritten by a stale copy."""
        for key, value in fields.items():
            await self.pg.db.execute(
                "UPDATE build_jobs SET state=json_set(state, ?, json(?)) WHERE id=?",
                (f"$.{key}", dumps(value), job_id),
            )
        view = self.view(await self.load(job_id))
        self.pg.hub.publish(f"build:{job_id}", "stage_changed", view)
        return view

    async def update_ai(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Notes and model apply to the next stage, so they may change while a step runs."""
        job = await self.load(job_id)
        if job["status"] in build_flow.TERMINAL:
            build_flow.check(job, "edit")  # refuses with the reason
        if "connector_id" in body:
            cid = str(body["connector_id"] or "").strip()
            if cid != job["connector_id"]:
                build_flow.check(job, "edit")  # no renaming under a running step
                if cid and not CONNECTOR_ID.match(cid):
                    raise validation(
                        "Connector id: lowercase letters, digits and _; starts with a letter."
                    )
                await self.pg.db.execute(
                    "UPDATE build_jobs SET connector_id=? WHERE id=?", (cid, job_id)
                )
        fields: dict[str, Any] = {}
        if "notes" in body:
            fields["notes"] = str(body["notes"] or "")[:8000]
        if "model" in body:
            from playground.api.routes_models import check_model

            model = str(body["model"] or "").strip() or claude_harness.DEFAULT_MODEL
            problem = await check_model(self.pg, model, allow_claude=True, anthropic_only=True)
            if problem:
                raise validation(problem)
            fields["model"] = model
        return await self._patch_state(job_id, fields)

    async def review(self, job_id: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "review")
        if not job["connector_id"]:
            raise validation("Name the connector first.")
        if not job["state"]["resources"]:
            raise validation(
                "Add at least one resource (a Postman collection, samples, a PDF or a docs link)."
            )
        existing = self.existing(job["connector_id"])
        if existing:
            raise validation(
                f"{job['connector_id']} already exists in this checkout; pick another name.",
                {"existing": existing},
            )
        for r in job["state"]["resources"]:
            r["status"], r["findings"] = "waiting", []
        return await self._launch(job, "review", lambda: claude_harness.run_review(self, job_id))

    async def answers(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "answers")
        if not job["state"].get("review"):
            raise validation("Run the review first.")
        job["state"]["answers"] = {str(k): v for k, v in (body.get("answers") or {}).items()}
        job["state"]["let_agent_decide"] = bool(body.get("let_agent_decide"))
        return await self._launch(job, "answers", lambda: claude_harness.run_build(self, job_id))

    async def set_actions(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Leave actions out (or restore them): now when idle, else after this job's running step."""
        job = await self.load(job_id)
        queued = self._owner == job_id
        if queued:
            if job["stage"] not in ("build", "test", "publish"):
                raise validation("Leave actions out once the connector is built.")
        else:
            self._guard(job, "actions")
        leave = [str(x) for x in body.get("leave_out") or []]
        restore = [str(x) for x in body.get("restore") or []]
        pending = job["state"].get("pending_actions") or {"leave_out": [], "restore": []}
        pending["leave_out"] = sorted(set(pending["leave_out"]) - set(restore) | set(leave))
        pending["restore"] = sorted(set(pending["restore"]) - set(leave) | set(restore))
        view = await self._patch_state(job_id, {"pending_actions": pending})
        if queued:
            if self._owner is None:
                await self._apply_pending(job_id)  # the step ended while this was saved
                return self.view(await self.load(job_id))
            return view  # applied when the running step ends (see _apply_pending)
        job = await self.load(job_id)
        return await self._launch(
            job, "actions", lambda: claude_harness.apply_actions(self, job_id)
        )

    async def fix(self, job_id: str) -> dict[str, Any]:
        job = await self.load(job_id)
        self._guard(job, "fix")
        failed = [c for c in job["state"].get("checks") or [] if c["status"] == "failed"]
        if not failed:
            raise validation("No failed checks to fix.")
        return await self._launch(job, "fix", lambda: claude_harness.run_fix(self, job_id, failed))


_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def _operations(text: str) -> int:
    """How many operations a spec document has (0 when it can't be read)."""
    try:
        paths = parse_spec(text).get("paths") or {}
        return sum(
            1 for item in paths.values() if isinstance(item, dict) for m in item if m in _METHODS
        )
    except Exception:  # noqa: BLE001
        return 0


_HOSTNAME = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_ALLOWED_HOSTS = "NW_REST_ALLOWED_HOSTS"


def add_allowed_host(host: str, env_file: Path) -> None:
    """Add ``host`` to ``NW_REST_ALLOWED_HOSTS`` in ``env_file`` and in this process.

    Both are needed: the build child inherits this process's environment, and ``.env`` never
    overrides a variable that is already set. The file's own list is the base, so a host added
    by hand since the playground started is kept.
    """
    text = ""
    if env_file.is_file():
        with env_file.open(encoding="utf-8", newline="") as f:  # keep the file's line endings
            text = f.read()
    line = re.search(rf"^{_ALLOWED_HOSTS}=(.*?)(\r?)$", text, re.M)
    base = line.group(1).strip().strip("\"'") if line else os.environ.get(_ALLOWED_HOSTS, "")
    hosts = [h for h in re.split(r"[\s,]+", base) if h]
    if host not in (h.lower() for h in hosts):
        hosts.append(host)
    value = ",".join(hosts)
    os.environ[_ALLOWED_HOSTS] = value
    new = f"{_ALLOWED_HOSTS}={value}"
    if line:
        text = text[: line.start()] + new + line.group(2) + text[line.end() :]
    else:
        text += ("" if not text or text.endswith("\n") else "\n") + new + "\n"
    with env_file.open("w", encoding="utf-8", newline="") as f:
        f.write(text)


def log_tail(path: Path, lines: int, chunk: int = 64 * 1024) -> list[str]:
    """``path.read_text().splitlines()[-lines:]``, reading only the end of the file.

    Every job save sends the log tail, and a build log can be megabytes: read a window from the
    end, doubling it until it holds more than ``lines`` lines (the first one may be cut), or the
    whole file. ``[]`` when there is no log yet.
    """
    try:
        with path.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            want = chunk
            while True:
                start = max(0, size - want)
                f.seek(start)
                found = f.read(size - start).decode("utf-8", errors="replace").splitlines()
                if start == 0 or len(found) > lines:
                    return found[-lines:]
                want *= 2
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return []


def hot_load(factory: Any, cid: str) -> None:
    """Load ``cid`` into this server, replacing any earlier version (a re-publish after Run
    again must serve the regenerated code, not the first one).

    ``register_connector`` reloads only ``node_wire_<cid>.logic``, so its other modules
    (schema, models) and instances cached from the old class would stay. Drop both first.
    Playground-only: the factory has no public "evict a connector", so its cached keys are
    read here and dropped through the public per-config ``invalidate_configs``.
    """
    prefix = f"node_wire_{cid}"
    for name in [m for m in sys.modules if m == prefix or m.startswith(prefix + ".")]:
        del sys.modules[name]
    cached = [k for k in list(getattr(factory, "_instances", {})) if k[1] == cid]
    for tenant, _, name in cached:
        factory.invalidate_configs(tenant, cid, [name])
    factory.register_connector(cid)


def resource_kind(name: str, data: bytes) -> str:
    low = name.lower()
    if low.endswith(".pdf"):
        return "PDF"
    if low.endswith(".har"):
        return "HAR"
    if low.endswith(".http"):
        return "HTTP sample"
    if low.endswith(".json"):
        head = data[:4096].decode(errors="ignore")
        if _POSTMAN_SCHEMA.search(head) or '"_postman_id"' in head:
            return "Postman collection"
        if '"log"' in head and '"entries"' in head:
            return "HAR"
        return "JSON sample"
    return "Text"


# A Postman collection names its schema: "schema": "https://schema.getpostman.com/json/...".
_POSTMAN_SCHEMA = re.compile(r'"schema"\s*:\s*"https?://schema\.getpostman\.com/')


def pdf_pages(data: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data))


_GITHUB_BLOB = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$")


def raw_spec_url(url: str) -> str:
    """The raw-file URL for a GitHub or GitLab "blob" page link, else ``url`` unchanged.

    Only used for the file name shown in the UI: ``nw-connector-builder`` does the same rewrite
    when it downloads the spec (a blob link serves the HTML file viewer, not the file).
    """
    url = url.strip()
    m = _GITHUB_BLOB.match(url.split("#", 1)[0])
    if m:
        owner, repo, rest = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{rest.split('?', 1)[0]}"
    return _gitlab_raw(url.split("#", 1)[0]) or url


def _gitlab_raw(url: str) -> str | None:
    """``https://<gitlab host>/<project>/-/raw/<file>`` for a GitLab blob link, else None.

    Split by hand: the equivalent regex backtracks polynomially on crafted URLs.
    """
    if not url.startswith("https://"):
        return None
    host, _, path = url[len("https://") :].partition("/")
    project, sep, file = path.partition("/-/blob/")
    if not sep or "gitlab" not in host or not project or not file:
        return None
    return f"https://{host}/{project}/-/raw/{file}"


def parse_spec(content: str) -> Any:
    import yaml

    return yaml.load(content, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))  # noqa: S506


def file_refs(doc: Any) -> set[str]:
    """Relative file ``$ref`` targets in ``doc`` (``paths/a.yaml#/x`` → ``paths/a.yaml``)."""
    from urllib.parse import urlparse

    out: set[str] = set()
    stack = [doc]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref and not ref.startswith("#"):
                target = ref.split("#", 1)[0]
                if target and not urlparse(target).scheme:
                    out.add(target)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def spec_problem(content: str) -> str | None:
    """Why ``content`` can't be an OpenAPI spec, or None. Checked before the generator runs."""
    import yaml

    head = content.lstrip()[:500].lower()
    if head.startswith("<!doctype html") or head.startswith("<html") or "<html" in head:
        return (
            "That is a web page, not a spec. For a file on GitHub or GitLab, use its Raw link "
            "(blob links are converted automatically)."
        )
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        doc = yaml.load(content, Loader=loader)  # noqa: S506 - a SafeLoader
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(exc, "problem", None) or "it can't be parsed"
        return f"The spec isn't valid YAML or JSON: {problem}{where}."
    if not isinstance(doc, dict) or not ({"openapi", "swagger"} & set(doc)):
        return "This isn't an OpenAPI document: it has no top-level openapi or swagger field."
    return None


async def fetch_text(url: str, limit: int, *, html_to_text: bool = False) -> tuple[str, str]:
    """Download a document once through the runtime's HTTP safety checks (HTTPS + SSRF guard)."""
    import httpx

    from node_wire_runtime.http_safety import assert_safe_destination

    url = url.strip()
    if not url.lower().startswith("https://"):
        raise validation("Links must be https:// URLs.")
    current = url
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
        for _hop in range(5):
            try:
                await assert_safe_destination(current)
            except Exception:  # noqa: BLE001 - SsrfBlockedError
                raise validation("That address is blocked (private or internal network).") from None
            try:
                async with client.stream(
                    "GET", current, headers={"User-Agent": "node-wire-playground"}
                ) as resp:
                    if resp.is_redirect:
                        nxt = str(resp.next_request.url) if resp.next_request else ""
                        if not nxt.lower().startswith("https://"):
                            raise validation("The link redirected to a non-https address.")
                        current = nxt
                        continue
                    if resp.status_code >= 400:
                        raise validation(f"The server answered {resp.status_code}.")
                    chunks, size = [], 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise validation(
                                f"The document is larger than {limit // (1024 * 1024)} MB."
                            )
                        chunks.append(chunk)
                    raw = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
                    ctype = resp.headers.get("content-type", "")
                    break
            except httpx.HTTPError as exc:
                raise validation(f"Couldn't download it: {type(exc).__name__}.") from None
        else:
            raise validation("Too many redirects.")
    if html_to_text and (
        "html" in ctype
        or raw.lstrip().lower().startswith("<!doctype html")
        or "<html" in raw[:500].lower()
    ):
        raw = _html_text(raw)
    name = Path(url.split("?", 1)[0]).name or "download"
    return raw, name


def _html_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|pre)>", "\n", html)
    text = re.sub(r"<[^>]+>", " ", html)
    import html as html_mod

    text = html_mod.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()
