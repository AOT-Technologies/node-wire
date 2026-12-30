# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""``nw export`` / ``nw import``: one connector as a zip, between two checkouts."""

from __future__ import annotations

import io
import json
import shutil
import stat
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from nw_cli import bundle
from nw_cli.bundle import BundleError, export_connector, import_connector, inspect_bundle
from nw_cli.cli import app

REPO = Path(__file__).resolve().parents[2]
GENERATED, HAND_WRITTEN = "opensanctions", "smtp"
YAML = "# keep this comment\r\nconnectors:\r\n  other:\r\n    enabled: false  # and this one\r\n"
SAMPLE = "NW_ALLOWED_CONNECTORS=other\r\nOTHER_KEY=\r\n"
SCRIPT = "#!/bin/bash\nALL_PACKAGES=(\n  packages/runtime\n  packages/connectors/other\n)\n"


def make_repo(root: Path, *connectors: str) -> Path:
    for rel, text in {
        "config/connectors.yaml": YAML,
        "sample.env": SAMPLE,
        "scripts/build-packages.sh": SCRIPT,
        "pyproject.toml": '[project]\nname = "node-wire"\n',
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode())
    shipped = yaml.safe_load((REPO / "config" / "connectors.yaml").read_text(encoding="utf-8"))
    for cid in connectors:
        for rel in (f"src/node_wire_{cid}", f"packages/connectors/{cid}"):
            ignore = shutil.ignore_patterns(
                "__pycache__", ".pytest_cache", "build", "dist", "*.egg-info"
            )
            shutil.copytree(REPO / rel, root / rel, ignore=ignore)
        set_entry(root, cid, shipped["connectors"][cid])
    return root


def set_entry(root: Path, cid: str, entry: dict) -> None:
    path = root / "config" / "connectors.yaml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["connectors"][cid] = entry
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture()
def sender(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "sender", GENERATED, HAND_WRITTEN)


@pytest.fixture()
def receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("NW_EXPOSE_PROFILE", "NW_REST_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    return make_repo(tmp_path / "receiver")


def repack(data: bytes, change: Callable[[dict[str, bytes]], None]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = {i.filename: z.read(i) for i in z.infolist()}
    change(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            info = zipfile.ZipInfo("x")
            info.filename = name  # past ZipInfo's own separator rewriting
            z.writestr(info, content)
    return out.getvalue()


def manifest(**changes: object) -> Callable[[dict[str, bytes]], None]:
    def change(files: dict[str, bytes]) -> None:
        files["connector.json"] = json.dumps(
            {**json.loads(files["connector.json"]), **changes}
        ).encode()

    return change


# ---- round trip -------------------------------------------------------------------------


@pytest.mark.parametrize("cid", [GENERATED, HAND_WRITTEN])
def test_round_trip_copies_the_folders_and_adds_only_its_own_lines(
    sender: Path, receiver: Path, cid: str
) -> None:
    info = import_connector(receiver, export_connector(sender, cid).data)
    assert info.connector_id == cid

    before, after = tree(sender), tree(receiver)
    for rel in (f"src/node_wire_{cid}/", f"packages/connectors/{cid}/"):
        sent = {k: v for k, v in before.items() if k.startswith(rel)}
        assert sent and sent == {k: v for k, v in after.items() if k.startswith(rel)}

    config = after["config/connectors.yaml"].decode()
    assert config.startswith(YAML), "the recipient's own lines, comments and CRLF stay"
    assert "\n" not in config.replace("\r\n", "")
    sent_entry = yaml.safe_load(before["config/connectors.yaml"])["connectors"][cid]
    assert yaml.safe_load(config)["connectors"][cid] == {**sent_entry, "enabled": True}

    sample = after["sample.env"].decode()
    assert f"NW_ALLOWED_CONNECTORS=other,{cid}\r\nOTHER_KEY=\r\n" in sample
    assert info.secrets and all(f"\r\n{key}=\r\n" in sample for key in info.secrets)
    assert after["scripts/build-packages.sh"].decode() == SCRIPT.replace(
        "other\n", f"other\n  packages/connectors/{cid}\n"
    )
    leftovers = [k for k in after if ".bak" in k or ".promoting" in k or "__pycache__" in k]
    assert not leftovers


def test_the_same_connector_always_gives_the_same_file(sender: Path) -> None:
    assert export_connector(sender, GENERATED).data == export_connector(sender, GENERATED).data


def test_import_allows_the_connector_in_env_and_keeps_the_rest(
    sender: Path, receiver: Path
) -> None:
    env = receiver / ".env"
    env.write_bytes(b'A="x y"\r\nNW_ALLOWED_CONNECTORS="slack, smtp"  # mine\r\nB=2\r\n')
    data = export_connector(sender, GENERATED).data
    import_connector(receiver, data)
    assert env.read_bytes() == (
        b'A="x y"\r\nNW_ALLOWED_CONNECTORS="slack,smtp,opensanctions"  # mine\r\nB=2\r\n'
    )
    import_connector(receiver, data, force=True)
    assert env.read_bytes().count(b"opensanctions") == 1


# ---- what never travels -----------------------------------------------------------------


def test_configs_secrets_profiles_and_build_output_stay_out(sender: Path) -> None:
    pkg, src = f"packages/connectors/{GENERATED}", f"src/node_wire_{GENERATED}"
    for rel in (
        ".env",
        "config/tenants.yaml",
        f"expose/{GENERATED}/small.yaml",
        f"{pkg}/dist/x.whl",
        f"{pkg}/build/x.py",
        f"{pkg}/x.egg-info/PKG-INFO",
        f"{src}/__pycache__/x.pyc",
    ):
        (sender / rel).parent.mkdir(parents=True, exist_ok=True)
        (sender / rel).write_text("SENTINEL", encoding="utf-8")
    with zipfile.ZipFile(io.BytesIO(export_connector(sender, GENERATED).data)) as z:
        names = z.namelist()
        assert not any(b"SENTINEL" in z.read(n) for n in names)
    assert all(n == "connector.json" or n.startswith((pkg + "/", src + "/")) for n in names)


def test_export_keeps_placeholders_and_swaps_a_private_address(sender: Path) -> None:
    entry = {
        "enabled": True,
        "base_url": "https://crm.corp.internal",
        "headers": {"X-K": "${MY_K}"},
    }
    set_entry(sender, GENERATED, entry)
    exported = export_connector(sender, GENERATED)
    assert b"corp.internal" not in repack(exported.data, lambda files: None)
    assert "corp.internal" not in json.dumps(exported.entry)
    assert exported.entry["base_url"].startswith("https://") and exported.notes
    assert exported.entry["headers"] == {"X-K": "${MY_K}"}

    set_entry(sender, GENERATED, {**entry, "base_url": "${CRM_URL}"})
    assert export_connector(sender, GENERATED).entry["base_url"] == "${CRM_URL}"


def test_export_names_a_file_it_cannot_carry(sender: Path) -> None:
    (sender / f"src/node_wire_{GENERATED}/key.pem").write_text("x", encoding="utf-8")
    with pytest.raises(BundleError, match="key.pem"):
        export_connector(sender, GENERATED)


def test_export_refusals(sender: Path) -> None:
    with pytest.raises(BundleError, match="logic.py is missing"):
        export_connector(sender, "nothing_here")
    with pytest.raises(BundleError, match="not a valid connector id"):
        export_connector(sender, "../x")
    (sender / "config" / "connectors.yaml").write_text("connectors: {}\n", encoding="utf-8")
    with pytest.raises(BundleError, match="no entry"):
        export_connector(sender, GENERATED)


# ---- refusals: the checkout stays byte-identical ----------------------------------------

LOGIC = f"src/node_wire_{GENERATED}/logic.py"
PYPROJECT = f"packages/connectors/{GENERATED}/pyproject.toml"


def _add(name: str, content: bytes = b"x") -> Callable[[dict[str, bytes]], None]:
    return lambda files: files.update({name: content})


def _depends(line: str) -> Callable[[dict[str, bytes]], None]:
    def change(files: dict[str, bytes]) -> None:
        files[PYPROJECT] = f'[project]\nname = "x"\nversion = "1.0.0"\n{line}\n'.encode()

    return change


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_add("../evil.py"), "unexpected item"),
        (_add("/etc/evil.py"), "unexpected item"),
        (_add("C:/evil.py"), "unexpected item"),
        (_add("src\\evil.py"), "unexpected item"),
        (_add(LOGIC.upper()), "unexpected item"),
        (_add(f"src/node_wire_{GENERATED}/run.exe"), "unexpected item"),
        (_add("src/node_wire_runtime/logic.py"), "doesn't belong"),
        (_add("config/connectors.py"), "doesn't belong"),
        (lambda files: files.pop(LOGIC), "incomplete"),
        (lambda files: files.pop("connector.json"), "isn't a connector export"),
        (_add("connector.json", b"not json"), "isn't a connector export"),
        (manifest(format=2), "newer node-wire"),
        (manifest(connector_id="../x"), "invalid connector id"),
        (manifest(entry=[]), "settings entry"),
        (manifest(entry={"auth": {"secret_key": "K\nNW_REST_AUTH_DISABLED=true"}}), "control"),
        (manifest(entry={"auth": {"secret_key": "not a name"}}), "isn't a secret's name"),
        (_depends('dependencies = ["no-such-package-nw>=1"]'), "uv pip install"),
        (_depends('dependencies = ["node-wire-runtime>=99"]'), "needs node-wire"),
        (_depends('requires-python = ">=3.99"'), "needs Python"),
        (_depends('dependencies = ["!!"]'), "invalid requirement"),
        (_add(LOGIC, b"raise RuntimeError('boom')"), "boom"),
        (_add(LOGIC, b"import no_such_module_nw"), "no_such_module_nw"),
        (_add(LOGIC, b"x = 1"), "doesn't register"),
    ],
)
def test_refusals_change_nothing(
    sender: Path, receiver: Path, change: Callable[[dict[str, bytes]], None], message: str
) -> None:
    before = tree(receiver)
    with pytest.raises(BundleError, match=message):
        import_connector(receiver, repack(export_connector(sender, GENERATED).data, change))
    assert tree(receiver) == before


def test_not_a_zip_symlinks_duplicates_and_bombs(
    sender: Path, receiver: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = export_connector(sender, GENERATED).data
    for bad in (b"", b"hello", good[: len(good) // 2]):
        with pytest.raises(BundleError, match="damaged"):
            inspect_bundle(receiver, bad)

    out = io.BytesIO(good)
    with zipfile.ZipFile(out, "a") as z:
        link = zipfile.ZipInfo(f"src/node_wire_{GENERATED}/link.py")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "/etc/passwd")
    with pytest.raises(BundleError, match="unexpected item"):
        inspect_bundle(receiver, out.getvalue())

    out = io.BytesIO(good)
    with zipfile.ZipFile(out, "a") as z, pytest.warns(UserWarning, match="Duplicate"):
        z.writestr(LOGIC, "x = 1")
    with pytest.raises(BundleError, match="unexpected item"):
        inspect_bundle(receiver, out.getvalue())

    with pytest.raises(BundleError, match="larger than"):
        inspect_bundle(receiver, b"x" * (bundle.MAX_ZIP + 1))
    monkeypatch.setattr(bundle, "MAX_UNPACKED", 1000)
    with pytest.raises(BundleError, match="unpacks to more"):
        inspect_bundle(receiver, good)
    monkeypatch.setattr(bundle, "MAX_FILES", 1)
    with pytest.raises(BundleError, match="more than 1 files"):
        inspect_bundle(receiver, good)


def test_looking_inside_runs_no_code(sender: Path, receiver: Path, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    code = f"open({str(marker)!r}, 'w').close()".encode()
    inspect_bundle(receiver, repack(export_connector(sender, GENERATED).data, _add(LOGIC, code)))
    assert not marker.exists()


# ---- a connector that already exists ----------------------------------------------------


def test_replacing_needs_force_and_never_touches_hand_written(sender: Path, receiver: Path) -> None:
    data = export_connector(sender, GENERATED).data
    import_connector(receiver, data)
    before = tree(receiver)
    with pytest.raises(BundleError, match="already exists"):
        import_connector(receiver, data)
    assert tree(receiver) == before
    newer = repack(data, lambda f: f.update({LOGIC: f[LOGIC] + b"\n# v2\n"}))
    assert import_connector(receiver, newer, force=True).installed_version
    assert tree(receiver)[LOGIC].endswith(b"# v2\n")

    import_connector(receiver, export_connector(sender, HAND_WRITTEN).data)
    before = tree(receiver)
    with pytest.raises(BundleError, match="hand-written"):
        import_connector(receiver, export_connector(sender, HAND_WRITTEN).data, force=True)
    assert tree(receiver) == before


def test_node_wires_own_packages_are_never_replaced(sender: Path, receiver: Path) -> None:
    own = receiver / "src" / "node_wire_runtime"
    own.mkdir(parents=True)
    (own / "__init__.py").write_text("", encoding="utf-8")

    def rename(files: dict[str, bytes]) -> None:
        for name in list(files):
            files[name.replace(GENERATED, "runtime")] = files.pop(name)
        manifest(connector_id="runtime")(files)

    data = repack(export_connector(sender, GENERATED).data, rename)
    before = tree(receiver)
    with pytest.raises(BundleError, match="won't be replaced"):
        import_connector(receiver, data, force=True)
    assert tree(receiver) == before


@pytest.mark.parametrize("force", [False, True])
def test_a_failure_halfway_puts_everything_back(
    sender: Path, receiver: Path, monkeypatch: pytest.MonkeyPatch, force: bool
) -> None:
    data = export_connector(sender, GENERATED).data
    (receiver / ".env").write_bytes(b"NW_ALLOWED_CONNECTORS=slack\n")
    if force:
        import_connector(receiver, data)
    before = tree(receiver)

    def fail(*_: object) -> bool:
        raise RuntimeError("disk full")

    monkeypatch.setattr(bundle, "allow_in_env", fail)  # the very last step
    newer = repack(data, lambda f: f.update({LOGIC: f[LOGIC] + b"\n# v2\n"}))
    with pytest.raises(RuntimeError, match="disk full"):
        import_connector(receiver, newer, force=force)
    assert tree(receiver) == before


# ---- warnings ---------------------------------------------------------------------------


def test_warnings_name_what_would_stop_it_working(
    sender: Path, receiver: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = export_connector(sender, GENERATED).data
    assert inspect_bundle(receiver, data).warnings == []
    (receiver / ".env").write_text(
        "NW_EXPOSE_PROFILE=small\nNW_REST_ALLOWED_HOSTS=example.com\n", encoding="utf-8"
    )
    text = " ".join(inspect_bundle(receiver, data).warnings)
    assert "NW_EXPOSE_PROFILE is small" in text and "NW_REST_ALLOWED_HOSTS" in text

    entry = {"base_url": "${OS_URL}", "headers": {"X-A": "${OS_A:-x}"}}
    text = " ".join(inspect_bundle(receiver, repack(data, manifest(entry=entry))).warnings)
    assert "OS_URL" in text and "OS_A" not in text
    monkeypatch.setenv("OS_URL", "https://example.com")
    text = " ".join(inspect_bundle(receiver, repack(data, manifest(entry=entry))).warnings)
    assert "OS_URL" not in text


# ---- commands ---------------------------------------------------------------------------


def test_commands(
    sender: Path, receiver: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "c.zip"
    monkeypatch.setattr("nw_cli.cli.resolve_node_wire_root", lambda: sender)
    result = CliRunner().invoke(app, ["export", "--connector-id", GENERATED, "--output", str(file)])
    assert result.exit_code == 0, result.output
    assert "Not included: tenant configs" in result.output and file.is_file()

    monkeypatch.setattr("nw_cli.cli.resolve_node_wire_root", lambda: receiver)
    before = tree(receiver)
    result = CliRunner().invoke(app, ["import", str(file)])
    assert result.exit_code == 2 and "--yes" in result.output
    assert tree(receiver) == before
    result = CliRunner().invoke(app, ["import", str(file), "--yes"])
    assert result.exit_code == 0, result.output
    assert "NW_ALLOWED_CONNECTORS" in result.output  # no .env here: says what to add
    result = CliRunner().invoke(app, ["import", str(file), "--yes"])
    assert result.exit_code == 1 and "already exists" in result.output
