"""애드포스트 추출기 — 수입 보고서 다운로드 CSV 의 날짜별 지표 (MEASURE §2 · §3).

CSV 가 원본 기준이다(글자 쪽은 읽지 않는다). 머리글은 고정이고, 미디어명이 「-」 인 날은
데이터가 없는 날이므로 건너뛴다. 미디어 행의 값이 비면 0 으로 채우지 않고 LayoutChanged.

과거 채우기 쪽(`revenue_backfill`)이 성공했으면 같은 형식으로 읽어 더한다. 같은 날의 지표는
평소 쪽이 이긴다. 과거 쪽이 없거나 실패했으면 평소 결과와 같다.
"""

from __future__ import annotations

import csv
import datetime
import io
from collections.abc import Sequence

from collector.textkit import merge_backfill, metric, optional_page_file, page_file, parse_num
from collector.types import LayoutChanged, Metric, RawBundle

PAGE_ID = "revenue"
BACKFILL_PAGE_ID = "revenue_backfill"
HEADER = ("날짜", "미디어명", "노출수", "클릭수", "클릭률(CTR)", "수입예정액(원)")
NO_DATA_MEDIA = "-"
BOM = "﻿"


def _day(text: str) -> datetime.date:
    """「YYYYMMDD」 를 날짜로. 아니면 LayoutChanged."""
    try:
        return datetime.datetime.strptime(text.strip(), "%Y%m%d").date()
    except ValueError as exc:
        raise LayoutChanged("revenue: 날짜 열이 YYYYMMDD 가 아님") from exc


def _num(text: str, label: str) -> float:
    """미디어 행의 숫자 칸. 비었거나 숫자가 아니면 LayoutChanged."""
    value = parse_num(text)
    if value is None:
        raise LayoutChanged(f"revenue: 「{label}」 칸이 숫자가 아님")
    return value


def extract(bundle: RawBundle) -> list[Metric]:
    """다운로드 CSV 를 날짜 · 미디어 행마다 지표 4개로 바꾼다(dims `media`).

    Args:
        bundle: 애드포스트 하루치 원본(다운로드 파일 포함).

    Returns:
        지표 목록. 미디어 행 하나당 노출수 · 클릭수 · CTR · 수입 4개.

    Raises:
        LayoutChanged: 다운로드 파일이 없거나 머리글 · 날짜 · 숫자 칸이 맞지 않을 때.
    """
    metrics = _csv_metrics(bundle, page_file(bundle, PAGE_ID, "download"))
    backfill_text = optional_page_file(bundle, BACKFILL_PAGE_ID, "download")
    if backfill_text is None:
        return metrics
    return merge_backfill(metrics, _csv_metrics(bundle, backfill_text))


def _csv_metrics(bundle: RawBundle, source: str) -> list[Metric]:
    """다운로드 CSV 글자 한 개를 날짜 · 미디어 행마다 지표 4개로 바꾼다.

    Raises:
        LayoutChanged: 머리글 · 열 수 · 날짜 · 숫자 칸이 맞지 않을 때.
    """
    text = source.removeprefix(BOM)
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or tuple(rows[0]) != HEADER:
        raise LayoutChanged("revenue: 다운로드 머리글이 예상과 다름")

    metrics: list[Metric] = []
    seen: set[tuple[datetime.date, str]] = set()
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(HEADER):
            raise LayoutChanged("revenue: 다운로드 열 수가 예상과 다름")
        day = _day(row[0])
        media = row[1].strip()
        if media == NO_DATA_MEDIA:
            continue
        # 같은 날 미디어가 여럿일 수 있다(12-10 실데이터) — 미디어마다 따로 둔다
        if (day, media) in seen:
            raise LayoutChanged("revenue: 같은 날짜 · 미디어 행이 둘 이상")
        seen.add((day, media))
        values: Sequence[tuple[str, str, str]] = (
            ("sales.adpost.impressions", row[2], "노출수"),
            ("sales.adpost.clicks", row[3], "클릭수"),
            ("sales.adpost.ctr_pct", row[4], "클릭률(CTR)"),
            ("sales.adpost.revenue_krw", row[5], "수입예정액(원)"),
        )
        for key, cell, label in values:
            metrics.append(
                metric(bundle, key, _num(cell, label), ref_date=day, dims={"media": media})
            )
    return metrics
