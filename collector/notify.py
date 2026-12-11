"""수집 문제 알림 — 맥 알림 센터 · Gmail 메일 (SPEC D10 · F7).

문제가 없으면(모든 사이트 OK, 추출 OK) 아무것도 보내지 않는다.
알림 실패는 실행 결과를 바꾸지 않는다. 메일 사유에는 `.env` 비밀값을 가려 넣는다.
"""

from __future__ import annotations

import smtplib
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from email.message import EmailMessage
from typing import Any

from collector.config import mask, secret_values
from collector.extract import ExtractResult
from collector.types import SiteResult, SiteStatus

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SMTP_TIMEOUT_S = 30
REASON_LIMIT = 120
MAC_BODY_LIMIT = 200

STATUS_LABELS: dict[SiteStatus, str] = {
    SiteStatus.PARTIAL: "일부 성공",
    SiteStatus.LOGIN_REQUIRED: "로그인 필요",
    SiteStatus.AUTH_REQUIRED: "인증 필요",
    SiteStatus.LAYOUT_CHANGED: "화면 바뀜",
    SiteStatus.TIMEOUT: "시간 초과",
    SiteStatus.BROWSER_DOWN: "브라우저 꺼짐",
    SiteStatus.QUOTA: "한도 초과",
    SiteStatus.ERROR: "오류",
}

HINTS: dict[SiteStatus, str] = {
    SiteStatus.LOGIN_REQUIRED: "ego lite 에서 그 사이트에 로그인",
    SiteStatus.AUTH_REQUIRED: "python -u scripts/auth_setup.py google",
    SiteStatus.BROWSER_DOWN: "ego lite 를 켜 두기",
    SiteStatus.LAYOUT_CHANGED: "추출기 확인 뒤 reextract",
}

MacRunner = Callable[..., Any]
SmtpFactory = Callable[..., Any]


@dataclass(frozen=True)
class Summary:
    """알림 한 번의 내용 — 제목 한 줄과 문제 사이트별 본문 줄."""

    day: date
    problem_count: int
    title: str
    body: str


@dataclass(frozen=True)
class MailOutcome:
    """메일 발송 결과. 실패면 사유(비밀값 가림 · 짧은 글)가 남는다."""

    sent: bool
    reason: str = ""


@dataclass(frozen=True)
class NotifyOutcome:
    """notify_run 이 실제로 보낸 것. 보낼 것이 없으면 summary 가 None."""

    summary: Summary | None
    mac_sent: bool = False
    mail: MailOutcome | None = field(default=None)


def _problem_lines(
    results: Sequence[SiteResult], extract_results: Sequence[ExtractResult]
) -> list[tuple[str, SiteStatus, str]]:
    """문제 사이트 (id, 상태, 메시지) 목록. 수집 결과를 먼저, 추출 결과를 뒤에 둔다."""
    problems: list[tuple[str, SiteStatus, str]] = []
    for result in results:
        if result.status is not SiteStatus.OK:
            problems.append((result.site, result.status, result.message))
    for extracted in extract_results:
        if extracted.status is not SiteStatus.OK:
            problems.append((extracted.site, extracted.status, extracted.message))
    return problems


def _format_problem(site: str, status: SiteStatus, message: str) -> list[str]:
    """문제 사이트 한 개를 본문 줄(들)로 만든다. 안내가 있으면 다음 줄에 「→」로 붙인다."""
    label = STATUS_LABELS.get(status, status.value)
    head = f"{site} · {label}"
    lines = [f"{head} · {message}" if message else head]
    hint = HINTS.get(status)
    if hint:
        lines.append(f"  → {hint}")
    return lines


def summarize(
    results: Sequence[SiteResult],
    extract_results: Sequence[ExtractResult] = (),
    *,
    day: date | None = None,
) -> Summary | None:
    """실행 결과로 알림 내용을 만든다. 문제가 없으면 None.

    Args:
        results: 사이트별 수집 결과.
        extract_results: 재추출 결과(없으면 빈 목록). 수집 실행에서는 결과에 이미 반영돼 있다.
        day: 관측일. None 이면 첫 결과의 시작 날짜를 쓴다.

    Returns:
        제목 · 본문 · 문제 수를 담은 요약, 또는 문제가 없으면 None.
    """
    problems = _problem_lines(results, extract_results)
    if not problems:
        return None
    if day is None:
        day = results[0].started_at.date() if results else date.today()
    body_lines: list[str] = []
    for site, status, message in problems:
        body_lines.extend(_format_problem(site, status, message))
    count = len(problems)
    return Summary(
        day=day,
        problem_count=count,
        title=f"수집 문제 {count}건",
        body="\n".join(body_lines),
    )


def _applescript_text(text: str) -> str:
    """AppleScript 문자열 리터럴 안에 안전하게 넣을 글로 바꾼다 (역슬래시 · 따옴표 · 줄바꿈)."""
    flat = " · ".join(line.strip() for line in text.splitlines() if line.strip())
    flat = flat[:MAC_BODY_LIMIT]
    return flat.replace("\\", "\\\\").replace('"', '\\"')


def mac_notify(title: str, body: str, runner: MacRunner = subprocess.run) -> bool:
    """맥 알림 센터에 알림을 띄운다. 스크립트는 `-e` 인자로 넘기고 셸을 거치지 않는다.

    Args:
        title: 알림 제목.
        body: 알림 본문.
        runner: subprocess.run 대역(테스트용).

    Returns:
        성공하면 True. 실행 실패 · 오류 코드는 False (예외를 던지지 않는다).
    """
    script = (
        f'display notification "{_applescript_text(body)}" '
        f'with title "{_applescript_text(title)}"'
    )
    try:
        completed = runner(
            ["osascript", "-e", script],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except Exception:
        return False
    return int(completed.returncode) == 0


def _short_reason(exc: BaseException, secrets: Sequence[str]) -> str:
    """예외를 클래스 이름과 짧은 글로 줄이고 비밀값을 가린다."""
    text = mask(f"{type(exc).__name__}: {exc}", secrets)
    return text[:REASON_LIMIT]


def send_mail(
    summary: Summary,
    env: Mapping[str, str],
    smtp_factory: SmtpFactory = smtplib.SMTP_SSL,
) -> MailOutcome:
    """Gmail SMTP 로 요약 메일 한 통을 보낸다. 키가 하나라도 없으면 보내지 않는다.

    Args:
        summary: 알림 요약.
        env: `.env` 키 → 값 사전(GMAIL_USER · GMAIL_APP_PASSWORD · ALERT_TO).
        smtp_factory: SMTP_SSL 대역(테스트용).

    Returns:
        발송 여부와 실패 사유. 사유에는 비밀값이 없다.
    """
    user = env.get("GMAIL_USER", "")
    password = env.get("GMAIL_APP_PASSWORD", "")
    to_addr = env.get("ALERT_TO", "")
    if not (user and password and to_addr):
        return MailOutcome(False, "메일 설정 없음")

    message = EmailMessage()
    message["Subject"] = f"[creator-dashboard] {summary.day.isoformat()} {summary.title}"
    message["From"] = user
    message["To"] = to_addr
    message.set_content(summary.body, charset="utf-8")

    secrets = secret_values(env)
    try:
        with smtp_factory(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_S) as smtp:
            smtp.login(user, password)
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        return MailOutcome(False, _short_reason(exc, secrets))
    return MailOutcome(True)


def _mask_summary(summary: Summary, secrets: Sequence[str]) -> Summary:
    """요약 제목 · 본문에서 비밀값을 가린다."""
    return Summary(
        day=summary.day,
        problem_count=summary.problem_count,
        title=mask(summary.title, secrets),
        body=mask(summary.body, secrets),
    )


def notify_run(
    results: Sequence[SiteResult],
    extract_results: Sequence[ExtractResult] = (),
    *,
    env: Mapping[str, str] | None = None,
    day: date | None = None,
    mac_runner: MacRunner = subprocess.run,
    smtp_factory: SmtpFactory = smtplib.SMTP_SSL,
) -> NotifyOutcome:
    """실행 결과를 요약해 맥 알림과 메일로 보낸다. 문제가 없으면 아무것도 보내지 않는다.

    Args:
        results: 사이트별 수집 결과.
        extract_results: 재추출 결과.
        env: `.env` 사전. None 이면 빈 사전(메일은 건너뛴다).
        day: 관측일.
        mac_runner: osascript 실행 대역.
        smtp_factory: SMTP_SSL 대역.

    Returns:
        보낸 요약과 맥 알림 · 메일 결과.
    """
    summary = summarize(results, extract_results, day=day)
    if summary is None:
        return NotifyOutcome(None)
    values = dict(env or {})
    summary = _mask_summary(summary, secret_values(values))
    mac_sent = mac_notify(summary.title, summary.body, runner=mac_runner)
    mail = send_mail(summary, values, smtp_factory=smtp_factory)
    return NotifyOutcome(summary=summary, mac_sent=mac_sent, mail=mail)


__all__ = [
    "MailOutcome",
    "NotifyOutcome",
    "Summary",
    "mac_notify",
    "notify_run",
    "send_mail",
    "summarize",
]
