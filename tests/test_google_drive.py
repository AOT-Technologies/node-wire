#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
"""Google Drive connector: schema validation and HTTP error mapping.

Simplified: Drive is an OpenAPI-generated RestConnector, so failures are httpx errors
mapped by ``error_map`` rather than googleapiclient exceptions.
"""

from __future__ import annotations

import base64
import gzip
import logging
import tracemalloc
import types
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml
from pydantic import ValidationError
from tenacity import wait_none

import node_wire_runtime.rest as rest
from node_wire_google_drive.logic import GoogleDriveConnector
from node_wire_google_drive.schema import (
    DriveFilesCreateInput,
    DriveFilesExportInput,
    DriveFilesGetInput,
    DriveFilesListInput,
    DriveFilesUpdateInput,
    DriveFilesUploadInput,
)
from node_wire_google_drive.schema import (
    DriveFileContentOutput,
    DriveFilesDownloadInput,
    DriveFilesExportOutput,
)
from node_wire_runtime import SecretProvider, resilience
from node_wire_runtime.auth import StaticTokenAuthProvider
from node_wire_runtime.auth.apikey_query import ApiKeyQueryAuthProvider
from node_wire_runtime.models import ErrorCategory


class MockSecretProvider(SecretProvider):
    def get_secret(self, key: str) -> str:
        return {"GOOGLE_DRIVE_ACCESS_TOKEN": "ya29.dummy"}[key]


class _ErrorResp:
    def __init__(self, status: int) -> None:
        self.status_code = status
        self.content = b"{}"
        self.text = "{}"
        self.headers = {"content-type": "application/json"}

    def raise_for_status(self) -> None:
        request = httpx.Request("GET", "https://www.googleapis.com/drive/v3/files")
        raise httpx.HTTPStatusError(
            "error", request=request, response=httpx.Response(self.status_code, request=request)
        )


class _Client:
    def __init__(self, response: _ErrorResp | None = None, error: Exception | None = None) -> None:
        self.response, self.error = response, error

    async def request(self, **_kwargs: Any) -> _ErrorResp:
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


class _ClientContext:
    def __init__(self, client: Any) -> None:
        self._client = client

    async def __aenter__(self) -> Any:
        return self._client

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _install(monkeypatch: pytest.MonkeyPatch, client: Any) -> None:
    """Route the runtime's HTTP calls to ``client`` (pooled-client and per-call runtimes)."""
    monkeypatch.setattr(rest, "assert_safe_destination", AsyncMock(return_value=None))
    if hasattr(rest, "_shared_client"):
        monkeypatch.setattr(rest, "_shared_client", lambda _trust_env: client)
    else:
        monkeypatch.setattr(rest.httpx, "AsyncClient", lambda **_kw: _ClientContext(client))


def _connector() -> GoogleDriveConnector:
    return GoogleDriveConnector(secret_provider=MockSecretProvider())


def _fake(monkeypatch: pytest.MonkeyPatch, client: _Client) -> None:
    _install(monkeypatch, client)


def test_google_drive_schema_rejects_unknown_and_missing_fields():
    DriveFilesListInput(pageSize=10)
    DriveFilesGetInput(fileId="fid")

    with pytest.raises(ValidationError):
        DriveFilesListInput(not_a_drive_field="x")
    with pytest.raises(ValidationError):
        DriveFilesGetInput()  # fileId is a required path parameter
    with pytest.raises(ValidationError):
        DriveFilesExportInput(fileId="fid")  # mimeType is required
    with pytest.raises(ValidationError):
        DriveFilesListInput(pageSize="many")


def test_google_drive_action_discriminator_is_fixed():
    assert DriveFilesListInput().action == "drive_files_list"
    with pytest.raises(ValidationError):
        DriveFilesListInput(action="drive_files_get")


def test_google_drive_error_map():
    error_map = _connector().error_map

    assert error_map[httpx.HTTPStatusError] == (ErrorCategory.BUSINESS, "HTTP_STATUS_ERROR")
    assert error_map[httpx.ConnectError] == (ErrorCategory.RETRYABLE, "HTTP_CONNECT_ERROR")
    assert error_map[httpx.ReadTimeout] == (ErrorCategory.RETRYABLE, "HTTP_READ_TIMEOUT")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_google_drive_http_error_translation(monkeypatch, status):
    _fake(monkeypatch, _Client(_ErrorResp(status)))

    result = await _connector().run({"action": "drive_files_get", "fileId": "missing"})

    assert result.success is False
    assert result.error_category == ErrorCategory.BUSINESS
    assert result.error_code == "HTTP_STATUS_ERROR"


@pytest.mark.asyncio
async def test_google_drive_connect_error_is_retryable(monkeypatch):
    _fake(monkeypatch, _Client(error=httpx.ConnectError("down")))

    result = await _connector().run({"action": "drive_files_list"})

    assert result.success is False
    assert result.error_category == ErrorCategory.RETRYABLE
    assert result.error_code == "HTTP_CONNECT_ERROR"


@pytest.mark.asyncio
async def test_google_drive_unknown_action_is_rejected(monkeypatch):
    _fake(monkeypatch, _Client(error=httpx.ConnectError("never reached")))

    result = await _connector().run({"action": "drive_files_teleport"})

    assert result.success is False


# ---- content: the earlier connector's files.upload, and metadata on create and update --------------


class _Resp:
    def __init__(self, status: int = 200, body: Any = None, content: bytes = b"{}") -> None:
        self.status_code = status
        self._body = {"id": "file123", "name": "a.txt"} if body is None else body
        self.content = content
        self.text = content.decode()
        self.headers = {"content-type": "application/json"}

    def json(self) -> Any:
        if not isinstance(self._body, (dict, list)):
            raise ValueError("not JSON")
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://www.googleapis.com/x")
            raise httpx.HTTPStatusError(
                "error", request=request, response=httpx.Response(self.status_code, request=request)
            )


class _Recorder:
    """Stands in for the pooled httpx client and keeps the requests it was given."""

    def __init__(self, status: int = 200, body: Any = None, content: bytes = b"{}") -> None:
        self.calls: list[dict[str, Any]] = []
        self.status, self.body, self.content = status, body, content

    async def request(self, **kwargs: Any) -> _Resp:
        self.calls.append(kwargs)
        return _Resp(self.status, self.body, self.content)

    @property
    def last(self) -> dict[str, Any]:
        return self.calls[-1]


def _authed() -> GoogleDriveConnector:
    secrets = MockSecretProvider()
    return GoogleDriveConnector(
        secret_provider=secrets,
        auth_provider=StaticTokenAuthProvider(
            secret_provider=secrets, secret_key="GOOGLE_DRIVE_ACCESS_TOKEN"
        ),
    )


def _parts(call: dict[str, Any]) -> tuple[dict[str, Any], str, bytes]:
    """The metadata, the content type and the content of a multipart/related request."""
    import json as _json
    import re

    match = re.search(r"boundary=(\S+)", call["headers"]["Content-Type"])
    assert match
    boundary = match.group(1).encode()
    first, second = call["content"].split(b"--" + boundary)[1:3]
    meta = _json.loads(first.split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n"))
    head, data = second.split(b"\r\n\r\n", 1)
    ctype = head.strip().split(b"Content-Type: ")[1].decode()
    return meta, ctype, data[:-2]  # the CRLF before the next boundary belongs to the framing


async def test_upload_sends_one_multipart_request_to_the_upload_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    _install(monkeypatch, rec)
    result = await _authed().run(
        {
            "action": "drive_files_upload",
            "name": "note.txt",
            "mime_type": "text/plain",
            "parents": ["folder123"],
            "description": "a note",
            "content": "hello",
        }
    )
    assert result.success, result.message
    call = rec.last
    assert call["method"] == "POST"
    base, _, query = call["url"].partition("?")
    assert base == "https://www.googleapis.com/upload/drive/v3/files"
    assert dict(p.split("=", 1) for p in query.split("&")) == {
        "uploadType": "multipart",
        "supportsAllDrives": "true",
        "fields": "id%2Cname%2CmimeType%2Csize%2Cparents%2CwebViewLink",
    }
    assert call["headers"]["Content-Type"].startswith("multipart/related; boundary=")
    assert call["headers"]["Authorization"] == "Bearer ya29.dummy"
    assert _parts(call) == (
        {
            "name": "note.txt",
            "mimeType": "text/plain",
            "parents": ["folder123"],
            "description": "a note",
        },
        "text/plain",
        b"hello",
    )
    assert result.data["status_code"] == 200 and result.data["body"]["id"] == "file123"


async def test_upload_binary_content_survives_the_framing(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    raw = bytes(range(256)) + b"\r\n--not-a-boundary\r\n"
    rec = _Recorder()
    _install(monkeypatch, rec)
    await _authed().run(
        {
            "action": "drive_files_upload",
            "name": "x.bin",
            "mime_type": "application/octet-stream",
            "content_base64": base64.b64encode(raw).decode(),
        }
    )
    meta, ctype, data = _parts(rec.last)
    assert meta == {"name": "x.bin", "mimeType": "application/octet-stream"}
    assert (ctype, data) == ("application/octet-stream", raw)


async def test_upload_can_turn_shared_drives_off_and_choose_the_answer_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    _install(monkeypatch, rec)
    await _authed().run(
        {
            "action": "drive_files_upload",
            "name": "a",
            "mime_type": "text/plain",
            "content": "x",
            "supportsAllDrives": False,
            "fields": "id",
        }
    )
    assert rec.last["url"].endswith("uploadType=multipart&supportsAllDrives=false&fields=id")


async def test_upload_errors_map_like_the_other_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _Recorder(status=404))
    result = await _authed().run(
        {"action": "drive_files_upload", "name": "a", "mime_type": "text/plain", "content": "x"}
    )
    assert (result.error_code, result.error_category) == ("HTTP_STATUS_ERROR", "BUSINESS")


_READ = {"action": "drive_files_get", "fileId": "f"}
_DELETE = {"action": "drive_files_delete", "fileId": "f"}
_DOWNLOAD = {"action": "drive_files_download", "fileId": "f"}
_CREATE = {"action": "drive_files_create", "name": "a"}
_UPLOAD = {"action": "drive_files_upload", "name": "a", "mime_type": "text/plain", "content": "x"}
_ALL = (_READ, _DELETE, _DOWNLOAD, _CREATE, _UPLOAD)


@pytest.mark.parametrize(
    ("payload", "status", "code", "category", "calls"),
    [
        *[(p, 401, "HTTP_AUTH_ERROR", "AUTH", 1) for p in _ALL],
        *[(p, 429, "HTTP_RATE_LIMITED", "RETRYABLE", 3) for p in _ALL],
        *[(p, 503, "HTTP_UNAVAILABLE", "RETRYABLE", 3) for p in (_READ, _DELETE, _DOWNLOAD)],
        # A gateway error on a write may have run it, so it is never repeated.
        *[(p, 503, "HTTP_STATUS_ERROR", "BUSINESS", 1) for p in (_CREATE, _UPLOAD)],
        *[(p, 500, "HTTP_STATUS_ERROR", "BUSINESS", 1) for p in _ALL],
    ],
)
async def test_each_status_gets_its_category(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, str],
    status: int,
    code: str,
    category: str,
    calls: int,
) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={}, headers={"Retry-After": "9"})

    _install(monkeypatch, httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(resilience, "wait_exponential", lambda **_: wait_none())
    result = await _authed().run(payload)
    assert (result.error_code, result.error_category) == (code, category), result.message
    assert (result.upstream_status, result.retry_after_seconds) == (status, 9)
    assert len(seen) == calls


async def test_upload_returns_a_non_json_or_empty_answer_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload = {
        "action": "drive_files_upload",
        "name": "a",
        "mime_type": "text/plain",
        "content": "x",
    }
    _install(monkeypatch, _Recorder(body="plain", content=b"plain"))
    assert (await _authed().run(upload)).data["body"] == "plain"
    _install(monkeypatch, _Recorder(content=b""))
    assert (await _authed().run(upload)).data["body"] is None


async def test_upload_needs_the_standard_drive_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _Recorder())
    conn = _authed()
    monkeypatch.setattr(conn, "resolve_base_url", lambda: "https://proxy.example.com/gateway")
    with pytest.raises(ValueError, match="/drive/v3"):
        await conn.drive_files_upload(
            DriveFilesUploadInput(name="a", mimeType="text/plain", content="x"), trace_id="t"
        )


async def test_upload_logs_sizes_but_not_names_content_or_the_token(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _install(monkeypatch, _Recorder())
    await _authed().run(
        {
            "action": "drive_files_upload",
            "name": "patient-secret-name.txt",
            "mime_type": "text/plain",
            "content": "very private content",
        }
    )
    text = " ".join(str(r.__dict__) + r.getMessage() for r in caplog.records)
    for hidden in ("patient-secret-name", "very private content", "ya29.dummy"):
        assert hidden not in text
    assert any(r.__dict__.get("bytes") == 20 for r in caplog.records)


@pytest.mark.parametrize(
    "bad",
    [
        {},  # neither content nor content_base64
        {"content": "x", "content_base64": "eA=="},  # both
        {"content_base64": "not base64!!"},
        {"content": "x" * (5 * 1024 * 1024 + 1)},
        {"content": "\u00e9" * (3 * 1024 * 1024)},  # few characters, but over 5 MB as UTF-8
        {"content": "x", "name": ""},
        {"content": "x", "name": "a\nb"},
        {"content": "x", "mime_type": "nonsense"},
        {"content": "x", "host": "evil.example.com"},
    ],
    ids=lambda bad: ",".join(sorted(bad)) or "empty",
)
def test_upload_input_is_checked(bad: dict[str, Any]) -> None:
    base: dict[str, Any] = {"name": "a.txt", "mime_type": "text/plain"}
    with pytest.raises(ValidationError):
        DriveFilesUploadInput.model_validate({**base, **bad})


def test_upload_accepts_the_most_a_multipart_upload_takes() -> None:
    DriveFilesUploadInput(name="a", mimeType="text/plain", content="x" * (5 * 1024 * 1024))


async def test_create_sends_json_metadata_so_a_folder_can_be_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    _install(monkeypatch, rec)
    result = await _authed().run(
        {
            "action": "drive_files_create",
            "name": "Reports",
            "mime_type": "application/vnd.google-apps.folder",
            "parents": ["parent123"],
        }
    )
    assert result.success, result.message
    call = rec.last
    assert (call["method"], call["url"].split("?")[0]) == (
        "POST",
        "https://www.googleapis.com/drive/v3/files",
    )
    assert call["json"] == {
        "name": "Reports",
        "mimeType": "application/vnd.google-apps.folder",
        "parents": ["parent123"],
    }
    assert "supportsAllDrives=true" in call["url"]
    assert "application/octet-stream" not in str(call["headers"])


async def test_update_sends_json_metadata_and_moves_between_folders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder()
    _install(monkeypatch, rec)
    result = await _authed().run(
        {
            "action": "drive_files_update",
            "fileid": "file123",
            "name": "renamed.txt",
            "addparents": "new1",
            "removeparents": "old1",
        }
    )
    assert result.success, result.message
    call = rec.last
    assert (call["method"], call["url"].split("?")[0]) == (
        "PATCH",
        "https://www.googleapis.com/drive/v3/files/file123",
    )
    assert call["json"] == {"name": "renamed.txt"}
    assert "addParents=new1" in call["url"] and "removeParents=old1" in call["url"]
    assert "supportsAllDrives=true" in call["url"]


def test_the_hand_written_content_actions_are_present() -> None:
    """Regenerating logic.py and schema.py from the spec would drop these; this fails when it does."""
    assert "drive_files_upload" in GoogleDriveConnector.nw_action_metas()
    assert "drive_files_download" in GoogleDriveConnector.nw_action_metas()
    assert DriveFilesExportOutput is DriveFileContentOutput
    assert {"name", "mime_type", "description", "parents"} <= set(
        DriveFilesCreateInput.model_fields
    )
    assert {"name", "mime_type", "description"} <= set(DriveFilesUpdateInput.model_fields)
    assert "body" not in DriveFilesCreateInput.model_fields


# ---- download (files.get with alt=media) and export: the bytes come back as text or Base64 ---------

PDF = b"%PDF-1.7\n\xe2\xe3\xcf\xd3 binary \xff\xfe\x00\x01 stream"


class _OneChunk(httpx.AsyncByteStream):
    """A response body that has not been read yet, like a real network response (a body given as
    content= is read at once, which streaming code cannot then read again)."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def __aiter__(self) -> Any:
        yield self._data


@pytest.fixture
def drive(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """A mock Drive: `seen` are the requests, `state` is what it answers next."""
    state: dict[str, Any] = {"status": 200, "content": b"", "headers": {}}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        headers = {"content-length": str(len(state["content"])), **state["headers"]}
        return httpx.Response(state["status"], headers=headers, stream=_OneChunk(state["content"]))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(rest, "_shared_client", lambda _trust_env: client)
    monkeypatch.setattr(rest, "assert_safe_destination", AsyncMock(return_value=None))
    return types.SimpleNamespace(seen=seen, state=state)


def _drive(**config: Any) -> GoogleDriveConnector:
    secrets = MockSecretProvider()
    return GoogleDriveConnector(
        secret_provider=secrets,
        config=config or None,
        auth_provider=StaticTokenAuthProvider(
            secret_provider=secrets, secret_key="GOOGLE_DRIVE_ACCESS_TOKEN"
        ),
    )


async def test_download_returns_text_as_text(drive: types.SimpleNamespace) -> None:
    drive.state.update(
        content="Debt service coverage of at least 1.25 \u2713".encode(),
        headers={"content-type": "text/plain; charset=utf-8"},
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "abc_123-X"})
    assert result.success, result.message
    assert result.data == {
        "file_id": "abc_123-X",
        "content_type": "text/plain",
        "size": len("Debt service coverage of at least 1.25 \u2713".encode()),
        "encoding": "utf-8",
        "content": "Debt service coverage of at least 1.25 \u2713",
    }
    request = drive.seen[-1]
    assert request.method == "GET"
    assert request.url.path == "/drive/v3/files/abc_123-X"
    assert dict(request.url.params) == {"alt": "media", "supportsAllDrives": "true"}
    assert request.headers["Authorization"] == "Bearer ya29.dummy"
    assert "acknowledgeAbuse" not in str(request.url)  # a file Drive flags as abusive must fail


async def test_download_returns_binary_as_base64_that_decodes_to_the_same_bytes(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(content=PDF, headers={"content-type": "application/pdf"})
    result = await _drive().run({"action": "drive_files_download", "fileId": "pdf1"})
    assert result.success, result.message
    assert result.data["encoding"] == "base64"
    assert result.data["content_type"] == "application/pdf"
    assert result.data["size"] == len(PDF)
    assert base64.b64decode(result.data["content"]) == PDF


async def test_download_sends_text_that_is_not_valid_utf8_as_base64(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(content=b"caf\xe9", headers={"content-type": "text/plain"})
    result = await _drive().run({"action": "drive_files_download", "fileId": "latin1"})
    assert result.success, result.message
    assert result.data["encoding"] == "base64"
    assert base64.b64decode(result.data["content"]) == b"caf\xe9"


async def test_download_can_turn_shared_drives_off(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=b"x", headers={"content-type": "text/plain"})
    await _drive().run(
        {"action": "drive_files_download", "fileId": "f", "supportsAllDrives": False}
    )
    assert dict(drive.seen[-1].url.params)["supportsAllDrives"] == "false"


@pytest.mark.parametrize("bad", ["../etc/passwd", "a/b", "id with space", "", "x" * 201])
def test_download_file_id_is_checked(bad: str) -> None:
    with pytest.raises(ValidationError):
        DriveFilesDownloadInput(fileId=bad)


async def test_download_refuses_a_file_that_says_it_is_too_big(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(content=b"x" * 100, headers={"content-type": "application/pdf"})
    result = await _drive(max_download_bytes=10).run(
        {"action": "drive_files_download", "fileId": "big"}
    )
    assert not result.success
    assert result.error_code == "DRIVE_CONTENT_TOO_LARGE"
    assert result.error_category == ErrorCategory.BUSINESS
    assert "max_download_bytes" in result.message


async def test_download_stops_reading_when_a_stream_passes_the_cap(
    drive: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Content-Length: the cap is enforced while reading, not after the whole file arrived."""
    consumed: list[int] = []

    async def body() -> Any:
        for i in range(1000):
            consumed.append(i)
            yield b"x" * 10

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=body()))
    )
    monkeypatch.setattr(rest, "_shared_client", lambda _trust_env: client)
    result = await _drive(max_download_bytes=25).run(
        {"action": "drive_files_download", "fileId": "stream"}
    )
    assert result.error_code == "DRIVE_CONTENT_TOO_LARGE"
    assert len(consumed) < 10  # it read a few chunks, not all 1000


async def test_download_uses_the_default_cap_when_the_setting_is_not_a_number(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(content=b"small", headers={"content-type": "text/plain"})
    result = await _drive(max_download_bytes="lots").run(
        {"action": "drive_files_download", "fileId": "f"}
    )
    assert result.success, result.message


async def test_download_shows_drives_reason_when_the_file_cannot_be_downloaded(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(
        status=403,
        content=(
            b'{"error": {"code": 403, "message": "Only files with binary content can be downloaded.",'
            b' "errors": [{"reason": "fileNotDownloadable"}]}}'
        ),
        headers={"content-type": "application/json"},
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "doc1"})
    assert not result.success
    assert result.error_category == ErrorCategory.BUSINESS
    assert "fileNotDownloadable" in result.message
    assert "Only files with binary content" in result.message


async def test_download_of_a_missing_file_is_a_business_error(drive: types.SimpleNamespace) -> None:
    drive.state.update(status=404, content=b"not json", headers={"content-type": "text/plain"})
    result = await _drive().run({"action": "drive_files_download", "fileId": "nope"})
    assert not result.success
    assert result.error_category == ErrorCategory.BUSINESS
    assert "404" in result.message


async def test_export_to_text_returns_the_text(drive: types.SimpleNamespace) -> None:
    drive.state.update(
        content=b"# Credit policy\n\nDSCR >= 1.25", headers={"content-type": "text/markdown"}
    )
    result = await _drive().run(
        {"action": "drive_files_export", "fileId": "doc1", "mimeType": "text/markdown"}
    )
    assert result.success, result.message
    assert result.data["encoding"] == "utf-8"
    assert result.data["content"] == "# Credit policy\n\nDSCR >= 1.25"
    request = drive.seen[-1]
    assert request.url.path == "/drive/v3/files/doc1/export"
    assert dict(request.url.params) == {"mimeType": "text/markdown"}  # no alt, no other parameter


async def test_export_to_pdf_keeps_every_byte(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=PDF, headers={"content-type": "application/pdf"})
    result = await _drive().run(
        {"action": "drive_files_export", "fileId": "doc1", "mimeType": "application/pdf"}
    )
    assert result.success, result.message
    assert result.data["encoding"] == "base64"
    assert result.data["content_type"] == "application/pdf"
    assert result.data["size"] == len(PDF)
    assert base64.b64decode(result.data["content"]) == PDF  # it was corrupted into text before


async def test_export_over_the_cap_is_refused(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=PDF * 10, headers={"content-type": "application/pdf"})
    result = await _drive(max_download_bytes=20).run(
        {"action": "drive_files_export", "fileId": "doc1", "mimeType": "application/pdf"}
    )
    assert result.error_code == "DRIVE_CONTENT_TOO_LARGE"


async def test_export_shows_drives_reason_when_the_export_is_too_large(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(
        status=403,
        content=b'{"error": {"message": "This file is too large to be exported.", "errors": [{"reason": "exportSizeLimitExceeded"}]}}',
        headers={"content-type": "application/json"},
    )
    result = await _drive().run(
        {"action": "drive_files_export", "fileId": "doc1", "mimeType": "application/pdf"}
    )
    assert not result.success
    assert "exportSizeLimitExceeded" in result.message


async def test_export_quotes_the_file_id_into_the_path(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=b"x", headers={"content-type": "text/plain"})
    await _drive().run({"action": "drive_files_export", "fileId": "a/b", "mimeType": "text/plain"})
    assert drive.seen[-1].url.raw_path.split(b"?")[0] == b"/drive/v3/files/a%2Fb/export"


async def test_the_metadata_get_is_unchanged_and_still_json_only(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(
        content=b'{"id": "f1", "name": "Credit Policy"}',
        headers={"content-type": "application/json"},
    )
    result = await _drive().run({"action": "drive_files_get", "fileid": "f1", "fields": "id,name"})
    assert result.success, result.message
    assert result.data["name"] == "Credit Policy"
    refused = await _drive().run({"action": "drive_files_get", "fileid": "f1", "alt": "media"})
    assert not refused.success  # content is only available through drive_files_download


def test_the_lending_profile_is_only_what_the_prd_grants() -> None:
    """PRD 5.8: read (list, metadata, download or export) and upload. No delete, trash or permissions."""
    path = Path(__file__).resolve().parents[1] / "expose/google_drive/google-drive-lending.yaml"
    actions = set(yaml.safe_load(path.read_text(encoding="utf-8"))["actions"])
    assert actions == {
        "drive_files_list",
        "drive_files_get",
        "drive_files_export",
        "drive_files_download",
        "drive_files_upload",
    }
    assert actions <= set(GoogleDriveConnector.nw_action_metas())


async def test_download_error_without_a_drive_reason_still_fails_clearly(
    drive: types.SimpleNamespace,
) -> None:
    drive.state.update(
        status=500, content=b'{"error": {}}', headers={"content-type": "application/json"}
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "f"})
    assert not result.success
    assert "500" in result.message
    assert "[" not in result.message  # nothing to add, so the message is the shared one


# ---- review fixes: the limit setting, compression, and query-string auth -------------------------

DEFAULT_CAP = 5 * 1024 * 1024


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (10485760, 10485760),
        ("10485760", 10485760),  # a ${VAR} in connectors.yaml arrives as text
        (" 10485760 ", 10485760),
        (10485760.0, 10485760),
        (None, DEFAULT_CAP),
    ],
)
def test_max_download_bytes_accepts_a_whole_number_in_any_of_these_forms(
    value: Any, expected: int, caplog: pytest.LogCaptureFixture
) -> None:
    config = {} if value is None else {"max_download_bytes": value}
    with caplog.at_level(logging.WARNING, logger="connectors.google_drive"):
        assert _drive(**config)._download_limit() == expected
    assert not caplog.records  # nothing to warn about


@pytest.mark.parametrize("value", [True, False, 0, -5, "lots", "12.5", "", 12.5, [], {}])
def test_max_download_bytes_that_is_not_usable_falls_back_and_says_so(
    value: Any, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="connectors.google_drive"):
        assert _drive(max_download_bytes=value)._download_limit() == DEFAULT_CAP
    assert "Ignoring max_download_bytes" in caplog.text


async def test_a_string_limit_is_used_for_a_real_download(drive: types.SimpleNamespace) -> None:
    drive.state.update(
        content=b"x" * (6 * 1024 * 1024), headers={"content-type": "application/pdf"}
    )
    result = await _drive(max_download_bytes="10485760").run(
        {"action": "drive_files_download", "fileId": "big"}
    )
    assert result.success, result.message
    assert result.data["size"] == 6 * 1024 * 1024


async def test_content_is_requested_uncompressed(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=b"x", headers={"content-type": "text/plain"})
    await _drive().run({"action": "drive_files_download", "fileId": "f"})
    await _drive().run({"action": "drive_files_export", "fileId": "f", "mimeType": "text/plain"})
    assert [r.headers["accept-encoding"] for r in drive.seen] == ["identity", "identity"]


async def test_the_size_message_says_what_was_announced(drive: types.SimpleNamespace) -> None:
    drive.state.update(content=b"x" * 100, headers={"content-type": "application/pdf"})
    result = await _drive(max_download_bytes=10).run(
        {"action": "drive_files_download", "fileId": "f"}
    )
    assert "The response is 100 bytes" in result.message


async def test_a_small_compressed_body_cannot_expand_past_the_cap_in_memory(
    drive: types.SimpleNamespace,
) -> None:
    """57 KB of gzip that decodes to 60 MB used to be decoded whole (about 135 MB) before the check."""
    decoded = b"A" * 60_000_000
    packed = gzip.compress(decoded)
    del decoded
    drive.state.update(
        content=packed, headers={"content-encoding": "gzip", "content-type": "text/plain"}
    )
    tracemalloc.start()
    result = await _drive(max_download_bytes=1_000_000).run(
        {"action": "drive_files_download", "fileId": "bomb"}
    )
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert result.error_code == "DRIVE_CONTENT_TOO_LARGE"
    assert peak < 15 * 1024 * 1024


async def test_a_gzip_response_within_the_cap_is_decoded(drive: types.SimpleNamespace) -> None:
    text = "Debt service coverage of at least 1.25 " * 50
    drive.state.update(
        content=gzip.compress(text.encode()),
        headers={"content-encoding": "gzip", "content-type": "text/plain"},
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "f"})
    assert result.success, result.message
    assert result.data["content"] == text
    assert result.data["size"] == len(text.encode())  # the decoded size, not the compressed one


@pytest.mark.parametrize("encoding", ["br", "zstd", "gzip, br"])
async def test_an_encoding_that_is_not_gzip_or_deflate_is_refused(
    drive: types.SimpleNamespace, encoding: str
) -> None:
    drive.state.update(
        content=b"x", headers={"content-encoding": encoding, "content-type": "text/plain"}
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "f"})
    assert result.error_code == "DRIVE_CONTENT_UNREADABLE"
    assert result.error_category == ErrorCategory.BUSINESS


async def test_damaged_compressed_data_fails_clearly(drive: types.SimpleNamespace) -> None:
    drive.state.update(
        content=b"this is not gzip data at all",
        headers={"content-encoding": "gzip", "content-type": "text/plain"},
    )
    result = await _drive().run({"action": "drive_files_download", "fileId": "f"})
    assert result.error_code == "DRIVE_CONTENT_UNREADABLE"
    assert "could not be decoded" in result.message


def _query_auth_drive() -> GoogleDriveConnector:
    secrets = MockSecretProvider()
    return GoogleDriveConnector(
        secret_provider=secrets,
        auth_provider=ApiKeyQueryAuthProvider(
            secret_provider=secrets, secret_key="GOOGLE_DRIVE_ACCESS_TOKEN", name="key"
        ),
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "drive_files_download", "fileId": "f"},
        {"action": "drive_files_export", "fileId": "f", "mimeType": "text/plain"},
        {"action": "drive_files_upload", "name": "a.txt", "mimeType": "text/plain", "content": "x"},
        {"action": "drive_files_list"},  # the generated path, as the reference
    ],
    ids=["download", "export", "upload", "list"],
)
async def test_a_provider_that_authenticates_through_the_query_string_works_for_every_action(
    drive: types.SimpleNamespace, payload: dict[str, Any]
) -> None:
    drive.state.update(content=b'{"id": "x"}', headers={"content-type": "application/json"})
    result = await _query_auth_drive().run(payload)
    assert result.success, result.message
    request = drive.seen[-1]
    assert request.url.params["key"] == "ya29.dummy"
    assert "authorization" not in request.headers


async def test_the_url_is_logged_without_its_query(
    drive: types.SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    drive.state.update(content=b"x", headers={"content-type": "text/plain"})
    with caplog.at_level(logging.INFO, logger="connectors.google_drive"):
        await _query_auth_drive().run({"action": "drive_files_download", "fileId": "abc"})
    urls = [r.url for r in caplog.records if getattr(r, "url", None)]
    assert urls == ["https://www.googleapis.com/drive/v3/files/abc"]  # no alt, no key
