"""db 모듈 단위 테스트 — 스키마 · 실행 기록 · 지표 업서트 · 조회 · 삭제."""

import sqlite3
import stat
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from collector import db
from collector.types import Metric, SiteResult, SiteStatus

T0 = datetime(2026, 12, 10, 10, 30, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """임시 DB 연결을 열고 테스트가 끝나면 닫는다."""
    connection = db.connect(tmp_path / "data" / "metrics.sqlite3")
    yield connection
    connection.close()


def _metric(
    obs: date = date(2026, 12, 10),
    key: str = "channel.youtube.views",
    site: str = "youtube",
    dims: dict[str, str] | None = None,
    value_num: float | None = 10.0,
    value_text: str | None = None,
) -> Metric:
    """테스트용 지표 한 줄을 만든다. 기본값은 숫자 값 하나."""
    return Metric(
        obs_date=obs,
        ref_date=obs.isoformat(),
        site=site,
        key=key,
        dims=dims or {},
        value_num=value_num,
        value_text=value_text,
    )


def test_connect_creates_private_parent_and_schema(tmp_path: Path) -> None:
    path = tmp_path / "home" / "metrics.sqlite3"
    connection = db.connect(path)
    try:
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        assert {"runs", "site_runs", "metrics"} <= names
    finally:
        connection.close()


def test_connect_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "metrics.sqlite3"
    db.connect(path).close()
    db.connect(path).close()


def test_start_and_finish_run(conn: sqlite3.Connection) -> None:
    run_id = db.start_run(conn, T0, "manual")
    assert isinstance(run_id, int)
    row = conn.execute("SELECT started_at, finished_at, trigger, status FROM runs").fetchone()
    assert row == (T0.isoformat(), None, "manual", "running")

    finished = T0 + timedelta(minutes=5)
    db.finish_run(conn, run_id, finished, "ok")
    row = conn.execute("SELECT started_at, finished_at, trigger, status FROM runs").fetchone()
    assert row == (T0.isoformat(), finished.isoformat(), "manual", "ok")


def test_finish_run_unknown_id_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        db.finish_run(conn, 999, T0, "ok")


def test_record_site_round_trips_through_latest(conn: sqlite3.Connection) -> None:
    run_id = db.start_run(conn, T0, "cron")
    result = SiteResult(
        site="youtube",
        status=SiteStatus.PARTIAL,
        started_at=T0,
        finished_at=T0 + timedelta(minutes=2),
        pages_ok=1,
        pages_total=2,
        message="overview 실패",
    )
    db.record_site(conn, run_id, result)
    assert db.latest_site_runs(conn) == [result]


def test_latest_site_runs_keeps_newest_per_site_sorted_by_site(
    conn: sqlite3.Connection,
) -> None:
    run_id = db.start_run(conn, T0, "cron")
    old = SiteResult("youtube", SiteStatus.ERROR, T0, T0, 0, 1, "실패")
    new = SiteResult("youtube", SiteStatus.OK, T0 + timedelta(days=1), T0, 2, 2, "")
    other = SiteResult("app", SiteStatus.TIMEOUT, T0, T0, 0, 1, "")
    db.record_site(conn, run_id, old)
    db.record_site(conn, run_id, other)
    db.record_site(conn, db.start_run(conn, T0, "cron"), new)

    latest = db.latest_site_runs(conn)
    assert [(r.site, r.status) for r in latest] == [
        ("app", SiteStatus.TIMEOUT),
        ("youtube", SiteStatus.OK),
    ]


def test_put_metrics_stores_dims_as_canonical_json(conn: sqlite3.Connection) -> None:
    metric = _metric(dims={"b": "2", "a": "1"})
    assert db.put_metrics(conn, [metric], extractor_version=1) == 1
    assert conn.execute("SELECT dims FROM metrics").fetchone() == ('{"a":"1","b":"2"}',)


def test_put_metrics_empty_dims_stored_as_braces(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric()], extractor_version=1)
    assert conn.execute("SELECT dims FROM metrics").fetchone() == ("{}",)


def test_put_metrics_keeps_non_ascii_dims_unescaped(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric(dims={"차트": "조회"})], extractor_version=1)
    assert conn.execute("SELECT dims FROM metrics").fetchone() == ('{"차트":"조회"}',)


def test_put_metrics_upserts_on_same_primary_key(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric(value_num=10.0)], extractor_version=1, run_id=None)
    db.put_metrics(conn, [_metric(value_num=12.5)], extractor_version=2, run_id=7)
    rows = conn.execute("SELECT value_num, extractor_version, run_id FROM metrics").fetchall()
    assert rows == [(12.5, 2, 7)]


def test_put_metrics_accepts_text_value(conn: sqlite3.Connection) -> None:
    metric = _metric(value_num=None, value_text="Y")
    db.put_metrics(conn, [metric], extractor_version=1)
    got = db.query_metrics(conn, ["channel.youtube.views"])
    assert got == [metric]


@pytest.mark.parametrize(
    "bad",
    [
        _metric(value_num=None, value_text=None),
        _metric(value_num=1.0, value_text="x"),
    ],
)
def test_put_metrics_rejects_both_or_neither_value(conn: sqlite3.Connection, bad: Metric) -> None:
    with pytest.raises(ValueError):
        db.put_metrics(conn, [_metric(), bad], extractor_version=1)
    assert conn.execute("SELECT COUNT(*) FROM metrics").fetchone() == (0,)


def test_query_metrics_filters_key_and_date_range_in_order(conn: sqlite3.Connection) -> None:
    days = [date(2026, 12, d) for d in (8, 9, 10)]
    rows = [_metric(obs=d, value_num=float(d.day)) for d in days]
    rows.append(_metric(obs=days[1], key="channel.youtube.subs"))
    rows.append(_metric(obs=days[0], key="zzz.other.x"))
    db.put_metrics(conn, rows, extractor_version=1)

    got = db.query_metrics(
        conn,
        ["channel.youtube.views", "channel.youtube.subs"],
        date(2026, 12, 9),
        date(2026, 12, 10),
    )
    assert [(m.key, m.obs_date) for m in got] == [
        ("channel.youtube.subs", date(2026, 12, 9)),
        ("channel.youtube.views", date(2026, 12, 9)),
        ("channel.youtube.views", date(2026, 12, 10)),
    ]


def test_query_metrics_returns_metric_objects_with_dims(conn: sqlite3.Connection) -> None:
    metric = _metric(dims={"video": "abc"}, value_num=3.0)
    db.put_metrics(conn, [metric], extractor_version=1)
    assert db.query_metrics(conn, ["channel.youtube.views"]) == [metric]


def test_query_metrics_empty_keys_returns_empty(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric()], extractor_version=1)
    assert db.query_metrics(conn, []) == []


def test_delete_metrics_removes_only_site_in_range(conn: sqlite3.Connection) -> None:
    rows = [
        _metric(obs=date(2026, 12, 8)),
        _metric(obs=date(2026, 12, 9)),
        _metric(obs=date(2026, 12, 10)),
        _metric(obs=date(2026, 12, 9), site="instagram", key="channel.instagram.reach"),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    deleted = db.delete_metrics(conn, "youtube", date(2026, 12, 9), date(2026, 12, 10))
    assert deleted == 2
    left = conn.execute("SELECT site, obs_date FROM metrics ORDER BY site, obs_date").fetchall()
    assert left == [("instagram", "2026-12-09"), ("youtube", "2026-12-08")]


def test_delete_metrics_rejects_reversed_range(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        db.delete_metrics(conn, "youtube", date(2026, 12, 10), date(2026, 12, 9))


def test_connect_tightens_parent_dir_and_db_file_modes(tmp_path: Path) -> None:
    """기존 폴더(755)와 DB 파일(644)을 열 때 소유자 전용(700 · 600)으로 고친다."""
    home = tmp_path / "home"
    home.mkdir(mode=0o755)
    home.chmod(0o755)
    path = home / "metrics.sqlite3"
    path.touch()
    path.chmod(0o644)
    wal = home / "metrics.sqlite3-wal"
    wal.touch()
    wal.chmod(0o644)

    db.connect(path).close()

    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(wal.stat().st_mode) == 0o600


def test_replace_metrics_swaps_one_day_and_keeps_other_days(conn: sqlite3.Connection) -> None:
    other = _metric(obs=date(2026, 12, 9), value_num=7.0)
    db.put_metrics(conn, [_metric(value_num=1.0), other], extractor_version=1)
    count = db.replace_metrics(
        conn, "youtube", date(2026, 12, 10), [_metric(value_num=5.0)], 2, run_id=3
    )
    assert count == 1
    rows = conn.execute(
        "SELECT obs_date, value_num, extractor_version, run_id FROM metrics ORDER BY obs_date"
    ).fetchall()
    assert rows == [("2026-12-09", 7.0, 1, None), ("2026-12-10", 5.0, 2, 3)]


def test_replace_metrics_rejects_bad_metric_and_keeps_old_rows(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric(value_num=1.0)], extractor_version=1)
    bad = _metric(key="channel.youtube.bad", value_num=1.0, value_text="x")
    with pytest.raises(ValueError):
        db.replace_metrics(conn, "youtube", date(2026, 12, 10), [_metric(), bad], 2)
    assert conn.execute("SELECT value_num FROM metrics").fetchall() == [(1.0,)]


def test_replace_metrics_rejects_metric_from_other_day(conn: sqlite3.Connection) -> None:
    db.put_metrics(conn, [_metric(value_num=1.0)], extractor_version=1)
    stray = _metric(obs=date(2026, 12, 9), value_num=2.0)
    with pytest.raises(ValueError):
        db.replace_metrics(conn, "youtube", date(2026, 12, 10), [stray], 2)
    assert conn.execute("SELECT value_num FROM metrics").fetchall() == [(1.0,)]


def test_replace_metrics_rolls_back_when_insert_fails_midway(conn: sqlite3.Connection) -> None:
    """삭제 뒤 삽입이 중간에 실패하면 기존 행이 그대로 남아야 한다(한 트랜잭션)."""
    db.put_metrics(conn, [_metric(value_num=1.0)], extractor_version=1)
    conn.execute(
        "CREATE TRIGGER fail_on_boom BEFORE INSERT ON metrics "
        "WHEN NEW.key = 'channel.youtube.boom' BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )
    good = _metric(value_num=5.0)
    boom = _metric(key="channel.youtube.boom", value_num=6.0)
    with pytest.raises(sqlite3.Error):
        db.replace_metrics(conn, "youtube", date(2026, 12, 10), [good, boom], 2)
    assert conn.execute("SELECT value_num, extractor_version FROM metrics").fetchall() == [(1.0, 1)]
