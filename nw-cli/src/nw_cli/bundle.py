# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""One connector as a ``.zip``: export it, look inside without running it, import it.

The zip holds the connector's two folders plus ``connector.json`` with its ``connectors.yaml``
entry. Shared files are never copied: import adds the connector's own lines to the recipient's.
Tenant configs, secret values and exposure profiles are not part of it.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404  # one fixed argument list below, no shell
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version as installed_version
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from nw_connector_builder.options import header_env_vars
from nw_connector_builder.promote import PromoteError, assert_generator_owned, promote
from nw_connector_builder.wire import (
    _replace_atomically,
    wire_connector_entry,
    wire_sample_env,
)
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from nw_cli.stages import register_all_packages

FORMAT = 1
MANIFEST = "connector.json"
MAX_ZIP = 5 * 1024 * 1024
MAX_UNPACKED = 50 * 1024 * 1024
MAX_FILES = 2000
IMPORT_TIMEOUT = 300.0

CONNECTOR_ID = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PART = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_.\-]*[A-Za-z0-9_])?")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+!_\-]{0,63}")
_ENV_REF = re.compile(r"\$\{([^}:]+)(:-[^}]*)?\}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SECRET_KEY = re.compile(r"(_secret|^secret_key)$")
_ALLOWED_LINE = re.compile(
    r"^(?P<head>[ \t]*(?:export[ \t]+)?NW_ALLOWED_CONNECTORS[ \t]*=[ \t]*)(?P<quote>[\"']?)"
    r"(?P<ids>[^\"'#\r\n]*)",
    re.M,
)
_SUFFIXES = frozenset({".py", ".md", ".toml", ".json"})
_NAMES = frozenset({"LICENSE", "py.typed"})
# Build output and caches; a wheel or MCP host is built again where it is needed.
_SKIP_DIRS = frozenset(
    {"__pycache__", "build", "dist", ".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
)
_SKIP_SUFFIXES = frozenset({".pyc", ".pyd", ".so"})


class BundleError(ValueError):
    """The connector can't be exported, or the file can't be imported; nothing was changed."""


@dataclass(frozen=True)
class Exported:
    filename: str
    data: bytes
    entry: dict[str, Any]
    notes: list[str]


@dataclass
class Inspected:
    connector_id: str
    version: str
    exported_with: str
    entry: dict[str, Any]
    secrets: list[str]
    files: dict[str, bytes] = field(repr=False)
    exists: bool = False
    installed_version: str | None = None
    problems: list[str] = field(default_factory=list)  # each one stops the import
    warnings: list[str] = field(default_factory=list)

    def view(self) -> dict[str, Any]:
        """Everything but the file contents."""
        return {
            "connector_id": self.connector_id,
            "version": self.version,
            "exported_with": self.exported_with,
            "entry": self.entry,
            "secrets": self.secrets,
            "file_count": len(self.files),
            "exists": self.exists,
            "installed_version": self.installed_version,
            "problems": self.problems,
            "warnings": self.warnings,
        }


def _folders(connector_id: str) -> tuple[str, str]:
    return f"src/node_wire_{connector_id}", f"packages/connectors/{connector_id}"


def _known_file(name: str) -> bool:
    return name in _NAMES or Path(name).suffix in _SUFFIXES


# ---- export -----------------------------------------------------------------------------


def _source_files(root: Path, folder: str) -> Iterator[Path]:
    for current, dirs, names in os.walk(root / folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.endswith(".egg-info"))
        for name in sorted(names):
            path = Path(current) / name
            if path.suffix in _SKIP_SUFFIXES:
                continue
            rel = path.relative_to(root).as_posix()
            # Named, not skipped: a file left out silently would be a connector that breaks later.
            if path.is_symlink() or not _known_file(name) or not _PART.fullmatch(name):
                raise BundleError(
                    f"{rel} isn't a file type a connector export carries "
                    f"({', '.join(sorted(_SUFFIXES))}). Move it out of the connector and retry."
                )
            yield path


def _report_base_url(raw: bytes | None) -> str | None:
    """The address in the connector's own OpenAPI spec (``report.json``); hand-written: None."""
    try:
        value = json.loads(raw or b"{}")["summary"]["default_base_url"]
    except (ValueError, KeyError, TypeError):
        return None
    return value if isinstance(value, str) and value else None


def export_connector(root: Path, connector_id: str) -> Exported:
    if not CONNECTOR_ID.fullmatch(connector_id or ""):
        raise BundleError(f"{connector_id!r} is not a valid connector id")
    src, pkg = _folders(connector_id)
    for need in (f"{src}/logic.py", f"{pkg}/pyproject.toml"):
        if not (root / need).is_file():
            raise BundleError(f"{connector_id} can't be exported: {need} is missing")
    config = yaml.safe_load((root / "config" / "connectors.yaml").read_text(encoding="utf-8"))
    entry = ((config or {}).get("connectors") or {}).get(connector_id)
    if not isinstance(entry, dict):
        raise BundleError(
            f"{connector_id} can't be exported: it has no entry in config/connectors.yaml"
        )
    _secret_names(entry)  # a hand-edited entry the importer would refuse

    files = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in (src, pkg)
        for path in _source_files(root, folder)
    }
    version = _project(files[f"{pkg}/pyproject.toml"])["version"]
    notes = []
    base_url, own = entry.get("base_url"), _report_base_url(files.get(f"{pkg}/report.json"))
    if isinstance(base_url, str) and "${" not in base_url and own and base_url != own:
        entry = {**entry, "base_url": own}
        notes.append(f"base_url: your address was replaced by the spec's own ({own})")

    manifest = {
        "format": FORMAT,
        "connector_id": connector_id,
        "version": version,
        "exported_with": _version_of("node-wire-runtime") or "unknown",
        "entry": entry,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in [
            (MANIFEST, (json.dumps(manifest, indent=2) + "\n").encode()),
            *files.items(),
        ]:
            info = zipfile.ZipInfo(name)  # fixed date: the same connector gives the same file
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, on Windows too
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    exported = Exported(f"{connector_id}-{version}.zip", out.getvalue(), entry, notes)
    if len(exported.data) > MAX_ZIP or sum(map(len, files.values())) > MAX_UNPACKED:
        raise BundleError(f"{connector_id} is too large to export")
    return exported


# ---- inspect ----------------------------------------------------------------------------


def _project(raw: bytes) -> dict[str, Any]:
    try:
        project = tomllib.loads(raw.decode("utf-8"))["project"]
        version = project["version"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BundleError("the connector's pyproject.toml can't be read") from exc
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise BundleError("the connector's pyproject.toml has no valid version")
    return project


def _version_of(name: str) -> str | None:
    try:
        return installed_version(name)
    except PackageNotFoundError:
        return None


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


def _secret_names(entry: Any) -> list[str]:
    """Secret names in the entry's sign-in blocks. Checks the entry: it ends up in two files."""
    if not isinstance(entry, dict):
        raise BundleError("the connector's settings entry isn't valid")
    if any(re.search(r"[\x00-\x1f\x7f]", s.replace("\t", " ")) for s in _strings(entry)):
        raise BundleError("the connector's settings entry holds control characters")
    schemes = entry.get("auth_schemes") or {}
    blocks = [entry.get("auth") or {}, *(schemes.values() if isinstance(schemes, dict) else [None])]
    names: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            raise BundleError("the connector's sign-in settings aren't valid")
        for key, value in block.items():
            if not isinstance(value, str) or not _SECRET_KEY.search(str(key)):
                continue
            if not _ENV_NAME.fullmatch(value):
                raise BundleError(f"the connector's sign-in setting {key!r} isn't a secret's name")
            if value not in names:
                names.append(value)
    return names


def _read(data: bytes) -> dict[str, bytes]:
    """The zip's files, or :class:`BundleError`: only plain files, and never past the limits."""
    if len(data) > MAX_ZIP:
        raise BundleError(f"the file is larger than {MAX_ZIP // 1024**2} MB")
    files: dict[str, bytes] = {}
    seen: set[str] = set()
    room = MAX_UNPACKED
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES:
                raise BundleError(f"the file holds more than {MAX_FILES} files")
            for info in infos:
                name = info.orig_filename  # ``filename`` already rewrites separators
                parts = name.split("/")
                kind = stat.S_IFMT(info.external_attr >> 16)
                if (
                    not all(_PART.fullmatch(p) for p in parts)
                    or kind not in (0, stat.S_IFREG)
                    or name.lower() in seen
                    or not _known_file(parts[-1])
                ):
                    raise BundleError(
                        f"unexpected item in the file: {name!r}. Use the .zip exactly as it was "
                        "exported (don't unzip and zip it again)."
                    )
                seen.add(name.lower())
                with z.open(info) as f:
                    files[name] = f.read(room + 1)  # the declared size can lie
                room -= len(files[name])
                if room < 0:
                    raise BundleError(f"the file unpacks to more than {MAX_UNPACKED // 1024**2} MB")
    except BundleError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, ValueError) as exc:
        raise BundleError("this isn't a connector export, or it is damaged") from exc
    except Exception as exc:  # zlib.error, NotImplementedError: a corrupt or exotic zip
        raise BundleError("this isn't a connector export, or it is damaged") from exc
    return files


def _environment(root: Path) -> dict[str, str]:
    """What the server would see: ``.env``, overridden by the environment."""
    from dotenv import dotenv_values

    env_file = root / ".env"
    saved = dotenv_values(env_file, interpolate=False) if env_file.is_file() else {}
    return {**{k: v for k, v in saved.items() if v is not None}, **os.environ}


def _requirement_problems(project: dict[str, Any]) -> list[str]:
    problems, install = [], []
    try:
        python = SpecifierSet(str(project.get("requires-python") or ""))
        requirements = [Requirement(str(d)) for d in project.get("dependencies") or []]
    except (InvalidSpecifier, InvalidRequirement, TypeError) as exc:
        raise BundleError("the connector's pyproject.toml has an invalid requirement") from exc
    running = ".".join(map(str, sys.version_info[:3]))
    if not python.contains(running):
        problems.append(f"It needs Python {python}; this is {running}.")
    for req in requirements:
        if req.marker is not None and not req.marker.evaluate():
            continue
        have = _version_of(req.name)
        if have is not None and req.specifier.contains(have, prereleases=True):
            continue
        if req.name == "node-wire-runtime":
            problems.append(f"It needs node-wire {req.specifier}; this is {have}. Update first.")
        else:
            install.append(f'"{req}"')
    if install:
        problems.append(
            f"It needs Python packages that aren't installed: uv pip install {' '.join(install)}"
        )
    return problems


def inspect_bundle(root: Path, data: bytes) -> Inspected:
    """Read the file and compare it with this checkout. Runs none of its code."""
    files = _read(data)
    try:
        manifest = json.loads(files.pop(MANIFEST))
        found = manifest["format"], manifest["connector_id"], manifest["entry"]
    except (KeyError, TypeError, ValueError) as exc:
        raise BundleError(
            "this isn't a connector export. Use the .zip exactly as it was exported."
        ) from exc
    fmt, cid, entry = found
    if fmt != FORMAT:
        raise BundleError("this file was exported by a newer node-wire; update this one first")
    if not isinstance(cid, str) or not CONNECTOR_ID.fullmatch(cid):
        raise BundleError("the file names an invalid connector id")
    secrets = _secret_names(entry)
    src, pkg = _folders(cid)
    for name in files:
        if not name.startswith((src + "/", pkg + "/")):
            raise BundleError(f"{name} doesn't belong to the connector {cid}")
    for need in (f"{src}/__init__.py", f"{src}/logic.py", f"{pkg}/pyproject.toml"):
        if need not in files:
            raise BundleError(f"the file is incomplete: {need} is missing")
    project = _project(files[f"{pkg}/pyproject.toml"])

    info = Inspected(
        connector_id=cid,
        version=project["version"],
        exported_with=str(manifest.get("exported_with") or "unknown")[:64],
        entry=entry,
        secrets=secrets,
        files=files,
        problems=_requirement_problems(project),
    )
    _compare(root, info)
    return info


def _compare(root: Path, info: Inspected) -> None:
    cid = info.connector_id
    src, pkg = _folders(cid)
    has_src, has_pkg = (root / src).exists(), (root / pkg).exists()
    info.exists = has_src or has_pkg
    if has_src and not has_pkg:
        # node_wire_runtime and node_wire_toolhive look exactly like this.
        info.problems.append(
            f"{src} already exists and isn't a complete connector, so it won't be replaced."
        )
    elif has_src:
        try:
            assert_generator_owned(root, cid)
        except PromoteError:
            info.problems.append(
                f"{cid} already exists here and is hand-written, so it won't be replaced. "
                f"Move {src} and {pkg} away first."
            )
    current = root / pkg / "pyproject.toml"
    if current.is_file():
        try:
            info.installed_version = _project(current.read_bytes())["version"]
        except BundleError:
            info.installed_version = None

    env = _environment(root)
    unset = sorted(
        {
            m.group(1)
            for s in _strings(info.entry)
            for m in _ENV_REF.finditer(s)
            if not m.group(2) and m.group(1) not in env
        }
    )
    if unset:
        info.warnings.append(f"Set these before using it: {', '.join(unset)}.")
    if env.get("NW_EXPOSE_PROFILE", "").strip():
        info.warnings.append(
            f"NW_EXPOSE_PROFILE is {env['NW_EXPOSE_PROFILE'].strip()}: its actions stay hidden "
            f"until that profile exists for {cid} (uv run nw expose new)."
        )
    base_url = info.entry.get("base_url") or _report_base_url(info.files.get(f"{pkg}/report.json"))
    host = None
    if isinstance(base_url, str) and "${" not in base_url:
        try:
            host = urlsplit(base_url).hostname
        except ValueError:
            host = None
    allowed = {h.lower() for h in re.split(r"[\s,]+", env.get("NW_REST_ALLOWED_HOSTS", "")) if h}
    if host and allowed and host not in allowed:
        info.warnings.append(
            f"Calls to {host} are blocked until it is added to NW_REST_ALLOWED_HOSTS."
        )


# ---- import -----------------------------------------------------------------------------

_LOAD = """
import importlib, sys
cid = sys.argv[1]
module = importlib.import_module(f"node_wire_{cid}.logic")
from node_wire_runtime import get_connector_registry
cls = get_connector_registry().get(cid)
if cls is None or not cls.__module__.startswith(f"node_wire_{cid}."):
    sys.exit(f"its code doesn't register a connector called {cid}")
count = len(cls.nw_action_metas())
if not count:
    sys.exit("it has no actions")
print(f"{cid}: {count} actions")
"""


def _load_in_child(
    staging: Path, connector_id: str, log: Callable[[str], None], timeout: float
) -> None:
    """Import the unpacked connector in its own process, before this checkout changes."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(staging / "src"), env.get("PYTHONPATH", "")) if p
    )
    try:
        done = subprocess.run(  # nosec B603  # this interpreter, fixed code, a checked id
            [sys.executable, "-c", _LOAD, connector_id],
            cwd=staging,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise BundleError(f"{connector_id} didn't load within {timeout:.0f} s") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines() or ["no output"]
        raise BundleError(f"{connector_id} doesn't load here: {lines[-1]}")
    log(f"Loaded {done.stdout.strip().splitlines()[-1]}")


def allow_in_env(env_file: Path, connector_id: str) -> bool:
    """Add the id to ``NW_ALLOWED_CONNECTORS`` in ``.env``; False when it has no such line."""
    if not env_file.is_file():
        return False
    env_file = env_file.resolve()  # keep a symlinked .env a symlink
    with env_file.open(encoding="utf-8", newline="") as f:
        text = f.read()
    lines = list(_ALLOWED_LINE.finditer(text))
    if not lines:
        return False
    last = lines[-1]  # the one dotenv uses
    ids = [i.strip() for i in last["ids"].split(",") if i.strip()]
    if connector_id not in ids:
        kept = last["ids"].rstrip()
        start, end = last.start("ids"), last.start("ids") + len(kept)
        text = text[:start] + ",".join([*ids, connector_id]) + text[end:]
        _replace_atomically(env_file, text)
    return True


def _restore(path: Path, before: bytes | None) -> None:
    if before is None:
        path.unlink(missing_ok=True)
    elif not path.is_file() or path.read_bytes() != before:
        path.write_bytes(before)


def import_connector(
    root: Path,
    data: bytes,
    *,
    force: bool = False,
    log: Callable[[str], None] = lambda line: None,
    timeout: float = IMPORT_TIMEOUT,
) -> Inspected:
    """Install the connector. Runs its code. Any failure leaves the checkout as it was."""
    info = inspect_bundle(root, data)
    cid = info.connector_id
    if info.problems:
        raise BundleError(" ".join(info.problems))
    if info.exists and not force:
        raise BundleError(
            f"{cid} already exists here (version {info.installed_version or 'unknown'}); "
            "use --force to replace it"
        )
    folders = _folders(cid)
    env_file = root / ".env"
    shared = [
        root / "config" / "connectors.yaml",
        root / "sample.env",
        root / "scripts" / "build-packages.sh",
        env_file,
    ]
    with tempfile.TemporaryDirectory(prefix="nw-import-") as tmp:
        staging, kept = Path(tmp) / "new", Path(tmp) / "old"
        for name, content in info.files.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        _load_in_child(staging, cid, log, timeout)

        before = {path: path.read_bytes() if path.is_file() else None for path in shared}
        for folder in folders:
            if (root / folder).is_dir():
                shutil.copytree(root / folder, kept / folder)
        try:
            promote(staging, root, cid, force=force)
            log(f"Copied {folders[0]}/ and {folders[1]}/")
            wire_connector_entry(shared[0], cid, {**info.entry, "enabled": True})
            headers = info.entry.get("headers")
            wire_sample_env(
                shared[1],
                cid,
                secret_keys=info.secrets,
                header_env=header_env_vars(
                    {str(k): str(v) for k, v in headers.items()}
                    if isinstance(headers, dict)
                    else {}
                ),
            )
            register_all_packages(root, cid)
            log("Added its lines to connectors.yaml, sample.env and build-packages.sh")
            if allow_in_env(env_file, cid):
                log("Allowed it in .env (NW_ALLOWED_CONNECTORS)")
        except BaseException:
            for path, content_before in before.items():
                _restore(path, content_before)
            for folder in folders:
                shutil.rmtree(root / folder, ignore_errors=True)
                if (kept / folder).is_dir():
                    shutil.copytree(kept / folder, root / folder)
            raise
    return info
