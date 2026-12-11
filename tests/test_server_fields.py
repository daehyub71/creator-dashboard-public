"""대시보드 필드 설정 검증(server/fields.py) 테스트 — F5 · DESIGN §1 · §4."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from collector.registry import discover
from server.fields import (
    DASHBOARD_PATH,
    FieldConfigError,
    load_config,
    parse_config,
)

SITE_IDS = frozenset(
    {"youtube", "instagram", "wikidocs", "naver_blog", "adpost", "jakkawa", "bookk"}
)


def _base() -> dict[str, Any]:
    """검사 통과하는 최소 설정. 테스트마다 복사해서 고친다."""
    return {
        "overview": {
            "cards": [
                {
                    "label": "유튜브 조회수",
                    "site": "youtube",
                    "key": "channel.youtube.views",
                    "agg": "sum_daily",
                    "format": "int",
                }
            ]
        },
        "sites": {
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
        },
    }


def _problems(data: dict[str, Any], site_ids: frozenset[str] = SITE_IDS) -> list[str]:
    """설정을 검사해 문제 목록을 돌려준다. 통과하면 빈 목록."""
    try:
        parse_config(data, site_ids)
    except FieldConfigError as exc:
        return list(exc.problems)
    return []


def test_fields_real_config_validates_against_registered_sites() -> None:
    """실제 config/dashboard.json 이 등록된 사이트 전부에 대해 검증을 통과한다."""
    site_ids = frozenset(site.id for site in discover())
    config = load_config(DASHBOARD_PATH, site_ids)
    assert set(config.sites) == set(site_ids)


def test_fields_real_config_fills_every_site_cards() -> None:
    """DESIGN §1 의 다섯 칸 중 카드는 모든 사이트에 있다."""
    site_ids = frozenset(site.id for site in discover())
    config = load_config(DASHBOARD_PATH, site_ids)
    for site_id in site_ids:
        assert config.sites[site_id].cards, site_id
    assert config.overview.cards


def test_fields_minimal_config_is_accepted() -> None:
    assert _problems(_base()) == []


def test_fields_unknown_agg_is_reported() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["agg"] = "bogus"
    problems = _problems(data)
    assert any("agg" in problem and "bogus" in problem for problem in problems)


def test_fields_unknown_format_is_reported() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["format"] = "money"
    assert any("format" in problem for problem in _problems(data))


def test_fields_empty_key_is_reported() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["key"] = "  "
    assert any("key" in problem for problem in _problems(data))


def test_fields_unknown_element_key_is_reported_as_typo() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["aggr"] = "latest"
    assert any("aggr" in problem for problem in _problems(data))


def test_fields_unknown_site_id_in_sites_block_is_reported() -> None:
    data = _base()
    data["sites"]["nosuch"] = {}
    assert any("nosuch" in problem for problem in _problems(data))


def test_fields_overview_card_requires_known_site() -> None:
    data = _base()
    del data["overview"]["cards"][0]["site"]
    assert any("site" in problem for problem in _problems(data))
    data = _base()
    data["overview"]["cards"][0]["site"] = "nosuch"
    assert any("nosuch" in problem for problem in _problems(data))


def test_fields_site_tab_rejects_other_site() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["site"] = "bookk"
    assert any("다른 사이트" in problem for problem in _problems(data))


def test_fields_top_level_must_have_overview() -> None:
    data = _base()
    del data["overview"]
    assert any("overview" in problem for problem in _problems(data))


def test_fields_unknown_top_level_key_is_reported() -> None:
    data = _base()
    data["extra"] = {}
    assert any("extra" in problem for problem in _problems(data))


def test_fields_mean_across_is_rejected_for_daily_aggs() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["across"] = "mean"
    assert any("across" in problem for problem in _problems(data))


def test_fields_across_mean_allowed_for_latest_window() -> None:
    data = _base()
    card = data["sites"]["youtube"]["cards"][0]
    card.update({"agg": "latest_window", "across": "mean", "format": "pct"})
    assert _problems(data) == []


def test_fields_dims_must_be_string_pairs() -> None:
    data = _base()
    data["sites"]["youtube"]["cards"][0]["dims"] = {"book": 3}
    assert any("dims" in problem for problem in _problems(data))


def test_fields_breakdown_adds_axis_wildcard() -> None:
    data = _base()
    data["sites"]["youtube"]["breakdowns"] = [
        {
            "label": "유입",
            "key": "channel.youtube.traffic_views",
            "axis": "source",
            "agg": "latest_window",
            "format": "int",
            "dims": {"book": "*"},
        }
    ]
    config = load_config_from_dict(data)
    breakdown = config.sites["youtube"].breakdowns[0]
    assert breakdown.axis == "source"
    assert breakdown.dims == {"book": "*", "source": "*"}


def test_fields_breakdown_rejects_axis_already_in_dims() -> None:
    data = _base()
    data["sites"]["youtube"]["breakdowns"] = [
        {
            "label": "유입",
            "key": "channel.youtube.traffic_views",
            "axis": "source",
            "agg": "latest_window",
            "format": "int",
            "dims": {"source": "x"},
        }
    ]
    assert any("axis" in problem or "source" in problem for problem in _problems(data))


def test_fields_table_column_adds_axis_wildcard_and_defaults_align() -> None:
    data = _base()
    data["sites"]["youtube"]["tables"] = [
        {
            "label": "영상별",
            "axis": "video",
            "name_key": "channel.youtube.video_title",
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
    table = load_config_from_dict(data).sites["youtube"].tables[0]
    assert table.columns[0].dims == {"video": "*"}
    assert table.columns[0].align == "right"
    assert table.limit == 10


def test_fields_table_spark_column_needs_no_agg() -> None:
    data = _base()
    data["sites"]["youtube"]["tables"] = [
        {
            "label": "영상별",
            "axis": "video",
            "columns": [{"label": "추이", "kind": "spark", "key": "channel.youtube.video_views"}],
        }
    ]
    assert _problems(data) == []


def test_fields_breakdown_top_out_of_range_is_reported() -> None:
    data = _base()
    data["sites"]["youtube"]["breakdowns"] = [
        {
            "label": "유입",
            "key": "channel.youtube.traffic_views",
            "axis": "source",
            "agg": "latest_window",
            "format": "int",
            "top": 0,
        }
    ]
    assert any("top" in problem for problem in _problems(data))


def test_fields_trend_agg_limited_to_daily_and_month() -> None:
    data = _base()
    data["sites"]["youtube"]["trends"] = [
        {"label": "조회수", "key": "channel.youtube.views", "agg": "latest"}
    ]
    assert any("agg" in problem for problem in _problems(data))


def test_fields_trend_kind_defaults_to_line() -> None:
    data = _base()
    data["sites"]["youtube"]["trends"] = [
        {"label": "조회수", "key": "channel.youtube.views", "agg": "sum_daily", "unit": "회"}
    ]
    trend = load_config_from_dict(data).sites["youtube"].trends[0]
    assert trend.kind == "line"
    assert trend.unit == "회"


def test_fields_keys_collects_every_key_used_by_tab() -> None:
    data = _base()
    data["sites"]["youtube"]["tables"] = [
        {
            "label": "영상별",
            "axis": "video",
            "name_key": "channel.youtube.video_title",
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
    keys = load_config_from_dict(data).sites["youtube"].keys()
    assert keys == {
        "channel.youtube.views",
        "channel.youtube.video_title",
        "channel.youtube.window_video_views",
    }


def test_fields_bad_json_file_is_reported_without_content(tmp_path: Path) -> None:
    target = tmp_path / "dashboard.json"
    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(FieldConfigError) as info:
        load_config(target, SITE_IDS)
    assert any("JSON" in problem for problem in info.value.problems)


def test_fields_load_config_reads_file(tmp_path: Path) -> None:
    target = tmp_path / "dashboard.json"
    target.write_text(json.dumps(_base(), ensure_ascii=False), encoding="utf-8")
    config = load_config(target, SITE_IDS)
    assert config.raw["overview"]["cards"][0]["site"] == "youtube"


def test_fields_problems_are_collected_all_at_once() -> None:
    data = copy.deepcopy(_base())
    data["sites"]["youtube"]["cards"][0]["agg"] = "bogus"
    data["sites"]["youtube"]["cards"][0]["format"] = "money"
    assert len(_problems(data)) >= 2


def load_config_from_dict(data: dict[str, Any]) -> Any:
    """사전으로 만든 설정을 파싱한다(테스트 보조)."""
    return parse_config(data, SITE_IDS)


def test_fields_empty_zero_only_for_sum_daily_cards() -> None:
    data = _base()
    data["overview"]["cards"][0]["empty"] = "zero"
    data["overview"]["cards"][0]["agg"] = "latest"
    with pytest.raises(FieldConfigError, match="empty"):
        load_config_from_dict(data)

    data = _base()
    data["overview"]["cards"][0]["empty"] = "blank"
    with pytest.raises(FieldConfigError, match="empty"):
        load_config_from_dict(data)

    data = _base()
    data["overview"]["cards"][0]["empty"] = "zero"
    config = load_config_from_dict(data)
    assert config.overview.cards[0].empty == "zero"
    assert load_config_from_dict(_base()).overview.cards[0].empty == "dash"


def _sources_trend() -> dict[str, Any]:
    """전체 요약에 넣는 월 수입 합계 한 줄(출처 둘)."""
    return {
        "label": "월 수입 합계",
        "agg": "monthly_sum",
        "kind": "bars",
        "months": 6,
        "sources": [
            {"site": "adpost", "key": "sales.adpost.revenue_krw", "dims": {"media": "*"}},
            {"site": "jakkawa", "key": "sales.jakkawa.settlement_krw", "dims": {"book": "*"}},
        ],
    }


def test_fields_monthly_sum_trend_parses_sources_on_overview() -> None:
    data = _base()
    data["overview"]["trends"] = [_sources_trend()]
    trend = load_config_from_dict(data).overview.trends[0]
    assert trend.agg == "monthly_sum"
    assert trend.months == 6
    assert [source.site for source in trend.sources] == ["adpost", "jakkawa"]
    assert trend.sources[0].dims == {"media": "*"}


def test_fields_monthly_sum_needs_sources_and_overview_only() -> None:
    data = _base()
    bad = _sources_trend()
    del bad["sources"]
    data["overview"]["trends"] = [bad]
    with pytest.raises(FieldConfigError, match="sources"):
        load_config_from_dict(data)

    data = _base()
    data["sites"]["youtube"]["trends"] = [_sources_trend()]
    with pytest.raises(FieldConfigError, match="다른 사이트"):
        load_config_from_dict(data)


def test_fields_monthly_sum_allowed_on_site_tab_with_same_site_only() -> None:
    """사이트 탭에서도 monthly_sum + sources 를 허용하되, 출처 site 는 그 탭의 사이트만."""
    data = _base()
    own = {
        "label": "월 수익",
        "kind": "bars",
        "agg": "monthly_sum",
        "months": 6,
        "unit": "원",
        "sources": [{"site": "youtube", "key": "sales.youtube.revenue_krw", "dims": {"x": "*"}}],
    }
    data["sites"]["youtube"]["trends"] = [own]
    trend = load_config_from_dict(data).sites["youtube"].trends[0]
    assert trend.agg == "monthly_sum"
    assert [source.site for source in trend.sources] == ["youtube"]

    data["sites"]["youtube"]["trends"][0]["sources"][0]["site"] = "bookk"
    with pytest.raises(FieldConfigError, match="다른 사이트"):
        load_config_from_dict(data)


def test_fields_site_tab_monthly_sum_still_needs_sources() -> None:
    data = _base()
    bad = {"label": "월 수익", "agg": "monthly_sum", "kind": "bars"}
    data["sites"]["youtube"]["trends"] = [bad]
    with pytest.raises(FieldConfigError, match="sources"):
        load_config_from_dict(data)


def test_fields_breakdown_labels_map_code_to_display_name() -> None:
    """구성 막대의 labels(코드 → 표시 이름)는 선택 키이고, 문자열 쌍만 받는다."""
    data = _base()
    breakdown = {
        "label": "유입 경로",
        "key": "channel.youtube.traffic_views",
        "axis": "source",
        "agg": "latest_window",
        "format": "int",
        "labels": {"SHORTS": "쇼츠 피드", "YT_SEARCH": "유튜브 검색"},
    }
    data["sites"]["youtube"]["breakdowns"] = [breakdown]
    parsed = load_config_from_dict(data).sites["youtube"].breakdowns[0]
    assert parsed.labels == {"SHORTS": "쇼츠 피드", "YT_SEARCH": "유튜브 검색"}

    data["sites"]["youtube"]["breakdowns"][0]["labels"] = {"SHORTS": 1}
    with pytest.raises(FieldConfigError, match="labels"):
        load_config_from_dict(data)

    data["sites"]["youtube"]["breakdowns"][0]["labels"] = ["SHORTS"]
    with pytest.raises(FieldConfigError, match="labels"):
        load_config_from_dict(data)


def test_fields_breakdown_labels_default_empty() -> None:
    data = _base()
    data["sites"]["youtube"]["breakdowns"] = [
        {"label": "x", "key": "channel.youtube.traffic_views", "axis": "source",
         "agg": "latest_window", "format": "int"}
    ]
    assert load_config_from_dict(data).sites["youtube"].breakdowns[0].labels == {}


def test_fields_table_labels_accepted_for_same_axis() -> None:
    """표 열도 같은 axis 면 labels 를 쓸 수 있다(이번에는 구성 막대만 필수)."""
    data = _base()
    data["sites"]["youtube"]["tables"] = [
        {
            "label": "유입 표",
            "axis": "source",
            "labels": {"SHORTS": "쇼츠 피드"},
            "columns": [
                {"label": "조회", "key": "channel.youtube.traffic_views", "agg": "latest_window",
                 "format": "int"}
            ],
        }
    ]
    table = load_config_from_dict(data).sites["youtube"].tables[0]
    assert table.labels == {"SHORTS": "쇼츠 피드"}


def test_fields_sources_only_with_monthly_sum_and_known_sites() -> None:
    data = _base()
    data["sites"]["youtube"]["trends"] = [
        {"label": "x", "key": "channel.youtube.views", "agg": "sum_daily", "sources": []}
    ]
    with pytest.raises(FieldConfigError, match="monthly_sum"):
        load_config_from_dict(data)

    data = _base()
    trend = _sources_trend()
    trend["sources"][0]["site"] = "nosuch"
    data["overview"]["trends"] = [trend]
    with pytest.raises(FieldConfigError, match="알 수 없는 사이트"):
        load_config_from_dict(data)


def test_fields_sources_breakdown_parses_and_keys_include_sources() -> None:
    data = _base()
    data["overview"]["breakdowns"] = [
        {"label": "수입 출처", "sources": _sources_trend()["sources"], "top": 3}
    ]
    config = load_config_from_dict(data)
    breakdown = config.overview.breakdowns[0]
    assert breakdown.sources[1].key == "sales.jakkawa.settlement_krw"
    assert breakdown.top == 3
    assert {"sales.adpost.revenue_krw", "sales.jakkawa.settlement_krw"} <= config.overview.keys()

    data["sites"]["youtube"]["breakdowns"] = [
        {"label": "수입 출처", "sources": _sources_trend()["sources"]}
    ]
    with pytest.raises(FieldConfigError, match="overview|전체 요약|sources"):
        load_config_from_dict(data)


# ---------- 최근 소식(news) — overview 전용 ----------

NEWS_RULES: list[dict[str, Any]] = [
    {"type": "runs"},
    {
        "type": "new_rows",
        "site": "bookk",
        "key": "sales.bookk.units",
        "dims": {"entry": "*", "book": "*", "status": "*", "store": "*"},
        "label": "부크크 판매",
        "name_dim": "book",
    },
    {
        "type": "delta",
        "site": "instagram",
        "key": "channel.instagram.media_count",
        "label": "인스타그램 게시물",
        "unit": "개",
    },
    {
        "type": "delta",
        "site": "jakkawa",
        "key": "sales.jakkawa.cumulative_krw",
        "label": "작가와 누적 판매",
        "format": "won",
    },
    {
        "type": "threshold",
        "site": "youtube",
        "key": "channel.youtube.video_views",
        "axis": "video",
        "name_key": "channel.youtube.video_title",
        "thresholds": [1000, 10000, 100000],
        "label": "유튜브 영상 조회수",
    },
]


def _with_news(news: Any) -> dict[str, Any]:
    """기본 설정의 overview 에 news 를 넣는다."""
    data = _base()
    data["overview"]["news"] = news
    return data


def test_fields_news_example_config_parses() -> None:
    config = parse_config(_with_news({"days": 14, "limit": 8, "rules": NEWS_RULES}), SITE_IDS)
    news = config.overview.news
    assert news is not None
    assert (news.days, news.limit) == (14, 8)
    assert [rule.kind for rule in news.rules] == ["runs", "new_rows", "delta", "delta", "threshold"]
    assert news.rules[1].name_dim == "book"
    threshold = news.rules[4]
    assert threshold.thresholds == (1000.0, 10000.0, 100000.0)
    assert threshold.dims == {"video": "*"}
    assert threshold.name_key == "channel.youtube.video_title"


def test_fields_news_keys_are_part_of_overview_keys() -> None:
    config = parse_config(_with_news({"days": 14, "limit": 8, "rules": NEWS_RULES}), SITE_IDS)
    assert {
        "sales.bookk.units",
        "channel.instagram.media_count",
        "channel.youtube.video_views",
        "channel.youtube.video_title",
    } <= config.overview.keys()


def test_fields_news_absent_means_none() -> None:
    config = parse_config(_base(), SITE_IDS)
    assert config.overview.news is None


@pytest.mark.parametrize(
    ("news", "fragment"),
    [
        ({"days": 0, "limit": 8, "rules": []}, "days"),
        ({"days": 14, "limit": 51, "rules": []}, "limit"),
        ({"days": 14, "limit": 8, "rules": [{"type": "rumor"}]}, "type 값이 허용 목록에 없음"),
        (
            {"days": 14, "limit": 8, "rules": [{"type": "runs", "site": "bookk"}]},
            "알 수 없는 키 site",
        ),
        (
            {
                "days": 14,
                "limit": 8,
                "rules": [{"type": "delta", "site": "nowhere", "key": "k", "label": "x"}],
            },
            "알 수 없는 사이트 id",
        ),
        (
            {"days": 14, "limit": 8, "rules": [{"type": "delta", "site": "youtube", "key": "k"}]},
            "label 없음",
        ),
        (
            {
                "days": 14,
                "limit": 8,
                "rules": [
                    {
                        "type": "threshold",
                        "site": "youtube",
                        "key": "k",
                        "axis": "video",
                        "label": "x",
                        "thresholds": [10, 5],
                    }
                ],
            },
            "thresholds",
        ),
        (
            {
                "days": 14,
                "limit": 8,
                "rules": [
                    {
                        "type": "threshold",
                        "site": "youtube",
                        "key": "k",
                        "axis": "video",
                        "label": "x",
                        "thresholds": [],
                    }
                ],
            },
            "thresholds",
        ),
        (
            {
                "days": 14,
                "limit": 8,
                "rules": [
                    {
                        "type": "threshold",
                        "site": "youtube",
                        "key": "k",
                        "label": "x",
                        "thresholds": [1],
                    }
                ],
            },
            "axis 없음",
        ),
    ],
)
def test_fields_news_invalid_config_reports_problem(news: dict[str, Any], fragment: str) -> None:
    with pytest.raises(FieldConfigError) as excinfo:
        parse_config(_with_news(news), SITE_IDS)
    assert any(fragment in problem for problem in excinfo.value.problems)


def test_fields_news_only_allowed_on_overview() -> None:
    data = _base()
    data["sites"] = {"youtube": {"news": {"days": 14, "limit": 8, "rules": []}}}
    with pytest.raises(FieldConfigError) as excinfo:
        parse_config(data, SITE_IDS)
    assert any("news" in problem and "전체 요약" in problem for problem in excinfo.value.problems)


def test_fields_table_text_column_needs_no_agg() -> None:
    """글자 열(kind text)은 agg · format 없이 key 만 있으면 된다."""
    data = _base()
    data["sites"]["youtube"]["tables"] = [
        {
            "label": "영상별",
            "axis": "video",
            "columns": [
                {"label": "게시일", "kind": "text", "key": "channel.youtube.video_published"}
            ],
        }
    ]
    assert _problems(data) == []


def _options_trend() -> dict[str, Any]:
    """선택 지표(options) 추이 한 줄 — 사이트 탭 안에서 쓴다."""
    return {
        "label": "방문 추이",
        "agg": "sum_daily",
        "options": [
            {"label": "조회수", "key": "channel.youtube.views", "unit": "회"},
            {"label": "순방문자", "key": "channel.youtube.uv", "dims": {"book": "*"}, "unit": "명"},
        ],
    }


def test_fields_trend_options_parse_on_site_tab_without_key() -> None:
    data = _base()
    data["sites"]["youtube"]["trends"] = [_options_trend()]
    trend = load_config_from_dict(data).sites["youtube"].trends[0]
    assert trend.site == "youtube"
    assert trend.key == ""
    assert [option.label for option in trend.options] == ["조회수", "순방문자"]
    assert trend.options[1].dims == {"book": "*"}
    assert trend.options[1].unit == "명"


def test_fields_trend_options_agg_limited_to_daily_or_month() -> None:
    data = _base()
    bad = _options_trend()
    bad["agg"] = "monthly_sum"
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("agg" in problem for problem in _problems(data))


def test_fields_trend_options_accepts_month_bars_with_months() -> None:
    data = _base()
    ok = _options_trend()
    ok["agg"] = "month"
    ok["kind"] = "bars"
    ok["months"] = 3
    data["sites"]["youtube"]["trends"] = [ok]
    assert _problems(data) == []
    trend = load_config_from_dict(data).sites["youtube"].trends[0]
    assert trend.agg == "month"
    assert trend.months == 3


def test_fields_trend_options_sources_still_rejected_with_month() -> None:
    data = _base()
    bad = _options_trend()
    bad["agg"] = "month"
    bad["sources"] = [{"site": "youtube", "key": "channel.youtube.views"}]
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("sources" in problem for problem in _problems(data))


def test_fields_trend_options_accepts_mean_daily() -> None:
    data = _base()
    ok = _options_trend()
    ok["agg"] = "mean_daily"
    data["sites"]["youtube"]["trends"] = [ok]
    assert _problems(data) == []


def test_fields_trend_options_need_label_and_key() -> None:
    data = _base()
    bad = _options_trend()
    del bad["options"][0]["key"]
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("options[0]" in problem and "key" in problem for problem in _problems(data))


def test_fields_trend_options_must_be_non_empty_list() -> None:
    data = _base()
    bad = _options_trend()
    bad["options"] = []
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("options" in problem for problem in _problems(data))


def test_fields_trend_options_reject_unknown_option_key() -> None:
    data = _base()
    bad = _options_trend()
    bad["options"][0]["colour"] = "red"
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("알 수 없는 키 colour" in problem for problem in _problems(data))


def test_fields_trend_options_top_level_key_is_rejected() -> None:
    data = _base()
    bad = _options_trend()
    bad["key"] = "channel.youtube.views"
    data["sites"]["youtube"]["trends"] = [bad]
    assert any("key" in problem for problem in _problems(data))


def test_fields_trend_options_overview_needs_site_per_trend() -> None:
    data = _base()
    data["overview"]["trends"] = [_options_trend()]
    assert any("site" in problem for problem in _problems(data))


def test_fields_trend_options_keys_are_collected_for_tab() -> None:
    data = _base()
    data["sites"]["youtube"]["trends"] = [_options_trend()]
    keys = load_config_from_dict(data).sites["youtube"].keys()
    assert {"channel.youtube.views", "channel.youtube.uv"} <= keys
