"""대시보드 필드 설정 읽기와 검증 — `config/dashboard.json` (F5 · DESIGN §1 · §4).

탭(overview · 사이트 id)마다 카드 · 추이 · 구성 · 표 칸에 지표 키를 넣는다.
코드는 설정을 읽기만 하므로 필드를 넣고 빼도 코드를 고치지 않는다.
잘못된 설정은 문제 목록 전부를 담아 `FieldConfigError` 로 알린다.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from collector.config import REPO_ROOT

DASHBOARD_PATH = REPO_ROOT / "config" / "dashboard.json"
OVERVIEW = "overview"
WILDCARD = "*"
DAYS_PLACEHOLDER = "{days}"
CARD_AGGS: tuple[str, ...] = ("sum_daily", "mean_daily", "latest", "latest_window", "month")
TREND_AGGS: tuple[str, ...] = ("sum_daily", "month", "monthly_sum")
MONTHLY_SUM = "monthly_sum"
EMPTY_MODES: tuple[str, ...] = ("dash", "zero")
TREND_MONTHS = 6
MONTHS_MAX = 24
DAILY_AGGS: tuple[str, ...] = ("sum_daily", "mean_daily")
ACROSS_MODES: tuple[str, ...] = ("sum", "mean")
FORMATS: tuple[str, ...] = ("int", "won", "pct", "duration", "signed_int")
TREND_KINDS: tuple[str, ...] = ("line", "bars")
DELTA_MODES: tuple[str, ...] = ("pct", "abs")
ALIGNS: tuple[str, ...] = ("left", "right")
COLUMN_KINDS: tuple[str, ...] = ("value", "spark", "text")
NEWS_RULE_KINDS: tuple[str, ...] = ("runs", "new_rows", "delta", "threshold")
NEWS_DAYS_DEFAULT = 14
NEWS_DAYS_MAX = 90
NEWS_LIMIT_DEFAULT = 8
NEWS_LIMIT_MAX = 50
TOP_DEFAULT = 5
TOP_MAX = 20
LIMIT_DEFAULT = 10
LIMIT_MAX = 50

_TOP_KEYS = {"overview", "sites"}
_TAB_KEYS = {"cards", "trends", "breakdowns", "tables", "news"}
_NEWS_KEYS = {"days", "limit", "rules"}
_NEWS_RULE_KEYS: dict[str, set[str]] = {
    "runs": {"type"},
    "new_rows": {"type", "site", "key", "dims", "label", "name_dim"},
    "delta": {"type", "site", "key", "label", "unit", "format"},
    "threshold": {"type", "site", "key", "axis", "name_key", "thresholds", "label"},
}
_METRIC_KEYS = {
    "label",
    "site",
    "key",
    "agg",
    "format",
    "dims",
    "across",
    "delta",
    "unit",
    "note",
    "empty",
}
_TREND_KEYS = {
    "label",
    "site",
    "key",
    "agg",
    "kind",
    "dims",
    "unit",
    "sources",
    "months",
    "options",
}
_TREND_OPTION_KEYS = {"label", "key", "dims", "unit"}
_SOURCE_KEYS = {"site", "key", "dims"}
_BREAKDOWN_SOURCE_KEYS = {"label", "sources", "format", "top", "note"}
_BREAKDOWN_KEYS = {
    "label",
    "site",
    "key",
    "axis",
    "agg",
    "format",
    "across",
    "dims",
    "top",
    "note",
    "labels",
}
_TABLE_KEYS = {
    "label",
    "site",
    "axis",
    "axis_label",
    "name_key",
    "limit",
    "note",
    "columns",
    "labels",
}
_VALUE_COLUMN_KEYS = {"label", "kind", "align", "key", "agg", "format", "across", "dims"}
_SPARK_COLUMN_KEYS = {"label", "kind", "align", "key", "dims"}


class FieldConfigError(ValueError):
    """대시보드 설정 오류. 문제 목록 전부를 `problems` 에 담는다."""

    def __init__(self, problems: Sequence[str]) -> None:
        """문제 목록을 받아 한 메시지로 묶는다."""
        super().__init__("대시보드 설정 오류: " + "; ".join(problems))
        self.problems: tuple[str, ...] = tuple(problems)


@dataclass(frozen=True)
class SourceSpec:
    """여러 출처 합계의 한 출처: 사이트 · 지표 키 · 차원 필터."""

    site: str
    key: str
    dims: dict[str, str]


@dataclass(frozen=True)
class MetricSpec:
    """카드 한 칸: 지표 키 하나를 기간 계산해 값과 직전 기간 비교를 낸다.

    `empty` 가 zero 면 기간 안 행이 없는 sum_daily 를 0 으로 보인다(건이 있을 때만 생기는 지표).
    """

    label: str
    site: str
    key: str
    agg: str
    format: str
    dims: dict[str, str]
    across: str
    delta: str
    unit: str
    note: str
    empty: str = "dash"


@dataclass(frozen=True)
class TrendOption:
    """추이 카드의 선택 지표 하나(전환 버튼 한 개): 라벨 · 지표 키 · 차원 · 단위."""

    label: str
    key: str
    dims: dict[str, str]
    unit: str


@dataclass(frozen=True)
class TrendSpec:
    """추이 한 줄: 일별(sum_daily) 또는 월별(month) 값 목록.

    `monthly_sum` 이면 `sources` 의 출처를 달마다 더한다(site · key 는 비어 있다).
    `options` 가 있으면 버튼으로 고르는 지표마다 일별 값(sum_daily · mean_daily)
    또는 달별 막대(month, months 로 달 수 조절)를 낸다(site 는 탭 사이트, key 는 비어 있다).
    """

    label: str
    site: str
    key: str
    agg: str
    kind: str
    dims: dict[str, str]
    unit: str
    months: int = TREND_MONTHS
    sources: tuple[SourceSpec, ...] = ()
    options: tuple[TrendOption, ...] = ()


@dataclass(frozen=True)
class BreakdownSpec:
    """구성 막대 목록: `axis` 차원 값마다 값을 내고 상위 `top` 개를 보인다."""

    label: str
    site: str
    key: str
    axis: str
    agg: str
    format: str
    across: str
    dims: dict[str, str]
    top: int
    note: str
    sources: tuple[SourceSpec, ...] = ()
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ColumnSpec:
    """표의 열: 값 열(agg · format), 추세선 열(spark), 글자 열(text — 날짜 등 글자 값)."""

    label: str
    kind: str
    align: str
    key: str
    agg: str
    format: str
    across: str
    dims: dict[str, str]


@dataclass(frozen=True)
class TableSpec:
    """항목 표: `axis` 차원을 행으로, 열마다 지표 키 하나."""

    label: str
    site: str
    axis: str
    axis_label: str
    name_key: str
    limit: int
    note: str
    columns: tuple[ColumnSpec, ...]
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class NewsRuleSpec:
    """최근 소식 규칙 하나. `kind` 에 따라 쓰는 칸이 다르다(빈 값은 안 쓰는 칸).

    runs 는 수집 실행 기록만 본다. new_rows · delta · threshold 는 지표 키 하나를 본다.
    """

    kind: str
    site: str
    key: str
    label: str
    dims: dict[str, str]
    unit: str
    format: str
    name_dim: str
    axis: str
    name_key: str
    thresholds: tuple[float, ...]


@dataclass(frozen=True)
class NewsSpec:
    """최근 소식 설정: 최근 `days` 일 안의 사건을 규칙 순서대로 모아 날짜순 `limit` 개."""

    days: int
    limit: int
    rules: tuple[NewsRuleSpec, ...]


@dataclass(frozen=True)
class TabSpec:
    """탭 하나의 칸 묶음. 비어 있는 칸은 빈 목록. `news` 는 전체 요약에만 있다."""

    cards: tuple[MetricSpec, ...] = ()
    trends: tuple[TrendSpec, ...] = ()
    breakdowns: tuple[BreakdownSpec, ...] = ()
    tables: tuple[TableSpec, ...] = ()
    news: NewsSpec | None = None

    def keys(self) -> set[str]:
        """이 탭이 쓰는 지표 키 전부(이름 열 · 출처 키 · 소식 규칙 키 포함)."""
        found: set[str] = set()
        found.update(card.key for card in self.cards)
        for trend in self.trends:
            if trend.key:
                found.add(trend.key)
            found.update(source.key for source in trend.sources)
            found.update(option.key for option in trend.options)
        for item in self.breakdowns:
            if item.key:
                found.add(item.key)
            found.update(source.key for source in item.sources)
        for table in self.tables:
            if table.name_key:
                found.add(table.name_key)
            found.update(column.key for column in table.columns)
        if self.news is not None:
            for rule in self.news.rules:
                found.update(name for name in (rule.key, rule.name_key) if name)
        return found


@dataclass(frozen=True)
class DashboardConfig:
    """검증을 통과한 대시보드 설정. `raw` 는 원문 사전(/api/fields 가 그대로 낸다)."""

    overview: TabSpec
    sites: dict[str, TabSpec]
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def tab(self, tab_id: str) -> TabSpec:
        """탭 id 의 칸 묶음. 설정에 없는 사이트는 빈 탭."""
        if tab_id == OVERVIEW:
            return self.overview
        return self.sites.get(tab_id, TabSpec())


def _text(
    obj: Mapping[str, Any], key: str, where: str, problems: list[str], *, default: str | None = None
) -> str:
    """비어 있지 않은 문자열. `default` 가 None 이면 필수다."""
    if key not in obj:
        if default is None:
            problems.append(f"{where}: {key} 없음")
            return ""
        return default
    value = obj[key]
    if isinstance(value, str) and value.strip():
        return value
    problems.append(f"{where}: {key} 는 비어 있지 않은 문자열이어야 함")
    return ""


def _optional_text(obj: Mapping[str, Any], key: str, where: str, problems: list[str]) -> str:
    """빈 문자열을 허용하는 선택 문자열. 없으면 빈 문자열."""
    if key not in obj:
        return ""
    value = obj[key]
    if isinstance(value, str):
        return value
    problems.append(f"{where}: {key} 는 문자열이어야 함")
    return ""


def _choice(
    obj: Mapping[str, Any],
    key: str,
    allowed: Collection[str],
    where: str,
    problems: list[str],
    *,
    default: str | None = None,
) -> str:
    """허용 목록 안의 문자열. 없으면 `default`(None 이면 필수)."""
    value = _text(obj, key, where, problems, default=default)
    if key in obj and value and value not in allowed:
        problems.append(f"{where}: {key} 값이 허용 목록에 없음: {value}")
    return value


def _int(
    obj: Mapping[str, Any],
    key: str,
    where: str,
    problems: list[str],
    *,
    default: int,
    low: int,
    high: int,
) -> int:
    """범위 안의 정수. 없으면 기본값."""
    if key not in obj:
        return default
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        problems.append(f"{where}: {key} 는 {low}~{high} 사이의 정수여야 함")
        return default
    return value


def _dims(obj: Mapping[str, Any], where: str, problems: list[str]) -> dict[str, str]:
    """차원 필터 사전. 값 `*` 는 그 차원의 모든 값(합)을 뜻한다."""
    raw = obj.get("dims", {})
    if not isinstance(raw, Mapping):
        problems.append(f"{where}: dims 는 객체여야 함")
        return {}
    out: dict[str, str] = {}
    for name, value in raw.items():
        if not (isinstance(name, str) and name and isinstance(value, str) and value):
            problems.append(f"{where}: dims 는 문자열 쌍이어야 함")
            continue
        out[name] = value
    return out


def _check_unknown(
    obj: Mapping[str, Any], allowed: Collection[str], where: str, problems: list[str]
) -> None:
    """허용되지 않은 키를 찾는다(오타 검출)."""
    for name in obj:
        if name not in allowed:
            problems.append(f"{where}: 알 수 없는 키 {name}")


def _check_across(agg: str, across: str, where: str, problems: list[str]) -> None:
    """across=mean 은 일별 합 계열에는 쓸 수 없다."""
    if across == "mean" and agg in DAILY_AGGS:
        problems.append(f"{where}: across mean 은 latest · latest_window · month 에만 쓸 수 있음")


def _site_for(
    obj: Mapping[str, Any], tab_id: str, where: str, site_ids: Collection[str], problems: list[str]
) -> str:
    """요소가 가리키는 사이트. overview 는 site 필수, 사이트 탭은 탭 id 와 같아야 한다."""
    if tab_id == OVERVIEW:
        site = _text(obj, "site", where, problems)
        if site and site not in site_ids:
            problems.append(f"{where}: 알 수 없는 사이트 id: {site}")
        return site
    if "site" in obj and obj["site"] != tab_id:
        problems.append(f"{where}: {tab_id} 탭 안에서는 다른 사이트 지표를 넣을 수 없음")
    return tab_id


def _parse_metric(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> MetricSpec:
    """카드 한 칸을 읽는다."""
    _check_unknown(obj, _METRIC_KEYS, where, problems)
    label = _text(obj, "label", where, problems)
    site = _site_for(obj, tab_id, where, site_ids, problems)
    key = _text(obj, "key", where, problems)
    agg = _choice(obj, "agg", CARD_AGGS, where, problems)
    fmt = _choice(obj, "format", FORMATS, where, problems)
    across = _choice(obj, "across", ACROSS_MODES, where, problems, default="sum")
    delta = _choice(obj, "delta", DELTA_MODES, where, problems, default="pct")
    empty = _choice(obj, "empty", EMPTY_MODES, where, problems, default="dash")
    if empty == "zero" and agg != "sum_daily":
        problems.append(f"{where}: empty zero 는 sum_daily 카드에만 쓸 수 있음")
    _check_across(agg, across, where, problems)
    return MetricSpec(
        label=label,
        site=site,
        key=key,
        agg=agg,
        format=fmt,
        dims=_dims(obj, where, problems),
        across=across,
        delta=delta,
        unit=_optional_text(obj, "unit", where, problems),
        note=_optional_text(obj, "note", where, problems),
        empty=empty,
    )


def _parse_sources(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> tuple[SourceSpec, ...]:
    """여러 출처 목록. 전체 요약은 어떤 사이트든, 사이트 탭은 그 탭의 사이트만 가리킨다."""
    raw = obj.get("sources")
    if not isinstance(raw, list) or not raw:
        problems.append(f"{where}: sources 는 한 개 이상의 목록이어야 함")
        return ()
    sources: list[SourceSpec] = []
    for index, item in enumerate(raw):
        item_where = f"{where}.sources[{index}]"
        if not isinstance(item, Mapping):
            problems.append(f"{item_where}: 객체여야 함")
            continue
        _check_unknown(item, _SOURCE_KEYS, item_where, problems)
        sources.append(
            SourceSpec(
                site=_site_for(item, tab_id, item_where, site_ids, problems),
                key=_text(item, "key", item_where, problems),
                dims=_dims(item, item_where, problems),
            )
        )
    return tuple(sources)


def _parse_trend_options(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> TrendSpec:
    """선택 지표 추이를 읽는다. 일별 합 · 평균 · 달별만 쓰고, 지표 키는 option 마다 적는다."""
    agg = _choice(obj, "agg", (*DAILY_AGGS, "month"), where, problems)
    kind = _choice(obj, "kind", TREND_KINDS, where, problems, default="line")
    unit = _optional_text(obj, "unit", where, problems)
    if "sources" in obj:
        problems.append(f"{where}: sources 는 options 와 함께 쓸 수 없음")
    months = TREND_MONTHS
    if "months" in obj:
        if agg != "month":
            problems.append(f"{where}: months 는 agg month 일 때만 쓸 수 있음")
        else:
            months = _int(
                obj, "months", where, problems, default=TREND_MONTHS, low=1, high=MONTHS_MAX
            )
    if "key" in obj:
        problems.append(f"{where}: options 가 있으면 key 는 각 option 에 쓴다")
    site = _site_for(obj, tab_id, where, site_ids, problems)
    options: list[TrendOption] = []
    raw = obj.get("options")
    if not isinstance(raw, list) or not raw:
        problems.append(f"{where}: options 는 비어 있지 않은 목록이어야 함")
        raw = []
    for index, item in enumerate(raw):
        item_where = f"{where}.options[{index}]"
        if not isinstance(item, Mapping):
            problems.append(f"{item_where}: 객체여야 함")
            continue
        _check_unknown(item, _TREND_OPTION_KEYS, item_where, problems)
        options.append(
            TrendOption(
                label=_text(item, "label", item_where, problems),
                key=_text(item, "key", item_where, problems),
                dims=_dims(item, item_where, problems),
                unit=_optional_text(item, "unit", item_where, problems) or unit,
            )
        )
    return TrendSpec(
        label=_text(obj, "label", where, problems),
        site=site,
        key="",
        agg=agg,
        kind=kind,
        dims={},
        unit=unit,
        months=months,
        options=tuple(options),
    )


def _parse_trend(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> TrendSpec:
    """추이 한 줄을 읽는다. monthly_sum 은 sources 를 달마다 더한다."""
    _check_unknown(obj, _TREND_KEYS, where, problems)
    if "options" in obj:
        return _parse_trend_options(obj, where, tab_id, site_ids, problems)
    agg = _choice(obj, "agg", TREND_AGGS, where, problems)
    kind = _choice(obj, "kind", TREND_KINDS, where, problems, default="line")
    if agg == MONTHLY_SUM:
        return TrendSpec(
            label=_text(obj, "label", where, problems),
            site="",
            key="",
            agg=agg,
            kind=kind,
            dims={},
            unit=_optional_text(obj, "unit", where, problems),
            months=_int(
                obj, "months", where, problems, default=TREND_MONTHS, low=1, high=MONTHS_MAX
            ),
            sources=_parse_sources(obj, where, tab_id, site_ids, problems),
        )
    if "sources" in obj or "months" in obj:
        problems.append(f"{where}: sources · months 는 monthly_sum 에만 쓸 수 있음")
    return TrendSpec(
        label=_text(obj, "label", where, problems),
        site=_site_for(obj, tab_id, where, site_ids, problems),
        key=_text(obj, "key", where, problems),
        agg=agg,
        kind=kind,
        dims=_dims(obj, where, problems),
        unit=_optional_text(obj, "unit", where, problems),
    )


def _labels(obj: Mapping[str, Any], where: str, problems: list[str]) -> dict[str, str]:
    """표시 이름 사전(코드 → 이름). 없으면 빈 사전, 있으면 문자열 쌍만 받는다."""
    if "labels" not in obj:
        return {}
    raw = obj["labels"]
    if not isinstance(raw, Mapping):
        problems.append(f"{where}: labels 는 객체여야 함")
        return {}
    out: dict[str, str] = {}
    for code, name in raw.items():
        if not (isinstance(code, str) and code and isinstance(name, str) and name.strip()):
            problems.append(f"{where}: labels 는 문자열 쌍이어야 함")
            continue
        out[code] = name
    return out


def _axis_dims(dims: dict[str, str], axis: str, where: str, problems: list[str]) -> dict[str, str]:
    """축 차원을 `*` 로 더한다. 이미 들어 있으면 문제."""
    if not axis:
        return dims
    if axis in dims:
        problems.append(f"{where}: axis({axis})는 dims 에 넣지 않는다 — 자동으로 묶는다")
        return dims
    return {**dims, axis: WILDCARD}


def _parse_breakdown(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> BreakdownSpec:
    """구성 막대 목록 하나를 읽는다. `sources` 가 있으면 출처별 합계 목록이다."""
    if "sources" in obj:
        return _parse_source_breakdown(obj, where, tab_id, site_ids, problems)
    _check_unknown(obj, _BREAKDOWN_KEYS, where, problems)
    axis = _text(obj, "axis", where, problems)
    agg = _choice(obj, "agg", CARD_AGGS, where, problems)
    across = _choice(obj, "across", ACROSS_MODES, where, problems, default="sum")
    _check_across(agg, across, where, problems)
    dims = _axis_dims(_dims(obj, where, problems), axis, where, problems)
    return BreakdownSpec(
        label=_text(obj, "label", where, problems),
        site=_site_for(obj, tab_id, where, site_ids, problems),
        key=_text(obj, "key", where, problems),
        axis=axis,
        agg=agg,
        format=_choice(obj, "format", FORMATS, where, problems),
        across=across,
        dims=dims,
        top=_int(obj, "top", where, problems, default=TOP_DEFAULT, low=1, high=TOP_MAX),
        note=_optional_text(obj, "note", where, problems),
        labels=_labels(obj, where, problems),
    )


def _parse_source_breakdown(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> BreakdownSpec:
    """출처별 합계 구성 목록: 최근 완결 달 하나의 출처마다 값 하나. 전체 요약에서만 쓴다."""
    _check_unknown(obj, _BREAKDOWN_SOURCE_KEYS, where, problems)
    if tab_id != OVERVIEW:
        problems.append(f"{where}: 출처별 구성 목록(sources)은 전체 요약에서만 쓸 수 있음")
    return BreakdownSpec(
        label=_text(obj, "label", where, problems),
        site="",
        key="",
        axis="",
        agg="",
        format=_choice(obj, "format", FORMATS, where, problems, default="won"),
        across="sum",
        dims={},
        top=_int(obj, "top", where, problems, default=TOP_DEFAULT, low=1, high=TOP_MAX),
        note=_optional_text(obj, "note", where, problems),
        sources=_parse_sources(obj, where, tab_id, site_ids, problems),
    )


def _parse_column(obj: Mapping[str, Any], where: str, axis: str, problems: list[str]) -> ColumnSpec:
    """표 열 하나를 읽는다. 추세선 열은 agg · format 을 받지 않는다."""
    kind = _choice(obj, "kind", COLUMN_KINDS, where, problems, default="value")
    if kind in ("spark", "text"):
        _check_unknown(obj, _SPARK_COLUMN_KEYS, where, problems)
        align = _choice(obj, "align", ALIGNS, where, problems, default="left")
        agg = ""
        fmt = ""
        across = "sum"
    else:
        _check_unknown(obj, _VALUE_COLUMN_KEYS, where, problems)
        align = _choice(obj, "align", ALIGNS, where, problems, default="right")
        agg = _choice(obj, "agg", CARD_AGGS, where, problems)
        fmt = _choice(obj, "format", FORMATS, where, problems)
        across = _choice(obj, "across", ACROSS_MODES, where, problems, default="sum")
        _check_across(agg, across, where, problems)
    return ColumnSpec(
        label=_text(obj, "label", where, problems),
        kind=kind,
        align=align,
        key=_text(obj, "key", where, problems),
        agg=agg,
        format=fmt,
        across=across,
        dims=_axis_dims(_dims(obj, where, problems), axis, where, problems),
    )


def _parse_table(
    obj: Mapping[str, Any], where: str, tab_id: str, site_ids: Collection[str], problems: list[str]
) -> TableSpec:
    """항목 표 하나를 읽는다."""
    _check_unknown(obj, _TABLE_KEYS, where, problems)
    axis = _text(obj, "axis", where, problems)
    raw_columns = obj.get("columns", [])
    if not isinstance(raw_columns, list) or not raw_columns:
        problems.append(f"{where}: columns 는 한 개 이상의 목록이어야 함")
        raw_columns = []
    columns: list[ColumnSpec] = []
    for index, item in enumerate(raw_columns):
        column_where = f"{where}.columns[{index}]"
        if not isinstance(item, Mapping):
            problems.append(f"{column_where}: 객체여야 함")
            continue
        columns.append(_parse_column(item, column_where, axis, problems))
    return TableSpec(
        label=_text(obj, "label", where, problems),
        site=_site_for(obj, tab_id, where, site_ids, problems),
        axis=axis,
        axis_label=_text(obj, "axis_label", where, problems, default="항목"),
        name_key=_optional_text(obj, "name_key", where, problems),
        limit=_int(obj, "limit", where, problems, default=LIMIT_DEFAULT, low=1, high=LIMIT_MAX),
        note=_optional_text(obj, "note", where, problems),
        columns=tuple(columns),
        labels=_labels(obj, where, problems),
    )


def _thresholds(obj: Mapping[str, Any], where: str, problems: list[str]) -> tuple[float, ...]:
    """문턱 목록: 비어 있지 않고, 양수이며 오름차순(중복 없음)이어야 한다."""
    raw = obj.get("thresholds")
    if not isinstance(raw, list) or not raw:
        problems.append(f"{where}: thresholds 는 한 개 이상의 숫자 목록이어야 함")
        return ()
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int | float) or item <= 0:
            problems.append(f"{where}: thresholds 는 양수 숫자 목록이어야 함")
            return ()
        values.append(float(item))
    if values != sorted(set(values)):
        problems.append(f"{where}: thresholds 는 작은 값부터 중복 없이 증가해야 함")
        return ()
    return tuple(values)


def _parse_news_rule(
    obj: Mapping[str, Any], where: str, site_ids: Collection[str], problems: list[str]
) -> NewsRuleSpec | None:
    """소식 규칙 하나를 읽는다. 종류를 알 수 없으면 None(문제는 이미 적혔다)."""
    kind = _choice(obj, "type", NEWS_RULE_KINDS, where, problems)
    if kind not in _NEWS_RULE_KEYS:
        return None
    _check_unknown(obj, _NEWS_RULE_KEYS[kind], where, problems)
    if kind == "runs":
        return NewsRuleSpec(
            kind=kind, site="", key="", label="", dims={}, unit="", format="",
            name_dim="", axis="", name_key="", thresholds=(),
        )
    site = _text(obj, "site", where, problems)
    if site and site not in site_ids:
        problems.append(f"{where}: 알 수 없는 사이트 id: {site}")
    key = _text(obj, "key", where, problems)
    label = _text(obj, "label", where, problems)
    if kind == "new_rows":
        return NewsRuleSpec(
            kind=kind, site=site, key=key, label=label,
            dims=_dims(obj, where, problems), unit="",
            format="int", name_dim=_optional_text(obj, "name_dim", where, problems),
            axis="", name_key="", thresholds=(),
        )
    if kind == "delta":
        return NewsRuleSpec(
            kind=kind, site=site, key=key, label=label, dims={},
            unit=_optional_text(obj, "unit", where, problems),
            format=_choice(obj, "format", FORMATS, where, problems, default="int"),
            name_dim="", axis="", name_key="", thresholds=(),
        )
    # threshold: 축 항목(영상 등)마다 문턱을 처음 넘었는지 본다. 축 차원은 `*` 로 묶는다.
    axis = _text(obj, "axis", where, problems)
    return NewsRuleSpec(
        kind=kind, site=site, key=key, label=label,
        dims={axis: WILDCARD} if axis else {}, unit="", format="",
        name_dim="", axis=axis,
        name_key=_optional_text(obj, "name_key", where, problems),
        thresholds=_thresholds(obj, where, problems),
    )


def _parse_news(
    raw: Any, site_ids: Collection[str], problems: list[str]
) -> NewsSpec | None:
    """overview 의 news 설정을 읽는다. 기간 · 개수 기본값은 14일 · 8개."""
    where = "overview.news"
    if not isinstance(raw, Mapping):
        problems.append(f"{where}: 객체여야 함")
        return None
    _check_unknown(raw, _NEWS_KEYS, where, problems)
    days = _int(raw, "days", where, problems, default=NEWS_DAYS_DEFAULT, low=1, high=NEWS_DAYS_MAX)
    limit = _int(
        raw, "limit", where, problems, default=NEWS_LIMIT_DEFAULT, low=1, high=NEWS_LIMIT_MAX
    )
    raw_rules = raw.get("rules", [])
    if not isinstance(raw_rules, list):
        problems.append(f"{where}.rules: 목록이어야 함")
        raw_rules = []
    rules: list[NewsRuleSpec] = []
    for index, item in enumerate(raw_rules):
        item_where = f"{where}.rules[{index}]"
        if not isinstance(item, Mapping):
            problems.append(f"{item_where}: 객체여야 함")
            continue
        rule = _parse_news_rule(item, item_where, site_ids, problems)
        if rule is not None:
            rules.append(rule)
    return NewsSpec(days=days, limit=limit, rules=tuple(rules))


def _section(raw: Any, section: str, where: str, problems: list[str]) -> list[Mapping[str, Any]]:
    """칸 목록(cards 등)을 꺼낸다. 목록이 아니면 문제, 없으면 빈 목록."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append(f"{where}.{section}: 목록이어야 함")
        return []
    items: list[Mapping[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            problems.append(f"{where}.{section}[{index}]: 객체여야 함")
            continue
        items.append(item)
    return items


def _parse_tab(raw: Any, tab_id: str, site_ids: Collection[str], problems: list[str]) -> TabSpec:
    """탭 하나(칸 묶음)를 읽는다."""
    if not isinstance(raw, Mapping):
        problems.append(f"{tab_id}: 객체여야 함")
        return TabSpec()
    _check_unknown(raw, _TAB_KEYS, tab_id, problems)
    cards = [
        _parse_metric(item, f"{tab_id}.cards[{i}]", tab_id, site_ids, problems)
        for i, item in enumerate(_section(raw.get("cards"), "cards", tab_id, problems))
    ]
    trends = [
        _parse_trend(item, f"{tab_id}.trends[{i}]", tab_id, site_ids, problems)
        for i, item in enumerate(_section(raw.get("trends"), "trends", tab_id, problems))
    ]
    breakdowns = [
        _parse_breakdown(item, f"{tab_id}.breakdowns[{i}]", tab_id, site_ids, problems)
        for i, item in enumerate(_section(raw.get("breakdowns"), "breakdowns", tab_id, problems))
    ]
    tables = [
        _parse_table(item, f"{tab_id}.tables[{i}]", tab_id, site_ids, problems)
        for i, item in enumerate(_section(raw.get("tables"), "tables", tab_id, problems))
    ]
    news: NewsSpec | None = None
    if "news" in raw:
        if tab_id == OVERVIEW:
            news = _parse_news(raw["news"], site_ids, problems)
        else:
            problems.append(f"{tab_id}.news: 최근 소식은 전체 요약(overview)에서만 쓸 수 있음")
    return TabSpec(
        cards=tuple(cards),
        trends=tuple(trends),
        breakdowns=tuple(breakdowns),
        tables=tuple(tables),
        news=news,
    )


def parse_config(data: Any, site_ids: Collection[str]) -> DashboardConfig:
    """설정 사전을 검증해 `DashboardConfig` 로 바꾼다.

    Args:
        data: JSON 으로 읽은 설정 객체.
        site_ids: 등록된 사이트 id 집합.

    Returns:
        검증을 통과한 설정.

    Raises:
        FieldConfigError: 문제가 하나라도 있을 때. 문제 목록 전부를 담는다.
    """
    problems: list[str] = []
    if not isinstance(data, Mapping):
        raise FieldConfigError(["최상위가 객체가 아님"])
    _check_unknown(data, _TOP_KEYS, "최상위", problems)
    if "overview" not in data:
        problems.append("최상위: overview 없음")
        overview = TabSpec()
    else:
        overview = _parse_tab(data["overview"], OVERVIEW, site_ids, problems)

    raw_sites = data.get("sites", {})
    sites: dict[str, TabSpec] = {}
    if not isinstance(raw_sites, Mapping):
        problems.append("sites: 객체여야 함")
    else:
        for site_id, raw_tab in raw_sites.items():
            if site_id not in site_ids:
                problems.append(f"sites: 알 수 없는 사이트 id: {site_id}")
                continue
            sites[site_id] = _parse_tab(raw_tab, site_id, site_ids, problems)

    if problems:
        raise FieldConfigError(problems)
    return DashboardConfig(overview=overview, sites=sites, raw=dict(data))


def load_config(path: Path, site_ids: Collection[str]) -> DashboardConfig:
    """설정 파일을 읽고 검증한다.

    Args:
        path: `dashboard.json` 경로.
        site_ids: 등록된 사이트 id 집합.

    Returns:
        검증을 통과한 설정.

    Raises:
        FieldConfigError: 파일 읽기 · JSON 파싱 · 검증 중 하나라도 실패할 때.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FieldConfigError([f"JSON 파싱 실패: {type(exc).__name__}"]) from exc
    return parse_config(data, site_ids)
