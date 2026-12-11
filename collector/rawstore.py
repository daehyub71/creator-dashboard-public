"""원본 저장소 — 날짜별 · 사이트별 폴더와 매니페스트 (PLAN §3.2, SPEC D9).

레이아웃: `<paths.raw>/<YYYY-MM-DD>/<site>/`. 폴더는 소유자만 쓸 수 있게 0o700 으로 만든다.

매니페스트 `manifest.json` 은 runner 가 쓴다. 스키마:
{
  "site": 사이트 id,
  "obs_date": "YYYY-MM-DD",
  "kind": "ego" | "api",
  "started_at": ISO 문자열,
  "finished_at": ISO 문자열,
  "status": SiteStatus 값,
  "pages": [PageResult 필드(id, status, final_url, files, error, ms)],
  "api": [{"name", "url", "status", "file"}],
  "extractor_version": 정수
}

원본 파일(텍스트 · 스냅샷 · 스크린샷 · 내려받은 파일)은 지우지 않는다.
예외는 스크린샷(*.png)뿐이며, 보관 기간(기본 30일)이 지나면 `prune_screenshots` 가 지운다.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from collector.config import Paths
from collector.types import RawBundle

MANIFEST_NAME = "manifest.json"
PRIVATE_DIR_MODE = 0o700
SITE_PATTERN = re.compile(r"^[a-z0-9_]+$")
DAY_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ensure_private_dir(path: Path) -> None:
    """폴더가 없으면 만든다(권한 0o700). 빠진 상위 폴더도 같은 권한으로 만든다.

    Args:
        path: 만들 폴더 경로.
    """
    if path.is_dir():
        return
    ensure_private_dir(path.parent)
    path.mkdir(mode=PRIVATE_DIR_MODE, exist_ok=True)


def _check_site(site: str) -> None:
    """사이트 id 형식을 확인한다. 경로를 벗어나는 이름을 막는다."""
    if not SITE_PATTERN.match(site):
        raise ValueError(f"사이트 id 형식이 아님: {site}")


def _parse_day(name: str) -> date | None:
    """`YYYY-MM-DD` 폴더 이름이면 날짜로, 아니면 None."""
    if not DAY_PATTERN.match(name):
        return None
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None


def site_dir(paths: Paths, day: date, site: str, *, create: bool = True) -> Path:
    """날짜 · 사이트 폴더 경로를 돌려준다.

    Args:
        paths: 경로 묶음.
        day: 관측일.
        site: 사이트 id.
        create: True 면 폴더(0o700)를 만든다.

    Returns:
        `<paths.raw>/<day>/<site>` 경로.

    Raises:
        ValueError: 사이트 id 형식이 아닐 때.
    """
    _check_site(site)
    folder = paths.raw / day.isoformat() / site
    if create:
        ensure_private_dir(paths.home)
        os.chmod(paths.home, PRIVATE_DIR_MODE)
        ensure_private_dir(folder)
    return folder


def write_manifest(folder: Path, manifest: Mapping[str, Any]) -> Path:
    """매니페스트를 임시 파일에 쓴 뒤 원자적으로 바꿔 놓는다.

    Args:
        folder: 사이트 날짜 폴더.
        manifest: 매니페스트 내용. JSON 으로 바꿀 수 있는 값이어야 한다.

    Returns:
        기록한 `manifest.json` 경로.

    Raises:
        OSError: 쓰기나 교체에 실패했을 때. 임시 파일은 지운다.
    """
    ensure_private_dir(folder)
    target = folder / MANIFEST_NAME
    tmp = folder / f"{MANIFEST_NAME}.tmp"
    tmp.write_text(json.dumps(dict(manifest), ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return target


def read_bundle(paths: Paths, day: date, site: str) -> RawBundle:
    """하루 · 사이트 하나의 원본 묶음을 읽는다.

    Args:
        paths: 경로 묶음.
        day: 관측일.
        site: 사이트 id.

    Returns:
        매니페스트를 담은 묶음.

    Raises:
        FileNotFoundError: 매니페스트가 없을 때.
        ValueError: 매니페스트가 객체가 아닐 때.
    """
    folder = site_dir(paths, day, site, create=False)
    target = folder / MANIFEST_NAME
    if not target.is_file():
        raise FileNotFoundError(f"매니페스트 없음: {target}")
    manifest = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"매니페스트가 객체가 아님: {target}")
    return RawBundle(site=site, obs_date=day, dir=folder, manifest=manifest)


def list_days(paths: Paths, site: str) -> list[date]:
    """해당 사이트 매니페스트가 있는 날짜를 오름차순으로 돌려준다.

    Args:
        paths: 경로 묶음.
        site: 사이트 id.

    Returns:
        날짜 목록. 원본 폴더가 없으면 빈 목록.
    """
    _check_site(site)
    if not paths.raw.is_dir():
        return []
    days: list[date] = []
    for child in paths.raw.iterdir():
        day = _parse_day(child.name)
        if day is not None and (child / site / MANIFEST_NAME).is_file():
            days.append(day)
    return sorted(days)


def prune_screenshots(paths: Paths, today: date, keep_days: int = 30) -> int:
    """보관 기간이 지난 날짜 폴더의 스크린샷(*.png)만 지운다.

    `today - keep_days` 보다 이른 날짜 폴더만 본다. 날짜 형식이 아닌 폴더와
    다른 종류 파일(텍스트 · 매니페스트 · 내려받은 파일)은 건드리지 않는다.

    Args:
        paths: 경로 묶음.
        today: 기준일.
        keep_days: 스크린샷을 남겨 둘 일수.

    Returns:
        지운 파일 수.

    Raises:
        ValueError: keep_days 가 음수일 때.
    """
    if keep_days < 0:
        raise ValueError("keep_days 는 0 이상이어야 함")
    if not paths.raw.is_dir():
        return 0
    cutoff = today - timedelta(days=keep_days)
    deleted = 0
    for child in paths.raw.iterdir():
        day = _parse_day(child.name)
        if day is None or day >= cutoff or not child.is_dir() or child.is_symlink():
            continue
        for shot in child.rglob("*.png"):
            if shot.is_file() and not shot.is_symlink():
                shot.unlink()
                deleted += 1
    return deleted
