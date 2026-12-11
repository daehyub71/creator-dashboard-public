"""rawstore 모듈 단위 테스트 — 날짜 폴더 · 매니페스트 · 스크린샷 정리."""

import json
import os
import stat
from datetime import date, timedelta
from pathlib import Path

import pytest

from collector import rawstore
from collector.config import Paths
from collector.types import RawBundle

DAY = date(2026, 12, 10)


def test_site_dir_creates_private_folders(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    folder = rawstore.site_dir(paths, DAY, "youtube")
    assert folder == tmp_path / "raw" / "2026-12-10" / "youtube"
    assert folder.is_dir()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(folder.parent.stat().st_mode) == 0o700


def test_site_dir_without_create_leaves_disk_untouched(tmp_path: Path) -> None:
    folder = rawstore.site_dir(Paths.at(tmp_path), DAY, "youtube", create=False)
    assert not folder.exists()


def test_site_dir_rejects_unsafe_site_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        rawstore.site_dir(Paths.at(tmp_path), DAY, "../etc")


def test_write_manifest_writes_utf8_indented_json(tmp_path: Path) -> None:
    folder = rawstore.site_dir(Paths.at(tmp_path), DAY, "youtube")
    manifest = {"site": "youtube", "note": "구독자 수"}
    path = rawstore.write_manifest(folder, manifest)
    assert path == folder / "manifest.json"
    text = path.read_text(encoding="utf-8")
    assert "구독자 수" in text
    assert text.startswith('{\n  "site"')
    assert json.loads(text) == manifest
    assert not (folder / "manifest.json.tmp").exists()


def test_write_manifest_keeps_old_file_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = rawstore.site_dir(Paths.at(tmp_path), DAY, "youtube")
    rawstore.write_manifest(folder, {"status": "ok"})

    def _fail(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _fail)
    with pytest.raises(OSError):
        rawstore.write_manifest(folder, {"status": "error"})
    monkeypatch.undo()
    assert json.loads((folder / "manifest.json").read_text(encoding="utf-8")) == {"status": "ok"}
    assert not (folder / "manifest.json.tmp").exists()


def test_read_bundle_returns_bundle(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    folder = rawstore.site_dir(paths, DAY, "youtube")
    rawstore.write_manifest(folder, {"site": "youtube", "status": "ok"})
    bundle = rawstore.read_bundle(paths, DAY, "youtube")
    assert isinstance(bundle, RawBundle)
    assert bundle.site == "youtube"
    assert bundle.obs_date == DAY
    assert bundle.dir == folder
    assert bundle.manifest["status"] == "ok"


def test_read_bundle_without_manifest_raises(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    rawstore.site_dir(paths, DAY, "youtube")
    with pytest.raises(FileNotFoundError):
        rawstore.read_bundle(paths, DAY, "youtube")


def test_list_days_returns_only_days_with_manifest_sorted(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    for day in (date(2026, 12, 10), date(2026, 12, 8)):
        rawstore.write_manifest(rawstore.site_dir(paths, day, "youtube"), {"site": "youtube"})
    rawstore.site_dir(paths, date(2026, 12, 9), "youtube")  # 매니페스트 없는 날
    rawstore.write_manifest(rawstore.site_dir(paths, DAY, "instagram"), {"site": "instagram"})
    (paths.raw / "backup" / "youtube").mkdir(parents=True)  # 날짜가 아닌 폴더
    (paths.raw / "backup" / "youtube" / "manifest.json").write_text("{}", encoding="utf-8")
    assert rawstore.list_days(paths, "youtube") == [date(2026, 12, 8), date(2026, 12, 10)]


def test_list_days_empty_without_raw_dir(tmp_path: Path) -> None:
    assert rawstore.list_days(Paths.at(tmp_path), "youtube") == []


def test_prune_screenshots_deletes_old_png_only(tmp_path: Path) -> None:
    paths = Paths.at(tmp_path)
    today = date(2026, 12, 10)
    old = today - timedelta(days=31)
    edge = today - timedelta(days=30)

    old_folder = rawstore.site_dir(paths, old, "youtube")
    old_png = old_folder / "overview.png"
    old_png.write_bytes(b"png")
    old_text = old_folder / "overview.text.txt"
    old_text.write_text("본문", encoding="utf-8")
    old_zip = old_folder / "report.zip"
    old_zip.write_bytes(b"zip")
    old_manifest = rawstore.write_manifest(old_folder, {"site": "youtube"})

    edge_png = rawstore.site_dir(paths, edge, "youtube") / "edge.png"
    edge_png.write_bytes(b"png")
    today_png = rawstore.site_dir(paths, today, "youtube") / "today.png"
    today_png.write_bytes(b"png")
    (paths.raw / "backup").mkdir(parents=True)
    backup_png = paths.raw / "backup" / "keep.png"
    backup_png.write_bytes(b"png")

    assert rawstore.prune_screenshots(paths, today) == 1
    assert not old_png.exists()
    assert old_text.exists()
    assert old_zip.exists()
    assert old_manifest.exists()
    assert edge_png.exists()
    assert today_png.exists()
    assert backup_png.exists()


def test_prune_screenshots_without_raw_dir_returns_zero(tmp_path: Path) -> None:
    assert rawstore.prune_screenshots(Paths.at(tmp_path), date(2026, 12, 10)) == 0


def test_site_dir_tightens_home_mode_when_creating(tmp_path: Path) -> None:
    """raw 폴더를 만들 때 상위 뿌리(paths.home)도 0o700 으로 맞춘다."""
    home = tmp_path / "home"
    home.mkdir()
    home.chmod(0o755)
    rawstore.site_dir(Paths.at(home), DAY, "youtube")
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
