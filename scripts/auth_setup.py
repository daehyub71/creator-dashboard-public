"""Google OAuth 첫 동의 CLI — `python scripts/auth_setup.py google` (PLAN §3).

루프백(127.0.0.1, 임의 포트) + PKCE 로 동의 코드를 받아 토큰을 저장소 밖에 저장한다.
토큰 · 클라이언트 비밀값은 출력하지 않는다. 접속 기록도 남기지 않는다(주소에 코드가 있다).
"""

from __future__ import annotations

import argparse
import re
import secrets
import sys
import time
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collector import auth  # noqa: E402
from collector.apihttp import ApiError, AuthError  # noqa: E402
from collector.config import Paths  # noqa: E402

CALLBACK_TIMEOUT_S = 300.0
_SAFE_CODE = re.compile(r"[a-z_]{1,40}")
_DONE_HTML = (
    '<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>완료</title>'
    "<body><h2>완료 — 창을 닫아도 됩니다</h2></body></html>"
)
_FAIL_HTML = (
    '<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><title>실패</title>'
    "<body><h2>실패 — 터미널 메시지를 확인하세요</h2></body></html>"
)


def _state_matches(path: str, expected_state: str) -> bool:
    """콜백 경로의 state 가 기대값과 같은지 본다(상수 시간 비교). 없으면 False."""
    values = parse_qs(urlsplit(path).query, keep_blank_values=True).get("state")
    if not values:
        return False
    return secrets.compare_digest(values[0].encode("utf-8"), expected_state.encode("utf-8"))


def parse_callback(path: str, expected_state: str) -> str:
    """콜백 요청 경로에서 인가 코드를 꺼낸다.

    Args:
        path: 브라우저가 보낸 경로와 쿼리 (예: "/?state=...&code=...").
        expected_state: 동의 요청 때 만든 state 값.

    Returns:
        인가 코드.

    Raises:
        AuthError: state 가 다르거나, 오류 응답이거나, 코드가 없을 때.
    """
    query = parse_qs(urlsplit(path).query, keep_blank_values=True)

    def first(key: str) -> str:
        values = query.get(key)
        return values[0] if values else ""

    state = first("state")
    if not secrets.compare_digest(state.encode("utf-8"), expected_state.encode("utf-8")):
        raise AuthError("state 불일치 — 다시 시도하세요")
    error = first("error")
    if error:
        code = error if _SAFE_CODE.fullmatch(error) else "unknown"
        raise AuthError(f"동의 거부 또는 오류: {code}")
    code = first("code")
    if not code:
        raise AuthError("동의 코드 없음")
    return code


def run_google(paths: Paths, timeout_s: float = CALLBACK_TIMEOUT_S) -> int:
    """Google 첫 동의를 진행하고 토큰을 저장한다.

    Args:
        paths: 저장소 밖 경로 묶음.
        timeout_s: 콜백을 기다릴 최대 시간(초).

    Returns:
        종료 코드(성공 0, 실패 1).
    """
    client = auth.load_client(paths.secrets / "google_client.json")
    verifier, challenge = auth.make_pkce()
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        """루프백 콜백 한 번을 받는 핸들러."""

        def do_GET(self) -> None:
            if "?" not in self.path:
                self._reply(404, "<h2>404</h2>")
                return
            if not _state_matches(self.path, state):
                self._reply(400, _FAIL_HTML)
                return
            try:
                result["code"] = parse_callback(self.path, state)
                self._reply(200, _DONE_HTML)
            except AuthError as exc:
                result["error"] = str(exc)
                self._reply(400, _FAIL_HTML)

        def _reply(self, status: int, html: str) -> None:
            data = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            return  # 주소에 동의 코드가 들어 있어 접속 기록을 남기지 않는다

    server = HTTPServer(("127.0.0.1", 0), Handler)
    try:
        redirect_uri = f"http://127.0.0.1:{server.server_port}"
        url = auth.build_auth_url(client, redirect_uri, state, challenge)
        print("브라우저로 Google 동의 화면을 엽니다. 열리지 않으면 아래 주소를 여세요:")
        print(url)
        webbrowser.open(url)
        deadline = time.monotonic() + timeout_s
        server.timeout = 1.0
        while not result and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()

    if "error" in result:
        print(f"실패: {result['error']}", file=sys.stderr)
        return 1
    if "code" not in result:
        print("실패: 제한 시간 안에 동의가 끝나지 않았습니다", file=sys.stderr)
        return 1

    ts = auth.exchange_code(client, result["code"], redirect_uri, verifier, now=datetime.now(UTC))
    store = auth.TokenStore(paths.secrets / "google_token.json")
    store.save(ts)
    scopes = ", ".join(s.rsplit("/", 1)[-1] for s in ts.scope.split()) or "확인 안 됨"
    print(f"저장됨: {store.path} (권한 600)")
    print(f"허용된 권한: {scopes}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점.

    Args:
        argv: 인자 목록(없으면 sys.argv).

    Returns:
        종료 코드.
    """
    parser = argparse.ArgumentParser(description="OAuth 첫 동의 후 토큰 저장")
    parser.add_argument("provider", choices=["google"])
    parser.parse_args(argv)
    try:
        return run_google(Paths.default())
    except ApiError as exc:
        print(f"실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
