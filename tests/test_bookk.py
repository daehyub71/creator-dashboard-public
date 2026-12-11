"""bookk 추출기 단위 테스트 — 저자 수익 건별 내역 · 총 수익액 · 건수 · 여러 쪽.

fixture 묶음(tests/fixtures/bundles/bookk)은 읽기만 하고, 변형은 tmp_path 사본에서 한다.
여러 쪽 · 연도 넘김 같은 합성 묶음은 tmp_path 에 글자로 직접 만든다(금액은 전부 가짜).
"""

import importlib.util
import json
import shutil
import sys
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

from collector.types import LayoutChanged, Metric, RawBundle

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "bundles" / "bookk"
DAY = date(2026, 12, 10)
ENTRY_1 = "2026-11-30#1"
ENTRY_2 = "2026-10-27#1"
ENTRY_PAGE2 = "2026-06-01#2"


def _load_module() -> ModuleType:
    """sites/bookk/extract.py 를 파일 경로로 불러온다 (sites 는 패키지가 아니다)."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    path = REPO / "sites" / "bookk" / "extract.py"
    spec = importlib.util.spec_from_file_location("sites_bookk_extract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bundle(folder: Path, obs: date = DAY) -> RawBundle:
    """묶음 폴더의 manifest 를 읽어 RawBundle 을 만든다."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site="bookk", obs_date=obs, dir=folder, manifest=manifest)


def _row(
    day: str, book: str, store: str, count: str, price: str, revenue: str, status: str
) -> list[str]:
    """건 한 개의 글자 목록(snapshot 순서) — 연도 글자 없이 만든다. 금액은 가짜 값을 넣는다."""
    return [
        day,
        "100001",
        status,
        book,
        store,
        "샘플 제목 99",
        count,
        "건",
        "각",
        price,
        "원",
        revenue,
        "원",
        status,
    ]


def _snapshot(leaves: Iterable[str]) -> str:
    """글자 목록을 snapshot 의 text 노드 줄로 바꾼다."""
    return "\n".join(f'text "{s}"' for s in leaves) + "\n"


def _write_bundle(folder: Path, obs: date, pages: dict[str, tuple[str, str]]) -> RawBundle:
    """쪽 id → (text, snapshot 글자) 로 묶음 폴더를 만든다. 모든 쪽은 ok 상태다."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest_pages = []
    for page_id, (text, snap) in pages.items():
        (folder / f"{page_id}.txt").write_text(text, encoding="utf-8")
        (folder / f"{page_id}.snap.txt").write_text(snap, encoding="utf-8")
        manifest_pages.append(
            {
                "id": page_id,
                "status": "ok",
                "files": {"text": f"{page_id}.txt", "snapshot": f"{page_id}.snap.txt"},
            }
        )
    manifest = {
        "site": "bookk",
        "obs_date": obs.isoformat(),
        "status": "ok",
        "pages": manifest_pages,
    }
    (folder / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return _bundle(folder, obs)


def _drop_page(folder: Path, page_id: str) -> None:
    """사본의 매니페스트에서 쪽 하나를 뺀다(파일은 그대로 둔다)."""
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pages"] = [p for p in manifest["pages"] if p["id"] != page_id]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _set_page_status(folder: Path, page_id: str, status: str) -> None:
    """사본의 매니페스트에서 쪽의 상태를 바꾼다."""
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for page in manifest["pages"]:
        if page["id"] == page_id:
            page["status"] = status
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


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


def test_bookk_reads_entry_revenue_units_and_price(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """건별 총수익액 · 건수 · 단가를 날짜 기준일과 차원(건 번호 · 도서 · 서점 · 상태)으로 낸다."""
    metrics = extract(_bundle(FIXTURE))

    dims = {"entry": ENTRY_1, "book": "샘플 제목 4", "store": "북센", "status": "pending"}
    revenue = _one(metrics, "sales.bookk.revenue_krw", "2026-11-30", **dims)
    assert revenue.value_num == 2342.0
    assert _one(metrics, "sales.bookk.units", "2026-11-30", **dims).value_num == 4.0
    assert _one(metrics, "sales.bookk.unit_price_krw", "2026-11-30", **dims).value_num == 1364.0


def test_bookk_reads_done_status(extract: Callable[[RawBundle], list[Metric]]) -> None:
    """정산완료 건은 status 가 done 이다."""
    metrics = extract(_bundle(FIXTURE))

    dims = {"entry": ENTRY_2, "book": "샘플 제목 6", "store": "예스20", "status": "done"}
    assert _one(metrics, "sales.bookk.revenue_krw", "2026-10-27", **dims).value_num == 3361.0


def test_bookk_total_and_count_use_observation_day(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """총 수익액은 「총…원」 줄, 건수는 「저자 수익내역N건」 의 N(24), 기준일은 모은 날이다."""
    metrics = extract(_bundle(FIXTURE))

    total = _one(metrics, "sales.bookk.revenue_total", "2026-12-10")
    assert total.value_num == 441362.0
    assert total.dims == {}
    count = _one(metrics, "sales.bookk.entry_count", "2026-12-10")
    assert count.value_num == 24.0


def test_bookk_reads_second_page_entries_in_one_list(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """deposit_p2 의 건도 같은 목록에 들어간다 — 날짜 연도는 첫 쪽에서 이어 간다."""
    metrics = extract(_bundle(FIXTURE))

    dims = {"entry": ENTRY_PAGE2, "book": "샘플 제목 43", "store": "알라딘", "status": "done"}
    assert _one(metrics, "sales.bookk.revenue_krw", "2026-06-01", **dims).value_num == 9562.0
    assert _one(metrics, "sales.bookk.unit_price_krw", "2026-06-01", **dims).value_num == 6214.0
    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2026-04-03",
            entry="2026-04-03#1",
            book="샘플 제목 49",
            store="북센",
            status="done",
        ).value_num
        == 9860.0
    )


def test_bookk_serial_continues_across_page_boundary(
    extract: Callable[[RawBundle], list[Metric]],
) -> None:
    """같은 날짜 건이 쪽 경계에 걸리면 serial 은 이어진다(첫 쪽 #1 → 다음 쪽 #2)."""
    metrics = extract(_bundle(FIXTURE))

    entries = {m.dims["entry"] for m in metrics if m.key == "sales.bookk.revenue_krw"}
    assert "2026-06-01#1" in entries
    assert ENTRY_PAGE2 in entries
    assert len([m for m in metrics if m.key == "sales.bookk.revenue_krw"]) == 24


def test_bookk_zero_entries_with_total_is_valid(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """건이 없는 새 계정도 총액이 있으면 정상이다 — 총액 6, 건수 6(헤드라인 0건)."""
    (copied / "deposit.snap.txt").write_text('text "정산대기"\n', encoding="utf-8")
    text_path = copied / "deposit.txt"
    text_path.write_text(
        text_path.read_text(encoding="utf-8")
        .replace("총441,362원", "총0원")
        .replace("저자 수익내역24건", "저자 수익내역0건"),
        encoding="utf-8",
    )
    _drop_page(copied, "deposit_p2")

    metrics = extract(_bundle(copied))

    assert [m.key for m in metrics] == ["sales.bookk.revenue_total", "sales.bookk.entry_count"]
    assert metrics[0].value_num == 0.0
    assert metrics[1].value_num == 0.0


def test_bookk_page_past_end_is_empty_and_fine(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """끝 넘어 쪽(0건)은 오류가 아니다 — 건이 없으니 더하지 않는다."""
    _write_bundle(
        copied,
        DAY,
        {
            "deposit": (
                (copied / "deposit.txt").read_text(encoding="utf-8"),
                (copied / "deposit.snap.txt").read_text(encoding="utf-8"),
            ),
            "deposit_p2": (
                (copied / "deposit_p2.txt").read_text(encoding="utf-8"),
                (copied / "deposit_p2.snap.txt").read_text(encoding="utf-8"),
            ),
            "deposit_p3": ("저자 수익내역24건\n총441,362원\n", _snapshot(["정산대기"])),
        },
    )

    metrics = extract(_bundle(copied))

    assert len([m for m in metrics if m.key == "sales.bookk.revenue_krw"]) == 24
    assert _one(metrics, "sales.bookk.entry_count", "2026-12-10").value_num == 24.0


def test_bookk_skips_pages_missing_or_not_ok(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """매니페스트에 없거나 ok 가 아닌 쪽(p3 · p4 · p5)은 건너뛴다."""
    _set_page_status(copied, "deposit_p2", "ok")
    metrics = extract(_bundle(copied))
    assert _one(metrics, "sales.bookk.entry_count", "2026-12-10").value_num == 24.0


def test_bookk_fewer_rows_than_headline_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """건 수가 헤드라인보다 적으면(2쪽이 빠짐) LayoutChanged — 일부만 읽었다."""
    _drop_page(copied, "deposit_p2")

    with pytest.raises(LayoutChanged, match="일부만 읽음"):
        extract(_bundle(copied))


def test_bookk_failed_second_page_raises_partial(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """2쪽 상태가 error 면 건 수가 모자라 LayoutChanged."""
    _set_page_status(copied, "deposit_p2", "error")

    with pytest.raises(LayoutChanged, match="일부만 읽음"):
        extract(_bundle(copied))


def test_bookk_more_rows_than_headline_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """건 수가 헤드라인보다 많으면 LayoutChanged — 헤드라인 글자를 잘못 읽었을 수 있다."""
    text_path = copied / "deposit.txt"
    text_path.write_text(
        text_path.read_text(encoding="utf-8").replace("저자 수익내역24건", "저자 수익내역23건"),
        encoding="utf-8",
    )

    with pytest.raises(LayoutChanged):
        extract(_bundle(copied))


def test_bookk_missing_headline_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """「저자 수익내역N건」 줄이 없으면 LayoutChanged — 필수 값이다."""
    text_path = copied / "deposit.txt"
    text_path.write_text(
        text_path.read_text(encoding="utf-8").replace("저자 수익내역24건", "수익 목록"),
        encoding="utf-8",
    )

    with pytest.raises(LayoutChanged, match="수익내역"):
        extract(_bundle(copied))


def test_bookk_year_rolls_back_at_january_boundary(
    extract: Callable[[RawBundle], list[Metric]], tmp_path: Path
) -> None:
    """목록을 위에서 아래로 읽을 때 월이 커지면(01월 → 12월) 연도를 한 해 내린다."""
    rows = [
        _row("03월 02일", "책 가", "북센", "8", "1,000", "1,000", "정산대기"),
        _row("01월 15일", "책 나", "북센", "8", "1,000", "1,000", "정산완료"),
        _row("12월 20일", "책 다", "북센", "8", "1,000", "1,000", "정산완료"),
        _row("12월 03일", "책 라", "북센", "8", "1,000", "1,000", "정산완료"),
    ]
    bundle = _write_bundle(
        tmp_path / "roll",
        date(2026, 3, 10),
        {
            "deposit": (
                "저자 수익내역4건\n총4,000원\n",
                _snapshot(s for r in rows for s in r),
            ),
        },
    )

    metrics = extract(bundle)

    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2026-03-02",
            entry="2026-03-02#1",
            book="책 가",
            store="북센",
            status="pending",
        ).value_num
        == 1000.0
    )
    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2026-01-15",
            entry="2026-01-15#1",
            book="책 나",
            store="북센",
            status="done",
        ).value_num
        == 1000.0
    )
    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2025-12-20",
            entry="2025-12-20#1",
            book="책 다",
            store="북센",
            status="done",
        ).value_num
        == 1000.0
    )
    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2025-12-03",
            entry="2025-12-03#1",
            book="책 라",
            store="북센",
            status="done",
        ).value_num
        == 1000.0
    )


def test_bookk_first_entry_later_month_than_observation_is_last_year(
    extract: Callable[[RawBundle], list[Metric]], tmp_path: Path
) -> None:
    """맨 위 건의 월이 모은 달보다 크면 그 건은 작년이다(1월에 모은 12월 건)."""
    rows = [_row("12월 20일", "책 가", "북센", "8", "1,000", "1,000", "정산대기")]
    bundle = _write_bundle(
        tmp_path / "first",
        date(2026, 1, 5),
        {"deposit": ("저자 수익내역1건\n총1,000원\n", _snapshot(s for s in rows[0]))},
    )

    metrics = extract(bundle)

    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2025-12-20",
            entry="2025-12-20#1",
            book="책 가",
            store="북센",
            status="pending",
        ).value_num
        == 1000.0
    )


def test_bookk_uses_shown_year_over_inference(
    extract: Callable[[RawBundle], list[Metric]], tmp_path: Path
) -> None:
    """건마다 「YYYY년」 글자가 보이면 추정 대신 그 연도를 쓴다(실제 화면은 날짜 다음 줄에 연도)."""
    row = _row("11월 30일", "책 가", "북센", "8", "1,000", "1,000", "정산대기")
    row.insert(1, "2024년")  # 추정이면 2026 이 될 자리
    bundle = _write_bundle(
        tmp_path / "shown",
        date(2026, 12, 10),
        {"deposit": ("저자 수익내역1건\n총1,000원\n", _snapshot(s for s in row))},
    )

    metrics = extract(bundle)

    assert (
        _one(
            metrics,
            "sales.bookk.revenue_krw",
            "2024-11-30",
            entry="2024-11-30#1",
            book="책 가",
            store="북센",
            status="pending",
        ).value_num
        == 1000.0
    )


def test_bookk_total_missing_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """총 수익액 줄이 없으면 LayoutChanged — 필수 값이다."""
    text_path = copied / "deposit.txt"
    text_path.write_text(
        text_path.read_text(encoding="utf-8").replace("총441,362원", "합계 없음"), encoding="utf-8"
    )

    with pytest.raises(LayoutChanged):
        extract(_bundle(copied))


def test_bookk_missing_page_raises(
    extract: Callable[[RawBundle], list[Metric]], copied: Path
) -> None:
    """매니페스트에서 deposit 쪽이 실패했으면 LayoutChanged."""
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pages"][0]["status"] = "error"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(LayoutChanged):
        extract(_bundle(copied))
