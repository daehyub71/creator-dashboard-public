"""launchd 예약 plist 생성기(scripts/launchd.py) 단위 테스트.

실제 `~/Library/LaunchAgents` 나 `launchctl` 은 건드리지 않는다. `.env` 도 읽지 않는다.
"""

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))

import launchd  # noqa: E402


def _plist_for(log_dir: Path, env: dict[str, str] | None = None) -> dict[str, object]:
    """기본 인자로 plist 를 만들고 다시 읽어 dict 로 돌려준다."""
    data = launchd.build_plist(
        launchd.LABEL,
        launchd.default_program_args(REPO),
        launchd.HOUR,
        launchd.MINUTE,
        log_dir,
        REPO,
        env or {},
    )
    loaded: dict[str, object] = plistlib.loads(data)
    return loaded


def test_launchd_label_is_fixed_collect_label() -> None:
    assert launchd.LABEL == "local.creator-dashboard.collect"


def test_build_plist_round_trips_through_plistlib(tmp_path: Path) -> None:
    data = launchd.build_plist(
        launchd.LABEL,
        launchd.default_program_args(REPO),
        10,
        30,
        tmp_path,
        REPO,
        {},
    )
    assert isinstance(data, bytes)
    assert plistlib.loads(data)["Label"] == launchd.LABEL


def test_build_plist_calendar_interval_is_1030(tmp_path: Path) -> None:
    plist = _plist_for(tmp_path)
    assert plist["StartCalendarInterval"] == {"Hour": 10, "Minute": 30}
    assert plist["RunAtLoad"] is False


def test_program_args_point_into_repo_venv_and_use_schedule_trigger() -> None:
    args = launchd.default_program_args(REPO)
    assert args[0] == str(REPO / "venv" / "bin" / "python")
    assert args[1:5] == ["-m", "collector", "run", "--trigger"]
    assert args[5] == "schedule"


def test_program_args_keep_venv_path_unresolved() -> None:
    """venv/bin/python 은 시스템 파이썬으로의 심볼릭 링크라 resolve 하면 venv 가 빠진다."""
    args = launchd.default_program_args(REPO)
    assert "/venv/bin/python" in args[0]
    assert not args[0].endswith("python3.13")


def test_working_directory_is_repo_root(tmp_path: Path) -> None:
    assert _plist_for(tmp_path)["WorkingDirectory"] == str(REPO)


def test_logs_are_written_under_given_log_dir(tmp_path: Path) -> None:
    plist = _plist_for(tmp_path)
    assert plist["StandardOutPath"] == str(tmp_path / "launchd.out.log")
    assert plist["StandardErrorPath"] == str(tmp_path / "launchd.err.log")


def test_default_log_dir_is_under_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert launchd.default_log_dir() == tmp_path / ".cache" / "creator-dashboard" / "logs"


def test_path_env_includes_homebrew_for_ego_browser(tmp_path: Path) -> None:
    env = _plist_for(tmp_path)["EnvironmentVariables"]
    assert isinstance(env, dict)
    path_value = env["PATH"]
    for entry in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        assert entry in path_value.split(":")


def test_path_env_includes_user_local_bin_where_ego_browser_installs() -> None:
    # ego-browser 설치 위치는 ~/.local/bin — plist 는 ~ 를 풀지 않으므로 절대경로여야 한다
    entries = launchd.PATH_VALUE.split(":")
    assert str(Path.home() / ".local" / "bin") in entries
    assert all(entry.startswith("/") for entry in entries)


def test_environment_contains_only_path_and_given_values(tmp_path: Path) -> None:
    """.env 의 값은 plist 에 들어가지 않는다 — 호출자가 넘긴 값만 실린다."""
    assert _plist_for(tmp_path)["EnvironmentVariables"] == {"PATH": launchd.PATH_VALUE}

    env = _plist_for(tmp_path, {"CREATOR_DASHBOARD_HOME": "/x"})["EnvironmentVariables"]
    assert env == {"PATH": launchd.PATH_VALUE, "CREATOR_DASHBOARD_HOME": "/x"}


def test_plist_contains_no_secret_values_from_dotenv(tmp_path: Path) -> None:
    """plist 원문에 .env 류 키 이름이나 토큰 형태 문자열이 없다."""
    raw = launchd.build_plist(
        launchd.LABEL,
        launchd.default_program_args(REPO),
        launchd.HOUR,
        launchd.MINUTE,
        tmp_path,
        REPO,
        {},
    )
    for word in (b"TOKEN", b"SECRET", b"PASSWORD", b"API_KEY"):
        assert word not in raw


def test_cli_print_writes_plist_to_stdout() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "launchd.py"), "print"],
        capture_output=True,
        check=True,
        cwd=REPO,
    )
    assert plistlib.loads(result.stdout)["Label"] == launchd.LABEL


def test_cli_write_creates_plist_with_mode_644(tmp_path: Path) -> None:
    target = tmp_path / "out.plist"
    assert launchd.main(["write", str(target)]) == 0
    assert target.stat().st_mode & 0o777 == 0o644
    assert plistlib.loads(target.read_bytes())["Label"] == launchd.LABEL


INSTALLER = SCRIPTS / "install_launchd.sh"


def test_installer_dry_run_install_changes_nothing(tmp_path: Path) -> None:
    """--dry-run 은 명령을 보여 주기만 하고 HOME 아래 아무것도 만들지 않는다."""
    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), "--dry-run", "install"],
        capture_output=True,
        text=True,
        check=True,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )
    assert "bootstrap" in result.stdout
    assert "bootout" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_server_plist_is_keepalive_run_at_load_without_calendar(tmp_path: Path) -> None:
    """서버 plist 는 상주(KeepAlive · RunAtLoad)만 하고 시각 예약은 없다."""
    plist = plistlib.loads(launchd.build_server_plist(tmp_path, REPO))
    assert plist["Label"] == "local.creator-dashboard.server"
    assert plist["KeepAlive"] is True
    assert plist["RunAtLoad"] is True
    assert "StartCalendarInterval" not in plist
    assert plist["ProgramArguments"][1:] == ["-m", "server"]
    assert plist["StandardOutPath"] == str(tmp_path / "server.out.log")
    assert plist["StandardErrorPath"] == str(tmp_path / "server.err.log")
    assert plist["EnvironmentVariables"] == {"PATH": launchd.PATH_VALUE}


def test_cli_write_server_creates_plist(tmp_path: Path) -> None:
    target = tmp_path / "server.plist"
    assert launchd.main(["write-server", str(target)]) == 0
    assert target.stat().st_mode & 0o777 == 0o644
    assert plistlib.loads(target.read_bytes())["Label"] == "local.creator-dashboard.server"


def test_installer_dry_run_server_install_changes_nothing(tmp_path: Path) -> None:
    result = subprocess.run(
        ["/bin/bash", str(INSTALLER), "--dry-run", "install-server"],
        capture_output=True,
        text=True,
        check=True,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )
    assert "local.creator-dashboard.server" in result.stdout
    assert "bootstrap" in result.stdout
    assert list(tmp_path.iterdir()) == []
