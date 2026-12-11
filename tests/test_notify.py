"""notify 모듈 단위 테스트 — 요약 · 맥 알림 · 메일 · 실행 후 알림.

osascript 와 SMTP 는 전부 가짜다. 실제 알림 · 메일은 보내지 않는다.
"""

from __future__ import annotations

import smtplib
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from collector import notify
from collector.extract import ExtractResult
from collector.types import SiteResult, SiteStatus

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 10, 30, tzinfo=KST)
DAY = date(2026, 12, 10)
PASSWORD = "app-pass-9876"
ENV = {
    "GMAIL_USER": "sender@example.com",
    "GMAIL_APP_PASSWORD": PASSWORD,
    "ALERT_TO": "owner@example.com",
}


def _result(site: str, status: SiteStatus, message: str = "") -> SiteResult:
    """실행 결과 한 줄."""
    return SiteResult(
        site=site,
        status=status,
        started_at=NOW,
        finished_at=NOW,
        pages_ok=1 if status is SiteStatus.OK else 0,
        pages_total=1,
        message=message,
    )


class FakeSMTP:
    """SMTP_SSL 대역 — 호출을 calls 에 기록하고, fail 을 주면 login 에서 그 오류를 낸다."""

    calls: list[tuple[str, Any]] = []
    fail: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float = 0) -> None:
        """접속 인자를 기록한다."""
        FakeSMTP.calls.append(("init", (host, port)))

    def __enter__(self) -> FakeSMTP:
        """컨텍스트 진입."""
        return self

    def __exit__(self, *exc: object) -> None:
        """컨텍스트 종료."""
        FakeSMTP.calls.append(("quit", None))

    def login(self, user: str, password: str) -> None:
        """로그인을 기록하고 설정된 오류를 낸다."""
        FakeSMTP.calls.append(("login", (user, password)))
        if FakeSMTP.fail is not None:
            raise FakeSMTP.fail

    def send_message(self, message: Any) -> None:
        """보낸 메시지를 기록한다."""
        FakeSMTP.calls.append(("send", message))


def _reset_smtp(fail: Exception | None = None) -> None:
    """가짜 SMTP 상태를 초기화한다."""
    FakeSMTP.calls = []
    FakeSMTP.fail = fail


def _fake_runner(returncode: int = 0) -> tuple[list[list[str]], Any]:
    """subprocess.run 대역 — 실행된 argv 목록과 반환 코드를 돌려준다."""
    argvs: list[list[str]] = []

    def run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        """argv 를 기록하고 returncode 를 가진 객체를 돌려준다."""
        argvs.append(list(argv))
        return SimpleNamespace(returncode=returncode)

    return argvs, run


def test_notify_summarize_returns_none_when_all_ok() -> None:
    """모든 사이트가 OK 이고 추출도 OK 면 요약이 없다."""
    results = [_result("alpha", SiteStatus.OK), _result("beta", SiteStatus.OK)]
    extracts = [ExtractResult("alpha", DAY, SiteStatus.OK, 3, "")]

    assert notify.summarize(results, extracts) is None


def test_notify_summarize_lists_each_problem_with_status_and_hint() -> None:
    """문제 사이트마다 한국어 상태 · 메시지 · 안내 문장이 붙는다."""
    results = [
        _result("alpha", SiteStatus.OK),
        _result("beta", SiteStatus.LOGIN_REQUIRED, "로그인 화면으로 넘어감"),
        _result("gamma", SiteStatus.AUTH_REQUIRED, "auth 설정 없음"),
        _result("delta", SiteStatus.BROWSER_DOWN, "ego lite 꺼짐"),
        _result("eps", SiteStatus.LAYOUT_CHANGED, "라벨 없음"),
    ]

    summary = notify.summarize(results, [], day=DAY)

    assert summary is not None
    assert summary.problem_count == 4
    assert summary.day == DAY
    body = summary.body
    assert "beta · 로그인 필요 · 로그인 화면으로 넘어감" in body
    assert "ego lite 에서 그 사이트에 로그인" in body
    assert "gamma · 인증 필요" in body
    assert "python -u scripts/auth_setup.py google" in body
    assert "delta · 브라우저 꺼짐" in body
    assert "ego lite 를 켜 두기" in body
    assert "eps · 화면 바뀜" in body
    assert "추출기 확인 뒤 reextract" in body
    assert "alpha" not in body


def test_notify_summarize_counts_extraction_problems() -> None:
    """추출 결과가 실패면 그 사이트도 문제 목록에 든다."""
    results = [_result("alpha", SiteStatus.OK)]
    extracts = [ExtractResult("alpha", DAY, SiteStatus.ERROR, 0, "추출 실패: KeyError")]

    summary = notify.summarize(results, extracts, day=DAY)

    assert summary is not None
    assert summary.problem_count == 1
    assert "오류" in summary.body
    assert "추출 실패: KeyError" in summary.body


def test_notify_summarize_status_labels_have_no_hint_for_partial() -> None:
    """일부 성공은 상태 이름만 보여 주고 안내 문장은 붙이지 않는다."""
    summary = notify.summarize([_result("alpha", SiteStatus.PARTIAL, "1쪽 실패")], [], day=DAY)

    assert summary is not None
    assert "alpha · 일부 성공 · 1쪽 실패" in summary.body
    assert "→" not in summary.body


def test_notify_mac_notify_passes_script_via_argv_with_escaping() -> None:
    """osascript 에 -e 인자로 넘기고, 따옴표 · 역슬래시를 이스케이프한다. 셸은 쓰지 않는다."""
    argvs, fake = _fake_runner()

    sent = notify.mac_notify('제목 "큰" \\ 끝', '본문 "a" \\b', runner=fake)

    assert sent is True
    assert len(argvs) == 1
    argv = argvs[0]
    assert argv[:3] == ["osascript", "-e", argv[2]]
    script = argv[2]
    assert 'display notification "본문 \\"a\\" \\\\b"' in script
    assert 'with title "제목 \\"큰\\" \\\\ 끝"' in script


def test_notify_mac_notify_swallows_failures() -> None:
    """osascript 가 실패하거나 실행 자체가 실패해도 예외 없이 False 를 돌려준다."""
    _, failing = _fake_runner(returncode=1)
    assert notify.mac_notify("제목", "본문", runner=failing) is False

    def boom(argv: list[str], **kwargs: Any) -> None:
        """실행 파일이 없는 상황을 흉내 낸다."""
        raise FileNotFoundError("osascript")

    assert notify.mac_notify("제목", "본문", runner=boom) is False


def test_notify_send_mail_sends_one_utf8_message_with_subject() -> None:
    """Gmail SMTP_SSL 로 한 번 로그인해 한 통을 보낸다. 제목에 날짜와 건수가 든다."""
    _reset_smtp()
    summary = notify.Summary(
        day=DAY, problem_count=2, title="수집 문제 2건", body="beta · 로그인 필요"
    )

    outcome = notify.send_mail(summary, ENV, smtp_factory=FakeSMTP)

    assert outcome.sent is True
    assert FakeSMTP.calls[0] == ("init", ("smtp.gmail.com", 465))
    assert ("login", ("sender@example.com", PASSWORD)) in FakeSMTP.calls
    sends = [value for kind, value in FakeSMTP.calls if kind == "send"]
    assert len(sends) == 1
    message = sends[0]
    assert message["Subject"] == "[creator-dashboard] 2026-12-10 수집 문제 2건"
    assert message["To"] == "owner@example.com"
    assert message["From"] == "sender@example.com"
    assert "beta · 로그인 필요" in message.get_payload(decode=True).decode("utf-8")


def test_notify_send_mail_skips_when_any_key_missing() -> None:
    """키 하나라도 비어 있으면 메일을 만들지 않고 False 를 돌려준다. 오류는 내지 않는다."""
    _reset_smtp()
    summary = notify.Summary(day=DAY, problem_count=1, title="t", body="b")

    for missing in ("GMAIL_USER", "GMAIL_APP_PASSWORD", "ALERT_TO"):
        env = {**ENV, missing: ""}
        outcome = notify.send_mail(summary, env, smtp_factory=FakeSMTP)
        assert outcome.sent is False
        assert outcome.reason

    assert notify.send_mail(summary, {}, smtp_factory=FakeSMTP).sent is False
    assert FakeSMTP.calls == []


def test_notify_send_mail_masks_password_in_failure_reason() -> None:
    """로그인 오류 메시지에 비밀번호가 섞여도 사유에는 나오지 않고, False 를 돌려준다."""
    _reset_smtp(smtplib.SMTPAuthenticationError(535, f"bad {PASSWORD}".encode()))
    summary = notify.Summary(day=DAY, problem_count=1, title="t", body="b")

    outcome = notify.send_mail(summary, ENV, smtp_factory=FakeSMTP)

    assert outcome.sent is False
    assert PASSWORD not in outcome.reason
    assert "***" in outcome.reason


def test_notify_send_mail_catches_connection_errors_without_password() -> None:
    """접속 오류(OSError)도 잡고, 사유 어디에도 비밀번호가 없다."""

    class Broken(FakeSMTP):
        """접속 단계에서 실패하는 대역."""

        def __init__(self, host: str, port: int, timeout: float = 0) -> None:
            """접속 실패를 흉내 낸다. 메시지에 비밀번호를 일부러 넣는다."""
            raise OSError(f"connect failed {PASSWORD}")

    summary = notify.Summary(day=DAY, problem_count=1, title="t", body="b")

    outcome = notify.send_mail(summary, ENV, smtp_factory=Broken)

    assert outcome.sent is False
    assert PASSWORD not in outcome.reason


def test_notify_notify_run_returns_nothing_when_all_ok() -> None:
    """모든 것이 OK 면 맥 알림도 메일도 보내지 않는다."""
    _reset_smtp()
    argvs, fake = _fake_runner()

    outcome = notify.notify_run(
        [_result("alpha", SiteStatus.OK)],
        (),
        env=ENV,
        day=DAY,
        mac_runner=fake,
        smtp_factory=FakeSMTP,
    )

    assert outcome.summary is None
    assert outcome.mac_sent is False
    assert outcome.mail is None
    assert argvs == []
    assert FakeSMTP.calls == []


def test_notify_notify_run_sends_mac_and_mail_for_problems() -> None:
    """문제가 있으면 맥 알림과 메일을 각각 한 번 보내고 결과를 돌려준다."""
    _reset_smtp()
    argvs, fake = _fake_runner()

    outcome = notify.notify_run(
        [_result("beta", SiteStatus.LOGIN_REQUIRED, "로그인 화면으로 넘어감")],
        (),
        env=ENV,
        day=DAY,
        mac_runner=fake,
        smtp_factory=FakeSMTP,
    )

    assert outcome.summary is not None
    assert outcome.mac_sent is True
    assert outcome.mail is not None and outcome.mail.sent is True
    assert len(argvs) == 1
    assert len([c for c in FakeSMTP.calls if c[0] == "send"]) == 1


def test_notify_notify_run_masks_secret_values_in_body() -> None:
    """요약 본문에 `.env` 값이 섞이면 메일과 맥 알림 모두에서 가린다."""
    _reset_smtp()
    argvs, fake = _fake_runner()
    results = [_result("beta", SiteStatus.ERROR, f"토큰 {PASSWORD} 거절")]

    outcome = notify.notify_run(
        results, (), env=ENV, day=DAY, mac_runner=fake, smtp_factory=FakeSMTP
    )

    assert outcome.summary is not None
    assert PASSWORD not in outcome.summary.body
    assert PASSWORD not in argvs[0][2]
    sends = [value for kind, value in FakeSMTP.calls if kind == "send"]
    assert PASSWORD not in sends[0].get_payload(decode=True).decode("utf-8")
