"""apihttp 테스트 — 가짜 전송 함수만 쓴다(네트워크 없음)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from collector import apihttp
from collector.apihttp import ApiClient, ApiError, AuthError, QuotaError, mask_url

SECRET_TOKEN = "ya29.SECRET-TOKEN-VALUE"


def _google_error(code: int, api_status: str, reason: str) -> bytes:
    """Google 오류 본문 모양을 흉내 낸다 (message 에는 원문이 들어 있다)."""
    body = {
        "error": {
            "code": code,
            "status": api_status,
            "message": "raw message with detail",
            "errors": [{"reason": reason}],
        }
    }
    return json.dumps(body).encode("utf-8")


def _transport(
    status: int, payload: bytes, seen: list[urllib.request.Request] | None = None
) -> apihttp.Transport:
    """고정 응답을 돌려주는 가짜 전송 함수."""

    def fake(req: urllib.request.Request, timeout: float) -> tuple[int, dict[str, str], bytes]:
        if seen is not None:
            seen.append(req)
        return status, {}, payload

    return fake


def _client(tmp_path: Path, transport: apihttp.Transport) -> ApiClient:
    return ApiClient(tmp_path, lambda: SECRET_TOKEN, transport=transport)


class _FakeResponse:
    """urlopen 이 돌려주는 응답 흉내 (with 문 지원)."""

    status = 200
    headers = Message()

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.mark.parametrize(
    ("status", "api_status", "reason", "expected"),
    [
        (401, "UNAUTHENTICATED", "authError", AuthError),
        (403, "PERMISSION_DENIED", "insufficientPermissions", AuthError),
        (403, "PERMISSION_DENIED", "forbidden", AuthError),
        (403, "PERMISSION_DENIED", "quotaExceeded", QuotaError),
        (403, "PERMISSION_DENIED", "dailyLimitExceeded", QuotaError),
        (403, "PERMISSION_DENIED", "rateLimitExceeded", QuotaError),
        (403, "PERMISSION_DENIED", "userRateLimitExceeded", QuotaError),
        (429, "RESOURCE_EXHAUSTED", "", QuotaError),
        (400, "RESOURCE_EXHAUSTED", "", QuotaError),
        (403, "PERMISSION_DENIED", "accessNotConfigured", ApiError),
        (500, "INTERNAL", "backendError", ApiError),
    ],
)
def test_apihttp_classify_error_by_status_and_reason(
    tmp_path: Path, status: int, api_status: str, reason: str, expected: type[ApiError]
) -> None:
    client = _client(tmp_path, _transport(status, _google_error(status, api_status, reason)))
    with pytest.raises(ApiError) as info:
        client.get_json("probe", "https://example.test/v3/x", {})
    assert type(info.value) is expected
    assert info.value.status == status
    assert "raw message" not in str(info.value)
    assert SECRET_TOKEN not in str(info.value)


def test_apihttp_mask_url_hides_secret_params() -> None:
    url = (
        "https://x.test/a?part=snippet&key=AIzaKEY&access_token=ya29.AT"
        "&token=TK&client_secret=CS&refresh_token=RT&maxResults=5"
    )
    assert mask_url(url) == (
        "https://x.test/a?part=snippet&key=***&access_token=***&token=***"
        "&client_secret=***&refresh_token=***&maxResults=5"
    )


def test_apihttp_mask_url_keeps_plain_url() -> None:
    url = "https://x.test/a?part=snippet&maxResults=5"
    assert mask_url(url) == url


def test_apihttp_get_json_returns_body_and_saves_raw(tmp_path: Path) -> None:
    seen: list[urllib.request.Request] = []
    payload = json.dumps({"items": [{"id": "v1"}]}).encode("utf-8")
    client = _client(tmp_path, _transport(200, payload, seen))

    body = client.get_json(
        "channel_list", "https://example.test/v3/channels", {"part": "snippet", "maxResults": 5}
    )

    assert body == {"items": [{"id": "v1"}]}
    assert seen[0].get_header("Authorization") == f"Bearer {SECRET_TOKEN}"
    saved_text = (tmp_path / "api" / "channel_list.json").read_text(encoding="utf-8")
    saved = json.loads(saved_text)
    assert saved["name"] == "channel_list"
    assert saved["status"] == 200
    assert saved["body"] == {"items": [{"id": "v1"}]}
    assert "maxResults=5" in saved["url"]
    assert "fetched_at" in saved
    assert SECRET_TOKEN not in saved_text
    assert client.calls == [
        {
            "name": "channel_list",
            "url": "https://example.test/v3/channels?part=snippet&maxResults=5",
            "status": 200,
            "file": "api/channel_list.json",
        }
    ]


def test_apihttp_error_still_saves_file_and_records_call(tmp_path: Path) -> None:
    client = _client(
        tmp_path, _transport(403, _google_error(403, "PERMISSION_DENIED", "quotaExceeded"))
    )

    with pytest.raises(QuotaError):
        client.get_json("probe", "https://example.test/x", {"key": "AIzaKEY"})

    saved = json.loads((tmp_path / "api" / "probe.json").read_text(encoding="utf-8"))
    assert saved["status"] == 403
    assert "key=***" in saved["url"]
    assert "AIzaKEY" not in json.dumps(saved)
    assert client.calls[0]["status"] == 403


def test_apihttp_non_json_success_raises_and_truncates_text(tmp_path: Path) -> None:
    client = _client(tmp_path, _transport(200, b"x" * 5000))

    with pytest.raises(ApiError) as info:
        client.get_json("probe", "https://example.test/x", {})

    assert info.value.status == 200
    saved = json.loads((tmp_path / "api" / "probe.json").read_text(encoding="utf-8"))
    assert len(saved["body"]["_text"]) == 2000


def test_apihttp_non_object_json_success_raises(tmp_path: Path) -> None:
    client = _client(tmp_path, _transport(200, b"[1, 2]"))
    with pytest.raises(ApiError):
        client.get_json("probe", "https://example.test/x", {})


@pytest.mark.parametrize("name", ["Bad Name", "../escape", "", "a/b", "UPPER"])
def test_apihttp_rejects_invalid_name_without_calling_transport(tmp_path: Path, name: str) -> None:
    seen: list[urllib.request.Request] = []
    client = _client(tmp_path, _transport(200, b"{}", seen))

    with pytest.raises(ValueError):
        client.get_json(name, "https://example.test/x", {})
    assert seen == []


def test_urllib_transport_returns_http_error_as_normal_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        raise urllib.error.HTTPError(
            "https://example.test", 403, "Forbidden", Message(), io.BytesIO(b'{"error": 1}')
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    req = urllib.request.Request("https://example.test")

    status, _headers, body = apihttp.urllib_transport(req, 5.0)

    assert status == 403
    assert body == b'{"error": 1}'


def test_urllib_transport_success_returns_status_and_body(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        return _FakeResponse(b'{"ok": true}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    status, _headers, body = apihttp.urllib_transport(
        urllib.request.Request("https://example.test"), 5.0
    )
    assert (status, body) == (200, b'{"ok": true}')


def test_urllib_transport_connection_failure_becomes_api_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> Any:
        raise urllib.error.URLError(OSError("secret-host-detail"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(ApiError) as info:
        apihttp.urllib_transport(urllib.request.Request("https://example.test"), 5.0)

    assert info.value.status == 0
    assert str(info.value) == "연결 실패: OSError"
