"""Google 설치 앱 OAuth — 루프백 + PKCE 토큰 교환 · 갱신 · 저장 (PLAN §3).

클라이언트 비밀값과 토큰은 예외 메시지 · 출력 · repr 에 넣지 않는다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from collector.apihttp import ApiError, AuthError

GOOGLE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
AUTH_TIMEOUT_S = 30.0
REFRESH_MARGIN = timedelta(seconds=60)
_CLIENT_KEYS = ("client_id", "client_secret", "auth_uri", "token_uri")
_ERROR_CODE = re.compile(r"[a-z_]{1,40}")

PostForm = Callable[[str, Mapping[str, str], float], tuple[int, bytes]]


@dataclass(frozen=True)
class ClientInfo:
    """OAuth 클라이언트 정보 (`google_client.json` 의 installed 블록)."""

    client_id: str
    client_secret: str = field(repr=False)
    auth_uri: str
    token_uri: str


@dataclass(frozen=True)
class TokenSet:
    """액세스 토큰 묶음. 토큰 값은 repr 에 나오지 않는다."""

    access_token: str = field(repr=False)
    expires_at: datetime
    refresh_token: str | None = field(repr=False)
    scope: str


def _utc_now() -> datetime:
    """현재 시각(UTC, aware)."""
    return datetime.now(UTC)


def load_client(path: Path) -> ClientInfo:
    """OAuth 클라이언트 파일을 읽는다.

    Args:
        path: `google_client.json` 경로.

    Returns:
        클라이언트 정보.

    Raises:
        AuthError: 파일이 없거나 형식이 맞지 않을 때.
    """
    if not path.exists():
        raise AuthError("OAuth 클라이언트 파일 없음")
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AuthError("OAuth 클라이언트 파일 형식 오류") from None
    block = data.get("installed") if isinstance(data, dict) else None
    if not isinstance(block, dict) or not all(isinstance(block.get(k), str) for k in _CLIENT_KEYS):
        raise AuthError("OAuth 클라이언트 파일 형식 오류")
    return ClientInfo(
        client_id=block["client_id"],
        client_secret=block["client_secret"],
        auth_uri=block["auth_uri"],
        token_uri=block["token_uri"],
    )


def make_pkce() -> tuple[str, str]:
    """PKCE 검증기(verifier)와 챌린지(S256)를 만든다.

    Returns:
        (verifier 64자, challenge 의 base64url 값 — 패딩 없음).
    """
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_auth_url(
    client: ClientInfo,
    redirect_uri: str,
    state: str,
    challenge: str,
    scopes: tuple[str, ...] = GOOGLE_SCOPES,
) -> str:
    """Google 동의 화면 주소를 만든다(비밀값 없음).

    Args:
        client: OAuth 클라이언트.
        redirect_uri: 루프백 주소(예: http://127.0.0.1:5555).
        state: 무작위 state 값.
        challenge: PKCE 챌린지.
        scopes: 요청할 권한 목록.

    Returns:
        동의 화면 URL.
    """
    params = {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"{client.auth_uri}?{urllib.parse.urlencode(params)}"


def urllib_post(url: str, form: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
    """폼 본문을 POST 하고 (상태, 본문)을 돌려준다. HTTP 오류도 일반 반환값이다.

    Args:
        url: 토큰 엔드포인트.
        form: 폼 필드.
        timeout: 제한 시간(초).

    Returns:
        (HTTP 상태, 응답 본문).

    Raises:
        ApiError: 연결 실패(status=0). 사유 클래스 이름만 담는다.
    """
    data = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        finally:
            exc.close()
    except urllib.error.URLError as exc:
        raise ApiError(f"연결 실패: {type(exc.reason).__name__}") from None
    except (TimeoutError, OSError) as exc:
        raise ApiError(f"연결 실패: {type(exc).__name__}") from None


def _token_from_response(
    status: int, body: bytes, now: datetime, fallback_refresh: str | None
) -> TokenSet:
    """토큰 엔드포인트 응답을 TokenSet 으로 바꾼다. 실패는 AuthError."""
    try:
        data: Any = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise AuthError("토큰 응답 해석 실패", status=status)
    error = data.get("error")
    if status != 200 or error is not None:
        code = error if isinstance(error, str) and _ERROR_CODE.fullmatch(error) else "unknown"
        raise AuthError(f"토큰 요청 실패: {code}", status=status)
    access = data.get("access_token")
    expires_in = data.get("expires_in")
    if not isinstance(access, str) or not access or not isinstance(expires_in, int):
        raise AuthError("토큰 응답 형식 오류", status=status)
    refresh = data.get("refresh_token")
    scope = data.get("scope")
    return TokenSet(
        access_token=access,
        expires_at=now + timedelta(seconds=expires_in),
        refresh_token=refresh if isinstance(refresh, str) and refresh else fallback_refresh,
        scope=scope if isinstance(scope, str) else "",
    )


def exchange_code(
    client: ClientInfo,
    code: str,
    redirect_uri: str,
    verifier: str,
    *,
    post: PostForm = urllib_post,
    now: datetime,
) -> TokenSet:
    """인가 코드를 토큰으로 바꾼다(PKCE 검증기 포함).

    Args:
        client: OAuth 클라이언트.
        code: 콜백에서 받은 인가 코드.
        redirect_uri: 동의 요청 때와 같은 루프백 주소.
        verifier: PKCE 검증기.
        post: 폼 POST 함수(테스트에서 가짜로 바꾼다).
        now: 발급 시각(UTC).

    Returns:
        토큰 묶음.

    Raises:
        AuthError: 응답이 실패이거나 형식이 맞지 않을 때.
    """
    form = {
        "code": code,
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    status, body = post(client.token_uri, form, AUTH_TIMEOUT_S)
    return _token_from_response(status, body, now, None)


def refresh(
    client: ClientInfo,
    refresh_token: str,
    *,
    post: PostForm = urllib_post,
    now: datetime,
) -> TokenSet:
    """리프레시 토큰으로 액세스 토큰을 새로 받는다.

    응답에 새 리프레시 토큰이 없으면 주어진 값을 그대로 쓴다.

    Args:
        client: OAuth 클라이언트.
        refresh_token: 저장된 리프레시 토큰.
        post: 폼 POST 함수(테스트에서 가짜로 바꾼다).
        now: 발급 시각(UTC).

    Returns:
        새 토큰 묶음.

    Raises:
        AuthError: 갱신이 거부되었을 때(예: invalid_grant).
    """
    form = {
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    status, body = post(client.token_uri, form, AUTH_TIMEOUT_S)
    return _token_from_response(status, body, now, refresh_token)


class TokenStore:
    """토큰 파일 저장소 (폴더 700, 파일 600, 원자적 교체)."""

    def __init__(self, path: Path) -> None:
        """저장소를 만든다.

        Args:
            path: 토큰 JSON 파일 경로.
        """
        self._path = path

    @property
    def path(self) -> Path:
        """토큰 파일 경로."""
        return self._path

    def load(self) -> TokenSet | None:
        """저장된 토큰을 읽는다. 파일이 없으면 None.

        Raises:
            AuthError: 파일 형식이 맞지 않을 때.
        """
        if not self._path.exists():
            return None
        try:
            data: Any = json.loads(self._path.read_text(encoding="utf-8"))
            expires = datetime.fromisoformat(data["expires_at"])
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            refresh_value = data.get("refresh_token")
            return TokenSet(
                access_token=str(data["access_token"]),
                expires_at=expires,
                refresh_token=refresh_value if isinstance(refresh_value, str) else None,
                scope=str(data.get("scope", "")),
            )
        except (OSError, ValueError, KeyError, TypeError):
            raise AuthError("토큰 파일 형식 오류") from None

    def save(self, ts: TokenSet) -> None:
        """토큰을 임시 파일에 600 권한으로 쓴 뒤 원자적으로 바꾼다.

        Args:
            ts: 저장할 토큰 묶음.
        """
        parent = self._path.parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(parent, 0o700)
        payload = json.dumps(
            {
                "access_token": ts.access_token,
                "expires_at": ts.expires_at.isoformat(),
                "refresh_token": ts.refresh_token,
                "scope": ts.scope,
            },
            ensure_ascii=False,
            indent=2,
        )
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, self._path)


class GoogleAuth:
    """Google API 액세스 토큰 공급자 — 캐시 사용, 만료 전 갱신."""

    def __init__(
        self,
        secrets_dir: Path,
        *,
        post: PostForm = urllib_post,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        """공급자를 만든다.

        Args:
            secrets_dir: `google_client.json` · `google_token.json` 이 있는 폴더.
            post: 폼 POST 함수(테스트에서 가짜로 바꾼다).
            clock: 현재 시각 함수(UTC, aware).
        """
        self._client_path = secrets_dir / "google_client.json"
        self._store = TokenStore(secrets_dir / "google_token.json")
        self._post = post
        self._clock = clock

    def access_token(self) -> str:
        """유효한 액세스 토큰을 돌려준다. 만료 60초 전이면 갱신해 저장한다.

        Raises:
            AuthError: 토큰 파일 · 리프레시 토큰이 없을 때(첫 동의 필요) 또는 갱신 실패.
        """
        now = self._clock()
        current = self._store.load()
        first_consent = "첫 동의 필요: python scripts/auth_setup.py google"
        if current is None:
            raise AuthError(first_consent)
        if current.expires_at > now + REFRESH_MARGIN:
            return current.access_token
        if not current.refresh_token:
            raise AuthError(first_consent)
        client = load_client(self._client_path)
        fresh = refresh(client, current.refresh_token, post=self._post, now=now)
        fresh = replace(fresh, scope=fresh.scope or current.scope)
        self._store.save(fresh)
        return fresh.access_token
