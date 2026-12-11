"""경로 상수와 `.env` 읽기 (PLAN §3).

개인 데이터는 전부 저장소 밖 `~/.cache/creator-dashboard/` 에 둔다(SPEC N1).
테스트는 `Paths.at(tmp_path)` 로 다른 뿌리를 쓴다.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SITES_DIR = REPO_ROOT / "sites"
BROWSER_DIR = REPO_ROOT / "browser"
ENV_PATH = REPO_ROOT / ".env"
DEFAULT_HOME = Path("~/.cache/creator-dashboard").expanduser()
MASK = "***"


@dataclass(frozen=True)
class Paths:
    """저장소 밖 데이터 경로 묶음."""

    home: Path

    @classmethod
    def at(cls, home: Path) -> Paths:
        """주어진 뿌리 아래 경로 묶음을 만든다."""
        return cls(home=home)

    @classmethod
    def default(cls) -> Paths:
        """환경 변수 `CREATOR_DASHBOARD_HOME` 또는 기본 `~/.cache/creator-dashboard`."""
        env = os.environ.get("CREATOR_DASHBOARD_HOME")
        return cls(home=Path(env).expanduser() if env else DEFAULT_HOME)

    @property
    def raw(self) -> Path:
        """날짜별 원본 뿌리: raw/<YYYY-MM-DD>/<site>/."""
        return self.home / "raw"

    @property
    def db(self) -> Path:
        """지표 SQLite 파일."""
        return self.home / "metrics.sqlite3"

    @property
    def secrets(self) -> Path:
        """토큰 · OAuth 클라이언트 (폴더 700, 파일 600)."""
        return self.home / "secrets"

    @property
    def logs(self) -> Path:
        """실행 로그."""
        return self.home / "logs"

    @property
    def site_vars(self) -> Path:
        """사이트 계정 식별자 실제 값 파일: {사이트 id: {변수: 값}} (저장소 밖, SPEC D15)."""
        return self.home / "site_vars.json"


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    """`.env` 를 읽어 키 → 값 사전으로 돌려준다. 파일이 없으면 빈 사전.

    `KEY=VALUE` 줄만 읽고, `#` 주석 · 빈 줄은 건너뛴다. 값 양끝 따옴표는 벗긴다.
    값을 출력하거나 로그에 남기지 않는다(SPEC N2).
    """
    if not path.exists():
        return {}
    env: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key.strip()] = value
    return env


def mask(text: str, secrets: Iterable[str]) -> str:
    """text 안의 비밀값을 `***` 로 바꾼다. 4글자 미만 값은 건드리지 않는다(오탐 방지)."""
    for secret in sorted({s for s in secrets if len(s) >= 4}, key=len, reverse=True):
        text = text.replace(secret, MASK)
    return text


def secret_values(env: Mapping[str, str]) -> list[str]:
    """`.env` 값 전부 — mask() 에 넘길 목록."""
    return [v for v in env.values() if v]
