"""collector/ego.py 테스트 — 가짜 spawn · 가짜 runner 만 쓴다(실제 브라우저 없음)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from collector.config import BROWSER_DIR
from collector.ego import (
    BrowserDown,
    EgoError,
    EgoTimeout,
    collect_site,
    run_script,
)
from collector.types import DownloadSpec, LoginSpec, PageResult, PageSpec, SiteSpec

JOB_PATH_RE = re.compile(r'"(/[^"]+job\.json)"')


def _site(tmp_path: Path, **overrides: Any) -> SiteSpec:
    """테스트용 사이트 설정 하나."""
    fields: dict[str, Any] = {
        "id": "demo",
        "name": "데모",
        "category": "channel",
        "kind": "ego",
        "schedule": "daily",
        "dir": tmp_path / "sites" / "demo",
        "pages": (
            PageSpec(id="home", url="https://example.com/", wait_for="h1"),
            PageSpec(
                id="dl",
                url="https://example.com/dl",
                capture=("text",),
                download=DownloadSpec(click="text=다운로드", timeout_ms=5000),
            ),
        ),
        "login": LoginSpec(signs=("?login",)),
        "custom_script": "custom.mjs",
        "gap_ms": 700,
        "limit_s": 90,
        "options": {"books": ["a"]},
    }
    fields.update(overrides)
    return SiteSpec(**fields)


def _fake_spawn_writing(doc: Mapping[str, Any]) -> tuple[Any, list[dict[str, Any]]]:
    """job 파일을 읽어 out 경로에 doc 을 쓰는 가짜 spawn 과 받은 명령 기록."""
    calls: list[dict[str, Any]] = []

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"argv": argv, **kwargs})
        job_path = Path(JOB_PATH_RE.search(kwargs["input"]).group(1))  # type: ignore[union-attr]
        job = json.loads(job_path.read_text(encoding="utf-8"))
        Path(job["out"]).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    return spawn, calls


def test_ego_run_script_replaces_placeholder_once_and_passes_job(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("const job = __JOB__; const again = __JOB__;", encoding="utf-8")
    spawn, calls = _fake_spawn_writing({"pages": []})

    result = run_script(script, {"site": "demo", "x": 1}, 90, spawn=spawn)

    assert result == {"pages": []}
    call = calls[0]
    assert call["argv"] == ["ego-browser", "nodejs"]
    assert call["timeout"] == 90 + 60
    assert call["capture_output"] is True and call["text"] is True
    assert call["input"].count("__JOB__") == 1  # 두 번째 자리표시자는 그대로
    assert "const job = " in call["input"]


def test_ego_run_script_job_has_out_limit_and_space(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")
    seen: dict[str, Any] = {}

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        job_path = Path(JOB_PATH_RE.search(kwargs["input"]).group(1))  # type: ignore[union-attr]
        job = json.loads(job_path.read_text(encoding="utf-8"))
        seen.update(job)
        Path(job["out"]).write_text("{}", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    run_script(script, {"site": "demo", "pages": []}, 120, spawn=spawn)

    assert seen["limit_ms"] == 120_000
    assert seen["space"].startswith("creator-dashboard demo ")
    assert seen["pages"] == []
    assert seen["out"].endswith("out.json")


def test_ego_run_script_returns_result_object(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")
    spawn, _ = _fake_spawn_writing({"pages": [{"id": "a", "status": "ok"}], "error": ""})

    assert run_script(script, {}, 10, spawn=spawn)["pages"][0]["id"] == "a"


def test_ego_run_script_file_not_found_is_browser_down(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("ego-browser")

    with pytest.raises(BrowserDown):
        run_script(script, {}, 10, spawn=spawn)


def test_ego_run_script_timeout_is_ego_timeout(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    with pytest.raises(EgoTimeout):
        run_script(script, {}, 10, spawn=spawn)


@pytest.mark.parametrize(
    "stderr",
    ["Error: ego-browser is not running", "connect ECONNREFUSED 127.0.0.1", "cannot connect"],
)
def test_ego_run_script_missing_result_with_down_message_is_browser_down(
    tmp_path: Path, stderr: str
) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr=stderr)

    with pytest.raises(BrowserDown):
        run_script(script, {}, 10, spawn=spawn)


def test_ego_run_script_missing_result_is_ego_error_without_output(tmp_path: Path) -> None:
    script = tmp_path / "s.mjs"
    script.write_text("__JOB__", encoding="utf-8")
    secret = "SECRET-PAGE-BODY-123"

    def spawn(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 3, stdout=secret, stderr=secret)

    with pytest.raises(EgoError) as info:
        run_script(script, {}, 10, spawn=spawn)
    assert not isinstance(info.value, BrowserDown)
    assert "종료 코드 3" in str(info.value)
    assert secret not in str(info.value)


def test_ego_collect_site_builds_job_from_site_spec(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        seen.update(script=script, job=dict(job), limit_s=limit_s)
        return {"pages": []}

    out_dir = tmp_path / "out"
    collect_site(_site(tmp_path), out_dir, runner=runner)

    job = seen["job"]
    assert seen["script"] == BROWSER_DIR / "collect.mjs"
    assert seen["limit_s"] == 90
    assert job["out_dir"] == str(out_dir.resolve())
    assert Path(job["out_dir"]).is_absolute()
    assert job["lib"] == str(BROWSER_DIR / "lib.mjs")
    assert job["custom"] == str((tmp_path / "sites" / "demo" / "custom.mjs").resolve())
    assert job["login_signs"] == ["?login"]
    assert job["gap_ms"] == 700
    assert job["options"] == {"books": ["a"]}
    assert job["pages"][0] == {
        "id": "home",
        "url": "https://example.com/",
        "wait_for": "h1",
        "wait_ms": 3000,
        "capture": ["text", "snapshot", "screenshot"],
        "download": None,
    }
    assert job["pages"][1]["download"] == {"click": "text=다운로드", "timeout_ms": 5000}
    assert job["pages"][1]["wait_for"] is None


def test_ego_collect_site_custom_none_without_custom_script(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        seen["job"] = dict(job)
        return {"pages": []}

    collect_site(_site(tmp_path, custom_script=None), tmp_path / "o", runner=runner)
    assert seen["job"]["custom"] is None


def test_ego_collect_site_converts_pages_and_ignores_unknown_keys(tmp_path: Path) -> None:
    doc = {
        "pages": [
            {
                "id": "home",
                "status": "ok",
                "final_url": "https://example.com/",
                "files": {"text": "home.txt"},
                "error": "",
                "ms": 1234,
                "extra": "ignored",
            },
            {"id": "dl", "status": "login", "final_url": "https://example.com/?login"},
        ]
    }

    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return doc

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)

    assert results[0] == PageResult(
        id="home",
        status="ok",
        final_url="https://example.com/",
        files={"text": "home.txt"},
        error="",
        ms=1234,
    )
    assert results[1].status == "login"
    assert results[1].files == {}


def test_ego_collect_site_timeout_without_pages_raises_ego_timeout(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "제한 시간", "pages": []}

    with pytest.raises(EgoTimeout):
        collect_site(_site(tmp_path), tmp_path / "o", runner=runner)


def test_ego_collect_site_error_without_pages_raises_ego_error(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "브라우저 작업 공간 실패", "pages": []}

    with pytest.raises(EgoError) as info:
        collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert not isinstance(info.value, EgoTimeout)
    assert "브라우저 작업 공간 실패" in str(info.value)


def test_ego_collect_site_error_with_pages_returns_pages(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "제한 시간", "pages": [{"id": "home", "status": "ok"}]}

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert [r.id for r in results] == ["home", "dl"]


def test_ego_collect_site_time_limit_with_partial_pages_marks_missing_timeout(
    tmp_path: Path,
) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "제한 시간", "pages": [{"id": "home", "status": "ok"}]}

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert [(r.id, r.status, r.error) for r in results] == [
        ("home", "ok", ""),
        ("dl", "timeout", "제한 시간"),
    ]


def test_ego_collect_site_other_error_with_partial_pages_marks_missing_error(
    tmp_path: Path,
) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "브라우저 작업 공간 실패", "pages": [{"id": "home", "status": "ok"}]}

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert results[1].id == "dl"
    assert results[1].status == "error"
    assert results[1].error == "브라우저 작업 공간 실패"


def test_ego_collect_site_missing_pages_without_error_marks_error(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {"error": "", "pages": [{"id": "home", "status": "ok"}]}

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert results[1].id == "dl"
    assert results[1].status == "error"
    assert results[1].error == "수집 안 됨"


def test_ego_collect_site_extra_custom_pages_do_not_count_as_missing(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        pages = [
            {"id": "home", "status": "ok"},
            {"id": "dl", "status": "ok"},
            {"id": "extra", "status": "ok"},
        ]
        return {"error": "", "pages": pages}

    results = collect_site(_site(tmp_path), tmp_path / "o", runner=runner)
    assert [r.id for r in results] == ["home", "dl", "extra"]
    assert all(r.status == "ok" for r in results)


def _google_site(tmp_path: Path, method: str = "google_button") -> SiteSpec:
    """자동 로그인 설정이 있는 사이트 하나."""
    login = LoginSpec(
        signs=("accounts.google.com",),
        method=method,  # type: ignore[arg-type]
        button="text=구글 로그인",
        start_url="https://example.com/login",
    )
    return _site(tmp_path, login=login, custom_script=None)


def _capture_job(tmp_path: Path, site: SiteSpec, env: dict[str, str]) -> dict[str, Any]:
    """collect_site 가 만든 job 을 잡아 돌려준다."""
    seen: dict[str, Any] = {}

    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        seen.update(job)
        return {"pages": []}

    collect_site(site, tmp_path / "o", runner=runner, env=env)
    return seen


def test_ego_collect_site_login_job_has_method_button_and_module(tmp_path: Path) -> None:
    job = _capture_job(tmp_path, _google_site(tmp_path), env={})

    assert job["login"] == {
        "method": "google_button",
        "button": "text=구글 로그인",
        "account": None,
        "start_url": "https://example.com/login",
    }
    assert job["login_module"] == str(BROWSER_DIR / "login.mjs")


def test_ego_collect_site_login_account_from_google_email_env(tmp_path: Path) -> None:
    job = _capture_job(tmp_path, _google_site(tmp_path), env={"GOOGLE_EMAIL": "a@example.com"})
    assert job["login"]["account"] == "text=a@example.com"


def test_ego_collect_site_login_password_only_for_google_button_with_env(tmp_path: Path) -> None:
    env = {"GOOGLE_PASSWORD": "pw-value-xyz"}
    job = _capture_job(tmp_path, _google_site(tmp_path), env=env)
    assert job["login"]["password"] == "pw-value-xyz"

    no_env = _capture_job(tmp_path, _google_site(tmp_path), env={})
    assert "password" not in no_env["login"]


def test_ego_collect_site_password_not_passed_for_other_methods(tmp_path: Path) -> None:
    env = {"GOOGLE_PASSWORD": "pw-value-xyz"}
    job = _capture_job(tmp_path, _google_site(tmp_path, method="none"), env=env)
    assert "password" not in job["login"]
    assert job["login"]["method"] == "none"


def test_ego_collect_site_password_never_in_returned_results(tmp_path: Path) -> None:
    secret = "pw-value-xyz"

    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        assert job["login"]["password"] == secret  # 작업 파일에만 들어간다
        return {
            "error": "",
            "pages": [{"id": "home", "status": "login", "final_url": "https://x/login"}],
            "login_attempt": {"status": "failed", "step": "google_no_password_step"},
        }

    results = collect_site(
        _google_site(tmp_path), tmp_path / "o", runner=runner, env={"GOOGLE_PASSWORD": secret}
    )
    assert secret not in json.dumps([r.__dict__ for r in results], ensure_ascii=False)
    assert secret not in repr(results)


def test_ego_collect_site_login_attempt_recorded_on_login_page_as_status_and_step(
    tmp_path: Path,
) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        return {
            "error": "",
            "pages": [{"id": "home", "status": "login", "final_url": "https://x/login"}],
            "login_attempt": {"status": "failed", "step": "google_no_password_step"},
        }

    results = collect_site(_google_site(tmp_path), tmp_path / "o", runner=runner, env={})
    assert results[0].status == "login"
    assert results[0].error == "자동 로그인 failed: google_no_password_step"


def test_ego_collect_site_no_login_attempt_leaves_error_empty(tmp_path: Path) -> None:
    def runner(script: Path, job: Mapping[str, Any], limit_s: int) -> dict[str, Any]:
        pages = [{"id": "home", "status": "ok"}, {"id": "dl", "status": "ok"}]
        return {"error": "", "pages": pages}

    results = collect_site(_google_site(tmp_path), tmp_path / "o", runner=runner, env={})
    assert all(r.error == "" for r in results)
