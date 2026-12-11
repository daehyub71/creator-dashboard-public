"""config 모듈 단위 테스트 — `.env` 읽기 · 비밀값 마스킹 · 경로 묶음."""

from pathlib import Path

import pytest

from collector import config
from collector.config import Paths, load_env, mask, secret_values


def test_load_env_missing_file_returns_empty(tmp_path: Path) -> None:
    assert load_env(tmp_path / "none.env") == {}


def test_load_env_skips_comments_and_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("# 주석\n\nA=1\n   # 들여쓴 주석\n  \nB=2\n", encoding="utf-8")
    assert load_env(path) == {"A": "1", "B": "2"}


def test_load_env_strips_matching_quotes_only(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text('A="quoted"\nB=\'single\'\nC="mismatch\'\nD=""\n', encoding="utf-8")
    assert load_env(path) == {"A": "quoted", "B": "single", "C": "\"mismatch'", "D": ""}


def test_load_env_splits_on_first_equals_and_trims(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("TOKEN =  abc=def  \n", encoding="utf-8")
    assert load_env(path) == {"TOKEN": "abc=def"}


def test_load_env_ignores_lines_without_equals(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("NOT A PAIR\nK=v\n", encoding="utf-8")
    assert load_env(path) == {"K": "v"}


def test_mask_replaces_longest_secret_first() -> None:
    assert mask("x abcdefgh y", ["abcd", "abcdefgh"]) == "x *** y"


def test_mask_ignores_secrets_shorter_than_four() -> None:
    assert mask("abc def", ["abc", ""]) == "abc def"


def test_mask_replaces_every_occurrence() -> None:
    assert mask("tok1234 and tok1234", ["tok1234"]) == "*** and ***"


def test_secret_values_skips_empty_values() -> None:
    assert secret_values({"A": "x1234", "B": ""}) == ["x1234"]


def test_paths_at_derives_all_subpaths(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    assert paths.home == tmp_path
    assert paths.raw == tmp_path / "raw"
    assert paths.db == tmp_path / "metrics.sqlite3"
    assert paths.secrets == tmp_path / "secrets"
    assert paths.logs == tmp_path / "logs"


def test_paths_default_uses_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CREATOR_DASHBOARD_HOME", str(tmp_path / "home"))
    assert Paths.default().home == tmp_path / "home"


def test_paths_default_falls_back_to_cache_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREATOR_DASHBOARD_HOME", raising=False)
    assert Paths.default().home == config.DEFAULT_HOME


def test_paths_site_vars_file_under_home(tmp_path: Path) -> None:
    assert Paths.at(tmp_path).site_vars == tmp_path / "site_vars.json"


def test_paths_default_site_vars_follows_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CREATOR_DASHBOARD_HOME", str(tmp_path / "home"))
    assert Paths.default().site_vars == tmp_path / "home" / "site_vars.json"
