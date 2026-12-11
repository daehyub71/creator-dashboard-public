"""네이버 블로그 화면 원본 → 지표 (SPEC T2-5).

- today: 실시간 값(조회수 · 동영상 재생수 · 공감 · 댓글 · 이웃증감)과 게시물 조회수 순위.
  날짜는 쪽 맨 위의 날짜 줄에서 읽는다. 조회수만 필수.
- visit_pv · visit · uv: 날짜 표. 열 이름으로 찾고, 날짜 줄마다 지표를 하나씩 만든다.
  표 안의 값 열은 필수(없으면 LayoutChanged).
- home: 본문 글자가 비어 있으므로 스냅샷을 읽어 AI 브리핑 인용 수를 찾는다(선택).
- 과거 채우기: 표 쪽마다 「<쪽id>_prev」 로 시작하는 성공한 쪽의 표도 같은 방법으로 읽는다.
  같은 날짜 · 지표는 평소 쪽이 이긴다. 과거 표에 행이 없어도 오류가 아니다.
"""

from __future__ import annotations

import datetime
import re

from collector.textkit import (
    backfill_files,
    lines,
    merge_backfill,
    metric,
    page_file,
    parse_date,
    parse_num,
)
from collector.types import LayoutChanged, Metric, RawBundle

PREFIX = "channel.naver_blog"
_NUMERIC_LINE = re.compile(r"[+\-−]?\d[\d,]*(?:\.\d+)?\s*(?:천|만|억|K|M)?")
_POST_ROW = re.compile(r"(\d+)\t(.+)\t(\d[\d,]*)")
_CITATION = re.compile(r'"([^"]*인용[^"]*)"')
_DATE_HEADER = "날짜"

# 표 쪽 id → (열 이름, 지표 이름) 목록. 첫 항목의 열은 필수, 나머지는 있으면 읽는다.
_TABLES: dict[str, tuple[tuple[str, str], ...]] = {
    "visit_pv": (
        ("전체", "pv_daily"),
        ("피이웃", "pv_neighbor"),
        ("서로이웃", "pv_mutual"),
        ("기타", "pv_other"),
    ),
    "visit": (("방문 횟수", "visits"),),
    "uv": (("전체", "uv"),),
}


def extract(bundle: RawBundle) -> list[Metric]:
    """네이버 블로그 원본 묶음에서 지표 목록을 만든다.

    Args:
        bundle: 하루 · 사이트 원본 묶음.

    Returns:
        지표 목록.

    Raises:
        LayoutChanged: 필수 값 · 표를 찾지 못했을 때.
    """
    metrics = _today_metrics(bundle)
    for page_id in _TABLES:
        metrics += _table_metrics(bundle, page_id)
    metrics += _citation_metrics(bundle)
    return metrics


def _today_metrics(bundle: RawBundle) -> list[Metric]:
    """오늘 화면: 실시간 값과 게시물 조회수 순위. 날짜는 쪽 맨 위 날짜 줄."""
    ls = lines(page_file(bundle, "today", "text"))
    day = _header_date(ls)
    out = [metric(bundle, f"{PREFIX}.pv", _required_near(ls, "조회수"), ref_date=day)]
    optional = (
        ("video_plays", "동영상 재생수"),
        ("likes", "공감수"),
        ("comments", "댓글수"),
        ("neighbor_delta", "이웃증감수"),
    )
    for short, label in optional:
        value = _near(ls, label)
        if value is not None:
            out.append(metric(bundle, f"{PREFIX}.{short}", value, ref_date=day))
    out += _post_rank_metrics(bundle, ls, day)
    return out


def _header_date(ls: list[str]) -> datetime.date:
    """쪽 맨 위의 첫 날짜 줄. 없으면 LayoutChanged."""
    for line in ls:
        day = parse_date(line)
        if day is not None:
            return day
    raise LayoutChanged("today: 날짜 줄 없음")


def _near(ls: list[str], label: str) -> float | None:
    """라벨 다음 세 줄 안의 첫 숫자 줄. 없으면 None."""
    try:
        at = ls.index(label)
    except ValueError:
        return None
    for line in ls[at + 1 : at + 4]:
        if _NUMERIC_LINE.fullmatch(line):
            return parse_num(line)
    return None


def _required_near(ls: list[str], label: str) -> float:
    """라벨 주변의 숫자. 없으면 LayoutChanged."""
    value = _near(ls, label)
    if value is None:
        raise LayoutChanged(f"today: 「{label}」 값 없음")
    return value


def _post_rank_metrics(bundle: RawBundle, ls: list[str], day: datetime.date) -> list[Metric]:
    """게시물별 조회수 표의 행(순위 · 제목 · 조회수). 표가 없으면 빈 목록."""
    if "게시물별 조회수" not in ls:
        return []
    start = ls.index("게시물별 조회수")
    out: list[Metric] = []
    for line in ls[start + 1 :]:
        if line == "더보기":
            break
        match = _POST_ROW.fullmatch(line)
        if match is None:
            continue
        rank, title, views = match.groups()
        value = parse_num(views)
        if value is None:
            raise LayoutChanged("today: 게시물 조회수 칸이 숫자가 아님")
        dims = {"rank": rank, "title": title}
        out.append(metric(bundle, f"{PREFIX}.post_pv", value, ref_date=day, dims=dims))
    return out


def _table_metrics(bundle: RawBundle, page_id: str) -> list[Metric]:
    """날짜 표 한 쪽(평소 + 과거 채우기). 평소 쪽의 날짜가 이긴다."""
    normal = _table_rows(bundle, page_id, page_file(bundle, page_id, "text"), allow_empty=False)
    extra: list[Metric] = []
    for _back_id, text in backfill_files(bundle, f"{page_id}_prev", "text"):
        extra += _table_rows(bundle, page_id, text, allow_empty=True)
    return merge_backfill(normal, extra)


def _table_rows(
    bundle: RawBundle, page_id: str, source: str, *, allow_empty: bool
) -> list[Metric]:
    """날짜 표 글자 한 개에서 날짜 줄마다 열별 지표 하나씩(열은 이름으로 찾는다)."""
    ls = lines(source)
    header = _table_header(ls, page_id)
    spec = _TABLES[page_id]
    columns: dict[str, int] = {}
    for name, _short in spec:
        if name in header:
            columns[name] = header.index(name)
    first_name = spec[0][0]
    if first_name not in columns:
        raise LayoutChanged(f"{page_id}: 열 「{first_name}」 없음")

    out: list[Metric] = []
    rows = 0
    for line in ls:
        # 탭이 없는 줄은 표 행이 아니다. lines() 가 줄 끝 탭을 지우므로 짧은 행은 빈 칸으로 채운다.
        if "\t" not in line:
            continue
        cells = line.split("\t")
        if len(cells) > len(header):
            continue
        cells += [""] * (len(header) - len(cells))
        day = parse_date(cells[0])
        if day is None:
            continue
        rows += 1
        for name, short in spec:
            index = columns.get(name)
            if index is None or cells[index] == "":
                continue  # 빈 칸은 지표가 아니다(0 으로 채우지 않는다)
            value = parse_num(cells[index])
            if value is None:
                raise LayoutChanged(f"{page_id}: 「{name}」 칸이 숫자가 아님")
            out.append(metric(bundle, f"{PREFIX}.{short}", value, ref_date=day))
    if rows == 0 and not allow_empty:
        raise LayoutChanged(f"{page_id}: 날짜 표 행 없음")
    return out


def _table_header(ls: list[str], page_id: str) -> list[str]:
    """「날짜」로 시작하는 첫 표 머리 줄의 열 이름. 없으면 LayoutChanged."""
    for line in ls:
        cells = [cell.strip() for cell in line.split("\t")]
        if cells and cells[0] == _DATE_HEADER and len(cells) > 1:
            return cells
    raise LayoutChanged(f"{page_id}: 날짜 표 머리 없음")


def _citation_metrics(bundle: RawBundle) -> list[Metric]:
    """블로그 홈 스냅샷의 AI 브리핑 누적 인용 수(선택). 없으면 빈 목록."""
    try:
        text = page_file(bundle, "home", "snapshot")
    except LayoutChanged:
        return []
    for line in lines(text):
        match = _CITATION.search(line)
        if match is None:
            continue
        value = parse_num(match.group(1))
        if value is not None:
            return [metric(bundle, f"{PREFIX}.ai_citations", value)]
    return []
