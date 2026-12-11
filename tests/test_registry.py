"""registry 모듈 단위 테스트 — site.json 파싱 · 검증 · 탐색 · 선택."""

import json
from pathlib import Path
from typing import Any

import pytest

from collector.registry import (
    SiteConfigError,
    discover,
    load_site_vars,
    parse_site,
    select,
)
from collector.types import SiteSpec


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """데이터 폴더를 임시 폴더로 돌려 실제 로컬 사이트 변수 파일을 읽지 않게 한다."""
    monkeypatch.setenv("CREATOR_DASHBOARD_HOME", str(tmp_path / "home"))


def _ego_data() -> dict[str, Any]:
    """유효한 ego 사이트 데이터를 만든다."""
    return {
        "id": "youtube",
        "name": "유튜브 스튜디오",
        "category": "channel",
        "kind": "ego",
        "schedule": "daily 10:30",
        "pages": [{"id": "overview", "url": "https://studio.example.com/overview"}],
    }


def _write_site(
    root: Path,
    data: Any,
    folder: str = "youtube",
    *,
    files: tuple[str, ...] = (),
    raw: str | None = None,
) -> Path:
    """`root/folder/site.json` 을 쓰고 경로를 돌려준다. files 는 빈 파일로 만든다."""
    site_dir = root / folder
    site_dir.mkdir(parents=True)
    for name in files:
        (site_dir / name).write_text("# stub\n", encoding="utf-8")
    path = site_dir / "site.json"
    text = raw if raw is not None else json.dumps(data, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")
    return path


def _problems(path: Path) -> tuple[str, ...]:
    """parse_site 가 실패하게 한 뒤 문제 목록을 돌려준다."""
    with pytest.raises(SiteConfigError) as info:
        parse_site(path)
    return info.value.problems


def test_parse_site_reads_ego_site_with_defaults(tmp_path: Path) -> None:
    path = _write_site(tmp_path, _ego_data())
    site = parse_site(path)
    assert isinstance(site, SiteSpec)
    assert site.id == "youtube"
    assert site.name == "유튜브 스튜디오"
    assert site.category == "channel"
    assert site.kind == "ego"
    assert site.schedule == "daily 10:30"
    assert site.dir == path.parent
    assert len(site.pages) == 1
    assert site.pages[0].id == "overview"
    assert site.pages[0].capture == ("text", "snapshot", "screenshot")
    assert site.pages[0].wait_ms == 3000
    assert site.pages[0].download is None
    assert site.login.method == "none"
    assert site.custom_script is None
    assert site.extractor_version == 1
    assert site.gap_ms == 1500
    assert site.limit_s == 180
    assert site.options == {}


def test_parse_site_maps_optional_fields_to_types(tmp_path: Path) -> None:
    data = _ego_data()
    data["pages"] = [
        {
            "id": "p1",
            "url": "https://example.com/a",
            "wait_for": "text=완료",
            "wait_ms": 1000,
            "capture": ["text"],
            "download": {"click": "text=다운로드", "timeout_ms": 5000},
        }
    ]
    data["login"] = {
        "signs": ["accounts.google.com"],
        "method": "form",
        "env_keys": ["USER_ID", "USER_PW"],
    }
    data.update(extractor_version=2, gap_ms=500, limit_s=60, options={"books": ["a"]})
    site = parse_site(_write_site(tmp_path, data))
    page = site.pages[0]
    assert page.capture == ("text",)
    assert page.wait_for == "text=완료"
    assert page.wait_ms == 1000
    assert page.download is not None
    assert page.download.click == "text=다운로드"
    assert page.download.timeout_ms == 5000
    assert site.login.signs == ("accounts.google.com",)
    assert site.login.env_keys == ("USER_ID", "USER_PW")
    assert site.extractor_version == 2
    assert site.gap_ms == 500
    assert site.limit_s == 60
    assert site.options == {"books": ["a"]}


@pytest.mark.parametrize("key", ["id", "name", "category", "kind", "schedule"])
def test_parse_site_reports_missing_required_key(tmp_path: Path, key: str) -> None:
    data = _ego_data()
    del data[key]
    problems = _problems(_write_site(tmp_path, data))
    assert any(f"필수 키 없음: {key}" in problem for problem in problems)


def test_parse_site_rejects_invalid_json(tmp_path: Path) -> None:
    problems = _problems(_write_site(tmp_path, None, raw="{bad json"))
    assert any("JSON" in problem for problem in problems)


def test_parse_site_rejects_non_object_root(tmp_path: Path) -> None:
    assert _problems(_write_site(tmp_path, ["not", "object"]))


def test_parse_site_id_must_match_folder_name(tmp_path: Path) -> None:
    data = _ego_data()
    data["id"] = "other"
    assert any("폴더" in problem for problem in _problems(_write_site(tmp_path, data)))


@pytest.mark.parametrize(("key", "value"), [("category", "news"), ("kind", "web")])
def test_parse_site_rejects_unknown_choice(tmp_path: Path, key: str, value: str) -> None:
    data = _ego_data()
    data[key] = value
    assert any(key in problem for problem in _problems(_write_site(tmp_path, data)))


def test_parse_site_rejects_unknown_top_level_key(tmp_path: Path) -> None:
    data = _ego_data()
    data["color"] = "red"
    assert any("color" in problem for problem in _problems(_write_site(tmp_path, data)))


def test_parse_site_ego_rejects_empty_pages(tmp_path: Path) -> None:
    data = _ego_data()
    data["pages"] = []
    assert any("pages" in problem for problem in _problems(_write_site(tmp_path, data)))


def test_parse_site_ego_rejects_missing_pages(tmp_path: Path) -> None:
    data = _ego_data()
    del data["pages"]
    assert any("pages" in problem for problem in _problems(_write_site(tmp_path, data)))


def test_parse_site_api_allows_empty_pages_with_collect_script(tmp_path: Path) -> None:
    data = _ego_data()
    data.update(kind="api", pages=[])
    site = parse_site(_write_site(tmp_path, data, files=("collect.py",)))
    assert site.kind == "api"
    assert site.pages == ()


def test_parse_site_api_requires_collect_script(tmp_path: Path) -> None:
    data = _ego_data()
    data["kind"] = "api"
    assert any("collect.py" in problem for problem in _problems(_write_site(tmp_path, data)))


@pytest.mark.parametrize(
    ("page", "fragment"),
    [
        ({"id": "Bad-ID", "url": "https://example.com"}, "id"),
        ({"id": "ok", "url": "ftp://example.com"}, "url"),
        ({"id": "ok"}, "url"),
        ({"url": "https://example.com"}, "id"),
        ({"id": "ok", "url": "https://example.com", "capture": ["video"]}, "capture"),
    ],
)
def test_parse_site_rejects_bad_page(tmp_path: Path, page: dict[str, Any], fragment: str) -> None:
    data = _ego_data()
    data["pages"] = [page]
    problems = _problems(_write_site(tmp_path, data))
    assert any(fragment in problem for problem in problems)


def test_parse_site_accepts_chart_capture_and_default_excludes_it(tmp_path: Path) -> None:
    """chart 는 명시한 쪽에서만 켜진다. 적지 않은 쪽의 기본값은 예전과 같은 세 종류."""
    data = _ego_data()
    data["pages"] = [
        {"id": "a", "url": "https://example.com/a", "capture": ["text", "chart"]},
        {"id": "b", "url": "https://example.com/b"},
    ]
    site = parse_site(_write_site(tmp_path, data))
    assert site.pages[0].capture == ("text", "chart")
    assert site.pages[1].capture == ("text", "snapshot", "screenshot")


def test_parse_site_rejects_duplicate_page_ids(tmp_path: Path) -> None:
    data = _ego_data()
    data["pages"] = [
        {"id": "a", "url": "https://example.com/8"},
        {"id": "a", "url": "https://example.com/4"},
    ]
    assert any("중복" in problem for problem in _problems(_write_site(tmp_path, data)))


def test_parse_site_rejects_unknown_login_method(tmp_path: Path) -> None:
    data = _ego_data()
    data["login"] = {"method": "apple"}
    assert any("login.method" in p for p in _problems(_write_site(tmp_path, data)))


def test_parse_site_form_login_requires_env_keys(tmp_path: Path) -> None:
    data = _ego_data()
    data["login"] = {"method": "form", "env_keys": []}
    assert any("env_keys" in p for p in _problems(_write_site(tmp_path, data)))


def test_parse_site_custom_script_must_exist(tmp_path: Path) -> None:
    data = _ego_data()
    data["custom_script"] = "custom.mjs"
    assert any("custom_script" in p for p in _problems(_write_site(tmp_path, data)))


def test_parse_site_accepts_existing_custom_script(tmp_path: Path) -> None:
    data = _ego_data()
    data["custom_script"] = "custom.mjs"
    site = parse_site(_write_site(tmp_path, data, files=("custom.mjs",)))
    assert site.custom_script == "custom.mjs"


def test_parse_site_rejects_options_that_are_not_object(tmp_path: Path) -> None:
    data = _ego_data()
    data["options"] = ["a"]
    assert any("options" in p for p in _problems(_write_site(tmp_path, data)))


def test_parse_site_reports_all_problems_at_once(tmp_path: Path) -> None:
    data = _ego_data()
    data.update(category="news", kind="web", pages=[{"id": "A", "url": "x"}])
    path = _write_site(tmp_path, data)
    with pytest.raises(SiteConfigError) as info:
        parse_site(path)
    assert len(info.value.problems) >= 3
    assert "youtube" in str(info.value)


def test_discover_missing_dir_returns_empty(tmp_path: Path) -> None:
    assert discover(tmp_path / "missing") == []


def test_discover_sorts_by_id_and_skips_private_folders(tmp_path: Path) -> None:
    _write_site(tmp_path, {**_ego_data(), "id": "zeta"}, folder="zeta")
    _write_site(tmp_path, {**_ego_data(), "id": "alpha"}, folder="alpha")
    _write_site(tmp_path, None, folder="_draft", raw="{bad json")
    _write_site(tmp_path, None, folder=".hidden", raw="{bad json")
    (tmp_path / "nosite").mkdir()
    (tmp_path / "README.md").write_text("# readme\n", encoding="utf-8")
    assert [site.id for site in discover(tmp_path)] == ["alpha", "zeta"]


def test_discover_names_bad_sites(tmp_path: Path) -> None:
    _write_site(tmp_path, {**_ego_data(), "id": "good"}, folder="good")
    _write_site(tmp_path, {**_ego_data(), "id": "bad", "kind": "web"}, folder="bad")
    with pytest.raises(SiteConfigError, match="bad"):
        discover(tmp_path)


def _sites(*ids: str) -> list[SiteSpec]:
    """id 만 다른 최소 사이트 목록을 만든다."""
    return [
        SiteSpec(
            id=site_id,
            name=site_id,
            category="channel",
            kind="ego",
            schedule="daily",
            dir=Path(site_id),
        )
        for site_id in ids
    ]


def test_select_none_returns_all_sites() -> None:
    assert [s.id for s in select(_sites("a", "b"), None)] == ["a", "b"]


def test_select_keeps_requested_order() -> None:
    assert [s.id for s in select(_sites("a", "b"), ["b", "a"])] == ["b", "a"]


def test_select_unknown_id_raises() -> None:
    with pytest.raises(SiteConfigError, match="nope"):
        select(_sites("a", "b"), ["a", "nope"])


def test_parse_site_login_accepts_button_account_start_url(tmp_path: Path) -> None:
    data = _ego_data()
    data["login"] = {
        "signs": ["accounts.google.com"],
        "method": "google_button",
        "button": "text=구글 로그인",
        "account": "text=user@example.com",
        "start_url": "https://example.com/login",
    }
    login = parse_site(_write_site(tmp_path, data)).login
    assert login.button == "text=구글 로그인"
    assert login.account == "text=user@example.com"
    assert login.start_url == "https://example.com/login"


def test_parse_site_login_new_fields_default_to_none(tmp_path: Path) -> None:
    data = _ego_data()
    data["login"] = {"method": "google_button"}
    login = parse_site(_write_site(tmp_path, data)).login
    assert (login.button, login.account, login.start_url) == (None, None, None)


@pytest.mark.parametrize("key", ["button", "account"])
def test_parse_site_login_rejects_non_string_or_empty_selector(tmp_path: Path, key: str) -> None:
    data = _ego_data()
    for index, value in enumerate([5, "  "]):
        data["login"] = {"method": "google_button", key: value}
        path = _write_site(tmp_path / str(index), data)
        assert any(f"login.{key}" in p for p in _problems(path))


def test_parse_site_login_rejects_non_http_start_url(tmp_path: Path) -> None:
    data = _ego_data()
    data["login"] = {"method": "google_button", "start_url": "ftp://example.com/login"}
    assert any("start_url" in p for p in _problems(_write_site(tmp_path, data)))


def _var_data(url: str = "https://studio.example.com/{handle}") -> dict[str, Any]:
    """변수를 쓰는 ego 사이트 데이터 — vars 의 예시 값은 example_handle."""
    data = _ego_data()
    data["vars"] = {"handle": "example_handle"}
    data["pages"] = [{"id": "overview", "url": url}]
    data["options"] = {"handle": "{handle}", "note": "중괄호 {그대로} 남김"}
    return data


def test_parse_site_fills_example_vars_into_all_strings(tmp_path: Path) -> None:
    site = parse_site(_write_site(tmp_path, _var_data()))
    assert site.pages[0].url == "https://studio.example.com/example_handle"
    assert site.options == {"handle": "example_handle", "note": "중괄호 {그대로} 남김"}


def test_parse_site_local_vars_override_example_values(tmp_path: Path) -> None:
    site = parse_site(
        _write_site(tmp_path, _var_data()), local_vars={"handle": "local-handle"}
    )
    assert site.pages[0].url == "https://studio.example.com/local-handle"
    assert site.options["handle"] == "local-handle"


def test_parse_site_reports_undefined_placeholder(tmp_path: Path) -> None:
    problems = _problems(_write_site(tmp_path, _var_data(url="https://x.example.com/{nope}")))
    assert "정의 안 된 변수: {nope}" in problems


def test_parse_site_rejects_non_string_vars(tmp_path: Path) -> None:
    data = _var_data()
    data["vars"] = {"handle": 40158}
    problems = _problems(_write_site(tmp_path, data))
    assert any("vars 는" in problem for problem in problems)


def test_parse_site_without_vars_keeps_strings_unchanged(tmp_path: Path) -> None:
    site = parse_site(_write_site(tmp_path, _ego_data()))
    assert site.pages[0].url == "https://studio.example.com/overview"


def test_load_site_vars_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_site_vars(tmp_path / "none.json") == {}


def test_load_site_vars_reads_nested_mapping(tmp_path: Path) -> None:
    path = tmp_path / "site_vars.json"
    path.write_text(json.dumps({"demo": {"handle": "dummy-h"}}), encoding="utf-8")
    assert load_site_vars(path) == {"demo": {"handle": "dummy-h"}}


@pytest.mark.parametrize(
    "text",
    [
        '{"demo": "dummy-secret"}',
        '["dummy-secret"]',
        '{"demo": {"handle": 8, "x": "dummy-secret"}}',
        '{"dummy-secret": ',
    ],
)
def test_load_site_vars_rejects_bad_shape_without_values(tmp_path: Path, text: str) -> None:
    path = tmp_path / "site_vars.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SiteConfigError) as info:
        load_site_vars(path)
    assert "dummy-secret" not in str(info.value)


def test_discover_applies_local_vars_per_site(tmp_path: Path) -> None:
    sites_dir = tmp_path / "sites"
    _write_site(sites_dir, _var_data(), folder="youtube")
    vars_file = tmp_path / "site_vars.json"
    vars_file.write_text(json.dumps({"youtube": {"handle": "local-h"}}), encoding="utf-8")
    site = discover(sites_dir, site_vars_file=vars_file)[0]
    assert site.pages[0].url == "https://studio.example.com/local-h"

