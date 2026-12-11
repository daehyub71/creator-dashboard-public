"""check_sites 스크립트 단위 테스트."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_sites  # noqa: E402


def _valid_site() -> dict[str, object]:
    """유효한 site.json 데이터를 만든다."""
    return {
        "id": "youtube",
        "name": "유튜브 스튜디오",
        "category": "channel",
        "kind": "ego",
        "schedule": "daily 10:30",
        "pages": [{"id": "overview", "url": "https://example.com/overview"}],
    }


def _write_site(tmp_path: Path, folder: str, data: object, raw: str | None = None) -> Path:
    """tmp_path 아래 `folder/site.json` 을 쓰고 경로를 돌려준다."""
    site_dir = tmp_path / folder
    site_dir.mkdir(parents=True)
    path = site_dir / "site.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_check_site_valid_returns_no_errors(tmp_path: Path) -> None:
    path = _write_site(tmp_path, "youtube", _valid_site())
    assert check_sites.check_site(path) == []


def test_check_site_reports_invalid_json(tmp_path: Path) -> None:
    path = _write_site(tmp_path, "youtube", None, raw="{not json")
    errors = check_sites.check_site(path)
    assert len(errors) == 1
    assert "JSON" in errors[0]


@pytest.mark.parametrize("key", ["id", "name", "category", "kind", "schedule", "pages"])
def test_check_site_reports_missing_required_key(tmp_path: Path, key: str) -> None:
    data = _valid_site()
    del data[key]
    path = _write_site(tmp_path, "youtube", data)
    errors = check_sites.check_site(path)
    assert any(key in error for error in errors)


def test_check_site_id_must_match_folder_name(tmp_path: Path) -> None:
    data = _valid_site()
    data["id"] = "other"
    path = _write_site(tmp_path, "youtube", data)
    assert any("폴더" in error for error in check_sites.check_site(path))


def test_check_site_rejects_unknown_category(tmp_path: Path) -> None:
    data = _valid_site()
    data["category"] = "news"
    path = _write_site(tmp_path, "youtube", data)
    assert check_sites.check_site(path) != []


def test_check_site_rejects_unknown_kind(tmp_path: Path) -> None:
    data = _valid_site()
    data["kind"] = "web"
    path = _write_site(tmp_path, "youtube", data)
    assert check_sites.check_site(path) != []


def test_check_site_rejects_empty_pages(tmp_path: Path) -> None:
    data = _valid_site()
    data["pages"] = []
    path = _write_site(tmp_path, "youtube", data)
    assert check_sites.check_site(path) != []


def test_check_site_api_allows_empty_pages_with_collect_script(tmp_path: Path) -> None:
    data = _valid_site()
    data["kind"] = "api"
    data["pages"] = []
    path = _write_site(tmp_path, "youtube", data)
    (path.parent / "collect.py").write_text("# stub\n", encoding="utf-8")
    assert check_sites.check_site(path) == []


def test_check_site_api_requires_collect_script(tmp_path: Path) -> None:
    data = _valid_site()
    data["kind"] = "api"
    data["pages"] = []
    path = _write_site(tmp_path, "youtube", data)
    assert any("collect.py" in error for error in check_sites.check_site(path))


def test_check_site_page_requires_id_and_url(tmp_path: Path) -> None:
    data = _valid_site()
    data["pages"] = [{"id": "overview"}]
    path = _write_site(tmp_path, "youtube", data)
    errors = check_sites.check_site(path)
    assert any("url" in error for error in errors)


def test_main_passes_when_sites_dir_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_sites, "ROOT", tmp_path)
    assert check_sites.main() == 0
    assert "사이트 0개" in capsys.readouterr().out


def test_main_fails_on_invalid_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_sites, "ROOT", tmp_path)
    data = _valid_site()
    data["kind"] = "web"
    _write_site(tmp_path / "sites", "youtube", data)
    assert check_sites.main() == 1
