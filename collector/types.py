"""모듈 사이 공유 계약 — 자료형과 상태 값 (PLAN §3).

이 파일은 레인 사이 약속이다. 바꾸려면 주 세션과 먼저 합의한다.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

Category = Literal["channel", "sales", "life"]
Kind = Literal["ego", "api"]
LoginMethod = Literal["none", "google_button", "naver_button", "form"]
CaptureKind = Literal["text", "snapshot", "screenshot", "chart"]


class SiteStatus(StrEnum):
    """사이트 하나의 실행 결과 (SPEC F7)."""

    OK = "ok"
    PARTIAL = "partial"  # 일부 쪽만 성공
    LOGIN_REQUIRED = "login_required"  # ego: 로그인 화면으로 넘어감
    AUTH_REQUIRED = "auth_required"  # api: 토큰 갱신 실패 · 첫 동의 필요
    LAYOUT_CHANGED = "layout_changed"  # 추출기가 필수 값을 못 찾음 (M2)
    TIMEOUT = "timeout"
    BROWSER_DOWN = "browser_down"  # ego lite 가 꺼져 있거나 ego-browser 실행 실패
    QUOTA = "quota"  # api: 쿼터 초과
    ERROR = "error"


@dataclass(frozen=True)
class DownloadSpec:
    """쪽에서 내려받을 파일 — `click` 은 ego 선택자(예: "text=다운로드")."""

    click: str
    timeout_ms: int = 30_000


@dataclass(frozen=True)
class PageSpec:
    """수집할 쪽 하나 (site.json 의 pages[])."""

    id: str
    url: str
    wait_for: str | None = None  # ego 선택자. 없으면 wait_ms 만 기다림
    wait_ms: int = 3_000
    capture: tuple[CaptureKind, ...] = ("text", "snapshot", "screenshot")
    download: DownloadSpec | None = None


@dataclass(frozen=True)
class LoginSpec:
    """로그인 화면 판정과 자동 로그인 방식 (SPEC F6 · D11)."""

    signs: tuple[str, ...] = ()  # 최종 URL 에 이 문자열이 있으면 로그인 화면
    method: LoginMethod = "none"
    env_keys: tuple[str, ...] = ()  # form 방식의 `.env` 키 이름(값은 넣지 않는다)
    button: str | None = None  # 로그인 버튼 선택자(예: "text=구글 로그인")
    account: str | None = None  # 구글 계정 선택 화면의 선택자 — 비우면 GOOGLE_EMAIL 로 채운다
    start_url: str | None = None  # 로그인 화면 주소(리다이렉트 도착지와 다를 때)


@dataclass(frozen=True)
class SiteSpec:
    """사이트 플러그인 하나 (`sites/<id>/site.json`, PLAN §3.1).

    `kind == "api"` 이면 runner 가 `sites/<id>/collect.py` 의 `collect(ctx)` 를 부른다.
    api 사이트도 `pages` 를 가질 수 있다 — 그 쪽들은 화면 보조로 ego 가 함께 모은다(SPEC D5).
    ego 사이트는 `pages` 가 비어 있으면 안 된다.
    """

    id: str
    name: str
    category: Category
    kind: Kind
    schedule: str
    dir: Path
    pages: tuple[PageSpec, ...] = ()
    login: LoginSpec = field(default_factory=LoginSpec)
    custom_script: str | None = None  # sites/<id>/ 안의 파일 이름(예: "custom.mjs")
    extractor_version: int = 1
    gap_ms: int = 1_500  # 쪽 사이 간격 (N3)
    limit_s: int = 180  # 이 사이트 브라우저 스크립트 제한 시간 (N4)
    options: dict[str, Any] = field(default_factory=dict)  # 사이트 고유 설정(예: 책 id 목록)


@dataclass(frozen=True)
class PageResult:
    """ego 가 쪽 하나를 모은 결과 — collect.mjs 결과 JSON 의 pages[] 와 같다."""

    id: str
    status: Literal["ok", "login", "error", "timeout"]
    final_url: str = ""
    files: dict[str, str] = field(default_factory=dict)  # "text" · "snapshot" · ... -> 파일 이름
    error: str = ""
    ms: int = 0


@dataclass
class SiteResult:
    """사이트 하나의 실행 기록 (db `site_runs` 한 줄)."""

    site: str
    status: SiteStatus
    started_at: datetime.datetime
    finished_at: datetime.datetime
    pages_ok: int = 0
    pages_total: int = 0
    message: str = ""  # 비밀값이 들어가면 안 된다


@dataclass(frozen=True)
class Metric:
    """지표 한 줄 — 긴 형식 (PLAN P3 · P4).

    key 는 `<category>.<site>.<name>`. value_num 과 value_text 중 하나만 채운다.
    """

    obs_date: datetime.date
    ref_date: str  # "2026-12-10" · "2026-12" · "2026-11-11..2026-12-10" 같은 날 또는 기간
    site: str
    key: str
    dims: dict[str, str] = field(default_factory=dict)
    value_num: float | None = None
    value_text: str | None = None


@dataclass(frozen=True)
class BackfillPlan:
    """과거 채우기 계획 — 며칠치를 더 길게 모을지와 관측일 (SPEC · PLAN 과거 채우기).

    ego 는 `obs_date` 를 브라우저 작업 항목에 넣어 기간 계산에 쓰고, API 는 `days` 만 쓴다.
    """

    days: int
    obs_date: datetime.date


@dataclass(frozen=True)
class RawBundle:
    """하루 · 사이트 하나의 원본 묶음 (추출기 입력, PLAN §3.2)."""

    site: str
    obs_date: datetime.date
    dir: Path  # raw/<YYYY-MM-DD>/<site>/
    manifest: dict[str, Any]


class LayoutChanged(Exception):
    """추출기가 필수 값을 못 찾았다 — 0 · 빈 값으로 채우지 않고 이것을 던진다 (SPEC N5).

    메시지에는 어느 쪽 · 어느 라벨인지만 적는다(실제 값 · 본문은 넣지 않는다).
    """
