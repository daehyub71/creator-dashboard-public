"""로컬 HTTP 서버(server/app.py) 테스트 — 실제 소켓(포트 0)으로 띄워 urllib 로 부른다."""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from collector import db
from collector.config import Paths
from collector.registry import discover
from collector.types import Metric
from server.app import DashboardServer, make_server
from server.fields import DASHBOARD_PATH, load_config

NOW = datetime(2026, 12, 10, 10, 40)


@pytest.fixture
def running(tmp_path: Path) -> Iterator[tuple[DashboardServer, Paths]]:
    """데이터 뿌리 · 정적 폴더 · DB 를 갖춘 서버를 띄운다."""
    paths = Paths.at(tmp_path / "home")
    paths.home.mkdir(parents=True)
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!DOCTYPE html><title>t</title>", encoding="utf-8")
    (static / "app.js").write_text("console.log(1);", encoding="utf-8")
    sites = discover()
    config = load_config(DASHBOARD_PATH, frozenset(site.id for site in sites))
    conn = db.connect(paths.db)
    db.put_metrics(
        conn,
        [
            Metric(
                obs_date=NOW.date(),
                ref_date="2026-12-08",
                site="youtube",
                key="channel.youtube.views",
                value_num=7,
            )
        ],
        extractor_version=1,
    )
    conn.close()
    server = make_server(paths, config, sites, static_dir=static, port=0, clock=lambda: NOW)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server: DashboardServer, path: str) -> tuple[int, dict[str, str], bytes]:
    """GET 한 번. 오류 상태도 (상태, 헤더, 본문)으로 돌려준다."""
    port = server.server_address[1]
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def _json(server: DashboardServer, path: str) -> tuple[int, Any]:
    """GET 하고 JSON 본문을 읽는다."""
    status, _, body = _get(server, path)
    return status, json.loads(body.decode("utf-8"))


def test_app_binds_only_loopback(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    assert server.server_address[0] == "127.0.0.1"


def test_app_status_endpoint_returns_contract_shape(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, payload = _json(server, "/api/status")
    assert status == 200
    assert payload["generated_at"] == "2026-12-10T10:40:00"
    assert {"id", "status", "metrics_count", "missing_days"} <= set(payload["sites"][0])


def test_app_view_overview_and_site(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, overview = _json(server, "/api/view?tab=overview&days=30")
    assert status == 200
    assert overview["tab"] == "overview"
    assert overview["period"]["to"] == "2026-12-09"
    status, youtube = _json(server, "/api/view?tab=youtube&days=7")
    assert status == 200
    assert youtube["period"]["days"] == 7


def test_app_view_default_days_is_30(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    _, payload = _json(server, "/api/view?tab=overview")
    assert payload["period"]["days"] == 30


@pytest.mark.parametrize(
    "query", ["tab=nosuch&days=30", "tab=overview&days=14", "tab=overview&days=x"]
)
def test_app_view_rejects_bad_tab_or_days(
    running: tuple[DashboardServer, Paths], query: str
) -> None:
    server, _ = running
    status, payload = _json(server, f"/api/view?{query}")
    assert status == 400
    assert "error" in payload


def test_app_metrics_filters_keys_and_dates(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, payload = _json(
        server, "/api/metrics?keys=channel.youtube.views&from=2026-12-01&to=2026-12-31"
    )
    assert status == 200
    assert payload[0]["key"] == "channel.youtube.views"
    assert payload[0]["value_num"] == 7
    status, _ = _json(server, "/api/metrics?keys=channel.youtube.views&from=12-01")
    assert status == 400


def test_app_root_serves_static_index_and_assets(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, headers, body = _get(server, "/")
    assert status == 200
    assert b"<title>t</title>" in body
    assert headers["Content-Type"].startswith("text/html")
    status, _, body = _get(server, "/app.js")
    assert status == 200


def test_app_static_path_escape_is_404(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, _, _ = _get(server, "/..%2F..%2Fetc%2Fpasswd")
    assert status == 404


def test_app_missing_static_folder_is_404(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path / "home")
    paths.home.mkdir(parents=True)
    sites = discover()
    config = load_config(DASHBOARD_PATH, frozenset(site.id for site in sites))
    server = make_server(
        paths, config, sites, static_dir=tmp_path / "none", port=0, clock=lambda: NOW
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, _ = _get(server, "/")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_app_responses_carry_security_headers(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    _, headers, _ = _get(server, "/api/status")
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_app_post_is_rejected(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    port = server.server_address[1]
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/status", data=b"x", method="POST"
    )
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(request, timeout=5)
    assert info.value.code == 405


def _write_raw(paths: Paths, day: str, site: str, name: str, text: str) -> None:
    """원본 파일 하나를 쓴다."""
    folder = paths.raw / day / site
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")


def test_app_raw_serves_allowed_file_as_text(running: tuple[DashboardServer, Paths]) -> None:
    server, paths = running
    _write_raw(paths, "2026-12-10", "youtube", "analytics.json", '{"a": 1}')
    status, headers, body = _get(server, "/raw/2026-12-10/youtube/analytics.json")
    assert status == 200
    assert headers["Content-Type"].startswith("text/plain")
    assert json.loads(body) == {"a": 1}
    assert headers["Cache-Control"] == "no-store"


def test_app_raw_png_has_image_type(running: tuple[DashboardServer, Paths]) -> None:
    server, paths = running
    _write_raw(paths, "2026-12-10", "youtube", "shot.png", "not really a png")
    status, headers, _ = _get(server, "/raw/2026-12-10/youtube/shot.png")
    assert status == 200
    assert headers["Content-Type"] == "image/png"


@pytest.mark.parametrize(
    "path",
    [
        "/raw/../../etc/passwd",
        "/raw/2026-12-10/youtube/../../../secret.txt",
        "/raw/2026-12-10/%2e%2e/secret.txt",
        "/raw/2026-12-10/youtube/%2e%2e",
        "/raw/2026-12-10/youtube/..%2fsecret.txt",
        "/raw/2026-12-10/nosuchsite/analytics.json",
        "/raw/2026-12-10/youtube/analytics.exe",
        "/raw/2026-12-10/youtube/.hidden.txt",
        "/raw/2026-13-40/youtube/analytics.json",
        "/raw/2026-12-10/youtube/missing.json",
        "/raw/2026-12-10/youtube/analytics.json/extra",
    ],
)
def test_app_raw_rejects_traversal_and_unknown(
    running: tuple[DashboardServer, Paths], path: str
) -> None:
    server, paths = running
    _write_raw(paths, "2026-12-10", "youtube", "analytics.json", "{}")
    (paths.home / "secret.txt").write_text("secret", encoding="utf-8")
    (paths.raw / "2026-12-10" / "secret.txt").write_text("secret", encoding="utf-8")
    status, _, body = _get(server, path)
    assert status == 404
    assert b"secret" not in body


def test_app_raw_other_site_folder_is_not_served_under_wrong_site(
    running: tuple[DashboardServer, Paths],
) -> None:
    server, paths = running
    _write_raw(paths, "2026-12-10", "bookk", "page.txt", "bookk text")
    status, _, _ = _get(server, "/raw/2026-12-10/youtube/page.txt")
    assert status == 404


def test_app_no_db_file_serves_empty_status(tmp_path: Path) -> None:
    """DB 가 아직 없어도 서버는 빈 상태로 응답한다(파일을 만들지 않는다)."""
    paths = Paths.at(tmp_path / "home")
    paths.home.mkdir(parents=True)
    sites = discover()
    config = load_config(DASHBOARD_PATH, frozenset(site.id for site in sites))
    server = make_server(paths, config, sites, static_dir=tmp_path, port=0, clock=lambda: NOW)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _json(server, "/api/status")
        assert status == 200
        assert payload["problem_count"] >= 0
        assert not paths.db.exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_app_serve_logs_no_query_string(
    running: tuple[DashboardServer, Paths], capsys: pytest.CaptureFixture[str]
) -> None:
    server, _ = running
    _get(server, "/api/view?tab=overview&days=30")
    err = capsys.readouterr().err
    assert "/api/view" in err
    assert "tab=overview" not in err


def test_app_connection_helper_is_read_only(running: tuple[DashboardServer, Paths]) -> None:
    _, paths = running
    conn = sqlite3.connect(f"{paths.db.as_uri()}?mode=ro", uri=True)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM metrics")
    finally:
        conn.close()


def _get_with_host(server: DashboardServer, host: str, path: str) -> tuple[int, bytes]:
    """Host 헤더를 직접 정해 GET 한다(DNS 리바인딩 검사용). 상태와 본문만 돌려준다."""
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path, headers={"Host": host})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


@pytest.mark.parametrize(
    "host_template", ["127.0.0.1:{port}", "localhost:{port}", "127.0.0.1", "localhost"]
)
def test_app_allows_loopback_host_headers(
    running: tuple[DashboardServer, Paths], host_template: str
) -> None:
    server, _ = running
    host = host_template.format(port=server.server_address[1])
    status, _ = _get_with_host(server, host, "/api/status")
    assert status == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:8765", "127.0.0.1:1", "example.com"]
)
def test_app_rejects_foreign_host_header_with_403(
    running: tuple[DashboardServer, Paths], host: str
) -> None:
    server, _ = running
    status, body = _get_with_host(server, host, "/api/status")
    assert status == 403
    assert len(body) < 100
    assert b"generated_at" not in body


def _headers(
    server: DashboardServer, origin: str | None = "same", dashboard: str | None = "1"
) -> dict[str, str]:
    """POST 헤더. origin 이 "same" 이면 이 서버의 정확한 출처를 단다."""
    port = server.server_address[1]
    headers: dict[str, str] = {}
    if origin == "same":
        headers["Origin"] = f"http://127.0.0.1:{port}"
    elif origin is not None:
        headers["Origin"] = origin
    if dashboard is not None:
        headers["X-Dashboard"] = dashboard
    return headers


def _send(
    server: DashboardServer, method: str, path: str, headers: dict[str, str], body: bytes = b""
) -> tuple[int, bytes]:
    """임의 메서드 한 번. 오류 상태도 (상태, 본문)으로 돌려준다."""
    port = server.server_address[1]
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body or None, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """subprocess.Popen 을 가짜로 바꿔 실행 명령만 모은다. 실제 수집은 돌지 않는다."""
    calls: list[list[str]] = []

    class FakePopen:
        """인자만 기록하는 대역."""

        def __init__(self, args: list[str], **kwargs: Any) -> None:
            calls.append(list(args))

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    return calls


def test_app_status_has_collect_block(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, payload = _json(server, "/api/status")
    assert status == 200
    assert payload["collect"]["running"] is False
    assert payload["collect"]["started_at"] is None
    assert payload["collect"]["eligible"] == sorted(site.id for site in server.sites)


def test_app_status_collect_running_reads_live_lock(running: tuple[DashboardServer, Paths]) -> None:
    server, paths = running
    paths.home.mkdir(parents=True, exist_ok=True)
    (paths.home / "run.lock").write_text(
        json.dumps({"pid": os.getpid(), "started_at": "2026-12-10T10:41:00"}), encoding="utf-8"
    )
    _, payload = _json(server, "/api/status")
    assert payload["collect"]["running"] is True
    assert payload["collect"]["started_at"] == "2026-12-10T10:41:00"


def test_app_collect_starts_eligible_sites(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, paths = running
    status, body = _send(server, "POST", "/api/collect", _headers(server))
    payload = json.loads(body)
    assert status == 202
    assert payload["ok"] is True
    assert payload["sites"] == sorted(site.id for site in server.sites)
    assert len(spawned) == 1
    args = spawned[0]
    assert args[:4] == [sys.executable, "-m", "collector", "run"]
    assert args[-2:] == ["--trigger", "manual"]
    assert args.count("--site") == len(payload["sites"])
    log = paths.logs / "manual-2026-12-10.log"
    assert log.exists()
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "origin, dashboard",
    [
        (None, "1"),
        ("http://evil.example", "1"),
        ("http://127.0.0.1:1", "1"),
        ("https://127.0.0.1:8765", "1"),
        ("same", None),
        ("same", "0"),
    ],
)
def test_app_collect_rejects_foreign_origin_or_missing_header(
    running: tuple[DashboardServer, Paths],
    spawned: list[list[str]],
    origin: str | None,
    dashboard: str | None,
) -> None:
    server, _ = running
    headers = _headers(server, origin=origin, dashboard=dashboard)
    status, _ = _send(server, "POST", "/api/collect", headers)
    assert status == 403
    assert spawned == []


def test_app_collect_rejects_foreign_host(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, _ = running
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", "/api/collect", headers={"Host": "evil.example", **_headers(server)})
        response = conn.getresponse()
        assert response.status == 403
    finally:
        conn.close()
    assert spawned == []


def test_app_collect_busy_when_lock_is_live(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, paths = running
    paths.home.mkdir(parents=True, exist_ok=True)
    (paths.home / "run.lock").write_text(
        json.dumps({"pid": os.getpid(), "started_at": "2026-12-10T10:41:00"}), encoding="utf-8"
    )
    status, body = _send(server, "POST", "/api/collect", _headers(server))
    assert status == 409
    assert json.loads(body) == {"error": "이미 수집 중"}
    assert spawned == []


def test_app_collect_all_done_today_is_409(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, paths = running
    conn = db.connect(paths.db)
    for site in server.sites:
        conn.execute(
            "INSERT INTO site_runs (run_id, site, status, started_at, finished_at, pages_ok, "
            "pages_total, message) VALUES (1, ?, 'ok', '2026-12-10T09:00:00', "
            "'2026-12-10T09:01:00', 1, 1, '')",
            (site.id,),
        )
    conn.commit()
    conn.close()
    status, body = _send(server, "POST", "/api/collect", _headers(server))
    assert status == 409
    assert json.loads(body) == {"error": "오늘 모두 수집됨"}
    assert spawned == []


def test_app_collect_oversized_body_is_413(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, _ = running
    status, _ = _send(server, "POST", "/api/collect", _headers(server), body=b"x" * 2048)
    assert status == 413
    assert spawned == []


def test_app_other_post_and_put_delete_stay_405(
    running: tuple[DashboardServer, Paths], spawned: list[list[str]]
) -> None:
    server, _ = running
    assert _send(server, "POST", "/api/status", _headers(server))[0] == 405
    assert _send(server, "PUT", "/api/collect", _headers(server))[0] == 405
    assert _send(server, "DELETE", "/api/collect", _headers(server))[0] == 405
    assert spawned == []


def test_app_fields_wraps_config_with_db_keys(running: tuple[DashboardServer, Paths]) -> None:
    server, _ = running
    status, payload = _json(server, "/api/fields")
    assert status == 200
    assert "overview" in payload["config"] and "sites" in payload["config"]
    assert payload["path"] == "config/dashboard.json"
    assert payload["keys"] == [
        {
            "site": "youtube",
            "key": "channel.youtube.views",
            "rows": 1,
            "first": "2026-12-08",
            "last": "2026-12-08",
        }
    ]
