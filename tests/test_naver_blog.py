"""네이버 블로그 추출기 테스트 — 합성(가짜 숫자, 실제 모양) 화면 글자로 검사한다.

`sites/naver_blog/` 는 패키지가 아니므로 파일 경로로 불러온다.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

ROOT = Path(__file__).resolve().parents[1]
NB_DIR = ROOT / "sites" / "naver_blog"
FIXTURE = ROOT / "tests" / "fixtures" / "bundles" / "naver_blog"
OBS = date(2026, 12, 10)


def _load_module(name: str, path: Path) -> ModuleType:
    """sites 플러그인 파일을 경로로 불러온다."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_EXTRACT_MODULE = _load_module("test_naver_blog_extract", NB_DIR / "extract.py")
extract = cast(Callable[[RawBundle], list[Metric]], _EXTRACT_MODULE.extract)


@pytest.fixture
def bundle(tmp_path: Path) -> RawBundle:
    """합성 원본을 임시 폴더에 복사한 묶음(fixture 원본은 건드리지 않는다)."""
    dest = tmp_path / "bundle"
    shutil.copytree(FIXTURE, dest)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site="naver_blog", obs_date=OBS, dir=dest, manifest=manifest)


def _edit_text(bundle: RawBundle, name: str, change: Callable[[str], str]) -> None:
    """임시 복사본의 쪽 글자 파일을 고친다."""
    path = bundle.dir / name
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")


def _one(metrics: list[Metric], key: str, ref: str) -> Metric:
    """키와 ref_date 가 같은 지표 한 개."""
    found = [m for m in metrics if m.key == key and m.ref_date == ref]
    assert len(found) == 1, (key, ref)
    return found[0]


def _value(metrics: list[Metric], key: str, ref: str) -> float:
    """키와 ref_date 가 같은 지표의 숫자 값."""
    value = _one(metrics, key, ref).value_num
    assert value is not None
    return value


# ---------------------------------------------------------------- 오늘 (today)


def test_naver_blog_today_reads_realtime_values(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    ref = "2026-12-10"
    assert _value(metrics, "channel.naver_blog.pv", ref) == 351.0
    assert _value(metrics, "channel.naver_blog.video_plays", ref) == 4.0
    assert _value(metrics, "channel.naver_blog.likes", ref) == 47.0
    assert _value(metrics, "channel.naver_blog.comments", ref) == 2.0
    assert _value(metrics, "channel.naver_blog.neighbor_delta", ref) == 4.0


def test_naver_blog_today_post_ranking_rows(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    rows = [m for m in metrics if m.key == "channel.naver_blog.post_pv"]
    assert len(rows) == 1
    row = rows[0]
    assert row.value_num == 75.0
    assert row.ref_date == "2026-12-10"
    assert row.dims == {
        "rank": "4",
        "title": "[영상 제목 215-2]",
    }


def test_naver_blog_today_missing_views_label_raises(bundle: RawBundle) -> None:
    _edit_text(bundle, "today.txt", lambda t: t.replace("\n조회수\n", "\n", 1))
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_naver_blog_today_optional_label_missing_is_skipped(bundle: RawBundle) -> None:
    _edit_text(bundle, "today.txt", lambda t: t.replace("댓글수", "댓글 수"))
    metrics = extract(bundle)
    assert not [m for m in metrics if m.key == "channel.naver_blog.comments"]
    assert _value(metrics, "channel.naver_blog.likes", "2026-12-10") == 47.0


# ---------------------------------------------------------------- 일별 표


def test_naver_blog_visit_pv_daily_rows_by_column_name(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    daily = [m for m in metrics if m.key == "channel.naver_blog.pv_daily"]
    assert len(daily) == 15
    ref = "2026-12-09"
    assert _value(metrics, "channel.naver_blog.pv_daily", ref) == 461.0
    assert _value(metrics, "channel.naver_blog.pv_neighbor", ref) == 7.0
    assert _value(metrics, "channel.naver_blog.pv_mutual", ref) == 37.0
    assert _value(metrics, "channel.naver_blog.pv_other", ref) == 427.0
    assert _value(metrics, "channel.naver_blog.pv_daily", "2026-11-25") == 871.0


def test_naver_blog_row_with_empty_last_cell_keeps_other_cells(bundle: RawBundle) -> None:
    """마지막 칸이 비어 있는 행(줄 끝 탭이 잘린 행)도 읽고, 빈 칸만 지표를 건너뛴다."""
    _edit_text(bundle, "visit_pv.txt", lambda t: t.replace("\t427\n", "\t\n"))
    metrics = extract(bundle)
    ref = "2026-12-09"
    assert _value(metrics, "channel.naver_blog.pv_daily", ref) == 461.0
    assert _value(metrics, "channel.naver_blog.pv_mutual", ref) == 37.0
    assert not [m for m in metrics if m.key == "channel.naver_blog.pv_other" and m.ref_date == ref]


def test_naver_blog_row_with_more_cells_than_header_is_skipped(bundle: RawBundle) -> None:
    """열 수가 머리줄보다 많은 행은 여전히 건너뛴다(칸을 밀어 맞추지 않는다)."""
    _edit_text(bundle, "visit_pv.txt", lambda t: t.replace("\t427\n", "\t427\t5\n"))
    metrics = extract(bundle)
    ref = "2026-12-09"
    assert not [m for m in metrics if m.key == "channel.naver_blog.pv_daily" and m.ref_date == ref]


def test_naver_blog_visits_rows_from_both_tables(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    visits = [m for m in metrics if m.key == "channel.naver_blog.visits"]
    assert len(visits) == 15
    assert _value(metrics, "channel.naver_blog.visits", "2026-12-02") == 366.0
    assert _value(metrics, "channel.naver_blog.visits", "2026-11-30") == 355.0


def test_naver_blog_uv_rows_from_total_column(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    uv = [m for m in metrics if m.key == "channel.naver_blog.uv"]
    assert len(uv) == 15
    assert _value(metrics, "channel.naver_blog.uv", "2026-12-09") == 461.0
    assert _value(metrics, "channel.naver_blog.uv", "2026-11-25") == 192.0


def test_naver_blog_daily_rows_have_no_dims(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    assert all(m.dims == {} for m in metrics if m.key == "channel.naver_blog.uv")


def test_naver_blog_visit_pv_table_missing_raises(bundle: RawBundle) -> None:
    header = "날짜\t전체\t피이웃\t서로이웃\t기타"
    _edit_text(bundle, "visit_pv.txt", lambda t: t.replace(header, ""))
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_naver_blog_uv_total_column_missing_raises(bundle: RawBundle) -> None:
    _edit_text(bundle, "uv.txt", lambda t: t.replace("날짜\t전체", "날짜\t합계"))
    with pytest.raises(LayoutChanged):
        extract(bundle)


def test_naver_blog_visit_table_without_rows_raises(bundle: RawBundle) -> None:
    _edit_text(
        bundle,
        "visit.txt",
        lambda t: "\n".join(line for line in t.splitlines() if not line[:4].isdigit()),
    )
    with pytest.raises(LayoutChanged):
        extract(bundle)


# ---------------------------------------------------------------- 블로그 홈 (AI 인용)


def test_naver_blog_ai_citations_from_snapshot(bundle: RawBundle) -> None:
    metrics = extract(bundle)
    found = [m for m in metrics if m.key == "channel.naver_blog.ai_citations"]
    assert len(found) == 1
    assert found[0].value_num == 530_000.0


def test_naver_blog_ai_citation_missing_is_skipped(bundle: RawBundle) -> None:
    _edit_text(bundle, "home.snap.txt", lambda t: t.replace("인용", ""))
    metrics = extract(bundle)
    assert not [m for m in metrics if m.key == "channel.naver_blog.ai_citations"]


def test_naver_blog_home_snapshot_not_ok_is_skipped(bundle: RawBundle) -> None:
    for page in bundle.manifest["pages"]:
        if page["id"] == "home":
            page["status"] = "error"
    metrics = extract(bundle)
    assert not [m for m in metrics if m.key == "channel.naver_blog.ai_citations"]
    assert _value(metrics, "channel.naver_blog.pv", "2026-12-10") == 351.0
