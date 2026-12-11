"""과거 채우기(backfill) 단위 테스트 — CLI · runner · ego 작업 항목 · API 문맥 · 추출기 병합.

브라우저 · 네트워크는 쓰지 않는다. ego · API · 추출기 함수는 전부 가짜다.
고정 표본(tests/fixtures)은 읽기만 하고, 변형은 tmp_path 사본에서 한다.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
import sys
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

from collector import __main__ as cli
from collector import db, ego, registry, runner, textkit
from collector import extract as extract_mod
from collector.apihttp import ApiClient
from collector.config import Paths
from collector.sitekit import ApiContext
from collector.types import (
    BackfillPlan,
    LayoutChanged,
    Metric,
    PageResult,
    PageSpec,
    RawBundle,
    SiteResult,
    SiteSpec,
    SiteStatus,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
DAY = date(2026, 12, 10)
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 10, 30, tzinfo=KST)


def _site(
    root: Path,
    site_id: str,
    *,
    kind: str = "ego",
    pages: int = 1,
    backfill_script: bool = False,
    options: dict[str, Any] | None = None,
) -> SiteSpec:
    """테스트용 사이트 설정. 폴더는 root/sites/<id>. backfill_script 면 backfill.mjs 도 만든다."""
    folder = root / "sites" / site_id
    folder.mkdir(parents=True, exist_ok=True)
    if backfill_script:
        (folder / "backfill.mjs").write_text("export {};\n", encoding="utf-8")
    page_specs = tuple(
        PageSpec(id=f"p{i}", url=f"https://{site_id}.test/{i}") for i in range(pages)
    )
    return SiteSpec(
        id=site_id,
        name=site_id,
        category="sales",
        kind=kind,  # type: ignore[arg-type]
        schedule="daily 10:30",
        dir=folder,
        pages=page_specs,
        options=options if options is not None else ({"auth": "google"} if kind == "api" else {}),
    )


def _load(name: str, path: Path) -> ModuleType:
    """사이트 폴더의 파이썬 파일을 파일 경로로 불러온다."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 가 모듈을 찾을 수 있도록 실행 전에 등록한다.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _result(site_id: str) -> SiteResult:
    """결과 한 줄(가짜 실행이 돌려줄 값)."""
    return SiteResult(
        site=site_id,
        status=SiteStatus.OK,
        started_at=NOW,
        finished_at=NOW,
        pages_ok=1,
        pages_total=1,
    )


def _triggers(home: Path) -> list[str]:
    """runs 표의 trigger 값 목록."""
    conn = sqlite3.connect(Paths.at(home).db)
    try:
        rows = conn.execute("SELECT trigger FROM runs").fetchall()
    finally:
        conn.close()
    return [str(row[0]) for row in rows]


# --- CLI -------------------------------------------------------------------------------


def test_cli_backfill_unsupported_site_prints_message_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path, "wikidocs")
    monkeypatch.setattr(registry, "discover", lambda: [site])
    called: list[dict[str, Any]] = []

    def fake_run(day: date, site_ids: list[str], **kwargs: Any) -> list[SiteResult]:
        called.append(kwargs)
        return []

    monkeypatch.setattr(runner, "run", fake_run)
    assert cli.main(["backfill", "--site", "wikidocs"]) == 0
    assert "과거 채우기 없음" in capsys.readouterr().out
    assert called == []


def test_cli_backfill_supported_site_runs_with_trigger_backfill_and_no_notify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _site(tmp_path, "jakkawa", backfill_script=True)
    monkeypatch.setattr(registry, "discover", lambda: [site])
    monkeypatch.setattr(cli, "_today", lambda: DAY)
    seen: dict[str, Any] = {}

    def fake_run(day: date, site_ids: list[str], **kwargs: Any) -> list[SiteResult]:
        seen.update(day=day, site_ids=site_ids, **kwargs)
        return [_result("jakkawa")]

    monkeypatch.setattr(runner, "run", fake_run)
    assert cli.main(["backfill", "--site", "jakkawa"]) == 0
    assert seen["day"] == DAY
    assert seen["site_ids"] == ["jakkawa"]
    assert seen["trigger"] == "backfill"
    assert seen["notify"] is False
    assert seen["backfill"] == BackfillPlan(days=90, obs_date=DAY)
    assert "jakkawa\tok" in capsys.readouterr().out


def test_cli_backfill_days_option_sets_plan_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _site(tmp_path, "jakkawa", backfill_script=True)
    monkeypatch.setattr(registry, "discover", lambda: [site])
    monkeypatch.setattr(cli, "_today", lambda: DAY)
    seen: dict[str, Any] = {}

    def fake_run(day: date, site_ids: list[str], **kwargs: Any) -> list[SiteResult]:
        seen.update(kwargs)
        return [_result("jakkawa")]

    monkeypatch.setattr(runner, "run", fake_run)
    cli.main(["backfill", "--site", "jakkawa", "--days", "30"])
    assert seen["backfill"] == BackfillPlan(days=30, obs_date=DAY)


def test_cli_backfill_rejects_non_positive_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry, "discover", lambda: [])
    with pytest.raises(SystemExit):
        cli.main(["backfill", "--site", "jakkawa", "--days", "0"])


# --- runner ----------------------------------------------------------------------------


def test_runner_supports_backfill_ego_needs_script_and_api_always(tmp_path: Path) -> None:
    assert runner.supports_backfill(_site(tmp_path, "wikidocs")) is False
    assert runner.supports_backfill(_site(tmp_path, "wikidocs", backfill_script=True)) is True
    assert runner.supports_backfill(_site(tmp_path, "adpost", backfill_script=True)) is True
    assert runner.supports_backfill(_site(tmp_path, "youtube", kind="api", pages=0)) is True


def test_runner_backfill_hands_plan_to_ego_and_records_trigger(tmp_path: Path) -> None:
    home = tmp_path / "home"
    site = _site(tmp_path, "adpost", backfill_script=True)
    seen: list[BackfillPlan | None] = []

    def fake_ego(
        site_: SiteSpec, out: Path, *, backfill: BackfillPlan | None = None
    ) -> list[PageResult]:
        seen.append(backfill)
        return [PageResult(id="p0", status="ok")]

    results = runner.run(
        DAY,
        ["adpost"],
        paths=Paths.at(home),
        sites=[site],
        collect_ego=fake_ego,
        tokens={},
        clock=lambda: NOW,
        trigger="backfill",
        extract=lambda *args, **kwargs: None,
        notify=False,
        backfill=BackfillPlan(days=90, obs_date=DAY),
    )
    assert seen == [BackfillPlan(days=90, obs_date=DAY)]
    assert results[0].status is SiteStatus.OK
    assert _triggers(home) == ["backfill"]


def test_runner_without_backfill_calls_ego_without_plan_kwarg(tmp_path: Path) -> None:
    site = _site(tmp_path, "adpost", backfill_script=True)
    seen: list[dict[str, object]] = []

    def fake_ego(site_: SiteSpec, out: Path, **kwargs: object) -> list[PageResult]:
        seen.append(dict(kwargs))
        return [PageResult(id="p0", status="ok")]

    runner.run(
        DAY,
        ["adpost"],
        paths=Paths.at(tmp_path / "home"),
        sites=[site],
        collect_ego=fake_ego,
        tokens={},
        clock=lambda: NOW,
        extract=lambda *args, **kwargs: None,
        notify=False,
    )
    assert seen == [{}]


def test_runner_backfill_api_plugin_gets_backfill_days(tmp_path: Path) -> None:
    site = _site(tmp_path, "youtube", kind="api", pages=0)
    seen: list[int | None] = []

    class _NoCalls:
        """get_json 을 부르지 않는 클라이언트 대역."""

        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

    def plugin(ctx: ApiContext) -> None:
        seen.append(ctx.backfill_days)

    results = runner.run(
        DAY,
        ["youtube"],
        paths=Paths.at(tmp_path / "home"),
        sites=[site],
        load_plugin=lambda _site: plugin,
        make_client=lambda out, token: cast(ApiClient, _NoCalls()),
        tokens={"google": lambda: "t"},
        clock=lambda: NOW,
        extract=lambda *args, **kwargs: None,
        notify=False,
        backfill=BackfillPlan(days=90, obs_date=DAY),
    )
    assert seen == [90]
    assert results[0].status is SiteStatus.OK


# --- ego 작업 항목 ------------------------------------------------------------------------


def test_ego_collect_site_backfill_job_fields_and_longer_limit(tmp_path: Path) -> None:
    site = _site(tmp_path, "adpost", backfill_script=True)
    jobs: list[tuple[dict[str, Any], int]] = []

    def fake_runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        jobs.append((dict(job), limit_s))
        return {"pages": []}

    ego.collect_site(
        site, tmp_path / "out", runner=fake_runner, env={}, backfill=BackfillPlan(60, DAY)
    )
    job, limit = jobs[0]
    assert job["backfill"] == {"days": 60, "obs_date": "2026-12-10"}
    assert job["backfill_script"] == str((site.dir / "backfill.mjs").resolve())
    assert limit == ego.BACKFILL_LIMIT_S
    assert limit > site.limit_s


def test_ego_collect_site_without_backfill_keeps_normal_job(tmp_path: Path) -> None:
    site = _site(tmp_path, "adpost", backfill_script=True)
    jobs: list[tuple[dict[str, Any], int]] = []

    def fake_runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        jobs.append((dict(job), limit_s))
        return {"pages": []}

    ego.collect_site(site, tmp_path / "out", runner=fake_runner, env={})
    job, limit = jobs[0]
    assert job["backfill"] is None
    assert job["backfill_script"] is None
    assert limit == site.limit_s


# --- API: 유튜브 일별 보고서 기간 ------------------------------------------------------------


def test_youtube_backfill_daily_window_uses_backfill_days(tmp_path: Path) -> None:
    module = _load("test_sites_youtube_collect_bf", ROOT / "sites" / "youtube" / "collect.py")
    calls: dict[str, dict[str, Any]] = {}

    class _Client:
        """응답을 빈 객체로 돌려주고 요청 인자를 기록하는 클라이언트 대역."""

        def get_json(self, name: str, url: str, params: Mapping[str, Any]) -> dict[str, Any]:
            calls[name] = dict(params)
            return {}

    site = _site(tmp_path, "youtube", kind="api", pages=0)
    ctx = ApiContext(
        site=site,
        obs_date=DAY,
        out_dir=tmp_path,
        client=cast(ApiClient, _Client()),
        backfill_days=90,
    )
    module.collect(ctx)
    assert calls["an_daily"]["startDate"] == (DAY - timedelta(days=90)).isoformat()
    assert calls["an_daily"]["endDate"] == (DAY - timedelta(days=1)).isoformat()
    assert calls["an_traffic"]["startDate"] == (DAY - timedelta(days=30)).isoformat()


def test_youtube_normal_daily_window_is_30_days(tmp_path: Path) -> None:
    module = _load("test_sites_youtube_collect_nb", ROOT / "sites" / "youtube" / "collect.py")
    calls: dict[str, dict[str, Any]] = {}

    class _Client:
        """응답을 빈 객체로 돌려주고 요청 인자를 기록하는 클라이언트 대역."""

        def get_json(self, name: str, url: str, params: Mapping[str, Any]) -> dict[str, Any]:
            calls[name] = dict(params)
            return {}

    ctx = ApiContext(
        site=_site(tmp_path, "youtube", kind="api", pages=0),
        obs_date=DAY,
        out_dir=tmp_path,
        client=cast(ApiClient, _Client()),
    )
    module.collect(ctx)
    assert calls["an_daily"]["startDate"] == (DAY - timedelta(days=30)).isoformat()


# --- 추출기 병합 -----------------------------------------------------------------------


def _metric(ref: str, value: float, key: str = "sales.adpost.impressions") -> Metric:
    """테스트용 지표 한 줄."""
    return Metric(
        obs_date=DAY, ref_date=ref, site="adpost", key=key, dims={}, value_num=value
    )


def test_textkit_merge_backfill_keeps_normal_and_drops_duplicates() -> None:
    normal = [_metric("2026-11-27", 624)]
    extra = [
        _metric("2026-11-27", 241),
        _metric("2026-11-10", 100),
        _metric("2026-11-10", 7),
    ]
    merged = textkit.merge_backfill(normal, extra)
    assert [(m.ref_date, m.value_num) for m in merged] == [
        ("2026-11-27", 624.0),
        ("2026-11-10", 100.0),
    ]


def test_textkit_optional_page_file_none_when_page_missing(tmp_path: Path) -> None:
    bundle = RawBundle(site="adpost", obs_date=DAY, dir=tmp_path, manifest={"pages": []})
    assert textkit.optional_page_file(bundle, "revenue_backfill", "download") is None


def _bundle_copy(tmp_path: Path, name: str) -> Path:
    """고정 번들 폴더를 tmp_path 사본으로 만든다."""
    dest = tmp_path / "bundle"
    shutil.copytree(FIXTURES / "bundles" / name, dest)
    return dest


def _add_page(folder: Path, page: dict[str, Any]) -> None:
    """사본 매니페스트에 쪽 항목 하나를 덧붙인다."""
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["pages"].append(page)
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _bundle(folder: Path, site: str) -> RawBundle:
    """사본 폴더의 manifest.json 으로 번들을 만든다."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return RawBundle(site=site, obs_date=DAY, dir=folder, manifest=manifest)


def _value(metrics: list[Metric], key: str, ref: str) -> list[float | None]:
    """키 · 기준일이 같은 지표 값 목록(중복 확인용)."""
    return [m.value_num for m in metrics if m.key == key and m.ref_date == ref]


def test_adpost_backfill_adds_past_days_and_normal_wins_on_overlap(tmp_path: Path) -> None:
    module = _load("test_sites_adpost_extract_bf", ROOT / "sites" / "adpost" / "extract.py")
    folder = _bundle_copy(tmp_path, "adpost")
    base = module.extract(_bundle(folder, "adpost"))
    csv_src = FIXTURES / "adpost_backfill" / "revenue_backfill.csv"
    shutil.copy(csv_src, folder / "revenue_backfill.csv")
    _add_page(
        folder,
        {
            "id": "revenue_backfill",
            "status": "ok",
            "final_url": "",
            "files": {"download": "revenue_backfill.csv"},
            "error": "",
            "ms": 1,
        },
    )
    merged = module.extract(_bundle(folder, "adpost"))
    assert _value(merged, "sales.adpost.impressions", "2026-11-10") == [378.0]
    assert _value(merged, "sales.adpost.impressions", "2026-11-27") == [624.0]
    assert len(merged) == len(base) + 4


def test_adpost_backfill_failed_page_is_ignored(tmp_path: Path) -> None:
    module = _load("test_sites_adpost_extract_bf2", ROOT / "sites" / "adpost" / "extract.py")
    folder = _bundle_copy(tmp_path, "adpost")
    base = module.extract(_bundle(folder, "adpost"))
    _add_page(
        folder,
        {"id": "revenue_backfill", "status": "error", "files": {}, "error": "x", "ms": 1},
    )
    assert len(module.extract(_bundle(folder, "adpost"))) == len(base)


def test_naver_blog_backfill_pages_add_earlier_rows_and_normal_wins(tmp_path: Path) -> None:
    module = _load("test_sites_naver_extract_bf", ROOT / "sites" / "naver_blog" / "extract.py")
    folder = _bundle_copy(tmp_path, "naver_blog")
    shutil.copy(
        FIXTURES / "naver_blog" / "visit_pv_prev01.txt", folder / "visit_pv_prev01.txt"
    )
    _add_page(
        folder,
        {
            "id": "visit_pv_prev01",
            "status": "ok",
            "final_url": "",
            "files": {"text": "visit_pv_prev01.txt"},
            "error": "",
            "ms": 1,
        },
    )
    metrics = module.extract(_bundle(folder, "naver_blog"))
    key = "channel.naver_blog.pv_daily"
    assert _value(metrics, key, "2026-11-11") == [362.0]
    # 11-25 은 평소 쪽(871)이 이긴다 — 과거 쪽(100)은 버린다
    assert _value(metrics, key, "2026-11-25") == [871.0]
    assert len(_value(metrics, key, "2026-12-09")) == 1


def test_naver_blog_without_backfill_pages_is_unchanged(tmp_path: Path) -> None:
    module = _load("test_sites_naver_extract_bf2", ROOT / "sites" / "naver_blog" / "extract.py")
    folder = _bundle_copy(tmp_path, "naver_blog")
    metrics = module.extract(_bundle(folder, "naver_blog"))
    assert _value(metrics, "channel.naver_blog.pv_daily", "2026-11-11") == []


def test_jakkawa_backfill_snapshot_adds_other_year_and_normal_wins(tmp_path: Path) -> None:
    module = _load("test_sites_jakkawa_extract_bf", ROOT / "sites" / "jakkawa" / "extract.py")
    folder = _bundle_copy(tmp_path, "jakkawa")
    base = module.extract(_bundle(folder, "jakkawa"))
    shutil.copy(
        FIXTURES / "jakkawa_backfill" / "monthly_1_2024.snap.txt",
        folder / "monthly_1_2024.snap.txt",
    )
    _add_page(
        folder,
        {
            "id": "monthly_1_2024",
            "status": "ok",
            "final_url": "",
            "files": {"snapshot": "monthly_1_2024.snap.txt"},
            "error": "",
            "ms": 1,
        },
    )
    merged = module.extract(_bundle(folder, "jakkawa"))
    old = [m for m in merged if m.ref_date.startswith("2024-")]
    assert old, "2024 달 지표가 있어야 한다"
    assert all(m.key.startswith("sales.jakkawa.") for m in old)
    recent_base = sorted((m.key, m.ref_date, sorted(m.dims.items())) for m in base)
    recent_merged = sorted(
        (m.key, m.ref_date, sorted(m.dims.items())) for m in merged if m.ref_date.startswith("2026")
    )
    assert recent_base == recent_merged


def test_jakkawa_backfill_failed_snapshot_is_ignored(tmp_path: Path) -> None:
    module = _load("test_sites_jakkawa_extract_bf2", ROOT / "sites" / "jakkawa" / "extract.py")
    folder = _bundle_copy(tmp_path, "jakkawa")
    base = module.extract(_bundle(folder, "jakkawa"))
    _add_page(
        folder,
        {"id": "monthly_1_2023", "status": "error", "files": {}, "error": "x", "ms": 1},
    )
    assert len(module.extract(_bundle(folder, "jakkawa"))) == len(base)


def test_jakkawa_missing_normal_table_raises_when_backfill_present(tmp_path: Path) -> None:
    module = _load("test_sites_jakkawa_extract_bf3", ROOT / "sites" / "jakkawa" / "extract.py")
    folder = _bundle_copy(tmp_path, "jakkawa")
    text = (folder / "monthly.snap.txt").read_text(encoding="utf-8")
    (folder / "monthly.snap.txt").write_text(
        text.replace("월별 판매액 및 정산액", "다른 제목"), encoding="utf-8"
    )
    with pytest.raises(LayoutChanged):
        module.extract(_bundle(folder, "jakkawa"))


def test_jakkawa_backfill_empty_old_format_year_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """판매가 없던 해의 빈 표는 옛 양식(「기부금액」 열)이어도 건너뛴다 (12-10 실데이터)."""
    module = _load("test_sites_jakkawa_extract_bf_empty", ROOT / "sites" / "jakkawa" / "extract.py")
    folder = _bundle_copy(tmp_path, "jakkawa")
    base = module.extract(_bundle(folder, "jakkawa"))
    shutil.copy(
        FIXTURES / "jakkawa_backfill" / "monthly_1_2024.snap.txt",
        folder / "monthly_1_2022.snap.txt",
    )
    _add_page(
        folder,
        {
            "id": "monthly_1_2022",
            "status": "ok",
            "final_url": "",
            "files": {"snapshot": "monthly_1_2022.snap.txt"},
            "error": "",
            "ms": 1,
        },
    )
    real_read = module._read_table

    def fake_read(nodes: Any, title: str, where: str, *, allow_empty: bool = False) -> Any:
        if where.startswith("monthly_1_2022"):
            return module._Table(
                header=("도서명", "정산액", "기부금액", "판매액합계"), months=(), rows=()
            )
        return real_read(nodes, title, where, allow_empty=allow_empty)

    monkeypatch.setattr(module, "_read_table", fake_read)
    merged = module.extract(_bundle(folder, "jakkawa"))
    assert len(merged) == len(base)


# --- 과거 채우기 이력 보존: 같은 날 평소 수집이 manifest 를 다시 써도 과거 쪽은 남는다 -----------

FAKE_BACKFILL_EXTRACT = '''
from collector.textkit import backfill_files, merge_backfill, metric


def extract(bundle):
    """평소 지표 1개 + 과거 채우기 쪽(p0_prev)의 값을 과거 기준일(2026-11-01)로 더한다."""
    normal = [metric(bundle, "sales.fake.x", 1.0)]
    extra = [
        metric(bundle, "sales.fake.x", float(text), ref_date="2026-11-01")
        for _page_id, text in backfill_files(bundle, "p0_prev", "text")
    ]
    return merge_backfill(normal, extra)
'''


def _fake_ego_page(page_id: str, text: str) -> Any:
    """쪽 하나의 글자 파일을 쓰고 ok 결과를 돌려주는 가짜 ego 수집 함수."""

    def fake(
        site_: SiteSpec, out: Path, *, backfill: BackfillPlan | None = None
    ) -> list[PageResult]:
        name = f"{page_id}.txt"
        (out / name).write_text(text, encoding="utf-8")
        return [PageResult(id=page_id, status="ok", files={"text": name})]

    return fake


def _run_fake_day(
    home: Path, site: SiteSpec, collect: Any, backfill: BackfillPlan | None = None
) -> None:
    """가짜 ego 수집 + 실제 추출기로 DAY 하루를 돌린다(알림 · 브라우저 없음)."""
    runner.run(
        DAY,
        [site.id],
        paths=Paths.at(home),
        sites=[site],
        collect_ego=collect,
        tokens={},
        clock=lambda: NOW,
        trigger="backfill" if backfill is not None else "schedule",
        notify=False,
        backfill=backfill,
    )


def _fake_rows(home: Path) -> list[tuple[str, float | None]]:
    """DB 의 가짜 지표 (기준일, 값) 목록."""
    conn = db.connect(Paths.at(home).db)
    try:
        return [
            (metric_row.ref_date, metric_row.value_num)
            for metric_row in db.query_metrics(conn, ["sales.fake.x"])
        ]
    finally:
        conn.close()


def test_normal_run_same_day_keeps_backfill_rows_in_db(tmp_path: Path) -> None:
    home = tmp_path / "home"
    site = _site(tmp_path, "fake", backfill_script=True)
    (site.dir / "extract.py").write_text(FAKE_BACKFILL_EXTRACT, encoding="utf-8")
    _run_fake_day(home, site, _fake_ego_page("p0_prev", "5"), BackfillPlan(days=90, obs_date=DAY))
    assert ("2026-11-01", 5.0) in _fake_rows(home)

    # 같은 날 평소 수집: manifest 를 새로 쓰지만 과거 채우기 쪽 항목은 남아야 한다.
    _run_fake_day(home, site, _fake_ego_page("p0", "7"))
    rows = _fake_rows(home)
    assert ("2026-11-01", 5.0) in rows
    assert ("2026-12-10", 1.0) in rows


def test_reextract_after_normal_run_same_day_keeps_backfill_rows(tmp_path: Path) -> None:
    home = tmp_path / "home"
    site = _site(tmp_path, "fake", backfill_script=True)
    (site.dir / "extract.py").write_text(FAKE_BACKFILL_EXTRACT, encoding="utf-8")
    _run_fake_day(home, site, _fake_ego_page("p0_prev", "5"), BackfillPlan(days=90, obs_date=DAY))
    _run_fake_day(home, site, _fake_ego_page("p0", "7"))

    # 재추출도 같은 결과여야 한다: 과거 쪽을 다시 읽는다.
    extract_mod.reextract(Paths.at(home), [site])
    rows = _fake_rows(home)
    assert ("2026-11-01", 5.0) in rows
    assert ("2026-12-10", 1.0) in rows
