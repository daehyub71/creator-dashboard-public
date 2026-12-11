"""유튜브 API 원본 → 지표 (SPEC T2-2).

원본은 raw/<날짜>/youtube/api/<이름>.json 의 body 를 읽는다.
분석 표는 열 이름으로 찾고 위치로 찾지 않는다. 선택 파일이 없거나 실패(2xx 아님) 응답이면
건너뛴다. 필수 값이 없거나 모양이 다르면 LayoutChanged 를 던진다.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from collector.textkit import lines, metric, page_file, parse_date, parse_num
from collector.types import LayoutChanged, Metric, RawBundle

API_DIR = "api"
PREFIX = "channel.youtube"
_VIDEO_FILE = re.compile(r"videos_(\d+)")
_WINDOW_FILE = re.compile(r"an_videos(?:_p(\d+))?")
_NUMBER_TEXT = re.compile(r"-?\d+(?:\.\d+)?")
_NUMERIC_LINE = re.compile(r"[+\-−]?\d[\d,]*(?:\.\d+)?\s*(?:천|만|억|K|M)?")
REALTIME_LABEL = "48시간 조회수"

# 일별 보고서: (열 이름, 지표 이름)
DAILY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("views", "views"),
    ("estimatedMinutesWatched", "watch_minutes"),
    ("averageViewDuration", "avg_view_duration_s"),
    ("averageViewPercentage", "avg_view_pct"),
    ("subscribersGained", "subs_gained"),
    ("subscribersLost", "subs_lost"),
    ("likes", "likes"),
    ("comments", "comments"),
    ("shares", "shares"),
)
# 영상별 기간 보고서: (열 이름, 지표 이름)
WINDOW_VIDEO_COLUMNS: tuple[tuple[str, str], ...] = (
    ("views", "window_video_views"),
    ("estimatedMinutesWatched", "window_video_minutes"),
    ("averageViewPercentage", "window_video_avg_view_pct"),
)
# 영상 통계: (statistics 필드, 지표 이름)
VIDEO_STATISTICS: tuple[tuple[str, str], ...] = (
    ("viewCount", "video_views"),
    ("likeCount", "video_likes"),
    ("commentCount", "video_comments"),
)


@dataclass(frozen=True)
class _Response:
    """저장된 응답 하나(성공 응답만)."""

    name: str
    url: str
    body: dict[str, Any]


@dataclass(frozen=True)
class _Table:
    """분석 표 — 열 이름 → 위치 와 행 목록."""

    columns: dict[str, int]
    rows: list[list[Any]]


def extract(bundle: RawBundle) -> list[Metric]:
    """유튜브 원본 묶음에서 지표 목록을 만든다.

    Args:
        bundle: 하루 · 사이트 원본 묶음.

    Returns:
        지표 목록.

    Raises:
        LayoutChanged: 필수 원본이 없거나 값 · 열 모양이 다를 때.
    """
    metrics = _channel_metrics(bundle)
    metrics += _daily_metrics(bundle)
    metrics += _video_metrics(bundle)
    metrics += _window_video_metrics(bundle)
    metrics += _breakdown_metrics(
        bundle, "an_traffic", "insightTrafficSourceType", "source", "traffic_views"
    )
    metrics += _breakdown_metrics(
        bundle, "an_content_type", "creatorContentType", "type", "content_type_views"
    )
    metrics += _overview_metrics(bundle)
    return metrics


def _load(bundle: RawBundle, name: str) -> _Response | None:
    """응답 파일을 읽는다. 파일이 없거나 성공 상태가 아니면 None.

    Raises:
        LayoutChanged: 파일 JSON 이 깨졌거나 본문이 객체가 아닐 때.
    """
    path = bundle.dir / API_DIR / f"{name}.json"
    if not path.is_file():
        return None
    try:
        record: Any = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise LayoutChanged(f"{name}: 원본 JSON 이 깨짐") from None
    if not isinstance(record, dict):
        raise LayoutChanged(f"{name}: 원본 모양이 다름")
    status = record.get("status")
    if not isinstance(status, int) or not 200 <= status < 300:
        return None
    body = record.get("body")
    if not isinstance(body, dict):
        raise LayoutChanged(f"{name}: 본문이 객체가 아님")
    url = record.get("url")
    return _Response(name=name, url=url if isinstance(url, str) else "", body=body)


def _require(bundle: RawBundle, name: str) -> _Response:
    """반드시 있어야 하는 응답. 없으면 LayoutChanged."""
    resp = _load(bundle, name)
    if resp is None:
        raise LayoutChanged(f"{name}: 원본 없음")
    return resp


def _to_number(value: object, where: str) -> float | None:
    """통계 값을 숫자로. 없으면 None, 숫자 모양이 아니면 LayoutChanged."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise LayoutChanged(f"{where}: 숫자가 아닌 값")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and _NUMBER_TEXT.fullmatch(value):
        return float(value)
    raise LayoutChanged(f"{where}: 숫자가 아닌 값")


def _items(body: dict[str, Any]) -> list[dict[str, Any]]:
    """응답의 items 중 객체인 것만."""
    raw = body.get("items")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _as_dict(value: object) -> dict[str, Any]:
    """dict 가 아니면 빈 dict."""
    return value if isinstance(value, dict) else {}


def _channel_metrics(bundle: RawBundle) -> list[Metric]:
    """채널 구독자 · 누적 조회 · 영상 수."""
    resp = _require(bundle, "channels")
    items = _items(resp.body)
    if not items:
        raise LayoutChanged("channels: 채널 항목 없음")
    raw_stats = items[0].get("statistics")
    if not isinstance(raw_stats, dict):
        raise LayoutChanged("channels: statistics 없음")
    pairs = (
        ("subscribers", "subscriberCount"),
        ("views_total", "viewCount"),
        ("video_count", "videoCount"),
    )
    out: list[Metric] = []
    for short, field in pairs:
        value = _to_number(raw_stats.get(field), f"channels.{field}")
        if value is not None:
            out.append(metric(bundle, f"{PREFIX}.{short}", value))
    return out


def _table(resp: _Response) -> _Table:
    """분석 표의 열 이름 위치와 행을 만든다."""
    headers = resp.body.get("columnHeaders")
    if not isinstance(headers, list):
        raise LayoutChanged(f"{resp.name}: 열 이름 없음")
    columns: dict[str, int] = {}
    for index, header in enumerate(headers):
        if isinstance(header, dict) and isinstance(header.get("name"), str):
            columns[header["name"]] = index
    raw_rows = resp.body.get("rows", [])  # 빈 보고서는 rows 가 없다
    if not isinstance(raw_rows, list):
        raise LayoutChanged(f"{resp.name}: rows 모양이 다름")
    rows: list[list[Any]] = []
    for row in raw_rows:
        if not isinstance(row, list):
            raise LayoutChanged(f"{resp.name}: 행 모양이 다름")
        rows.append(row)
    return _Table(columns=columns, rows=rows)


def _column(table: _Table, column: str, where: str) -> int:
    """필수 열의 위치. 없으면 LayoutChanged."""
    index = table.columns.get(column)
    if index is None:
        raise LayoutChanged(f"{where}: 열 「{column}」 없음")
    return index


def _cell(row: list[Any], index: int, where: str) -> Any:
    """행의 칸. 칸이 모자라면 LayoutChanged."""
    if index >= len(row):
        raise LayoutChanged(f"{where}: 칸 수가 모자람")
    return row[index]


def _number_cell(row: list[Any], table: _Table, column: str, where: str) -> float:
    """필수 열의 숫자 칸."""
    value = _cell(row, _column(table, column, where), where)
    number = _to_number(value, f"{where}.{column}")
    if number is None:
        raise LayoutChanged(f"{where}: 「{column}」 값 없음")
    return number


def _text_cell(row: list[Any], table: _Table, column: str, where: str) -> str:
    """필수 열의 글자 칸."""
    value = _cell(row, _column(table, column, where), where)
    if not isinstance(value, str) or not value:
        raise LayoutChanged(f"{where}: 「{column}」 글자 값 없음")
    return value


def _period(resp: _Response) -> str:
    """url 의 startDate..endDate 기간 문자열. 없으면 LayoutChanged."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(resp.url).query)
    start = query.get("startDate", [""])[0]
    end = query.get("endDate", [""])[0]
    if not start or not end:
        raise LayoutChanged(f"{resp.name}: 기간 파라미터 없음")
    return f"{start}..{end}"


def _daily_metrics(bundle: RawBundle) -> list[Metric]:
    """일별 보고서: 날짜마다 지표를 하나씩."""
    resp = _load(bundle, "an_daily")
    if resp is None:
        return []
    table = _table(resp)
    out: list[Metric] = []
    for row in table.rows:
        day = _text_cell(row, table, "day", resp.name)
        values: dict[str, float] = {}
        for column, short in DAILY_COLUMNS:
            if column in table.columns:
                values[short] = _number_cell(row, table, column, resp.name)
        if "subs_gained" in values and "subs_lost" in values:
            values["subs_net"] = values["subs_gained"] - values["subs_lost"]
        for short, value in values.items():
            out.append(metric(bundle, f"{PREFIX}.{short}", value, ref_date=day))
    return out


def _video_files(bundle: RawBundle) -> list[_Response]:
    """videos_<번호>.json 을 번호 순서대로 읽는다(실패 응답은 뺀다)."""
    api_dir = bundle.dir / API_DIR
    if not api_dir.is_dir():
        return []
    numbered: list[tuple[int, str]] = []
    for path in api_dir.glob("videos_*.json"):
        match = _VIDEO_FILE.fullmatch(path.stem)
        if match is not None:
            numbered.append((int(match.group(1)), path.stem))
    responses: list[_Response] = []
    for _number, name in sorted(numbered):
        resp = _load(bundle, name)
        if resp is not None:
            responses.append(resp)
    return responses


def _window_files(bundle: RawBundle) -> list[_Response]:
    """an_videos.json · an_videos_p2.json ... 을 쪽 번호 순서대로 읽는다(실패 응답은 뺀다)."""
    api_dir = bundle.dir / API_DIR
    if not api_dir.is_dir():
        return []
    numbered: list[tuple[int, str]] = []
    for path in api_dir.glob("an_videos*.json"):
        match = _WINDOW_FILE.fullmatch(path.stem)
        if match is not None:
            numbered.append((int(match.group(1) or 1), path.stem))
    responses: list[_Response] = []
    for _number, name in sorted(numbered):
        resp = _load(bundle, name)
        if resp is not None:
            responses.append(resp)
    return responses


def _video_metrics(bundle: RawBundle) -> list[Metric]:
    """영상마다 통계 · 제목 · 게시일(글자). 같은 영상이 여러 파일에 있으면 먼저 나온 쪽만 쓴다."""
    out: list[Metric] = []
    seen: set[str] = set()
    for resp in _video_files(bundle):
        for item in _items(resp.body):
            video_id = item.get("id")
            if not isinstance(video_id, str) or not video_id:
                raise LayoutChanged(f"{resp.name}: 영상 id 없음")
            if video_id in seen:
                continue
            seen.add(video_id)
            dims = {"video": video_id}
            stats = _as_dict(item.get("statistics"))
            for field, short in VIDEO_STATISTICS:
                value = _to_number(stats.get(field), f"{resp.name}.{field}")
                if value is not None:
                    out.append(metric(bundle, f"{PREFIX}.{short}", value, dims=dims))
            snippet = _as_dict(item.get("snippet"))
            title = snippet.get("title")
            if isinstance(title, str):
                out.append(metric(bundle, f"{PREFIX}.video_title", title, dims=dims))
            published = snippet.get("publishedAt")
            published_day = parse_date(published) if isinstance(published, str) else None
            if published_day is not None:
                out.append(
                    metric(
                        bundle,
                        f"{PREFIX}.video_published",
                        published_day.isoformat(),
                        dims=dims,
                    )
                )
    return out


def _window_video_metrics(bundle: RawBundle) -> list[Metric]:
    """기간 영상별 보고서(쪽 여러 개): ref_date 는 url 의 기간. 같은 영상은 먼저 나온 쪽만 쓴다."""
    out: list[Metric] = []
    seen: set[str] = set()
    for resp in _window_files(bundle):
        table = _table(resp)
        window = _period(resp)
        for row in table.rows:
            video_id = _text_cell(row, table, "video", resp.name)
            if video_id in seen:
                continue
            seen.add(video_id)
            dims = {"video": video_id}
            for column, short in WINDOW_VIDEO_COLUMNS:
                if column in table.columns:
                    value = _number_cell(row, table, column, resp.name)
                    out.append(
                        metric(bundle, f"{PREFIX}.{short}", value, ref_date=window, dims=dims)
                    )
    return out


def _breakdown_metrics(
    bundle: RawBundle,
    name: str,
    dimension: str,
    dim_key: str,
    short: str,
) -> list[Metric]:
    """차원 하나로 나눈 조회(유입 경로 · 콘텐츠 종류). ref_date 는 url 의 기간."""
    resp = _load(bundle, name)
    if resp is None:
        return []
    table = _table(resp)
    window = _period(resp)
    out: list[Metric] = []
    for row in table.rows:
        label = _text_cell(row, table, dimension, resp.name)
        value = _number_cell(row, table, "views", resp.name)
        out.append(
            metric(
                bundle,
                f"{PREFIX}.{short}",
                value,
                ref_date=window,
                dims={dim_key: label},
            )
        )
    return out


def _overview_metrics(bundle: RawBundle) -> list[Metric]:
    """화면 보조: 분석 개요 쪽의 채널 48시간 조회수(선택). 없으면 건너뛴다.

    정확한 라벨 「48시간 조회수」 다음 줄이 숫자일 때만 읽는다. 대시보드의
    「지난 48시간 · 조회수」는 인기 콘텐츠 한 편의 값이라 읽지 않는다.
    """
    try:
        ls = lines(page_file(bundle, "overview", "text"))
    except LayoutChanged:
        return []
    for i, line in enumerate(ls[:-1]):
        if line == REALTIME_LABEL and _NUMERIC_LINE.fullmatch(ls[i + 1]):
            value = parse_num(ls[i + 1])
            if value is not None:
                return [metric(bundle, f"{PREFIX}.views_48h", value)]
    return []
