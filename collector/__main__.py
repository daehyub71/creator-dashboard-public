"""명령줄 진입점 — `python -m collector <run|reextract|status|sites>` (PLAN §3).

- run: 하루치 수집. 사이트마다 한 줄 출력, 전부 OK 면 0, 아니면 1.
- status: 사이트마다 가장 최근 실행 결과 한 줄(마지막 OK 날짜 포함), 끝에 빠진 날.
  최근 14일 중 실행 기록이 없는 날을 보여 준다.
- sites: 발견된 사이트 목록.
- reextract: 저장된 원본에서 지표를 다시 뽑는다. 전부 OK 면 0, 아니면 1.
- backfill: 사이트 하나를 오늘 한 번 모으되 기간을 길게(기본 90일) 모은다. 지원하지 않는 사이트는
  「과거 채우기 없음」 한 줄로 끝나고 0 이다. 알림은 보내지 않는다.
"""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Sequence, Set
from datetime import date, timedelta

from collector import db, extract, rawstore, registry, runner
from collector.config import Paths
from collector.registry import SiteConfigError
from collector.types import BackfillPlan, SiteResult, SiteStatus

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_BUSY = 3
BUSY_MESSAGE = "이미 수집 중"
NO_RECORDS = "기록 없음"
NO_SOURCES = "원본 없음"
NO_BACKFILL = "과거 채우기 없음"
DEFAULT_BACKFILL_DAYS = 90
NO_LAST_OK = "-"
STATUS_WINDOW_DAYS = 14
HEALABLE_MANIFEST_STATUSES = ("ok", "partial")


def _positive_int(text: str) -> int:
    """1 이상의 정수만 받는다."""
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("정수여야 합니다") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("1 이상이어야 합니다")
    return value


def _build_parser() -> argparse.ArgumentParser:
    """하위 명령이 있는 인자 파서를 만든다."""
    parser = argparse.ArgumentParser(prog="collector", description="유튜브 · 판매 통계 수집")
    commands = parser.add_subparsers(dest="command", required=True)

    run_cmd = commands.add_parser("run", help="하루치 수집 실행")
    run_cmd.add_argument(
        "--site", action="append", dest="sites", metavar="ID", help="사이트 id (여러 번 가능)"
    )
    run_cmd.add_argument(
        "--date", dest="day", type=date.fromisoformat, help="관측일 YYYY-MM-DD (기본: 오늘)"
    )
    run_cmd.add_argument("--trigger", choices=("manual", "schedule"), default="manual")
    run_cmd.add_argument(
        "--no-notify", action="store_true", help="문제 알림(맥 · 메일)을 보내지 않는다"
    )

    re_cmd = commands.add_parser("reextract", help="저장된 원본에서 지표를 다시 뽑기")
    re_cmd.add_argument(
        "--site", action="append", dest="sites", metavar="ID", help="사이트 id (여러 번 가능)"
    )
    re_cmd.add_argument(
        "--from", dest="date_from", type=date.fromisoformat, metavar="YYYY-MM-DD", help="시작일"
    )
    re_cmd.add_argument(
        "--to", dest="date_to", type=date.fromisoformat, metavar="YYYY-MM-DD", help="끝일"
    )

    backfill_cmd = commands.add_parser("backfill", help="사이트 하나의 과거 기간을 길게 채우기")
    backfill_cmd.add_argument("--site", required=True, metavar="ID", help="사이트 id")
    backfill_cmd.add_argument(
        "--days",
        type=_positive_int,
        default=DEFAULT_BACKFILL_DAYS,
        help=f"거슬러 모을 일수 (기본 {DEFAULT_BACKFILL_DAYS})",
    )

    commands.add_parser("status", help="사이트별 가장 최근 실행 결과")
    commands.add_parser("sites", help="발견된 사이트 목록")
    return parser


def _format_result(result: SiteResult, detail: str) -> str:
    """한 줄 출력 형식: 사이트 · 상태 · 성공/전체 · 세부 내용."""
    return f"{result.site}\t{result.status.value}\t{result.pages_ok}/{result.pages_total}\t{detail}"


def _today() -> date:
    """오늘 날짜. 테스트에서 바꿔 날짜 창을 고정한다."""
    return date.today()


def missing_days(
    runs: Set[date],
    today: date,
    window: int = STATUS_WINDOW_DAYS,
    since: date | None = None,
) -> list[date]:
    """실행 기록이 없는 날 목록(오름차순).

    오늘은 제외한다. 예약 실행이 아직 돌기 전일 수 있어서다. 창은 어제부터 `window` 일 전까지다.
    `since` 를 주면 그 날짜 이전은 세지 않는다(첫 실행 이전 날은 빠진 날이 아니다).

    Args:
        runs: 실행 기록이 있는 날짜 집합.
        today: 기준 날짜(오늘).
        window: 거슬러 볼 일 수.
        since: 이 날짜(포함)부터만 센다. None 이면 창 전체.

    Returns:
        실행이 없었던 날짜 목록.
    """
    days = [today - timedelta(days=offset) for offset in range(1, window + 1)]
    return sorted(day for day in days if day not in runs and (since is None or day >= since))


def _run_days(conn: sqlite3.Connection) -> set[date]:
    """runs 표에 있는 실행 날짜(시작 시각의 날짜) 집합."""
    rows = conn.execute("SELECT DISTINCT substr(started_at, 1, 10) FROM runs").fetchall()
    return {date.fromisoformat(row[0]) for row in rows if row[0]}


def _last_ok_dates(conn: sqlite3.Connection) -> dict[str, str]:
    """사이트마다 OK 였던 가장 최근 날짜(YYYY-MM-DD)."""
    rows = conn.execute(
        "SELECT site, MAX(substr(started_at, 1, 10)) FROM site_runs "
        "WHERE status = 'ok' GROUP BY site"
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def _missing_line(missing: Sequence[date]) -> str:
    """빠진 날 줄: 「빠진 날: 12-08, 12-09」 · 없으면 「빠진 날: 없음」."""
    if not missing:
        return "빠진 날: 없음"
    return "빠진 날: " + ", ".join(day.strftime("%m-%d") for day in missing)


def _cmd_run(args: argparse.Namespace) -> int:
    """run 명령: 수집을 돌리고 결과를 출력한다."""
    day = args.day if args.day is not None else date.today()
    results = runner.run(
        day,
        args.sites,
        paths=Paths.default(),
        trigger=args.trigger,
        notify=not args.no_notify,
    )
    for result in results:
        print(_format_result(result, result.message))
    all_ok = bool(results) and all(result.status is SiteStatus.OK for result in results)
    return EXIT_OK if all_ok else EXIT_FAILED


def _heal_layout_rows(paths: Paths, results: Sequence[extract.ExtractResult]) -> None:
    """재추출이 성공한 날의 layout_changed 수집 기록을 고친다.

    관측일은 실행 시작 날짜로 본다(수집 기록에 관측일 열이 없다). 매니페스트 상태가 ok · partial
    이고 그 (사이트, 날짜)의 가장 최근 행이 layout_changed 일 때만 바꾼다.
    """
    conn = db.connect(paths.db)
    try:
        for result in results:
            if result.status is not SiteStatus.OK:
                continue
            try:
                bundle = rawstore.read_bundle(paths, result.day, result.site)
            except (FileNotFoundError, ValueError):
                continue
            manifest_status = bundle.manifest.get("status")
            if manifest_status not in HEALABLE_MANIFEST_STATUSES:
                continue
            db.heal_layout_changed(
                conn,
                result.site,
                result.day,
                str(manifest_status),
                f"재추출 성공 · 지표 {result.count}",
            )
    finally:
        conn.close()


def _cmd_reextract(args: argparse.Namespace) -> int:
    """reextract 명령: 저장된 원본에서 지표를 다시 뽑고 날짜 · 사이트마다 한 줄씩 출력한다."""
    sites = registry.select(registry.discover(), args.sites)
    paths = Paths.default()
    results = extract.reextract(paths, sites, date_from=args.date_from, date_to=args.date_to)
    if not results:
        print(NO_SOURCES)
        return EXIT_FAILED
    _heal_layout_rows(paths, results)
    for result in results:
        print(
            f"{result.site}\t{result.day.isoformat()}\t{result.status.value}"
            f"\t{result.count}\t{result.message}"
        )
    all_ok = all(result.status is SiteStatus.OK for result in results)
    return EXIT_OK if all_ok else EXIT_FAILED


def _cmd_backfill(args: argparse.Namespace) -> int:
    """backfill 명령: 지원하는 사이트 하나를 과거 기간까지 모은다. 지원 안 하면 한 줄 안내."""
    site = registry.select(registry.discover(), [args.site])[0]
    if not runner.supports_backfill(site):
        print(NO_BACKFILL)
        return EXIT_OK
    day = _today()
    results = runner.run(
        day,
        [site.id],
        paths=Paths.default(),
        trigger="backfill",
        notify=False,
        backfill=BackfillPlan(days=args.days, obs_date=day),
    )
    for result in results:
        print(_format_result(result, result.message))
    all_ok = bool(results) and all(result.status is SiteStatus.OK for result in results)
    return EXIT_OK if all_ok else EXIT_FAILED


def _cmd_status(_args: argparse.Namespace) -> int:
    """status 명령: 사이트별 최근 실행 결과를 출력한다. DB 가 없으면 만들지 않는다."""
    paths = Paths.default()
    if not paths.db.exists():
        print(NO_RECORDS)
        return EXIT_OK
    conn = db.connect(paths.db)
    try:
        latest = db.latest_site_runs(conn)
        last_ok = _last_ok_dates(conn)
        run_days = _run_days(conn)
    finally:
        conn.close()
    if not latest:
        print(NO_RECORDS)
        return EXIT_OK
    for result in latest:
        last = last_ok.get(result.site, NO_LAST_OK)
        detail = f"{result.finished_at.isoformat()}\t마지막 OK {last}"
        print(_format_result(result, detail))
    print(_missing_line(missing_days(run_days, _today(), since=min(run_days, default=None))))
    return EXIT_OK


def _cmd_sites(_args: argparse.Namespace) -> int:
    """sites 명령: 발견된 사이트 목록을 출력한다."""
    for site in registry.discover():
        print(f"{site.id}\t{site.kind}\t{len(site.pages)}")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """명령줄 인자를 읽어 해당 명령을 실행하고 종료 코드를 돌려준다.

    Args:
        argv: 인자 목록. None 이면 sys.argv 를 쓴다.

    Returns:
        종료 코드. 0 정상, 1 수집 실패가 있음, 2 사용 오류(잘못된 사이트 설정 · id),
        3 이미 수집 중(잠금).
    """
    args = _build_parser().parse_args(argv)
    handlers = {
        "run": _cmd_run,
        "reextract": _cmd_reextract,
        "backfill": _cmd_backfill,
        "status": _cmd_status,
        "sites": _cmd_sites,
    }
    try:
        return handlers[args.command](args)
    except SiteConfigError as exc:
        print(f"오류: {exc}")
        return EXIT_USAGE
    except runner.CollectBusy:
        print(BUSY_MESSAGE)
        return EXIT_BUSY


if __name__ == "__main__":
    raise SystemExit(main())
