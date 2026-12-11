"""jakkawa 추출기 단위 테스트 — 월별 판매 · 정산 표 · 건수 표 · 누적 합계.

fixture 묶음(tests/fixtures/bundles/jakkawa)은 읽기만 하고, 변형은 tmp_path 사본에서 한다.
"""

import importlib.util
import json
import shutil
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "bundles" / "jakkawa"
DAY = date(2026, 12, 10)

BOOK_A = "[책 1-1]"  # 판매 표 첫 책
BOOK_B = "[책 1-3]"  # 판매 표 세 번째 책 (서점 칸 일부 빈칸)
BOOK_C = "[책 2-7]"  # 건수 표 첫 책


def _load_module() -> ModuleType:
    """sites/jakkawa/extract.py 를 파일 경로로 불러온다 (sites 는 패키지가 아니다)."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    path = REPO / "sites" / "jakkawa" / "extract.py"
    spec = importlib.util.spec_from_file_location("sites_jakkawa_extract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bundle(folder: Path) -> RawBundle:
    """묶음 폴더의 manifest 를 읽어 RawBundle 을 만든다."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site="jakkawa", obs_date=DAY, dir=folder, manifest=manifest)


@pytest.fixture
def extract() -> Callable[[RawBundle], list[Metric]]:
    """추출 함수."""
    module: ModuleType = _load_module()
    result: Callable[[RawBundle], list[Metric]] = module.extract
    return result


@pytest.fixture
def copied(tmp_path: Path) -> Path:
    """fixture 의 사본 폴더 — 테스트가 파일을 고친다."""
    dest = tmp_path / "bundle"
    shutil.copytree(FIXTURE, dest)
    return dest


def _one(metrics: list[Metric], key: str, ref_date: str, **dims: str) -> Metric:
    """키 · 기준일 · 차원이 모두 같은 지표가 정확히 한 개인지 확인하고 돌려준다."""
    found = [m for m in metrics if m.key == key and m.ref_date == ref_date and m.dims == dims]
    assert len(found) == 1, (key, ref_date, dims, len(found))
    return found[0]


def test_jakkawa_reads_settlement_and_sales_per_month(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """판매 표의 월(YYMM→YYYY-MM) · 책별 정산액 · 판매액 합계를 읽는다."""
    metrics = extract(_bundle(FIXTURE))

    settlement = _one(metrics, "sales.jakkawa.settlement_krw", "2026-05", book=BOOK_A)
    assert settlement.value_num == 6004.0
    assert settlement.site == "jakkawa"
    assert settlement.obs_date == DAY

    sales = _one(metrics, "sales.jakkawa.sales_krw", "2026-05", book=BOOK_A)
    assert sales.value_num == 23226.0


def test_jakkawa_reads_store_sales_and_skips_blank_cells(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """서점별 판매액은 머리글 이름으로 붙이고, 빈 칸은 0 이 아니라 건너뛴다."""
    metrics = extract(_bundle(FIXTURE))

    store = _one(metrics, "sales.jakkawa.store_sales_krw", "2026-05", book=BOOK_A, store="교보문고")
    assert store.value_num == 2071.0

    # 세 번째 책(2610)은 교보문고 · Yes85 · 알라딘 칸만 있고 나머지는 빈 칸이다.
    blank = [
        m
        for m in metrics
        if m.key == "sales.jakkawa.store_sales_krw" and m.dims.get("book") == BOOK_B
    ]
    assert {m.dims["store"] for m in blank} == {"교보문고"}
    assert all(m.ref_date == "2026-10" for m in blank)


def test_jakkawa_reads_units_per_store_from_count_table(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """판매 · 대여 건수 표는 서점별 건수만 낸다(총합계는 지표로 뽑지 않는다)."""
    metrics = extract(_bundle(FIXTURE))

    units = _one(metrics, "sales.jakkawa.units", "2026-05", book=BOOK_C, store="교보문고")
    assert units.value_num == 64.0
    assert (
        _one(metrics, "sales.jakkawa.units", "2026-05", book=BOOK_C, store="리딩락").value_num
        == 1.9
    )
    assert not [
        m for m in metrics if m.key == "sales.jakkawa.units" and "총합계" in m.dims.values()
    ]


def test_jakkawa_totals_use_observation_day(extract: Callable[[RawBundle], list[Metric]]) -> None:
    """누적 정산액 · 누적 기부액은 텍스트의 라벨 다음 줄 값이고, 기준일은 모은 날이다."""
    metrics = extract(_bundle(FIXTURE))

    cumulative = _one(metrics, "sales.jakkawa.cumulative_krw", "2026-12-10")
    assert cumulative.value_num == 53204.0
    assert cumulative.dims == {}
    donation = _one(metrics, "sales.jakkawa.donation_krw", "2026-12-10")
    assert donation.value_num == 9857.0


def test_jakkawa_missing_totals_are_skipped(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """누적 합계가 화면에 없으면 값을 채우지 않고 그 지표만 뺀다(선택 값)."""
    text_path = copied / "monthly.txt"
    text_path.write_text(
        text_path.read_text(encoding="utf-8").replace("누적 기부액", "기부 합계"), encoding="utf-8"
    )

    metrics = extract(_bundle(copied))

    assert not [m for m in metrics if m.key == "sales.jakkawa.donation_krw"]
    assert [m for m in metrics if m.key == "sales.jakkawa.cumulative_krw"]
    assert [m for m in metrics if m.key == "sales.jakkawa.settlement_krw"]


def test_jakkawa_missing_sales_table_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """월별 판매액 표 제목이 없으면 LayoutChanged — 0 으로 채우지 않는다."""
    snap_path = copied / "monthly.snap.txt"
    snap_path.write_text(
        snap_path.read_text(encoding="utf-8").replace("월별 판매액 및 정산액", "판매 내역"),
        encoding="utf-8",
    )

    with pytest.raises(LayoutChanged):
        extract(_bundle(copied))


def test_jakkawa_missing_page_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """매니페스트에서 monthly 쪽이 실패했으면 LayoutChanged."""
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pages"][0]["status"] = "error"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(LayoutChanged):
        extract(_bundle(copied))
