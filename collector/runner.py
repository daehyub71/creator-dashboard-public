"""하루치 수집 실행 — 사이트마다 ego 또는 api 를 돌리고 상태 · 매니페스트 · DB 를 남긴다.

사이트 상태 판정 규칙:
- ego: 로그인 화면이 하나라도 있으면 LOGIN_REQUIRED, 모두 성공이면 OK, 일부만 성공이면 PARTIAL.
- ego 가 BrowserDown 이면 그 뒤 ego 사이트는 수집하지 않고 BROWSER_DOWN 으로 남긴다.
- api: 플러그인이 성공하면 화면 보조 쪽(ego)을 함께 모으고, 보조가 모두 성공해야 OK.
- 예상 밖 예외는 클래스 이름만 메시지로 남긴다(예외 메시지에 비밀이 섞일 수 있다).
- 수집이 OK · PARTIAL 이면 같은 날 지표를 추출한다. 추출이 LAYOUT_CHANGED · ERROR 면 사이트 상태를
  그 값으로 바꾸고, OK 면 메시지에 「지표 N」을 붙인다. 추출 오류는 실행을 멈추지 않는다.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from collector import db, ego, rawstore, registry, sitekit
from collector.apihttp import ApiClient, ApiError, AuthError, QuotaError
from collector.auth import GoogleAuth
from collector.config import ENV_PATH, Paths, load_env
from collector.ego import BrowserDown, EgoError, EgoTimeout
from collector.extract import ExtractResult, extract_day
from collector.notify import notify_run
from collector.sitekit import ApiContext
from collector.types import BackfillPlan, PageResult, SiteResult, SiteSpec, SiteStatus

MESSAGE_LIMIT = 200
OK_CALL_LIMIT = 400
LOCK_NAME = "run.lock"


TokenProviders = Mapping[str, Callable[[], str]]
CollectEgo = Callable[..., list[PageResult]]
LoadPlugin = Callable[[SiteSpec], Callable[[ApiContext], None]]
MakeClient = Callable[[Path, Callable[[], str]], ApiClient]
ExtractFn = Callable[..., ExtractResult | None]


@dataclass
class _Outcome:
    """사이트 하나의 수집 결과 (내부용). 매니페스트와 DB 기록의 원천이다."""

    status: SiteStatus
    message: str = ""
    pages: list[PageResult] = field(default_factory=list)
    api_calls: list[dict[str, Any]] = field(default_factory=list)
    browser_down: bool = False


def _local_now() -> datetime:
    """현재 지역 시각(aware)."""
    return datetime.now().astimezone()


def _lazy_google(secrets: Path) -> Callable[[], str]:
    """처음 부를 때만 GoogleAuth 를 만드는 토큰 공급자.

    테스트와 ego 전용 실행은 비밀 파일을 읽지 않는다.
    """
    holder: list[GoogleAuth] = []

    def token() -> str:
        """액세스 토큰을 돌려준다."""
        if not holder:
            holder.append(GoogleAuth(secrets))
        return holder[0].access_token()

    return token


def _default_tokens(paths: Paths) -> TokenProviders:
    """기본 토큰 공급자 사전: google 만 있다."""
    return {"google": _lazy_google(paths.secrets)}


def _clip(text: str) -> str:
    """메시지를 제한 길이로 자른다."""
    return text[:MESSAGE_LIMIT]


class CollectBusy(RuntimeError):
    """이미 다른 수집이 살아 있을 때 새 실행이 던지는 신호. 알림 · 기록 없이 바로 끝난다."""


def lock_path(paths: Paths) -> Path:
    """실행 잠금 파일 경로(데이터 뿌리 아래 `run.lock`)."""
    return paths.home / LOCK_NAME


def _pid_alive(pid: int) -> bool:
    """pid 프로세스가 살아 있는지. 권한 때문에 신호를 못 보내면 살아 있는 것으로 본다."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_live_lock(paths: Paths) -> dict[str, Any] | None:
    """살아 있는 잠금의 내용(pid · started_at)을 돌려준다. 없거나 죽은 pid 면 None.

    읽기만 하고 지우지 않는다(지우는 것은 새 실행이 맡는다).
    """
    try:
        data = json.loads(lock_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    if not isinstance(pid, int) or not _pid_alive(pid):
        return None
    return data


def _acquire_lock(paths: Paths, started_at: datetime) -> None:
    """잠금을 만든다(O_EXCL). 살아 있는 잠금이 있으면 CollectBusy, 죽은 잠금은 지우고 다시 만든다.

    Raises:
        CollectBusy: 다른 수집이 살아 있을 때.
    """
    paths.home.mkdir(parents=True, exist_ok=True)
    path = lock_path(paths)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if read_live_lock(paths) is not None:
                raise CollectBusy("이미 수집 중") from None
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "started_at": started_at.isoformat()}, handle)
        return
    raise CollectBusy("이미 수집 중")


def _release_lock(paths: Paths) -> None:
    """내가 만든 잠금을 지운다. 이미 없으면 그냥 넘어간다."""
    try:
        lock_path(paths).unlink()
    except FileNotFoundError:
        pass


def _count_ok(pages: Sequence[PageResult]) -> int:
    """성공(ok) 쪽의 수."""
    return sum(1 for page in pages if page.status == "ok")


def _ego_verdict(pages: Sequence[PageResult]) -> tuple[SiteStatus, str]:
    """ego 쪽 결과 목록으로 사이트 상태와 메시지를 정한다."""
    if not pages:
        return SiteStatus.ERROR, "쪽 결과 없음"
    if any(page.status == "login" for page in pages):
        return SiteStatus.LOGIN_REQUIRED, "로그인 화면으로 넘어감"
    if _count_ok(pages) == len(pages):
        return SiteStatus.OK, ""
    first_bad = next(page for page in pages if page.status != "ok")
    message = _clip(first_bad.error or first_bad.status)
    if all(page.status == "timeout" for page in pages):
        return SiteStatus.TIMEOUT, message
    status = SiteStatus.PARTIAL if _count_ok(pages) else SiteStatus.ERROR
    return status, message


def _ego_collect(
    site: SiteSpec,
    out: Path,
    collect_ego: CollectEgo,
    backfill: BackfillPlan | None = None,
) -> _Outcome:
    """ego 사이트 하나를 수집하고 결과를 돌려준다. 과거 채우기면 계획을 함께 넘긴다."""
    try:
        if backfill is None:
            pages = collect_ego(site, out)
        else:
            pages = collect_ego(site, out, backfill=backfill)
    except BrowserDown as exc:
        return _Outcome(SiteStatus.BROWSER_DOWN, _clip(str(exc)), browser_down=True)
    except EgoTimeout as exc:
        return _Outcome(SiteStatus.TIMEOUT, _clip(str(exc)))
    except EgoError as exc:
        return _Outcome(SiteStatus.ERROR, _clip(str(exc)))
    except Exception as exc:
        return _Outcome(SiteStatus.ERROR, type(exc).__name__)
    status, message = _ego_verdict(pages)
    return _Outcome(status, message, pages=list(pages))


def _api_call(
    site: SiteSpec,
    out: Path,
    day: date,
    tokens: TokenProviders,
    make_client: MakeClient,
    load_plugin: LoadPlugin,
    backfill: BackfillPlan | None = None,
) -> tuple[SiteStatus, str, list[dict[str, Any]]]:
    """API 플러그인을 한 번 돌리고 (상태, 메시지, 호출 기록)을 돌려준다."""
    auth = site.options.get("auth")
    if not isinstance(auth, str) or auth not in tokens:
        return SiteStatus.AUTH_REQUIRED, "auth 설정 없음", []
    client = make_client(out, tokens[auth])
    try:
        plugin = load_plugin(site)
        context = ApiContext(
            site=site,
            obs_date=day,
            out_dir=out,
            client=client,
            backfill_days=backfill.days if backfill is not None else None,
        )
        plugin(context)
    except AuthError as exc:
        return SiteStatus.AUTH_REQUIRED, _clip(str(exc)), client.calls
    except QuotaError as exc:
        return SiteStatus.QUOTA, _clip(str(exc)), client.calls
    except ApiError as exc:
        return SiteStatus.ERROR, _clip(str(exc)), client.calls
    except Exception as exc:
        return SiteStatus.ERROR, type(exc).__name__, client.calls
    return SiteStatus.OK, "", client.calls


def _api_collect(
    site: SiteSpec,
    out: Path,
    day: date,
    tokens: TokenProviders,
    make_client: MakeClient,
    load_plugin: LoadPlugin,
    collect_ego: CollectEgo,
    browser_down: bool,
    backfill: BackfillPlan | None = None,
) -> _Outcome:
    """api 사이트를 수집한다. 설정된 화면 보조 쪽도 함께 모은다(SPEC D5)."""
    api_status, api_message, calls = _api_call(
        site, out, day, tokens, make_client, load_plugin, backfill
    )
    if not site.pages:
        return _Outcome(api_status, api_message, api_calls=calls)

    if browser_down:
        supplement = _Outcome(SiteStatus.BROWSER_DOWN, "화면 보조 건너뜀 (ego lite 꺼짐)")
    else:
        supplement = _ego_collect(site, out, collect_ego)

    if api_status is not SiteStatus.OK:
        return _Outcome(
            api_status,
            api_message,
            pages=supplement.pages,
            api_calls=calls,
            browser_down=supplement.browser_down,
        )
    if supplement.status is SiteStatus.OK:
        return _Outcome(
            SiteStatus.OK,
            "",
            pages=supplement.pages,
            api_calls=calls,
            browser_down=supplement.browser_down,
        )
    return _Outcome(
        SiteStatus.PARTIAL,
        supplement.message,
        pages=supplement.pages,
        api_calls=calls,
        browser_down=supplement.browser_down,
    )


def _collect_site(
    site: SiteSpec,
    out: Path,
    day: date,
    tokens: TokenProviders,
    make_client: MakeClient,
    load_plugin: LoadPlugin,
    collect_ego: CollectEgo,
    browser_down: bool,
    backfill: BackfillPlan | None = None,
) -> _Outcome:
    """사이트 종류에 따라 수집하고, 예상 밖 예외는 클래스 이름만 남긴다."""
    try:
        if site.kind == "api":
            return _api_collect(
                site, out, day, tokens, make_client, load_plugin, collect_ego, browser_down,
                backfill,
            )
        if browser_down:
            return _Outcome(SiteStatus.BROWSER_DOWN, "ego lite 꺼짐 (앞 사이트에서 확인)")
        return _ego_collect(site, out, collect_ego, backfill)
    except Exception as exc:
        return _Outcome(SiteStatus.ERROR, type(exc).__name__)


def _counts(outcome: _Outcome) -> tuple[int, int]:
    """(성공 쪽 수, 전체 쪽 수). api 호출은 status 400 미만을 성공으로 센다."""
    api_ok = sum(1 for call in outcome.api_calls if int(call["status"]) < OK_CALL_LIMIT)
    total = len(outcome.api_calls) + len(outcome.pages)
    return api_ok + _count_ok(outcome.pages), total


def _manifest(site: SiteSpec, day: date, result: SiteResult, outcome: _Outcome) -> dict[str, Any]:
    """rawstore 문서에 적힌 스키마대로 매니페스트 사전을 만든다."""
    return {
        "site": site.id,
        "obs_date": day.isoformat(),
        "kind": site.kind,
        "started_at": result.started_at.isoformat(),
        "finished_at": result.finished_at.isoformat(),
        "status": result.status.value,
        "pages": [asdict(page) for page in outcome.pages],
        "api": outcome.api_calls,
        "extractor_version": site.extractor_version,
    }


def _kept_backfill_pages(folder: Path, site: SiteSpec, outcome: _Outcome) -> list[dict[str, Any]]:
    """같은 날 기존 manifest 에서 과거 채우기 쪽 항목을 골라 돌려준다.

    평소 수집이 manifest 를 새로 쓰면 과거 채우기 쪽 항목이 사라져 추출이 과거 행을 지운다.
    그래서 사이트 설정의 평소 쪽이 아니고, 이번 실행이 다시 모은 쪽도 아니며,
    상태가 ok 이고 원본 파일이 실제로 남아 있는 항목만 그대로 옮긴다.

    Args:
        folder: 날짜 · 사이트 폴더.
        site: 사이트 설정(평소 쪽 id 목록).
        outcome: 이번 실행 결과(다시 모은 쪽 id 목록).

    Returns:
        옮길 쪽 항목 사전 목록. 옛 매니페스트가 없거나 못 읽으면 빈 목록.
    """
    target = folder / rawstore.MANIFEST_NAME
    try:
        old = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(old, dict) or not isinstance(old.get("pages"), list):
        return []
    normal_ids = {page.id for page in site.pages}
    fresh_ids = {page.id for page in outcome.pages}
    kept: list[dict[str, Any]] = []
    for page in old["pages"]:
        if not isinstance(page, dict):
            continue
        page_id = page.get("id")
        if not isinstance(page_id, str) or page_id in normal_ids or page_id in fresh_ids:
            continue
        if page.get("status") != "ok":
            continue
        files = page.get("files")
        if not isinstance(files, dict) or not files:
            continue
        if all(isinstance(name, str) and (folder / name).is_file() for name in files.values()):
            kept.append(page)
    return kept


def _apply_extraction(result: SiteResult, extracted: ExtractResult | None) -> SiteResult:
    """추출 결과를 사이트 결과에 반영한다. None 이면 그대로 둔다."""
    if extracted is None:
        return result
    if extracted.status is SiteStatus.OK:
        note = f"지표 {extracted.count}"
        joined = f"{result.message} · {note}" if result.message else note
        result.message = _clip(joined)
        return result
    result.status = extracted.status
    result.message = extracted.message
    return result


def _extract_guarded(
    extract: ExtractFn,
    paths: Paths,
    conn: sqlite3.Connection,
    site: SiteSpec,
    day: date,
    run_id: int,
    result: SiteResult,
) -> SiteResult:
    """수집이 OK · PARTIAL 이면 추출을 부르고 결과를 반영한다. 예외는 ERROR 로 바꾼다."""
    if result.status not in (SiteStatus.OK, SiteStatus.PARTIAL):
        return result
    try:
        extracted = extract(paths, conn, site, day, run_id=run_id)
    except Exception as exc:
        failure = f"추출 실패: {type(exc).__name__}"
        extracted = ExtractResult(site.id, day, SiteStatus.ERROR, 0, failure)
    return _apply_extraction(result, extracted)


def _run_status(results: Sequence[SiteResult]) -> str:
    """실행 전체 상태: 전부 OK 면 ok, 일부라도 OK·PARTIAL 이면 partial, 나머지는 failed."""
    if results and all(result.status is SiteStatus.OK for result in results):
        return "ok"
    if any(result.status in (SiteStatus.OK, SiteStatus.PARTIAL) for result in results):
        return "partial"
    return "failed"


def _run_one(
    site: SiteSpec,
    day: date,
    paths: Paths,
    tokens: TokenProviders,
    make_client: MakeClient,
    load_plugin: LoadPlugin,
    collect_ego: CollectEgo,
    browser_down: bool,
    clock: Callable[[], datetime],
    backfill: BackfillPlan | None = None,
) -> tuple[SiteResult, bool]:
    """사이트 하나를 수집해 매니페스트를 쓰고 (결과, 브라우저 꺼짐 표식)을 돌려준다.

    폴더 생성 실패는 ERROR 로 남기고, 매니페스트 쓰기 실패는 상태를 두고 메시지에 표시만 붙인다.
    """
    started = clock()
    folder: Path | None = None
    try:
        folder = rawstore.site_dir(paths, day, site.id)
    except OSError as exc:
        outcome = _Outcome(SiteStatus.ERROR, type(exc).__name__)
    else:
        outcome = _collect_site(
            site, folder, day, tokens, make_client, load_plugin, collect_ego, browser_down,
            backfill,
        )
    pages_ok, pages_total = _counts(outcome)
    result = SiteResult(
        site=site.id,
        status=outcome.status,
        started_at=started,
        finished_at=clock(),
        pages_ok=pages_ok,
        pages_total=pages_total,
        message=outcome.message,
    )
    if folder is not None:
        try:
            manifest = _manifest(site, day, result, outcome)
            manifest["pages"] = list(manifest["pages"]) + _kept_backfill_pages(
                folder, site, outcome
            )
            rawstore.write_manifest(folder, manifest)
        except OSError:
            note = " (manifest 실패)"
            base = result.message[: MESSAGE_LIMIT - len(note)]
            result.message = f"{base}{note}" if base else note.lstrip()
    return result, browser_down or outcome.browser_down


def run(
    day: date,
    site_ids: Sequence[str] | None = None,
    *,
    paths: Paths,
    sites: Sequence[SiteSpec] | None = None,
    collect_ego: CollectEgo = ego.collect_site,
    load_plugin: LoadPlugin = sitekit.load_api_plugin,
    make_client: MakeClient = ApiClient,
    tokens: TokenProviders | None = None,
    clock: Callable[[], datetime] = _local_now,
    trigger: str = "manual",
    extract: ExtractFn = extract_day,
    notify: bool = True,
    backfill: BackfillPlan | None = None,
) -> list[SiteResult]:
    """하루치 수집을 돌리고 사이트별 결과를 돌려준다.

    Args:
        day: 관측일.
        site_ids: 고를 사이트 id 목록. None 이면 전부.
        paths: 경로 묶음.
        sites: 사이트 목록. None 이면 `sites/` 를 읽는다.
        collect_ego: ego 수집 함수(테스트에서는 가짜).
        load_plugin: API 플러그인 적재 함수.
        make_client: API 클라이언트 생성 함수 (out_dir, 토큰 공급자).
        tokens: 토큰 공급자 사전. None 이면 google 만 있는 기본 사전.
        clock: 현재 시각 함수.
        trigger: 실행 계기 (`manual` 또는 `schedule`).
        extract: 추출 함수(테스트에서는 가짜). 수집 OK · PARTIAL 사이트마다 부른다.
        notify: 실행이 끝나면 문제 알림(맥 · 메일)을 보낼지. False 면 건너뛴다.
        backfill: 과거 채우기 계획. None 이면 평소 수집이다. 사이트마다
            `supports_backfill` 로 지원 여부를 먼저 본다.

    Returns:
        사이트 순서대로 된 결과 목록.

    Raises:
        SiteConfigError: 사이트 설정이 잘못되었거나 모르는 id 가 있을 때.
        CollectBusy: 다른 수집이 이미 살아 있을 때(알림 · 기록 없이 끝남).
    """
    available = registry.discover() if sites is None else list(sites)
    selected = registry.select(available, site_ids)
    providers = _default_tokens(paths) if tokens is None else tokens

    _acquire_lock(paths, clock())
    try:
        conn = db.connect(paths.db)
        run_id = -1
        run_status = "failed"
        try:
            run_id = db.start_run(conn, clock(), trigger)
            results: list[SiteResult] = []
            browser_down = False
            for site in selected:
                result, browser_down = _run_one(
                    site, day, paths, providers, make_client, load_plugin, collect_ego,
                    browser_down, clock, backfill,
                )
                result = _extract_guarded(extract, paths, conn, site, day, run_id, result)
                db.record_site(conn, run_id, result)
                results.append(result)
            run_status = _run_status(results)
        finally:
            if run_id >= 0:
                db.finish_run(conn, run_id, clock(), run_status)
            conn.close()

        rawstore.prune_screenshots(paths, day)
        if notify:
            _notify_quietly(results, day)
    finally:
        _release_lock(paths)
    return results


def supports_backfill(site: SiteSpec) -> bool:
    """과거 채우기를 지원하는 사이트인지.

    API 는 플러그인이 기간을 받으니 항상 지원한다. ego 는 backfill.mjs 가 있어야 한다.

    Args:
        site: 사이트 설정.

    Returns:
        지원하면 True.
    """
    if site.kind == "api":
        return True
    return ego.backfill_script_path(site) is not None


def _notify_quietly(results: Sequence[SiteResult], day: date) -> None:
    """문제 알림을 보내되 어떤 실패도 실행 결과에 영향을 주지 않는다.

    알림은 부가 기능이라 예외를 삼킨다. 실패 이유는 비밀값이 섞일 수 있어 남기지 않는다.
    """
    try:
        notify_run(results, env=load_env(ENV_PATH), day=day)
    except Exception:  # noqa: BLE001 — 알림 실패가 수집 결과를 바꾸면 안 된다
        return
