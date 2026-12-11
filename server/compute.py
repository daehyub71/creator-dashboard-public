"""화면 계산 — 설정 · SQLite 지표를 화면 계약(tests/fixtures/api) 모양으로 바꾼다.

순수 함수 묶음이다: DB 연결 · 오늘 날짜를 받아 dict 를 돌려주고, HTTP 를 모른다.
기간: 기준은 어제(end)까지 days 일, 직전 기간은 그 앞 days 일 (DESIGN §1).
같은 (key, site, ref_date, dims) 는 가장 최근 obs_date 값만 쓴다 (PLAN P3).
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from collector import db
from collector.__main__ import _last_ok_dates, _run_days, missing_days
from collector.config import Paths
from collector.rawstore import MANIFEST_NAME, list_days
from collector.types import Metric, SiteResult, SiteSpec, SiteStatus
from server.fields import (
    DAILY_AGGS,
    DAYS_PLACEHOLDER,
    MONTHLY_SUM,
    OVERVIEW,
    WILDCARD,
    BreakdownSpec,
    ColumnSpec,
    DashboardConfig,
    MetricSpec,
    NewsRuleSpec,
    NewsSpec,
    SourceSpec,
    TableSpec,
    TrendSpec,
)

VALID_DAYS: tuple[int, ...] = (7, 30, 90)
SPARK_DAYS = 30
TREND_MONTHS = 6
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}")
YM_RE = re.compile(r"^\d{4}-\d{2}$")
WINDOW_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}$")
ALERT_TITLES: dict[str, str] = {
    "login_required": "로그인이 끊겨 오늘은 못 읽었어요",
    "auth_required": "인증이 끊겨 오늘은 못 받았어요",
    "quota": "API 한도를 넘어 오늘은 못 받았어요",
    "layout_changed": "화면이 바뀌어 오늘은 못 읽었어요",
    "timeout": "시간 안에 끝나지 못했어요",
    "browser_down": "ego lite 가 꺼져 있어 오늘은 못 읽었어요",
    "error": "수집 중 오류가 났어요",
    "not_run": "아직 수집 기록이 없어요",
}
SKIP_RAW_NAMES = {MANIFEST_NAME}

Index = dict[tuple[str, str], list[Metric]]


@dataclass(frozen=True)
class Period:
    """화면 기간: 현재 [start, end], 직전 [prev_start, prev_end]."""

    days: int
    start: date
    end: date
    prev_start: date
    prev_end: date


@dataclass(frozen=True)
class Measure:
    """계산 결과 한 값. `day` 는 일별 마지막 날 · 관측일 · 기간 문자열."""

    value: float | None
    day: str | None = None


def make_period(today: date, days: int) -> Period:
    """오늘 기준 기간을 만든다. 끝은 어제, 직전 기간은 그 앞 days 일.

    Args:
        today: 오늘 날짜.
        days: 기간 길이(7 · 30 · 90).

    Returns:
        기간 묶음.
    """
    end = today - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return Period(days=days, start=start, end=end, prev_start=prev_start, prev_end=prev_end)


# ---------- 지표 고르기 ----------


def build_index(conn: sqlite3.Connection, keys: Iterable[str]) -> Index:
    """키 목록의 지표를 (site, key) 별로 모은다."""
    index: Index = {}
    for metric in db.query_metrics(conn, sorted(set(keys))):
        index.setdefault((metric.site, metric.key), []).append(metric)
    return index


def _resolve(text: str, days: int) -> str:
    """차원 값의 `{days}` 자리표시를 기간 길이로 바꾼다."""
    return text.replace(DAYS_PLACEHOLDER, str(days))


def _dims_match(dims: Mapping[str, str], flt: Mapping[str, str]) -> bool:
    """차원 필터에 맞는지. 설정에 없는 키가 행에 있으면 맞지 않는다(이중 합산 방지).

    설정 값이 `*` 면 그 키가 없거나 어떤 값이어도 맞고, 특정 값이면 행의 값과 같아야 맞다.
    """
    if not set(dims) <= set(flt):
        return False
    for name, want in flt.items():
        if want != WILDCARD and dims.get(name) != want:
            return False
    return True


def _numeric_latest(rows: Iterable[Metric]) -> list[Metric]:
    """숫자 값 행만 남기고, (ref_date, dims) 가 같으면 가장 최근 obs_date 하나만 남긴다."""
    best: dict[tuple[str, tuple[tuple[str, str], ...]], Metric] = {}
    for metric in rows:
        if metric.value_num is None:
            continue
        slot = (metric.ref_date, tuple(sorted(metric.dims.items())))
        current = best.get(slot)
        if current is None or metric.obs_date > current.obs_date:
            best[slot] = metric
    return list(best.values())


def _select_text(
    index: Index, site: str, key: str, dims: Mapping[str, str], days: int
) -> list[Metric]:
    """사이트 · 키 · 차원 필터에 맞는 글자 지표(글자 값이 있는 행만). 기간으로 거르지 않는다."""
    flt = {name: _resolve(value, days) for name, value in dims.items()}
    return [
        m
        for m in index.get((site, key), [])
        if m.value_text is not None and _dims_match(m.dims, flt)
    ]


def _latest_text(rows: Sequence[Metric]) -> str | None:
    """가장 최근 관측의 글자 값. 날짜 · 시각으로 시작하면 `YYYY-MM-DD` 만 남긴다."""
    if not rows:
        return None
    text = max(rows, key=lambda m: m.obs_date).value_text or ""
    if DATE_PREFIX.match(text):
        return text[:10]
    return text


def _select(index: Index, site: str, key: str, dims: Mapping[str, str], days: int) -> list[Metric]:
    """사이트 · 키 · 차원 필터에 맞는 숫자 지표(중복 정리는 쓰는 쪽에서 한다)."""
    flt = {name: _resolve(value, days) for name, value in dims.items()}
    return [
        m
        for m in index.get((site, key), [])
        if m.value_num is not None and _dims_match(m.dims, flt)
    ]


def _num(metric: Metric) -> float:
    """숫자 값. `_numeric_latest` 를 거친 행에만 쓴다."""
    if metric.value_num is None:
        raise ValueError("숫자 값이 없는 지표")
    return metric.value_num


# ---------- 계산 ----------


def _combine(values: Sequence[float], across: str) -> float | None:
    """여러 차원 값을 합(sum) 또는 평균(mean)으로 묶는다."""
    if not values:
        return None
    if across == "mean":
        return sum(values) / len(values)
    return sum(values)


def _daily_totals(rows: Iterable[Metric], start: date, end: date) -> dict[str, float]:
    """YYYY-MM-DD 날짜별 값 합계(차원 합)."""
    totals: dict[str, float] = {}
    lo, hi = start.isoformat(), end.isoformat()
    for metric in _numeric_latest(rows):
        if DAY_RE.match(metric.ref_date) and lo <= metric.ref_date <= hi:
            totals[metric.ref_date] = totals.get(metric.ref_date, 0.0) + _num(metric)
    return totals


def measure_daily(rows: Iterable[Metric], agg: str, start: date, end: date) -> Measure:
    """일별 값을 기간 안에서 합(sum_daily) 또는 평균(mean_daily)."""
    totals = _daily_totals(rows, start, end)
    if not totals:
        return Measure(None)
    values = list(totals.values())
    value = sum(values) if agg == "sum_daily" else sum(values) / len(values)
    return Measure(value, max(totals))


def measure_latest(rows: Sequence[Metric], across: str, cutoff: date | None) -> Measure:
    """가장 최근 관측값. cutoff 가 있으면 그날 이전(포함) 관측 중 가장 최근."""
    pool = [m for m in rows if m.value_num is not None and (cutoff is None or m.obs_date <= cutoff)]
    if not pool:
        return Measure(None)
    newest = max(m.obs_date for m in pool)
    chosen = [_num(m) for m in pool if m.obs_date == newest]
    return Measure(_combine(chosen, across), newest.isoformat())


def measure_window(rows: Sequence[Metric], across: str) -> Measure:
    """기간 값(`a..b`)을 차원 조합마다 가장 최근 것 하나로 고른 뒤 묶는다.

    위키독스처럼 책마다 기간 창이 다르면 책별 최신 창을 모두 합친다.
    `day` 는 고른 창 중 가장 늦은 기간 문자열이다.
    """
    windows = [m for m in _numeric_latest(rows) if WINDOW_RE.match(m.ref_date)]
    if not windows:
        return Measure(None)
    best: dict[tuple[tuple[str, str], ...], Metric] = {}
    for metric in windows:
        slot = tuple(sorted(metric.dims.items()))
        current = best.get(slot)
        if current is None or (metric.obs_date, metric.ref_date) > (
            current.obs_date,
            current.ref_date,
        ):
            best[slot] = metric
    chosen = list(best.values())
    return Measure(_combine([_num(m) for m in chosen], across), max(m.ref_date for m in chosen))


def measure_month(rows: Sequence[Metric], ym: str, across: str) -> Measure:
    """YYYY-MM 값을 차원에 걸쳐 묶는다."""
    chosen = [_num(m) for m in _numeric_latest(rows) if m.ref_date == ym]
    if not chosen:
        return Measure(None)
    return Measure(_combine(chosen, across), ym)


def _ym(day: date) -> str:
    """YYYY-MM 문자열."""
    return f"{day.year:04d}-{day.month:02d}"


def _previous_month(day: date) -> date:
    """이전 달의 아무 날(1일 기준)."""
    return day.replace(day=1) - timedelta(days=1)


def _latest_month_pair(rows: Sequence[Metric], across: str, today: date) -> tuple[Measure, Measure]:
    """오늘 달 이하에서 값이 있는 가장 최근 달과 그 앞 달. 정산처럼 늦게 올라오는 값용."""
    months = sorted(
        {
            m.ref_date
            for m in _numeric_latest(rows)
            if YM_RE.match(m.ref_date) and m.ref_date <= _ym(today)
        }
    )
    if not months:
        return Measure(None), Measure(None)
    newest = months[-1]
    before = _ym(_previous_month(date.fromisoformat(f"{newest}-01")))
    return measure_month(rows, newest, across), measure_month(rows, before, across)


def _shared_month(row_sets: Sequence[Sequence[Metric]], today: date) -> str | None:
    """구성 · 표 하나가 쓸 달: 키마다 값이 있는 달을 모아 오늘 달 이하에서 가장 최근 것.

    키마다 따로 고르면 항목끼리 다른 달이 섞이므로, 한 번만 정해 모두에 쓴다.
    """
    months: set[str] = set()
    for rows in row_sets:
        months.update(
            m.ref_date
            for m in _numeric_latest(rows)
            if YM_RE.match(m.ref_date) and m.ref_date <= _ym(today)
        )
    return max(months) if months else None


def _window_note(rows: Sequence[Metric], across: str) -> str:
    """기간 창(`a..b`) 값으로 만든 구성 · 표의 실제 창 글자. 창이 없으면 빈 글자."""
    day = measure_window(rows, across).day
    if not day:
        return ""
    start, end = day.split("..")
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return f"최근 {span}일 고정({start[5:]}~{end[5:]})"


def _join_note(*parts: str) -> str:
    """note 글자를 「 · 」로 이어 붙인다. 빈 조각은 뺀다."""
    return " · ".join(part for part in parts if part)


def measure_pair(
    rows: Sequence[Metric], agg: str, across: str, period: Period, today: date
) -> tuple[Measure, Measure | None]:
    """현재 값과 직전 비교 값. 비교가 없으면 두 번째는 None."""
    if agg in DAILY_AGGS:
        return (
            measure_daily(rows, agg, period.start, period.end),
            measure_daily(rows, agg, period.prev_start, period.prev_end),
        )
    if agg == "latest":
        return measure_latest(rows, across, None), measure_latest(rows, across, period.start)
    if agg == "latest_window":
        return measure_window(rows, across), None
    if agg == "month":
        return _latest_month_pair(rows, across, today)
    raise ValueError(f"알 수 없는 agg: {agg}")


# ---------- 표시 ----------


def _plain(value: float) -> int | float:
    """정수로 떨어지면 int, 아니면 소수 넷째 자리까지."""
    if float(value).is_integer():
        return int(value)
    return round(value, 4)


def format_value(value: float | None, fmt: str) -> str:
    """화면 글자. None 이면 「—」."""
    if value is None:
        return "—"
    if fmt == "pct":
        return f"{value:.1f}%"
    if fmt == "won":
        sign = "-" if value < 0 else ""
        return f"{sign}₩{abs(round(value)):,}"
    if fmt == "duration":
        sign = "-" if value < 0 else ""
        minutes, seconds = divmod(abs(round(value)), 60)
        return f"{sign}{minutes}:{seconds:02d}"
    if fmt == "signed_int":
        number = round(value)
        return "0" if number == 0 else f"{number:+,}"
    return f"{round(value):,}"


def _delta_text(diff: float, prev_value: float, spec: MetricSpec) -> str:
    """직전 대비 증감 글자. 비교할 수 없으면 빈 글자."""
    arrow = "↑" if diff > 0 else "↓"
    if spec.format == "pct":
        return f"{arrow} {abs(diff):.1f}%p"
    if spec.delta == "abs":
        fmt = "int" if spec.format == "signed_int" else spec.format
        return f"{arrow} {format_value(abs(diff), fmt)}{spec.unit}"
    if prev_value == 0:
        return ""
    return f"{arrow} {abs(diff) / abs(prev_value) * 100:.1f}%"


def _last_daily_day(rows: Iterable[Metric], end: date) -> date | None:
    """기간 끝(end) 이전의 마지막 일별 관측 날짜. 없으면 None."""
    days = [
        metric.ref_date
        for metric in _numeric_latest(rows)
        if DAY_RE.match(metric.ref_date) and metric.ref_date <= end.isoformat()
    ]
    return date.fromisoformat(max(days)) if days else None


def _card(spec: MetricSpec, index: Index, period: Period, today: date) -> dict[str, Any]:
    """카드 한 칸의 계약 모양.

    일별 값은 유튜브 분석처럼 이틀 늦게 올라올 수 있어, 기간 끝을 그 키의 마지막 날로 옮겨
    이번 N일 vs 직전 N일을 같은 끝 날짜 기준으로 비교한다. 마지막 날이 기간 길이보다 오래되면
    증감을 내지 않는다.
    """
    rows = _select(index, spec.site, spec.key, spec.dims, period.days)
    use = period
    stale = False
    if spec.agg in DAILY_AGGS:
        last = _last_daily_day(rows, period.end)
        if last is not None and last < period.end:
            use = make_period(last + timedelta(days=1), period.days)
            stale = (period.end - last).days > period.days
    cur, prev = measure_pair(rows, spec.agg, spec.across, use, today)
    if stale:
        prev = None
    zero_filled = spec.empty == "zero" and spec.agg == "sum_daily" and cur.value is None
    if zero_filled:
        cur = Measure(0.0)
    note = spec.note
    delta = ""
    direction = "none"
    incomplete = spec.agg in DAILY_AGGS and cur.day is not None and cur.day < period.end.isoformat()
    if cur.value is None:
        if not note:
            note = "기간 안 값 없음" if (spec.site, spec.key) in index else "아직 값 없음"
    else:
        if incomplete and cur.day is not None:
            note = note or f"{cur.day[5:]}까지"
        else:
            if zero_filled and not note:
                note = "이 기간 건 없음"
            if not note and spec.agg == "latest_window" and cur.day:
                start, end = cur.day.split("..")
                span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
                note = f"최근 {span}일"
            elif not note and spec.agg == "latest" and (prev is None or prev.value is None):
                note = "모은 날 값"
            elif not note and spec.agg == "month" and cur.day:
                note = cur.day
        if prev is not None and prev.value is not None:
            diff = cur.value - prev.value
            if diff != 0:
                direction = "up" if diff > 0 else "down"
                delta = _delta_text(diff, prev.value, spec)
    return {
        "label": spec.label,
        "value": None if cur.value is None else _plain(cur.value),
        "display": format_value(cur.value, spec.format),
        "delta_display": delta,
        "direction": direction,
        "note": note,
    }


def _daily_series(rows: Iterable[Metric], start: date, end: date) -> list[list[Any]]:
    """기간 안 일별 [날짜, 값] 목록(날짜 오름차순, 값이 있는 날만)."""
    totals = _daily_totals(rows, start, end)
    return [[day, _plain(totals[day])] for day in sorted(totals)]


def _recent_months(today: date, count: int) -> list[str]:
    """이번 달을 포함한 최근 count 개 달(오래된 순)."""
    months: list[str] = []
    cursor = today.replace(day=1)
    for _ in range(count):
        months.append(_ym(cursor))
        cursor = _previous_month(cursor)
    return list(reversed(months))


def _monthly_totals(rows: Iterable[Metric]) -> dict[str, float]:
    """출처 하나의 달별 합. 일별 값은 그 달로, 달 값은 그대로 묶는다."""
    totals: dict[str, float] = {}
    for metric in _numeric_latest(rows):
        if DAY_RE.match(metric.ref_date) or YM_RE.match(metric.ref_date):
            ym = metric.ref_date[:7]
            totals[ym] = totals.get(ym, 0.0) + _num(metric)
    return totals


def _source_monthly(
    index: Index, sources: Sequence[SourceSpec], days: int
) -> list[dict[str, float]]:
    """출처마다 달별 합."""
    return [_monthly_totals(_select(index, src.site, src.key, src.dims, days)) for src in sources]


def _trend_options(
    spec: TrendSpec, index: Index, period: Period, today: date
) -> dict[str, Any]:
    """선택 지표 추이: 지표마다 일별 값(이번 · 직전 기간) 또는 달별 막대(agg month).

    첫 지표는 최상위 unit · current · previous 로도 낸다(옛 화면 호환).
    """
    options: list[dict[str, Any]] = []
    for option in spec.options:
        rows = _select(index, spec.site, option.key, option.dims, period.days)
        if spec.agg == "month":
            # 달 막대: 일별 값도 달로 모은다(monthly_sum 과 같은 묶기). 직전 기간은 없다.
            totals = _monthly_totals(rows)
            months = _recent_months(today, spec.months)
            options.append(
                {
                    "label": option.label,
                    "unit": option.unit,
                    "current": [[ym, _plain(totals[ym])] for ym in months if ym in totals],
                    "previous": [],
                }
            )
            continue
        options.append(
            {
                "label": option.label,
                "unit": option.unit,
                "current": _daily_series(rows, period.start, period.end),
                "previous": _daily_series(rows, period.prev_start, period.prev_end),
            }
        )
    first = options[0]
    return {
        "label": spec.label,
        "kind": spec.kind,
        "options": options,
        "unit": first["unit"],
        "current": first["current"],
        "previous": first["previous"],
    }


def _trend(
    spec: TrendSpec,
    index: Index,
    period: Period,
    today: date,
    site_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """추이 한 줄: 일별은 이번 기간 · 직전 기간, 월별은 최근 달 막대, 출처 합은 달마다 더한다.

    출처 합에서 그 달 값이 없는 출처는 더하지 않고, 달마다 빠진 출처 이름을 `missing` 으로 남긴다.
    """
    if spec.agg == MONTHLY_SUM:
        per_source = _source_monthly(index, spec.sources, period.days)
        names = [(site_names or {}).get(src.site, src.site) for src in spec.sources]
        series: list[list[Any]] = []
        missing: list[list[Any]] = []
        for ym in _recent_months(today, spec.months):
            values = [totals[ym] for totals in per_source if ym in totals]
            if values:
                series.append([ym, _plain(sum(values))])
                gone = [
                    name for name, totals in zip(names, per_source, strict=True) if ym not in totals
                ]
                if gone:
                    missing.append([ym, gone])
        out: dict[str, Any] = {
            "label": spec.label,
            "unit": spec.unit,
            "kind": spec.kind,
            "current": series,
            "previous": [],
        }
        if missing:
            out["missing"] = missing
        return out
    if spec.options:
        return _trend_options(spec, index, period, today)
    rows = _select(index, spec.site, spec.key, spec.dims, period.days)
    if spec.agg == "month":
        current: list[list[Any]] = []
        for ym in _recent_months(today, spec.months):
            measured = measure_month(rows, ym, "sum")
            if measured.value is not None:
                current.append([ym, _plain(measured.value)])
        previous: list[list[Any]] = []
    else:
        current = _daily_series(rows, period.start, period.end)
        previous = _daily_series(rows, period.prev_start, period.prev_end)
    return {
        "label": spec.label,
        "unit": spec.unit,
        "kind": spec.kind,
        "current": current,
        "previous": previous,
    }


def _group(rows: Iterable[Metric], axis: str) -> dict[str, list[Metric]]:
    """축 차원 값마다 행을 모은다. 축 키가 없는 행은 뺀다."""
    groups: dict[str, list[Metric]] = {}
    for metric in rows:
        if axis in metric.dims:
            groups.setdefault(metric.dims[axis], []).append(metric)
    return groups


def _ranked(measured: list[tuple[str, float]], top: int, fmt: str) -> list[dict[str, Any]]:
    """값 내림차순 상위 N. 비율은 전체 합 기준."""
    total = sum(value for _, value in measured)
    measured.sort(key=lambda item: (-item[1], item[0]))
    return [
        {
            "name": name,
            "value": _plain(value),
            "display": format_value(value, fmt),
            "pct": round(value / total * 100) if total else 0,
        }
        for name, value in measured[:top]
    ]


def _breakdown(
    spec: BreakdownSpec,
    index: Index,
    period: Period,
    today: date,
    site_names: Mapping[str, str],
) -> dict[str, Any]:
    """구성 막대 목록. 출처형은 최근 완결 달 하나의 출처별 합, 아니면 축 값별 기간 값."""
    if spec.sources:
        target = _ym(_previous_month(today))
        per_source = _source_monthly(index, spec.sources, period.days)
        # 그 달 값이 없는 출처는 0원이 아니라 뺀다(정산 전). 이름은 note 와 missing 으로 남긴다.
        measured_sources: list[tuple[str, float]] = []
        missing: list[str] = []
        for src, totals in zip(spec.sources, per_source, strict=True):
            name = site_names.get(src.site, src.site)
            if target in totals:
                measured_sources.append((name, totals[target]))
            else:
                missing.append(name)
        note = _join_note(
            spec.note, target, f"정산 전: {', '.join(missing)}" if missing else ""
        )
        items = _ranked(measured_sources, spec.top, spec.format)
        out: dict[str, Any] = {"label": spec.label, "note": note, "items": items}
        if missing:
            out["missing"] = missing
        return out
    rows = _select(index, spec.site, spec.key, spec.dims, period.days)
    groups = _group(rows, spec.axis)
    measured: list[tuple[str, float]] = []
    if spec.agg == "month":
        # 달은 구성 하나당 하나: 모든 항목이 같은 달을 쓴다.
        target_month = _shared_month([[m for group in groups.values() for m in group]], today)
        for name, group in groups.items():
            if target_month is None:
                break
            value = measure_month(group, target_month, spec.across).value
            if value is not None:
                measured.append((name, value))
        note = _join_note(spec.note, target_month or "")
    else:
        for name, group in groups.items():
            cur, _ = measure_pair(group, spec.agg, spec.across, period, today)
            if cur.value is not None:
                measured.append((name, cur.value))
        note = spec.note
        if spec.agg == "latest_window":
            note = _join_note(spec.note, _window_note(rows, spec.across))
    items = _ranked(measured, spec.top, spec.format)
    # 표시 이름은 순위를 정한 뒤에 바꾼다(정렬은 코드 기준). 설정에 없는 코드는 그대로.
    for item in items:
        item["name"] = spec.labels.get(item["name"], item["name"])
    return {"label": spec.label, "note": note, "items": items}


def _names(index: Index, site: str, key: str, axis: str) -> dict[str, str]:
    """이름 열: 글자 지표(value_text)를 축 값마다 가장 최근 것으로."""
    best: dict[str, Metric] = {}
    for metric in index.get((site, key), []):
        if metric.value_text is None or set(metric.dims) != {axis}:
            continue
        name = metric.dims[axis]
        current = best.get(name)
        if current is None or metric.obs_date > current.obs_date:
            best[name] = metric
    return {name: metric.value_text or "" for name, metric in best.items()}


def _table(spec: TableSpec, index: Index, period: Period, today: date) -> dict[str, Any]:
    """항목 표: 축 값을 행으로, 첫 값 열 기준 내림차순, limit 개."""
    columns_out: list[dict[str, Any]] = [{"label": spec.axis_label, "align": "left"}]
    per_column: list[dict[str, Any]] = []
    names: set[str] = set()
    column_rows = [
        _select_text(index, spec.site, column.key, column.dims, period.days)
        if column.kind == "text"
        else _select(index, spec.site, column.key, column.dims, period.days)
        for column in spec.columns
    ]
    # 표 하나는 달도 하나: 달 열들이 쓸 달을 한 번만 고른다.
    table_month = _shared_month(
        [
            rows
            for column, rows in zip(spec.columns, column_rows, strict=True)
            if column.agg == "month"
        ],
        today,
    )
    for column, rows in zip(spec.columns, column_rows, strict=True):
        groups = _group(rows, spec.axis)
        names.update(groups)
        per_column.append(_column_values(column, groups, period, today, table_month))
        columns_out.append(_column_header(column))
    note = spec.note
    if table_month is not None and any(column.agg == "month" for column in spec.columns):
        note = _join_note(spec.note, table_month)
    for column, rows in zip(spec.columns, column_rows, strict=True):
        if column.agg == "latest_window":
            # 기간 창 열은 실제 창을 적는다(첫 번째 창 열 기준).
            note = _join_note(note, _window_note(rows, column.across))
            break

    # 정렬은 첫 「값」 열 기준(글자 열은 정렬 기준이 아니다).
    primary: dict[str, Any] = next(
        (
            values
            for column, values in zip(spec.columns, per_column, strict=True)
            if column.kind != "text"
        ),
        {},
    )
    ordered = sorted(
        names,
        key=lambda name: (
            primary.get(name) is None,
            -(primary.get(name) or 0.0),
            name,
        ),
    )[: spec.limit]
    label_map = _names(index, spec.site, spec.name_key, spec.axis) if spec.name_key else {}

    rows_out: list[list[Any]] = []
    for name in ordered:
        cells: list[Any] = [label_map.get(name, spec.labels.get(name, name))]
        for column, values in zip(spec.columns, per_column, strict=True):
            if column.kind == "spark":
                cells.append(values.get(name, []))
            elif column.kind == "text":
                cells.append(values.get(name) or format_value(None, ""))
            else:
                cells.append(format_value(values.get(name), column.format))
        rows_out.append(cells)
    return {"label": spec.label, "note": note, "columns": columns_out, "rows": rows_out}


def _column_header(column: ColumnSpec) -> dict[str, Any]:
    """표 머리 한 칸."""
    header: dict[str, Any] = {"label": column.label, "align": column.align}
    if column.kind in ("spark", "text"):
        header["kind"] = column.kind
    return header


def _column_values(
    column: ColumnSpec,
    groups: Mapping[str, list[Metric]],
    period: Period,
    today: date,
    month: str | None = None,
) -> dict[str, Any]:
    """열 하나의 축 값별 결과: 값 열은 숫자, 추세선 열은 최근 30일 목록.

    달 열(`month`)은 표 전체가 고른 달 `month` 로 잰다.
    """
    if column.kind == "spark":
        spark_start = period.end - timedelta(days=SPARK_DAYS - 1)
        return {
            name: [_plain(v) for _, v in _daily_series(rows, spark_start, period.end)]
            for name, rows in groups.items()
        }
    if column.kind == "text":
        return {name: _latest_text(rows) for name, rows in groups.items()}
    out: dict[str, Any] = {}
    for name, rows in groups.items():
        if column.agg == "month":
            out[name] = measure_month(rows, month, column.across).value if month else None
            continue
        cur, _ = measure_pair(rows, column.agg, column.across, period, today)
        out[name] = cur.value
    return out


# ---------- 경고 · 원본 · 상태 ----------


def _alert(result: SiteResult | None, last_ok: str | None) -> dict[str, Any] | None:
    """최근 결과가 ok/partial 이 아니면 경고 띠 모양, 아니면 None."""
    if result is not None and result.status in (SiteStatus.OK, SiteStatus.PARTIAL):
        return None
    if result is None:
        return {
            "status": "not_run",
            "title": ALERT_TITLES["not_run"],
            "detail": "",
            "data_as_of": last_ok,
        }
    time_text = f"{result.finished_at:%Y-%m-%d %H:%M}"
    parts = [time_text] + ([result.message] if result.message else [])
    return {
        "status": result.status.value,
        "title": ALERT_TITLES.get(result.status.value, "오늘 수집이 끝나지 않았어요"),
        "detail": " · ".join(parts),
        "data_as_of": last_ok,
    }


def raw_listing(paths: Paths, site: str) -> dict[str, Any]:
    """사이트의 가장 최근 원본 날짜 폴더 파일 목록(매니페스트 제외)."""
    days = list_days(paths, site)
    if not days:
        return {"date": None, "files": []}
    day = days[-1]
    folder = paths.raw / day.isoformat() / site
    files = [
        {"name": path.name, "url": f"/raw/{day.isoformat()}/{site}/{path.name}"}
        for path in sorted(folder.iterdir())
        if path.is_file()
        and not path.is_symlink()
        and path.name not in SKIP_RAW_NAMES
        and not path.name.startswith(".")
        and not path.name.endswith(".tmp")
    ]
    return {"date": day.isoformat(), "files": files}


def _latest_results(conn: sqlite3.Connection) -> dict[str, SiteResult]:
    """사이트마다 가장 최근 실행 결과."""
    return {result.site: result for result in db.latest_site_runs(conn)}


def view(
    conn: sqlite3.Connection,
    paths: Paths,
    config: DashboardConfig,
    sites: Sequence[SiteSpec],
    today: date,
    tab: str,
    days: int,
) -> dict[str, Any]:
    """탭 하나의 화면 계약 모양(`/api/view`).

    Args:
        conn: 지표 DB 연결(읽기).
        paths: 데이터 뿌리(원본 파일 목록).
        config: 검증된 필드 설정.
        sites: 등록된 사이트.
        today: 오늘 날짜.
        tab: `overview` 또는 사이트 id.
        days: 7 · 30 · 90.

    Returns:
        계약 모양 dict.

    Raises:
        ValueError: 모르는 탭이거나 허용되지 않은 기간일 때.
    """
    if days not in VALID_DAYS:
        raise ValueError(f"days 는 {VALID_DAYS} 중 하나여야 함")
    site_by_id = {site.id: site for site in sites}
    site_names = {site.id: site.name for site in sites}
    if tab != OVERVIEW and tab not in site_by_id:
        raise ValueError(f"알 수 없는 탭: {tab}")

    period = make_period(today, days)
    spec = config.tab(tab)
    index = build_index(conn, spec.keys())
    cards = [_card(card, index, period, today) for card in spec.cards]
    if tab == OVERVIEW:
        for card, card_spec in zip(cards, spec.cards, strict=True):
            card["site"] = card_spec.site
        payload: dict[str, Any] = {
            "tab": OVERVIEW,
            "name": "전체 요약",
            "subtitle": f"{len(sites)}개 사이트",
            "alert": None,
            "raw": {"date": None, "files": []},
        }
    else:
        site = site_by_id[tab]
        results = _latest_results(conn)
        last_ok = _last_ok_dates(conn).get(tab)
        payload = {
            "tab": tab,
            "name": site.name,
            "subtitle": "공식 API" if site.kind == "api" else "화면 읽기",
            "category": site.category or "channel",
            "alert": _alert(results.get(tab), last_ok),
            "raw": raw_listing(paths, tab),
        }
    if tab == OVERVIEW:
        payload["news"] = _news_list(conn, index, site_names, spec.news, today)
    payload.update(
        {
            "period": {
                "days": days,
                "from": period.start.isoformat(),
                "to": period.end.isoformat(),
                "prev_from": period.prev_start.isoformat(),
                "prev_to": period.prev_end.isoformat(),
            },
            "cards": cards,
            "trends": [_trend(item, index, period, today, site_names) for item in spec.trends],
            "breakdowns": [
                _breakdown(item, index, period, today, site_names) for item in spec.breakdowns
            ],
            "tables": [_table(item, index, period, today) for item in spec.tables],
        }
    )
    return payload


# ---------- 최근 소식 ----------

NEWS_TONE_RANK: dict[str, int] = {"fail": 0, "warn": 1, "info": 2}
# 수집 실행 결과 → (제목 끝 글, 색). ok · not_run 은 소식이 아니다.
NEWS_RUN_TEXT: dict[str, tuple[str, str]] = {
    "login_required": ("로그인이 끊겼어요", "fail"),
    "auth_required": ("인증이 끊겼어요", "fail"),
    "partial": ("일부만 읽힘", "warn"),
    "layout_changed": ("화면이 바뀌어 못 읽었어요", "fail"),
    "timeout": ("시간 안에 끝나지 못했어요", "fail"),
    "browser_down": ("ego lite 가 꺼져 있었어요", "fail"),
    "quota": ("API 한도를 넘었어요", "fail"),
    "error": ("수집 중 오류가 났어요", "fail"),
}


def _news_item(
    site: str, names: Mapping[str, str], tone: str, title: str, when: str
) -> dict[str, Any]:
    """소식 한 건. 표식 글자는 사이트 이름의 첫 글자."""
    return {
        "site": site,
        "mark": names.get(site, site)[:1],
        "tone": tone,
        "title": title,
        "when": when,
    }


def _runs_news(
    conn: sqlite3.Connection, names: Mapping[str, str], lo: str, hi: str
) -> list[dict[str, Any]]:
    """기간 안의 정상 아닌 수집 결과. 사이트마다 가장 최근 실행이 실패일 때만 낸다.

    그 뒤에 성공(또는 일부 성공)이 있으면 해소된 실패이므로 소식이 아니다.
    """
    rows = conn.execute(
        "SELECT site, status, started_at FROM site_runs ORDER BY started_at DESC, rowid DESC"
    ).fetchall()
    latest: dict[str, tuple[str, str]] = {}
    for site, status_text, started in rows:
        latest.setdefault(site, (status_text, started))
    out: list[dict[str, Any]] = []
    for site, (status_text, started) in latest.items():
        day = started[:10]
        found = NEWS_RUN_TEXT.get(status_text)
        if found is None or not (lo <= day <= hi):
            continue
        text, tone = found
        title = f"{names.get(site, site)} {text}"
        out.append(_news_item(site, names, tone, title, day))
    return out


def _day_values(rows: Iterable[Metric]) -> dict[str, float]:
    """관측일(YYYY-MM-DD)마다 값 합계. 델타 규칙은 관측일 기준으로 비교한다."""
    totals: dict[str, float] = {}
    for metric in rows:
        if metric.value_num is None:
            continue
        day = metric.obs_date.isoformat()
        totals[day] = totals.get(day, 0.0) + metric.value_num
    return totals


def _value_on(rows: Iterable[Metric], day: str) -> float | None:
    """관측일 하나의 값 합계. 그날 행이 없으면 None."""
    values = [_num(m) for m in rows if m.value_num is not None and m.obs_date.isoformat() == day]
    return sum(values) if values else None


def _new_rows_news(
    index: Index, rule: NewsRuleSpec, names: Mapping[str, str], days: int, lo: str, hi: str
) -> list[dict[str, Any]]:
    """기간 안 기준일(ref_date)을 가진 행 하나마다 한 건(판매 건수만큼 센다)."""
    out: list[dict[str, Any]] = []
    for metric in _numeric_latest(_select(index, rule.site, rule.key, rule.dims, days)):
        if not (DAY_RE.match(metric.ref_date) and lo <= metric.ref_date <= hi):
            continue
        count = round(_num(metric))
        if count <= 0:
            continue
        name = metric.dims.get(rule.name_dim, "") if rule.name_dim else ""
        title = f"{rule.label} {count:,}건" + (f" · {name}" if name else "")
        out.append(_news_item(rule.site, names, "info", title, metric.ref_date))
    return out


def _delta_news(
    index: Index, rule: NewsRuleSpec, names: Mapping[str, str], days: int, lo: str, hi: str
) -> list[dict[str, Any]]:
    """최근 관측일 값이 직전 관측일보다 늘었으면 한 건. 직전 관측일이 없으면 아무것도 안 낸다."""
    totals = _day_values(_select(index, rule.site, rule.key, rule.dims, days))
    if len(totals) < 2:
        return []
    latest = max(totals)
    previous = max(day for day in totals if day < latest)
    diff = totals[latest] - totals[previous]
    if not (lo <= latest <= hi) or round(diff) <= 0:
        return []
    if rule.format == "won":
        title = f"{rule.label} +{format_value(diff, 'won')}"
    else:
        title = f"{rule.label} {format_value(diff, 'int')}{rule.unit} 늘어남"
    return [_news_item(rule.site, names, "info", title, latest)]


def _threshold_news(
    index: Index,
    rule: NewsRuleSpec,
    names: Mapping[str, str],
    days: int,
    lo: str,
    hi: str,
) -> list[dict[str, Any]]:
    """축 항목마다 최근 관측일 값이 문턱을 처음 넘었으면 한 건(넘은 가장 높은 문턱 기준)."""
    rows = _select(index, rule.site, rule.key, rule.dims, days)
    days_seen = sorted({m.obs_date.isoformat() for m in rows if m.value_num is not None})
    if len(days_seen) < 2:
        return []
    latest, previous = days_seen[-1], days_seen[-2]
    if not (lo <= latest <= hi):
        return []
    item_names = _names(index, rule.site, rule.name_key, rule.axis) if rule.name_key else {}
    out: list[dict[str, Any]] = []
    for item, group in _group(rows, rule.axis).items():
        now = _value_on(group, latest)
        before = _value_on(group, previous)
        if now is None or before is None:
            continue
        crossed = [t for t in rule.thresholds if before < t <= now]
        if not crossed:
            continue
        name = item_names.get(item, "")
        title = f"{rule.label} {format_value(max(crossed), 'int')} 넘음" + (
            f" · {name}" if name else ""
        )
        out.append(_news_item(rule.site, names, "info", title, latest))
    return out


def _news_list(
    conn: sqlite3.Connection,
    index: Index,
    names: Mapping[str, str],
    spec: NewsSpec | None,
    today: date,
) -> list[dict[str, Any]]:
    """전체 요약의 최근 소식: 규칙마다 사건을 모아 날짜 최신순(같은 날은 실패 → 주의 → 알림).

    기간은 기준일(오늘)부터 거꾸로 `days` 일이다.
    """
    if spec is None:
        return []
    lo = (today - timedelta(days=spec.days - 1)).isoformat()
    hi = today.isoformat()
    events: list[dict[str, Any]] = []
    runs_done = False
    for rule in spec.rules:
        if rule.kind == "runs":
            if not runs_done:
                events.extend(_runs_news(conn, names, lo, hi))
                runs_done = True
        elif rule.kind == "new_rows":
            events.extend(_new_rows_news(index, rule, names, spec.days, lo, hi))
        elif rule.kind == "delta":
            events.extend(_delta_news(index, rule, names, spec.days, lo, hi))
        elif rule.kind == "threshold":
            events.extend(_threshold_news(index, rule, names, spec.days, lo, hi))
    events.sort(key=lambda event: NEWS_TONE_RANK[event["tone"]])
    events.sort(key=lambda event: event["when"], reverse=True)
    return events[: spec.limit]


def _site_run_days(conn: sqlite3.Connection) -> dict[str, set[date]]:
    """사이트마다 실행 기록이 있는 날짜 집합."""
    found: dict[str, set[date]] = {}
    rows = conn.execute("SELECT DISTINCT site, substr(started_at, 1, 10) FROM site_runs").fetchall()
    for site, day in rows:
        if day:
            found.setdefault(site, set()).add(date.fromisoformat(day))
    return found


def _alert_problem(alert: dict[str, Any] | None, missing: list[str]) -> bool:
    """문제 배지 대상인지: 경고가 있거나 빠진 날이 있을 때."""
    return alert is not None or bool(missing)


def status(
    conn: sqlite3.Connection,
    sites: Sequence[SiteSpec],
    today: date,
    now: datetime,
) -> dict[str, Any]:
    """수집 상태 모양(`/api/status`). 사이트 순서는 id 순."""
    results = _latest_results(conn)
    last_ok = _last_ok_dates(conn)
    site_days = _site_run_days(conn)
    run_days = _run_days(conn)
    counts = dict(conn.execute("SELECT site, COUNT(*) FROM metrics GROUP BY site").fetchall())
    run_row = conn.execute(
        "SELECT started_at, finished_at, trigger FROM runs "
        "ORDER BY started_at DESC, id DESC LIMIT 1"
    ).fetchone()
    last_run = (
        {"started_at": run_row[0], "finished_at": run_row[1], "trigger": run_row[2]}
        if run_row
        else None
    )
    rows: list[dict[str, Any]] = []
    problems = 0
    for site in sorted(sites, key=lambda item: item.id):
        result = results.get(site.id)
        site_runs_days = site_days.get(site.id, set())
        missing = [
            day.isoformat()
            for day in missing_days(site_runs_days, today, since=min(site_runs_days, default=None))
        ]
        if _alert_problem(_alert(result, last_ok.get(site.id)), missing):
            problems += 1
        rows.append(
            {
                "id": site.id,
                "name": site.name,
                "status": result.status.value if result else "not_run",
                "last_ok": last_ok.get(site.id),
                "last_finished_at": (
                    result.finished_at.isoformat(timespec="seconds") if result else None
                ),
                "pages_ok": result.pages_ok if result else 0,
                "pages_total": result.pages_total if result else 0,
                "metrics_count": int(counts.get(site.id, 0)),
                "message": result.message if result else "기록 없음",
                "missing_days": missing,
            }
        )
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "last_run": last_run,
        "problem_count": problems,
        "missing_days": [
            day.isoformat()
            for day in missing_days(run_days, today, since=min(run_days, default=None))
        ],
        "sites": rows,
    }


def eligible_sites(conn: sqlite3.Connection, sites: Sequence[SiteSpec], today: date) -> list[str]:
    """「지금 수집」 대상: 오늘(로컬 날짜) ok 결과가 아직 없는 사이트 id, id 순.

    Args:
        conn: 지표 DB 연결(읽기 전용).
        sites: 등록된 사이트.
        today: 오늘 날짜.

    Returns:
        오늘 ok 가 없는 사이트 id 목록.
    """
    rows = conn.execute(
        "SELECT DISTINCT site FROM site_runs WHERE status = 'ok' AND substr(started_at, 1, 10) = ?",
        (today.isoformat(),),
    ).fetchall()
    done = {row[0] for row in rows}
    return [site.id for site in sorted(sites, key=lambda item: item.id) if site.id not in done]


def fields_view(conn: sqlite3.Connection, config: DashboardConfig) -> dict[str, Any]:
    """`/api/fields` 모양: 설정 원문 · 경로 · DB 에 실제 있는 (사이트, 키) 줄 수와 기간(값 없음).

    Args:
        conn: 지표 DB 연결(읽기 전용).
        config: 검증된 설정.

    Returns:
        설정 원문, 설정 파일의 저장소 상대 경로, 키 목록.
    """
    rows = conn.execute(
        "SELECT site, key, COUNT(*), MIN(ref_date), MAX(ref_date) FROM metrics "
        "GROUP BY site, key ORDER BY site, key"
    ).fetchall()
    keys = [
        {"site": site, "key": key, "rows": int(count), "first": first, "last": last}
        for site, key, count, first, last in rows
    ]
    return {"config": config.raw, "path": "config/dashboard.json", "keys": keys}
