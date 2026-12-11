"""추출기 공용 도구 — 화면 글자에서 숫자 · 날짜 · 라벨 옆 값을 읽는다 (PLAN §3.2).

화면 글자는 대개 「라벨 다음 줄에 값」(인스타 · 유튜브) 또는 「값 다음 줄에 라벨」(위키독스)
모양이다. 필수 값을 못 읽으면 LayoutChanged 를 던진다 — 0 으로 채우지 않는다(SPEC N5).
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence

from collector.types import LayoutChanged, Metric, RawBundle

_UNITS = {"천": 1_000.0, "만": 10_000.0, "억": 100_000_000.0, "K": 1_000.0, "M": 1_000_000.0}
_NUM = re.compile(r"([+\-−]?)\s*(\d[\d,]*(?:\.\d+)?)\s*(천|만|억|K|M)?")
_DATE = re.compile(r"(\d{4})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})")
_KEY = re.compile(r"^(channel|sales|life)\.[a-z0-9_]+\.[a-z0-9_]+$")


def lines(text: str) -> list[str]:
    """줄마다 앞뒤 공백을 벗기고 빈 줄을 뺀다."""
    return [s for s in (raw.strip() for raw in text.splitlines()) if s]


def parse_num(text: str) -> float | None:
    """글자 속 첫 숫자를 읽는다. 「1,234」「5.7만」「12.3%」「65초」「91뷰」「-9」「₩1,200」.

    Returns:
        숫자. 숫자가 없으면 None.
    """
    m = _NUM.search(text)
    if m is None:
        return None
    sign, digits, unit = m.groups()
    value = float(digits.replace(",", ""))
    if unit:
        value *= _UNITS[unit]
    return -value if sign in ("-", "−") else value


def parse_date(text: str) -> datetime.date | None:
    """「2026.12.09」「2026.12.09.」「2026-12-09」「2026. 12. 9.」 꼴의 첫 날짜. 없으면 None."""
    m = _DATE.search(text)
    if m is None:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_duration_s(text: str) -> float | None:
    """「1:23」「1:02:03」「65초」「3분 5초」「1시간 2분」을 초로. 못 읽으면 None."""
    t = text.strip()
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", t):
        total = 0.0
        for part in t.split(":"):
            total = total * 60 + int(part)
        return total
    found = False
    total = 0.0
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(시간|분|초)", t):
        found = True
        total += float(amount) * {"시간": 3600.0, "분": 60.0, "초": 1.0}[unit]
    return total if found else None


def _index(ls: Sequence[str], label: str, where: str) -> int:
    for i, s in enumerate(ls):
        if s == label:
            return i
    raise LayoutChanged(f"{where}: 라벨 없음 「{label}」")


def text_after(ls: Sequence[str], label: str, *, where: str, offset: int = 1) -> str:
    """label 과 같은 첫 줄에서 offset 줄 뒤의 글자. 없으면 LayoutChanged."""
    i = _index(ls, label, where) + offset
    if not 0 <= i < len(ls):
        raise LayoutChanged(f"{where}: 「{label}」 뒤에 값 없음")
    return ls[i]


def num_after(ls: Sequence[str], label: str, *, where: str, offset: int = 1) -> float:
    """label 뒤 offset 줄의 숫자. 못 읽으면 LayoutChanged."""
    value = parse_num(text_after(ls, label, where=where, offset=offset))
    if value is None:
        raise LayoutChanged(f"{where}: 「{label}」 뒤가 숫자가 아님")
    return value


def num_before(ls: Sequence[str], label: str, *, where: str) -> float:
    """label 바로 앞 줄의 숫자(값 → 라벨 순서 화면). 못 읽으면 LayoutChanged."""
    return num_after(ls, label, where=where, offset=-1)


def page_file(bundle: RawBundle, page_id: str, kind: str = "text") -> str:
    """매니페스트에 적힌 쪽의 원본 파일을 읽는다. 쪽 · 파일이 없으면 LayoutChanged.

    Args:
        bundle: 하루 · 사이트 원본 묶음.
        page_id: site.json 의 쪽 id(사용자 정의 쪽 id 포함).
        kind: "text" · "snapshot" · "screenshot" · "download" 등 files 키.
    """
    pages = bundle.manifest.get("pages", [])
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, Mapping) and page.get("id") == page_id:
            name = (page.get("files") or {}).get(kind)
            if page.get("status") == "ok" and isinstance(name, str):
                path = bundle.dir / name
                if path.is_file():
                    return path.read_text(encoding="utf-8")
            break
    raise LayoutChanged(f"{bundle.site}/{page_id}: {kind} 원본 없음")


def optional_page_file(bundle: RawBundle, page_id: str, kind: str) -> str | None:
    """과거 채우기 쪽처럼 없어도 되는 쪽의 원본 글자. 쪽이 없거나 실패했으면 None.

    쪽은 있는데 파일이 없으면 LayoutChanged 다(평소 쪽과 같은 규칙).
    """
    pages = bundle.manifest.get("pages", [])
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, Mapping) and page.get("id") == page_id:
            if page.get("status") != "ok":
                return None
            return page_file(bundle, page_id, kind)
    return None


def backfill_files(bundle: RawBundle, prefix: str, kind: str) -> list[tuple[str, str]]:
    """접두어로 시작하고 성공한 과거 채우기 쪽의 (쪽 id, 원본 글자) 목록(쪽 id 순).

    Args:
        bundle: 하루 · 사이트 원본 묶음.
        prefix: 쪽 id 접두어(예: "visit_pv_prev").
        kind: "text" · "snapshot" 등 files 키.

    Returns:
        쪽 id 오름차순 목록. 파일 이름이 없는 쪽은 뺀다.
    """
    pages = bundle.manifest.get("pages", [])
    found: list[tuple[str, str]] = []
    for page in pages if isinstance(pages, list) else []:
        if not isinstance(page, Mapping) or page.get("status") != "ok":
            continue
        page_id = page.get("id")
        if not isinstance(page_id, str) or not page_id.startswith(prefix):
            continue
        name = (page.get("files") or {}).get(kind)
        if not isinstance(name, str):
            continue
        path = bundle.dir / name
        if path.is_file():
            found.append((page_id, path.read_text(encoding="utf-8")))
    return sorted(found, key=lambda item: item[0])


def _identity(metric_row: Metric) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    """지표의 같음 기준: (키 · 기준일 · 차원)."""
    return (metric_row.key, metric_row.ref_date, tuple(sorted(metric_row.dims.items())))


def merge_backfill(normal: Sequence[Metric], extra: Sequence[Metric]) -> list[Metric]:
    """평소 쪽 지표에 과거 채우기 지표를 더한다. 같은 (키 · 기준일 · 차원)은 평소 쪽이 이긴다.

    과거 쪽 안의 중복도 처음 것만 남긴다(배치 안 중복은 DB 기본 키를 깨므로 여기서 거른다).

    Args:
        normal: 평소 쪽에서 뽑은 지표.
        extra: 과거 채우기 쪽에서 뽑은 지표.

    Returns:
        평소 지표 뒤에 겹치지 않는 과거 지표를 붙인 목록.
    """
    seen = {_identity(metric_row) for metric_row in normal}
    merged = list(normal)
    for metric_row in extra:
        identity = _identity(metric_row)
        if identity in seen:
            continue
        seen.add(identity)
        merged.append(metric_row)
    return merged


def metric(
    bundle: RawBundle,
    key: str,
    value: float | str,
    *,
    ref_date: str | datetime.date | None = None,
    dims: Mapping[str, str] | None = None,
) -> Metric:
    """Metric 하나를 만든다. ref_date 생략 = 모은 날. key 는 `<분류>.<사이트>.<이름>`.

    Raises:
        ValueError: key 모양이 틀렸거나 key 의 사이트가 bundle.site 와 다를 때.
    """
    if not _KEY.fullmatch(key) or key.split(".")[1] != bundle.site:
        raise ValueError(f"지표 키 모양이 틀림: {key}")
    ref = ref_date.isoformat() if isinstance(ref_date, datetime.date) else ref_date
    is_num = isinstance(value, (int, float))
    return Metric(
        obs_date=bundle.obs_date,
        ref_date=ref or bundle.obs_date.isoformat(),
        site=bundle.site,
        key=key,
        dims=dict(dims or {}),
        value_num=float(value) if is_num else None,
        value_text=None if is_num else str(value),
    )
