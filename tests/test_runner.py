"""runner 모듈 단위 테스트 — 사이트 상태 판정 · 매니페스트 · DB 기록 · 실행 상태.

브라우저와 네트워크는 쓰지 않는다. ego 수집 · API 클라이언트 · 플러그인은 전부 가짜다.
"""

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from collector import db, rawstore, runner, sitekit
from collector.apihttp import ApiClient, ApiError, AuthError, QuotaError
from collector.config import Paths
from collector.ego import BrowserDown, EgoError, EgoTimeout
from collector.extract import ExtractResult
from collector.registry import SiteConfigError
from collector.sitekit import ApiContext
from collector.types import PageResult, PageSpec, SiteResult, SiteSpec, SiteStatus

DAY = date(2026, 12, 10)
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 10, 30, tzinfo=KST)

EgoScript = dict[str, list[PageResult] | Exception]
ExtractFn = Callable[..., ExtractResult | None]


def _clock() -> datetime:
    """고정된 현재 시각."""
    return NOW


def _page(
    page_id: str,
    status: Literal["ok", "login", "error", "timeout"] = "ok",
    error: str = "",
) -> PageResult:
    """쪽 결과 하나를 만든다."""
    return PageResult(id=page_id, status=status, final_url="https://x.test/", error=error, ms=5)


def _site(
    tmp_path: Path,
    site_id: str,
    *,
    kind: str = "ego",
    pages: int = 1,
    options: dict[str, Any] | None = None,
) -> SiteSpec:
    """테스트용 사이트 설정. 폴더는 tmp_path/sites/<id> 에 만든다."""
    folder = tmp_path / "sites" / site_id
    folder.mkdir(parents=True, exist_ok=True)
    page_specs = tuple(
        PageSpec(id=f"p{i}", url=f"https://{site_id}.test/{i}") for i in range(pages)
    )
    return SiteSpec(
        id=site_id,
        name=site_id,
        category="channel",
        kind=kind,  # type: ignore[arg-type]
        schedule="daily 10:30",
        dir=folder,
        pages=page_specs,
        options=options if options is not None else ({"auth": "google"} if kind == "api" else {}),
    )


class FakeClient:
    """ApiClient 대역 — get_json 호출을 calls 에 기록하고, 지정하면 오류를 낸다."""

    def __init__(self, out_dir: Path, token: Callable[[], str], *, fail: Exception | None = None):
        """가짜 클라이언트를 만든다."""
        self.out_dir = out_dir
        self.token = token
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def get_json(self, name: str, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """호출을 기록한다. fail 이 있으면 호출 뒤 그 오류를 던진다."""
        self.calls.append({"name": name, "url": url, "status": 200, "file": f"api/{name}.json"})
        if self.fail is not None:
            raise self.fail
        return {}


def _plugin(calls: int = 1, fail: Exception | None = None) -> Callable[[ApiContext], None]:
    """ctx.client.get_json 을 calls 번 부르는 플러그인. fail 이면 호출 뒤 던진다."""

    def collect(ctx: ApiContext) -> None:
        for index in range(calls):
            ctx.client.get_json(f"call_{index}", "https://api.test/v1", {})
        if fail is not None:
            raise fail

    return collect


def _make_client(
    fail: Exception | None = None,
) -> Callable[[Path, Callable[[], str]], ApiClient]:
    """make_client 대역. 만든 클라이언트는 cast 로 ApiClient 취급한다."""

    def factory(out: Path, token: Callable[[], str]) -> ApiClient:
        return cast(ApiClient, FakeClient(out, token, fail=fail))

    return factory


def _ego(script: EgoScript, seen: list[str]) -> Callable[[SiteSpec, Path], list[PageResult]]:
    """사이트 id 별 결과(또는 던질 예외)를 돌려주는 collect_ego 대역. 호출 순서를 seen 에 쌓는다."""

    def collect(site: SiteSpec, out: Path) -> list[PageResult]:
        seen.append(site.id)
        value = script[site.id]
        if isinstance(value, Exception):
            raise value
        return value

    return collect


def _run(
    tmp_path: Path,
    sites: list[SiteSpec],
    *,
    script: EgoScript | None = None,
    seen: list[str] | None = None,
    plugin: Callable[[ApiContext], None] | None = None,
    make_client: Callable[[Path, Callable[[], str]], ApiClient] | None = None,
    site_ids: list[str] | None = None,
    extract_fn: ExtractFn | None = None,
    notify: bool = True,
) -> list[SiteResult]:
    """runner.run 을 가짜들로 실행한다. 토큰은 항상 가짜 공급자를 준다."""
    home = tmp_path / "home"
    recorded: list[str] = [] if seen is None else seen
    extra: dict[str, Any] = {} if extract_fn is None else {"extract": extract_fn}
    return runner.run(
        DAY,
        site_ids,
        paths=Paths.at(home),
        sites=sites,
        collect_ego=_ego(script or {}, recorded),
        load_plugin=lambda site: plugin if plugin is not None else _plugin(),
        make_client=make_client if make_client is not None else _make_client(),
        tokens={"google": lambda: "token-value"},
        clock=_clock,
        trigger="manual",
        notify=notify,
        **extra,
    )


def _run_status(home: Path) -> str:
    """가장 최근 실행의 status 를 읽는다."""
    conn = sqlite3.connect(home / "metrics.sqlite3")
    try:
        row = conn.execute("SELECT status FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return str(row[0])


def test_runner_all_ok_marks_every_site_ok(tmp_path: Path) -> None:
    """모든 ego · api 사이트가 성공하면 전부 OK 이고 실행은 ok 다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta", kind="api", pages=0)]
    script: EgoScript = {"alpha": [_page("p0")]}
    results = _run(tmp_path, sites, script=script)

    assert [(r.site, r.status) for r in results] == [
        ("alpha", SiteStatus.OK),
        ("beta", SiteStatus.OK),
    ]
    assert _run_status(tmp_path / "home") == "ok"


def test_runner_login_page_marks_login_required(tmp_path: Path) -> None:
    """쪽 하나라도 login 이면 LOGIN_REQUIRED 다(성공한 쪽이 있어도)."""
    sites = [_site(tmp_path, "alpha", pages=2)]
    script: EgoScript = {"alpha": [_page("p0"), _page("p1", status="login")]}
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.LOGIN_REQUIRED
    assert _run_status(tmp_path / "home") == "failed"


def test_runner_some_ok_pages_mark_partial_with_first_error(tmp_path: Path) -> None:
    """일부 쪽만 성공하면 PARTIAL 이고 메시지는 첫 오류, 개수는 성공/전체."""
    sites = [_site(tmp_path, "alpha", pages=2)]
    script: EgoScript = {
        "alpha": [_page("p0"), _page("p1", status="error", error="셀렉터 없음")],
    }
    results = _run(tmp_path, sites, script=script)

    result = results[0]
    assert result.status is SiteStatus.PARTIAL
    assert result.message == "셀렉터 없음"
    assert (result.pages_ok, result.pages_total) == (1, 2)


def test_runner_no_ok_pages_marks_error(tmp_path: Path) -> None:
    """성공한 쪽이 하나도 없으면 ERROR 이고 실행은 failed 다."""
    sites = [_site(tmp_path, "alpha", pages=1)]
    script: EgoScript = {"alpha": [_page("p0", status="error", error="시간 초과")]}
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.ERROR
    assert results[0].message == "시간 초과"
    assert _run_status(tmp_path / "home") == "failed"


def test_runner_ego_timeout_and_error_map_to_their_statuses(tmp_path: Path) -> None:
    """EgoTimeout 은 TIMEOUT, EgoError 는 ERROR 다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta")]
    script: EgoScript = {"alpha": EgoTimeout("제한 시간 초과"), "beta": EgoError("결과 없음")}
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.TIMEOUT
    assert results[0].message == "제한 시간 초과"
    assert results[1].status is SiteStatus.ERROR
    assert results[1].message == "결과 없음"


def test_runner_browser_down_skips_later_ego_but_runs_api(tmp_path: Path) -> None:
    """BrowserDown 뒤의 ego 사이트는 수집을 부르지 않고 BROWSER_DOWN, api 사이트는 그대로 돈다."""
    sites = [
        _site(tmp_path, "alpha"),
        _site(tmp_path, "beta"),
        _site(tmp_path, "gamma", kind="api", pages=0),
    ]
    seen: list[str] = []
    script: EgoScript = {"alpha": BrowserDown("ego-browser 꺼짐"), "beta": [_page("p0")]}
    results = _run(tmp_path, sites, script=script, seen=seen)

    assert seen == ["alpha"]
    assert [r.status for r in results] == [
        SiteStatus.BROWSER_DOWN,
        SiteStatus.BROWSER_DOWN,
        SiteStatus.OK,
    ]
    assert results[0].message == "ego-browser 꺼짐"


def test_runner_browser_down_turns_api_supplement_into_partial(tmp_path: Path) -> None:
    """ego 가 꺼져 있으면 api 사이트의 화면 보조 쪽은 건너뛰고 PARTIAL 이 된다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "gamma", kind="api", pages=2)]
    seen: list[str] = []
    script: EgoScript = {"alpha": BrowserDown("꺼짐")}
    results = _run(tmp_path, sites, script=script, seen=seen)

    assert seen == ["alpha"]
    assert results[1].status is SiteStatus.PARTIAL


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AuthError("인증 실패 (HTTP 401)"), SiteStatus.AUTH_REQUIRED),
        (QuotaError("쿼터 초과 (HTTP 429)"), SiteStatus.QUOTA),
        (ApiError("API 오류 (HTTP 500)"), SiteStatus.ERROR),
    ],
)
def test_runner_api_errors_map_to_statuses(
    tmp_path: Path, error: Exception, expected: SiteStatus
) -> None:
    """api 플러그인이 던진 AuthError · QuotaError · ApiError 를 상태로 옮긴다."""
    sites = [_site(tmp_path, "gamma", kind="api", pages=0)]
    results = _run(tmp_path, sites, plugin=_plugin(fail=error))

    assert results[0].status is expected
    assert results[0].message == str(error)


def test_runner_missing_auth_setting_marks_auth_required(tmp_path: Path) -> None:
    """options 의 auth 키에 맞는 토큰 공급자가 없으면 AUTH_REQUIRED 다."""
    sites = [_site(tmp_path, "gamma", kind="api", pages=0, options={"auth": "naver"})]
    results = _run(tmp_path, sites)

    assert results[0].status is SiteStatus.AUTH_REQUIRED
    assert results[0].message == "auth 설정 없음"


def test_runner_api_ok_with_partial_supplement_is_partial(tmp_path: Path) -> None:
    """api 는 성공했지만 화면 보조 쪽이 일부만 성공하면 PARTIAL, 개수는 api 호출 + 쪽을 더한다."""
    sites = [_site(tmp_path, "gamma", kind="api", pages=2)]
    script: EgoScript = {"gamma": [_page("p0"), _page("p1", status="error", error="없음")]}
    results = _run(tmp_path, sites, script=script, plugin=_plugin(calls=2))

    result = results[0]
    assert result.status is SiteStatus.PARTIAL
    assert result.message == "없음"
    assert (result.pages_ok, result.pages_total) == (3, 4)


def test_runner_api_ok_with_full_supplement_is_ok(tmp_path: Path) -> None:
    """api 와 화면 보조 쪽이 모두 성공하면 OK 다."""
    sites = [_site(tmp_path, "gamma", kind="api", pages=1)]
    script: EgoScript = {"gamma": [_page("p0")]}
    results = _run(tmp_path, sites, script=script, plugin=_plugin(calls=1))

    assert results[0].status is SiteStatus.OK
    assert (results[0].pages_ok, results[0].pages_total) == (2, 2)


def test_runner_unexpected_exception_reports_class_name_only(tmp_path: Path) -> None:
    """예상 밖 예외는 클래스 이름만 남긴다. 예외 메시지(비밀이 섞일 수 있음)는 넣지 않는다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "gamma", kind="api", pages=0)]
    script: EgoScript = {"alpha": RuntimeError("token=SECRET-VALUE")}
    results = _run(tmp_path, sites, script=script)
    api_results = _run(tmp_path, [sites[1]], plugin=_plugin(fail=KeyError("SECRET-KEY")))

    assert results[0].status is SiteStatus.ERROR
    assert results[0].message == "RuntimeError"
    assert api_results[0].message == "KeyError"
    assert "SECRET" not in results[0].message + api_results[0].message


def test_runner_truncates_long_error_messages(tmp_path: Path) -> None:
    """ego · api 오류 메시지는 200자로 자른다."""
    sites = [_site(tmp_path, "alpha")]
    script: EgoScript = {"alpha": EgoError("가" * 500)}
    results = _run(tmp_path, sites, script=script)

    assert len(results[0].message) == 200


def test_runner_writes_manifest_and_site_runs(tmp_path: Path) -> None:
    """사이트마다 매니페스트를 쓰고 site_runs 에 한 줄씩 남긴다."""
    sites = [_site(tmp_path, "gamma", kind="api", pages=1)]
    script: EgoScript = {"gamma": [_page("p0")]}
    _run(tmp_path, sites, script=script, plugin=_plugin(calls=1))

    manifest_path = tmp_path / "home" / "raw" / "2026-12-10" / "gamma" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["site"] == "gamma"
    assert manifest["obs_date"] == "2026-12-10"
    assert manifest["kind"] == "api"
    assert manifest["status"] == "ok"
    assert manifest["extractor_version"] == 1
    assert manifest["started_at"] == NOW.isoformat()
    assert manifest["pages"][0]["id"] == "p0"
    assert manifest["api"][0]["name"] == "call_0"

    conn = db.connect(tmp_path / "home" / "metrics.sqlite3")
    try:
        latest = db.latest_site_runs(conn)
    finally:
        conn.close()
    assert [(r.site, r.status, r.pages_ok, r.pages_total) for r in latest] == [
        ("gamma", SiteStatus.OK, 2, 2)
    ]


def test_runner_site_ids_select_subset_in_requested_order(tmp_path: Path) -> None:
    """site_ids 가 있으면 그 사이트만 요청한 순서대로 돈다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta")]
    seen: list[str] = []
    script: EgoScript = {"alpha": [_page("p0")], "beta": [_page("p0")]}
    results = _run(tmp_path, sites, script=script, seen=seen, site_ids=["beta"])

    assert seen == ["beta"]
    assert [r.site for r in results] == ["beta"]


def test_runner_unknown_site_id_raises_config_error(tmp_path: Path) -> None:
    """모르는 사이트 id 는 SiteConfigError 다."""
    sites = [_site(tmp_path, "alpha")]
    with pytest.raises(SiteConfigError):
        _run(tmp_path, sites, site_ids=["nope"])


def test_runner_default_tokens_not_touched_without_api_sites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """api 사이트가 없으면 기본 토큰 공급자(비밀 파일)를 만들지 않는다."""

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("토큰 공급자가 만들어짐")

    monkeypatch.setattr(runner, "GoogleAuth", boom)
    sites = [_site(tmp_path, "alpha")]
    results = runner.run(
        DAY,
        None,
        paths=Paths.at(tmp_path / "home"),
        sites=sites,
        collect_ego=_ego({"alpha": [_page("p0")]}, []),
        clock=_clock,
    )
    assert results[0].status is SiteStatus.OK


def test_runner_finish_status_partial_when_mixed(tmp_path: Path) -> None:
    """일부 사이트만 OK 면 실행 상태는 partial 이다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta")]
    script: EgoScript = {"alpha": [_page("p0")], "beta": RuntimeError("x")}
    _run(tmp_path, sites, script=script)
    assert _run_status(tmp_path / "home") == "partial"


def test_runner_prunes_old_screenshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """실행 끝에 prune_screenshots 를 기준일과 함께 부른다."""
    seen: list[tuple[Paths, date]] = []

    def fake_prune(paths: Paths, today: date, keep_days: int = 30) -> int:
        seen.append((paths, today))
        return 0

    monkeypatch.setattr(rawstore, "prune_screenshots", fake_prune)
    _run(tmp_path, [_site(tmp_path, "alpha")], script={"alpha": [_page("p0")]})
    assert seen == [(Paths.at(tmp_path / "home"), DAY)]


def test_load_api_plugin_returns_collect(tmp_path: Path) -> None:
    """collect.py 의 collect 를 돌려준다."""
    site = _site(tmp_path, "gamma", kind="api", pages=0)
    (site.dir / "collect.py").write_text("def collect(ctx):\n    return None\n", encoding="utf-8")
    collect = sitekit.load_api_plugin(site)
    assert callable(collect)


def test_load_api_plugin_without_collect_raises_type_error(tmp_path: Path) -> None:
    """collect 함수가 없으면 TypeError 다."""
    site = _site(tmp_path, "gamma", kind="api", pages=0)
    (site.dir / "collect.py").write_text("VALUE = 1\n", encoding="utf-8")
    with pytest.raises(TypeError):
        sitekit.load_api_plugin(site)


def test_runner_all_timeout_pages_mark_timeout(tmp_path: Path) -> None:
    """모든 쪽이 timeout 이면 사이트 상태는 TIMEOUT 이다."""
    sites = [_site(tmp_path, "alpha", pages=2)]
    script: EgoScript = {
        "alpha": [_page("p0", "timeout", "제한 시간"), _page("p1", "timeout", "제한 시간")],
    }
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.TIMEOUT
    assert results[0].message == "제한 시간"


def test_runner_timeout_with_ok_page_marks_partial(tmp_path: Path) -> None:
    """성공한 쪽과 timeout 쪽이 섞이면 PARTIAL 이고 메시지는 제한 시간이다."""
    sites = [_site(tmp_path, "alpha", pages=2)]
    script: EgoScript = {"alpha": [_page("p0"), _page("p1", "timeout", "제한 시간")]}
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.PARTIAL
    assert results[0].message == "제한 시간"
    assert (results[0].pages_ok, results[0].pages_total) == (1, 2)


def test_runner_site_dir_failure_marks_error_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """원본 폴더를 못 만들면 그 사이트만 ERROR(클래스 이름)로 남기고 다음 사이트를 계속한다."""
    real_site_dir = rawstore.site_dir

    def flaky_site_dir(paths: Paths, day: date, site: str, *, create: bool = True) -> Path:
        if site == "alpha":
            raise PermissionError("denied")
        return real_site_dir(paths, day, site, create=create)

    monkeypatch.setattr(rawstore, "site_dir", flaky_site_dir)
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta")]
    results = _run(tmp_path, sites, script={"alpha": [_page("p0")], "beta": [_page("p0")]})

    assert [(r.site, r.status) for r in results] == [
        ("alpha", SiteStatus.ERROR),
        ("beta", SiteStatus.OK),
    ]
    assert results[0].message == "PermissionError"
    conn = sqlite3.connect(tmp_path / "home" / "metrics.sqlite3")
    try:
        rows = conn.execute("SELECT site, status FROM site_runs ORDER BY site").fetchall()
    finally:
        conn.close()
    assert rows == [("alpha", "error"), ("beta", "ok")]
    assert _run_status(tmp_path / "home") == "partial"


def test_runner_manifest_failure_keeps_status_and_adds_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """매니페스트 쓰기가 실패해도 사이트 상태는 유지하고 메시지에 표시만 붙인다."""

    def broken_manifest(folder: Path, manifest: Any) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(rawstore, "write_manifest", broken_manifest)
    results = _run(tmp_path, [_site(tmp_path, "alpha")], script={"alpha": [_page("p0")]})

    assert results[0].status is SiteStatus.OK
    assert results[0].message == "(manifest 실패)"


def test_runner_manifest_failure_appends_note_to_existing_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """기존 메시지가 있으면 뒤에 붙이고, 전체 길이는 200자 안으로 맞춘다."""

    def broken_manifest(folder: Path, manifest: Any) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(rawstore, "write_manifest", broken_manifest)
    script: EgoScript = {"alpha": EgoError("가" * 500)}
    results = _run(tmp_path, [_site(tmp_path, "alpha")], script=script)

    assert results[0].message.endswith(" (manifest 실패)")
    assert len(results[0].message) == 200


def test_runner_unexpected_escape_finishes_run_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """루프 바깥으로 예외가 새면 실행 기록은 failed 로 닫히고 예외는 그대로 올라간다."""

    def broken_record(conn: sqlite3.Connection, run_id: int, result: SiteResult) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(db, "record_site", broken_record)
    with pytest.raises(RuntimeError):
        _run(tmp_path, [_site(tmp_path, "alpha")], script={"alpha": [_page("p0")]})
    assert _run_status(tmp_path / "home") == "failed"


def _extract_returning(result: ExtractResult | None, calls: list[str]) -> ExtractFn:
    """항상 같은 결과를 주는 추출 대역. 부른 사이트 id 를 calls 에 쌓는다."""

    def fake(*args: Any, **kwargs: Any) -> ExtractResult | None:
        site = args[2]
        calls.append(site.id)
        return result

    return fake


def _extract_ok(site_id: str, count: int) -> ExtractResult:
    """추출 성공 결과."""
    return ExtractResult(site_id, DAY, SiteStatus.OK, count, "")


def test_runner_extract_ok_appends_metric_count_to_message(tmp_path: Path) -> None:
    """추출이 성공하면 상태는 그대로 OK 이고, 메시지가 비어 있으면 「지표 N」만 남긴다."""
    calls: list[str] = []
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0")]},
        extract_fn=_extract_returning(_extract_ok("alpha", 12), calls),
    )
    assert calls == ["alpha"]
    assert results[0].status is SiteStatus.OK
    assert results[0].message == "지표 12"


def test_runner_extract_ok_keeps_existing_message(tmp_path: Path) -> None:
    """수집 메시지가 있으면 「 · 지표 N」을 뒤에 붙인다."""
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha", pages=2)],
        script={"alpha": [_page("p0"), _page("p1", status="error", error="셀렉터 없음")]},
        extract_fn=_extract_returning(_extract_ok("alpha", 3), []),
    )
    assert results[0].status is SiteStatus.PARTIAL
    assert results[0].message == "셀렉터 없음 · 지표 3"
    assert (results[0].pages_ok, results[0].pages_total) == (1, 2)


def test_runner_extract_layout_changed_marks_site_and_keeps_counts(tmp_path: Path) -> None:
    """추출이 LAYOUT_CHANGED 면 사이트 상태도 LAYOUT_CHANGED, 쪽 수는 그대로."""
    layout = ExtractResult("alpha", DAY, SiteStatus.LAYOUT_CHANGED, 0, "home: 라벨 없음")
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0")]},
        extract_fn=_extract_returning(layout, []),
    )
    assert results[0].status is SiteStatus.LAYOUT_CHANGED
    assert results[0].message == "home: 라벨 없음"
    assert (results[0].pages_ok, results[0].pages_total) == (1, 1)


def test_runner_extract_error_marks_site_error(tmp_path: Path) -> None:
    """추출 ERROR 면 사이트 상태도 ERROR 다."""
    error = ExtractResult("alpha", DAY, SiteStatus.ERROR, 0, "추출 실패: KeyError")
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0")]},
        extract_fn=_extract_returning(error, []),
    )
    assert results[0].status is SiteStatus.ERROR
    assert results[0].message == "추출 실패: KeyError"


def test_runner_extract_none_leaves_result_unchanged(tmp_path: Path) -> None:
    """추출기가 없어 None 이면 결과를 건드리지 않는다."""
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0")]},
        extract_fn=_extract_returning(None, []),
    )
    assert results[0].status is SiteStatus.OK
    assert results[0].message == ""


def test_runner_extract_skipped_for_login_and_error_sites(tmp_path: Path) -> None:
    """수집이 OK · PARTIAL 이 아니면 추출을 부르지 않는다."""
    calls: list[str] = []
    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0", status="login")]},
        extract_fn=_extract_returning(_extract_ok("alpha", 1), calls),
    )
    assert results[0].status is SiteStatus.LOGIN_REQUIRED
    assert calls == []


def test_runner_extract_exception_is_guarded_and_run_continues(tmp_path: Path) -> None:
    """추출이 예외를 던져도 실행은 끝까지 가고, 그 사이트만 ERROR(클래스 이름)가 된다."""

    def broken(*args: Any, **kwargs: Any) -> ExtractResult | None:
        if args[2].id == "alpha":
            raise RuntimeError("secret-value")
        return _extract_ok("beta", 2)

    results = _run(
        tmp_path,
        [_site(tmp_path, "alpha"), _site(tmp_path, "beta")],
        script={"alpha": [_page("p0")], "beta": [_page("p0")]},
        extract_fn=broken,
    )
    assert [(r.site, r.status) for r in results] == [
        ("alpha", SiteStatus.ERROR),
        ("beta", SiteStatus.OK),
    ]
    assert results[0].message == "추출 실패: RuntimeError"
    assert results[1].message == "지표 2"


def test_runner_layout_changed_alone_finishes_run_as_failed(tmp_path: Path) -> None:
    """LAYOUT_CHANGED 만 있으면 실행은 failed."""
    layout = ExtractResult("alpha", DAY, SiteStatus.LAYOUT_CHANGED, 0, "x")
    _run(
        tmp_path,
        [_site(tmp_path, "alpha")],
        script={"alpha": [_page("p0")]},
        extract_fn=_extract_returning(layout, []),
    )
    assert _run_status(tmp_path / "home") == "failed"


def test_runner_layout_changed_beside_ok_finishes_run_as_partial(tmp_path: Path) -> None:
    """다른 사이트가 OK 면 LAYOUT_CHANGED 가 섞인 실행은 partial."""
    layout = ExtractResult("alpha", DAY, SiteStatus.LAYOUT_CHANGED, 0, "x")

    def fake(*args: Any, **kwargs: Any) -> ExtractResult | None:
        return layout if args[2].id == "alpha" else None

    _run(
        tmp_path,
        [_site(tmp_path, "alpha"), _site(tmp_path, "beta")],
        script={"alpha": [_page("p0")], "beta": [_page("p0")]},
        extract_fn=fake,
    )
    assert _run_status(tmp_path / "home") == "partial"


@pytest.fixture(autouse=True)
def _stub_notify(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """실행 후 알림을 가짜로 바꾼다. 테스트가 실제 맥 알림 · 메일을 보내지 않게 한다."""
    calls: list[dict[str, Any]] = []

    def fake_notify(results: Any, extract_results: Any = (), **kwargs: Any) -> None:
        """호출을 기록하고 아무것도 보내지 않는다."""
        calls.append({"results": list(results), **kwargs})

    monkeypatch.setattr(runner, "notify_run", fake_notify)
    return calls


def test_runner_notifies_once_after_run_with_results(
    tmp_path: Path, _stub_notify: list[dict[str, Any]]
) -> None:
    """실행이 끝나면 그 실행의 결과로 알림을 정확히 한 번 부른다."""
    sites = [_site(tmp_path, "alpha"), _site(tmp_path, "beta", pages=1)]
    script: EgoScript = {"alpha": [_page("p0")], "beta": [_page("p0", status="login")]}
    results = _run(tmp_path, sites, script=script)

    assert len(_stub_notify) == 1
    sent = _stub_notify[0]["results"]
    assert [(r.site, r.status) for r in sent] == [(r.site, r.status) for r in results]


def test_runner_notify_false_skips_notification(
    tmp_path: Path, _stub_notify: list[dict[str, Any]]
) -> None:
    """notify=False 면 문제가 있어도 알림을 부르지 않는다."""
    sites = [_site(tmp_path, "alpha")]
    script: EgoScript = {"alpha": [_page("p0", status="login")]}
    results = _run(tmp_path, sites, script=script, notify=False)

    assert results[0].status is SiteStatus.LOGIN_REQUIRED
    assert _stub_notify == []


def test_runner_notify_failure_does_not_change_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """알림이 예외를 내도 실행은 예외 없이 끝나고 결과 · 실행 상태는 그대로다."""

    def broken(results: Any, extract_results: Any = (), **kwargs: Any) -> None:
        """항상 실패하는 알림 대역."""
        raise RuntimeError("알림 실패")

    monkeypatch.setattr(runner, "notify_run", broken)
    sites = [_site(tmp_path, "alpha")]
    script: EgoScript = {"alpha": [_page("p0", status="login")]}
    results = _run(tmp_path, sites, script=script)

    assert results[0].status is SiteStatus.LOGIN_REQUIRED
    assert _run_status(tmp_path / "home") == "failed"


def test_runner_live_lock_makes_run_busy_without_notify(
    tmp_path: Path, _stub_notify: list[dict[str, Any]]
) -> None:
    """살아 있는 잠금이 있으면 CollectBusy 로 끝나고, 알림도 잠금도 건드리지 않는다."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    lock = home / runner.LOCK_NAME
    payload = {"pid": os.getpid(), "started_at": NOW.isoformat()}
    lock.write_text(json.dumps(payload), encoding="utf-8")

    sites = [_site(tmp_path, "alpha")]
    with pytest.raises(runner.CollectBusy):
        _run(tmp_path, sites, script={"alpha": [_page("p0")]})

    assert lock.exists()
    assert _stub_notify == []


def test_runner_stale_lock_is_removed_and_lock_released_after_run(tmp_path: Path) -> None:
    """죽은 pid 의 잠금은 지우고 실행하며, 끝나면 자기 잠금을 지운다."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    lock = home / runner.LOCK_NAME
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    lock.write_text(json.dumps({"pid": child.pid, "started_at": NOW.isoformat()}), encoding="utf-8")

    sites = [_site(tmp_path, "alpha")]
    results = _run(tmp_path, sites, script={"alpha": [_page("p0")]})

    assert results[0].status is SiteStatus.OK
    assert not lock.exists()


def test_runner_cli_busy_exits_with_busy_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI 는 잠금 충돌을 「이미 수집 중」 한 줄로 알리고 0 이 아닌 전용 코드로 끝난다."""
    from collector import __main__ as cli

    def busy(*args: Any, **kwargs: Any) -> None:
        """이미 실행 중인 상황을 흉내 낸다."""
        raise runner.CollectBusy("busy")

    monkeypatch.setattr(runner, "run", busy)
    code = cli.main(["run", "--site", "alpha"])

    assert code == cli.EXIT_BUSY != 0
    assert "이미 수집 중" in capsys.readouterr().out
