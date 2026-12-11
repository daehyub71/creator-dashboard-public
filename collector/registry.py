"""사이트 설정 읽기와 검증 — `sites/<id>/site.json` (PLAN §3.1).

사이트 플러그인은 폴더 하나다. 이 모듈은 JSON 을 `collector.types` 의 자료형으로 바꾸고,
잘못된 설정은 한 사이트의 문제 전부를 담아 `SiteConfigError` 로 알린다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

from collector.config import SITES_DIR, Paths
from collector.types import (
    CaptureKind,
    Category,
    DownloadSpec,
    Kind,
    LoginMethod,
    LoginSpec,
    PageSpec,
    SiteSpec,
)

SITE_FILE = "site.json"
API_SCRIPT = "collect.py"
REQUIRED_KEYS: tuple[str, ...] = ("id", "name", "category", "kind", "schedule")
OPTIONAL_KEYS: tuple[str, ...] = (
    "pages",
    "login",
    "custom_script",
    "extractor_version",
    "gap_ms",
    "limit_s",
    "options",
)
CATEGORIES: tuple[str, ...] = ("channel", "sales", "life")
KINDS: tuple[str, ...] = ("ego", "api")
CAPTURE_KINDS: tuple[str, ...] = ("text", "snapshot", "screenshot", "chart")
# capture 를 안 적은 쪽의 기본값 — chart 는 Chart.js 가 있는 쪽에서만 켠다(기존 사이트 동작 유지)
DEFAULT_CAPTURE: tuple[str, ...] = ("text", "snapshot", "screenshot")
LOGIN_METHODS: tuple[str, ...] = ("none", "google_button", "naver_button", "form")
PAGE_ID_PATTERN = re.compile(r"^[a-z0-9_]+$")
# 계정 식별자 변수 자리: 「{이름}」. 이 모양이 아닌 중괄호는 건드리지 않는다.
PLACEHOLDER_PATTERN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
SITE_VARS_KEY = "vars"
DEFAULT_WAIT_MS = 3_000
DEFAULT_DOWNLOAD_TIMEOUT_MS = 30_000
DEFAULT_GAP_MS = 1_500
DEFAULT_LIMIT_S = 180


class SiteConfigError(ValueError):
    """사이트 설정 오류. 문제 목록 전부를 `problems` 에 담는다."""

    def __init__(self, message: str, problems: Sequence[str] = ()) -> None:
        """오류 메시지와 문제 목록을 받는다. 목록이 없으면 메시지 하나를 문제로 본다."""
        super().__init__(message)
        self.problems: tuple[str, ...] = tuple(problems) or (message,)


def _error(folder: str, problems: list[str]) -> SiteConfigError:
    """사이트 폴더 이름과 문제 목록으로 오류를 만든다."""
    return SiteConfigError(f"{folder}: {'; '.join(problems)}", problems)


def _get_str(data: dict[str, Any], key: str, problems: list[str]) -> str:
    """비어 있지 않은 문자열 값을 읽는다. 잘못되면 문제를 적고 빈 문자열을 돌려준다."""
    value = data.get(key)
    if isinstance(value, str) and value.strip():
        return value
    if key in data:
        problems.append(f"{key} 는 비어 있지 않은 문자열이어야 함")
    return ""


def _get_choice(
    data: dict[str, Any], key: str, allowed: tuple[str, ...], problems: list[str]
) -> str:
    """허용 목록 안의 문자열 값을 읽는다."""
    value = _get_str(data, key, problems)
    if value and value not in allowed:
        problems.append(f"{key} 값이 허용 목록에 없음: {value}")
    return value


def _get_int(data: dict[str, Any], key: str, default: int, problems: list[str]) -> int:
    """정수 값을 읽는다. 없으면 기본값, 정수가 아니면 문제를 적는다."""
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        problems.append(f"{key} 는 정수여야 함")
        return default
    return value


def _get_optional_str(data: dict[str, Any], key: str, problems: list[str]) -> str | None:
    """없으면 None, 있으면 비어 있지 않은 문자열. 잘못되면 문제를 적고 None 을 돌려준다."""
    if key not in data:
        return None
    value = data[key]
    if isinstance(value, str) and value.strip():
        return value
    problems.append(f"login.{key} 는 비어 있지 않은 문자열이어야 함")
    return None


def _get_str_list(raw: Any, where: str, problems: list[str]) -> list[str]:
    """문자열 목록을 읽는다. 목록이 아니거나 문자열이 아닌 항목이 있으면 문제를 적는다."""
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        problems.append(f"{where} 는 문자열 목록이어야 함")
        return []
    return list(raw)


def _parse_download(raw: Any, where: str, problems: list[str]) -> DownloadSpec | None:
    """내려받기 설정을 읽는다. 없으면 None."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("click"), str):
        problems.append(f"{where} 는 click 이 있는 객체여야 함")
        return None
    timeout = _get_int(raw, "timeout_ms", DEFAULT_DOWNLOAD_TIMEOUT_MS, problems)
    return DownloadSpec(click=raw["click"], timeout_ms=timeout)


def _parse_page(raw: Any, index: int, problems: list[str]) -> PageSpec | None:
    """쪽 하나를 읽는다. 문제가 있으면 적고 None 을 돌려준다."""
    where = f"pages[{index}]"
    if not isinstance(raw, dict):
        problems.append(f"{where} 가 객체가 아님")
        return None

    page_id = raw.get("id")
    url = raw.get("url")
    before = len(problems)
    if not isinstance(page_id, str):
        problems.append(f"{where} 의 id 없음 또는 문자열 아님")
    elif not PAGE_ID_PATTERN.match(page_id):
        problems.append(f"{where} 의 id 형식 오류(소문자 · 숫자 · _): {page_id}")
    if not isinstance(url, str):
        problems.append(f"{where} 의 url 없음 또는 문자열 아님")
    elif urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        problems.append(f"{where} 의 url 은 http/https 여야 함")

    wait_for = raw.get("wait_for")
    if wait_for is not None and not isinstance(wait_for, str):
        problems.append(f"{where} 의 wait_for 는 문자열이어야 함")
        wait_for = None
    wait_ms = _get_int(raw, "wait_ms", DEFAULT_WAIT_MS, problems)

    captures = raw.get("capture", list(DEFAULT_CAPTURE))
    if not isinstance(captures, list):
        problems.append(f"{where} 의 capture 는 목록이어야 함")
        captures = list(DEFAULT_CAPTURE)
    for capture in captures:
        if capture not in CAPTURE_KINDS:
            problems.append(f"{where} 의 capture 값 오류: {capture}")

    download = _parse_download(raw.get("download"), f"{where}.download", problems)
    if len(problems) != before or not isinstance(page_id, str) or not isinstance(url, str):
        return None
    return PageSpec(
        id=page_id,
        url=url,
        wait_for=wait_for,
        wait_ms=wait_ms,
        capture=cast(tuple[CaptureKind, ...], tuple(captures)),
        download=download,
    )


def _parse_pages(raw: Any, kind: str, problems: list[str]) -> tuple[PageSpec, ...]:
    """pages 목록을 읽는다. ego 는 비어 있으면 안 되고, api 는 비어 있어도 된다."""
    if not isinstance(raw, list):
        problems.append("pages 는 목록이어야 함")
        return ()
    if not raw and kind == "ego":
        problems.append("ego 사이트는 pages 가 비어 있으면 안 됨")

    pages: list[PageSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        page = _parse_page(item, index, problems)
        if page is None:
            continue
        if page.id in seen:
            problems.append(f"pages 의 id 중복: {page.id}")
        seen.add(page.id)
        pages.append(page)
    return tuple(pages)


def _parse_login(raw: Any, problems: list[str]) -> LoginSpec:
    """로그인 설정을 읽는다. 없으면 기본값(로그인 없음)."""
    if raw is None:
        return LoginSpec()
    if not isinstance(raw, dict):
        problems.append("login 은 객체여야 함")
        return LoginSpec()

    method: Any = raw.get("method", "none")
    if method not in LOGIN_METHODS:
        problems.append(f"login.method 값이 허용 목록에 없음: {method}")
        method = "none"
    signs = _get_str_list(raw.get("signs", []), "login.signs", problems)
    env_keys = _get_str_list(raw.get("env_keys", []), "login.env_keys", problems)
    if method == "form" and not env_keys:
        problems.append("login.method 가 form 이면 env_keys 가 필요함")
    button = _get_optional_str(raw, "button", problems)
    account = _get_optional_str(raw, "account", problems)
    start_url = _get_optional_str(raw, "start_url", problems)
    if start_url is not None and (
        urlparse(start_url).scheme not in ("http", "https") or not urlparse(start_url).netloc
    ):
        problems.append("login.start_url 은 http/https 주소여야 함")
        start_url = None
    return LoginSpec(
        signs=tuple(signs),
        method=cast(LoginMethod, method),
        env_keys=tuple(env_keys),
        button=button,
        account=account,
        start_url=start_url,
    )


def load_site_vars(path: Path) -> dict[str, dict[str, str]]:
    """로컬 사이트 변수 파일(`site_vars.json`)을 읽는다. 파일이 없으면 빈 사전.

    값은 오류 메시지에 넣지 않는다(실제 계정 식별자).

    Args:
        path: 로컬 파일 경로 — 보통 `Paths.default().site_vars`.

    Returns:
        {사이트 id: {변수 이름: 실제 값}}.

    Raises:
        SiteConfigError: 파일이 JSON 이 아니거나 모양({사이트: {변수: 문자열}})이 다를 때.
    """
    if not path.is_file():
        return {}
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SiteConfigError("로컬 site_vars.json 을 JSON 으로 읽지 못함") from exc
    shape_ok = isinstance(data, dict) and all(
        isinstance(values, dict) and all(isinstance(v, str) for v in values.values())
        for values in data.values()
    )
    if not shape_ok:
        raise SiteConfigError("로컬 site_vars.json 은 {사이트: {변수: 문자열}} 모양이어야 함")
    result: dict[str, dict[str, str]] = data
    return result


def _fill(node: Any, values: Mapping[str, str], missing: set[str]) -> Any:
    """JSON 값 안의 모든 문자열에서 「{이름}」을 바꾼다. 키 이름은 바꾸지 않는다.

    정의 안 된 이름은 `missing` 에 모아 두고 그대로 남긴다.
    """
    if isinstance(node, str):

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in values:
                return values[name]
            missing.add(name)
            return match.group(0)

        text: str = PLACEHOLDER_PATTERN.sub(replace, node)
        return text
    if isinstance(node, dict):
        return {key: _fill(value, values, missing) for key, value in node.items()}
    if isinstance(node, list):
        return [_fill(item, values, missing) for item in node]
    return node


def parse_site(path: Path, local_vars: Mapping[str, str] | None = None) -> SiteSpec:
    """`sites/<id>/site.json` 을 읽어 `SiteSpec` 으로 바꾼다.

    변수 값은 site.json 의 `vars`(예시 값)에 로컬 값(`local_vars`)을 덮어쓴 것이다.
    `local_vars` 가 없으면 예시 값으로만 읽는다(검사 스크립트 · 저장소 검증).

    Args:
        path: site.json 경로. 상위 폴더 이름이 사이트 id 여야 한다.
        local_vars: 이 사이트의 로컬 실제 값 사전. 없으면 None.

    Returns:
        검증을 통과한 사이트 설정.

    Raises:
        SiteConfigError: JSON 파싱 실패나 설정 문제가 하나라도 있을 때. `problems` 에 전부 담긴다.
    """
    folder = path.parent.name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _error(folder, [f"JSON 파싱 실패: {exc}"]) from exc
    if not isinstance(data, dict):
        raise _error(folder, ["최상위가 객체(JSON object)가 아님"])

    problems: list[str] = []
    raw_vars = data.get(SITE_VARS_KEY, {})
    if not isinstance(raw_vars, dict) or not all(isinstance(v, str) for v in raw_vars.values()):
        problems.append("vars 는 {이름: 문자열} 객체여야 함")
        raw_vars = {}
    values = {**raw_vars, **(local_vars or {})}
    missing: set[str] = set()
    body = {key: value for key, value in data.items() if key != SITE_VARS_KEY}
    data = _fill(body, values, missing)
    for name in sorted(missing):
        problems.append(f"정의 안 된 변수: {{{name}}}")

    for key in REQUIRED_KEYS:
        if key not in data:
            problems.append(f"필수 키 없음: {key}")
    for key in data:
        if key not in REQUIRED_KEYS and key not in OPTIONAL_KEYS:
            problems.append(f"알 수 없는 키: {key}")

    site_id = _get_str(data, "id", problems)
    if site_id and site_id != folder:
        problems.append(f"id({site_id})가 폴더 이름({folder})과 다름")
    name = _get_str(data, "name", problems)
    schedule = _get_str(data, "schedule", problems)
    category = _get_choice(data, "category", CATEGORIES, problems)
    kind = _get_choice(data, "kind", KINDS, problems)

    pages = _parse_pages(data.get("pages", []), kind, problems)
    login = _parse_login(data.get("login"), problems)

    custom_script = data.get("custom_script")
    if custom_script is not None:
        if (
            not isinstance(custom_script, str)
            or Path(custom_script).name != custom_script
            or not (path.parent / custom_script).is_file()
        ):
            problems.append(f"custom_script 파일 없음 또는 잘못된 이름: {custom_script}")
            custom_script = None

    if kind == "api" and not (path.parent / API_SCRIPT).is_file():
        problems.append(f"kind 가 api 이면 {API_SCRIPT} 가 필요함")

    extractor_version = _get_int(data, "extractor_version", 1, problems)
    gap_ms = _get_int(data, "gap_ms", DEFAULT_GAP_MS, problems)
    limit_s = _get_int(data, "limit_s", DEFAULT_LIMIT_S, problems)
    options = data.get("options", {})
    if not isinstance(options, dict):
        problems.append("options 는 객체여야 함")
        options = {}

    if problems:
        raise _error(folder, problems)
    return SiteSpec(
        id=site_id,
        name=name,
        category=cast(Category, category),
        kind=cast(Kind, kind),
        schedule=schedule,
        dir=path.parent,
        pages=pages,
        login=login,
        custom_script=custom_script,
        extractor_version=extractor_version,
        gap_ms=gap_ms,
        limit_s=limit_s,
        options=options,
    )


def discover(
    sites_dir: Path = SITES_DIR, site_vars_file: Path | None = None
) -> list[SiteSpec]:
    """`sites/*/site.json` 을 전부 읽어 id 순으로 돌려준다.

    `_` 나 `.` 으로 시작하는 폴더와 site.json 이 없는 폴더는 건너뛴다.
    폴더가 없으면 빈 목록. 계정 식별자 변수는 로컬 사이트 변수 파일의 값으로 채운다.

    Args:
        sites_dir: 사이트 폴더 뿌리. 기본값은 저장소의 `sites/`.
        site_vars_file: 로컬 사이트 변수 파일. None 이면 `Paths.default().site_vars`.

    Returns:
        id 순으로 정렬된 사이트 목록.

    Raises:
        SiteConfigError: 잘못된 사이트가 하나라도 있을 때. 메시지에 사이트 이름을 적는다.
    """
    if not sites_dir.is_dir():
        return []
    local_all = load_site_vars(site_vars_file or Paths.default().site_vars)

    sites: list[SiteSpec] = []
    failures: list[SiteConfigError] = []
    for folder in sorted(sites_dir.iterdir()):
        if not folder.is_dir() or folder.name.startswith(("_", ".")):
            continue
        path = folder / SITE_FILE
        if not path.is_file():
            continue
        try:
            sites.append(parse_site(path, local_all.get(folder.name)))
        except SiteConfigError as exc:
            failures.append(exc)

    if failures:
        names = "; ".join(str(exc) for exc in failures)
        all_problems = [problem for exc in failures for problem in exc.problems]
        raise SiteConfigError(f"잘못된 사이트 설정 — {names}", all_problems)
    return sorted(sites, key=lambda site: site.id)


def select(sites: Sequence[SiteSpec], ids: Sequence[str] | None) -> list[SiteSpec]:
    """id 목록으로 사이트를 고른다. ids 가 None 이면 전부, 요청한 순서를 지킨다.

    Args:
        sites: 전체 사이트 목록.
        ids: 고를 사이트 id 목록 또는 None.

    Returns:
        고른 사이트 목록.

    Raises:
        SiteConfigError: 모르는 id 가 있을 때.
    """
    if ids is None:
        return list(sites)
    by_id = {site.id: site for site in sites}
    unknown = [site_id for site_id in ids if site_id not in by_id]
    if unknown:
        raise SiteConfigError(f"알 수 없는 사이트 id: {', '.join(unknown)}")
    return [by_id[site_id] for site_id in ids]
