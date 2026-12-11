"""Google API 호출 공통 층 — 전송 · 오류 분류 · 원본 저장 (PLAN §3).

응답은 `<out_dir>/api/<name>.json` 에 원본 그대로 남긴다(URL 의 비밀 값은 가린다).
오류 메시지에는 HTTP 상태 · API 상태 · 사유만 넣고, 본문 원문은 넣지 않는다.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

Transport = Callable[[urllib.request.Request, float], tuple[int, dict[str, str], bytes]]

_NAME_PATTERN = re.compile(r"[a-z0-9_.-]+")
_MASK_PATTERN = re.compile(r"(?<=[?&])(key|access_token|token|client_secret|refresh_token)=[^&#]*")
_QUOTA_REASONS = frozenset(
    {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}
)
_AUTH_REASONS = frozenset({"insufficientPermissions", "forbidden"})
_TEXT_LIMIT = 2000


class ApiError(Exception):
    """Google API 호출 실패. `status` 는 HTTP 상태이며 연결 실패는 0."""

    def __init__(self, message: str, *, status: int = 0) -> None:
        """오류를 만든다.

        Args:
            message: 비밀값이 없는 짧은 한국어 메시지.
            status: HTTP 상태 코드(연결 실패는 0).
        """
        super().__init__(message)
        self.status = status


class AuthError(ApiError):
    """인증 실패 · 첫 동의 필요 · 토큰 갱신 실패."""


class QuotaError(ApiError):
    """쿼터 · 속도 제한 초과."""


def urllib_transport(
    req: urllib.request.Request, timeout: float
) -> tuple[int, dict[str, str], bytes]:
    """urllib 으로 요청을 보내고 (상태, 헤더, 본문)을 돌려준다.

    HTTP 오류 응답은 예외가 아니라 일반 반환값으로 돌려준다.

    Args:
        req: 보낼 요청.
        timeout: 제한 시간(초).

    Returns:
        (HTTP 상태, 응답 헤더, 응답 본문).

    Raises:
        ApiError: 연결 실패 또는 제한 시간 초과(status=0). 사유 클래스 이름만 담는다.
    """
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        finally:
            exc.close()
        return exc.code, dict(exc.headers.items()), body
    except urllib.error.URLError as exc:
        raise ApiError(f"연결 실패: {type(exc.reason).__name__}") from None
    except TimeoutError:
        raise ApiError("연결 실패: TimeoutError") from None


def mask_url(url: str) -> str:
    """URL 쿼리의 비밀 파라미터 값을 `***` 로 바꾼다.

    대상: key, access_token, token, client_secret, refresh_token.

    Args:
        url: 원본 URL.

    Returns:
        비밀 값이 가려진 URL.
    """
    return _MASK_PATTERN.sub(r"\1=***", url)


def _error_detail(body: bytes) -> tuple[str, str]:
    """Google 오류 본문에서 (API 상태 문자열, 사유)를 꺼낸다. 해석 못 하면 빈 값."""
    try:
        data: Any = json.loads(body)
    except ValueError:
        return "", ""
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return "", ""
    api_status = error.get("status")
    reason = ""
    errors = error.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        value = errors[0].get("reason")
        if isinstance(value, str):
            reason = value
    return (api_status if isinstance(api_status, str) else ""), reason


def classify_error(status: int, body: bytes) -> ApiError:
    """HTTP 오류 응답을 AuthError · QuotaError · ApiError 중 하나로 바꾼다.

    Args:
        status: HTTP 상태 코드(400 이상).
        body: 응답 본문 원문.

    Returns:
        분류된 오류 인스턴스(raise 하지 않는다).
    """
    api_status, reason = _error_detail(body)
    detail = f"HTTP {status}"
    if api_status:
        detail += f", {api_status}"
    if reason:
        detail += f", 사유 {reason}"
    if status == 401:
        return AuthError(f"인증 실패 ({detail})", status=status)
    if (
        status == 429
        or api_status == "RESOURCE_EXHAUSTED"
        or (status == 403 and reason in _QUOTA_REASONS)
    ):
        return QuotaError(f"쿼터 초과 ({detail})", status=status)
    if status == 403 and reason in _AUTH_REASONS:
        return AuthError(f"권한 없음 ({detail})", status=status)
    return ApiError(f"API 오류 ({detail})", status=status)


class ApiClient:
    """Google API GET 호출 · 원본 저장 · 호출 기록."""

    def __init__(
        self,
        out_dir: Path,
        token: Callable[[], str],
        *,
        transport: Transport = urllib_transport,
        timeout: float = 30.0,
    ) -> None:
        """클라이언트를 만든다.

        Args:
            out_dir: 원본을 저장할 폴더 (`api/` 하위에 쓴다).
            token: 호출마다 액세스 토큰을 돌려주는 함수.
            transport: HTTP 전송 함수(테스트에서 가짜로 바꾼다).
            timeout: 요청 제한 시간(초).
        """
        self._out_dir = out_dir
        self._token = token
        self._transport = transport
        self._timeout = timeout
        self.calls: list[dict[str, Any]] = []

    def get_json(self, name: str, url: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        """GET 을 보내고 JSON 객체를 돌려준다. 응답은 항상 원본 파일로 남긴다.

        Args:
            name: 저장 이름(소문자 · 숫자 · `_.-`). 파일명 `api/<name>.json` 이 된다.
            url: 기본 URL(쿼리 제외).
            params: 쿼리 파라미터.

        Returns:
            파싱된 JSON 객체.

        Raises:
            ValueError: 이름 형식이 맞지 않을 때.
            AuthError: 인증 실패(401, 권한 없음 403).
            QuotaError: 쿼터 · 속도 제한 초과.
            ApiError: 그 밖의 오류 또는 JSON 객체가 아닌 2xx 응답.
        """
        if not _NAME_PATTERN.fullmatch(name):
            raise ValueError("호출 이름은 소문자 · 숫자 · _.- 만 쓸 수 있다")
        full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
        req = urllib.request.Request(
            full_url,
            headers={"Authorization": f"Bearer {self._token()}", "Accept": "application/json"},
            method="GET",
        )
        status, _headers, raw = self._transport(req, self._timeout)
        text = raw.decode("utf-8", errors="replace")
        is_json = True
        try:
            body: Any = json.loads(text)
        except ValueError:
            body = {"_text": text[:_TEXT_LIMIT]}
            is_json = False

        masked = mask_url(full_url)
        self._save(
            name,
            {
                "name": name,
                "url": masked,
                "status": status,
                "fetched_at": datetime.now(UTC).isoformat(),
                "body": body,
            },
        )
        self.calls.append(
            {"name": name, "url": masked, "status": status, "file": f"api/{name}.json"}
        )

        if status >= 400:
            raise classify_error(status, raw)
        if not is_json or not isinstance(body, dict):
            raise ApiError("JSON 객체 응답이 아님", status=status)
        return body

    def _save(self, name: str, record: dict[str, Any]) -> None:
        """원본 기록을 `api/<name>.json` 에 쓴다(폴더는 700)."""
        api_dir = self._out_dir / "api"
        api_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = api_dir / f"{name}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
