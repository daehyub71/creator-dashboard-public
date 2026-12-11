"""위키독스 추출기 단위 테스트 — 권별 통계 · 기간 · 인기 페이지 · 유입 경로.

고정 번들(tests/fixtures/bundles/wikidocs, 가짜 숫자 · 실제 모양)만 읽는다.
LayoutChanged 사례는 고정 번들을 tmp_path 에 복사해 한 줄씩 고친다.
"""

import importlib.util
import json
import shutil
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "bundles" / "wikidocs"
OBS = date(2026, 12, 10)
BOOKS = ("10001", "10002", "10003")

Extractor = Callable[[RawBundle], list[Metric]]


def _load_module() -> ModuleType:
    """sites/wikidocs/extract.py 를 파일 경로로 불러온다."""
    path = ROOT / "sites" / "wikidocs" / "extract.py"
    spec = importlib.util.spec_from_file_location("test_sites_wikidocs_extract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extract() -> Extractor:
    """추출 함수를 돌려준다."""
    return cast(Extractor, _load_module().extract)


def _bundle(folder: Path) -> RawBundle:
    """폴더의 manifest.json 으로 번들을 만든다."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site="wikidocs", obs_date=OBS, dir=folder, manifest=manifest)


@pytest.fixture
def bundle() -> RawBundle:
    """고정 번들 그대로."""
    return _bundle(FIXTURE)


@pytest.fixture
def edited(tmp_path: Path) -> Callable[[str, str, str], RawBundle]:
    """고정 번들을 복사한 뒤 파일 하나의 글자를 바꾼 번들을 돌려준다."""

    def make(file_name: str, old: str, new: str) -> RawBundle:
        folder = tmp_path / "wikidocs"
        if not folder.exists():
            shutil.copytree(FIXTURE, folder)
        target = folder / file_name
        text = target.read_text(encoding="utf-8")
        assert text.count(old) == 1, old
        target.write_text(text.replace(old, new), encoding="utf-8")
        return _bundle(folder)

    return make


def _find(metrics: list[Metric], key: str, **dims: str) -> Metric:
    """키와 차원이 맞는 지표 하나. 없거나 둘 이상이면 실패."""
    found = [m for m in metrics if m.key == key and m.dims == dims]
    assert len(found) == 1, (key, dims)
    return found[0]


def test_wikidocs_stats_exact_values(bundle: RawBundle) -> None:
    metrics = _extract()(bundle)
    book = {"book": "10001", "window": "30d"}
    assert _find(metrics, "channel.wikidocs.pageviews", **book).value_num == 351.0
    assert _find(metrics, "channel.wikidocs.visitors", **book).value_num == 211.0
    assert _find(metrics, "channel.wikidocs.avg_stay_sec", **book).value_num == 16.0
    assert _find(metrics, "channel.wikidocs.bounce_pct", **book).value_num == 9.8


def test_wikidocs_second_book_uses_its_own_numbers(bundle: RawBundle) -> None:
    metrics = _extract()(bundle)
    book = {"book": "10003", "window": "30d"}
    assert _find(metrics, "channel.wikidocs.pageviews", **book).value_num == 622.0
    assert _find(metrics, "channel.wikidocs.avg_stay_sec", **book).value_num == 315.0
    assert _find(metrics, "channel.wikidocs.bounce_pct", **book).value_num == 4.5


def test_wikidocs_ref_date_is_the_shown_period(bundle: RawBundle) -> None:
    """기간 글자 「2026.11.10 ~ 2026.12.09」 는 양끝 포함 30일 → window 30d."""
    metrics = _extract()(bundle)
    stats = [m for m in metrics if m.key == "channel.wikidocs.pageviews"]
    refs = {m.dims["book"]: m.ref_date for m in stats}
    assert refs == {
        "10001": "2026-11-10..2026-12-09",
        "10002": "2026-11-10..2026-12-08",
        "10003": "2026-11-11..2026-12-09",
    }
    windows = {m.dims["book"]: m.dims["window"] for m in stats}
    assert windows == {"10001": "30d", "10002": "30d", "10003": "30d"}


@pytest.mark.parametrize(
    ("start", "end", "window"),
    [
        ("2026.11.10", "2026.12.08", "30d"),  # 29일 → 30d
        ("2026.11.10", "2026.12.09", "30d"),  # 30일
        ("2026.11.10", "2026.12.10", "30d"),  # 31일 → 30d
        ("2026.12.04", "2026.12.10", "7d"),  # 7일
        ("2026.10.12", "2026.12.10", "60d"),  # 60일
        ("2026.09.12", "2026.12.10", "90d"),  # 90일
    ],
)
def test_wikidocs_window_snaps_to_nearest_button(
    edited: Callable[[str, str, str], RawBundle], start: str, end: str, window: str
) -> None:
    """버튼 기간(7·30·60·90일)에 가까운 날수로 맞춘다 — 29일도 30일 버튼이다."""
    bundle = edited("book_10001.txt", "2026.11.10 ~ 2026.12.09", f"{start} ~ {end}")
    metrics = _extract()(bundle)
    assert _find(metrics, "channel.wikidocs.pageviews", book="10001", window=window)


def test_wikidocs_window_far_from_every_button_raises(
    edited: Callable[[str, str, str], RawBundle],
) -> None:
    """45일은 7 · 30 · 60 · 90 어느 버튼에서도 3일 넘게 떨어져 LayoutChanged 다."""
    bundle = edited("book_10001.txt", "2026.11.10 ~ 2026.12.09", "2026.10.26 ~ 2026.12.09")
    with pytest.raises(LayoutChanged):
        _extract()(bundle)


def test_wikidocs_top_pages_exact_rows(bundle: RawBundle) -> None:
    metrics = _extract()(bundle)
    tops = [m for m in metrics if m.key == "channel.wikidocs.top_page_views"]
    assert len(tops) == 30
    assert len([m for m in tops if m.dims["book"] == "10001"]) == 10
    book = {"book": "10001", "window": "30d"}
    first = _find(
        metrics,
        "channel.wikidocs.top_page_views",
        **book,
        page="[페이지 제목 5-2]",
    )
    assert first.value_num == 94.0
    last = _find(metrics, "channel.wikidocs.top_page_views", **book, page="[페이지 제목 24-2]")
    assert last.value_num == 58.0


def test_wikidocs_referrers_exact_rows(bundle: RawBundle) -> None:
    metrics = _extract()(bundle)
    refs = [m for m in metrics if m.key == "channel.wikidocs.referrer_sessions"]
    assert len(refs) == 28
    assert len([m for m in refs if m.dims["book"] == "10002"]) == 8
    book = {"book": "10001", "window": "30d"}
    google = _find(metrics, "channel.wikidocs.referrer_sessions", **book, source="google / organic")
    assert google.value_num == 182.0
    insta = _find(
        metrics, "channel.wikidocs.referrer_sessions", **book, source="l.instagram.com / referral"
    )
    assert insta.value_num == 7.0


def test_wikidocs_full_fixture_metric_count(bundle: RawBundle) -> None:
    """책 3권 × 통계 4 + 인기 페이지 (10+10+10) + 유입 경로 (10+8+10) = 70."""
    assert len(_extract()(bundle)) == 70


def test_wikidocs_top_block_is_optional(
    bundle: RawBundle, edited: Callable[[str, str, str], RawBundle]
) -> None:
    """인기 페이지 블록이 없으면 그 지표만 빠지고 실패하지 않는다."""
    changed = edited("book_10001.txt", "인기 페이지 TOP 22", "인기 페이지 없음")
    metrics = _extract()(changed)
    assert not [
        m
        for m in metrics
        if m.key == "channel.wikidocs.top_page_views" and m.dims["book"] == "10001"
    ]
    assert [m for m in metrics if m.key == "channel.wikidocs.pageviews"]


def test_wikidocs_missing_required_label_raises(
    bundle: RawBundle, edited: Callable[[str, str, str], RawBundle]
) -> None:
    changed = edited("book_10002.txt", "총 방문자", "방문자 합계")
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def test_wikidocs_non_number_before_label_raises(
    bundle: RawBundle, edited: Callable[[str, str, str], RawBundle]
) -> None:
    changed = edited("book_10003.txt", "622\n총 페이지뷰", "알 수 없음\n총 페이지뷰")
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def test_wikidocs_missing_period_line_raises(
    bundle: RawBundle, edited: Callable[[str, str, str], RawBundle]
) -> None:
    changed = edited("book_10001.txt", "2026.11.10 ~ 2026.12.09", "기간 없음")
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def _manifest_without(tmp_path: Path, drop: Callable[[str], bool]) -> RawBundle:
    """고정 번들을 복사해 조건에 맞는 쪽을 매니페스트에서 뺀 번들을 만든다."""
    folder = tmp_path / "wikidocs"
    shutil.copytree(FIXTURE, folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["pages"] = [p for p in manifest["pages"] if not drop(p["id"])]
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return _bundle(folder)


def test_wikidocs_no_book_page_in_manifest_raises(tmp_path: Path) -> None:
    """매니페스트에 책 쪽이 하나도 없으면 LayoutChanged."""
    bundle = _manifest_without(tmp_path, lambda page_id: page_id.startswith("book_"))
    with pytest.raises(LayoutChanged):
        _extract()(bundle)


def test_wikidocs_book_list_follows_manifest_pages(tmp_path: Path) -> None:
    """책 쪽 목록은 매니페스트를 따른다(사이트 설정의 책 수). 뺀 책은 지표에서도 빠진다."""
    bundle = _manifest_without(tmp_path, lambda page_id: page_id == "book_10002")
    metrics = _extract()(bundle)
    books = {m.dims["book"] for m in metrics}
    assert books == {"10001", "10003"}


def test_wikidocs_duplicate_page_title_gets_order_suffix(
    edited: Callable[[str, str, str], RawBundle],
) -> None:
    """같은 책 · 같은 기간에 제목이 같은 페이지가 둘이면 등장 순서대로 「 #2」 「 #3」 을 붙인다."""
    dup_title = "[페이지 제목 5-2]"
    bundle = edited("book_10001.txt", "[페이지 제목 23-2]", dup_title)
    metrics = _extract()(bundle)
    book = {"book": "10001", "window": "30d"}
    first = _find(metrics, "channel.wikidocs.top_page_views", **book, page=dup_title)
    second = _find(metrics, "channel.wikidocs.top_page_views", **book, page=f"{dup_title} #2")
    assert first.value_num == 94.0
    assert second.value_num == 68.0
    pages = [m.dims["page"] for m in metrics if m.key == "channel.wikidocs.top_page_views"]
    assert len(pages) == len(set(pages)) == 30
    assert "[페이지 제목 23-2]" not in pages


# --- 일별 차트(chart.json) -------------------------------------------------------------

CHART_FIXTURE = ROOT / "tests" / "fixtures" / "wikidocs" / "book_10001.chart.json"
DAILY_PV = "channel.wikidocs.pageviews_daily"
DAILY_VIS = "channel.wikidocs.visitors_daily"
STAT_DIMS = {"book": "10001", "window": "30d"}
PERIOD_TEXT = "2026.11.10 ~ 2026.12.09"


def _labels(start: date, count: int) -> list[str]:
    """시작일부터 하루씩 「MM/DD」 라벨(가짜 표본용)."""
    days = [start + timedelta(days=i) for i in range(count)]
    return [f"{d.month:02d}/{d.day:02d}" for d in days]


def _line_chart(
    start: date, count: int, pv: list[float | None], vis: list[float]
) -> list[dict[str, object]]:
    """첫 차트가 line 인 가짜 차트 목록."""
    line: dict[str, object] = {
        "type": "line",
        "labels": _labels(start, count),
        "datasets": [{"label": "페이지뷰", "data": pv}, {"label": "방문자", "data": vis}],
    }
    bar: dict[str, object] = {
        "type": "bar",
        "labels": ["월"],
        "datasets": [{"label": "페이지뷰", "data": [1]}],
    }
    return [line, bar]


def _chart_bundle(
    tmp_path: Path,
    *,
    end_text: str = "2026.12.08",
    with_chart: bool = True,
    backfill: list[dict[str, object]] | None = None,
    backfill_text: str | None = None,
) -> RawBundle:
    """고정 번들을 복사해 책 10001 에 차트 · 기간 줄 · 과거 채우기 쪽을 붙인다.

    end_text 는 책 쪽 글자의 기간 끝일이다. 라벨 29개와 맞추려면 12.08 이어야 한다
    (실측 번들은 12.09 라 일별이 빈다).
    """
    folder = tmp_path / "wikidocs"
    shutil.copytree(FIXTURE, folder)
    text_path = folder / "book_10001.txt"
    text = text_path.read_text(encoding="utf-8")
    text_path.write_text(text.replace(PERIOD_TEXT, f"2026.11.10 ~ {end_text}"), encoding="utf-8")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if with_chart:
        shutil.copy(CHART_FIXTURE, folder / "book_10001.chart.json")
        manifest["pages"][0]["files"]["chart"] = "book_10001.chart.json"
    if backfill is not None and backfill_text is not None:
        (folder / "book_10001_d90.txt").write_text(backfill_text, encoding="utf-8")
        (folder / "book_10001_d90.chart.json").write_text(json.dumps(backfill), encoding="utf-8")
        manifest["pages"].append(
            {
                "id": "book_10001_d90",
                "status": "ok",
                "final_url": "",
                "files": {"text": "book_10001_d90.txt", "chart": "book_10001_d90.chart.json"},
                "error": "",
                "ms": 1,
            }
        )
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return _bundle(folder)


def _daily(metrics: list[Metric], key: str) -> dict[str, float]:
    """책 10001 의 일별 지표를 「기준일 → 값」 사전으로."""
    book = {"book": "10001"}
    picked = [m for m in metrics if m.key == key and m.dims == book]
    return {m.ref_date: float(m.value_num or 0.0) for m in picked}


def test_wikidocs_daily_series_from_line_chart(tmp_path: Path) -> None:
    """라벨 29개(11/10 ~ 12/08)와 기간 시작일이 맞으면 날짜 하나당 지표 하나. null 날은 뺀다."""
    bundle = _chart_bundle(tmp_path)
    metrics = _extract()(bundle)
    pv = _daily(metrics, DAILY_PV)
    vis = _daily(metrics, DAILY_VIS)
    assert len(pv) == 28  # 29일 중 null 한 날(11/15) 제외
    assert "2026-11-15" not in pv
    assert pv["2026-11-10"] == 80.0
    assert len(vis) == 29 and vis["2026-11-10"] == 0.0
    assert vis["2026-12-08"] == 3.0 + (28 * 5) % 11
    daily = [m for m in metrics if m.key == DAILY_PV]
    assert all(m.dims == {"book": "10001"} and m.obs_date == OBS for m in daily)
    # 기존 지표는 그대로: 총 페이지뷰 · 기간 차원
    assert _find(metrics, "channel.wikidocs.pageviews", **STAT_DIMS).value_num == 351.0


def test_wikidocs_daily_dropped_when_label_outside_period(tmp_path: Path) -> None:
    """라벨 12/09 가 기간 끝(12/08) 밖이면 그 책의 일별만 버린다. 나머지 지표는 그대로."""
    bundle = _chart_bundle(tmp_path)
    chart = json.loads(CHART_FIXTURE.read_text(encoding="utf-8"))
    chart[0]["labels"].append("12/09")
    for ds in chart[0]["datasets"]:
        ds["data"].append(1)
    (bundle.dir / "book_10001.chart.json").write_text(json.dumps(chart), encoding="utf-8")
    metrics = _extract()(bundle)
    assert _daily(metrics, DAILY_PV) == {}
    assert _daily(metrics, DAILY_VIS) == {}
    assert _find(metrics, "channel.wikidocs.pageviews", **STAT_DIMS).value_num == 351.0


def test_wikidocs_daily_29_labels_30_day_period_missing_middle_day(tmp_path: Path) -> None:
    """실측 모양: 기간 30일(11.10 ~ 12.09), 라벨 29개(중간 11/20 없음).

    빠진 날은 값을 만들지 않는다.
    """
    # 11/10 ~ 12/09 는 30일 — 그중 11/20 라벨만 뺀다
    labels = [label for label in _labels(date(2026, 11, 10), 30) if label != "11/20"]
    assert labels[0] == "11/10" and labels[-1] == "12/09" and len(labels) == 29
    pv: list[float | None] = [float(i + 1) for i in range(29)]
    vis: list[float] = [float(i + 2) for i in range(29)]
    line = {
        "type": "line",
        "labels": labels,
        "datasets": [{"label": "페이지뷰", "data": pv}, {"label": "방문자", "data": vis}],
    }
    bundle = _chart_bundle(tmp_path, end_text="2026.12.09")
    (bundle.dir / "book_10001.chart.json").write_text(json.dumps([line]), encoding="utf-8")
    metrics = _extract()(bundle)
    pv_days = _daily(metrics, DAILY_PV)
    assert len(pv_days) == 29
    assert "2026-11-20" not in pv_days and "2026-11-19" in pv_days and "2026-11-21" in pv_days
    assert pv_days["2026-11-10"] == 1.0 and pv_days["2026-12-09"] == 29.0
    assert _find(metrics, "channel.wikidocs.pageviews", **STAT_DIMS).value_num == 351.0


def test_wikidocs_daily_year_crossing_label_dates(tmp_path: Path) -> None:
    """기간 2026.12.28 ~ 2027.01.03: 12월 라벨은 2026년, 1월 라벨은 2027년으로 잡는다."""
    bundle = _chart_bundle(tmp_path)
    labels = ["12/28", "12/29", "12/30", "12/31", "01/01", "01/02", "01/03"]
    line: dict[str, object] = {
        "type": "line",
        "labels": labels,
        "datasets": [
            {"label": "페이지뷰", "data": [1, 2, 3, 4, 5, 6, 7]},
            {"label": "방문자", "data": [1, 1, 1, 1, 1, 1, 1]},
        ],
    }
    (bundle.dir / "book_10001.chart.json").write_text(json.dumps([line]), encoding="utf-8")
    mod = _load_module()
    series = mod._daily_series(bundle, "book_10001", ["2026.12.28 ~ 2027.01.03"])
    days = sorted(series[DAILY_PV])
    assert days == [
        date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31),
        date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3),
    ]
    assert series[DAILY_PV][date(2027, 1, 1)] == 5.0


def test_wikidocs_daily_non_increasing_labels_drop_daily(tmp_path: Path) -> None:
    """라벨 날짜가 엄격히 늘지 않으면(중복 · 역순) 일별을 버린다."""
    bundle = _chart_bundle(tmp_path)
    chart = json.loads(CHART_FIXTURE.read_text(encoding="utf-8"))
    chart[0]["labels"][3] = chart[0]["labels"][2]
    (bundle.dir / "book_10001.chart.json").write_text(json.dumps(chart), encoding="utf-8")
    metrics = _extract()(bundle)
    assert _daily(metrics, DAILY_PV) == {}


def test_wikidocs_daily_empty_without_chart_file(tmp_path: Path) -> None:
    """차트 파일이 없는 예전 원본은 일별만 빈 목록이고 추출은 실패하지 않는다."""
    bundle = _chart_bundle(tmp_path, with_chart=False)
    metrics = _extract()(bundle)
    assert _daily(metrics, DAILY_PV) == {}
    assert _find(metrics, "channel.wikidocs.visitors", **STAT_DIMS).value_num == 211.0


def test_wikidocs_daily_non_numeric_value_drops_that_book_daily(tmp_path: Path) -> None:
    """값이 숫자가 아니면 그 책 일별 전체를 버린다(0 으로 채우지 않는다)."""
    chart = json.loads(CHART_FIXTURE.read_text(encoding="utf-8"))
    chart[0]["datasets"][0]["data"][0] = "many"
    bundle = _chart_bundle(tmp_path)
    (bundle.dir / "book_10001.chart.json").write_text(json.dumps(chart), encoding="utf-8")
    metrics = _extract()(bundle)
    assert _daily(metrics, DAILY_PV) == {}
    assert _daily(metrics, DAILY_VIS) == {}


def test_wikidocs_daily_backfill_fills_older_days_and_normal_page_wins(tmp_path: Path) -> None:
    """과거 채우기 쪽(90일)은 평소 쪽에 없는 날을 채우고, 겹치는 날은 평소 쪽 값을 쓴다."""
    start_back = date(2026, 9, 11)  # 90일 창(양끝 포함): 2026-09-11 ~ 2026-12-09
    count = 90
    back_pv: list[float | None] = [1000.0 + i for i in range(count)]
    back_vis: list[float] = [500.0 for _ in range(count)]
    back_text = "2026.09.11 ~ 2026.12.09\n"
    bundle = _chart_bundle(
        tmp_path,
        end_text="2026.12.08",
        backfill=_line_chart(start_back, count, back_pv, back_vis),
        backfill_text=back_text,
    )
    metrics = _extract()(bundle)
    pv = _daily(metrics, DAILY_PV)
    assert len(pv) == 90  # 평소 쪽 28일 + 과거 쪽이 채운 11/15 와 그 밖의 날
    assert pv["2026-11-10"] == 80.0  # 겹치면 평소 쪽
    # 평소 쪽 null 날은 과거 쪽이 채운다
    assert pv["2026-11-15"] == 1000.0 + (date(2026, 11, 15) - start_back).days
    assert pv["2026-09-11"] == 1000.0
    assert len(_daily(metrics, DAILY_VIS)) == 90
