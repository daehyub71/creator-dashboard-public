"""extract 모듈 단위 테스트 — 추출기 적재 · 하루 추출(DB 쓰기 규칙) · 재추출.

디스크의 원본과 임시 DB 만 쓴다. 추출기는 가짜 함수 또는 tmp 폴더의 extract.py 다.
"""

import datetime
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from collector import db, extract, rawstore
from collector.config import Paths
from collector.types import LayoutChanged, Metric, PageSpec, RawBundle, SiteSpec, SiteStatus

DAY = datetime.date(2026, 12, 10)
OTHER_DAY = datetime.date(2026, 12, 9)

Extractor = Callable[[RawBundle], list[Metric]]


def _site(tmp_path: Path, site_id: str = "alpha", *, version: int = 1) -> SiteSpec:
    """사이트 설정. 폴더는 tmp_path/sites/<id> 이다(extract.py 는 여기 둔다)."""
    folder = tmp_path / "sites" / site_id
    folder.mkdir(parents=True, exist_ok=True)
    return SiteSpec(
        id=site_id,
        name=site_id,
        category="channel",
        kind="ego",
        schedule="daily 10:30",
        dir=folder,
        pages=(PageSpec(id="home", url="https://alpha.test/"),),
        extractor_version=version,
    )


def _write_manifest(
    paths: Paths, day: datetime.date, site: str, status: str | None = None
) -> None:
    """원본 매니페스트 한 개를 쓴다. status 를 주면 수집 상태도 적는다."""
    folder = rawstore.site_dir(paths, day, site)
    manifest: dict[str, object] = {"site": site, "obs_date": day.isoformat(), "pages": []}
    if status is not None:
        manifest["status"] = status
    rawstore.write_manifest(folder, manifest)


def _metric(
    site: str, value: float, key: str = "channel.alpha.views", day: datetime.date = DAY
) -> Metric:
    """숫자 지표 하나."""
    return Metric(obs_date=day, ref_date=day.isoformat(), site=site, key=key, value_num=value)


def _rows(conn: sqlite3.Connection, site: str) -> list[tuple[str, float]]:
    """DB 에 있는 (날짜, 값) 목록 — 검사용."""
    return [
        (row[0], row[1])
        for row in conn.execute(
            "SELECT obs_date, value_num FROM metrics WHERE site = ? ORDER BY obs_date, value_num",
            (site,),
        ).fetchall()
    ]


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    """임시 뿌리 경로."""
    return Paths.at(tmp_path / "home")


@pytest.fixture
def conn(paths: Paths) -> Iterator[sqlite3.Connection]:
    """임시 DB 연결. 테스트가 끝나면 닫는다."""
    connection = db.connect(paths.db)
    yield connection
    connection.close()


def _write_extractor_file(site: SiteSpec, body: str) -> None:
    """sites/<id>/extract.py 를 쓴다."""
    (site.dir / "extract.py").write_text(body, encoding="utf-8")


GOOD_EXTRACT_PY = """
from collector.types import Metric

def extract(bundle):
    return [
        Metric(
            obs_date=bundle.obs_date,
            ref_date=bundle.obs_date.isoformat(),
            site=bundle.site,
            key="channel.%s.views" % bundle.site,
            value_num=7.0,
        )
    ]
"""


# --- load_extractor -------------------------------------------------------


def test_extract_load_extractor_returns_none_without_file(tmp_path: Path) -> None:
    """extract.py 가 없으면 None."""
    assert extract.load_extractor(_site(tmp_path)) is None


def test_extract_load_extractor_loads_extract_function(tmp_path: Path) -> None:
    """extract.py 의 extract 함수를 돌려주고, 호출하면 지표를 만든다."""
    site = _site(tmp_path)
    _write_extractor_file(site, GOOD_EXTRACT_PY)
    loaded = extract.load_extractor(site)
    assert loaded is not None
    bundle = RawBundle(site="alpha", obs_date=DAY, dir=site.dir, manifest={})
    assert loaded(bundle)[0].key == "channel.alpha.views"


def test_extract_load_extractor_raises_without_function(tmp_path: Path) -> None:
    """extract 함수가 없으면 TypeError."""
    site = _site(tmp_path)
    _write_extractor_file(site, "x = 1\n")
    with pytest.raises(TypeError, match="extract"):
        extract.load_extractor(site)


def test_extract_load_extractor_uses_unique_module_name(tmp_path: Path) -> None:
    """모듈 이름은 creator_sites_<id>_extract 이다."""
    import sys

    site = _site(tmp_path, "beta")
    _write_extractor_file(site, GOOD_EXTRACT_PY)
    extract.load_extractor(site)
    assert "creator_sites_beta_extract" in sys.modules


# --- extract_day ----------------------------------------------------------


def test_extract_day_returns_none_without_extractor(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """추출기가 없으면 None — DB 는 건드리지 않는다."""
    _write_manifest(paths, DAY, "alpha")
    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=lambda _s: None)
    assert result is None
    assert _rows(conn, "alpha") == []


def test_extract_day_returns_none_without_bundle(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """원본(매니페스트)이 없으면 None."""

    def loader(_site_spec: SiteSpec) -> Extractor:
        return lambda bundle: [_metric("alpha", 1.0)]

    assert extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader) is None


@pytest.mark.parametrize("status", ["login_required", "timeout", "browser_down", "error"])
def test_extract_day_skips_bundle_not_collected(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path, status: str
) -> None:
    """수집이 실패한 날의 원본(로그인 화면 등)은 추출하지 않고, 그 날 지표도 지우지 않는다."""
    _write_manifest(paths, DAY, "alpha", status=status)
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)
    called: list[RawBundle] = []

    def fake(bundle: RawBundle) -> list[Metric]:
        called.append(bundle)
        return [_metric("alpha", 9.0)]

    def loader(_s: SiteSpec) -> Extractor:
        return fake

    assert extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader) is None
    assert called == []
    assert _rows(conn, "alpha") == [(DAY.isoformat(), 4.0)]


@pytest.mark.parametrize("status", ["ok", "partial"])
def test_extract_day_extracts_ok_and_partial_bundle(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path, status: str
) -> None:
    """ok · partial 원본은 추출한다."""
    _write_manifest(paths, DAY, "alpha", status=status)

    def loader(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 9.0)]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)
    assert result is not None and result.status is SiteStatus.OK


def test_extract_day_writes_metrics_and_reports_ok(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """성공하면 OK 와 지표 수를 돌려주고, DB 에 extractor_version · run_id 를 남긴다."""
    _write_manifest(paths, DAY, "alpha")
    site = _site(tmp_path, version=3)

    def loader(_site_spec: SiteSpec) -> Extractor:
        return lambda bundle: [
            _metric("alpha", 12.0),
            _metric("alpha", 5.0, key="channel.alpha.likes"),
        ]

    run_id = db.start_run(conn, datetime.datetime(2026, 12, 10, 10, 30), "manual")
    result = extract.extract_day(paths, conn, site, DAY, run_id=run_id, loader=loader)

    assert result == extract.ExtractResult("alpha", DAY, SiteStatus.OK, 2, "")
    row = conn.execute("SELECT extractor_version, run_id FROM metrics LIMIT 1").fetchone()
    assert row == (3, run_id)


def test_extract_day_replaces_same_day_rows(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """같은 날 다시 추출하면 그 날 지표를 지우고 새로 쓴다(사라진 지표도 빠진다)."""
    _write_manifest(paths, DAY, "alpha")
    _write_manifest(paths, OTHER_DAY, "alpha")
    site = _site(tmp_path)
    db.put_metrics(conn, [_metric("alpha", 1.0, day=OTHER_DAY)], 1)

    def first(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 1.0), _metric("alpha", 2.0, key="channel.alpha.likes")]

    def second(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 9.0)]

    extract.extract_day(paths, conn, site, DAY, loader=first)
    result = extract.extract_day(paths, conn, site, DAY, loader=second)

    assert result is not None and result.count == 1
    assert _rows(conn, "alpha") == [("2026-12-09", 1.0), ("2026-12-10", 9.0)]


def test_extract_day_layout_changed_leaves_db_untouched(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """LayoutChanged 면 LAYOUT_CHANGED 를 돌려주고 기존 지표를 지우지 않는다."""
    _write_manifest(paths, DAY, "alpha")
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)

    def loader(_s: SiteSpec) -> Extractor:
        def fail(_b: RawBundle) -> list[Metric]:
            raise LayoutChanged("home: 라벨 없음 「조회수」")

        return fail

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result == extract.ExtractResult(
        "alpha", DAY, SiteStatus.LAYOUT_CHANGED, 0, "home: 라벨 없음 「조회수」"
    )
    assert _rows(conn, "alpha") == [("2026-12-10", 4.0)]


def test_extract_day_clips_long_layout_message(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """LayoutChanged 메시지는 200자로 자른다."""
    _write_manifest(paths, DAY, "alpha")

    def loader(_s: SiteSpec) -> Extractor:
        def fail(_b: RawBundle) -> list[Metric]:
            raise LayoutChanged("가" * 500)

        return fail

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)
    assert result is not None and len(result.message) == 200


def test_extract_day_other_error_reports_class_name_only(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """예상 밖 예외는 ERROR, 메시지는 예외 클래스 이름만(내용은 남기지 않는다)."""
    _write_manifest(paths, DAY, "alpha")
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)

    def loader(_s: SiteSpec) -> Extractor:
        def boom(_b: RawBundle) -> list[Metric]:
            raise KeyError("secret-token-123")

        return boom

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result == extract.ExtractResult("alpha", DAY, SiteStatus.ERROR, 0, "추출 실패: KeyError")
    assert _rows(conn, "alpha") == [("2026-12-10", 4.0)]


def test_extract_day_rejects_other_site_metrics(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """다른 사이트의 지표가 섞이면 ERROR 이고 DB 는 건드리지 않는다."""
    _write_manifest(paths, DAY, "alpha")

    def loader(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 1.0), _metric("beta", 2.0, key="channel.beta.views")]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result is not None
    assert result.status is SiteStatus.ERROR
    assert result.message == "다른 사이트 지표"
    assert _rows(conn, "alpha") == []


def test_extract_day_rejects_duplicate_metric_without_touching_db(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """같은 (키 · 기준일 · 차원)이 한 묶음에 두 번 나오면 ERROR 이고 DB 는 건드리지 않는다.

    메시지에는 키 이름만 적는다(값은 넣지 않는다).
    """
    _write_manifest(paths, DAY, "alpha")
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)

    def loader(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 1.0), _metric("alpha", 2.0)]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result is not None and result.status is SiteStatus.ERROR
    assert result.message == "중복 지표: channel.alpha.views"
    assert _rows(conn, "alpha") == [("2026-12-10", 4.0)]


def test_extract_day_same_key_with_different_dims_is_not_duplicate(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """차원이 다르면 같은 키라도 중복이 아니다."""
    _write_manifest(paths, DAY, "alpha")

    def loader(_s: SiteSpec) -> Extractor:
        first = Metric(
            obs_date=DAY,
            ref_date=DAY.isoformat(),
            site="alpha",
            key="channel.alpha.views",
            dims={"video": "A"},
            value_num=1.0,
        )
        second = Metric(
            obs_date=DAY,
            ref_date=DAY.isoformat(),
            site="alpha",
            key="channel.alpha.views",
            dims={"video": "B"},
            value_num=2.0,
        )
        return lambda b: [first, second]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result is not None and result.status is SiteStatus.OK
    assert result.count == 2


def test_extract_day_rejects_bad_value_shape_without_touching_db(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """값이 둘 다 없거나 둘 다 있는 지표는 저장 전에 거절하고 기존 행을 지우지 않는다."""
    _write_manifest(paths, DAY, "alpha")
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)

    def loader(_s: SiteSpec) -> Extractor:
        bad = Metric(obs_date=DAY, ref_date="2026-12-10", site="alpha", key="channel.alpha.views")
        return lambda b: [bad]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result is not None and result.status is SiteStatus.ERROR
    assert _rows(conn, "alpha") == [("2026-12-10", 4.0)]


def test_extract_day_reports_broken_extractor_as_error(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """추출기 적재 자체가 실패하면(예: extract 없음) ERROR 로 돌려준다."""
    _write_manifest(paths, DAY, "alpha")
    site = _site(tmp_path)
    _write_extractor_file(site, "x = 1\n")

    result = extract.extract_day(paths, conn, site, DAY)

    assert result == extract.ExtractResult(
        "alpha", DAY, SiteStatus.ERROR, 0, "추출기 적재 실패: TypeError"
    )


def test_extract_day_reports_unreadable_manifest_as_error(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """매니페스트가 깨졌으면 ERROR(읽기 실패)로 돌려준다."""
    folder = rawstore.site_dir(paths, DAY, "alpha")
    (folder / rawstore.MANIFEST_NAME).write_text("{ 깨짐", encoding="utf-8")

    def loader(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 1.0)]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result == extract.ExtractResult(
        "alpha", DAY, SiteStatus.ERROR, 0, "매니페스트 읽기 실패"
    )


# --- reextract ------------------------------------------------------------


def test_extract_reextract_runs_each_day_in_range(paths: Paths, tmp_path: Path) -> None:
    """원본이 있는 날마다 추출하고, 날짜 범위 밖은 건너뛴다."""
    site = _site(tmp_path)
    _write_extractor_file(site, GOOD_EXTRACT_PY)
    for day in (datetime.date(2026, 12, 8), OTHER_DAY, DAY):
        _write_manifest(paths, day, "alpha")

    results = extract.reextract(paths, [site], date_from=OTHER_DAY, date_to=DAY)

    assert [(r.day, r.status, r.count) for r in results] == [
        (OTHER_DAY, SiteStatus.OK, 1),
        (DAY, SiteStatus.OK, 1),
    ]
    with sqlite3.connect(paths.db) as check:
        assert _rows(check, "alpha") == [("2026-12-09", 7.0), ("2026-12-10", 7.0)]


def test_extract_reextract_skips_sites_without_extractor(paths: Paths, tmp_path: Path) -> None:
    """추출기가 없는 사이트는 결과 없이 넘어간다."""
    site = _site(tmp_path)
    _write_manifest(paths, DAY, "alpha")
    assert extract.reextract(paths, [site]) == []


def test_extract_reextract_without_dates_covers_all_days(paths: Paths, tmp_path: Path) -> None:
    """날짜를 주지 않으면 원본이 있는 모든 날을 본다."""
    site = _site(tmp_path)
    _write_extractor_file(site, GOOD_EXTRACT_PY)
    _write_manifest(paths, OTHER_DAY, "alpha")
    _write_manifest(paths, DAY, "alpha")
    results = extract.reextract(paths, [site])
    assert [r.day for r in results] == [OTHER_DAY, DAY]


def test_extract_day_insert_failure_keeps_old_rows(
    paths: Paths, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """저장 도중 실패하면 ERROR 이고 그 날의 기존 지표는 그대로 남는다(한 트랜잭션)."""
    _write_manifest(paths, DAY, "alpha")
    db.put_metrics(conn, [_metric("alpha", 4.0)], 1)
    conn.execute(
        "CREATE TRIGGER fail_on_boom BEFORE INSERT ON metrics "
        "WHEN NEW.key = 'channel.alpha.boom' BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )

    def loader(_s: SiteSpec) -> Extractor:
        return lambda b: [_metric("alpha", 9.0), _metric("alpha", 1.0, key="channel.alpha.boom")]

    result = extract.extract_day(paths, conn, _site(tmp_path), DAY, loader=loader)

    assert result == extract.ExtractResult(
        "alpha", DAY, SiteStatus.ERROR, 0, "저장 실패: IntegrityError"
    )
    assert _rows(conn, "alpha") == [("2026-12-10", 4.0)]
