"""CLI 단위 테스트 — run · status · sites 명령. runner 와 사이트 발견은 가짜로 바꾼다."""

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from collector import __main__ as cli
from collector import db, extract, registry, runner
from collector.extract import ExtractResult
from collector.registry import SiteConfigError
from collector.types import SiteResult, SiteSpec, SiteStatus

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 10, 30, tzinfo=KST)


def _site(tmp_path: Path, site_id: str, kind: str = "ego", pages: int = 2) -> SiteSpec:
    """pages 개의 쪽을 가진 테스트용 사이트 설정."""
    from collector.types import PageSpec

    return SiteSpec(
        id=site_id,
        name=site_id,
        category="channel",
        kind=kind,  # type: ignore[arg-type]
        schedule="daily 10:30",
        dir=tmp_path / "sites" / site_id,
        pages=tuple(PageSpec(id=f"p{i}", url=f"https://{site_id}.test/{i}") for i in range(pages)),
    )


def _result(site_id: str, status: SiteStatus, message: str = "") -> SiteResult:
    """실행 결과 한 줄."""
    return SiteResult(
        site=site_id,
        status=status,
        started_at=NOW,
        finished_at=NOW,
        pages_ok=1 if status is SiteStatus.OK else 0,
        pages_total=1,
        message=message,
    )


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """CREATOR_DASHBOARD_HOME 을 tmp_path 아래로 돌린다."""
    root = tmp_path / "home"
    monkeypatch.setenv("CREATOR_DASHBOARD_HOME", str(root))
    return root


def test_cli_sites_lists_discovered_sites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """sites 는 id · 종류 · 쪽 수를 한 줄씩 보여 준다."""
    sites = [_site(tmp_path, "alpha", "ego", 2), _site(tmp_path, "beta", "api", 0)]
    monkeypatch.setattr(registry, "discover", lambda: sites)

    assert cli.main(["sites"]) == 0
    assert capsys.readouterr().out.splitlines() == ["alpha\tego\t2", "beta\tapi\t0"]


def test_cli_run_exit_zero_when_all_ok(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """모든 사이트가 OK 면 종료 코드 0, 줄마다 사이트 · 상태 · 성공/전체 · 메시지."""
    seen: dict[str, object] = {}

    def fake_run(day: date, site_ids: Sequence[str] | None, **kwargs: object) -> list[SiteResult]:
        seen.update(day=day, site_ids=site_ids, **kwargs)
        return [_result("alpha", SiteStatus.OK)]

    monkeypatch.setattr(runner, "run", fake_run)

    assert cli.main(["run", "--date", "2026-12-10"]) == 0
    assert seen["day"] == date(2026, 12, 10)
    assert seen["site_ids"] is None
    assert seen["trigger"] == "manual"
    assert capsys.readouterr().out.splitlines() == ["alpha\tok\t1/1\t"]


def test_cli_run_exit_one_when_any_site_fails(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """하나라도 OK 가 아니면 종료 코드 1, 메시지를 출력한다."""
    monkeypatch.setattr(
        runner,
        "run",
        lambda day, site_ids, **kwargs: [
            _result("alpha", SiteStatus.OK),
            _result("beta", SiteStatus.LOGIN_REQUIRED, "로그인 화면으로 넘어감"),
        ],
    )

    assert cli.main(["run"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == "beta\tlogin_required\t0/1\t로그인 화면으로 넘어감"


def test_cli_run_passes_site_ids_and_trigger(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--site 는 여러 번 쓸 수 있고 순서를 지키며, --trigger 를 넘긴다."""
    seen: dict[str, object] = {}

    def fake_run(day: date, site_ids: Sequence[str] | None, **kwargs: object) -> list[SiteResult]:
        seen.update(site_ids=site_ids, **kwargs)
        return [_result("beta", SiteStatus.OK)]

    monkeypatch.setattr(runner, "run", fake_run)

    assert cli.main(["run", "--site", "beta", "--site", "alpha", "--trigger", "schedule"]) == 0
    assert seen["site_ids"] == ["beta", "alpha"]
    assert seen["trigger"] == "schedule"


def test_cli_run_unknown_site_exits_two(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """모르는 사이트 id 는 메시지를 내고 종료 코드 2. 수집은 시작하지 않는다."""
    monkeypatch.setattr(registry, "discover", lambda: [_site(tmp_path, "alpha")])

    assert cli.main(["run", "--site", "nope"]) == 2
    assert "nope" in capsys.readouterr().out
    assert not (home / "metrics.sqlite3").exists()


def test_cli_status_without_records_prints_placeholder(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """DB 가 없으면 기록 없음 을 출력하고 DB 를 만들지 않는다."""
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "기록 없음"
    assert not (home / "metrics.sqlite3").exists()


def test_cli_status_prints_latest_site_runs(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """status 는 사이트마다 가장 최근 결과를 한 줄씩 보여 준다."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        run_id = db.start_run(conn, NOW, "manual")
        db.record_site(conn, run_id, _result("alpha", SiteStatus.PARTIAL, "일부"))
        db.record_site(conn, run_id, _result("beta", SiteStatus.OK))
    finally:
        conn.close()

    assert cli.main(["status"]) == 0
    lines = [
        line for line in capsys.readouterr().out.splitlines() if not line.startswith("빠진 날")
    ]
    assert [line.split("\t")[:3] for line in lines] == [
        ["alpha", "partial", "0/1"],
        ["beta", "ok", "1/1"],
    ]


def _extract_result(
    site_id: str, status: SiteStatus, count: int = 0, message: str = ""
) -> ExtractResult:
    """재추출 결과 한 줄."""
    return ExtractResult(site_id, date(2026, 12, 10), status, count, message)


def test_cli_reextract_prints_one_line_per_result_and_exit_zero(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """재추출 결과마다 사이트 · 날짜 · 상태 · 개수 · 메시지 한 줄, 전부 OK 면 0."""
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])
    monkeypatch.setattr(
        extract,
        "reextract",
        lambda paths, sites, date_from=None, date_to=None: [
            _extract_result("alpha", SiteStatus.OK, 3),
        ],
    )

    assert cli.main(["reextract"]) == 0
    assert capsys.readouterr().out.splitlines() == ["alpha\t2026-12-10\tok\t3\t"]


def test_cli_reextract_exit_one_when_any_result_not_ok(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """LAYOUT_CHANGED · ERROR 가 하나라도 있으면 1, 메시지가 줄에 나온다."""
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])
    monkeypatch.setattr(
        extract,
        "reextract",
        lambda paths, sites, date_from=None, date_to=None: [
            _extract_result("alpha", SiteStatus.OK, 1),
            _extract_result("alpha", SiteStatus.LAYOUT_CHANGED, 0, "home: 라벨 없음"),
        ],
    )

    assert cli.main(["reextract"]) == 1
    assert capsys.readouterr().out.splitlines()[1] == (
        "alpha\t2026-12-10\tlayout_changed\t0\thome: 라벨 없음"
    )


def test_cli_reextract_passes_site_and_date_options(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--site 는 여러 번, --from · --to 는 날짜로 넘어간다."""
    seen: dict[str, object] = {}
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha"), _site(home, "beta")])

    def fake(
        paths: object, sites: list[SiteSpec], date_from: date, date_to: date
    ) -> list[ExtractResult]:
        seen.update(ids=[s.id for s in sites], date_from=date_from, date_to=date_to)
        return [_extract_result("alpha", SiteStatus.OK, 1)]

    monkeypatch.setattr(extract, "reextract", fake)

    cli.main(
        [
            "reextract",
            "--site",
            "beta",
            "--site",
            "alpha",
            "--from",
            "2026-12-01",
            "--to",
            "2026-12-10",
        ]
    )
    assert seen == {
        "ids": ["beta", "alpha"],
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 10),
    }


def test_cli_reextract_without_sources_prints_placeholder(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """추출할 원본이 없으면 「원본 없음」을 찍고 1 로 끝난다(성공으로 세지 않는다)."""
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])
    monkeypatch.setattr(extract, "reextract", lambda paths, sites, date_from=None, date_to=None: [])

    assert cli.main(["reextract"]) == 1
    assert capsys.readouterr().out.strip() == "원본 없음"


def test_cli_reextract_unknown_site_exits_two(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """모르는 사이트 id 는 사용 오류(2)."""
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])

    def unknown(sites: list[SiteSpec], ids: Sequence[str] | None) -> list[SiteSpec]:
        raise SiteConfigError("모르는 사이트 id: nope")

    monkeypatch.setattr(registry, "select", unknown)
    assert cli.main(["reextract", "--site", "nope"]) == 2
    assert "오류" in capsys.readouterr().out


def _layout_changed_db(home: Path) -> None:
    """12-08 에 layout_changed 로 기록된 alpha 한 줄(과거 채우기 실패 흔적)."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        run_id = db.start_run(conn, datetime(2026, 12, 8, 10, 30, tzinfo=KST), "backfill")
        db.record_site(
            conn,
            run_id,
            SiteResult(
                site="alpha",
                status=SiteStatus.LAYOUT_CHANGED,
                started_at=datetime(2026, 12, 8, 10, 30, tzinfo=KST),
                finished_at=datetime(2026, 12, 8, 10, 31, tzinfo=KST),
                pages_ok=1,
                pages_total=1,
                message="라벨 없음",
            ),
        )
        db.finish_run(conn, run_id, datetime(2026, 12, 8, 10, 31, tzinfo=KST), "failed")
    finally:
        conn.close()


def _latest_alpha(home: Path) -> tuple[str, str]:
    """alpha 의 가장 최근 site_runs 행 (status, message)."""
    conn = db.connect(home / "metrics.sqlite3")
    try:
        row = conn.execute(
            "SELECT status, message FROM site_runs WHERE site = 'alpha' "
            "ORDER BY started_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        return (str(row[0]), str(row[1]))
    finally:
        conn.close()


def _fake_manifest_status(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    """원본 매니페스트 상태만 가짜로 준다."""
    from types import SimpleNamespace

    from collector import rawstore

    monkeypatch.setattr(
        rawstore,
        "read_bundle",
        lambda paths, day, site: SimpleNamespace(manifest={"status": status}),
    )


def test_cli_reextract_success_heals_layout_changed_row(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """재추출이 성공하면 그 날 가장 최근 layout_changed 행을 매니페스트 상태와 지표 수로 고친다."""
    _layout_changed_db(home)
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])
    monkeypatch.setattr(
        extract,
        "reextract",
        lambda paths, sites, date_from=None, date_to=None: [
            ExtractResult("alpha", date(2026, 12, 8), SiteStatus.OK, 4, "")
        ],
    )
    _fake_manifest_status(monkeypatch, "ok")

    assert cli.main(["reextract"]) == 0
    assert _latest_alpha(home) == ("ok", "재추출 성공 · 지표 4")


def test_cli_reextract_failure_keeps_layout_changed_row(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """추출이 또 실패하면 수집 기록 행은 그대로 둔다."""
    _layout_changed_db(home)
    monkeypatch.setattr(registry, "discover", lambda: [_site(home, "alpha")])
    monkeypatch.setattr(
        extract,
        "reextract",
        lambda paths, sites, date_from=None, date_to=None: [
            ExtractResult("alpha", date(2026, 12, 8), SiteStatus.LAYOUT_CHANGED, 0, "라벨 없음")
        ],
    )
    _fake_manifest_status(monkeypatch, "ok")

    assert cli.main(["reextract"]) == 1
    assert _latest_alpha(home) == ("layout_changed", "라벨 없음")
