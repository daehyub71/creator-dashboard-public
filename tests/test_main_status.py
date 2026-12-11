"""CLI status 확장 · run --no-notify 테스트 — 빠진 날 · 마지막 OK 날짜 · 알림 끄기.

날짜 창은 `cli._today` 를 바꿔 고정한다. DB 는 tmp_path 아래에만 만든다.
"""

import sqlite3
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from collector import __main__ as cli
from collector import db, runner
from collector.types import SiteResult, SiteStatus

KST = timezone(timedelta(hours=9))
TODAY = date(2026, 12, 10)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """CREATOR_DASHBOARD_HOME 을 tmp_path 아래로 돌리고, 오늘을 고정한다."""
    root = tmp_path / "home"
    monkeypatch.setenv("CREATOR_DASHBOARD_HOME", str(root))
    monkeypatch.setattr(cli, "_today", lambda: TODAY)
    return root


def _at(day: date) -> datetime:
    """그 날 10:30 KST 시각."""
    return datetime(day.year, day.month, day.day, 10, 30, tzinfo=KST)


def _add_run(
    conn: sqlite3.Connection, day: date, statuses: Sequence[tuple[str, SiteStatus]]
) -> None:
    """하루 실행 한 번과 사이트별 결과를 기록한다."""
    run_id = db.start_run(conn, _at(day), "schedule")
    for site, status in statuses:
        result = SiteResult(
            site=site,
            status=status,
            started_at=_at(day),
            finished_at=_at(day),
            pages_ok=1 if status is SiteStatus.OK else 0,
            pages_total=1,
            message="",
        )
        db.record_site(conn, run_id, result)
    db.finish_run(conn, run_id, _at(day), "ok")


def test_status_missing_days_pure_function_uses_window_ending_yesterday() -> None:
    """빠진 날은 오늘 전날부터 거슬러 창 크기만큼만 본다. 창 밖의 실행은 무시한다."""
    runs = {date(2026, 11, 20), date(2026, 12, 7), date(2026, 12, 10)}

    missing = cli.missing_days(runs, TODAY, window=3)

    assert missing == [date(2026, 12, 8), date(2026, 12, 9)]


def test_status_missing_days_empty_when_every_day_ran() -> None:
    """창 안의 모든 날에 실행이 있으면 빈 목록이다."""
    runs = {TODAY - timedelta(days=i) for i in range(1, 15)}

    assert cli.missing_days(runs, TODAY, window=14) == []


def test_status_prints_last_ok_date_and_missing_days(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """사이트마다 마지막 OK 날짜를 붙이고, 빠진 날 줄을 마지막에 보여 준다."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        for offset in range(14, 2, -1):  # 11-26 .. 12-07 은 실행됨
            day = TODAY - timedelta(days=offset)
            _add_run(conn, day, [("alpha", SiteStatus.OK), ("beta", SiteStatus.LOGIN_REQUIRED)])
        _add_run(conn, TODAY, [("alpha", SiteStatus.PARTIAL)])
    finally:
        conn.close()

    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()

    alpha = next(line for line in lines if line.startswith("alpha\t"))
    beta = next(line for line in lines if line.startswith("beta\t"))
    assert alpha.split("\t")[:2] == ["alpha", "partial"]
    assert alpha.endswith("마지막 OK 2026-12-07")
    assert beta.endswith("마지막 OK -")
    assert lines[-1] == "빠진 날: 12-08, 12-09"


def test_status_without_missing_days_prints_none(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """빠진 날이 없으면 '빠진 날: 없음' 을 출력한다. OK 기록이 없는 사이트는 '-'."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        for offset in range(1, 15):
            _add_run(conn, TODAY - timedelta(days=offset), [("alpha", SiteStatus.ERROR)])
    finally:
        conn.close()

    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()

    assert lines[0].startswith("alpha\terror\t")
    assert lines[0].endswith("마지막 OK -")
    assert lines[-1] == "빠진 날: 없음"


def test_cli_run_no_notify_flag_passes_notify_false(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run --no-notify 는 runner.run 에 notify=False 를 넘긴다."""
    seen: dict[str, object] = {}

    def fake_run(day: date, site_ids: object, **kwargs: object) -> list[SiteResult]:
        """받은 인자를 기록한다."""
        seen.update(kwargs)
        return []

    monkeypatch.setattr(runner, "run", fake_run)

    cli.main(["run", "--no-notify"])

    assert seen["notify"] is False


def test_cli_run_notifies_by_default(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--no-notify 가 없으면 notify=True 로 부른다."""
    seen: dict[str, object] = {}

    def fake_run(day: date, site_ids: object, **kwargs: object) -> list[SiteResult]:
        """받은 인자를 기록한다."""
        seen.update(kwargs)
        return []

    monkeypatch.setattr(runner, "run", fake_run)

    cli.main(["run"])

    assert seen["notify"] is True


def test_status_missing_days_with_since_skips_days_before_first_run() -> None:
    """since 를 주면 그 날짜 이전은 빠진 날로 세지 않는다. 없으면 창 전체를 본다."""
    runs = {date(2026, 12, 7)}

    assert cli.missing_days(runs, TODAY, window=8, since=date(2026, 12, 7)) == [
        date(2026, 12, 8),
        date(2026, 12, 9),
    ]
    assert len(cli.missing_days(runs, TODAY, window=8)) == 7


def test_status_line_starts_missing_days_at_first_run(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """첫 실행일(12-05) 이전 날은 빠진 날 줄에 나오지 않는다."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        _add_run(conn, date(2026, 12, 5), [("alpha", SiteStatus.OK)])
        _add_run(conn, date(2026, 12, 7), [("alpha", SiteStatus.OK)])
        _add_run(conn, TODAY, [("alpha", SiteStatus.OK)])
    finally:
        conn.close()

    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()

    assert lines[-1] == "빠진 날: 12-06, 12-08, 12-09"
