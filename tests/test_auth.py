"""auth 테스트 — 가짜 POST 함수만 쓴다(네트워크 없음)."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
import stat
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from collector import auth
from collector.apihttp import ApiError, AuthError

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _load_auth_setup() -> ModuleType:
    """scripts/auth_setup.py 를 파일 경로로 불러온다."""
    spec = importlib.util.spec_from_file_location("auth_setup", REPO / "scripts" / "auth_setup.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


auth_setup = _load_auth_setup()


class FakePost:
    """토큰 엔드포인트 흉내 — 호출 기록을 남긴다."""

    def __init__(self, status: int, payload: dict[str, Any]) -> None:
        self.status = status
        self.body = json.dumps(payload).encode("utf-8")
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def __call__(self, url: str, form: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
        self.calls.append((url, dict(form), timeout))
        return self.status, self.body


class ForbiddenPost:
    """호출되면 안 되는 POST — 캐시 사용 시 네트워크를 건드리지 않는지 본다."""

    def __call__(self, url: str, form: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
        raise AssertionError("토큰 엔드포인트를 부르면 안 된다")


@pytest.fixture
def client() -> auth.ClientInfo:
    return auth.ClientInfo(
        client_id="cid-test",
        client_secret="csec-test",
        auth_uri="https://accounts.test/auth",
        token_uri="https://oauth.test/token",
    )


def _write_client_file(secrets_dir: Path) -> None:
    secrets_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "installed": {
            "client_id": "cid-test",
            "client_secret": "csec-test",
            "auth_uri": "https://accounts.test/auth",
            "token_uri": "https://oauth.test/token",
        }
    }
    (secrets_dir / "google_client.json").write_text(json.dumps(data), encoding="utf-8")


def test_auth_load_client_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(AuthError, match="OAuth 클라이언트 파일 없음") as info:
        auth.load_client(tmp_path / "google_client.json")
    assert info.value.status == 0


def test_auth_load_client_reads_installed_block(tmp_path: Path) -> None:
    _write_client_file(tmp_path)
    info = auth.load_client(tmp_path / "google_client.json")
    assert info.client_id == "cid-test"
    assert info.client_secret == "csec-test"
    assert info.token_uri == "https://oauth.test/token"


def test_auth_client_repr_hides_secret(client: auth.ClientInfo) -> None:
    assert "csec-test" not in repr(client)


def test_auth_token_set_repr_hides_tokens() -> None:
    ts = auth.TokenSet(
        access_token="ya29.ACCESS-VALUE",
        expires_at=NOW,
        refresh_token="1//REFRESH-VALUE",
        scope="s",
    )
    text = repr(ts)
    assert "ACCESS-VALUE" not in text
    assert "REFRESH-VALUE" not in text


def test_auth_make_pkce_shape_and_challenge() -> None:
    verifier, challenge = auth.make_pkce()
    assert len(verifier) == 64
    assert re.fullmatch(r"[A-Za-z0-9_-]{64}", verifier)
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
    assert challenge == expected.rstrip(b"=").decode("ascii")
    assert "=" not in challenge


def test_auth_build_auth_url_has_required_params(client: auth.ClientInfo) -> None:
    url = auth.build_auth_url(client, "http://127.0.0.1:5555", "STATE", "CHALLENGE")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://accounts.test/auth"
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert query["client_id"] == "cid-test"
    assert query["redirect_uri"] == "http://127.0.0.1:5555"
    assert query["response_type"] == "code"
    assert query["access_type"] == "offline"
    assert query["prompt"] == "consent"
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"] == "CHALLENGE"
    assert query["state"] == "STATE"
    assert query["scope"].split(" ") == list(auth.GOOGLE_SCOPES)
    assert "csec-test" not in url


def test_auth_exchange_code_builds_token_set(client: auth.ClientInfo) -> None:
    post = FakePost(
        200,
        {
            "access_token": "AT-1",
            "expires_in": 3600,
            "refresh_token": "RT-1",
            "scope": "scope-a scope-b",
        },
    )
    ts = auth.exchange_code(client, "CODE", "http://127.0.0.1:5555", "VERIFIER", post=post, now=NOW)

    assert ts.access_token == "AT-1"
    assert ts.refresh_token == "RT-1"
    assert ts.scope == "scope-a scope-b"
    assert ts.expires_at == NOW + timedelta(seconds=3600)
    url, form, _timeout = post.calls[0]
    assert url == "https://oauth.test/token"
    assert form["grant_type"] == "authorization_code"
    assert form["code_verifier"] == "VERIFIER"
    assert form["code"] == "CODE"


def test_auth_exchange_code_error_message_has_only_error_code(client: auth.ClientInfo) -> None:
    post = FakePost(400, {"error": "invalid_grant", "error_description": "csec-test CODE"})
    with pytest.raises(AuthError) as info:
        auth.exchange_code(client, "CODE", "http://127.0.0.1:5555", "V", post=post, now=NOW)
    assert str(info.value) == "토큰 요청 실패: invalid_grant"
    assert "csec-test" not in str(info.value)


def test_auth_refresh_keeps_refresh_token_when_absent(client: auth.ClientInfo) -> None:
    post = FakePost(200, {"access_token": "AT-2", "expires_in": 3600})
    ts = auth.refresh(client, "RT-OLD", post=post, now=NOW)
    assert ts.access_token == "AT-2"
    assert ts.refresh_token == "RT-OLD"
    assert post.calls[0][1]["grant_type"] == "refresh_token"


def test_auth_refresh_uses_new_refresh_token_when_present(client: auth.ClientInfo) -> None:
    post = FakePost(200, {"access_token": "AT-3", "expires_in": 60, "refresh_token": "RT-NEW"})
    ts = auth.refresh(client, "RT-OLD", post=post, now=NOW)
    assert ts.refresh_token == "RT-NEW"


def test_auth_refresh_invalid_grant_raises(client: auth.ClientInfo) -> None:
    post = FakePost(200, {"error": "invalid_grant"})
    with pytest.raises(AuthError, match="invalid_grant"):
        auth.refresh(client, "RT-OLD", post=post, now=NOW)


def test_auth_token_store_round_trip_and_permissions(tmp_path: Path) -> None:
    secrets_dir = tmp_path / "secrets"
    store = auth.TokenStore(secrets_dir / "google_token.json")
    ts = auth.TokenSet(access_token="AT", expires_at=NOW, refresh_token="RT", scope="s")

    store.save(ts)

    assert store.load() == ts
    file_mode = stat.S_IMODE((secrets_dir / "google_token.json").stat().st_mode)
    dir_mode = stat.S_IMODE(secrets_dir.stat().st_mode)
    assert file_mode == 0o600
    assert dir_mode == 0o700


def test_auth_token_store_load_missing_returns_none(tmp_path: Path) -> None:
    assert auth.TokenStore(tmp_path / "missing.json").load() is None


def test_auth_google_uses_cached_token_when_fresh(tmp_path: Path, client: auth.ClientInfo) -> None:
    secrets_dir = tmp_path / "secrets"
    _write_client_file(secrets_dir)
    auth.TokenStore(secrets_dir / "google_token.json").save(
        auth.TokenSet(
            access_token="cached-AT",
            expires_at=NOW + timedelta(hours=1),
            refresh_token="RT",
            scope="s",
        )
    )
    google = auth.GoogleAuth(secrets_dir, post=ForbiddenPost(), clock=lambda: NOW)
    assert google.access_token() == "cached-AT"


def test_auth_google_refreshes_near_expiry_and_saves(tmp_path: Path) -> None:
    secrets_dir = tmp_path / "secrets"
    _write_client_file(secrets_dir)
    store = auth.TokenStore(secrets_dir / "google_token.json")
    store.save(
        auth.TokenSet(
            access_token="old-AT",
            expires_at=NOW + timedelta(seconds=30),
            refresh_token="RT-1",
            scope="s1",
        )
    )
    post = FakePost(200, {"access_token": "new-AT", "expires_in": 3600})

    google = auth.GoogleAuth(secrets_dir, post=post, clock=lambda: NOW)
    assert google.access_token() == "new-AT"

    saved = store.load()
    assert saved is not None
    assert saved.access_token == "new-AT"
    assert saved.refresh_token == "RT-1"
    assert saved.scope == "s1"
    assert post.calls[0][1]["refresh_token"] == "RT-1"


def test_auth_google_without_token_file_asks_first_consent(tmp_path: Path) -> None:
    google = auth.GoogleAuth(tmp_path, post=ForbiddenPost(), clock=lambda: NOW)
    with pytest.raises(AuthError, match="첫 동의 필요: python scripts/auth_setup.py google"):
        google.access_token()


def test_auth_google_expired_without_refresh_token_asks_first_consent(tmp_path: Path) -> None:
    _write_client_file(tmp_path)
    auth.TokenStore(tmp_path / "google_token.json").save(
        auth.TokenSet(
            access_token="x", expires_at=NOW - timedelta(minutes=5), refresh_token=None, scope=""
        )
    )
    google = auth.GoogleAuth(tmp_path, post=ForbiddenPost(), clock=lambda: NOW)
    with pytest.raises(AuthError, match="첫 동의 필요"):
        google.access_token()


def test_auth_google_refresh_failure_propagates(tmp_path: Path) -> None:
    _write_client_file(tmp_path)
    auth.TokenStore(tmp_path / "google_token.json").save(
        auth.TokenSet(access_token="x", expires_at=NOW, refresh_token="RT", scope="")
    )
    google = auth.GoogleAuth(
        tmp_path, post=FakePost(400, {"error": "invalid_grant"}), clock=lambda: NOW
    )
    with pytest.raises(AuthError, match="invalid_grant"):
        google.access_token()


def test_auth_setup_parse_callback_returns_code() -> None:
    assert auth_setup.parse_callback("/?state=S1&code=C1&scope=x", "S1") == "C1"


def test_auth_setup_parse_callback_rejects_state_mismatch() -> None:
    with pytest.raises(AuthError, match="state"):
        auth_setup.parse_callback("/?state=OTHER&code=C1", "S1")


def test_auth_setup_parse_callback_rejects_non_ascii_state() -> None:
    with pytest.raises(AuthError):
        auth_setup.parse_callback("/?state=%ED%95%9C&code=C1", "S1")


def test_auth_setup_parse_callback_reports_error_param() -> None:
    with pytest.raises(AuthError, match="access_denied"):
        auth_setup.parse_callback("/?error=access_denied&state=S1", "S1")


def test_auth_setup_parse_callback_requires_code() -> None:
    with pytest.raises(AuthError, match="코드"):
        auth_setup.parse_callback("/?state=S1", "S1")


def _fake_browser_callbacks(
    monkeypatch: pytest.MonkeyPatch, paths_secrets: Path
) -> list[str]:
    """브라우저 대신 루프백으로 요청을 보내는 가짜 webbrowser.open 을 건다.

    요청 순서: 빈 경로(favicon) → 다른 state → 맞는 state 의 코드. 받은 코드를 돌려준다.
    """
    import threading
    import urllib.request

    got: list[str] = []

    def fake_open(url: str) -> bool:
        redirect = parse_qs(urlsplit(url).query)["redirect_uri"][0]
        state = parse_qs(urlsplit(url).query)["state"][0]
        paths = [
            "/favicon.ico",
            "/?state=WRONG&code=BAD",
            f"/?state={state}&code=GOOD-CODE",
        ]

        def worker() -> None:
            for path in paths:
                try:
                    with urllib.request.urlopen(redirect + path, timeout=5) as resp:
                        resp.read()
                except Exception:  # noqa: BLE001 - 4xx 응답은 무시하고 다음 요청을 보낸다
                    pass

        threading.Thread(target=worker, daemon=True).start()
        return True

    def fake_exchange(
        client: auth.ClientInfo, code: str, redirect_uri: str, verifier: str, now: datetime
    ) -> auth.TokenSet:
        got.append(code)
        return auth.TokenSet(
            access_token="access-value",
            expires_at=NOW + timedelta(hours=1),
            refresh_token="refresh-value",
            scope="scope-x",
        )

    monkeypatch.setattr(auth_setup.webbrowser, "open", fake_open)
    monkeypatch.setattr(auth, "exchange_code", fake_exchange)
    return got


def test_auth_setup_run_google_ignores_mismatched_state_until_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """state 가 다른 요청과 쿼리 없는 요청은 무시하고, 맞는 state 의 코드로 끝낸다."""
    from collector.config import Paths

    paths = Paths.at(tmp_path)
    _write_client_file(paths.secrets)
    got = _fake_browser_callbacks(monkeypatch, paths.secrets)

    assert auth_setup.run_google(paths, timeout_s=20.0) == 0
    assert got == ["GOOD-CODE"]


def test_auth_setup_run_google_matching_error_ends_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """state 가 맞는 오류 응답은 그 자리에서 실패로 끝난다."""
    from collector.config import Paths

    paths = Paths.at(tmp_path)
    _write_client_file(paths.secrets)

    def fake_open(url: str) -> bool:
        query = parse_qs(urlsplit(url).query)
        redirect = query["redirect_uri"][0]
        state = query["state"][0]

        def worker() -> None:
            import urllib.request

            try:
                urllib.request.urlopen(f"{redirect}/?error=access_denied&state={state}", timeout=5)
            except Exception:  # noqa: BLE001 - 400 응답은 무시
                pass

        import threading

        threading.Thread(target=worker, daemon=True).start()
        return True

    monkeypatch.setattr(auth_setup.webbrowser, "open", fake_open)
    assert auth_setup.run_google(paths, timeout_s=20.0) == 1


def test_auth_urllib_post_timeout_becomes_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """연결 제한 시간은 ApiError(status=0)로 바꾸고 클래스 이름만 남긴다."""

    def timeout_open(req: Any, timeout: float = 0) -> Any:
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", timeout_open)
    with pytest.raises(ApiError) as info:
        auth.urllib_post("https://oauth.test/token", {"a": "b"}, 5.0)
    assert info.value.status == 0
    assert str(info.value) == "연결 실패: TimeoutError"


def test_auth_urllib_post_os_error_becomes_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """소켓 오류(OSError)도 ApiError 로 바꾼다."""

    def broken_open(req: Any, timeout: float = 0) -> Any:
        raise OSError("socket broke token=SECRET")

    monkeypatch.setattr(urllib.request, "urlopen", broken_open)
    with pytest.raises(ApiError) as info:
        auth.urllib_post("https://oauth.test/token", {"a": "b"}, 5.0)
    assert str(info.value) == "연결 실패: OSError"


def test_auth_setup_main_reports_api_error_and_returns_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main 은 ApiError 도 잡아 `실패:` 한 줄을 stderr 에 쓰고 1 을 돌려준다."""

    def failing_run(paths: Any, timeout_s: float = 0.0) -> int:
        raise ApiError("연결 실패: TimeoutError")

    monkeypatch.setattr(auth_setup, "run_google", failing_run)
    assert auth_setup.main(["google"]) == 1
    assert "실패: 연결 실패: TimeoutError" in capsys.readouterr().err
