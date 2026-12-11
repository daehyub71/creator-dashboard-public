"""매일 10:30 수집을 맥 launchd 에 예약하는 plist 를 만든다.

`python scripts/launchd.py print` 는 plist 를 표준 출력에 내고,
`python scripts/launchd.py write PATH` 는 파일로 쓴다(권한 644).
실제 `launchctl` 등록은 `scripts/install_launchd.sh` 가 맡는다.

launchd 는 맥이 잠들어 놓친 StartCalendarInterval 예약을 깨어난 뒤 한 번 돈다(PLAN 리스크 표).
"""

import plistlib
import sys
from pathlib import Path
from typing import Any

LABEL = "local.creator-dashboard.collect"
HOUR = 10
MINUTE = 30
# ego-browser 는 ~/.local/bin 에(launchd 는 ~ 를 풀지 않음), 나머지는 Homebrew 경로에 있다.
PATH_VALUE = ":".join(
    [str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
)
LOG_FILE_NAMES = ("launchd.out.log", "launchd.err.log")
SERVER_LABEL = "local.creator-dashboard.server"
SERVER_LOG_FILE_NAMES = ("server.out.log", "server.err.log")
REPO_ROOT = Path(__file__).resolve().parents[1]


def default_log_dir() -> Path:
    """개인 데이터 원칙(N1)에 따라 저장소 밖 로그 폴더를 돌려준다."""
    return Path.home() / ".cache" / "creator-dashboard" / "logs"


def default_program_args(repo_root: Path) -> list[str]:
    """저장소의 venv 파이썬으로 `collector run --trigger schedule` 을 실행하는 인자 목록.

    venv/bin/python 은 시스템 파이썬으로 이어지는 심볼릭 링크이므로 resolve 하지 않는다.
    resolve 하면 venv 의 site-packages 가 빠져 실행이 깨진다.
    """
    python = repo_root / "venv" / "bin" / "python"
    return [str(python), "-m", "collector", "run", "--trigger", "schedule"]


def default_server_program_args(repo_root: Path) -> list[str]:
    """저장소의 venv 파이썬으로 `python -m server` 를 실행하는 인자 목록."""
    return [str(repo_root / "venv" / "bin" / "python"), "-m", "server"]


def build_plist(
    label: str,
    program_args: list[str],
    hour: int,
    minute: int,
    log_dir: Path,
    workdir: Path,
    env: dict[str, str],
) -> bytes:
    """launchd plist(XML) 바이트를 만든다.

    Args:
        label: launchd 라벨.
        program_args: 실행할 명령 인자 목록(절대 경로 파이썬 포함).
        hour: 실행 시(0~23).
        minute: 실행 분(0~59).
        log_dir: 표준 출력·오류 로그를 둘 폴더.
        workdir: 실행 작업 폴더(저장소 루트).
        env: 추가로 넣을 환경 변수. PATH 는 항상 들어간다.

    Returns:
        plistlib 로 쓴 XML plist 바이트.
    """
    environment: dict[str, str] = {"PATH": PATH_VALUE, **env}
    out_name, err_name = LOG_FILE_NAMES
    plist: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": program_args,
        "WorkingDirectory": str(workdir),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(log_dir / out_name),
        "StandardErrorPath": str(log_dir / err_name),
        "EnvironmentVariables": environment,
        # 등록 즉시 돌지 않게 한다 — 예약 시각에만 실행.
        "RunAtLoad": False,
    }
    return plistlib.dumps(plist, fmt=plistlib.FMT_XML)


def build_server_plist(log_dir: Path, workdir: Path, env: dict[str, str] | None = None) -> bytes:
    """대시보드 서버(`python -m server`)를 상주시키는 plist 바이트.

    KeepAlive 로 죽으면 다시 띄우고, RunAtLoad 로 등록 즉시 돈다. 시각 예약은 없다.

    Args:
        log_dir: 표준 출력·오류 로그 폴더.
        workdir: 실행 작업 폴더(저장소 루트).
        env: 추가 환경 변수. PATH 는 항상 들어간다.

    Returns:
        XML plist 바이트.
    """
    environment: dict[str, str] = {"PATH": PATH_VALUE, **(env or {})}
    out_name, err_name = SERVER_LOG_FILE_NAMES
    plist: dict[str, Any] = {
        "Label": SERVER_LABEL,
        "ProgramArguments": default_server_program_args(workdir),
        "WorkingDirectory": str(workdir),
        "StandardOutPath": str(log_dir / out_name),
        "StandardErrorPath": str(log_dir / err_name),
        "EnvironmentVariables": environment,
        "KeepAlive": True,
        "RunAtLoad": True,
    }
    return plistlib.dumps(plist, fmt=plistlib.FMT_XML)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점. `print` · `write PATH` (수집) · `print-server` · `write-server PATH` (서버)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("print-server", "write-server"):
        server_data = build_server_plist(default_log_dir(), REPO_ROOT)
        if args[0] == "print-server":
            sys.stdout.buffer.write(server_data)
            return 0
        if len(args) != 2:
            sys.stderr.write("사용법: launchd.py write-server PATH\n")
            return 2
        server_target = Path(args[1])
        server_target.write_bytes(server_data)
        server_target.chmod(0o644)
        return 0
    if not args or args[0] not in ("print", "write"):
        sys.stderr.write(
            "사용법: launchd.py print | write PATH | print-server | write-server PATH\n"
        )
        return 2

    data = build_plist(
        LABEL,
        default_program_args(REPO_ROOT),
        HOUR,
        MINUTE,
        default_log_dir(),
        REPO_ROOT,
        {},
    )

    if args[0] == "print":
        sys.stdout.buffer.write(data)
        return 0

    if len(args) != 2:
        sys.stderr.write("사용법: launchd.py write PATH\n")
        return 2
    target = Path(args[1])
    target.write_bytes(data)
    target.chmod(0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
