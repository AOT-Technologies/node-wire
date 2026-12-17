# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Playground master key and encryption: the mounted key, AES-GCM provider keys bound to their
row, legacy Fernet migration, the runtime store's derived key, and the deployed-mode refusals."""

from __future__ import annotations

import base64
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Iterator

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from playground import crypto, mode  # noqa: E402
from playground.api import jobs, vault  # noqa: E402


def _key_file(path: Path, raw: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64encode(raw or os.urandom(32)) + b"\n")
    path.chmod(0o400)
    return path


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    for name in (
        crypto.MASTER_KEY_FILE_ENV,
        mode.MODE_ENV,
        crypto.RUNTIME_KEY_ENV,
        crypto.RUNTIME_ALLOW_ENV,
        crypto.RUNTIME_FILE_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NW_PLAYGROUND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NW_PLAYGROUND_SECRETS_DIR", str(tmp_path / "secrets"))
    crypto.reset()
    yield tmp_path
    crypto.reset()


def deployed(monkeypatch: pytest.MonkeyPatch, key: Path) -> None:
    monkeypatch.setenv(mode.MODE_ENV, "deployed")
    monkeypatch.setenv(crypto.MASTER_KEY_FILE_ENV, str(key))
    crypto.reset()


# ---- mode ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", "local"),
        ("local", "local"),
        ("LOCAL", "local"),
        ("deployed", "deployed"),
        ("prod", "deployed"),
        ("deploy", "deployed"),
    ],
)
def test_unknown_mode_fails_closed(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str
) -> None:
    monkeypatch.setenv(mode.MODE_ENV, value)
    assert mode.mode() == expected


# ---- master key ---------------------------------------------------------------------------


def test_local_mode_generates_a_private_key_once(isolated: Path) -> None:
    key = crypto.master_key()
    assert key.generated
    assert key.source == isolated / "secrets" / crypto.LOCAL_KEY_FILE
    if os.name != "nt":  # Windows has no POSIX permission bits
        assert oct(key.source.stat().st_mode & 0o777) == "0o600"
    crypto.reset()
    again = crypto.master_key()
    assert not again.generated
    assert again.secret == key.secret


def test_deployed_mode_refuses_a_missing_key(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch, isolated / "nope")
    with pytest.raises(crypto.MasterKeyError, match="No master key"):
        crypto.master_key()
    assert not (isolated / "secrets").exists(), "deployed mode must never generate a key"


def test_deployed_mode_without_env_uses_run_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mode.MODE_ENV, "deployed")
    crypto.reset()
    with pytest.raises(crypto.MasterKeyError, match=re.escape(str(crypto.DEFAULT_MASTER_KEY_FILE))):
        crypto.master_key()


@pytest.mark.parametrize(
    "raw",
    # Fixed values: random ones give each xdist worker different test ids.
    [b"short", base64.b64encode(b"\x01" * 16), base64.b64encode(b"\x02" * 48), b"!!!!"],
    ids=["short", "16-bytes", "48-bytes", "not-base64"],
)
def test_deployed_mode_refuses_a_malformed_key(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    path = isolated / "keys" / "master"
    path.parent.mkdir()
    path.write_bytes(raw)
    path.chmod(0o400)
    deployed(monkeypatch, path)
    with pytest.raises(crypto.MasterKeyError, match="openssl rand -base64 32"):
        crypto.master_key()


def test_urlsafe_base64_key_is_accepted(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = bytes(range(250, 256)) * 5 + b"\xfb\xff"
    path = isolated / "keys" / "master"
    path.parent.mkdir()
    path.write_bytes(base64.urlsafe_b64encode(raw))
    path.chmod(0o400)
    deployed(monkeypatch, path)
    assert crypto.master_key().secret == raw


def test_deployed_mode_refuses_a_key_inside_the_data_folder(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch, _key_file(isolated / "data" / "master"))
    with pytest.raises(crypto.MasterKeyError, match="inside the data folder"):
        crypto.master_key()


def test_deployed_mode_refuses_a_key_others_can_write(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _key_file(isolated / "keys" / "master")
    path.chmod(0o622)
    deployed(monkeypatch, path)
    with pytest.raises(crypto.MasterKeyError, match="writable by other users"):
        crypto.master_key()


def test_read_only_mounted_key_loads(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _key_file(isolated / "keys" / "master")
    path.chmod(0o444)  # a Kubernetes Secret volume's default
    deployed(monkeypatch, path)
    key = crypto.master_key()
    assert key.source == path and not key.generated
    assert len(key.fingerprint) == 16
    assert key.fingerprint not in base64.b64encode(key.secret).decode()
    assert "secret" not in repr(key) or repr(key.secret) not in repr(key)


# ---- sealing ------------------------------------------------------------------------------


def test_seal_round_trip_and_nonce_is_random() -> None:
    a = crypto.seal("sk-live-123", context="local_models:p1:api_key")
    b = crypto.seal("sk-live-123", context="local_models:p1:api_key")
    assert a.startswith("v1.") and b.startswith("v1.") and a != b
    assert "sk-live" not in a
    assert crypto.unseal(a, context="local_models:p1:api_key") == "sk-live-123"


def test_ciphertext_is_bound_to_its_row() -> None:
    token = vault.encrypt("sk-live-123", provider_id="p1")
    with pytest.raises(ValueError, match="can't be used"):
        vault.decrypt(token, provider_id="p2")


def test_tampered_ciphertext_fails() -> None:
    token = crypto.seal("value", context="c")
    blob = bytearray(base64.urlsafe_b64decode(token[3:]))
    blob[-1] ^= 1
    with pytest.raises(crypto.DecryptError):
        crypto.unseal("v1." + base64.urlsafe_b64encode(bytes(blob)).decode(), context="c")
    with pytest.raises(crypto.DecryptError, match="corrupt"):
        crypto.unseal("v1.AAAA", context="c")


def test_another_master_key_cannot_decrypt(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deployed(monkeypatch, _key_file(isolated / "keys" / "one"))
    token = crypto.seal("value", context="c")
    deployed(monkeypatch, _key_file(isolated / "keys" / "two"))
    with pytest.raises(crypto.DecryptError, match="master key"):
        crypto.unseal(token, context="c")


def test_seal_requires_a_context() -> None:
    with pytest.raises(ValueError):
        crypto.seal("x", context="")


# ---- legacy Fernet ------------------------------------------------------------------------


def test_legacy_fernet_keys_are_migrated(isolated: Path) -> None:
    from cryptography.fernet import Fernet

    secrets = isolated / "secrets"
    secrets.mkdir()
    legacy = Fernet.generate_key()
    (secrets / crypto.LEGACY_FERNET_FILE).write_bytes(legacy)
    old = Fernet(legacy).encrypt(b"sk-old-key-0001").decode()

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE local_models (id TEXT, api_key_enc TEXT)")
    current = vault.encrypt("sk-new", provider_id="p3")
    conn.executemany(
        "INSERT INTO local_models VALUES (?,?)",
        [("p1", old), ("p2", "garbage"), ("p3", current), ("p4", None)],
    )
    assert vault.migrate_legacy(conn) == 1
    rows = {r["id"]: r["api_key_enc"] for r in conn.execute("SELECT * FROM local_models")}
    assert vault.decrypt(rows["p1"], provider_id="p1") == "sk-old-key-0001"
    assert rows["p2"] == "garbage"  # left for the user to re-enter
    assert rows["p3"] == current
    with pytest.raises(ValueError, match="older format"):
        vault.decrypt(rows["p2"], provider_id="p2")


# ---- runtime tenant-secret store ----------------------------------------------------------


def test_runtime_store_gets_a_derived_fernet_key(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from node_wire_runtime.secrets.local_file import LocalEncryptedFileStore
    from node_wire_runtime.tenant_persistence import tenant_secret_store

    deployed(monkeypatch, _key_file(isolated / "keys" / "master"))
    path = crypto.configure_runtime_store(isolated / "data")
    assert path == isolated / "data" / crypto.RUNTIME_FILE_NAME
    key = os.environ[crypto.RUNTIME_KEY_ENV]
    assert key == crypto.runtime_store_key()
    assert base64.urlsafe_b64decode(key) != crypto.master_key().secret
    store = tenant_secret_store()
    assert isinstance(store, LocalEncryptedFileStore)
    store.save({"acme": {"TOKEN": "t"}})
    assert b"TOKEN" not in path.read_bytes()
    assert store.load() == {"acme": {"TOKEN": "t"}}


def test_runtime_store_refuses_a_conflicting_operator_key(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed(monkeypatch, _key_file(isolated / "keys" / "master"))
    monkeypatch.setenv(crypto.RUNTIME_KEY_ENV, base64.urlsafe_b64encode(os.urandom(32)).decode())
    with pytest.raises(crypto.MasterKeyError, match="Remove NW_LOCAL_SECRET_KEY"):
        crypto.configure_runtime_store(isolated / "data")


def test_status_reports_without_leaking(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _key_file(isolated / "keys" / "master")
    deployed(monkeypatch, path)
    s = crypto.status(isolated / "data")
    assert s["loaded"] and s["mode"] == "deployed" and s["source"] == str(path)
    assert base64.b64encode(crypto.master_key().secret).decode() not in repr(s)
    deployed(monkeypatch, isolated / "missing")
    assert crypto.status()["loaded"] is False


# ---- build subprocess environment ---------------------------------------------------------


def test_build_subprocesses_get_no_secrets_in_deployed_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NW_LOCAL_SECRET_KEY", "k")
    monkeypatch.setenv("OPENAI_API_KEY", "sk")
    monkeypatch.setenv("UV_CACHE_DIR", "/tmp/uv")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    assert jobs.child_base_env()["OPENAI_API_KEY"] == "sk"  # local mode: unchanged
    monkeypatch.setenv(mode.MODE_ENV, "deployed")
    env = jobs.child_base_env()
    assert "NW_LOCAL_SECRET_KEY" not in env and "OPENAI_API_KEY" not in env
    assert env["UV_CACHE_DIR"] == "/tmp/uv" and env["LC_ALL"] == "C.UTF-8"
    assert env["PATH"] == os.environ["PATH"]
