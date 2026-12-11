"""화면 계산(server/compute.py) 테스트 — 임시 DB 에 가짜 행을 넣고 계약 모양을 본다."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from collector import db
from collector.config import Paths
from collector.types import Metric, SiteResult, SiteSpec, SiteStatus
from server import compute
from server.fields import DashboardConfig, parse_config

TODAY = date(2026, 12, 10)
SITE_IDS = frozenset({"youtube", "bookk", "jakkawa", "wikidocs", "adpost", "naver_blog"})


def _site(site_id: str, name: str, kind: str = "ego") -> SiteSpec:
    """테스트용 사이트 설정(파일 없이 만든다)."""
    return SiteSpec(
        id=site_id,
        name=name,
        category="channel",
        kind=kind,  # type: ignore[arg-type]
        schedule="daily",
        dir=Path("/nonexistent") / site_id,
    )


SITES = [_site("bookk", "부크크"), _site("jakkawa", "작가와"), _site("youtube", "유튜브", "api")]


def _metric(
    obs: str,
    ref: str,
    key: str,
    value: float,
    site: str = "youtube",
    dims: dict[str, str] | None = None,
) -> Metric:
    """테스트용 지표 한 줄(숫자 값)."""
    return Metric(
        obs_date=date.fromisoformat(obs),
        ref_date=ref,
        site=site,
        key=key,
        dims=dims or {},
        value_num=value,
    )


@pytest.fixture
def conn() -> sqlite3.Connection:
    """메모리 DB 연결(스키마 포함)."""
    connection = sqlite3.connect(":memory:")
    connection.executescript(db.SCHEMA)
    return connection


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    """임시 데이터 뿌리."""
    return Paths.at(tmp_path)


def _config(tabs: dict[str, Any], overview: dict[str, Any] | None = None) -> DashboardConfig:
    """사이트 탭 묶음으로 설정을 만든다."""
    data = {"overview": overview or {}, "sites": tabs}
    return parse_config(data, SITE_IDS)


def _days_of(start: str, count: int) -> list[str]:
    """시작일부터 count 일의 YYYY-MM-DD 목록."""
    from datetime import timedelta

    first = date.fromisoformat(start)
    return [(first + timedelta(days=i)).isoformat() for i in range(count)]


# ---------- 기간 ----------


def test_compute_period_30_days_matches_fixture_dates() -> None:
    period = compute.make_period(TODAY, 30)
    assert period.start == date(2026, 11, 10)
    assert period.end == date(2026, 12, 9)
    assert period.prev_start == date(2026, 10, 11)
    assert period.prev_end == date(2026, 11, 9)


def test_compute_period_7_days_ends_yesterday() -> None:
    period = compute.make_period(TODAY, 7)
    assert period.end == date(2026, 12, 9)
    assert period.start == date(2026, 12, 3)


# ---------- 카드 계산 ----------


def test_compute_sum_daily_card_compares_with_previous_period(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-12-09", d, "channel.youtube.views", 1) for d in _days_of("2026-11-10", 30)
    ]
    rows += [
        _metric("2026-11-08", d, "channel.youtube.views", 2) for d in _days_of("2026-10-11", 30)
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "조회수",
                        "key": "channel.youtube.views",
                        "agg": "sum_daily",
                        "format": "int",
                    }
                ]
            }
        }
    )
    payload = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)
    card = payload["cards"][0]
    assert card["value"] == 30
    assert card["display"] == "30"
    assert card["delta_display"] == "↓ 50.0%"
    assert card["direction"] == "down"
    assert card["note"] == ""


def test_compute_card_missing_key_shows_dash_and_note(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "없음",
                        "key": "channel.youtube.nothing",
                        "agg": "latest",
                        "format": "int",
                    }
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]
    assert card["value"] is None
    assert card["display"] == "—"
    assert card["note"] == "아직 값 없음"


def test_compute_card_incomplete_daily_shows_last_day_and_skips_delta(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-12-07", d, "channel.youtube.views", 5) for d in _days_of("2026-11-10", 28)
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "조회수",
                        "key": "channel.youtube.views",
                        "agg": "sum_daily",
                        "format": "int",
                    }
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]
    assert card["note"] == "12-07까지"
    assert card["delta_display"] == ""


def test_compute_latest_card_compares_with_value_at_period_start(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-11-10", "", "channel.youtube.subscribers", 90),
        _metric("2026-12-09", "", "channel.youtube.subscribers", 100),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "구독자",
                        "key": "channel.youtube.subscribers",
                        "agg": "latest",
                        "format": "int",
                    }
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]
    assert card["value"] == 100
    assert card["delta_display"] == "↑ 11.1%"
    assert card["direction"] == "up"


def test_compute_latest_card_without_previous_has_note(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    db.put_metrics(
        conn, [_metric("2026-12-09", "", "channel.youtube.views_48h", 1830)], extractor_version=1
    )
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "48시간",
                        "key": "channel.youtube.views_48h",
                        "agg": "latest",
                        "format": "int",
                    }
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]
    assert card["display"] == "1,830"
    assert card["note"] == "모은 날 값"
    assert card["direction"] == "none"


def test_compute_latest_window_card_uses_latest_window_and_days_note(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.wikidocs.pageviews",
            400,
            site="wikidocs",
            dims={"book": "a", "window": "30d"},
        ),
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.wikidocs.pageviews",
            100,
            site="wikidocs",
            dims={"book": "b", "window": "30d"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "wikidocs": {
                "cards": [
                    {
                        "label": "페이지뷰",
                        "key": "channel.wikidocs.pageviews",
                        "agg": "latest_window",
                        "format": "int",
                        "dims": {"book": "*", "window": "{days}d"},
                    }
                ]
            }
        }
    )
    card = compute.view(
        conn, paths, config, [_site("wikidocs", "위키독스")], TODAY, "wikidocs", 30
    )["cards"][0]
    assert card["value"] == 500
    assert card["note"] == "최근 30일"
    assert card["delta_display"] == ""


def test_compute_latest_window_mean_across_books(conn: sqlite3.Connection, paths: Paths) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.wikidocs.bounce_pct",
            40,
            site="wikidocs",
            dims={"book": "a", "window": "30d"},
        ),
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.wikidocs.bounce_pct",
            60,
            site="wikidocs",
            dims={"book": "b", "window": "30d"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "wikidocs": {
                "cards": [
                    {
                        "label": "이탈",
                        "key": "channel.wikidocs.bounce_pct",
                        "agg": "latest_window",
                        "across": "mean",
                        "format": "pct",
                        "dims": {"book": "*", "window": "{days}d"},
                    }
                ]
            }
        }
    )
    card = compute.view(
        conn, paths, config, [_site("wikidocs", "위키독스")], TODAY, "wikidocs", 30
    )["cards"][0]
    assert card["value"] == 50
    assert card["display"] == "50.0%"


def test_compute_month_card_compares_with_last_month(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-12",
            "sales.jakkawa.settlement_krw",
            1000,
            site="jakkawa",
            dims={"book": "a"},
        ),
        _metric(
            "2026-12-09",
            "2026-11",
            "sales.jakkawa.settlement_krw",
            800,
            site="jakkawa",
            dims={"book": "a"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "cards": [
                    {
                        "label": "정산",
                        "key": "sales.jakkawa.settlement_krw",
                        "agg": "month",
                        "format": "won",
                        "dims": {"book": "*"},
                    }
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, [_site("jakkawa", "작가와")], TODAY, "jakkawa", 30)[
        "cards"
    ][0]
    assert card["value"] == 1000
    assert card["display"] == "₩1,000"
    assert card["delta_display"] == "↑ 25.0%"


def test_compute_dims_wildcard_sums_and_exact_filters(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-12-09",
            "sales.bookk.revenue_krw",
            10,
            site="bookk",
            dims={"entry": "e1", "book": "a", "status": "s"},
        ),
        _metric(
            "2026-12-09",
            "2026-12-08",
            "sales.bookk.revenue_krw",
            5,
            site="bookk",
            dims={"entry": "e2", "book": "b", "status": "s"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    wildcard = {"entry": "*", "book": "*", "status": "*"}
    exact = {"entry": "e1", "book": "a", "status": "s"}
    config = _config(
        {
            "bookk": {
                "cards": [
                    {
                        "label": "합",
                        "key": "sales.bookk.revenue_krw",
                        "agg": "sum_daily",
                        "format": "int",
                        "dims": wildcard,
                    },
                    {
                        "label": "한 건",
                        "key": "sales.bookk.revenue_krw",
                        "agg": "sum_daily",
                        "format": "int",
                        "dims": exact,
                    },
                ]
            }
        }
    )
    cards = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["cards"]
    assert cards[0]["value"] == 15
    assert cards[1]["value"] == 10


def test_compute_dedupe_keeps_latest_observation(conn: sqlite3.Connection, paths: Paths) -> None:
    rows = [
        _metric("2026-12-08", "2026-12-08", "channel.youtube.views", 3),
        _metric("2026-12-09", "2026-12-08", "channel.youtube.views", 7),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "조회수",
                        "key": "channel.youtube.views",
                        "agg": "sum_daily",
                        "format": "int",
                    }
                ]
            }
        }
    )
    assert compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]["value"] == 7


def test_compute_duration_and_signed_abs_delta(conn: sqlite3.Connection, paths: Paths) -> None:
    rows = [
        _metric("2026-12-09", d, "channel.youtube.avg_view_duration_s", 222)
        for d in _days_of("2026-12-01", 9)
    ]
    rows += [_metric("2026-12-09", "2026-12-09", "channel.youtube.subs_net", 41)]
    rows += [_metric("2026-12-09", "2026-10-15", "channel.youtube.subs_net", 10)]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "cards": [
                    {
                        "label": "지속",
                        "key": "channel.youtube.avg_view_duration_s",
                        "agg": "mean_daily",
                        "format": "duration",
                    },
                    {
                        "label": "순증",
                        "key": "channel.youtube.subs_net",
                        "agg": "sum_daily",
                        "format": "signed_int",
                        "delta": "abs",
                        "unit": "명",
                    },
                ]
            }
        }
    )
    cards = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"]
    assert cards[0]["display"] == "3:42"
    assert cards[1]["display"] == "+41"
    assert cards[1]["delta_display"] == "↑ 31명"


# ---------- 추이 · 구성 · 표 ----------


def test_compute_trend_returns_current_and_previous_series(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-12-09", "2026-11-10", "channel.youtube.views", 1350),
        _metric("2026-12-09", "2026-11-11", "channel.youtube.views", 1420),
        _metric("2026-12-09", "2026-10-11", "channel.youtube.views", 1300),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "trends": [
                    {
                        "label": "조회수",
                        "key": "channel.youtube.views",
                        "agg": "sum_daily",
                        "unit": "회",
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["trends"][0]
    assert trend["kind"] == "line"
    assert trend["unit"] == "회"
    assert trend["current"] == [["2026-11-10", 1350], ["2026-11-11", 1420]]
    assert trend["previous"] == [["2026-10-11", 1300]]


def test_compute_month_trend_is_bars_over_six_months(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-12",
            "sales.jakkawa.settlement_krw",
            1000,
            site="jakkawa",
            dims={"book": "a"},
        ),
        _metric(
            "2026-12-09",
            "2026-07",
            "sales.jakkawa.settlement_krw",
            300,
            site="jakkawa",
            dims={"book": "a"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "trends": [
                    {
                        "label": "월",
                        "key": "sales.jakkawa.settlement_krw",
                        "agg": "month",
                        "kind": "bars",
                        "dims": {"book": "*"},
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, [_site("jakkawa", "작가와")], TODAY, "jakkawa", 30)[
        "trends"
    ][0]
    assert trend["kind"] == "bars"
    assert trend["current"] == [["2026-07", 300], ["2026-12", 1000]]
    assert trend["previous"] == []


def test_compute_breakdown_top_n_with_share(conn: sqlite3.Connection, paths: Paths) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.traffic_views",
            60,
            dims={"source": "search"},
        ),
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.traffic_views",
            30,
            dims={"source": "suggest"},
        ),
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.traffic_views",
            10,
            dims={"source": "external"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "breakdowns": [
                    {
                        "label": "유입",
                        "key": "channel.youtube.traffic_views",
                        "axis": "source",
                        "agg": "latest_window",
                        "format": "int",
                        "top": 2,
                        "note": "조회수 기준",
                    }
                ]
            }
        }
    )
    breakdown = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["breakdowns"][0]
    assert breakdown["note"] == "조회수 기준 · 최근 30일 고정(11-10~12-09)"
    assert breakdown["items"] == [
        {"name": "search", "value": 60, "display": "60", "pct": 60},
        {"name": "suggest", "value": 30, "display": "30", "pct": 30},
    ]


def test_compute_table_sorts_by_first_column_and_uses_name_key(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.window_video_views",
            100,
            dims={"video": "v1"},
        ),
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.window_video_views",
            300,
            dims={"video": "v2"},
        ),
        _metric("2026-12-09", "2026-12-01", "channel.youtube.video_title", 0, dims={"video": "v1"}),
    ]
    rows[-1] = Metric(
        obs_date=date(2026, 12, 9),
        ref_date="",
        site="youtube",
        key="channel.youtube.video_title",
        dims={"video": "v1"},
        value_text="첫 영상",
    )
    rows.append(
        Metric(
            obs_date=date(2026, 12, 9),
            ref_date="",
            site="youtube",
            key="channel.youtube.video_title",
            dims={"video": "v2"},
            value_text="둘째 영상",
        )
    )
    db.put_metrics(conn, [r for r in rows if r.value_num is not None], extractor_version=1)
    # 제목은 글자 값이라 따로 넣는다
    conn.execute(
        "INSERT INTO metrics (obs_date, ref_date, site, key, dims, value_num, value_text, "
        "extractor_version, run_id) VALUES (?, ?, ?, ?, ?, NULL, ?, 1, NULL)",
        ("2026-12-09", "", "youtube", "channel.youtube.video_title", '{"video":"v1"}', "첫 영상"),
    )
    conn.execute(
        "INSERT INTO metrics (obs_date, ref_date, site, key, dims, value_num, value_text, "
        "extractor_version, run_id) VALUES (?, ?, ?, ?, ?, NULL, ?, 1, NULL)",
        ("2026-12-09", "", "youtube", "channel.youtube.video_title", '{"video":"v2"}', "둘째 영상"),
    )
    conn.commit()
    config = _config(
        {
            "youtube": {
                "tables": [
                    {
                        "label": "영상",
                        "axis": "video",
                        "axis_label": "영상",
                        "name_key": "channel.youtube.video_title",
                        "limit": 10,
                        "columns": [
                            {
                                "label": "조회수",
                                "key": "channel.youtube.window_video_views",
                                "agg": "latest_window",
                                "format": "int",
                            }
                        ],
                    }
                ]
            }
        }
    )
    table = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["tables"][0]
    assert table["columns"][0] == {"label": "영상", "align": "left"}
    assert table["columns"][1] == {"label": "조회수", "align": "right"}
    assert table["rows"] == [["둘째 영상", "300"], ["첫 영상", "100"]]


# ---------- 경고 띠 · 원본 · 상태 ----------


def _run(
    conn: sqlite3.Connection, started: str, site: str, status: SiteStatus, message: str = ""
) -> None:
    """실행 한 번과 사이트 결과 한 줄을 넣는다."""
    run_id = db.start_run(conn, datetime.fromisoformat(started), "schedule")
    db.finish_run(conn, run_id, datetime.fromisoformat(started), "partial")
    db.record_site(
        conn,
        run_id,
        SiteResult(
            site=site,
            status=status,
            started_at=datetime.fromisoformat(started),
            finished_at=datetime.fromisoformat(started.replace("T10:30:02", "T10:34:51")),
            pages_ok=0,
            pages_total=6,
            message=message,
        ),
    )


def test_compute_alert_for_login_required_with_data_as_of(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    _run(conn, "2026-12-08T10:30:02", "bookk", SiteStatus.OK)
    _run(
        conn,
        "2026-12-10T10:30:02",
        "bookk",
        SiteStatus.LOGIN_REQUIRED,
        "자동 로그인 stopped: two_factor",
    )
    config = _config({"bookk": {"cards": []}})
    alert = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["alert"]
    assert alert == {
        "status": "login_required",
        "title": "로그인이 끊겨 오늘은 못 읽었어요",
        "detail": "2026-12-10 10:34 · 자동 로그인 stopped: two_factor",
        "data_as_of": "2026-12-08",
    }


def test_compute_partial_status_has_no_alert(conn: sqlite3.Connection, paths: Paths) -> None:
    _run(conn, "2026-12-10T10:30:02", "bookk", SiteStatus.PARTIAL)
    config = _config({"bookk": {"cards": []}})
    assert compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["alert"] is None


def test_compute_raw_lists_latest_day_files_with_urls(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    folder = paths.raw / "2026-12-10" / "bookk"
    folder.mkdir(parents=True)
    (folder / "page.txt").write_text("x", encoding="utf-8")
    (folder / "manifest.json").write_text("{}", encoding="utf-8")
    config = _config({"bookk": {"cards": []}})
    raw = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["raw"]
    assert raw == {
        "date": "2026-12-10",
        "files": [{"name": "page.txt", "url": "/raw/2026-12-10/bookk/page.txt"}],
    }


def test_compute_overview_cards_carry_site_and_no_alert(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    db.put_metrics(
        conn, [_metric("2026-12-09", "2026-12-08", "channel.youtube.views", 9)], extractor_version=1
    )
    config = _config(
        {},
        overview={
            "cards": [
                {
                    "label": "조회수",
                    "site": "youtube",
                    "key": "channel.youtube.views",
                    "agg": "sum_daily",
                    "format": "int",
                }
            ]
        },
    )
    payload = compute.view(conn, paths, config, SITES, TODAY, "overview", 30)
    assert payload["tab"] == "overview"
    assert payload["alert"] is None
    assert payload["cards"][0]["site"] == "youtube"
    assert payload["cards"][0]["value"] == 9


def test_compute_view_rejects_bad_tab_and_days(conn: sqlite3.Connection, paths: Paths) -> None:
    config = _config({})
    with pytest.raises(ValueError):
        compute.view(conn, paths, config, SITES, TODAY, "nosuch", 30)
    with pytest.raises(ValueError):
        compute.view(conn, paths, config, SITES, TODAY, "overview", 14)


def test_compute_status_shape_and_problem_count(conn: sqlite3.Connection, paths: Paths) -> None:
    _run(conn, "2026-12-08T10:30:02", "youtube", SiteStatus.OK)
    _run(
        conn,
        "2026-12-10T10:30:02",
        "bookk",
        SiteStatus.LOGIN_REQUIRED,
        "자동 로그인 stopped: two_factor",
    )
    db.put_metrics(
        conn, [_metric("2026-12-08", "2026-12-08", "channel.youtube.views", 1)], extractor_version=1
    )
    payload = compute.status(conn, SITES, TODAY, datetime(2026, 12, 10, 10, 40))
    assert payload["generated_at"] == "2026-12-10T10:40:00"
    assert payload["last_run"]["trigger"] == "schedule"
    by_id = {site["id"]: site for site in payload["sites"]}
    assert by_id["youtube"]["status"] == "ok"
    assert by_id["youtube"]["last_ok"] == "2026-12-08"
    assert by_id["youtube"]["metrics_count"] == 1
    assert by_id["bookk"]["status"] == "login_required"
    assert by_id["bookk"]["missing_days"] == []
    assert "2026-12-09" in by_id["youtube"]["missing_days"]
    assert payload["missing_days"] == ["2026-12-09"]
    assert "2026-12-08" not in by_id["youtube"]["missing_days"]
    assert by_id["jakkawa"]["status"] == "not_run"
    assert payload["problem_count"] == 3


def test_compute_dims_wildcard_counts_rows_without_that_key(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """`*` 차원은 그 키가 없는 행도 센다. 설정에 없는 키가 행에 있으면 뺀다(이중 합산 방지)."""
    base = {"entry": "e", "book": "a", "status": "s"}
    rows = [
        _metric("2026-12-09", "2026-12-09", "sales.bookk.revenue_krw", 10, site="bookk",
                dims={**base, "store": "s1"}),
        _metric("2026-12-09", "2026-12-08", "sales.bookk.revenue_krw", 5, site="bookk", dims=base),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    wild = {"entry": "*", "book": "*", "status": "*", "store": "*"}
    without_store = {"entry": "*", "book": "*", "status": "*"}
    exact_store = {"entry": "*", "book": "*", "status": "*", "store": "s1"}
    config = _config(
        {
            "bookk": {
                "cards": [
                    {"label": "전부", "key": "sales.bookk.revenue_krw", "agg": "sum_daily",
                     "format": "int", "dims": wild},
                    {"label": "store 없이", "key": "sales.bookk.revenue_krw", "agg": "sum_daily",
                     "format": "int", "dims": without_store},
                    {"label": "s1 만", "key": "sales.bookk.revenue_krw", "agg": "sum_daily",
                     "format": "int", "dims": exact_store},
                ]
            }
        }
    )
    cards = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["cards"]
    assert [card["value"] for card in cards] == [15, 5, 10]


def test_compute_month_card_uses_latest_month_with_value(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """오늘 달에 값이 없으면 값이 있는 가장 최근 달(11월)을 보이고, 그 앞 달(10월)과 비교한다."""
    rows = [
        _metric("2026-12-01", "2026-11", "sales.jakkawa.settlement_krw", 800,
                site="jakkawa", dims={"book": "a"}),
        _metric("2026-12-01", "2026-10", "sales.jakkawa.settlement_krw", 500,
                site="jakkawa", dims={"book": "a"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "cards": [
                    {"label": "최근 달 정산", "key": "sales.jakkawa.settlement_krw", "agg": "month",
                     "format": "won", "dims": {"book": "*"}}
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, [_site("jakkawa", "작가와")], TODAY, "jakkawa", 30)[
        "cards"
    ][0]
    assert card["value"] == 800
    assert card["note"] == "2026-11"
    assert card["delta_display"] == "↑ 60.0%"


def test_compute_sum_daily_empty_zero_shows_zero_with_note(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """empty=zero 인 합 카드는 기간 안에 행이 없으면 0 을 보이고 「이 기간 건 없음」."""
    config = _config(
        {
            "bookk": {
                "cards": [
                    {"label": "기간 수익", "key": "sales.bookk.revenue_krw", "agg": "sum_daily",
                     "format": "won", "dims": {"entry": "*"}, "empty": "zero"}
                ]
            }
        }
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["cards"][0]
    assert card["value"] == 0
    assert card["display"] == "₩0"
    assert card["note"] == "이 기간 건 없음"


def _source_rows() -> list[Metric]:
    """세 출처의 달·일 지표. 11월 합계 550, 12월 일별 100."""
    return [
        _metric("2026-12-09", "2026-12-08", "sales.adpost.revenue_krw", 100, site="adpost",
                dims={"media": "m"}),
        _metric("2026-12-09", "2026-11-20", "sales.adpost.revenue_krw", 50, site="adpost",
                dims={"media": "m"}),
        _metric("2026-12-09", "2026-11", "sales.jakkawa.settlement_krw", 300, site="jakkawa",
                dims={"book": "a"}),
        _metric("2026-12-09", "2026-11-15", "sales.bookk.revenue_krw", 200, site="bookk",
                dims={"entry": "e", "book": "b", "status": "s", "store": "x"}),
    ]


SOURCES = [
    {"site": "adpost", "key": "sales.adpost.revenue_krw", "dims": {"media": "*"}},
    {"site": "jakkawa", "key": "sales.jakkawa.settlement_krw", "dims": {"book": "*"}},
    {"site": "bookk", "key": "sales.bookk.revenue_krw",
     "dims": {"entry": "*", "book": "*", "status": "*", "store": "*"}},
]


def test_compute_monthly_sum_trend_adds_sources_per_month(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """월 수입 합계: 일별 값은 그 달로 묶고, 달 값은 그대로 더한다. 값 없는 달은 뺀다."""
    db.put_metrics(conn, _source_rows(), extractor_version=1)
    config = _config(
        {},
        overview={
            "trends": [
                {"label": "월 수입 합계", "kind": "bars", "agg": "monthly_sum", "months": 3,
                 "sources": SOURCES}
            ]
        },
    )
    trend = compute.view(conn, paths, config, SITES, TODAY, "overview", 30)["trends"][0]
    assert trend["current"] == [["2026-11", 550], ["2026-12", 100]]
    assert trend["previous"] == []


def test_compute_sources_breakdown_sums_previous_month_per_source(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """수입 출처: 최근 완결 달(11월) 하나의 출처별 합, 큰 순서, note 에 YYYY-MM."""
    db.put_metrics(conn, _source_rows(), extractor_version=1)
    config = _config(
        {},
        overview={"breakdowns": [{"label": "수입 출처", "sources": SOURCES, "top": 5}]},
    )
    sites = [*SITES, _site("adpost", "애드포스트")]
    breakdown = compute.view(conn, paths, config, sites, TODAY, "overview", 30)["breakdowns"][0]
    assert breakdown["note"] == "2026-11"
    assert breakdown["items"] == [
        {"name": "작가와", "value": 300, "display": "₩300", "pct": 55},
        {"name": "부크크", "value": 200, "display": "₩200", "pct": 36},
        {"name": "애드포스트", "value": 50, "display": "₩50", "pct": 9},
    ]


def test_compute_monthly_sum_trend_on_site_tab_matches_overview(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """사이트 탭의 월 수익 추이는 전체 요약과 같은 방식(달마다 합)으로 계산한다."""
    db.put_metrics(conn, _source_rows(), extractor_version=1)
    bookk_only = [
        {"site": "bookk", "key": "sales.bookk.revenue_krw",
         "dims": {"entry": "*", "book": "*", "status": "*", "store": "*"}}
    ]
    trend = {"label": "월 수익", "kind": "bars", "agg": "monthly_sum", "months": 3,
             "sources": bookk_only}
    config = _config({"bookk": {"trends": [trend]}}, overview={"trends": [trend]})
    site_trend = compute.view(conn, paths, config, SITES, TODAY, "bookk", 30)["trends"][0]
    overview_trend = compute.view(conn, paths, config, SITES, TODAY, "overview", 30)["trends"][0]
    assert site_trend["current"] == [["2026-11", 200]]
    assert site_trend["current"] == overview_trend["current"]
    assert site_trend["previous"] == []


def test_compute_breakdown_labels_rename_known_codes_only(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """labels 는 응답의 항목 이름에 적용된다. 없는 코드는 그대로 둔다(순위는 코드 기준)."""
    rows = [
        _metric("2026-12-09", "2026-11-10..2026-12-09", "channel.youtube.traffic_views", 60,
                dims={"source": "SHORTS"}),
        _metric("2026-12-09", "2026-11-10..2026-12-09", "channel.youtube.traffic_views", 30,
                dims={"source": "YT_SEARCH"}),
        _metric("2026-12-09", "2026-11-10..2026-12-09", "channel.youtube.traffic_views", 10,
                dims={"source": "NO_LINK_OTHER"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "breakdowns": [
                    {
                        "label": "유입 경로",
                        "key": "channel.youtube.traffic_views",
                        "axis": "source",
                        "agg": "latest_window",
                        "format": "int",
                        "top": 5,
                        "labels": {"SHORTS": "쇼츠 피드", "YT_SEARCH": "유튜브 검색"},
                    }
                ]
            }
        }
    )
    breakdown = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["breakdowns"][0]
    assert [item["name"] for item in breakdown["items"]] == [
        "쇼츠 피드",
        "유튜브 검색",
        "NO_LINK_OTHER",
    ]
    assert [item["value"] for item in breakdown["items"]] == [60, 30, 10]


# ---------- 최근 소식(news) ----------

NEWS_DAYS = 14  # 기준일 2026-12-10 → 창 2026-11-27 ~ 2026-12-10


def _news_config(rules: list[dict[str, Any]], limit: int = 8) -> DashboardConfig:
    """overview 에 news 만 둔 설정."""
    return _config({}, overview={"news": {"days": NEWS_DAYS, "limit": limit, "rules": rules}})


def _run_row(
    conn: sqlite3.Connection, site: str, status: str, started: str, message: str = ""
) -> None:
    """site_runs 한 줄을 넣는다(가짜 값)."""
    conn.execute(
        "INSERT INTO site_runs (run_id, site, status, started_at, finished_at, pages_ok, "
        "pages_total, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (1, site, status, started, started, 1, 2, message),
    )


def _news(conn: sqlite3.Connection, paths: Paths, config: DashboardConfig) -> list[dict[str, Any]]:
    """overview 의 news 목록."""
    payload = compute.view(conn, paths, config, SITES, TODAY, "overview", 30)
    news: list[dict[str, Any]] = payload["news"]
    return news


def test_compute_news_runs_lists_abnormal_runs_latest_per_site_and_status(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    _run_row(conn, "bookk", "login_required", "2026-12-05T10:31:00")
    _run_row(conn, "bookk", "login_required", "2026-12-08T10:34:00")
    _run_row(conn, "youtube", "partial", "2026-12-09T10:30:00")
    _run_row(conn, "jakkawa", "ok", "2026-12-09T10:30:00")
    _run_row(conn, "adpost", "error", "2026-11-20T10:30:00")  # 창 밖
    news = _news(conn, paths, _news_config([{"type": "runs"}]))
    assert [(n["site"], n["tone"], n["title"], n["when"]) for n in news] == [
        ("youtube", "warn", "유튜브 일부만 읽힘", "2026-12-09"),
        ("bookk", "fail", "부크크 로그인이 끊겼어요", "2026-12-08"),
    ]
    assert news[0]["mark"] == "유"


def test_compute_news_new_rows_one_item_per_sale_in_window(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        Metric(
            obs_date=date(2026, 12, 9),
            ref_date="2026-12-08",
            site="bookk",
            key="sales.bookk.units",
            dims={"entry": "2026-12-08#1", "book": "책A", "status": "판매"},
            value_num=1.0,
        ),
        Metric(
            obs_date=date(2026, 12, 9),
            ref_date="2026-10-01",
            site="bookk",
            key="sales.bookk.units",
            dims={"entry": "2026-10-01#1", "book": "책B", "status": "판매"},
            value_num=1.0,
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    rule = {
        "type": "new_rows",
        "site": "bookk",
        "key": "sales.bookk.units",
        "dims": {"entry": "*", "book": "*", "status": "*"},
        "label": "부크크 판매",
        "name_dim": "book",
    }
    news = _news(conn, paths, _news_config([rule]))
    assert len(news) == 1
    assert news[0]["title"] == "부크크 판매 1건 · 책A"
    assert news[0]["when"] == "2026-12-08"
    assert news[0]["tone"] == "info"


def test_compute_news_delta_reports_increase_only_with_previous_day(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-12-08", "2026-12-08", "sales.jakkawa.cumulative_krw", 100000, site="jakkawa"),
        _metric("2026-12-09", "2026-12-09", "sales.jakkawa.cumulative_krw", 101234, site="jakkawa"),
        _metric("2026-12-07", "2026-12-07", "channel.youtube.video_count", 10),
        _metric("2026-12-09", "2026-12-09", "channel.youtube.video_count", 12),
        _metric("2026-12-09", "2026-12-09", "channel.youtube.subs", 5),
        _metric("2026-12-08", "2026-12-08", "channel.youtube.subs", 9),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    rules = [
        {
            "type": "delta",
            "site": "jakkawa",
            "key": "sales.jakkawa.cumulative_krw",
            "label": "작가와 누적 판매",
            "format": "won",
        },
        {
            "type": "delta",
            "site": "youtube",
            "key": "channel.youtube.video_count",
            "label": "유튜브 영상",
            "unit": "개",
        },
        {
            "type": "delta",
            "site": "youtube",
            "key": "channel.youtube.subs",
            "label": "구독자",
            "unit": "명",
        },
    ]
    news = _news(conn, paths, _news_config(rules))
    titles = [(n["title"], n["when"], n["tone"]) for n in news]
    assert ("작가와 누적 판매 +₩1,234", "2026-12-09", "info") in titles
    assert ("유튜브 영상 2개 늘어남", "2026-12-09", "info") in titles
    assert all("구독자" not in title for title, _, _ in titles)  # 줄어듦은 안 냄


def test_compute_news_delta_first_collection_reports_nothing(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    db.put_metrics(
        conn,
        [_metric("2026-12-09", "2026-12-09", "channel.youtube.video_count", 12)],
        extractor_version=1,
    )
    rule = {
        "type": "delta",
        "site": "youtube",
        "key": "channel.youtube.video_count",
        "label": "유튜브 영상",
    }
    assert _news(conn, paths, _news_config([rule])) == []


def test_compute_news_threshold_reports_first_crossing_per_video(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    def video(day: str, vid: str, value: float) -> Metric:
        return _metric(day, day, "channel.youtube.video_views", value, dims={"video": vid})

    rows = [
        video("2026-12-08", "v1", 900),
        video("2026-12-09", "v1", 1200),  # 1,000 을 처음 넘음
        video("2026-12-08", "v2", 5000),
        video("2026-12-09", "v2", 5100),  # 이미 넘어 있었음
        video("2026-12-09", "v3", 2000),  # 직전 값 없음
        video("2026-12-08", "v4", 9000),
        video("2026-12-09", "v4", 150000),  # 10,000 과 100,000 을 함께 넘음 → 가장 높은 문턱
    ]
    rows += [
        Metric(
            obs_date=date(2026, 12, 9),
            ref_date="2026-12-09",
            site="youtube",
            key="channel.youtube.video_title",
            dims={"video": vid},
            value_text=title,
        )
        for vid, title in [("v1", "첫 영상"), ("v4", "넷째 영상")]
    ]
    db.put_metrics(conn, [r for r in rows if r.value_num is not None], extractor_version=1)
    db.put_metrics(conn, [r for r in rows if r.value_text is not None], extractor_version=1)
    rule = {
        "type": "threshold",
        "site": "youtube",
        "key": "channel.youtube.video_views",
        "axis": "video",
        "name_key": "channel.youtube.video_title",
        "thresholds": [1000, 10000, 100000],
        "label": "유튜브 영상 조회수",
    }
    news = _news(conn, paths, _news_config([rule]))
    assert [(n["title"], n["when"]) for n in news] == [
        ("유튜브 영상 조회수 1,000 넘음 · 첫 영상", "2026-12-09"),
        ("유튜브 영상 조회수 100,000 넘음 · 넷째 영상", "2026-12-09"),
    ]


def test_compute_news_sorted_by_date_then_tone_and_cut_to_limit(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    _run_row(conn, "bookk", "error", "2026-12-08T10:30:00")
    _run_row(conn, "youtube", "partial", "2026-12-09T10:30:00")
    db.put_metrics(
        conn,
        [
            _metric("2026-12-08", "2026-12-08", "channel.youtube.video_count", 10),
            _metric("2026-12-09", "2026-12-09", "channel.youtube.video_count", 11),
        ],
        extractor_version=1,
    )
    rules = [
        {"type": "runs"},
        {
            "type": "delta",
            "site": "youtube",
            "key": "channel.youtube.video_count",
            "label": "유튜브 영상",
        },
    ]
    news = _news(conn, paths, _news_config(rules))
    assert [n["tone"] for n in news] == ["warn", "info", "fail"]
    assert [n["when"] for n in news] == ["2026-12-09", "2026-12-09", "2026-12-08"]
    assert len(_news(conn, paths, _news_config(rules, limit=2))) == 2


def test_compute_news_empty_when_no_config_and_only_overview_has_field(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    assert _news(conn, paths, _config({})) == []
    site_payload = compute.view(conn, paths, _config({}), SITES, TODAY, "youtube", 30)
    assert "news" not in site_payload


# ---------- 결함 수정(12-10 독립 검증) ----------


def _wiki_rows(windows: dict[str, tuple[str, float]]) -> list[Metric]:
    """위키독스 책마다 다른 기간 창을 가진 페이지뷰 행(가짜 값)."""
    return [
        _metric(
            "2026-12-09",
            ref,
            "channel.wikidocs.pageviews",
            value,
            site="wikidocs",
            dims={"book": book, "window": "30d"},
        )
        for book, (ref, value) in windows.items()
    ]


def test_compute_latest_window_card_sums_books_with_different_windows(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """책마다 기간 창 문자열이 달라도 책별 최신 창을 모두 합친다(3권 합 600)."""
    rows = _wiki_rows(
        {
            "a": ("2026-11-10..2026-12-08", 100),
            "b": ("2026-11-09..2026-12-08", 200),
            "c": ("2026-11-10..2026-12-09", 300),
        }
    )
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "wikidocs": {
                "cards": [
                    {
                        "label": "페이지뷰",
                        "key": "channel.wikidocs.pageviews",
                        "agg": "latest_window",
                        "format": "int",
                        "dims": {"book": "*", "window": "{days}d"},
                    }
                ]
            }
        }
    )
    wiki = [_site("wikidocs", "위키독스")]
    card = compute.view(conn, paths, config, wiki, TODAY, "wikidocs", 30)["cards"][0]
    assert card["value"] == 600
    assert card["note"] == "최근 30일"
    overview_config = _config(
        {},
        overview={
            "cards": [
                {
                    "label": "위키독스 페이지뷰",
                    "site": "wikidocs",
                    "key": "channel.wikidocs.pageviews",
                    "agg": "latest_window",
                    "format": "int",
                    "dims": {"book": "*", "window": "{days}d"},
                }
            ]
        },
    )
    overview_card = compute.view(conn, paths, overview_config, wiki, TODAY, "overview", 30)[
        "cards"
    ][0]
    assert overview_card["value"] == 600


def test_compute_window_breakdown_states_the_fixed_window(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """기간 창 값으로 만든 구성은 note 에 실제 창을 적는다(7 · 90일에서도 30일 고정)."""
    rows = [
        _metric(
            "2026-12-09",
            "2026-11-10..2026-12-09",
            "channel.youtube.traffic",
            40,
            dims={"source": "SHORTS", "window": "30d"},
        ),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "youtube": {
                "breakdowns": [
                    {
                        "label": "유입 경로",
                        "key": "channel.youtube.traffic",
                        "axis": "source",
                        "agg": "latest_window",
                        "format": "int",
                        "dims": {"window": "30d"},
                        "top": 5,
                    }
                ]
            }
        }
    )
    breakdown = compute.view(conn, paths, config, SITES, TODAY, "youtube", 7)["breakdowns"][0]
    assert breakdown["note"] == "최근 30일 고정(11-10~12-09)"


def test_compute_news_runs_skips_failure_resolved_by_later_success(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """부크크: 12-05 로그인 끊김 뒤 12-09 성공 → 해소된 실패는 소식이 아니다."""
    _run_row(conn, "bookk", "login_required", "2026-12-05T10:31:00")
    _run_row(conn, "bookk", "ok", "2026-12-09T10:30:00")
    _run_row(conn, "youtube", "error", "2026-12-06T10:30:00")  # 마지막이 실패 → 남는다
    news = _news(conn, paths, _news_config([{"type": "runs"}]))
    assert [(n["site"], n["title"]) for n in news] == [("youtube", "유튜브 수집 중 오류가 났어요")]


def _month_store_rows() -> list[Metric]:
    """서점 a 는 12월 값이 있고 b 는 11월 값만 있다(같은 키)."""
    return [
        _metric("2026-12-01", "2026-11", "sales.jakkawa.store_sales_krw", 500,
                site="jakkawa", dims={"book": "x", "store": "a"}),
        _metric("2026-12-01", "2026-12", "sales.jakkawa.store_sales_krw", 900,
                site="jakkawa", dims={"book": "x", "store": "a"}),
        _metric("2026-12-01", "2026-11", "sales.jakkawa.store_sales_krw", 300,
                site="jakkawa", dims={"book": "x", "store": "b"}),
    ]


def test_compute_month_breakdown_uses_one_month_for_all_stores(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """구성 하나는 달 하나: 키 전체에서 값이 있는 최근 달(12월)로 고정하고 note 에 적는다."""
    db.put_metrics(conn, _month_store_rows(), extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "breakdowns": [
                    {
                        "label": "서점별 판매",
                        "key": "sales.jakkawa.store_sales_krw",
                        "axis": "store",
                        "agg": "month",
                        "format": "won",
                        "dims": {"book": "*"},
                        "top": 9,
                        "note": "최근 달",
                    }
                ]
            }
        }
    )
    breakdown = compute.view(
        conn, paths, config, [_site("jakkawa", "작가와")], TODAY, "jakkawa", 30
    )["breakdowns"][0]
    assert [(item["name"], item["value"]) for item in breakdown["items"]] == [("a", 900)]
    assert breakdown["note"] == "최근 달 · 2026-12"


def test_compute_month_table_uses_one_month_for_all_rows(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """표도 달 하나로 고정: 12월 값이 없는 책은 「—」가 된다."""
    rows = [
        _metric("2026-12-01", "2026-11", "sales.jakkawa.settlement_krw", 300,
                site="jakkawa", dims={"book": "b"}),
        _metric("2026-12-01", "2026-11", "sales.jakkawa.settlement_krw", 500,
                site="jakkawa", dims={"book": "a"}),
        _metric("2026-12-01", "2026-12", "sales.jakkawa.settlement_krw", 800,
                site="jakkawa", dims={"book": "a"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "tables": [
                    {
                        "label": "책별 정산",
                        "axis": "book",
                        "axis_label": "도서",
                        "limit": 10,
                        "columns": [
                            {
                                "label": "정산",
                                "key": "sales.jakkawa.settlement_krw",
                                "agg": "month",
                                "format": "won",
                            }
                        ],
                    }
                ]
            }
        }
    )
    table = compute.view(
        conn, paths, config, [_site("jakkawa", "작가와")], TODAY, "jakkawa", 30
    )["tables"][0]
    assert table["rows"] == [["a", "₩800"], ["b", "—"]]
    assert table["note"] == "2026-12"


def _source_rows_without_jakkawa() -> list[Metric]:
    """작가와는 11월 정산이 아직 없다(정산 전)."""
    return [row for row in _source_rows() if row.site != "jakkawa"]


def test_compute_sources_breakdown_skips_unsettled_source_and_names_it(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """값이 없는 출처는 0원이 아니라 목록에서 빼고, note 에 「정산 전」으로 이어 적는다."""
    db.put_metrics(conn, _source_rows_without_jakkawa(), extractor_version=1)
    config = _config(
        {},
        overview={"breakdowns": [{"label": "수입 출처", "sources": SOURCES, "top": 5}]},
    )
    sites = [*SITES, _site("adpost", "애드포스트")]
    breakdown = compute.view(conn, paths, config, sites, TODAY, "overview", 30)["breakdowns"][0]
    assert [item["name"] for item in breakdown["items"]] == ["부크크", "애드포스트"]
    assert breakdown["note"] == "2026-11 · 정산 전: 작가와"
    assert breakdown["missing"] == ["작가와"]


def test_compute_monthly_trend_reports_missing_sources_per_month(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """월 수입 합계는 있는 출처만 더하고, 빠진 출처를 달마다 missing 으로 준다."""
    db.put_metrics(conn, _source_rows_without_jakkawa(), extractor_version=1)
    config = _config(
        {},
        overview={
            "trends": [
                {"label": "월 수입 합계", "kind": "bars", "agg": "monthly_sum", "months": 3,
                 "sources": SOURCES}
            ]
        },
    )
    sites = [*SITES, _site("adpost", "애드포스트")]
    trend = compute.view(conn, paths, config, sites, TODAY, "overview", 30)["trends"][0]
    assert trend["current"] == [["2026-11", 250], ["2026-12", 100]]
    assert trend["missing"] == [["2026-11", ["작가와"]], ["2026-12", ["작가와", "부크크"]]]


def _daily_views(end: str, value: float, days: int) -> list[Metric]:
    """유튜브 조회수 일별 행: end 까지 days 일을 같은 값으로."""
    last = date.fromisoformat(end)
    from datetime import timedelta

    dates = [(last - timedelta(days=i)).isoformat() for i in range(days)]
    return [_metric("2026-12-09", d, "channel.youtube.views", value) for d in dates]


def test_compute_daily_card_compares_up_to_last_observed_day(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """유튜브 값이 12-07 까지만 있어도 증감을 낸다: 12-07 기준 이번 30일 vs 직전 30일."""
    rows = _daily_views("2026-12-07", 1, 30) + _daily_views("2026-11-07", 2, 30)
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {"youtube": {"cards": [{"label": "조회수", "key": "channel.youtube.views",
                                "agg": "sum_daily", "format": "int"}]}}
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)["cards"][0]
    assert card["value"] == 30
    assert card["note"] == "12-07까지"
    assert card["delta_display"] == "↓ 50.0%"
    assert card["direction"] == "down"


def test_compute_daily_card_no_delta_when_last_day_is_too_old(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """마지막 날이 기간 길이(7일)보다 오래되면 증감을 내지 않는다."""
    rows = _daily_views("2026-12-01", 1, 7) + _daily_views("2026-11-24", 2, 7)
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {"youtube": {"cards": [{"label": "조회수", "key": "channel.youtube.views",
                                "agg": "sum_daily", "format": "int"}]}}
    )
    card = compute.view(conn, paths, config, SITES, TODAY, "youtube", 7)["cards"][0]
    assert card["note"] == "12-01까지"
    assert card["delta_display"] == ""


def test_compute_table_text_column_shows_date_and_keeps_value_sort(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """글자 열(kind text)은 날짜 부분만 보이고, 정렬은 첫 값 열(조회수)이 맡는다."""
    db.put_metrics(
        conn,
        [
            _metric(
                "2026-12-09", "2026-12-09", "channel.youtube.video_views", 100, dims={"video": "v1"}
            ),
            _metric(
                "2026-12-09", "2026-12-09", "channel.youtube.video_views", 300, dims={"video": "v2"}
            ),
        ],
        extractor_version=1,
    )
    conn.execute(
        "INSERT INTO metrics (obs_date, ref_date, site, key, dims, value_num, value_text, "
        "extractor_version, run_id) VALUES (?, ?, ?, ?, ?, NULL, ?, 1, NULL)",
        ("2026-12-09", "2026-12-09", "youtube", "channel.youtube.video_published",
         '{"video":"v1"}', "2024-05-01T09:00:00Z"),
    )
    conn.execute(
        "INSERT INTO metrics (obs_date, ref_date, site, key, dims, value_num, value_text, "
        "extractor_version, run_id) VALUES (?, ?, ?, ?, ?, NULL, ?, 1, NULL)",
        ("2026-12-09", "2026-12-09", "youtube", "channel.youtube.video_published",
         '{"video":"v2"}', "2025-01-02"),
    )
    config = _config(
        {
            "youtube": {
                "tables": [
                    {
                        "label": "영상별",
                        "axis": "video",
                        "axis_label": "영상",
                        "columns": [
                            {"label": "게시일", "kind": "text",
                             "key": "channel.youtube.video_published"},
                            {"label": "조회수", "agg": "latest", "format": "int",
                             "key": "channel.youtube.video_views"},
                        ],
                    }
                ]
            }
        }
    )
    payload = compute.view(conn, paths, config, SITES, TODAY, "youtube", 30)
    table = payload["tables"][0]
    assert table["columns"][1] == {"label": "게시일", "align": "left", "kind": "text"}
    assert table["rows"][0][1] == "2025-01-02"
    assert table["rows"][1][1] == "2024-05-01"


def test_compute_eligible_lists_sites_without_ok_today(conn: sqlite3.Connection) -> None:
    """오늘 ok 가 없는 사이트만 골라 id 순으로 돌려준다(어제 ok 는 세지 않는다)."""
    _run_row(conn, "youtube", "ok", "2026-12-10T09:00:00")
    _run_row(conn, "bookk", "partial", "2026-12-10T09:00:00")
    _run_row(conn, "jakkawa", "ok", "2026-12-09T09:00:00")
    assert compute.eligible_sites(conn, SITES, TODAY) == ["bookk", "jakkawa"]


def test_compute_fields_view_wraps_config_and_db_keys(conn: sqlite3.Connection) -> None:
    """설정 원문 · 경로 · 실제 (사이트, 키) 줄 수 · 처음 · 마지막 ref_date 만 준다(값은 없다)."""
    db.put_metrics(
        conn,
        [
            _metric("2026-12-08", "2026-12-07", "channel.youtube.views", 5),
            _metric("2026-12-09", "2026-12-08", "channel.youtube.views", 6),
        ],
        extractor_version=1,
    )
    config = _config({})
    payload = compute.fields_view(conn, config)
    assert payload["config"] == config.raw
    assert payload["path"] == "config/dashboard.json"
    assert payload["keys"] == [
        {"site": "youtube", "key": "channel.youtube.views", "rows": 2,
         "first": "2026-12-07", "last": "2026-12-08"}
    ]


def test_compute_view_site_tab_has_category(conn: sqlite3.Connection, paths: Paths) -> None:
    """사이트 탭 응답에 site.json 의 category 가 들어간다(그림 띠 고르기용)."""
    config = _config({})
    sales = SiteSpec(
        id="bookk",
        name="부크크",
        category="sales",
        kind="ego",
        schedule="daily",
        dir=Path("/nonexistent/bookk"),
    )
    payload = compute.view(conn, paths, config, [sales], TODAY, "bookk", 30)
    assert payload["category"] == "sales"
    youtube = [_site("youtube", "유튜브", "api")]
    channel = compute.view(conn, paths, config, youtube, TODAY, "youtube", 30)
    assert channel["category"] == "channel"


def test_compute_view_overview_has_no_site_category(conn: sqlite3.Connection, paths: Paths) -> None:
    """전체 요약 응답은 category 를 싣지 않는다(기존 모양 유지)."""
    payload = compute.view(conn, paths, _config({}), SITES, TODAY, "overview", 30)
    assert "category" not in payload


OPTION_SITES = [*SITES, _site("naver_blog", "네이버 블로그"), _site("wikidocs", "위키독스")]


def test_compute_options_trend_returns_each_option_and_first_as_top_level(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    rows = [
        _metric("2026-12-09", "2026-11-10", "channel.naver_blog.pv_daily", 100, site="naver_blog"),
        _metric("2026-12-09", "2026-11-11", "channel.naver_blog.pv_daily", 150, site="naver_blog"),
        _metric("2026-12-09", "2026-11-11", "channel.naver_blog.uv", 40, site="naver_blog"),
        _metric("2026-12-09", "2026-10-11", "channel.naver_blog.pv_daily", 90, site="naver_blog"),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "naver_blog": {
                "trends": [
                    {
                        "label": "방문 추이",
                        "agg": "sum_daily",
                        "options": [
                            {"label": "조회수", "key": "channel.naver_blog.pv_daily", "unit": "회"},
                            {"label": "순방문자", "key": "channel.naver_blog.uv", "unit": "명"},
                        ],
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, OPTION_SITES, TODAY, "naver_blog", 30)["trends"][0]
    assert trend["label"] == "방문 추이"
    assert trend["kind"] == "line"
    first, second = trend["options"]
    assert first == {
        "label": "조회수",
        "unit": "회",
        "current": [["2026-11-10", 100], ["2026-11-11", 150]],
        "previous": [["2026-10-11", 90]],
    }
    assert second == {
        "label": "순방문자",
        "unit": "명",
        "current": [["2026-11-11", 40]],
        "previous": [],
    }
    assert trend["unit"] == "회"
    assert trend["current"] == first["current"]
    assert trend["previous"] == first["previous"]


def test_compute_options_trend_star_dim_sums_books_per_day(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    key = "channel.wikidocs.pageviews_daily"
    rows = [
        _metric("2026-12-09", "2026-11-10", key, 10, "wikidocs", {"book": "a"}),
        _metric("2026-12-09", "2026-11-10", key, 5, "wikidocs", {"book": "b"}),
        _metric("2026-12-09", "2026-11-10", key, 7, "wikidocs", {"book": "c"}),
        _metric("2026-12-09", "2026-11-11", key, 3, "wikidocs", {"book": "a"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "wikidocs": {
                "trends": [
                    {
                        "label": "일별 추이 (3권 합계)",
                        "agg": "sum_daily",
                        "options": [
                            {
                                "label": "페이지뷰",
                                "key": "channel.wikidocs.pageviews_daily",
                                "dims": {"book": "*"},
                                "unit": "회",
                            }
                        ],
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, OPTION_SITES, TODAY, "wikidocs", 30)["trends"][0]
    assert trend["options"][0]["current"] == [["2026-11-10", 22], ["2026-11-11", 3]]


def test_compute_options_trend_without_data_is_empty_not_error(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    config = _config(
        {
            "wikidocs": {
                "trends": [
                    {
                        "label": "일별 추이",
                        "agg": "sum_daily",
                        "options": [
                            {
                                "label": "방문자",
                                "key": "channel.wikidocs.visitors_daily",
                                "dims": {"book": "*"},
                                "unit": "명",
                            }
                        ],
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, OPTION_SITES, TODAY, "wikidocs", 30)["trends"][0]
    assert trend["options"] == [{"label": "방문자", "unit": "명", "current": [], "previous": []}]
    assert trend["current"] == []


def _m(ref: str, key: str, value: float, site: str, dims: dict[str, str]) -> Metric:
    """옵션 추이 테스트용 지표 한 줄(관측일은 2026-12-09 고정)."""
    return _metric("2026-12-09", ref, key, value, site, dims)


def test_compute_options_month_trend_bars_per_option(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """agg month 선택 지표: 지표마다 달별 막대, 최상위는 첫 지표, 직전 기간은 비운다."""
    rows = [
        _m("2026-11", "sales.jakkawa.settlement_krw", 1000, "jakkawa", {"book": "a"}),
        _m("2026-11", "sales.jakkawa.settlement_krw", 500, "jakkawa", {"book": "b"}),
        _m("2026-10", "sales.jakkawa.settlement_krw", 700, "jakkawa", {"book": "a"}),
        _m("2026-11", "sales.jakkawa.units", 9, "jakkawa", {"book": "a", "store": "s1"}),
        _m("2026-11", "sales.jakkawa.units", 4, "jakkawa", {"book": "a", "store": "s2"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "trends": [
                    {
                        "label": "월 추이",
                        "agg": "month",
                        "kind": "bars",
                        "options": [
                            {
                                "label": "정산",
                                "key": "sales.jakkawa.settlement_krw",
                                "dims": {"book": "*"},
                                "unit": "원",
                            },
                            {
                                "label": "판매 부수",
                                "key": "sales.jakkawa.units",
                                "dims": {"book": "*", "store": "*"},
                                "unit": "부",
                            },
                        ],
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, OPTION_SITES, TODAY, "jakkawa", 30)["trends"][0]
    assert trend["kind"] == "bars"
    assert trend["unit"] == "원"
    assert trend["previous"] == []
    first, second = trend["options"]
    assert first["current"] == [["2026-10", 700], ["2026-11", 1500]]
    assert first["previous"] == []
    assert second == {
        "label": "판매 부수",
        "unit": "부",
        "current": [["2026-11", 13]],
        "previous": [],
    }
    assert trend["current"] == first["current"]


def test_compute_options_month_trend_respects_months(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """months 선택 필드를 그대로 존중한다."""
    rows = [
        _m("2026-10", "sales.jakkawa.settlement_krw", 700, "jakkawa", {"book": "a"}),
        _m("2026-11", "sales.jakkawa.settlement_krw", 1500, "jakkawa", {"book": "a"}),
        _m("2026-12", "sales.jakkawa.settlement_krw", 900, "jakkawa", {"book": "a"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    config = _config(
        {
            "jakkawa": {
                "trends": [
                    {
                        "label": "월 추이",
                        "agg": "month",
                        "kind": "bars",
                        "months": 1,
                        "options": [
                            {
                                "label": "정산",
                                "key": "sales.jakkawa.settlement_krw",
                                "dims": {"book": "*"},
                                "unit": "원",
                            }
                        ],
                    }
                ]
            }
        }
    )
    trend = compute.view(conn, paths, config, OPTION_SITES, TODAY, "jakkawa", 30)["trends"][0]
    assert trend["options"][0]["current"] == [["2026-12", 900]]


def test_compute_options_month_trend_day_rows_match_monthly_sum(
    conn: sqlite3.Connection, paths: Paths
) -> None:
    """부크크처럼 ref_date 가 하루 날짜여도 선택 지표 달 값은 「월 수익」(monthly_sum)과 같다."""
    key = "sales.bookk.revenue_krw"
    rows = [
        _m("2026-11-03", key, 1000, "bookk", {"entry": "e1", "book": "b1", "status": "ok"}),
        _m("2026-11-20", key, 2500, "bookk", {"entry": "e2", "book": "b1", "status": "ok"}),
        _m("2026-10-15", key, 300, "bookk", {"entry": "e3", "book": "b1", "status": "ok"}),
    ]
    db.put_metrics(conn, rows, extractor_version=1)
    all_dims = {"entry": "*", "book": "*", "status": "*", "store": "*"}
    monthly = _config(
        {
            "bookk": {
                "trends": [
                    {
                        "label": "월 수익",
                        "agg": "monthly_sum",
                        "kind": "bars",
                        "sources": [{"site": "bookk", "key": key, "dims": all_dims}],
                    }
                ]
            }
        }
    )
    option = _config(
        {
            "bookk": {
                "trends": [
                    {
                        "label": "월 추이",
                        "agg": "month",
                        "kind": "bars",
                        "options": [{"label": "수익", "key": key, "dims": all_dims, "unit": "원"}],
                    }
                ]
            }
        }
    )
    view = compute.view
    expected = view(conn, paths, monthly, OPTION_SITES, TODAY, "bookk", 30)["trends"][0]["current"]
    got_trend = view(conn, paths, option, OPTION_SITES, TODAY, "bookk", 30)["trends"][0]
    got = got_trend["options"][0]["current"]
    assert got == expected
    assert ["2026-11", 3500] in got
