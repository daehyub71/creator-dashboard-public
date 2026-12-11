"""애드포스트 추출기 단위 테스트 — 다운로드 CSV 의 날짜별 노출 · 클릭 · CTR · 수입.

고정 번들(tests/fixtures/bundles/adpost, 가짜 숫자 · 실제 모양)을 읽는다.
LayoutChanged 사례는 고정 번들을 tmp_path 에 복사해 고친다.
"""

import importlib.util
import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "bundles" / "adpost"
CSV_NAME = "revenue__261210.csv"
OBS = date(2026, 12, 10)

Extractor = Callable[[RawBundle], list[Metric]]


def _load_module() -> ModuleType:
    """sites/adpost/extract.py 를 파일 경로로 불러온다."""
    path = ROOT / "sites" / "adpost" / "extract.py"
    spec = importlib.util.spec_from_file_location("test_sites_adpost_extract", path)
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
    return RawBundle(site="adpost", obs_date=OBS, dir=folder, manifest=manifest)


@pytest.fixture
def bundle() -> RawBundle:
    """고정 번들 그대로."""
    return _bundle(FIXTURE)


@pytest.fixture
def copy_of(tmp_path: Path) -> Callable[[], Path]:
    """고정 번들을 tmp_path 에 복사한 폴더를 돌려준다(한 번만 복사)."""

    def make() -> Path:
        folder = tmp_path / "adpost"
        if not folder.exists():
            shutil.copytree(FIXTURE, folder)
        return folder

    return make


def _replace_in_csv(folder: Path, old: str, new: str) -> RawBundle:
    """복사본 CSV 의 글자 하나를 바꾼다. 바뀐 번들을 돌려준다."""
    target = folder / CSV_NAME
    text = target.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    target.write_text(text.replace(old, new), encoding="utf-8")
    return _bundle(folder)


def test_adpost_one_set_per_media_day(bundle: RawBundle) -> None:
    """미디어명이 있는 날 7일 × 지표 4 = 28. 「-」 행(데이터 없음)은 건너뛴다."""
    metrics = _extract()(bundle)
    assert len(metrics) == 28
    days = sorted({m.ref_date for m in metrics})
    assert len(days) == 7
    assert "2026-11-28" not in days


def test_adpost_exact_values_for_first_day(bundle: RawBundle) -> None:
    metrics = [m for m in _extract()(bundle) if m.ref_date == "2026-11-27"]
    values = {m.key: m.value_num for m in metrics}
    assert values == {
        "sales.adpost.impressions": 624.0,
        "sales.adpost.clicks": 7.0,
        "sales.adpost.ctr_pct": 7.33,
        "sales.adpost.revenue_krw": 461.0,
    }
    assert all(
        m.dims == {"media": "REDACTED"} and m.obs_date == OBS and m.site == "adpost"
        for m in metrics
    )


def test_adpost_missing_download_raises(tmp_path: Path, copy_of: Callable[[], Path]) -> None:
    folder = copy_of()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del manifest["pages"][0]["files"]["download"]
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(LayoutChanged):
        _extract()(_bundle(folder))


def test_adpost_changed_header_raises(copy_of: Callable[[], Path]) -> None:
    folder = copy_of()
    changed = _replace_in_csv(folder, "노출수", "노출 횟수")
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def test_adpost_empty_value_on_media_row_raises(copy_of: Callable[[], Path]) -> None:
    """미디어가 있는데 값이 비면 6 으로 채우지 않고 LayoutChanged."""
    folder = copy_of()
    changed = _replace_in_csv(
        folder, "20261127,REDACTED,624,7,7.33,461", "20261127,REDACTED,,7,7.33,461"
    )
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def test_adpost_non_number_value_raises(copy_of: Callable[[], Path]) -> None:
    folder = copy_of()
    changed = _replace_in_csv(folder, "20261127,REDACTED,624,", "20261127,REDACTED,확인불가,")
    with pytest.raises(LayoutChanged):
        _extract()(changed)


def test_adpost_two_media_same_day_kept_apart(copy_of: Callable[[], Path]) -> None:
    """같은 날 미디어가 둘이면 미디어마다 따로 (12-10 과거 채우기 실데이터 — 90일 중 15일)."""
    folder = copy_of()
    target = folder / CSV_NAME
    target.write_text(
        target.read_text(encoding="utf-8") + "20261127,OTHER,8,8,8.0,8\n", encoding="utf-8"
    )
    metrics = [m for m in _extract()(_bundle(folder)) if m.ref_date == "2026-11-27"]
    assert sorted({m.dims["media"] for m in metrics}) == ["OTHER", "REDACTED"]
    assert len(metrics) == 8


def test_adpost_duplicate_media_date_raises(copy_of: Callable[[], Path]) -> None:
    """같은 날 · 같은 미디어 행이 둘이면 지표가 겹치므로 LayoutChanged."""
    folder = copy_of()
    target = folder / CSV_NAME
    target.write_text(
        target.read_text(encoding="utf-8") + "20261127,REDACTED,8,8,8.0,8\n", encoding="utf-8"
    )
    with pytest.raises(LayoutChanged):
        _extract()(_bundle(folder))
