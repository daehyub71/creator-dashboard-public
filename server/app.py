"""로컬 대시보드 HTTP 서버 — `127.0.0.1` 에만 묶는다 (PLAN P1).

표준 라이브러리 `http.server` 만 쓴다. GET 만 받고(그 밖의 메서드는 405), 응답은 모두
`Cache-Control: no-store` · `X-Content-Type-Options: nosniff` 를 단다.
원본 파일은 `/raw/<날짜>/<사이트>/<파일>` 으로 그날 폴더만 내준다. 경로 검사는 여러 겹이다:
날짜 형식 · 등록된 사이트 id · 파일 이름(구분자 · `..` · 숨김 파일 금지) · 확장자 허용 목록 ·
resolve 후 폴더 안인지 확인.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from collector import db, runner
from collector.config import REPO_ROOT, Paths
from collector.types import Metric, SiteSpec
from server import compute
from server.fields import DashboardConfig

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATIC_DIR = Path(__file__).resolve().parent / "static"
RAW_CONTENT_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "json": "text/plain; charset=utf-8",
    "csv": "text/plain; charset=utf-8",
    "html": "text/plain; charset=utf-8",
    "png": "image/png",
    "jpg": "image/jpeg",
}
MAX_METRIC_KEYS = 50
NO_STORE = "no-store"
LOOPBACK_NAMES = ("127.0.0.1", "localhost")
DASHBOARD_HEADER = "X-Dashboard"
DASHBOARD_HEADER_VALUE = "1"
MAX_BODY = 1024
COLLECT_PATH = "/api/collect"


def _spawn_collect(paths: Paths, site_ids: Sequence[str], started: datetime) -> None:
    """수집을 백그라운드로 띄운다. 출력은 날짜별 수동 로그에 덧붙이고(600), 서버는 기다리지 않는다.

    Args:
        paths: 데이터 뿌리(로그 폴더 위치).
        site_ids: 수집할 사이트 id 목록.
        started: 요청 시각(로그 파일 이름의 날짜).
    """
    paths.logs.mkdir(parents=True, exist_ok=True)
    log = paths.logs / f"manual-{started.date().isoformat()}.log"
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    args = [sys.executable, "-m", "collector", "run"]
    for site_id in site_ids:
        args += ["--site", site_id]
    args += ["--trigger", "manual"]
    try:
        subprocess.Popen(
            args,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=fd,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        os.close(fd)


def _is_day(text: str) -> bool:
    """YYYY-MM-DD 이고 실제 날짜인지."""
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return len(text) == 10


def _safe_name(name: str) -> bool:
    """파일 이름에 경로 구분자 · 특수 이름 · 숨김 이름이 없는지."""
    if not name or name in (".", "..") or name.startswith("."):
        return False
    return not any(ch in name for ch in ("/", "\\", "\x00"))


def _open_db(paths: Paths) -> sqlite3.Connection:
    """읽기 전용 연결. DB 파일이 없으면 빈 메모리 DB(스키마만)를 쓴다 — 파일은 만들지 않는다."""
    if not paths.db.exists():
        memory = sqlite3.connect(":memory:")
        memory.executescript(db.SCHEMA)
        return memory
    return sqlite3.connect(f"{paths.db.as_uri()}?mode=ro", uri=True)


class DashboardServer(ThreadingHTTPServer):
    """설정 · 사이트 · 데이터 뿌리를 들고 있는 서버. 요청마다 DB 를 따로 연다."""

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        paths: Paths,
        config: DashboardConfig,
        sites: Sequence[SiteSpec],
        static_dir: Path,
        clock: Callable[[], datetime],
    ) -> None:
        """주소 · 핸들러 외에 화면 계산에 필요한 값을 받는다."""
        super().__init__(address, handler)
        self.paths = paths
        self.config = config
        self.sites = list(sites)
        self.site_ids = {site.id for site in sites}
        self.static_dir = static_dir
        self.clock = clock


def make_server(
    paths: Paths,
    config: DashboardConfig,
    sites: Sequence[SiteSpec],
    *,
    static_dir: Path = STATIC_DIR,
    port: int = DEFAULT_PORT,
    clock: Callable[[], datetime] = datetime.now,
) -> DashboardServer:
    """127.0.0.1 에 묶인 서버를 만든다(아직 서비스 시작 전). 포트 0 이면 임시 포트.

    Args:
        paths: 데이터 뿌리.
        config: 검증된 필드 설정.
        sites: 등록된 사이트.
        static_dir: 화면 파일 폴더(없으면 `/` 는 404).
        port: 포트 번호.
        clock: 현재 시각 함수(테스트에서 고정).

    Returns:
        서버 객체. 호출하는 쪽이 `serve_forever` 와 `server_close` 를 맡는다.
    """
    return DashboardServer(
        (HOST, port),
        DashboardHandler,
        paths=paths,
        config=config,
        sites=sites,
        static_dir=static_dir,
        clock=clock,
    )


class DashboardHandler(BaseHTTPRequestHandler):
    """GET 라우터. 응답 본문은 JSON · 정적 파일 · 원본 파일 중 하나."""

    server: DashboardServer
    server_version = "creator-dashboard"
    sys_version = ""

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """요청 줄은 경로만 남긴다(쿼리 문자열 제외)."""
        path = self.path.split("?", 1)[0]
        sys.stderr.write(f"{self.address_string()} {self.command} {path} {code}\n")

    def log_message(self, format: str, *args: Any) -> None:
        """오류 메시지도 요청 쿼리 없이 한 줄로."""
        sys.stderr.write(f"{self.address_string()} {format % args}\n")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        """공통 헤더를 달아 본문을 보낸다."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", NO_STORE)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        """JSON 응답."""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send_error_json(self, status: int, message: str) -> None:
        """오류 응답(JSON)."""
        self._send_json(status, {"error": message})

    def _send_not_found(self) -> None:
        """짧은 404 — 어떤 경로가 왜 막혔는지는 말하지 않는다."""
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802 - http.server 규약 이름
        """POST 는 `/api/collect` 만 받는다. 나머지 경로는 405."""
        if urlsplit(self.path).path == COLLECT_PATH:
            self._api_collect()
            return
        self._send_error_json(405, "GET 만 지원")

    def _method_not_allowed(self) -> None:
        """PUT · DELETE · PATCH 는 받지 않는다."""
        self._send_error_json(405, "GET 만 지원")

    do_PUT = _method_not_allowed  # noqa: N815
    do_DELETE = _method_not_allowed  # noqa: N815
    do_PATCH = _method_not_allowed  # noqa: N815

    def _host_allowed(self) -> bool:
        """Host 헤더가 이 서버의 루프백 주소(포트 있음 · 없음 모두)인지. DNS 리바인딩을 막는다."""
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        allowed = {name for name in LOOPBACK_NAMES} | {f"{name}:{port}" for name in LOOPBACK_NAMES}
        return host in allowed

    def do_GET(self) -> None:  # noqa: N802 - http.server 규약 이름
        """경로에 따라 API · 원본 · 정적 파일을 보낸다. 루프백이 아닌 Host 는 403."""
        if not self._host_allowed():
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = parse_qs(parts.query, keep_blank_values=True)
        if path == "/api/status":
            self._api_status()
        elif path == "/api/view":
            self._api_view(query)
        elif path == "/api/fields":
            self._api_fields()
        elif path == "/api/metrics":
            self._api_metrics(query)
        elif path.startswith("/api/"):
            self._send_error_json(404, "알 수 없는 API")
        elif path.startswith("/raw/"):
            self._serve_raw(path[len("/raw/") :])
        else:
            self._serve_static(path)

    def _open(self) -> sqlite3.Connection:
        """요청 하나당 읽기 연결."""
        return _open_db(self.server.paths)

    def _today(self) -> datetime:
        """서버 시계의 현재 시각."""
        return self.server.clock()

    def _api_status(self) -> None:
        """`/api/status` — 수집 상태 + 「지금 수집」 상태(collect)."""
        now = self._today()
        conn = self._open()
        try:
            payload = compute.status(conn, self.server.sites, now.date(), now)
            eligible = compute.eligible_sites(conn, self.server.sites, now.date())
        finally:
            conn.close()
        live = runner.read_live_lock(self.server.paths)
        payload["collect"] = {
            "running": live is not None,
            "started_at": live.get("started_at") if live else None,
            "eligible": eligible,
        }
        self._send_json(200, payload)

    def _api_fields(self) -> None:
        """`/api/fields` — 설정 원문 · 경로 · DB 의 (사이트, 키) 목록(값 없음)."""
        conn = self._open()
        try:
            payload = compute.fields_view(conn, self.server.config)
        finally:
            conn.close()
        self._send_json(200, payload)

    def _origin_allowed(self) -> bool:
        """Origin 이 이 서버의 루프백 출처(포트 포함)와 정확히 같은지. 없으면 거짓."""
        origin = self.headers.get("Origin")
        if not origin:
            return False
        port = self.server.server_address[1]
        return origin in {f"http://{name}:{port}" for name in LOOPBACK_NAMES}

    def _read_small_body(self) -> bool:
        """본문이 있으면 읽고 버린다(최대 1KB). 형식이 틀리면 400, 너무 크면 413 을 보내고 거짓."""
        raw = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw)
        except ValueError:
            self._send_error_json(400, "Content-Length 형식 오류")
            return False
        if length < 0:
            self._send_error_json(400, "Content-Length 형식 오류")
            return False
        if length > MAX_BODY:
            self._send_error_json(413, "본문이 너무 큼")
            return False
        if length:
            self.rfile.read(length)
        return True

    def _api_collect(self) -> None:
        """`POST /api/collect` — 오늘 ok 가 없는 사이트만 백그라운드로 수집한다.

        Host 검사 → Origin 정확 일치 → `X-Dashboard: 1` 순서로 막는다(다른 사이트의 폼 POST 차단).
        """
        if not self._host_allowed():
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        header_ok = self.headers.get(DASHBOARD_HEADER) == DASHBOARD_HEADER_VALUE
        if not self._origin_allowed() or not header_ok:
            self._send_error_json(403, "요청 출처가 다름")
            return
        if not self._read_small_body():
            return
        now = self._today()
        conn = self._open()
        try:
            eligible = compute.eligible_sites(conn, self.server.sites, now.date())
        finally:
            conn.close()
        if runner.read_live_lock(self.server.paths) is not None:
            self._send_error_json(409, "이미 수집 중")
            return
        if not eligible:
            self._send_error_json(409, "오늘 모두 수집됨")
            return
        _spawn_collect(self.server.paths, eligible, now)
        self._send_json(
            202,
            {"ok": True, "sites": eligible, "started_at": now.isoformat(timespec="seconds")},
        )

    def _api_view(self, query: Mapping[str, list[str]]) -> None:
        """`/api/view?tab=&days=`."""
        tab = query.get("tab", ["overview"])[0]
        days_text = query.get("days", ["30"])[0]
        try:
            days = int(days_text)
        except ValueError:
            self._send_error_json(400, "days 는 7, 30, 90 중 하나")
            return
        if days not in compute.VALID_DAYS:
            self._send_error_json(400, "days 는 7, 30, 90 중 하나")
            return
        if tab != "overview" and tab not in self.server.site_ids:
            self._send_error_json(400, "알 수 없는 탭")
            return
        now = self._today()
        conn = self._open()
        try:
            payload = compute.view(
                conn,
                self.server.paths,
                self.server.config,
                self.server.sites,
                now.date(),
                tab,
                days,
            )
        finally:
            conn.close()
        self._send_json(200, payload)

    def _api_metrics(self, query: Mapping[str, list[str]]) -> None:
        """`/api/metrics?keys=a,b&from=YYYY-MM-DD&to=YYYY-MM-DD`."""
        raw_keys = query.get("keys", [""])[0]
        keys = [key for key in raw_keys.split(",") if key]
        if len(keys) > MAX_METRIC_KEYS:
            self._send_error_json(400, f"keys 는 최대 {MAX_METRIC_KEYS}개")
            return
        try:
            date_from = _parse_optional_day(query.get("from", [""])[0])
            date_to = _parse_optional_day(query.get("to", [""])[0])
        except ValueError:
            self._send_error_json(400, "from · to 는 YYYY-MM-DD")
            return
        conn = self._open()
        try:
            metrics = db.query_metrics(conn, keys, date_from, date_to)
        finally:
            conn.close()
        self._send_json(200, [_metric_json(metric) for metric in metrics])

    def _serve_raw(self, rest: str) -> None:
        """`/raw/<날짜>/<사이트>/<파일>` — 하나라도 어긋나면 404."""
        pieces = rest.split("/")
        if len(pieces) != 3:
            self._send_not_found()
            return
        day, site, name = pieces
        if not _is_day(day) or site not in self.server.site_ids or not _safe_name(name):
            self._send_not_found()
            return
        if "." not in name:
            self._send_not_found()
            return
        ext = name.rsplit(".", 1)[1].lower()
        content_type = RAW_CONTENT_TYPES.get(ext)
        if content_type is None:
            self._send_not_found()
            return
        folder = self.server.paths.raw / day / site
        try:
            target = (folder / name).resolve(strict=True)
            inside = target.parent == folder.resolve()
        except OSError:
            self._send_not_found()
            return
        if not inside or not target.is_file():
            self._send_not_found()
            return
        self._send(200, target.read_bytes(), content_type)

    def _serve_static(self, path: str) -> None:
        """화면 폴더 안의 파일. 폴더 밖으로 나가면 404."""
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        base = self.server.static_dir.resolve()
        try:
            target = (base / relative).resolve(strict=True)
        except OSError:
            self._send_not_found()
            return
        if not target.is_relative_to(base) or not target.is_file():
            self._send_not_found()
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
        ):
            content_type += "; charset=utf-8"
        self._send(200, target.read_bytes(), content_type)


def _parse_optional_day(text: str) -> date | None:
    """빈 문자열은 None, 아니면 YYYY-MM-DD.

    Raises:
        ValueError: 날짜 형식이 아닐 때.
    """
    if not text:
        return None
    if not _is_day(text):
        raise ValueError(text)
    return date.fromisoformat(text)


def _metric_json(metric: Metric) -> dict[str, Any]:
    """지표 한 줄의 JSON 모양."""
    return {
        "obs_date": metric.obs_date.isoformat(),
        "ref_date": metric.ref_date,
        "site": metric.site,
        "key": metric.key,
        "dims": metric.dims,
        "value_num": metric.value_num,
        "value_text": metric.value_text,
    }
