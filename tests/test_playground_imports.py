# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Importing a connector in the playground: preview, install, undo, and surviving a new container.

The zip's own checks are in ``tests/nw_cli/test_bundle.py``.
"""

from __future__ import annotations

import base64
import io
import os
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from nw_cli.bundle import export_connector  # noqa: E402

from playground.api import builds as builds_mod  # noqa: E402
from playground.api import imports, jobs  # noqa: E402
from playground.api.builds import BuildService  # noqa: E402
from playground.api.data import Database  # noqa: E402
from playground.api.errors import PlaygroundError  # noqa: E402
from playground.api.sse import Hub  # noqa: E402

CID = "opensanctions"
LOGIC = f"src/node_wire_{CID}/logic.py"
ZIP = export_connector(REPO, CID).data


def b64(data: bytes) -> dict[str, str]:
    return {"content_b64": base64.b64encode(data).decode()}


def with_logic(suffix: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(ZIP)) as src, zipfile.ZipFile(out, "w") as dst:
        for i in src.infolist():
            dst.writestr(i, src.read(i) + (suffix if i.filename == LOGIC else b""))
    return out.getvalue()


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    for rel, text in {
        "pyproject.toml": "[project]\n",
        "config/connectors.yaml": "connectors:\n  other:\n    enabled: false\n",
        "sample.env": "NW_ALLOWED_CONNECTORS=other\n",
        "scripts/build-packages.sh": "ALL_PACKAGES=(\n  packages/runtime\n)\n",
        ".env": "NW_ALLOWED_CONNECTORS=other\n",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    monkeypatch.setattr(imports, "REPO", root)
    monkeypatch.setattr(jobs, "REPO", root)
    monkeypatch.setenv("NW_PLAYGROUND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "other")
    for name in ("NW_PLAYGROUND_MODE", "NW_EXPOSE_PROFILE", "NW_REST_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    return root


@pytest.fixture()
def loaded(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """What each hot-load found on disk (the real one would load it into this test process)."""
    seen: list[bytes] = []

    def fake(_factory: Any, cid: str) -> None:
        code = (imports.REPO / "src" / f"node_wire_{cid}" / "logic.py").read_bytes()
        seen.append(code)
        if code.endswith(b"# breaks here\n"):
            raise RuntimeError("clashes with something here")

    monkeypatch.setattr(builds_mod, "hot_load", fake)
    return seen


@pytest.fixture()
def svc(tmp_path: Path, repo: Path) -> Any:
    db = Database(tmp_path / "data")
    db.open()
    pg = SimpleNamespace(
        db=db, hub=Hub(), chat=None, factory=lambda: None, catalog=SimpleNamespace(clear=print)
    )
    yield BuildService(pg)
    db.close()


async def run_import(svc: Any, data: bytes, **body: Any) -> dict[str, Any]:
    view = await imports.create(svc, b64(data))
    await imports.install(svc, view["id"], body)
    await svc._tasks[view["id"]]
    return svc.view(await svc.load(view["id"]))


async def test_preview_changes_nothing_then_install_then_discard(
    svc: Any, repo: Path, loaded: list[bytes]
) -> None:
    before = tree(repo)
    view = await imports.create(svc, b64(ZIP))
    assert (view["kind"], view["stage"], view["status"]) == ("import", "preview", "idle")
    assert view["bundle"]["connector_id"] == CID and view["bundle"]["secrets"]
    assert view["bundle"]["problems"] == [] and not view["bundle"]["exists"]
    assert tree(repo) == before

    await imports.install(svc, view["id"], {})
    await svc._tasks[view["id"]]
    view = svc.view(await svc.load(view["id"]))
    assert (view["stage"], view["status"], view["error"]) == ("done", "published", None)
    assert len(loaded) == 1
    assert view["touched"] == [
        "config/connectors.yaml",
        f"packages/connectors/{CID}/",
        "sample.env",
        "scripts/build-packages.sh",
        f"src/node_wire_{CID}/",
    ]
    assert f"NW_ALLOWED_CONNECTORS=other,{CID}\n" in (repo / ".env").read_text()
    assert not (Path(os.environ["NW_PLAYGROUND_DATA_DIR"]) / "connectors").exists(), "local: no"

    view = await imports.discard(svc, view["id"])
    assert view["status"] == "discarded"
    after = tree(repo)
    after[".env"] = before[".env"]  # an allowed id with no connector is ignored
    assert after == before


async def test_a_bad_file_makes_no_job(svc: Any) -> None:
    for body in ({}, {"content_b64": "%%"}, b64(b"hello"), {"content_b64": "A" * 8_000_000}):
        with pytest.raises(PlaygroundError):
            await imports.create(svc, body)
    assert await svc.list() == []


async def test_replace_must_be_asked_for_and_a_failed_load_brings_the_old_one_back(
    svc: Any, repo: Path, loaded: list[bytes]
) -> None:
    assert (await run_import(svc, ZIP))["status"] == "published"
    before = tree(repo)
    view = await imports.create(svc, b64(with_logic(b"\n# breaks here\n")))
    assert view["bundle"]["exists"] and view["bundle"]["installed_version"]
    with pytest.raises(PlaygroundError, match="already exists"):
        await imports.install(svc, view["id"], {})

    view = await run_import(svc, with_logic(b"\n# breaks here\n"), replace=True)
    assert (view["stage"], view["status"]) == ("install", "failed")
    assert "clashes with something here" in view["error"] and "install" in view["can"]
    assert tree(repo) == before and view["touched"] == []
    assert loaded[-1] == before[LOGIC], "the version it replaced is loaded again"

    view = await run_import(svc, with_logic(b"\n# v2\n"), replace=True)
    assert view["status"] == "published"
    await imports.discard(svc, view["id"])
    assert tree(repo) == before


async def test_code_that_does_not_run_here_changes_nothing(
    svc: Any, repo: Path, loaded: list[bytes]
) -> None:
    before = tree(repo)
    view = await run_import(svc, with_logic(b"\nraise RuntimeError('boom')\n"))
    assert view["status"] == "failed" and loaded == []
    assert any("boom" in line for line in view["log"])
    assert tree(repo) == before


@pytest.mark.parametrize("replacing", [False, True])
async def test_killed_in_the_middle_of_the_swap(
    svc: Any, repo: Path, loaded: list[bytes], replacing: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if replacing:
        await run_import(svc, ZIP)
    before = tree(repo)

    async def killed(_job: str, _argv: list[str], **_: Any) -> int:
        for rel in imports._dirs(CID):
            folder = repo / rel
            folder.with_name(folder.name + ".promoting").mkdir()
            if replacing:
                folder.rename(folder.with_name(folder.name + ".bak"))
        (repo / "sample.env").write_text("half", encoding="utf-8")
        return -1

    monkeypatch.setattr(svc, "run_cmd", killed)
    view = await run_import(svc, with_logic(b"\n# v2\n"), replace=True)
    assert view["status"] == "failed"
    assert tree(repo) == before and not list(repo.rglob("*.promoting"))


# ---- deployed ---------------------------------------------------------------------------


@pytest.fixture()
def deployed(monkeypatch: pytest.MonkeyPatch, repo: Path) -> Path:
    monkeypatch.setenv("NW_PLAYGROUND_MODE", "deployed")
    # The image is Linux; Windows' Python can't open sockets without this one.
    monkeypatch.setattr(jobs, "_CHILD_ENV_EXACT", jobs._CHILD_ENV_EXACT | {"SYSTEMROOT"})
    (repo / ".env").unlink()
    return Path(os.environ["NW_PLAYGROUND_DATA_DIR"]) / "connectors" / f"{CID}.zip"


def new_container(repo: Path, fresh: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    """The image's own files again, and the start script's list."""
    for path in [p for p in repo.rglob("*") if p.is_file()]:
        path.unlink()
    for name, content in fresh.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(content)
    for folder in sorted((p for p in repo.rglob("*") if p.is_dir()), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()
    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "other")


async def test_an_import_survives_a_restart_and_a_new_container(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh = tree(repo)
    first = await run_import(svc, ZIP)
    assert first["status"] == "published" and "REST" in first["publish"]["restart_note"]
    installed = tree(repo)

    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "other")  # a restart: same files, list reset
    imports.restore_saved()
    assert tree(repo) == installed and os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"

    new_container(repo, fresh, monkeypatch)
    imports.restore_saved()
    assert tree(repo) == installed and os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"

    second = await run_import(svc, with_logic(b"\n# v2\n"), replace=True)
    assert deployed.read_bytes() != ZIP
    await imports.discard(svc, second["id"])
    assert deployed.read_bytes() == ZIP, "back to the earlier import"
    await imports.discard(svc, first["id"])
    assert not deployed.exists()


async def test_an_import_stays_loaded_when_its_copy_could_not_be_saved(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path
) -> None:
    before = tree(repo)
    deployed.parent.write_text("in the way", encoding="utf-8")  # the folder can't be made
    view = await run_import(svc, ZIP)
    assert (
        view["status"] == "published" and "gone after a restart" in view["publish"]["restart_note"]
    )
    assert loaded == [(repo / LOGIC).read_bytes()], "what is loaded is still on disk"
    await imports.discard(svc, view["id"])
    assert tree(repo) == before


async def test_restore_keeps_a_newer_version_and_skips_what_no_longer_fits(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await run_import(svc, ZIP)
    later = time.time() + 60
    (repo / LOGIC).write_bytes(b"# rebuilt here since\n")
    os.utime(repo / LOGIC, (later, later))
    (deployed.parent / "aaa.zip").write_bytes(b"damaged")
    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "")
    imports.restore_saved()  # the damaged one comes first and stops nothing
    assert (repo / LOGIC).read_bytes() == b"# rebuilt here since\n"
    assert os.environ["NW_ALLOWED_CONNECTORS"] == CID


async def test_a_slow_restore_is_skipped_instead_of_holding_up_the_server(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh = tree(repo)
    await run_import(svc, ZIP)
    new_container(repo, fresh, monkeypatch)

    monkeypatch.setattr(imports, "RESTORE_EACH", 2.0)
    deployed.write_bytes(with_logic(b"\nimport time\ntime.sleep(120)\n"))
    started = time.monotonic()
    imports.restore_saved()
    assert time.monotonic() - started < 60
    assert tree(repo) == fresh and os.environ["NW_ALLOWED_CONNECTORS"] == "other"

    deployed.write_bytes(ZIP)
    monkeypatch.setattr(imports, "RESTORE_EACH", 60.0)
    monkeypatch.setattr(imports, "RESTORE_ALL", 0.0)  # the ones before it used up the time
    imports.restore_saved()
    assert tree(repo) == fresh and os.environ["NW_ALLOWED_CONNECTORS"] == "other"

    monkeypatch.setattr(imports, "RESTORE_ALL", 60.0)  # the next start
    imports.restore_saved()
    assert (repo / LOGIC).is_file() and os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"

    monkeypatch.setattr(imports, "RESTORE_ALL", 0.0)
    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "other")
    imports.restore_saved()  # already in place: costs no time, so it isn't skipped
    assert os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"


# ---- connectors published from a build --------------------------------------------------


async def generated(svc: Any, repo: Path, data: bytes = ZIP) -> str:
    """A CLI build whose generator wrote the connector and whose checks passed."""
    job = await svc.load((await svc.create("cli", CID))["id"])
    edits = jobs.EditLog()
    dirs, backup = imports._dirs(CID), svc.folder(job["id"]) / "backup"
    jobs.snapshot_before(edits, backup, list(jobs.WIRED_FILES), dirs, replace=True)
    imports.import_connector(repo, data, force=True)
    jobs.snapshot_after(edits)
    job["state"].update({"checks_passed": True, "edits": edits.as_dict()})
    job["stage"], job["status"] = "publish", "succeeded"
    await svc.save(job)
    return job["id"]


async def publish(svc: Any, job_id: str) -> dict[str, Any]:
    await svc.publish(job_id, {})
    await svc._tasks[job_id]
    return svc.view(await svc.load(job_id))


async def test_a_published_connector_survives_a_restart_and_a_new_container(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh = tree(repo)
    job_id = await generated(svc, repo)
    assert not deployed.exists(), "not before Publish"
    view = await publish(svc, job_id)
    assert view["status"] == "published" and "REST" in view["publish"]["restart_note"]
    installed = tree(repo)

    monkeypatch.setenv("NW_ALLOWED_CONNECTORS", "other")
    imports.restore_saved()
    assert tree(repo) == installed and os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"
    new_container(repo, fresh, monkeypatch)
    imports.restore_saved()
    assert tree(repo) == installed and os.environ["NW_ALLOWED_CONNECTORS"] == f"other,{CID}"

    await svc.discard(job_id)
    assert not deployed.exists()
    new_container(repo, fresh, monkeypatch)
    imports.restore_saved()
    assert tree(repo) == fresh and os.environ["NW_ALLOWED_CONNECTORS"] == "other"


async def test_discarding_a_build_brings_back_the_import_it_replaced(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path
) -> None:
    await run_import(svc, ZIP)
    job_id = await generated(svc, repo, with_logic(b"\n# v2\n"))
    await publish(svc, job_id)
    (repo / LOGIC).write_bytes((repo / LOGIC).read_bytes() + b"# v3\n")  # Run again
    job = await svc.load(job_id)
    job["stage"], job["status"] = "publish", "succeeded"
    await svc.save(job)
    await publish(svc, job_id)
    with zipfile.ZipFile(deployed) as z:
        assert z.read(LOGIC).endswith(b"# v3\n")
    await svc.discard(job_id)
    assert deployed.read_bytes() == ZIP, "not this build's own first version"


async def test_publish_says_so_when_the_copy_could_not_be_saved(
    svc: Any, repo: Path, loaded: list[bytes], deployed: Path
) -> None:
    job_id = await generated(svc, repo)
    (repo / f"src/node_wire_{CID}/notes.pem").write_text("x", encoding="utf-8")
    view = await publish(svc, job_id)
    assert (
        view["status"] == "published" and "gone after a restart" in view["publish"]["restart_note"]
    )


async def test_publishing_locally_saves_nothing_extra(
    svc: Any, repo: Path, loaded: list[bytes]
) -> None:
    assert (await publish(svc, await generated(svc, repo)))["status"] == "published"
    assert not (Path(os.environ["NW_PLAYGROUND_DATA_DIR"]) / "connectors").exists()
