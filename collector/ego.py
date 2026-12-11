"""ego lite 브라우저로 사이트 쪽들을 모으는 실행 래퍼 (SPEC F2 · PLAN §4).

브라우저 스크립트(browser/collect.mjs)는 표준 입력으로 `ego-browser nodejs` 에 넘기고,
작업 내용과 결과는 임시 파일로 주고받는다. 스크립트는 제한 시간이 지나면 스스로 멈춘다.
결과 본문과 명령 출력은 예외 메시지에 넣지 않는다(SPEC N2).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, Literal

from collector.config import BROWSER_DIR, load_env
from collector.types import BackfillPlan, LoginSpec, PageResult, PageSpec, SiteSpec

GRACE_S: Final[int] = 60  # 스크립트가 스스로 멈추고 작업 공간을 닫을 시간
BACKFILL_LIMIT_S: Final[int] = 600  # 과거 채우기는 기간 이동 때문에 제한 시간을 길게 잡는다
BACKFILL_SCRIPT: Final[str] = "backfill.mjs"
PLACEHOLDER: Final[str] = "__JOB__"
TIME_LIMIT_ERROR: Final[str] = "제한 시간"
GOOGLE_EMAIL_KEY: Final[str] = "GOOGLE_EMAIL"
GOOGLE_PASSWORD_KEY: Final[str] = "GOOGLE_PASSWORD"
STATUSES: Final[frozenset[str]] = frozenset({"ok", "login", "error", "timeout"})
_DOWN_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"not running|cannot connect|ECONNREFUSED", re.IGNORECASE
)

Spawn = Callable[..., subprocess.CompletedProcess[str]]
Runner = Callable[[Path, Mapping[str, Any], int], dict[str, Any]]


class EgoError(Exception):
    """ego lite 실행 실패 일반."""


class BrowserDown(EgoError):
    """ego lite 가 꺼져 있거나 ego-browser 를 실행할 수 없다."""


class EgoTimeout(EgoError):
    """브라우저 스크립트가 제한 시간 안에 끝나지 않았다."""


def run_script(
    script: Path,
    job: Mapping[str, Any],
    limit_s: int,
    *,
    spawn: Spawn = subprocess.run,
) -> dict[str, Any]:
    """브라우저 스크립트 하나를 돌리고 결과 파일을 읽는다.

    Args:
        script: 브라우저 스크립트 절대 경로.
        job: 스크립트에 넘길 값(out · limit_ms · space 는 여기서 채운다).
        limit_s: 스크립트가 스스로 멈추는 시간(초).
        spawn: 프로세스 실행 함수(테스트에서는 가짜).

    Returns:
        스크립트가 적은 결과 객체.

    Raises:
        BrowserDown: ego-browser 를 실행하지 못했거나 연결되지 않을 때.
        EgoTimeout: 제한 시간을 넘겼을 때.
        EgoError: 결과 파일이 없거나 객체가 아닐 때.
    """
    source = script.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="cd-ego-") as tmp:
        job_path = Path(tmp) / "job.json"
        out_path = Path(tmp) / "out.json"
        full = {
            **job,
            "out": str(out_path),
            "limit_ms": limit_s * 1000,
            "space": f"creator-dashboard {job.get('site', '')} {time.time_ns()}",
        }
        job_path.write_text(json.dumps(full, ensure_ascii=False), encoding="utf-8")
        program = source.replace(PLACEHOLDER, json.dumps(str(job_path)), 1)
        try:
            done = spawn(
                ["ego-browser", "nodejs"],
                input=program,
                capture_output=True,
                text=True,
                timeout=limit_s + GRACE_S,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise EgoTimeout("ego-browser 스크립트 제한 시간 초과") from exc
        except OSError as exc:
            raise BrowserDown("ego-browser 실행 실패") from exc
        try:
            result = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            combined = f"{done.stdout or ''}{done.stderr or ''}"
            if _DOWN_PATTERN.search(combined):
                raise BrowserDown("ego lite 가 꺼져 있거나 연결할 수 없다") from exc
            raise EgoError(f"결과 없음 (종료 코드 {done.returncode})") from exc
    if not isinstance(result, dict):
        raise EgoError("결과가 객체가 아니다")
    return result


def _page_job(page: PageSpec) -> dict[str, Any]:
    """PageSpec 하나를 스크립트 작업 항목으로 바꾼다."""
    download = None
    if page.download is not None:
        download = {"click": page.download.click, "timeout_ms": page.download.timeout_ms}
    return {
        "id": page.id,
        "url": page.url,
        "wait_for": page.wait_for,
        "wait_ms": page.wait_ms,
        "capture": list(page.capture),
        "download": download,
    }


def _to_result(raw: Mapping[str, Any]) -> PageResult:
    """스크립트 결과의 쪽 항목 하나를 PageResult 로 바꾼다. 모르는 키는 버린다."""
    status = str(raw.get("status", "error"))
    if status not in STATUSES:
        status = "error"
    files = raw.get("files") or {}
    return PageResult(
        id=str(raw.get("id", "")),
        status=status,  # type: ignore[arg-type]
        final_url=str(raw.get("final_url", "")),
        files={str(k): str(v) for k, v in dict(files).items()},
        error=str(raw.get("error", "")),
        ms=int(raw.get("ms", 0) or 0),
    )


def _login_job(login: LoginSpec, env: Mapping[str, str]) -> dict[str, Any]:
    """로그인 설정을 작업 항목으로 바꾼다.

    구글 버튼 방식에서만 계정 선택자(GOOGLE_EMAIL)와 비밀번호(GOOGLE_PASSWORD)를 넣는다.
    비밀번호는 작업 파일(임시 폴더, 실행 뒤 삭제)에만 들어가고 결과 · 메시지에는 나가지 않는다.
    """
    job: dict[str, Any] = {
        "method": login.method,
        "button": login.button,
        "account": login.account,
        "start_url": login.start_url,
    }
    if login.method == "google_button":
        email = env.get(GOOGLE_EMAIL_KEY, "").strip()
        if job["account"] is None and email:
            job["account"] = f"text={email}"
        password = env.get(GOOGLE_PASSWORD_KEY, "")
        if password:
            job["password"] = password
    return job


def _with_login_attempt(
    collected: list[PageResult], attempt: Any
) -> list[PageResult]:
    """로그인 화면에 머문 첫 쪽에 시도 상태와 단계만 적는다(값 · 비밀번호는 넣지 않는다)."""
    if not isinstance(attempt, dict):
        return collected
    text = f"자동 로그인 {attempt.get('status', '')}: {attempt.get('step', '')}"
    out: list[PageResult] = []
    attached = False
    for page in collected:
        if not attached and page.status == "login":
            page = replace(page, error=text)
            attached = True
        out.append(page)
    return out


def backfill_script_path(site: SiteSpec) -> Path | None:
    """사이트 폴더의 과거 채우기 스크립트 경로. 없으면 None."""
    path = site.dir / BACKFILL_SCRIPT
    return path.resolve() if path.is_file() else None


def collect_site(
    site: SiteSpec,
    out_dir: Path,
    *,
    runner: Runner = run_script,
    env: Mapping[str, str] | None = None,
    backfill: BackfillPlan | None = None,
) -> list[PageResult]:
    """사이트의 쪽들을 ego lite 로 모아 결과 목록을 돌려준다.

    과거 채우기면 평소 쪽 · 사이트 고유 스크립트 뒤에 `backfill.mjs` 가 돌고, 제한 시간이 더 길다.

    Args:
        site: 사이트 설정(쪽 목록 · 로그인 표식 · 사이트 고유 스크립트).
        out_dir: 저장 폴더(절대 경로로 바꿔 스크립트에 넘긴다).
        runner: 브라우저 스크립트 실행 함수(테스트에서는 가짜).
        env: 환경 값 사전(None 이면 `.env` 를 읽는다. 테스트에서는 직접 넣는다).
        backfill: 과거 채우기 계획. None 이면 평소 수집이다.

    Returns:
        쪽마다 하나의 PageResult. 로그인 화면에서 멈췄으면 그 뒤 쪽은 없다.

    Raises:
        EgoTimeout: 제한 시간이 지났고 모은 쪽이 하나도 없을 때.
        EgoError: 스크립트가 오류를 남기고 모은 쪽도 없을 때.
    """
    custom = (site.dir / site.custom_script).resolve() if site.custom_script else None
    script = backfill_script_path(site) if backfill is not None else None
    job: dict[str, Any] = {
        "site": site.id,
        "out_dir": str(out_dir.resolve()),
        "lib": str((BROWSER_DIR / "lib.mjs").resolve()),
        "pages": [_page_job(page) for page in site.pages],
        "login_signs": list(site.login.signs),
        "login": _login_job(site.login, load_env() if env is None else env),
        "login_module": str((BROWSER_DIR / "login.mjs").resolve()),
        "gap_ms": site.gap_ms,
        "custom": str(custom) if custom is not None else None,
        "options": dict(site.options),
        "backfill": (
            {"days": backfill.days, "obs_date": backfill.obs_date.isoformat()}
            if backfill is not None
            else None
        ),
        "backfill_script": str(script) if script is not None else None,
    }
    limit_s = BACKFILL_LIMIT_S if backfill is not None else site.limit_s
    result = runner(BROWSER_DIR / "collect.mjs", job, limit_s)
    raw_pages = result.get("pages") or []
    error = str(result.get("error") or "")
    if error and not raw_pages:
        if error == TIME_LIMIT_ERROR:
            raise EgoTimeout("제한 시간 초과 — 모은 쪽이 없다")
        raise EgoError(error)
    collected = _with_login_attempt(
        [_to_result(raw) for raw in raw_pages], result.get("login_attempt")
    )
    return collected + _missing_results(site, collected, error)


def _missing_results(
    site: SiteSpec, collected: list[PageResult], error: str
) -> list[PageResult]:
    """수집되지 않은 표준 쪽마다 실패 결과를 만든다(추가 쪽은 세지 않는다).

    오류가 없고 빠진 쪽도 없으면 빈 목록이다. 제한 시간이면 timeout, 그 밖이면 error.
    """
    got = {page.id for page in collected}
    missing = [spec.id for spec in site.pages if spec.id not in got]
    if not error and not missing:
        return []
    status: Literal["timeout", "error"] = "timeout" if error == TIME_LIMIT_ERROR else "error"
    text = error or "수집 안 됨"
    return [PageResult(id=page_id, status=status, error=text) for page_id in missing]
