"""위키독스 추출기 — 권별 통계 · 인기 페이지 · 유입 경로 (MEASURE §2 · §3).

글자 모양: 값 줄이 라벨 줄 「앞」에 온다(값 → 라벨). 기간 글자 「YYYY.MM.DD ~ YYYY.MM.DD」 는
양끝 포함 날수로 window 를 정한다(예: 11.10 ~ 12.09 = 30d). 차트는 그림이라 읽지 않는다.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping, Sequence

from collector.textkit import (
    lines,
    metric,
    num_before,
    optional_page_file,
    page_file,
    parse_date,
    parse_duration_s,
    parse_num,
    text_after,
)
from collector.types import LayoutChanged, Metric, RawBundle

# 책 쪽 id 는 「book_<책 번호>」 — 번호는 사이트 설정의 변수(site.json vars)에서 온다.
# 과거 채우기 쪽「book_<번호>_d90」은 이 모양에 맞지 않아 책 목록에서 빠진다.
BOOK_PAGE = re.compile(r"book_[0-9]+")
# 과거 채우기 쪽 id: 「<책 쪽 id>_d90」 (backfill.mjs 가 만든다)
BACKFILL_SUFFIX = "_d90"
# 일별 차트: 첫 line 차트의 데이터 계열 이름 → 지표 키
LABEL_DATE = re.compile(r"(\d{1,2})/(\d{1,2})")
DAILY_SERIES = (
    ("페이지뷰", "channel.wikidocs.pageviews_daily"),
    ("방문자", "channel.wikidocs.visitors_daily"),
)
TOP_HEADER = "인기 페이지 TOP"
REFERRER_HEADER = "유입 경로 TOP"
PERIOD = re.compile(r"(.+?) ~ (.+)")
# 위키독스 기간 버튼: 7 · 30 · 60 · 90일. 날수가 버튼에서 3일을 넘게 떨어지면 모르는 기간이다.
WINDOW_BUTTONS = (7, 30, 60, 90)
WINDOW_TOLERANCE_DAYS = 3
STAT_LABELS = (
    ("총 페이지뷰", "channel.wikidocs.pageviews"),
    ("총 방문자", "channel.wikidocs.visitors"),
    ("평균 이탈률", "channel.wikidocs.bounce_pct"),
)


def _book_pages(bundle: RawBundle) -> list[str]:
    """매니페스트의 책 쪽 id 를 등장 순서대로 돌려준다. 과거 채우기 쪽은 뺀다."""
    pages = bundle.manifest.get("pages", [])
    ids = [page.get("id") for page in pages if isinstance(page, Mapping)]
    return [
        page_id for page_id in ids if isinstance(page_id, str) and BOOK_PAGE.fullmatch(page_id)
    ]


def _period(ls: Sequence[str], where: str) -> tuple[datetime.date, datetime.date]:
    """기간 글자를 찾아 시작 · 끝 날짜로 읽는다. 없으면 LayoutChanged."""
    for line in ls:
        match = PERIOD.fullmatch(line)
        if match is None:
            continue
        start = parse_date(match.group(1))
        end = parse_date(match.group(2))
        if start is not None and end is not None:
            return start, end
    raise LayoutChanged(f"{where}: 기간 글자 없음")


def _window_label(days: int, where: str) -> str:
    """양끝 포함 날수를 가장 가까운 기간 버튼(「30d」 꼴)으로 맞춘다.

    29일 · 31일도 30일 버튼이다. 어느 버튼에서도 3일을 넘게 떨어지면 LayoutChanged 를 던진다.
    """
    nearest = min(WINDOW_BUTTONS, key=lambda button: abs(button - days))
    if abs(nearest - days) > WINDOW_TOLERANCE_DAYS:
        raise LayoutChanged(f"{where}: 기간 길이가 버튼(7·30·60·90일)에 맞지 않음")
    return f"{nearest}d"


def _ranked(ls: Sequence[str], header: str, unit: str, where: str) -> list[tuple[str, float]]:
    """「헤더 TOP N」 뒤의 (순위 줄 · 이름 줄 · 「NN단위」 줄) 묶음을 읽는다.

    묶음이 없으면 빈 목록(선택 블록). 「단위」 줄이 아니면 묶음이 끝난 것으로 본다.
    """
    start = next((i for i, line in enumerate(ls) if line.startswith(header)), None)
    if start is None:
        return []
    rows: list[tuple[str, float]] = []
    i = start + 1
    while i + 2 < len(ls) and re.fullmatch(rf"[\d,]+{unit}", ls[i + 2]):
        value = parse_num(ls[i + 2])
        if value is None:
            raise LayoutChanged(f"{where}: 「{header}」 값이 숫자가 아님")
        rows.append((ls[i + 1], value))
        i += 3
    return rows


def _stay_sec(ls: Sequence[str], where: str) -> float:
    """평균 체류시간. 「65초」「3분 5초」처럼 단위가 있으면 초로, 없으면 숫자로 읽는다."""
    raw = text_after(ls, "평균 체류시간", where=where, offset=-1)
    value = parse_duration_s(raw)
    if value is None:
        value = parse_num(raw)
    if value is None:
        raise LayoutChanged(f"{where}: 「평균 체류시간」 값이 숫자가 아님")
    return value


def _chart_json(bundle: RawBundle, page_id: str) -> object | None:
    """쪽의 차트 원본(JSON)을 읽는다. 쪽이 실패했거나 차트 파일이 없으면 None (예전 원본 호환)."""
    pages = bundle.manifest.get("pages", [])
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, Mapping) and page.get("id") == page_id:
            name = (page.get("files") or {}).get("chart")
            if page.get("status") != "ok" or not isinstance(name, str):
                return None
            path = bundle.dir / name
            if not path.is_file():
                return None
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return None
    return None


def _label_date(label: object, start: datetime.date, end: datetime.date) -> datetime.date | None:
    """라벨 「MM/DD」 을 기간 안의 날짜로 바꾼다. 연도는 기간의 시작 · 끝 연도 중 기간에 드는 쪽.

    라벨이 아니거나 어느 연도로도 기간 안에 들지 않으면 None (12월 → 1월 넘김 처리 포함).
    """
    match = LABEL_DATE.fullmatch(label) if isinstance(label, str) else None
    if match is None:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    for year in sorted({start.year, end.year}):
        try:
            candidate = datetime.date(year, month, day)
        except ValueError:
            continue
        if start <= candidate <= end:
            return candidate
    return None


def _daily_series(
    bundle: RawBundle, page_id: str, ls: Sequence[str]
) -> dict[str, dict[datetime.date, float]]:
    """쪽 하나의 일별 두 계열. 규칙이 어긋나면 빈 사전 (그 쪽의 일별만 버린다).

    날짜는 라벨 「MM/DD」 자체로 정하고(연도는 기간 줄에서), 기간 안에 있고 엄격히 늘어나야 한다.
    라벨이 기간 날수보다 적은 것은 허용한다 — 빠진 날은 값을 만들지 않는다(0 으로 채우지 않는다).
    계열 값 수는 라벨 수와 같아야 한다. null 값은 그 날을 건너뛴다.
    """
    data = _chart_json(bundle, page_id)
    if not isinstance(data, list):
        return {}
    line = next((c for c in data if isinstance(c, dict) and c.get("type") == "line"), None)
    if line is None:
        return {}
    try:
        start, end = _period(ls, f"wikidocs/{page_id}")
    except LayoutChanged:
        return {}
    labels = line.get("labels")
    if not isinstance(labels, list) or not labels:
        return {}
    dates: list[datetime.date] = []
    for label in labels:
        day = _label_date(label, start, end)
        if day is None or (dates and day <= dates[-1]):
            return {}
        dates.append(day)
    datasets = line.get("datasets") if isinstance(line.get("datasets"), list) else []
    out: dict[str, dict[datetime.date, float]] = {}
    for name, key in DAILY_SERIES:
        ds = next((d for d in datasets if isinstance(d, dict) and d.get("label") == name), None)
        values = ds.get("data") if isinstance(ds, dict) else None
        if not isinstance(values, list) or len(values) != len(dates):
            return {}
        series: dict[datetime.date, float] = {}
        for day, value in zip(dates, values, strict=True):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return {}
            series[day] = float(value)
        out[key] = series
    return out


def _daily_metrics(bundle: RawBundle, page_id: str, ls: Sequence[str], book: str) -> list[Metric]:
    """책 하나의 일별 지표. 평소 쪽(30일 안팎)과 과거 채우기 쪽(90일)을 합친다.

    같은 날은 평소 쪽을 쓴다.

    과거 채우기 쪽이 없거나 실패했으면 평소 쪽만 쓴다. 일별 차트가 없으면 빈 목록.
    """
    backfill_id = f"{page_id}{BACKFILL_SUFFIX}"
    merged: dict[str, dict[datetime.date, float]] = {key: {} for _, key in DAILY_SERIES}
    try:
        backfill_text = optional_page_file(bundle, backfill_id, "text")
    except LayoutChanged:
        backfill_text = None
    if backfill_text is not None:
        older = _daily_series(bundle, backfill_id, lines(backfill_text))
        for key, series in older.items():
            merged[key].update(series)
    for key, series in _daily_series(bundle, page_id, ls).items():
        merged[key].update(series)
    out: list[Metric] = []
    for _, key in DAILY_SERIES:
        for day in sorted(merged[key]):
            out.append(metric(bundle, key, merged[key][day], ref_date=day, dims={"book": book}))
    return out


def _block(
    bundle: RawBundle,
    ls: Sequence[str],
    where: str,
    book: str,
    ref: str,
    window: str,
) -> list[Metric]:
    """권 하나의 지표 묶음 — 통계 4 · 인기 페이지 · 유입 경로."""
    base = {"book": book, "window": window}
    out = [
        metric(bundle, key, num_before(ls, label, where=where), ref_date=ref, dims=base)
        for label, key in STAT_LABELS
    ]
    out.append(
        metric(
            bundle,
            "channel.wikidocs.avg_stay_sec",
            _stay_sec(ls, where),
            ref_date=ref,
            dims=base,
        )
    )
    # 같은 책 · 기간 안에 제목이 같은 페이지가 여럿이면 등장 순서대로 「 #2」「 #3」을 붙인다.
    seen: dict[str, int] = {}
    for title, views in _ranked(ls, TOP_HEADER, "뷰", where):
        seen[title] = seen.get(title, 0) + 1
        page = title if seen[title] == 1 else f"{title} #{seen[title]}"
        dims = {**base, "page": page}
        out.append(
            metric(bundle, "channel.wikidocs.top_page_views", views, ref_date=ref, dims=dims)
        )
    for source, sessions in _ranked(ls, REFERRER_HEADER, "세션", where):
        dims = {**base, "source": source}
        out.append(
            metric(bundle, "channel.wikidocs.referrer_sessions", sessions, ref_date=ref, dims=dims)
        )
    return out


def extract(bundle: RawBundle) -> list[Metric]:
    """매니페스트의 책 쪽 전부의 통계 · 인기 페이지 · 유입 경로를 지표로 바꾼다.

    Args:
        bundle: 위키독스 하루치 원본.

    Returns:
        지표 목록(권마다 통계 4 · 인기 페이지 · 유입 경로).

    Raises:
        LayoutChanged: 책 쪽이 하나도 없거나, 쪽 · 기간 · 필수 통계 라벨이 없거나
            값을 못 읽을 때.
    """
    book_pages = _book_pages(bundle)
    if not book_pages:
        raise LayoutChanged("wikidocs: 책 쪽이 매니페스트에 없음")
    metrics: list[Metric] = []
    for page_id in book_pages:
        where = f"wikidocs/{page_id}"
        ls = lines(page_file(bundle, page_id, "text"))
        start, end = _period(ls, where)
        # 양끝 포함 날수: 11.10 ~ 12.09 는 30일
        days = (end - start).days + 1
        ref = f"{start.isoformat()}..{end.isoformat()}"
        window = _window_label(days, where)
        book = page_id.removeprefix("book_")
        metrics.extend(_block(bundle, ls, where, book, ref, window))
        metrics.extend(_daily_metrics(bundle, page_id, ls, book))
    return metrics
